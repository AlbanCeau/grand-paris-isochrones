//! Port of R5's egress propagation and travel-time reduction (v7.5):
//! `LinkedPointSet.eval` / `timeToPoint` (direct street times to points),
//! `PerTargetPropagater.propagateTransit` (transit times at stops -> points) and
//! `TravelTimeReducer.extractTravelTimePercentilesAndRecord` (percentiles, minutes).
//!
//! Scope: one egress street mode, egress costs in millimetres, no egress pick-up
//! delays, no paths. The Python side checks these assumptions against R5.

use crate::raptor::UNREACHED;
use crate::rows::{StopRows, LANES, NO_TIME};

/// Departure minutes are a minute apart in propagation (`timed_pick`; the web previews' coarser steps never ask for TIMED).
const DEPARTURE_STEP_S: i32 = 60;

/// How each point is linked to the street network (R5 LinkedPointSet), with the
/// linked edge's end vertices resolved.
pub struct Linkage {
    /// Linked edge per point (-1 = unlinked).
    pub edge: Vec<i32>,
    /// Edge's from / to vertex per point.
    pub vertex0: Vec<i32>,
    pub vertex1: Vec<i32>,
    pub distance0_mm: Vec<i32>,
    pub distance1_mm: Vec<i32>,
    pub distance_to_edge_mm: Vec<i32>,
}

/// Where the origin was linked (R5 Split).
#[derive(Clone, Copy, Debug)]
pub struct OriginSplit {
    pub edge: i32,
    pub distance0_mm: i32,
    pub distance_to_edge_mm: i32,
}

/// Stops near each point with their egress costs (R5 EgressCostTable, transposed
/// for propagation), CSR by point.
pub struct EgressTable {
    pub offsets: Vec<usize>,
    pub stops: Vec<i32>,
    pub costs_mm: Vec<i32>,
}

/// What propagation reads of an egress table: per point a range of entries, each a stop and
/// its walking seconds at a speed.
pub trait Egress: Sync {
    fn n_points(&self) -> usize;
    /// The point's entries.
    fn range(&self, point: usize) -> std::ops::Range<usize>;
    fn stop(&self, k: usize) -> usize;
    /// Entry `k`'s walk in seconds at `speed_mm_per_s` (`costs_mm / speed`, as R5 has it).
    fn secs(&self, k: usize, speed_mm_per_s: i32) -> i32;
    /// Whether entry `k` is the network's: a master network's table, shared by its members, holds every member's
    /// entries (`MemberEgress`). A table of one network's own: always.
    #[inline]
    fn member(&self, _k: usize) -> bool {
        true
    }
    /// The point's entries in order: `f(stop, seconds of walk, member)`. The same as reading them one by one, a table's
    /// arrays found once a point.
    #[inline]
    fn each(&self, point: usize, speed_mm_per_s: i32, mut f: impl FnMut(usize, i32, bool)) {
        for k in self.range(point) {
            f(self.stop(k), self.secs(k, speed_mm_per_s), self.member(k));
        }
    }
}

impl Egress for EgressTable {
    #[inline]
    fn n_points(&self) -> usize {
        self.offsets.len() - 1
    }
    #[inline]
    fn range(&self, point: usize) -> std::ops::Range<usize> {
        self.offsets[point]..self.offsets[point + 1]
    }
    #[inline]
    fn stop(&self, k: usize) -> usize {
        self.stops[k] as usize
    }
    #[inline]
    fn secs(&self, k: usize, speed_mm_per_s: i32) -> i32 {
        self.costs_mm[k] / speed_mm_per_s
    }
}

/// An egress table in 4 bytes an entry (the web engine's; `EgressTable` takes 8, 12 with its
/// offsets): u16 stops, walks as whole seconds (u16) at the one speed it is read at, `walk_mm`.
/// The same results as the `EgressTable` whose costs are `secs * walk_mm` (propagation divides
/// them by `walk_mm` again).
#[derive(Default)]
pub struct CompactEgress {
    pub offsets: Vec<u32>,
    pub stops: Vec<u16>,
    pub secs: Vec<u16>,
    pub walk_mm: i32,
}

impl Egress for CompactEgress {
    #[inline]
    fn n_points(&self) -> usize {
        self.offsets.len() - 1
    }
    #[inline]
    fn range(&self, point: usize) -> std::ops::Range<usize> {
        self.offsets[point] as usize..self.offsets[point + 1] as usize
    }
    #[inline]
    fn stop(&self, k: usize) -> usize {
        self.stops[k] as usize
    }
    #[inline]
    fn secs(&self, k: usize, speed_mm_per_s: i32) -> i32 {
        let s = self.secs[k] as i32;
        if speed_mm_per_s == self.walk_mm { s } else { s * self.walk_mm / speed_mm_per_s }
    }
}

/// One member's view of its master network's egress table (the web version): the table, shared by every member
/// network built from it, and a bit per entry, set where the entry is this member's. The entries read in the
/// table's order with the others skipped are exactly the member's own table (static_site.py writes it so), so the
/// minutes, tags and routes are the same; a member costs its bits (~0.7 MB), not a table (~22 MB).
pub struct MemberEgress {
    pub table: std::sync::Arc<CompactEgress>,
    pub bits: Vec<u64>,
}

impl Egress for MemberEgress {
    #[inline]
    fn n_points(&self) -> usize {
        self.table.n_points()
    }
    #[inline]
    fn range(&self, point: usize) -> std::ops::Range<usize> {
        self.table.range(point)
    }
    #[inline]
    fn stop(&self, k: usize) -> usize {
        self.table.stop(k)
    }
    #[inline]
    fn secs(&self, k: usize, speed_mm_per_s: i32) -> i32 {
        self.table.secs(k, speed_mm_per_s)
    }
    #[inline]
    fn member(&self, k: usize) -> bool {
        (self.bits[k >> 6] >> (k & 63)) & 1 == 1
    }
    #[inline]
    fn each(&self, point: usize, speed_mm_per_s: i32, mut f: impl FnMut(usize, i32, bool)) {
        let r = self.range(point);
        if speed_mm_per_s != self.table.walk_mm {
            return r.for_each(|k| f(self.stop(k), self.secs(k, speed_mm_per_s), self.member(k)));
        }
        let mut k = r.start;
        while k < r.end {
            // the entries whose bits are in one word
            let (mut bits, end) = (self.bits[k >> 6] >> (k & 63), r.end.min((k | 63) + 1));
            for (&stop, &secs) in self.table.stops[k..end].iter().zip(&self.table.secs[k..end]) {
                f(stop as usize, secs as i32, bits & 1 == 1);
                bits >>= 1;
            }
            k = end;
        }
    }
}

/// `handleOverflow`: Java int overflow to a negative value means unreachable.
#[inline]
fn handle_overflow(v: i32) -> i32 {
    if v < 0 {
        UNREACHED
    } else {
        v
    }
}

/// LinkedPointSet.eval: direct (non-transit) travel time in seconds to each point.
/// `vertex_times[v]` is the street search time to vertex v (UNREACHED if not reached).
pub fn direct_times(
    link: &Linkage,
    vertex_times: &[i32],
    on_street_mm_per_s: i32,
    off_street_mm_per_s: i32,
    origin: Option<OriginSplit>,
) -> Vec<i32> {
    (0..link.edge.len())
        .map(|i| {
            let l = [link.edge[i], link.vertex0[i], link.vertex1[i], link.distance0_mm[i], link.distance1_mm[i],
                     link.distance_to_edge_mm[i]];
            direct_time(&l, vertex_times, on_street_mm_per_s, off_street_mm_per_s, origin)
        })
        .collect()
}

/// `direct_times` for one point linked as `l` (edge, vertex0, vertex1, distance0, distance1, distance to edge;
/// edge -1: unlinked).
#[inline]
pub fn direct_time(l: &[i32; 6], vertex_times: &[i32], on_street_mm_per_s: i32, off_street_mm_per_s: i32,
                   origin: Option<OriginSplit>) -> i32 {
    direct_time_end(l, vertex_times, on_street_mm_per_s, off_street_mm_per_s, origin).0
}

/// `direct_time` and the end of the point's edge it came by (vertex0 or vertex1; -1: along the origin's own edge, or
/// not reached): the trip detail reads the engine's choice (ticket #75).
#[inline]
pub fn direct_time_end(l: &[i32; 6], vertex_times: &[i32], on_street_mm_per_s: i32, off_street_mm_per_s: i32,
                       origin: Option<OriginSplit>) -> (i32, i32) {
    direct_time_ends(l, |v| vertex_times[v as usize], on_street_mm_per_s, off_street_mm_per_s, origin)
}

/// `direct_time_end`, the seconds to a vertex from any table: `time(vertex)`.
#[inline]
pub(crate) fn direct_time_ends(l: &[i32; 6], time: impl Fn(i32) -> i32, on_street_mm_per_s: i32, off_street_mm_per_s: i32,
                               origin: Option<OriginSplit>) -> (i32, i32) {
    let [e, v0, v1, d0, d1, dte] = *l;
    if e < 0 {
        return (UNREACHED, -1); // unlinked point
    }
    match origin {
        Some(o) if o.edge == e => {
            // the point lies along the same edge as the origin
            let on_street = (o.distance0_mm - d0).wrapping_abs();
            ((o.distance_to_edge_mm / off_street_mm_per_s)
                .wrapping_add(on_street / on_street_mm_per_s)
                .wrapping_add(dte / off_street_mm_per_s), -1)
        }
        _ => {
            // timeToPoint
            let t0 = time(v0);
            let t1 = time(v1);
            if t0 == UNREACHED && t1 == UNREACHED {
                (UNREACHED, -1)
            } else {
                let off = dte / off_street_mm_per_s;
                let t0 = handle_overflow(t0.wrapping_add(d0 / on_street_mm_per_s + off));
                let t1 = handle_overflow(t1.wrapping_add(d1 / on_street_mm_per_s + off));
                if t0 <= t1 { (t0, v0) } else { (t1, v1) }  // min(t0, t1), and which
            }
        }
    }
}

/// TravelTimeReducer.findPercentileIndex
pub fn percentile_index(n_elements: usize, percentile: f64) -> usize {
    ((percentile / 100.0 * n_elements as f64).ceil() - 1.0) as usize
}

/// The percentile that asks for a timed departure (`timed_pick`) instead of R5's percentile over the
/// minutes: 0, outside R5's (0, 100].
pub const TIMED: f64 = 0.0;

/// A traveller who times their departure to the timetable. Over the window, each distinct arrival is
/// one catchable trip: leaving a minute later arrives at the same time until the trip is missed. The
/// traveller leaves at the latest minute that still catches it, so the trip takes that minute's time,
/// with no wait at the origin. Returns the median (R5's percentile index) of the trips' times and its
/// minute. Walking all the way (`direct`) is one option, not one trip per minute. `per_iteration` is
/// [iteration] in seconds, iteration i departing at to_time - step_s (i + 1) (latest first). The trip
/// caught at the latest minute might be caught later still, after the window (its time overstated):
/// left out when there are others. Ties: the latest departure. Never above the median over the minutes
/// (R5's): timing can always do as well as turning up (with trips weighted equally, many slow trips caught
/// a minute each after a fast one could otherwise outvote it).
pub fn timed_pick(per_iteration: &[i32], direct: i32, step_s: i32) -> Option<(i32, usize)> {
    timed_pick_keep(per_iteration, direct, step_s, usize::MAX).map(|(t, i, _)| (t, i))
}

/// `timed_pick` against a compared network with `keep` trips (`usize::MAX`: alone), and the number of trips. A network
/// that adds lines to the compared one adds trips, some arriving earlier but taking longer: one faster minute can make
/// a trip of its own, raising the median where every trip of the compared network still runs (rue de Lévis to a cell
/// on RER P, 2026-12-18: 56 min today, 70 on the 2031 network, the GPE's one gain a minute 3 min faster). So the
/// median is over the `keep` fastest trips: with k trips more, the k slowest are dropped (the user's rule). Returns
/// the time, its minute and the trip count (before dropping).
pub fn timed_pick_keep(per_iteration: &[i32], direct: i32, step_s: i32, keep: usize) -> Option<(i32, usize, usize)> {
    let mut trips: Vec<(i32, usize)> = Vec::new();
    let mut last: Option<i64> = None;
    let mut walked = false;
    for (i, &t) in per_iteration.iter().enumerate() {
        if t == UNREACHED {
            continue;
        }
        if t == direct {
            if !walked {
                trips.push((t, i));
                walked = true;
            }
            last = None;
            continue;
        }
        let arrival = t as i64 - step_s as i64 * (i as i64 + 1);
        if last != Some(arrival) {
            trips.push((t, i));
            last = Some(arrival);
        }
    }
    if trips.len() > 1 && trips[0].1 == 0 && trips[0].0 != direct {
        trips.remove(0);
    }
    if trips.is_empty() {
        return None;
    }
    let n_trips = trips.len();
    trips.sort_by_key(|&(t, _)| t); // stable: among equal times, the latest departure
    trips.truncate(keep.max(1));
    let timed = trips[percentile_index(trips.len(), 50.0)];
    let mut order: Vec<usize> = (0..per_iteration.len()).collect();
    order.sort_by_key(|&i| per_iteration[i]); // stable
    let m = order[percentile_index(order.len(), 50.0)];
    let (t, i) = if per_iteration[m] < timed.0 { (per_iteration[m], m) } else { timed };
    Some((t, i, n_trips))
}

/// A point's keep for `timed_pick_keep`: the compared network's trip count there (0: none known, all kept).
pub fn keep_of(keep: Option<&[u8]>, point: usize) -> usize {
    match keep.map(|k| k[point]) {
        Some(n) if n > 0 => n as usize,
        _ => usize::MAX,
    }
}

/// Median ranks kept below a network's own against a compared network (`propagate_timed_by_stop`): dropping trips
/// moves the median one rank every two trips, so 8 ranks cover up to 15-16 trips dropped (rue de Lévis 2026-12-19:
/// 4 to 19 on a fifth of the cells whose counts differ). Beyond, the page clamps (40-live.js).
pub const TIMED_RANKS: usize = 8;

/// The rank row (`propagate_timed_by_stop`) of a point with `n` trips against a compared network with `n_ref`
/// (0: not reached there, alone): `timed_pick_keep` with `keep` = `n_ref` is row `timed_rank(n, n_ref)`.
pub fn timed_rank(n: usize, n_ref: usize) -> usize {
    if n == 0 || n_ref == 0 {
        return 0;
    }
    percentile_index(n, 50.0) - percentile_index(n.min(n_ref), 50.0)
}

/// `timed_pick_keep`'s times by rank (`out[j]`: the median rank lowered by j, `timed_rank`), without allocating:
/// `trips` and `copy` are scratch (60 each). Returns the trip count (0: not reached, `out` untouched).
pub fn timed_values(per_iteration: &[i32], direct: i32, step_s: i32, trips: &mut Vec<i32>, copy: &mut Vec<i32>,
                    out: &mut [i32; TIMED_RANKS]) -> usize {
    trips.clear();
    let mut last: Option<i64> = None;
    let mut walked = false;
    let mut first_at_zero = false; // the first trip is caught at the window's last minute (iteration 0)
    for (i, &t) in per_iteration.iter().enumerate() {
        if t == UNREACHED {
            continue;
        }
        if t == direct {
            if !walked {
                trips.push(t);
                walked = true;
            }
            last = None;
            continue;
        }
        let arrival = t as i64 - step_s as i64 * (i as i64 + 1);
        if last != Some(arrival) {
            if trips.is_empty() && i == 0 {
                first_at_zero = true;
            }
            trips.push(t);
            last = Some(arrival);
        }
    }
    if trips.len() > 1 && first_at_zero {
        trips.remove(0);
    }
    if trips.is_empty() {
        return 0;
    }
    let n = trips.len();
    trips.sort_unstable();
    copy.clear();
    copy.extend_from_slice(per_iteration);
    let mid = percentile_index(copy.len(), 50.0);
    let median = *copy.select_nth_unstable(mid).1;
    let top = percentile_index(n, 50.0);
    for (j, o) in out.iter_mut().enumerate() {
        *o = trips[top.saturating_sub(j)].min(median);
    }
    n
}

/// `propagate_by_stop` for a timed departure: whole minutes to every point (one byte, 255 not reached) by rank
/// (`timed_values`; [rank][point]: row 0 alone, row `timed_rank` against a compared network), and each point's trip
/// count (0 where not reached). The comparison picks the row from both counts (live.py keep_timed, worker.js keepTimed).
#[allow(clippy::too_many_arguments)]
pub fn propagate_timed_by_stop<E: Egress + ?Sized>(
    table: &E,
    by_stop: &[i32],
    n_iterations: usize,
    n_stops: usize,
    direct: &[i32],
    params: PropagationParams,
) -> (Vec<u8>, Vec<u8>) {
    assert_eq!(by_stop.len(), n_iterations * n_stops);
    let n_points = direct.len();
    assert_eq!(table.n_points(), n_points);
    let max_tt = params.max_travel_time_s;
    let useful: Vec<bool> = (0..n_stops)
        .map(|s| by_stop[s * n_iterations..(s + 1) * n_iterations].iter().any(|&t| t < max_tt))
        .collect();
    let mut out = vec![u8::MAX; TIMED_RANKS * n_points];
    let mut counts = vec![0u8; n_points];
    let mut per_iteration = vec![0i32; n_iterations];
    let (mut trips, mut copy) = (Vec::with_capacity(n_iterations), Vec::with_capacity(n_iterations));
    let mut vals = [0i32; TIMED_RANKS];
    for target in 0..n_points {
        let r = table.range(target);
        if direct[target] == UNREACHED && !r.clone().any(|k| useful[table.stop(k)] && table.member(k)) {
            continue;
        }
        per_iteration.fill(direct[target]);
        for k in r {
            let stop = table.stop(k);
            if !useful[stop] || !table.member(k) {
                continue;
            }
            let secs = table.secs(k, params.speed_mm_per_s);
            if secs >= params.egress_limit_s {
                continue;
            }
            let times = &by_stop[stop * n_iterations..(stop + 1) * n_iterations];
            for (best, &t) in per_iteration.iter_mut().zip(times) {
                let cand = t.saturating_add(secs);
                let cand = if cand < max_tt { cand } else { UNREACHED };
                *best = (*best).min(cand);
            }
        }
        let n = timed_values(&per_iteration, direct[target], DEPARTURE_STEP_S, &mut trips, &mut copy, &mut vals);
        if n > 0 {
            for (j, &v) in vals.iter().enumerate() {
                out[j * n_points + target] = (v / 60).min(254) as u8;
            }
            counts[target] = n.min(255) as u8;
        }
    }
    (out, counts)
}

/// Parameters of PerTargetPropagater for one egress mode.
#[derive(Clone, Copy, Debug)]
pub struct PropagationParams {
    /// `(int) (request.getSpeedForMode(mode) * 1000)`, float32 like Java.
    pub speed_mm_per_s: i32,
    /// `request.getMaxTimeSeconds(mode)`
    pub egress_limit_s: i32,
    /// `task.maxTripDurationMinutes * 60`
    pub max_travel_time_s: i32,
}

/// [iteration][stop] -> [stop][iteration] (invertTravelTimes: stop-major for locality).
pub fn stop_major(stop_times: &[i32], n_iterations: usize, n_stops: usize) -> Vec<i32> {
    assert_eq!(stop_times.len(), n_iterations * n_stops);
    let mut by_stop = vec![UNREACHED; n_stops * n_iterations];
    for it in 0..n_iterations {
        let row = &stop_times[it * n_stops..(it + 1) * n_stops];
        for (s, &t) in row.iter().enumerate() {
            by_stop[s * n_iterations + it] = t;
        }
    }
    by_stop
}

/// One point's best times, a departure each: the least of its entries' stop times plus walk, 16 bits at a time
/// (`rows::StopRows`), then of the walk all the way. Working memory kept from point to point.
struct Point<'a> {
    rows: &'a StopRows,
    limit_s: u16,
    /// The entries that can lower a time: the stop and its walk.
    entries: Vec<(u32, u16)>,
    best: Vec<u16>,
}

impl<'a> Point<'a> {
    fn new(rows: &'a StopRows, limit_s: u16) -> Self {
        Point { rows, limit_s, entries: Vec::new(), best: vec![NO_TIME; rows.stride()] }
    }

    /// The point's times into `best`, NO_TIME where not reached (the padding too); false: at no departure.
    ///
    /// Java: an entry is skipped if t >= max or t >= best, else best = t + secs if < max and < best. The least of the
    /// sums, cut at the limit once, is the same: the ones past it are not under it. A sum that doesn't fit stays at
    /// NO_TIME, which is not under it either.
    #[inline]
    fn read<E: Egress + ?Sized>(&mut self, table: &E, target: usize, direct: i32, params: &PropagationParams) -> bool {
        let r = table.range(target);
        let direct = if direct == UNREACHED { NO_TIME } else { direct as u16 };
        // no entry reaches the point sooner than its stop's least time and its walk: those that can't beat the limit or
        // the walk all the way are left out. Kept or not without a branch, there are too many ways to guess wrong.
        let bound = self.limit_s.min(direct);
        let least = self.rows.least();
        if self.entries.len() < r.len() {
            self.entries.resize(r.len(), (0, 0));
        }
        let (mut n, entries) = (0, &mut self.entries[..]);
        table.each(target, params.speed_mm_per_s, |stop, secs, member| {
            // a walk past 16 bits is past the limit
            let walk = secs.min(NO_TIME as i32) as u16;
            entries[n] = (stop as u32, walk);
            n += (least[stop].saturating_add(walk) < bound && secs < params.egress_limit_s && member) as usize;
        });
        if n == 0 && direct == NO_TIME {
            return false;
        }
        let entries = &self.entries[..n];
        for (block, best) in self.best.as_chunks_mut::<LANES>().0.iter_mut().enumerate() {
            let mut b = [NO_TIME; LANES];
            for &(stop, walk) in entries {
                let times = &self.rows.row(stop as usize).as_chunks::<LANES>().0[block];
                for (b, &t) in b.iter_mut().zip(times) {
                    *b = (*b).min(t.saturating_add(walk));
                }
            }
            for (x, b) in best.iter_mut().zip(b) {
                *x = (if b < self.limit_s { b } else { NO_TIME }).min(direct);
            }
        }
        self.best[self.rows.n_it()..].fill(NO_TIME);
        true
    }

    /// The time at `rank` (0: the least) among the departures, NO_TIME if not reached: the greatest value that no more than
    /// `rank` of them are under, found a bit at a time. No sort, and the count is one the processor does eight at a time.
    #[inline]
    fn at_rank(&self, rank: usize) -> u16 {
        let mut v = 0u16;
        for bit in (0..16).rev() {
            let x = v | 1 << bit;
            let under: u16 = self.best.iter().map(|&t| (t < x) as u16).sum();
            if under as usize <= rank {
                v = x;
            }
        }
        v
    }

    fn i32s(&self, out: &mut Vec<i32>) {
        out.clear();
        out.extend(self.best[..self.rows.n_it()].iter().map(|&t| if t == NO_TIME { UNREACHED } else { t as i32 }));
    }
}

/// Whether 16 bits hold every time of a propagation: the limit, and the walks all the way.
fn fits(direct: &[i32], params: &PropagationParams) -> bool {
    StopRows::fits(params.max_travel_time_s) && direct.iter().all(|&d| (0..NO_TIME as i32).contains(&d) || d == UNREACHED)
}

/// `propagate` from a search's rows (`raptor::Worker::route_rows`), the points in blocks handed out to `n_threads` threads:
/// Paris's cells are much more work than the countryside's. One thread for the browser, and for the matrices (the power
/// budget, ticket #46).
pub fn propagate_rows<E: Egress + ?Sized>(
    n_threads: usize,
    table: &E,
    rows: &StopRows,
    direct: &[i32],
    params: PropagationParams,
    percentiles: &[f64],
) -> Vec<Vec<i32>> {
    let n_points = direct.len();
    assert_eq!(table.n_points(), n_points);
    assert!(fits(direct, &params), "a trip limit or a walk past 16 bits of seconds");
    // TIMED (timed_pick) has no rank: None
    let ranks: Vec<Option<usize>> =
        percentiles.iter().map(|&p| (p != TIMED).then(|| percentile_index(rows.n_it(), p))).collect();
    let mut out = vec![vec![UNREACHED; n_points]; percentiles.len()];
    const BLOCK: usize = 1024;
    let mut cut: Vec<_> = out.iter_mut().map(|r| r.chunks_mut(BLOCK)).collect();
    let blocks: Vec<Vec<&mut [i32]>> =
        (0..n_points.div_ceil(BLOCK)).map(|_| cut.iter_mut().map(|r| r.next().unwrap()).collect()).collect();
    let work = std::sync::Mutex::new(blocks.into_iter().enumerate());
    let ranks = &ranks[..];
    crate::raptor::on_threads(n_threads, || {
        let mut point = Point::new(rows, params.max_travel_time_s as u16);
        loop {
            let next = work.lock().unwrap().next();
            let Some((c, mut block)) = next else { break };
            propagate_block(table, &mut point, direct, &params, ranks, c * BLOCK, &mut block);
        }
    });
    out
}

/// `propagate_rows`' points from `first`: their minutes at each rank into `out`. Not inlined, for the browsers
/// (`raptor::Worker::run_raptor_for_departure_minute`).
#[inline(never)]
fn propagate_block<E: Egress + ?Sized>(
    table: &E,
    point: &mut Point,
    direct: &[i32],
    params: &PropagationParams,
    ranks: &[Option<usize>],
    first: usize,
    out: &mut [&mut [i32]],
) {
    let mut minutes = Vec::new();
    for i in 0..out.first().map_or(0, |b| b.len()) {
        let d = direct[first + i];
        if !point.read(table, first + i, d, params) {
            continue;
        }
        for (out, rank) in out.iter_mut().zip(ranks) {
            let t = match rank {
                Some(rank) => point.at_rank(*rank),
                None => {
                    point.i32s(&mut minutes);
                    timed_pick(&minutes, d, DEPARTURE_STEP_S).map_or(NO_TIME, |(s, _)| s as u16)
                }
            };
            if t != NO_TIME {
                out[i] = t as i32 / 60;
            }
        }
    }
}

/// `propagate_tagged` from a search's rows and their tags.
pub fn propagate_tagged_rows<E: Egress + ?Sized>(
    n_threads: usize,
    table: &E,
    rows: &StopRows,
    direct: &[i32],
    params: PropagationParams,
    percentile: f64,
) -> (Vec<i32>, Vec<i32>) {
    let n_points = direct.len();
    assert_eq!(table.n_points(), n_points);
    assert!(fits(direct, &params), "a trip limit or a walk past 16 bits of seconds");
    let rank = (percentile != TIMED).then(|| percentile_index(rows.n_it(), percentile));
    let mut minutes = vec![UNREACHED; n_points];
    let mut tags = vec![crate::raptor::TAG_WALK; n_points];
    const BLOCK: usize = 1024;
    let work = std::sync::Mutex::new(minutes.chunks_mut(BLOCK).zip(tags.chunks_mut(BLOCK)).enumerate());
    crate::raptor::on_threads(n_threads, || {
        let mut point = Point::new(rows, params.max_travel_time_s as u16);
        loop {
            let next = work.lock().unwrap().next();
            let Some((c, (minutes, tags))) = next else { break };
            propagate_tagged_block(table, &mut point, direct, &params, rank, c * BLOCK, minutes, tags);
        }
    });
    (minutes, tags)
}

/// `propagate_tagged_rows`' points from `first`.
#[inline(never)]
#[allow(clippy::too_many_arguments)]
fn propagate_tagged_block<E: Egress + ?Sized>(
    table: &E,
    point: &mut Point,
    direct: &[i32],
    params: &PropagationParams,
    rank: Option<usize>,
    first: usize,
    minutes: &mut [i32],
    tags: &mut [i32],
) {
    let mut per_minute = Vec::new();
    for (i, (minute, tag)) in minutes.iter_mut().zip(tags).enumerate() {
        let d = direct[first + i];
        if !point.read(table, first + i, d, params) {
            continue;
        }
        let (t, it) = match rank {
            Some(rank) => {
                let t = point.at_rank(rank);
                (t, point.best.iter().position(|&x| x == t).unwrap_or(0)) // the latest departure among ties
            }
            None => {
                point.i32s(&mut per_minute);
                match timed_pick(&per_minute, d, DEPARTURE_STEP_S) {
                    Some((s, it)) => (s as u16, it),
                    None => continue,
                }
            }
        };
        if t == NO_TIME {
            continue;
        }
        *minute = t as i32 / 60;
        if d == t as i32 {
            continue; // walking is as fast: TAG_WALK
        }
        // the first entry of the table that gives the time
        for k in table.range(first + i) {
            let (stop, secs) = (table.stop(k), table.secs(k, params.speed_mm_per_s));
            if secs < params.egress_limit_s && table.member(k) && point.rows.at(stop, it).saturating_add(secs) == t as i32 {
                *tag = point.rows.tag(stop, it);
                break;
            }
        }
    }
}

/// PerTargetPropagater.propagate + TravelTimeReducer: for each point, the
/// requested percentiles of travel time over the iterations, in whole minutes
/// (UNREACHED kept). `stop_times` is [iteration][stop] as FastRaptorWorker
/// returns it. Output is [percentile][point].
pub fn propagate<E: Egress + ?Sized>(
    table: &E,
    stop_times: &[i32],
    n_iterations: usize,
    n_stops: usize,
    direct: &[i32],
    params: PropagationParams,
    percentiles: &[f64],
) -> Vec<Vec<i32>> {
    let by_stop = stop_major(stop_times, n_iterations, n_stops);
    propagate_by_stop(table, &by_stop, n_iterations, n_stops, direct, params, percentiles)
}

/// `propagate` from times already laid out [stop][iteration] (`Worker::route_layout(true)`): no transposed
/// copy (the web engine: 12.8 MB a click it would keep for good, WebAssembly memory never shrinking).
pub fn propagate_by_stop<E: Egress + ?Sized>(
    table: &E,
    by_stop: &[i32],
    n_iterations: usize,
    n_stops: usize,
    direct: &[i32],
    params: PropagationParams,
    percentiles: &[f64],
) -> Vec<Vec<i32>> {
    assert_eq!(by_stop.len(), n_iterations * n_stops);
    let n_points = direct.len();
    assert_eq!(table.n_points(), n_points);
    // Stops that are never reached under the time limit cannot improve anything:
    // skipping them is a pure optimisation.
    let max_tt = params.max_travel_time_s;
    let useful: Vec<bool> = (0..n_stops)
        .map(|s| {
            by_stop[s * n_iterations..(s + 1) * n_iterations]
                .iter()
                .any(|&t| t < max_tt)
        })
        .collect();

    // TIMED (timed_pick) has no index: None
    let idx: Vec<Option<usize>> = percentiles
        .iter()
        .map(|&p| (p != TIMED).then(|| percentile_index(n_iterations, p)))
        .collect();
    let any_timed = idx.iter().any(|i| i.is_none());
    let mut out = vec![vec![UNREACHED; n_points]; percentiles.len()];
    let mut per_iteration = vec![0i32; n_iterations];
    for target in 0..n_points {
        let r = table.range(target);
        // nothing can reach the point (no walk, no useful stop): unreached, no work
        if direct[target] == UNREACHED && !r.clone().any(|k| useful[table.stop(k)] && table.member(k)) {
            continue;
        }
        per_iteration.fill(direct[target]);
        for k in r {
            let stop = table.stop(k);
            if !useful[stop] || !table.member(k) {
                continue;
            }
            let secs = table.secs(k, params.speed_mm_per_s);
            if secs >= params.egress_limit_s {
                continue;
            }
            // Java: skip if t >= max or t >= best; else update if t + secs < max and < best.
            // Branch-free equivalent: t + secs saturates for UNREACHED (>= max either way),
            // and is exact otherwise (t < max and secs < limit, far from overflow).
            let times = &by_stop[stop * n_iterations..(stop + 1) * n_iterations];
            for (best, &t) in per_iteration.iter_mut().zip(times) {
                let cand = t.saturating_add(secs);
                let cand = if cand < max_tt { cand } else { UNREACHED };
                *best = (*best).min(cand);
            }
        }
        // extractTravelTimePercentilesAndRecord: the value at each percentile's index of the
        // sorted times; a selection gives it without sorting (indices ascending, each selection
        // leaves the larger values after it)
        if per_iteration.iter().all(|&t| t == UNREACHED) {
            continue;
        }
        // before the selections reorder the minutes
        let timed = if any_timed { timed_pick(&per_iteration, direct[target], DEPARTURE_STEP_S) } else { None };
        let mut lo = 0;
        for (p, &i) in idx.iter().enumerate() {
            let Some(i) = i else {
                out[p][target] = timed.map_or(UNREACHED, |(s, _)| s / 60);
                continue;
            };
            let s = if i >= lo {
                *per_iteration[lo..].select_nth_unstable(i - lo).1
            } else {
                let mut v = per_iteration.clone();
                v.sort_unstable();
                v[i]
            };
            lo = lo.max(i);
            out[p][target] = if s == UNREACHED { UNREACHED } else { s / 60 };
        }
    }
    out
}

/// `propagate` for one percentile, with each point's tag: the tag (`raptor::ride_tag`) of
/// the arrival that gives the point its time at that percentile's departure minute (the
/// egress stop's, or `TAG_WALK` when walking all the way is as fast). `stop_tags` is laid
/// out like `stop_times`. Minutes are `propagate`'s exactly: the times are reduced as there,
/// then for the minute at the percentile (the latest departure among ties) the first egress
/// stop giving that time names the tag. On all cores (`raptor::n_threads`).
#[allow(clippy::too_many_arguments)]
pub fn propagate_tagged<E: Egress + ?Sized>(
    table: &E,
    stop_times: &[i32],
    stop_tags: &[i32],
    n_iterations: usize,
    n_stops: usize,
    direct: &[i32],
    params: PropagationParams,
    percentile: f64,
) -> (Vec<i32>, Vec<i32>) {
    assert_eq!(stop_times.len(), n_iterations * n_stops);
    assert_eq!(stop_tags.len(), stop_times.len());
    let n_threads = crate::raptor::n_threads();
    let mut by_stop = vec![UNREACHED; n_stops * n_iterations];
    {
        // transpose the times to stop-major, blocks of stops handed out to the threads
        const STOPS: usize = 2048;
        let work = std::sync::Mutex::new(by_stop.chunks_mut(STOPS * n_iterations).enumerate());
        crate::raptor::on_threads(n_threads, || loop {
            let next = work.lock().unwrap().next();
            let Some((c, bt)) = next else { break };
            let s0 = c * STOPS;
            for (j, t) in bt.chunks_mut(n_iterations).enumerate() {
                for (it, x) in t.iter_mut().enumerate() {
                    *x = stop_times[it * n_stops + s0 + j];
                }
            }
        });
    }
    propagate_tagged_by_stop(table, &by_stop, stop_tags, n_iterations, n_stops, direct, params, percentile)
}

/// `propagate_tagged` from times laid out [stop][iteration] (`by_stop`), the tags [iteration][stop] as the times were.
#[allow(clippy::too_many_arguments)]
fn propagate_tagged_by_stop<E: Egress + ?Sized>(
    table: &E,
    by_stop: &[i32],
    stop_tags: &[i32],
    n_iterations: usize,
    n_stops: usize,
    direct: &[i32],
    params: PropagationParams,
    percentile: f64,
) -> (Vec<i32>, Vec<i32>) {
    use crate::raptor::TAG_WALK;
    assert_eq!(by_stop.len(), n_iterations * n_stops);
    assert_eq!(stop_tags.len(), by_stop.len());
    let n_points = direct.len();
    assert_eq!(table.n_points(), n_points);
    let n_threads = crate::raptor::n_threads();
    let max_tt = params.max_travel_time_s;
    let useful: Vec<bool> = (0..n_stops)
        .map(|s| by_stop[s * n_iterations..(s + 1) * n_iterations].iter().any(|&t| t < max_tt))
        .collect();
    let timed = percentile == TIMED;
    let idx = if timed { 0 } else { percentile_index(n_iterations, percentile) };
    let mut minutes = vec![UNREACHED; n_points];
    let mut tags = vec![TAG_WALK; n_points];
    // targets in blocks handed out to the threads as they finish (cells are spatially ordered:
    // Paris's are much more work than the countryside's)
    const BLOCK: usize = 1024;
    let useful = &useful;
    let work = std::sync::Mutex::new(minutes.chunks_mut(BLOCK).zip(tags.chunks_mut(BLOCK)).enumerate());
    crate::raptor::on_threads(n_threads, || {
        let mut per_iteration = vec![0i32; n_iterations];
        let mut sorted = vec![0i32; n_iterations];
        loop {
            let next = work.lock().unwrap().next();
            let Some((c, (mins, tgs))) = next else { break };
            for (j, (m_out, g_out)) in mins.iter_mut().zip(tgs.iter_mut()).enumerate() {
                let target = c * BLOCK + j;
                let r = table.range(target);
                if direct[target] == UNREACHED && !r.clone().any(|k| useful[table.stop(k)] && table.member(k)) {
                    continue;
                }
                per_iteration.fill(direct[target]);
                for k in r.clone() {
                    let stop = table.stop(k);
                    if !useful[stop] || !table.member(k) {
                        continue;
                    }
                    let secs = table.secs(k, params.speed_mm_per_s);
                    if secs >= params.egress_limit_s {
                        continue;
                    }
                    let times = &by_stop[stop * n_iterations..(stop + 1) * n_iterations];
                    for (best, &t) in per_iteration.iter_mut().zip(times) {
                        let cand = t.saturating_add(secs);
                        let cand = if cand < max_tt { cand } else { UNREACHED };
                        *best = (*best).min(cand);
                    }
                }
                let (v, it) = if timed {
                    match timed_pick(&per_iteration, direct[target], DEPARTURE_STEP_S) {
                        Some(x) => x,
                        None => continue,
                    }
                } else {
                    sorted.copy_from_slice(&per_iteration);
                    let v = *sorted.select_nth_unstable(idx).1;
                    (v, per_iteration.iter().position(|&t| t == v).unwrap_or(0))
                };
                if v == UNREACHED {
                    continue;
                }
                *m_out = v / 60;
                if direct[target] == v {
                    continue; // walking is as fast: TAG_WALK
                }
                for k in r {
                    let stop = table.stop(k);
                    let secs = table.secs(k, params.speed_mm_per_s);
                    if !useful[stop] || !table.member(k) || secs >= params.egress_limit_s {
                        continue;
                    }
                    if by_stop[stop * n_iterations + it].saturating_add(secs) == v {
                        *g_out = stop_tags[it * n_stops + stop];
                        break;
                    }
                }
            }
        }
    });
    (minutes, tags)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Times for a 60-minute window (iteration i departs at 60 - (i + 1) minutes into it) for trains
    /// leaving the platform at `deps` (minutes into the window, sorted), each taking `ride` s after
    /// `walk` s to the platform, or `direct` when that is faster.
    fn sawtooth(deps: &[i32], walk: i32, ride: i32, direct: i32) -> Vec<i32> {
        (0..60)
            .map(|i| {
                let d = (60 - (i + 1)) * 60; // departure second
                let t = deps.iter().map(|&m| m * 60).find(|&s| s >= d + walk).map_or(UNREACHED, |s| s - d + ride);
                t.min(direct)
            })
            .collect()
    }

    #[test]
    fn timed_departure_is_the_median_trip_with_no_wait() {
        // half-hourly train at :23 and :53, 6 min walk (TER to the second): the median over minutes
        // waits ~15 min, the timed traveller leaves 6 min before the train (the trip at :53+30 is past the window)
        let t = sawtooth(&[23, 53, 83], 360, 1500, UNREACHED);
        let (v, it) = timed_pick(&t, UNREACHED, 60).unwrap();
        assert_eq!(v, 360 + 1500);
        assert!(it == 60 - 17 - 1 || it == 60 - 47 - 1, "left at :17 or :47, got iteration {it}");
        let mut sorted = t.clone();
        sorted.sort();
        assert!(sorted[percentile_index(60, 50.0)] >= 360 + 1500 + 14 * 60);
    }

    #[test]
    fn timed_departure_on_a_metro_drops_only_the_short_wait() {
        let t = sawtooth(&(0..30).map(|k| k * 4).collect::<Vec<_>>(), 120, 900, UNREACHED);
        let (v, _) = timed_pick(&t, UNREACHED, 60).unwrap();
        let mut sorted = t.clone();
        sorted.sort();
        let median = sorted[percentile_index(60, 50.0)];
        assert_eq!(v, 120 + 900);
        assert!(median - v <= 2 * 60, "the median waits half a headway at most: {median} vs {v}");
    }

    #[test]
    fn timed_departure_counts_walking_once() {
        // walk 40 min, or an hourly train in 25 when timed: the train wins (walking is one option)
        let t = sawtooth(&[30, 90], 120, 1380, 2400);
        assert!(t.iter().filter(|&&x| x == 2400).count() > 30);
        assert_eq!(timed_pick(&t, 2400, 60).unwrap().0, 1500);
        // walking only
        let w = vec![600; 60];
        assert_eq!(timed_pick(&w, 600, 60), Some((600, 0)));
        assert_eq!(timed_pick(&[UNREACHED; 60], UNREACHED, 60), None);
    }

    #[test]
    fn timed_departure_is_never_slower_than_the_median_on_regular_timetables() {
        for h in [2, 3, 5, 7, 10, 15, 20, 30, 60] {
            let deps: Vec<i32> = (0..200).map(|k| 3 + k * h).collect();
            let t = sawtooth(&deps, 300, 1200, UNREACHED);
            let mut sorted = t.clone();
            sorted.sort();
            let (v, _) = timed_pick(&t, UNREACHED, 60).unwrap();
            assert!(v <= sorted[percentile_index(60, 50.0)], "headway {h}");
        }
    }

    #[test]
    fn timed_departure_never_slower_than_turning_up() {
        // an express caught by the first 50 minutes (10 min when timed), then a slow trip each minute
        let mut t: Vec<i32> = (0..60).map(|i| if i < 10 { 3000 } else { 600 + (i as i32 - 10) * 60 }).collect();
        t.iter_mut().for_each(|x| *x = (*x).min(UNREACHED));
        let mut sorted = t.clone();
        sorted.sort();
        let median = sorted[percentile_index(60, 50.0)];
        assert_eq!(timed_pick(&t, UNREACHED, 60).unwrap().0, median);
    }

    /// Rue de Lévis to a cell on RER P at 08:00 (2026-12-18), minutes after 08:00: arrivals per departure minute.
    fn levis(gpe: bool) -> Vec<i32> {
        (0..60)
            .map(|i| {
                let j = 59 - i as i32; // iteration i leaves at minute 59 - i
                let arrive = match j {
                    0..=1 => 57,
                    2..=3 => 81,
                    4..=31 => 87,
                    32 if gpe => 112, // the GPE's one gain: 3 min faster at 08:32
                    32..=37 => 115,
                    _ => 117,
                };
                (arrive - j) * 60
            })
            .collect()
    }

    #[test]
    fn timed_departure_keeps_the_compared_networks_trip_count() {
        // today 4 trips (56, 78, 56, 78 min): 56. With the GPE a fifth (80 min, caught one minute) raised the median
        // to 78, capped at the minutes' 70. With today's 4 trips kept (the slowest dropped): 56 again.
        let (today, gpe) = (levis(false), levis(true));
        let (t, _, n) = timed_pick_keep(&today, UNREACHED, 60, usize::MAX).unwrap();
        assert_eq!((t / 60, n), (56, 4));
        let (t, _, n) = timed_pick_keep(&gpe, UNREACHED, 60, usize::MAX).unwrap();
        assert_eq!((t / 60, n), (70, 5));
        assert_eq!(timed_pick_keep(&gpe, UNREACHED, 60, 4).unwrap().0 / 60, 56);
        assert_eq!(keep_of(Some(&[0, 4]), 0), usize::MAX);
        assert_eq!(keep_of(Some(&[0, 4]), 1), 4);
    }

    #[test]
    fn timed_values_match_timed_pick_keep() {
        // every drop count, on sawtooths of many headways, walks, the window's edges, and the real case
        let mut cases = vec![levis(false), levis(true), vec![600; 60], vec![UNREACHED; 60]];
        for h in [1, 2, 3, 5, 7, 10, 15, 20, 30, 60] {
            for off in [0, 1, 4] {
                let deps: Vec<i32> = (0..200).map(|k| off + k * h).collect();
                cases.push(sawtooth(&deps, 300, 1200, UNREACHED));
                cases.push(sawtooth(&deps, 300, 1200, 2000));
            }
        }
        let (mut trips, mut copy, mut out) = (Vec::new(), Vec::new(), [0i32; TIMED_RANKS]);
        for (c, t) in cases.iter().enumerate() {
            for direct in [UNREACHED, 2000, 600] {
                let n = timed_values(t, direct, 60, &mut trips, &mut copy, &mut out);
                let full = timed_pick_keep(t, direct, 60, usize::MAX);
                assert_eq!(n, full.map_or(0, |x| x.2), "case {c}");
                if n == 0 {
                    continue;
                }
                for n_ref in 1..=n + 2 {
                    let j = timed_rank(n, n_ref);
                    if j < TIMED_RANKS {
                        let want = timed_pick_keep(t, direct, 60, n_ref).unwrap().0;
                        assert_eq!(out[j], want, "case {c}, direct {direct}, {n} trips against {n_ref}");
                    }
                }
                assert_eq!(out[0], full.unwrap().0);
            }
        }
    }

    #[test]
    fn percentile_index_matches_r5_definition() {
        assert_eq!(percentile_index(60, 50.0), 29);
        assert_eq!(percentile_index(60, 100.0), 59);
        assert_eq!(percentile_index(60, 1.0), 0);
        assert_eq!(percentile_index(1, 50.0), 0);
        assert_eq!(percentile_index(7, 50.0), 3);
    }

    fn reference(
        table: &EgressTable,
        stop_times: &[i32],
        n_it: usize,
        n_stops: usize,
        direct: &[i32],
        prm: PropagationParams,
        pct: f64,
    ) -> Vec<i32> {
        // Literal transcription of the Java loops, for comparison.
        let mut out = vec![];
        for target in 0..direct.len() {
            let mut best = vec![direct[target]; n_it];
            for k in table.offsets[target]..table.offsets[target + 1] {
                let stop = table.stops[k] as usize;
                let secs = table.costs_mm[k] / prm.speed_mm_per_s;
                if secs < prm.egress_limit_s {
                    for it in 0..n_it {
                        let t = stop_times[it * n_stops + stop];
                        if t >= prm.max_travel_time_s || t >= best[it] {
                            continue;
                        }
                        let tt = t + secs;
                        if tt < prm.max_travel_time_s && tt < best[it] {
                            best[it] = tt;
                        }
                    }
                }
            }
            best.sort();
            let s = best[percentile_index(n_it, pct)];
            out.push(if s == UNREACHED { UNREACHED } else { s / 60 });
        }
        out
    }

    /// The click's propagation, from 16-bit rows, gives the i32 loop's minutes (and R5's loops'), over several blocks of
    /// points and percentiles, TIMED among them, on any number of threads.
    #[test]
    fn propagation_on_threads_equals_one_core() {
        let mut x: u64 = 0x2545F4914F6CDD1D;
        let mut rnd = |m: u64| {
            x ^= x << 13;
            x ^= x >> 7;
            x ^= x << 17;
            x % m
        };
        for case in 0..12 {
            let (n_it, n_stops, n_pts) = (60, 1 + rnd(300) as usize, 1 + rnd(5000) as usize);
            let prm = PropagationParams { speed_mm_per_s: 800 + rnd(1000) as i32, egress_limit_s: 60 + rnd(3000) as i32,
                                          max_travel_time_s: 600 + rnd(7000) as i32 };
            let stop_times: Vec<i32> =
                (0..n_it * n_stops).map(|_| if rnd(3) == 0 { UNREACHED } else { rnd(9000) as i32 }).collect();
            let direct: Vec<i32> = (0..n_pts).map(|_| if rnd(2) == 0 { UNREACHED } else { rnd(9000) as i32 }).collect();
            let mut offsets = vec![0];
            let (mut stops, mut costs) = (vec![], vec![]);
            for _ in 0..n_pts {
                for _ in 0..rnd(8) {
                    stops.push(rnd(n_stops as u64) as i32);
                    costs.push(rnd(3_000_000) as i32);
                }
                offsets.push(stops.len());
            }
            let table = EgressTable { offsets, stops, costs_mm: costs };
            let by_stop = stop_major(&stop_times, n_it, n_stops);
            let pcts = [5.0, 50.0, TIMED, 95.0];
            let one = propagate_by_stop(&table, &by_stop, n_it, n_stops, &direct, prm, &pcts);
            assert_eq!(one[1], reference(&table, &stop_times, n_it, n_stops, &direct, prm, 50.0), "case {case}");
            let rows = StopRows::from_times(n_it, n_stops, prm.max_travel_time_s, |s, it| by_stop[s * n_it + it]);
            for threads in [1, 2, 3, 8] {
                assert_eq!(propagate_rows(threads, &table, &rows, &direct, prm, &pcts), one, "case {case}, {threads} threads");
            }
        }
    }

    /// 16-bit sums stop at 65,535 instead of starting again from 0: at the longest limit rows hold, and with walks as
    /// long, the minutes are the 32-bit loop's.
    #[test]
    fn sums_past_16_bits_are_not_reached() {
        let limit = 65_535;
        let prm = PropagationParams { speed_mm_per_s: 1000, egress_limit_s: 60_000, max_travel_time_s: limit };
        let n_it = 60;
        // point k: a walk of 30,000 s from one stop, reached from 60 s under the limit to 60 s over it
        let n_stops = 121;
        let times: Vec<i32> = (0..n_it * n_stops).map(|i| limit - 30_000 - 60 + (i % n_stops) as i32 + (i / n_stops) as i32 % 3).collect();
        let table = EgressTable { offsets: (0..=n_stops).collect(), stops: (0..n_stops as i32).collect(),
                                  costs_mm: vec![30_000_000; n_stops] };
        assert!(fits(&[limit - 1, UNREACHED], &prm) && !fits(&[limit], &prm), "65,535 means not reached");
        for walk in [UNREACHED, limit - 1, 40_000] {
            let direct = vec![walk; n_stops];
            let pcts = [50.0, 5.0, 95.0, TIMED];
            let want = propagate(&table, &times, n_it, n_stops, &direct, prm, &pcts);
            let rows = StopRows::from_times(n_it, n_stops, limit, |s, it| times[it * n_stops + s]);
            assert_eq!(propagate_rows(1, &table, &rows, &direct, prm, &pcts), want, "a walk of {walk} s");
            if walk == UNREACHED {
                let reached = want[0].iter().filter(|&&m| m != UNREACHED).count();
                assert!((50..70).contains(&reached), "{reached} points reached");
            }
        }
    }

    #[test]
    fn branch_free_loop_equals_java_loops_on_random_data() {
        // xorshift PRNG, no dependencies
        let mut x: u64 = 0x9E3779B97F4A7C15;
        let mut rnd = |m: u64| {
            x ^= x << 13;
            x ^= x >> 7;
            x ^= x << 17;
            x % m
        };
        for case in 0..200 {
            let (n_it, n_stops, n_pts) = (
                1 + rnd(70) as usize,
                1 + rnd(40) as usize,
                1 + rnd(30) as usize,
            );
            let prm = PropagationParams {
                speed_mm_per_s: 800 + rnd(1000) as i32,
                egress_limit_s: 60 + rnd(3000) as i32,
                max_travel_time_s: 600 + rnd(7000) as i32,
            };
            let stop_times: Vec<i32> = (0..n_it * n_stops)
                .map(|_| {
                    if rnd(3) == 0 {
                        UNREACHED
                    } else {
                        rnd(9000) as i32
                    }
                })
                .collect();
            let direct: Vec<i32> = (0..n_pts)
                .map(|_| {
                    if rnd(2) == 0 {
                        UNREACHED
                    } else {
                        rnd(9000) as i32
                    }
                })
                .collect();
            let mut offsets = vec![0];
            let (mut stops, mut costs) = (vec![], vec![]);
            for _ in 0..n_pts {
                for _ in 0..rnd(8) {
                    stops.push(rnd(n_stops as u64) as i32);
                    costs.push(rnd(3_000_000) as i32);
                }
                offsets.push(stops.len());
            }
            let table = EgressTable {
                offsets,
                stops,
                costs_mm: costs,
            };
            for pct in [50.0, 5.0, 95.0] {
                let got = propagate(&table, &stop_times, n_it, n_stops, &direct, prm, &[pct]);
                let want = reference(&table, &stop_times, n_it, n_stops, &direct, prm, pct);
                assert_eq!(got[0], want, "case {case} pct {pct}");
            }
            // tagged: the same minutes, and each point's tag is that of an arrival giving its time
            let stop_tags: Vec<i32> = (0..n_it * n_stops).map(|i| 2 + i as i32).collect();
            let (mins, tags) = propagate_tagged(&table, &stop_times, &stop_tags, n_it, n_stops, &direct, prm, 50.0);
            // the click's, from 16-bit rows: the same minutes and the very same tags, whatever the reduction
            let rows = StopRows::from_times(n_it, n_stops, prm.max_travel_time_s, |s, it| stop_times[it * n_stops + s])
                .with_tags(|s, it| stop_tags[it * n_stops + s]);
            let pcts = [95.0, 5.0, TIMED, 50.0];
            assert_eq!(propagate_rows(1, &table, &rows, &direct, prm, &pcts),
                       propagate(&table, &stop_times, n_it, n_stops, &direct, prm, &pcts), "case {case}, rows");
            for pct in pcts {
                assert_eq!(propagate_tagged_rows(1, &table, &rows, &direct, prm, pct),
                           propagate_tagged(&table, &stop_times, &stop_tags, n_it, n_stops, &direct, prm, pct),
                           "case {case}, tagged rows, {pct}");
            }
            let want = propagate(&table, &stop_times, n_it, n_stops, &direct, prm, &[50.0]);
            assert_eq!(mins, want[0], "case {case} tagged");
            for p in 0..n_pts {
                if mins[p] == UNREACHED || tags[p] == 0 {
                    continue;
                }
                let i = (tags[p] - 2) as usize;
                let st = i % n_stops;
                let k = (table.offsets[p]..table.offsets[p + 1]).find(|&k| table.stops[k] as usize == st);
                assert!(k.is_some(), "case {case}: tag from a stop the point cannot reach");
            }
        }
    }

    #[test]
    fn direct_times_overflow_and_same_edge() {
        let link = Linkage {
            edge: vec![4, 4, -1, 6],
            vertex0: vec![1, 1, 0, 2],
            vertex1: vec![2, 2, 0, 3],
            distance0_mm: vec![10_000, 30_000, 0, 5_000],
            distance1_mm: vec![90_000, 70_000, 0, 5_000],
            distance_to_edge_mm: vec![2_000, 4_000, 0, 1_000],
        };
        // vertex 2 unreached; vertex 1 near overflow
        let vt = vec![0, i32::MAX - 5, UNREACHED, 100];
        let got = direct_times(&link, &vt, 1000, 1000, None);
        assert_eq!(got[0], UNREACHED); // i32::MAX - 5 + 12 overflows -> unreachable, other end unreached
        assert_eq!(got[2], UNREACHED); // unlinked
        assert_eq!(got[3], 100 + 5 + 1);
        let o = OriginSplit {
            edge: 4,
            distance0_mm: 20_000,
            distance_to_edge_mm: 3_000,
        };
        let got = direct_times(&link, &vt, 1000, 1000, Some(o));
        assert_eq!(got[0], 3 + 10 + 2);
        assert_eq!(got[1], 3 + 10 + 4);
    }
}
