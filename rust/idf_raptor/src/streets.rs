//! Port of R5's `TransitLayer.buildDistanceTables`: for each transit stop, a
//! WALK `StreetRouter` search from the stop's street vertex minimising
//! distance (mm), limited to 2 km, returning `getReachedVertices()`.
//!
//! R5 semantics reproduced exactly:
//! - an edge is walkable if it carries `ALLOWS_PEDESTRIAN`;
//! - two `LINK` edges in a row are never traversed (`Edge.traverse`), so the
//!   search state is (vertex, last edge was a link);
//! - states beyond the limit are dropped (`distance > limit`);
//! - reached vertices are the to-vertices of states with a back edge: the
//!   origin itself appears only if a path leads back to it.
//!
//! Also the walk search from an origin point (``walk_times``): R5's
//! `StreetRouter` with `DURATION_SECONDS`, as `TravelTimeComputer` runs it for
//! WALK access. Its rules, beyond the above:
//! - an edge takes `ceil(length_m / walk_speed)` seconds (double division,
//!   `BasicTraversalTimeCalculator`), at least 1 s; walking has no turn costs;
//! - states at or beyond the time limit are dropped (`duration >= limit`);
//! - the search starts from the two ends of the origin's edge (`setOrigin`),
//!   whose times the caller computes from the split; both are kept whatever
//!   the limit, and no link rule applies after them (they have no back state).

use crate::on_foot::Spread;
use crate::raptor::Shared;
use std::cmp::Reverse;
use std::collections::hash_map::Entry;
use std::collections::{BinaryHeap, HashMap};
use std::hash::BuildHasherDefault;
use std::sync::atomic::{AtomicUsize, Ordering};

pub const ALLOWS_PEDESTRIAN: i32 = 32768;
pub const LINK: i32 = 16384;
pub const DISTANCE_TABLE_LIMIT_MM: i32 = 2_000_000;

/// Walkable directed edges as CSR over from-vertices. Cloned in O(1): a master network's members share one graph
/// (the web version), each clone walking its member's edges (`for_member`).
#[derive(Clone)]
pub struct WalkGraph {
    offsets: Shared<u32>,
    /// to-vertex << 1 | is_link
    targets: Shared<u32>,
    lengths_mm: Shared<i32>,
    n_vertices: usize,
    /// Per edge, the members of a master network it belongs to (`from_master_pairs`); None: every edge walks.
    masks: Option<Shared<u8>>,
    /// The member this handle walks for (with `masks`).
    member: u32,
}

impl WalkGraph {
    /// From R5's EdgeStore: `from`/`to`/`lengths_mm` per edge pair, `flags`
    /// per directed edge (edge e = pair e >> 1, backward if odd).
    pub fn new(from: &[i32], to: &[i32], lengths_mm: &[i32], flags: &[i32], n_vertices: usize) -> Result<Self, String> {
        let pairs = from.len();
        if to.len() != pairs || lengths_mm.len() != pairs || flags.len() != 2 * pairs {
            return Err("inconsistent edge array lengths".into());
        }
        let ends = |e: usize| {
            let (a, b) = (from[e >> 1], to[e >> 1]);
            if e & 1 == 0 { (a, b) } else { (b, a) }
        };
        Self::build(n_vertices, 2 * pairs, |e| {
            let (a, b) = ends(e);
            (a, b, lengths_mm[e >> 1], flags[e])
        })
    }

    /// From some edge pairs only, as (from, to, length_mm, flag forward, flag
    /// backward): streets loaded block by block. Searches give the same times
    /// as on the full graph to every vertex whose edges are all loaded.
    pub fn from_pairs(pairs: &[(i32, i32, i32, i32, i32)], n_vertices: usize) -> Result<Self, String> {
        Self::build(n_vertices, 2 * pairs.len(), |e| {
            let (a, b, len, f0, f1) = pairs[e >> 1];
            if e & 1 == 0 { (a, b, len, f0) } else { (b, a, len, f1) }
        })
    }

    /// `from_pairs` for a master network's members, which share the pairs loaded: every pair, with its `masks`
    /// entry (the members it belongs to) on both its edges. A handle walks a member's edges (`for_member`): the
    /// graph that member's own pairs make, in the same order.
    pub fn from_master_pairs(pairs: &[(i32, i32, i32, i32, i32)], masks: &[u8], n_vertices: usize) -> Result<Self, String> {
        if masks.len() != pairs.len() {
            return Err("one member mask per pair".into());
        }
        let (mut g, slot) = Self::build_slots(n_vertices, 2 * pairs.len(), true, |e| {
            let (a, b, len, f0, f1) = pairs[e >> 1];
            if e & 1 == 0 { (a, b, len, f0) } else { (b, a, len, f1) }
        })?;
        let mut m = vec![0u8; g.targets.len()];
        for (e, &k) in slot.iter().enumerate() {
            if k != u32::MAX {
                m[k as usize] = masks[e >> 1];
            }
        }
        g.masks = Some(Shared::new(m));
        Ok(g)
    }

    /// This graph as member `member` walks it (O(1): the arrays are shared).
    pub fn for_member(&self, member: u32) -> Self {
        Self { member, ..self.clone() }
    }

    /// Whether edge `k` is walkable for this handle's member (always, without masks).
    #[inline]
    pub(crate) fn allows(&self, k: usize) -> bool {
        self.masks.as_ref().is_none_or(|m| (m[k] >> self.member) & 1 == 1)
    }

    /// CSR over from-vertices of the walkable directed edges `edge(e)` =
    /// (from, to, length_mm, flags), e < n_edges. Lengths are what a walk takes: at least 1 mm.
    fn build(n_vertices: usize, n_edges: usize, edge: impl Fn(usize) -> (i32, i32, i32, i32)) -> Result<Self, String> {
        Ok(Self::build_slots(n_vertices, n_edges, false, edge)?.0)
    }

    /// `build`, and with `slots` each directed edge's slot in the CSR (u32::MAX: not walkable).
    fn build_slots(n_vertices: usize, n_edges: usize, slots: bool, edge: impl Fn(usize) -> (i32, i32, i32, i32))
                   -> Result<(Self, Vec<u32>), String> {
        let mut count = vec![0u32; n_vertices + 1];
        for e in 0..n_edges {
            let (a, b, _, f) = edge(e);
            if f & ALLOWS_PEDESTRIAN != 0 {
                if a < 0 || b < 0 || a as usize >= n_vertices || b as usize >= n_vertices {
                    return Err(format!("edge {e} has a vertex out of range"));
                }
                count[a as usize + 1] += 1;
            }
        }
        for v in 0..n_vertices {
            count[v + 1] += count[v];
        }
        // edges placed in order with each vertex's start as its cursor, then the starts shifted back: one array
        // over the vertices, not two (the web engine rebuilds this graph as street blocks load: 7 MB less at the peak)
        let mut offsets = count;
        let m = offsets[n_vertices] as usize;
        let (mut targets, mut lens) = (vec![0u32; m], vec![0i32; m]);
        let mut slot = if slots { vec![u32::MAX; n_edges] } else { Vec::new() };
        for e in 0..n_edges {
            let (a, b, len, f) = edge(e);
            if f & ALLOWS_PEDESTRIAN != 0 {
                let k = offsets[a as usize] as usize;
                offsets[a as usize] += 1;
                targets[k] = (b as u32) << 1 | (f & LINK != 0) as u32;
                lens[k] = len.max(1); // R5's EdgeStore.traverse: a step always adds something, 1 mm on an edge of length 0
                if slots {
                    slot[e] = k as u32;
                }
            }
        }
        // offsets[v] is now v's end, which is v + 1's start
        offsets.copy_within(0..n_vertices, 1);
        offsets[0] = 0;
        Ok((Self { offsets: Shared::new(offsets), targets: Shared::new(targets), lengths_mm: Shared::new(lens), n_vertices,
                   masks: None, member: 0 }, slot))
    }
}

impl WalkGraph {
    pub fn n_vertices(&self) -> usize {
        self.n_vertices
    }
    /// Vertex v's outgoing edges: indices for `out_edge`.
    pub(crate) fn out_range(&self, v: usize) -> (usize, usize) {
        (self.offsets[v] as usize, self.offsets[v + 1] as usize)
    }
    /// The length (mm) a walk from `a` to its neighbour `b` takes: the shortest walkable edge between them. None: none.
    pub(crate) fn step_mm(&self, a: u32, b: u32) -> Option<i32> {
        let (x, y) = self.out_range(a as usize);
        (x..y).filter(|&k| self.targets[k] >> 1 == b && self.allows(k)).map(|k| self.lengths_mm[k]).min()
    }
    /// Edge k: (to-vertex << 1 | is_link, length mm).
    pub(crate) fn out_edge(&self, k: usize) -> (u32, i32) {
        (self.targets[k], self.lengths_mm[k])
    }
}

/// Walk search from an origin split (R5 `StreetRouter.setOrigin(lat, lon)` +
/// `route()` minimising `DURATION_SECONDS`): seconds to every vertex, UNREACHED
/// (i32::MAX) where not reached. `seeds`: the initial states (vertex, seconds).
pub fn walk_times(g: &WalkGraph, seeds: &[(i32, i32)], speed_m_per_s: f32, limit_s: i32) -> Vec<i32> {
    walk_search::<false>(g, seeds, speed_m_per_s, limit_s, None)
}

/// Where a vertex is (snap.rs, ten-millionths of a degree).
pub type Place<'a> = &'a dyn Fn(u32) -> (i32, i32);

/// Which of two states to have come from when both lead somewhere in the same time: the start (u32::MAX), else the one
/// further south, then west. The same way is drawn whatever the vertices' numbers (the browser numbers them otherwise).
pub(crate) fn before(a: u32, b: u32, place: Place) -> bool {
    let rank = |s: u32| (s != u32::MAX).then(|| (place(s >> 1), s & 1));
    rank(a) < rank(b)
}

/// What `walk_times` did, kept for the trip detail (ticket #75, observability): each search state's best seconds and
/// the state it was reached from (u32::MAX: a seed; `before`, when several do). The same search: `walk_times_traced` is
/// `walk_times` with it. The states reached only: two arrays over the region's took 28 MB more on a small tablet.
pub struct WalkTrace<'a> {
    states: HashMap<u32, (i32, u32), BuildHasherDefault<Spread>>,
    place: Place<'a>,
}

impl<'a> WalkTrace<'a> {
    /// Nothing reached yet, for a search that records as it goes (`walk_search`, fine.rs `Search::run_traced`).
    pub(crate) fn new(place: Place<'a>) -> Self {
        Self { states: HashMap::default(), place }
    }

    /// State `state` reached at `d` from state `from` (u32::MAX: where the search starts), no later than before.
    pub(crate) fn reached(&mut self, state: u32, d: i32, from: u32) {
        match self.states.entry(state) {
            Entry::Vacant(e) => {
                e.insert((d, from));
            }
            Entry::Occupied(mut e) => {
                let (best, known) = *e.get();
                if d < best || (d == best && before(from, known, self.place)) {
                    e.insert((d, from));
                }
            }
        }
    }

    fn at(&self, state: u32) -> i32 {
        self.states.get(&state).map_or(i32::MAX, |s| s.0)
    }

    /// Vertex `v`'s best (seconds, or mm for a distance search). i32::MAX: not reached.
    pub(crate) fn best(&self, v: usize) -> i32 {
        self.at((v as u32) << 1).min(self.at((v as u32) << 1 | 1))
    }

    /// The vertices the search walked from a seed to vertex `v`, by its best state's predecessors. None: not reached.
    pub fn path_to(&self, v: usize) -> Option<Vec<u32>> {
        let (a, b) = ((v as u32) << 1, (v as u32) << 1 | 1);
        let mut st = if self.at(a) <= self.at(b) { a } else { b };
        let mut path = Vec::new();
        while st != u32::MAX {
            path.push(st >> 1);
            st = self.states.get(&st)?.1;
        }
        path.reverse();
        Some(path)
    }
}

/// `walk_times` with its trace (`WalkTrace`): the same seconds, and how each vertex was reached.
pub fn walk_times_traced<'a>(g: &WalkGraph, seeds: &[(i32, i32)], speed_m_per_s: f32, limit_s: i32, place: Place<'a>)
                             -> (Vec<i32>, WalkTrace<'a>) {
    let mut trace = WalkTrace::new(place);
    (walk_search::<true>(g, seeds, speed_m_per_s, limit_s, Some(&mut trace)), trace)
}

/// `walk_times`' search. `TRACED`: each state's seconds and where it comes from kept in `trace` (the trip detail). Not: the
/// map's own search, nothing kept.
fn walk_search<const TRACED: bool>(g: &WalkGraph, seeds: &[(i32, i32)], speed_m_per_s: f32, limit_s: i32,
                                   mut trace: Option<&mut WalkTrace>) -> Vec<i32> {
    // per-edge seconds: (int) ceil((length_mm / 1000.0) / (double) speed), at least 1
    let speed = speed_m_per_s as f64;
    let n = g.n_vertices;
    let (offsets, targets, lengths) = (&g.offsets[..], &g.targets[..], &g.lengths_mm[..]);
    let masks = g.masks.as_deref().map(|m| (&m[..], g.member));
    let mut dist = vec![i32::MAX; 2 * n];
    let mut heap: BinaryHeap<Reverse<(i32, u32)>> = BinaryHeap::new();
    for &(v, t) in seeds {
        if v < 0 || v as usize >= n {
            continue;
        }
        let s = (v as usize) << 1; // not after a link edge
        if t < dist[s] {
            dist[s] = t;
            if let (true, Some(tr)) = (TRACED, trace.as_mut()) {
                tr.reached(s as u32, t, u32::MAX);
            }
            heap.push(Reverse((t, s as u32)));
        }
    }
    while let Some(Reverse((d, state))) = heap.pop() {
        if d > dist[state as usize] {
            continue;
        }
        let v = (state >> 1) as usize;
        let link_before = state & 1 == 1;
        for k in offsets[v] as usize..offsets[v + 1] as usize {
            let next = targets[k];
            if (link_before && next & 1 == 1) || masks.is_some_and(|(m, me)| (m[k] >> me) & 1 == 0) {
                continue;
            }
            let secs = ((lengths[k] as f64 / 1000.0) / speed).ceil() as i64;
            let nd = d as i64 + secs.max(1);
            if nd >= limit_s as i64 {
                continue;
            }
            let nd = nd as i32;
            if let (true, Some(tr)) = (TRACED, trace.as_mut()) {
                tr.reached(next, nd, state);
            }
            if nd < dist[next as usize] {
                dist[next as usize] = nd;
                heap.push(Reverse((nd, next)));
            }
        }
    }
    // each vertex's best state, in place (v reads 2v and 2v + 1, both at or after v): the search's own array, not a
    // second one over the region's vertices (7 MB less at the browser engine's peak, ticket #41)
    for v in 0..n {
        dist[v] = dist[2 * v].min(dist[2 * v + 1]);
    }
    dist.truncate(n);
    dist.shrink_to_fit();
    dist
}

/// `walk_times` for the vertices reached only, in no order: (vertex, seconds). `dist`: 2 x the graph's vertices, all
/// i32::MAX, left so for the next search.
#[cfg(any(not(feature = "wasm"), test))] // the matrices (origin_walks.rs)
pub(crate) fn walk_vertices(g: &WalkGraph, seeds: &[(i32, i32)], speed_m_per_s: f32, limit_s: i32, dist: &mut [i32]) -> Vec<(i32, i32)> {
    let speed = speed_m_per_s as f64;
    let mut heap: BinaryHeap<Reverse<(i32, u32)>> = BinaryHeap::new();
    let mut touched: Vec<u32> = vec![];
    let mut lower = |state: u32, t: i32, heap: &mut BinaryHeap<Reverse<(i32, u32)>>, dist: &mut [i32]| {
        let d = &mut dist[state as usize];
        if t < *d {
            if *d == i32::MAX {
                touched.push(state);
            }
            *d = t;
            heap.push(Reverse((t, state)));
        }
    };
    for &(v, t) in seeds.iter().filter(|s| s.0 >= 0 && (s.0 as usize) < g.n_vertices) {
        lower((v as u32) << 1, t, &mut heap, dist);
    }
    while let Some(Reverse((d, state))) = heap.pop() {
        if d > dist[state as usize] {
            continue;
        }
        let v = (state >> 1) as usize;
        for k in g.offsets[v] as usize..g.offsets[v + 1] as usize {
            let next = g.targets[k];
            if state & next & 1 == 1 || !g.allows(k) {
                continue; // two link edges in a row
            }
            let secs = ((g.lengths_mm[k] as f64 / 1000.0) / speed).ceil() as i64;
            let nd = d as i64 + secs.max(1);
            if nd < limit_s as i64 {
                lower(next, nd as i32, &mut heap, dist);
            }
        }
    }
    let mut out = Vec::with_capacity(touched.len());
    for &s in &touched {
        let (d, other) = (dist[s as usize], dist[s as usize ^ 1]);
        // a vertex with both its states reached: given once, by the first
        if s & 1 == 0 || other == i32::MAX {
            out.push(((s >> 1) as i32, d.min(other)));
        }
    }
    touched.iter().for_each(|&s| dist[s as usize] = i32::MAX);
    out
}

/// Reusable per-thread search state.
pub(crate) struct Search {
    dist: Vec<i32>, // per (vertex, last-edge-was-link) state
    touched: Vec<u32>,
    heap: BinaryHeap<Reverse<(i32, u32)>>,
}

impl Search {
    pub(crate) fn new(n: usize) -> Self {
        Self { dist: vec![i32::MAX; 2 * n], touched: Vec::new(), heap: BinaryHeap::new() }
    }

    fn relax(&mut self, g: &WalkGraph, v: usize, link_before: bool, d: i32, limit: i32) {
        for k in g.offsets[v] as usize..g.offsets[v + 1] as usize {
            let state = g.targets[k];
            if (link_before && state & 1 == 1) || !g.allows(k) {
                continue;
            }
            let nd = d as i64 + g.lengths_mm[k] as i64;
            if nd > limit as i64 {
                continue;
            }
            let nd = nd as i32;
            let s = state as usize;
            if nd < self.dist[s] {
                if self.dist[s] == i32::MAX {
                    self.touched.push(state);
                }
                self.dist[s] = nd;
                self.heap.push(Reverse((nd, state)));
            }
        }
    }

    /// Reached (vertex, distance mm) pairs, sorted by vertex.
    pub(crate) fn run(&mut self, g: &WalkGraph, origin: usize, limit: i32) -> Vec<(i32, i32)> {
        self.relax(g, origin, false, 0, limit);
        while let Some(Reverse((d, state))) = self.heap.pop() {
            if d > self.dist[state as usize] {
                continue;
            }
            self.relax(g, (state >> 1) as usize, state & 1 == 1, d, limit);
        }
        let mut out: Vec<(i32, i32)> = Vec::with_capacity(self.touched.len());
        self.touched.sort_unstable();
        for &s in &self.touched {
            let v = (s >> 1) as i32;
            let d = self.dist[s as usize];
            match out.last_mut() {
                Some(last) if last.0 == v => last.1 = last.1.min(d),
                _ => out.push((v, d)),
            }
        }
        for &s in &self.touched {
            self.dist[s as usize] = i32::MAX;
        }
        self.touched.clear();
        out
    }
}

/// Distance tables from each origin vertex (negative: unlinked, empty table),
/// as CSR: (offsets, vertices, distances mm). Runs on all cores.
pub fn distance_tables(g: &WalkGraph, origins: &[i32], limit_mm: i32) -> (Vec<i64>, Vec<i32>, Vec<i32>) {
    let threads = std::thread::available_parallelism().map_or(1, |n| n.get()).min(origins.len().max(1));
    let next = AtomicUsize::new(0);
    const CHUNK: usize = 64;
    let mut parts: Vec<(usize, Vec<Vec<(i32, i32)>>)> = std::thread::scope(|scope| {
        let handles: Vec<_> = (0..threads)
            .map(|_| {
                scope.spawn(|| {
                    let mut search = Search::new(g.n_vertices);
                    let mut done = Vec::new();
                    loop {
                        let start = next.fetch_add(CHUNK, Ordering::Relaxed);
                        if start >= origins.len() {
                            break;
                        }
                        let tables = origins[start..(start + CHUNK).min(origins.len())]
                            .iter()
                            .map(|&o| if o < 0 || o as usize >= g.n_vertices { Vec::new() } else { search.run(g, o as usize, limit_mm) })
                            .collect();
                        done.push((start, tables));
                    }
                    done
                })
            })
            .collect();
        handles.into_iter().flat_map(|h| h.join().unwrap()).collect()
    });
    parts.sort_unstable_by_key(|p| p.0);
    let total: usize = parts.iter().flat_map(|p| p.1.iter()).map(Vec::len).sum();
    let mut offsets = Vec::with_capacity(origins.len() + 1);
    let (mut vertices, mut dists) = (Vec::with_capacity(total), Vec::with_capacity(total));
    offsets.push(0i64);
    for (_, tables) in parts {
        for t in tables {
            for (v, d) in t {
                vertices.push(v);
                dists.push(d);
            }
            offsets.push(vertices.len() as i64);
        }
    }
    (offsets, vertices, dists)
}

/// Reach curves: for each origin row of whole-minute travel times (NaN = not
/// reached within the cap), the weight (e.g. residents, jobs) reachable within
/// t + 1 minutes ("< t + 1") for t = 0..m. Output (rows, weights, m), row-major.
pub fn reach_curves(times: &[f32], n_points: usize, weights: &[&[f64]], m: usize) -> Vec<f32> {
    let threads = std::thread::available_parallelism().map_or(1, |n| n.get());
    curves(times, n_points, weights, m, threads, |t| if t.is_nan() || t >= m as f32 { m } else { t as usize })
}

/// `reach_curves` from the matrix's bytes (allpairs.UNREACHED, 255: not reached), on `threads` threads.
pub fn reach_curves_u8(times: &[u8], n_points: usize, weights: &[&[f64]], m: usize, threads: usize) -> Vec<f32> {
    curves(times, n_points, weights, m, threads, |t| t as usize)
}

/// The curves from times that `minute` turns into whole minutes, `m` or more: not counted. The weights add up in the
/// points' order: their sums are not exact in floating point, so another order gives other last digits.
fn curves<T: Copy + Sync>(times: &[T], n_points: usize, weights: &[&[f64]], m: usize, threads: usize,
                          minute: impl Fn(T) -> usize + Copy + Send) -> Vec<f32> {
    let rows = times.len() / n_points;
    let w = weights.len();
    let mut out = vec![0f32; rows * w * m];
    let threads = threads.min(rows.max(1));
    let per = rows.div_ceil(threads.max(1)).max(1);
    std::thread::scope(|scope| {
        for (chunk, block) in out.chunks_mut(per * w * m).enumerate() {
            scope.spawn(move || {
                let mut counts = vec![0f64; w * m];
                for (r, dst) in block.chunks_mut(w * m).enumerate() {
                    let row = &times[(chunk * per + r) * n_points..(chunk * per + r + 1) * n_points];
                    counts.iter_mut().for_each(|c| *c = 0.0);
                    for (p, &t) in row.iter().enumerate() {
                        let t = minute(t);
                        if t >= m {
                            continue;
                        }
                        for (k, wk) in weights.iter().enumerate() {
                            counts[k * m + t] += wk[p];
                        }
                    }
                    for k in 0..w {
                        let mut acc = 0f64;
                        for t in 0..m {
                            acc += counts[k * m + t];
                            dst[k * m + t] = acc as f32;
                        }
                    }
                }
            });
        }
    });
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::raptor::tests::Rng;

    /// The trip detail's traced search (ticket #75) is the map's: the same seconds at every vertex on random streets
    /// (gaps, one-way and link edges, two seeds, a limit that binds), and each path it gives, walked again edge by
    /// edge from its seed, takes those seconds, never two link edges in a row.
    #[test]
    fn the_traced_search_is_the_maps_and_its_paths_take_its_seconds() {
        let mut rng = Rng(0x2545F4914F6CDD1D);
        let (mut walked, mut unreached) = (0usize, 0usize);
        let mut dist = vec![];
        for case in 0..200 {
            let (w, h) = (4 + rng.next(12) as i32, 4 + rng.next(12) as i32);
            let n = (w * h) as usize;
            let mut pairs = Vec::new();
            for v in 0..w * h {
                for u in [v + 1, v + w] {
                    if (u == v + 1 && u % w == 0) || u >= w * h || rng.chance(15) {
                        continue; // the grid's edge, or a gap
                    }
                    let link = if rng.chance(10) { LINK } else { 0 };
                    let back = if rng.chance(10) { 0 } else { ALLOWS_PEDESTRIAN | link };
                    pairs.push((v, u, rng.next(200_000) as i32, ALLOWS_PEDESTRIAN | link, back));
                }
            }
            let g = WalkGraph::from_pairs(&pairs, n).unwrap();
            let speed = 1.0 + rng.next(100) as f32 / 100.0;
            let limit = if rng.chance(20) { i32::MAX } else { 60 + rng.next(1800) as i32 };
            let seeds: Vec<(i32, i32)> = (0..2).map(|_| (rng.next(n as u64) as i32, rng.next(60) as i32)).collect();
            let times = walk_times(&g, &seeds, speed, limit);
            let place = |v: u32| (v as i32 / w, v as i32 % w);
            let (traced, trace) = walk_times_traced(&g, &seeds, speed, limit, &place);
            assert_eq!(traced, times, "case {case}");
            // the same town with its corners numbered the other way round: the same ways
            let other = |v: i32| n as i32 - 1 - v;
            let turned: Vec<_> = pairs.iter().rev().map(|&(a, b, mm, f, k)| (other(a), other(b), mm, f, k)).collect();
            let turned = WalkGraph::from_pairs(&turned, n).unwrap();
            let from: Vec<(i32, i32)> = seeds.iter().map(|s| (other(s.0), s.1)).collect();
            let place = |v: u32| (other(v as i32) / w, other(v as i32) % w);
            let (_, again) = walk_times_traced(&turned, &from, speed, limit, &place);
            for v in 0..n {
                let path = again.path_to(other(v as i32) as usize).map(|p| p.into_iter().map(|x| other(x as i32) as u32).collect());
                assert_eq!(trace.path_to(v), path, "case {case}: vertex {v}, by another numbering");
            }
            // the reached vertices alone (origin_walks.rs), on arrays kept from the last search
            dist.resize(2 * n, i32::MAX);
            let mut only: Vec<(i32, i32)> = walk_vertices(&g, &seeds, speed, limit, &mut dist);
            only.sort_unstable();
            let want: Vec<(i32, i32)> = (0..n).filter(|&v| times[v] != i32::MAX).map(|v| (v as i32, times[v])).collect();
            assert_eq!(only, want, "case {case}");
            assert!(dist.iter().all(|&d| d == i32::MAX), "case {case}: not left clean");
            for v in 0..n {
                let Some(path) = trace.path_to(v) else {
                    assert_eq!(times[v], i32::MAX, "case {case}: vertex {v} reached, without a path");
                    unreached += 1;
                    continue;
                };
                assert_eq!(*path.last().unwrap(), v as u32);
                let mut t = seeds.iter().filter(|s| s.0 as u32 == path[0]).map(|s| s.1).min().expect("a path starts at a seed");
                let mut after_link = false;
                for step in path.windows(2) {
                    // at most one edge between two vertices here: the one the search took
                    let (a, b) = g.out_range(step[0] as usize);
                    let (to, mm) = (a..b).map(|k| g.out_edge(k)).find(|e| e.0 >> 1 == step[1]).expect("a step along an edge");
                    assert!(!(after_link && to & 1 == 1), "case {case}: two links in a row");
                    after_link = to & 1 == 1;
                    t += (((mm as f64 / 1000.0) / speed as f64).ceil() as i32).max(1);
                }
                assert_eq!(t, times[v], "case {case}: vertex {v} by {path:?}");
                walked += (path.len() > 1) as usize;
            }
        }
        assert!(walked > 5_000 && unreached > 1_000, "walked {walked}, unreached {unreached}");
    }

    /// An edge of length 0 (a stop exactly on a corner) counts for 1 mm, as in R5.
    #[test]
    fn a_step_takes_a_millimetre_at_least() {
        // 0 -(0 mm)- 1 -(5 mm)- 2 -(0 mm)- 3, R5's distances (EdgeStore.traverse) and the seconds of the time search
        let g = WalkGraph::new(&[0, 1, 2], &[1, 2, 3], &[0, 5, 0], &[ALLOWS_PEDESTRIAN; 6], 4).unwrap();
        let mut got = Search::new(4).run(&g, 0, 1000);
        got.sort_unstable();
        assert_eq!(got, [(0, 2), (1, 1), (2, 6), (3, 7)]); // the start itself: there and back, as R5 times it
        assert_eq!(walk_times(&g, &[(0, 0)], 1.3, 100), [0, 1, 2, 3]);
        assert_eq!(g.step_mm(0, 1), Some(1));
    }

    /// The curves from bytes are those from minutes, to the last digit, weights that don't add up exactly included.
    #[test]
    fn curves_from_bytes_are_the_curves_from_minutes() {
        let mut rng = Rng(0x9E37_79B9_7F4A_7C15);
        let (rows, n, m) = (37, 3000, 120);
        let bytes: Vec<u8> = (0..rows * n).map(|_| if rng.chance(30) { 255 } else { rng.next(125) as u8 }).collect();
        let minutes: Vec<f32> = bytes.iter().map(|&b| if b == 255 { f32::NAN } else { b as f32 }).collect();
        let w: Vec<Vec<f64>> = (0..2).map(|_| (0..n).map(|_| rng.next(100_000) as f64 / 7.0).collect()).collect();
        let w: Vec<&[f64]> = w.iter().map(|x| &x[..]).collect();
        let want = reach_curves(&minutes, n, &w, m);
        assert!(want.iter().any(|&x| x > 1e6));
        for threads in [1, 3, 100] {
            assert_eq!(reach_curves_u8(&bytes, n, &w, m, threads), want);
        }
    }
}
