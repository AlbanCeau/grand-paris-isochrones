//! Egress tables for any points, on demand (the live map's finer isochrones when zoomed in).
//!
//! The grid's egress table is R5's `EgressCostTable`, built once in the JVM. For other points:
//! - `stop_egress`: per stop, R5's 2 km distance search from its street vertex (the stop's
//!   `stopToVertexDistanceTables`, as `streets::distance_tables`), extended to the points by
//!   `LinkedPointSet.extendDistanceTableToPoints` / `distanceToPoint`: for each point linked to an
//!   edge, min over its two ends of (distance to the end vertex + distance along the edge +
//!   distance from the edge), for the points strictly inside the stop's envelope (its fixed-point
//!   coordinates expanded by 2000 m, `GeometryUtils.expandEnvelopeFixed`; the caller gives it).
//! - `split_walks`: from origins linked to an edge (station exits), R5's `StreetRouter` by
//!   distance from `setOrigin` (the edge's two ends at distance{0,1}_mm + distance_to_edge_mm,
//!   kept whatever the limit), then to the points as `LinkedPointSet.timeToPoint` at 1 mm/s
//!   (`propagation::direct_times`): the same-edge rule, else the two ends.
//!
//! Only the vertices at the ends of the points' edges are looked at.

use crate::streets::{WalkGraph, WalkTrace};
use std::cmp::Reverse;
use std::collections::{BinaryHeap, HashMap};
use std::sync::atomic::{AtomicUsize, Ordering};

/// The points' linkage (R5 `LinkedPointSet`: edge -1 = not linked) and coordinates.
pub struct Points<'a> {
    pub edge: &'a [i32],
    pub v0: &'a [i32],
    pub v1: &'a [i32],
    pub d0: &'a [i32],
    pub d1: &'a [i32],
    pub dte: &'a [i32],
    pub lat: &'a [f64],
    pub lon: &'a [f64],
}

/// For each vertex, the (point << 1 | end) whose linked edge ends there.
fn ends_by_vertex(n_vertices: usize, p: &Points) -> (Vec<u32>, Vec<u32>) {
    let mut count = vec![0u32; n_vertices + 1];
    for i in 0..p.edge.len() {
        if p.edge[i] < 0 {
            continue;
        }
        for v in [p.v0[i], p.v1[i]] {
            count[v as usize + 1] += 1;
        }
    }
    for v in 0..n_vertices {
        count[v + 1] += count[v];
    }
    let offsets = count.clone();
    let mut items = vec![0u32; offsets[n_vertices] as usize];
    let mut next = count;
    for i in 0..p.edge.len() {
        if p.edge[i] < 0 {
            continue;
        }
        for (end, v) in [(0u32, p.v0[i]), (1u32, p.v1[i])] {
            items[next[v as usize] as usize] = (i as u32) << 1 | end;
            next[v as usize] += 1;
        }
    }
    (offsets, items)
}

/// Distance search state (as `streets::Search`, with seeds).
pub(crate) struct Search {
    dist: Vec<i32>,
    touched: Vec<u32>,
    heap: BinaryHeap<Reverse<(i32, u32)>>,
}

impl Search {
    pub(crate) fn new(n: usize) -> Self {
        Self { dist: vec![i32::MAX; 2 * n], touched: Vec::new(), heap: BinaryHeap::new() }
    }

    /// `from`: the state it is reached from (u32::MAX: where the search starts), for `trace`.
    fn set(&mut self, state: u32, d: i32, from: u32, trace: Option<&mut WalkTrace>) {
        let s = state as usize;
        if let Some(t) = trace {
            t.reached(state, d, from);
        }
        if d < self.dist[s] {
            if self.dist[s] == i32::MAX {
                self.touched.push(state);
            }
            self.dist[s] = d;
            self.heap.push(Reverse((d, state)));
        }
    }

    /// Reached (vertex, mm), sorted by vertex. `seeds`: initial states (vertex, mm), no link rule after
    /// them; `origin`: a vertex to start from at 0 without reporting it (a stop's table), or none.
    pub(crate) fn run(&mut self, g: &WalkGraph, origin: Option<usize>, seeds: &[(i32, i32)], limit: i32) -> Vec<(i32, i32)> {
        self.run_traced(g, origin, seeds, limit, None)
    }

    /// `run`, keeping how each vertex was reached in `trace` (the trip detail's walk at the end, doors.rs
    /// `stop_median_walk`). None: the tables' own search, nothing kept.
    pub(crate) fn run_traced(&mut self, g: &WalkGraph, origin: Option<usize>, seeds: &[(i32, i32)], limit: i32,
                             mut trace: Option<&mut WalkTrace>) -> Vec<(i32, i32)> {
        if let Some(o) = origin {
            self.relax(g, o, false, 0, limit, u32::MAX, trace.as_deref_mut());
        }
        for &(v, d) in seeds {
            if v >= 0 {
                self.set((v as u32) << 1, d, u32::MAX, trace.as_deref_mut());
            }
        }
        while let Some(Reverse((d, state))) = self.heap.pop() {
            if d > self.dist[state as usize] {
                continue;
            }
            self.relax(g, (state >> 1) as usize, state & 1 == 1, d, limit, state, trace.as_deref_mut());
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

    #[allow(clippy::too_many_arguments)]
    fn relax(&mut self, g: &WalkGraph, v: usize, link_before: bool, d: i32, limit: i32, from: u32,
             mut trace: Option<&mut WalkTrace>) {
        let (a, b) = g.out_range(v);
        for k in a..b {
            let (state, len) = g.out_edge(k);
            if (link_before && state & 1 == 1) || !g.allows(k) {
                continue;
            }
            let nd = d as i64 + len as i64;
            if nd > limit as i64 {
                continue;
            }
            self.set(state, nd as i32, from, trace.as_deref_mut());
        }
    }
}

/// Runs `work(origin index, search)` over the origins on all cores, in place on a single one (the browser has no threads);
/// returns its outputs in order.
pub(crate) fn parallel<T: Send>(n_vertices: usize, n: usize, work: impl Fn(usize, &mut Search) -> T + Sync) -> Vec<T> {
    let threads = crate::raptor::n_threads().min(n.max(1));
    if threads == 1 {
        let mut search = Search::new(n_vertices);
        return (0..n).map(|i| work(i, &mut search)).collect();
    }
    let next = AtomicUsize::new(0);
    let mut parts: Vec<(usize, T)> = std::thread::scope(|scope| {
        let handles: Vec<_> = (0..threads)
            .map(|_| {
                scope.spawn(|| {
                    let mut search = Search::new(n_vertices);
                    let mut done = Vec::new();
                    loop {
                        let i = next.fetch_add(1, Ordering::Relaxed);
                        if i >= n {
                            break;
                        }
                        done.push((i, work(i, &mut search)));
                    }
                    done
                })
            })
            .collect();
        handles.into_iter().flat_map(|h| h.join().unwrap()).collect()
    });
    parts.sort_unstable_by_key(|p| p.0);
    parts.into_iter().map(|p| p.1).collect()
}

/// Best (point, cost) per point of one origin's candidates.
fn best_per_point(mut c: Vec<(u32, i32)>) -> Vec<(u32, i32)> {
    c.sort_unstable();
    c.dedup_by_key(|x| x.0); // sorted by (point, cost): the first of each point is its least
    c
}

/// Stops' egress costs (mm) to the points: (point, stop index into `origins`, cost) triples.
/// `envs[i]`: stop i's envelope in floating degrees (min lat, max lat, min lon, max lon).
pub fn stop_egress(g: &WalkGraph, origins: &[i32], envs: &[[f64; 4]], limit_mm: i32, p: &Points)
                   -> Vec<(u32, u32, i32)> {
    let (offsets, items) = ends_by_vertex(g.n_vertices(), p);
    let per = parallel(g.n_vertices(), origins.len(), |i, search| {
        let o = origins[i];
        if o < 0 {
            return Vec::new();
        }
        let [lat0, lat1, lon0, lon1] = envs[i];
        let mut cand = Vec::new();
        for (v, d) in search.run(g, Some(o as usize), &[], limit_mm) {
            for &it in &items[offsets[v as usize] as usize..offsets[v as usize + 1] as usize] {
                let q = (it >> 1) as usize;
                if !(p.lat[q] < lat1 && p.lat[q] > lat0 && p.lon[q] < lon1 && p.lon[q] > lon0) {
                    continue;
                }
                let along = if it & 1 == 0 { p.d0[q] } else { p.d1[q] };
                let c = d as i64 + along as i64 + p.dte[q] as i64;
                if c < i32::MAX as i64 {
                    cand.push((q as u32, c as i32));
                }
            }
        }
        best_per_point(cand)
    });
    per.into_iter().enumerate().flat_map(|(i, v)| v.into_iter().map(move |(q, c)| (q, i as u32, c))).collect()
}

/// Walks (mm) from origins linked to edges (station exits: `edge`, `v0`, `v1`, `d0`, `d1`, `dte` per
/// origin, edge -1 = not linked) to the points, those within `limit_mm`: (point, origin, mm) triples.
#[allow(clippy::too_many_arguments)]
pub fn split_walks(g: &WalkGraph, edge: &[i32], v0: &[i32], v1: &[i32], d0: &[i32], d1: &[i32], dte: &[i32],
                   limit_mm: i32, p: &Points) -> Vec<(u32, u32, i32)> {
    let (offsets, items) = ends_by_vertex(g.n_vertices(), p);
    let mut on_edge: HashMap<i32, Vec<u32>> = HashMap::new();
    for q in 0..p.edge.len() {
        if p.edge[q] >= 0 {
            on_edge.entry(p.edge[q]).or_default().push(q as u32);
        }
    }
    let per = parallel(g.n_vertices(), edge.len(), |i, search| {
        if edge[i] < 0 {
            return Vec::new();
        }
        // setOrigin: the two ends of the origin's edge; the search stops at the limit
        let seeds = [(v1[i], d1[i].wrapping_add(dte[i])), (v0[i], d0[i].wrapping_add(dte[i]))];
        let mut cand = Vec::new();
        for (v, d) in search.run(g, None, &seeds, limit_mm) {
            for &it in &items[offsets[v as usize] as usize..offsets[v as usize + 1] as usize] {
                let q = (it >> 1) as usize;
                if p.edge[q] == edge[i] {
                    continue; // same edge: below
                }
                let along = if it & 1 == 0 { p.d0[q] } else { p.d1[q] };
                let c = (d as i64 + along as i64 + p.dte[q] as i64).min(i32::MAX as i64) as i32;
                if c <= limit_mm {
                    cand.push((q as u32, c));
                }
            }
        }
        for &q in on_edge.get(&edge[i]).map(Vec::as_slice).unwrap_or(&[]) {
            let q = q as usize; // direct_times' same-edge rule, at 1 mm/s
            let c = dte[i].wrapping_add((d0[i] - p.d0[q]).wrapping_abs()).wrapping_add(p.dte[q]);
            if (0..=limit_mm).contains(&c) {
                cand.push((q as u32, c));
            }
        }
        best_per_point(cand)
    });
    per.into_iter().enumerate().flat_map(|(i, v)| v.into_iter().map(move |(q, c)| (q, i as u32, c))).collect()
}

/// Station exits for `egress_points`: the exits' linkage (as `split_walks`) and, per exit, the
/// stops leaving through it with the traversal (mm), CSR (`offsets`, `stops`, `mm`).
pub struct Exits<'a> {
    pub edge: &'a [i32],
    pub v0: &'a [i32],
    pub v1: &'a [i32],
    pub d0: &'a [i32],
    pub d1: &'a [i32],
    pub dte: &'a [i32],
    pub offsets: &'a [usize],
    pub stops: &'a [i32],
    pub mm: &'a [i64],
}

/// The whole egress table of the points, CSR by point, stops ascending (as the bundle's grid table:
/// R5's EgressCostTable, then `stations.egress_table_with_exits`): `stop_egress` from the stops
/// (`origins`, their ids `stop_ids`), except the stops in `exit_stops` (sorted), which are re-costed
/// as the min over their exits of traversal + `split_walks` from the exit (within `limit_mm`).
#[allow(clippy::too_many_arguments)]
pub fn egress_points(g: &WalkGraph, origins: &[i32], stop_ids: &[i32], envs: &[[f64; 4]], exits: Option<&Exits>,
                     exit_stops: &[i32], limit_mm: i32, p: &Points) -> (Vec<i64>, Vec<i32>, Vec<i32>) {
    let n = p.edge.len();
    let mut trip: Vec<(u32, i32, i64)> = stop_egress(g, origins, envs, limit_mm, p)
        .into_iter()
        .map(|(q, i, c)| (q, stop_ids[i as usize], c as i64))
        .filter(|t| exit_stops.binary_search(&t.1).is_err())
        .collect();
    if let Some(e) = exits {
        for (q, i, w) in split_walks(g, e.edge, e.v0, e.v1, e.d0, e.d1, e.dte, limit_mm, p) {
            let i = i as usize;
            for k in e.offsets[i]..e.offsets[i + 1] {
                trip.push((q, e.stops[k], e.mm[k] + w as i64));
            }
        }
    }
    // bucket by point (counting sort), then per point: stops ascending, the least cost of each
    let mut counts = vec![0usize; n + 1];
    for t in &trip {
        counts[t.0 as usize + 1] += 1;
    }
    for i in 0..n {
        counts[i + 1] += counts[i];
    }
    let mut buck: Vec<(i32, i64)> = vec![(0, 0); trip.len()];
    let mut next = counts.clone();
    for t in trip {
        buck[next[t.0 as usize]] = (t.1, t.2);
        next[t.0 as usize] += 1;
    }
    let chunk = n.div_ceil(crate::raptor::n_threads()).max(1);
    let parts: Vec<Vec<Vec<(i32, i64)>>> = std::thread::scope(|sc| {
        let hs: Vec<_> = (0..n).step_by(chunk).map(|start| {
            let (buck, counts) = (&buck, &counts);
            sc.spawn(move || {
                (start..(start + chunk).min(n)).map(|q| {
                    let mut v = buck[counts[q]..counts[q + 1]].to_vec();
                    v.sort_unstable();
                    v.dedup_by_key(|x| x.0);
                    v
                }).collect()
            })
        }).collect();
        hs.into_iter().map(|h| h.join().unwrap()).collect()
    });
    let mut offsets = Vec::with_capacity(n + 1);
    let (mut stops, mut costs) = (Vec::new(), Vec::new());
    offsets.push(0i64);
    for v in parts.into_iter().flatten() {
        for (s, c) in v {
            stops.push(s);
            costs.push(c.min(i32::MAX as i64) as i32);
        }
        offsets.push(stops.len() as i64);
    }
    (offsets, stops, costs)
}

// ---- the same minutes without egress tables (the web version) ---------------------------------

/// Where the walk searches start (`search_minutes`): stops by street vertex (their ids, their
/// envelopes as `stop_egress`) and station exits (as `egress_points`).
pub struct Sources<'a> {
    pub vertex: &'a [i32],
    pub stop_id: &'a [i32],
    pub envs: &'a [[f64; 4]],
    pub exits: Option<&'a Exits<'a>>,
}

/// The propagation's rules (`propagation::propagate`).
#[derive(Clone, Copy)]
pub struct Rules {
    pub speed_mm_per_s: i32,
    pub egress_limit_s: i32,
    pub max_travel_time_s: i32,
    pub percentile: f64,
    pub limit_mm: i32,
    /// Seconds between the departures of `stop_times`' rows (latest first).
    pub step_s: i32,
}

/// A label: key = arrival at the origin stop (s) * speed + cost (mm), so key / speed is the
/// time a point would get; `walk`: mm walked since the stop's vertex or the exit (bound by the
/// 2 km limit); `cost`: the egress cost so far (walk, plus the traversal for an exit: bound by
/// the egress time limit); `origin`: source stop index, or n_stops + exit index.
#[derive(Clone, Copy, PartialEq)]
struct Label {
    key: i64,
    walk: i32,
    cost: i32,
    origin: u32,
}

/// When a label can stand for another (`Dom::dominates`): the rules a point applies to a label
/// differ by origin (a stop's: its 2 km walk counted to the street vertex, its envelope; an
/// exit's: the walk counted to the point, not along its own edge), so a label only drops another
/// where it is valid at every point the other is.
struct Dom<'a> {
    near: Option<&'a Near<'a>>,
    envs: &'a [[f64; 4]],
    /// labels below this origin are stops', the others exits'
    n_stop_origins: u32,
    limit_mm: i64,
    /// the egress time limit in mm (secs < limit: cost < egress_mm rounded up to whole seconds)
    egress_mm: i64,
    /// What a point adds to its edge end's label (along the edge plus the link), at most, by where
    /// that end lies: a grid over the ends (fixed degrees: lat0, lon0, cell height, width), [i0][i1][j0][j1]
    /// the most over cells i0..=i1, j0..=j1
    range_max: Vec<u32>,
    grid: [f64; 4],
    /// the points' box (fixed degrees: min lat, max lat, min lon, max lon)
    points: [f64; 4],
    /// (time, walk, cost) only, whatever the origins' rules
    plain: bool,
    /// The timed rider (`RiderInputs`): each origin's stop, and the speed. A point takes the label with the least
    /// whole second and, among equal ones, the least stop (the egress table's first entry, `rider::point_minutes`),
    /// so a label only drops another of a lesser stop when it is a whole second earlier wherever both reach.
    rider_stops: Option<&'a [i32]>,
    speed: i64,
}

const CELLS: usize = 16;

/// For a CELLS x CELLS grid of values, the most over every range of cells ([i0][i1][j0][j1]).
fn range_max<T: Copy + Ord>(cells: &[T], least: T) -> Vec<T> {
    let mut out = vec![least; CELLS.pow(4)];
    for i0 in 0..CELLS {
        for i1 in i0..CELLS {
            for j0 in 0..CELLS {
                let mut m = least;
                for j1 in j0..CELLS {
                    for i in i0..=i1 {
                        m = m.max(cells[i * CELLS + j1]);
                    }
                    out[((i0 * CELLS + i1) * CELLS + j0) * CELLS + j1] = m;
                }
            }
        }
    }
    out
}

/// Per range of cells of `Dom`'s grid (the points' edge ends), the key from which a label at an end
/// there betters no point: from the last row, as a point's time of day only gets earlier.
struct Late {
    range_max: Vec<i64>,
}

impl<'a> Dom<'a> {
    fn new(near: Option<&'a Near<'a>>, envs: &'a [[f64; 4]], ns: usize, r: &Rules, p: &Points, plain: bool) -> Self {
        let mut dom = Dom { near, envs, n_stop_origins: ns as u32, limit_mm: r.limit_mm as i64,
                            egress_mm: r.egress_limit_s as i64 * r.speed_mm_per_s as i64, range_max: Vec::new(),
                            grid: [0.0; 4], points: [f64::MAX, f64::MIN, f64::MAX, f64::MIN],
                            plain, rider_stops: None, speed: r.speed_mm_per_s as i64 };
        let Some(n) = near else { return dom };
        let (mut y0, mut y1, mut x0, mut x1) = (f64::MAX, f64::MIN, f64::MAX, f64::MIN);
        let pb = &mut dom.points;
        for q in 0..p.edge.len() {
            if p.edge[q] < 0 {
                continue;
            }
            let (y, x) = (p.lat[q] * 1e7, p.lon[q] * 1e7);
            *pb = [pb[0].min(y), pb[1].max(y), pb[2].min(x), pb[3].max(x)];
            for v in [p.v0[q] as usize, p.v1[q] as usize] {
                let (y, x) = (n.lat[v] as f64, n.lon[v] as f64);
                (y0, y1, x0, x1) = (y0.min(y), y1.max(y), x0.min(x), x1.max(x));
            }
        }
        let grid = [y0, x0, ((y1 - y0) / CELLS as f64).max(1.0), ((x1 - x0) / CELLS as f64).max(1.0)];
        let mut cells = vec![0i64; CELLS * CELLS];
        for q in 0..p.edge.len() {
            if p.edge[q] < 0 {
                continue;
            }
            for (v, along) in [(p.v0[q] as usize, p.d0[q]), (p.v1[q] as usize, p.d1[q])] {
                let (i, j) = Self::cell(&grid, n.lat[v] as f64, n.lon[v] as f64);
                let c = &mut cells[i * CELLS + j];
                *c = (*c).max(along as i64 + p.dte[q] as i64);
            }
        }
        let range_max = range_max(&cells.iter().map(|&c| c.min(u32::MAX as i64) as u32).collect::<Vec<_>>(), 0);
        dom.range_max = range_max;
        dom.grid = grid;
        dom
    }

    fn cell(grid: &[f64; 4], y: f64, x: f64) -> (usize, usize) {
        let i = ((y - grid[0]) / grid[2]).floor().clamp(0.0, (CELLS - 1) as f64) as usize;
        let j = ((x - grid[1]) / grid[3]).floor().clamp(0.0, (CELLS - 1) as f64) as usize;
        (i, j)
    }

    /// The edge ends a label at `v` with `walk` might reach: a box holding them (fixed degrees: min
    /// lat, max lat, min lon, max lon) and its cells (i0, i1, j0, j1); None: none.
    #[inline]
    fn end_cells(&self, n: &Near, v: usize, walk: i32) -> Option<([f64; 4], [usize; 4])> {
        let (y, x) = (n.lat[v] as f64, n.lon[v] as f64);
        let g = &self.grid;
        let left = (self.limit_mm - walk as i64 + 5_000) as f64;
        let (ry, rx) = (left / n.mm_lat + 20.0, left / n.mm_lon + 20.0); // fixed units, rounded out
        let ends = [(y - ry).max(g[0]), (y + ry).min(g[0] + g[2] * CELLS as f64),
                    (x - rx).max(g[1]), (x + rx).min(g[1] + g[3] * CELLS as f64)];
        if ends[0] > ends[1] || ends[2] > ends[3] {
            return None;
        }
        let (i0, j0) = Self::cell(g, ends[0], ends[2]);
        let (i1, j1) = Self::cell(g, ends[1], ends[3]);
        Some((ends, [i0, i1, j0, j1]))
    }

    /// The points a label at `v` with `walk` might reach (fixed degrees: min lat, max lat, min lon,
    /// max lon, a box holding them all; None: none) and the most any of them adds to its edge end:
    /// the edge ends within the walk left, and the points within their extra of those.
    fn reach(&self, n: &Near, v: usize, walk: i32) -> Option<([f64; 4], i64)> {
        let (ends, [i0, i1, j0, j1]) = self.end_cells(n, v, walk)?;
        let e = self.range_max[((i0 * CELLS + i1) * CELLS + j0) * CELLS + j1] as i64;
        let (ey, ex) = ((e + 5_000) as f64 / n.mm_lat + 20.0, (e + 5_000) as f64 / n.mm_lon + 20.0);
        let p = &self.points;
        let b = [(ends[0] - ey).max(p[0]), (ends[1] + ey).min(p[1]), (ends[2] - ex).max(p[2]), (ends[3] + ex).min(p[3])];
        (b[0] <= b[1] && b[2] <= b[3]).then_some((b, e))
    }

    /// Does `a` at vertex `v` stand for `b`: valid wherever `b` is, never later?
    fn dominates(&self, a: &Label, b: &Label, v: usize) -> bool {
        if a.key > b.key || a.walk > b.walk {
            return false;
        }
        if let Some(st) = self.rider_stops {
            if a.key + self.speed > b.key && st[a.origin as usize] > st[b.origin as usize] {
                return false; // the same whole second somewhere, and b's stop first
            }
        }
        if self.plain {
            return a.cost <= b.cost;
        }
        if a.origin == b.origin {
            return a.cost <= b.cost; // the same rules at every point (a stop's cost is its walk)
        }
        let (a_stop, b_stop) = (a.origin < self.n_stop_origins, b.origin < self.n_stop_origins);
        let Some(n) = self.near else { return false };
        let Some((bx, e)) = self.reach(n, v, b.walk) else { return true }; // b reaches no point
        if a_stop {
            // the cost is the walk (no worse than b's); a's envelope must hold every point b can reach
            let env = &self.envs[a.origin as usize];
            return env[0] * 1e7 < bx[0] && bx[1] < env[1] * 1e7 && env[2] * 1e7 < bx[2] && bx[3] < env[3] * 1e7;
        }
        // a is an exit's: its walk must leave room for the point's extra where b's (a stop's) needn't
        if b_stop && a.walk as i64 + e > b.walk as i64 {
            return false;
        }
        // its cost: no more than b's, or never over the limit (traversal + the whole walk)
        a.cost <= b.cost || (a.cost - a.walk) as i64 + self.limit_mm < self.egress_mm
    }
}

/// A lower bound on the walk from a vertex to the points: the straight line to the box of the
/// points' edge ends (vertex coordinates in fixed degrees), shortened for safety (a street is never
/// shorter than the straight line between its ends; the margin covers rounded coordinates).
pub struct Near<'a> {
    pub lat: &'a [i32],
    pub lon: &'a [i32],
    bx: [i32; 4],
    mm_lat: f64,
    mm_lon: f64,
}

impl<'a> Near<'a> {
    pub fn new(lat: &'a [i32], lon: &'a [i32], p: &Points) -> Self {
        let mut bx = [i32::MAX, i32::MIN, i32::MAX, i32::MIN];
        for q in 0..p.edge.len() {
            if p.edge[q] < 0 {
                continue;
            }
            for v in [p.v0[q] as usize, p.v1[q] as usize] {
                bx = [bx[0].min(lat[v]), bx[1].max(lat[v]), bx[2].min(lon[v]), bx[3].max(lon[v])];
            }
        }
        let north = (bx[1].abs().max(bx[0].abs()) as f64 / 1e7 + 0.05).to_radians();
        // mm per fixed unit (1e-7 degree): 111 km a degree of latitude, less than the spherical 111.2
        Self { lat, lon, bx, mm_lat: 11.1, mm_lon: 11.1 * north.cos() }
    }

    #[inline]
    fn bound_mm(&self, v: usize) -> i64 {
        let (y, x) = (self.lat[v], self.lon[v]);
        let dy = (self.bx[0] - y).max(y - self.bx[1]).max(0) as f64 * self.mm_lat;
        let dx = (self.bx[2] - x).max(x - self.bx[3]).max(0) as f64 * self.mm_lon;
        ((dx * dx + dy * dy).sqrt() * 0.995) as i64 - 5_000
    }
}

type HeapEntry = (i64, i32, i32, u32, u32);

/// Pareto labels per search state, reused across minutes.
struct Labels {
    slot: Vec<u32>,
    lists: Vec<Vec<Label>>,
    touched: Vec<u32>,
    /// (key, walk, cost, origin, state)
    heap: BinaryHeap<Reverse<HeapEntry>>,
    /// per vertex, `Near::bound_mm` once computed (i64::MIN: not yet)
    bound: Vec<i64>,
}

impl Labels {
    fn new(n_states: usize) -> Self {
        Self { slot: vec![u32::MAX; n_states], lists: Vec::new(), touched: Vec::new(), heap: BinaryHeap::new(),
               bound: vec![i64::MIN; n_states / 2] }
    }

    fn list(&self, state: usize) -> &[Label] {
        match self.slot[state] {
            u32::MAX => &[],
            k => &self.lists[k as usize],
        }
    }

    fn add(&mut self, state: u32, l: Label, dom: &Dom) {
        let s = state as usize;
        if self.slot[s] == u32::MAX {
            let k = self.touched.len();
            if k == self.lists.len() {
                self.lists.push(Vec::new());
            }
            self.slot[s] = k as u32;
            self.touched.push(state);
        }
        let v = s >> 1;
        let list = &mut self.lists[self.slot[s] as usize];
        if list.iter().any(|o| dom.dominates(o, &l, v)) {
            return;
        }
        list.retain(|o| !dom.dominates(&l, o, v));
        list.push(l);
        self.heap.push(Reverse((l.key, l.walk, l.cost, l.origin, state)));
    }

    fn clear(&mut self) {
        for (k, &s) in self.touched.iter().enumerate() {
            self.slot[s as usize] = u32::MAX;
            self.lists[k].clear();
        }
        self.touched.clear();
        self.heap.clear();
    }

    /// From `state`'s vertex with `l` (no link rule after it if `link_before` is false).
    #[allow(clippy::too_many_arguments)]
    fn relax(&mut self, g: &WalkGraph, v: usize, link_before: bool, l: Label, limit_mm: i32, key_limit: i64, dom: &Dom,
             late: Option<&Late>) {
        let (a, b) = g.out_range(v);
        for k in a..b {
            let (state, len) = g.out_edge(k);
            if (link_before && state & 1 == 1) || !g.allows(k) {
                continue;
            }
            let walk = l.walk as i64 + len as i64;
            let key = l.key + len as i64;
            if walk > limit_mm as i64 || key >= key_limit {
                continue;
            }
            if let Some(n) = dom.near {
                let u = (state >> 1) as usize;
                if self.bound[u] == i64::MIN {
                    self.bound[u] = n.bound_mm(u);
                }
                if walk + self.bound[u] > limit_mm as i64 {
                    continue; // can't reach a point within the limit
                }
                if let Some(late) = late {
                    match dom.end_cells(n, u, walk as i32) {
                        Some((_, [i0, i1, j0, j1])) if key < late.range_max[((i0 * CELLS + i1) * CELLS + j0) * CELLS + j1] => {}
                        _ => continue, // too late for every point it can reach
                    }
                }
            }
            self.add(state, Label { key, walk: walk as i32, cost: (l.cost as i64 + len as i64).min(i32::MAX as i64) as i32, origin: l.origin }, dom);
        }
    }

    /// Settles the labels below `stop_key` (the others wait in the heap, for a later row).
    fn run(&mut self, g: &WalkGraph, limit_mm: i32, key_limit: i64, dom: &Dom, stop_key: i64, late: Option<&Late>) {
        while let Some(&Reverse((key, walk, cost, origin, state))) = self.heap.peek() {
            if key >= stop_key {
                break;
            }
            self.heap.pop();
            let l = Label { key, walk, cost, origin };
            if !self.list(state as usize).contains(&l) {
                continue; // dominated since
            }
            self.relax(g, (state >> 1) as usize, state & 1 == 1, l, limit_mm, key_limit, dom, late);
        }
    }
}

/// Whole minutes to the points at the percentile (UNREACHED kept), as `propagation::propagate`
/// gives them from the points' egress table (`egress_points`), without building the table: for
/// each departure minute one walk search from all the sources at once, each started at its
/// arrival that minute, with Pareto labels (time, walk, cost) so that the per-stop limits (the
/// 2 km walk, the egress time limit) keep their meaning. `stop_times`: [minute][stop] (s);
/// `direct`: the click's walk to each point (s); `coords`: vertex coordinates (fixed degrees), to
/// drop the labels that can't reach a point (same answer).
///
/// A label drops another that is no earlier, walked no less and cost no less (`Dom`): sound where
/// both obey the same rules at the points, which a stop's and an exit's don't quite (a stop's walk
/// is counted to the street vertex and its points must lie in its envelope, an exit's walk to the
/// point). So the points where a label better than the answer was not valid there (a dropped one
/// might have been) are routed again, alone, with the rules in the dominance.
#[allow(clippy::too_many_arguments)]
pub fn search_minutes(g: &WalkGraph, src: &Sources, exit_stops: &[i32], p: &Points, stop_times: &[i32], n_it: usize,
                      n_stops: usize, direct: &[i32], r: Rules, coords: Option<(&[i32], &[i32])>) -> Vec<i32> {
    let mut m = MinutesSearch::new(g, src, exit_stops, p, n_it, n_stops, r);
    loop {
        if let Some(x) = m.advance(g, src, exit_stops, p, stop_times, n_it, n_stops, direct, r, coords, &mut || true) {
            return x;
        }
    }
}

/// `search_minutes` for the timed rider (rider.rs, ticket #60): `stop_times` are the planner's, `rd` the rider's
/// along the same plans. Its map at the points as `rider::rider_minutes` gives it from their egress table
/// (`egress_points`): whole minutes by rank ([rank][point], 255 not reached) and each point's trip count.
#[allow(clippy::too_many_arguments)]
pub fn search_rider_minutes(g: &WalkGraph, src: &Sources, exit_stops: &[i32], p: &Points, stop_times: &[i32], n_it: usize,
                            n_stops: usize, direct: &[i32], r: Rules, coords: Option<(&[i32], &[i32])>, rd: &RiderInputs)
                            -> (Vec<u8>, Vec<u8>) {
    let mut m = MinutesSearch::new_rider(g, src, exit_stops, p, n_it, n_stops, r);
    loop {
        if let Some(x) = m.advance_rider(g, src, exit_stops, p, stop_times, n_it, n_stops, direct, r, coords, rd, &mut || true) {
            return x;
        }
    }
}

/// Points owned (`search_minutes`' points routed again).
pub struct OwnedPoints {
    pub edge: Vec<i32>,
    pub v0: Vec<i32>,
    pub v1: Vec<i32>,
    pub d0: Vec<i32>,
    pub d1: Vec<i32>,
    pub dte: Vec<i32>,
    pub lat: Vec<f64>,
    pub lon: Vec<f64>,
}

impl OwnedPoints {
    pub fn view(&self) -> Points<'_> {
        Points { edge: &self.edge, v0: &self.v0, v1: &self.v1, d0: &self.d0, d1: &self.d1, dte: &self.dte, lat: &self.lat, lon: &self.lon }
    }

    /// Some of `p`'s points.
    pub fn pick(p: &Points, which: &[usize]) -> Self {
        let i = |a: &[i32]| -> Vec<i32> { which.iter().map(|&q| a[q]).collect() };
        let f = |a: &[f64]| -> Vec<f64> { which.iter().map(|&q| a[q]).collect() };
        OwnedPoints { edge: i(p.edge), v0: i(p.v0), v1: i(p.v1), d0: i(p.d0), d1: i(p.d1), dte: i(p.dte), lat: f(p.lat), lon: f(p.lon) }
    }
}

/// `search_minutes` a few rows at a time (`advance`), the same inputs at every call: to share one
/// thread with other work (the web version's worker).
pub struct MinutesSearch {
    plain: Rows,
    /// the points routed again: their indices, themselves, their direct walks, their rows
    again: Option<(Vec<usize>, OwnedPoints, Vec<i32>, Rows)>,
    rider: bool,
}

impl MinutesSearch {
    #[allow(clippy::too_many_arguments)]
    pub fn new(g: &WalkGraph, src: &Sources, exit_stops: &[i32], p: &Points, n_it: usize, n_stops: usize, r: Rules) -> Self {
        MinutesSearch { plain: Rows::new(g, src, exit_stops, p, n_it, n_stops, &r, false, false), again: None, rider: false }
    }

    /// The timed rider's (`advance_rider`): `stop_times` are then the planner's.
    #[allow(clippy::too_many_arguments)]
    pub fn new_rider(g: &WalkGraph, src: &Sources, exit_stops: &[i32], p: &Points, n_it: usize, n_stops: usize, r: Rules)
                     -> Self {
        MinutesSearch { plain: Rows::new(g, src, exit_stops, p, n_it, n_stops, &r, false, true), again: None, rider: true }
    }

    /// Runs the rows, then those of the points routed again, until done (true: their times in `self.plain`) or `more`
    /// says stop.
    #[allow(clippy::too_many_arguments)]
    fn rows_done(&mut self, g: &WalkGraph, src: &Sources, exit_stops: &[i32], p: &Points, stop_times: &[i32], n_it: usize,
                 n_stops: usize, direct: &[i32], r: Rules, coords: Option<(&[i32], &[i32])>, ridden: Option<&RiderInputs>,
                 more: &mut dyn FnMut() -> bool) -> bool {
        if !self.plain.advance(g, src, p, stop_times, n_it, n_stops, direct, r, coords, ridden, more) {
            return false;
        }
        if self.again.is_none() {
            let which: Vec<usize> = (0..self.plain.flags.len()).filter(|&q| self.plain.flags[q]).collect();
            let sub = OwnedPoints::pick(p, &which);
            let dir: Vec<i32> = which.iter().map(|&q| direct[q]).collect();
            let rows = Rows::new(g, src, exit_stops, &sub.view(), n_it, n_stops, &r, true, self.rider);
            self.again = Some((which, sub, dir, rows));
            if !more() {
                return false;
            }
        }
        let (which, sub, dir, rows) = self.again.as_mut().unwrap();
        if !which.is_empty() && !rows.advance(g, src, &sub.view(), stop_times, n_it, n_stops, dir, r, coords, ridden, more) {
            return false;
        }
        match (self.plain.rider.as_mut(), rows.rider.as_ref()) {
            (Some(to), Some(from)) => {
                for (k, &q) in which.iter().enumerate() {
                    to.secs[q * n_it..(q + 1) * n_it].copy_from_slice(&from.secs[k * n_it..(k + 1) * n_it]);
                }
            }
            _ => {
                let times = &mut self.plain.times;
                for (k, &q) in which.iter().enumerate() {
                    times[q * n_it..(q + 1) * n_it].copy_from_slice(&rows.times[k * n_it..(k + 1) * n_it]);
                }
            }
        }
        true
    }

    /// Runs rows until done (the minutes, as `search_minutes`) or `more` (asked after each row) says stop.
    #[allow(clippy::too_many_arguments)]
    pub fn advance(&mut self, g: &WalkGraph, src: &Sources, exit_stops: &[i32], p: &Points, stop_times: &[i32], n_it: usize,
                   n_stops: usize, direct: &[i32], r: Rules, coords: Option<(&[i32], &[i32])>,
                   more: &mut dyn FnMut() -> bool) -> Option<Vec<i32>> {
        use crate::propagation::percentile_index;
        use crate::raptor::UNREACHED;
        assert!(!self.rider, "the timed rider's search: advance_rider");
        if !self.rows_done(g, src, exit_stops, p, stop_times, n_it, n_stops, direct, r, coords, None, more) {
            return None;
        }
        let times = &mut self.plain.times;
        if r.percentile == crate::propagation::TIMED {
            // a timed departure (propagation::timed_pick) from whole minutes: a trip's minutes floor its seconds
            // alike (departures a whole number of minutes apart), so its arrival minute is the same for all of them.
            // Approximate: trips arriving within one minute merge, and a ride whose whole minutes equal the walk's
            // counts as the walk (0-6 min faster than the egress tables' seconds on 12.5% of a tile's points,
            // 2026-12-17). The page's timed mode is the timed rider's (advance_rider, ticket #60): this pick only
            // serves an export without the rider's planner
            return Some(times
                .chunks(n_it)
                .zip(direct)
                .map(|(t, &d)| {
                    let secs: Vec<i32> = t.iter().map(|&m| if m == NO_MINUTE { UNREACHED } else { m as i32 * 60 }).collect();
                    let walk = if d < UNREACHED { d / 60 * 60 } else { UNREACHED };
                    crate::propagation::timed_pick(&secs, walk, r.step_s).map_or(UNREACHED, |(v, _)| v / 60)
                })
                .collect());
        }
        // whole minutes are kept (a floor keeps the order, so the percentile's minute is the same)
        let idx = percentile_index(n_it, r.percentile);
        Some(times
            .chunks_mut(n_it)
            .map(|t| {
                let m = *t.select_nth_unstable(idx).1;
                if m == NO_MINUTE { UNREACHED } else { m as i32 }
            })
            .collect())
    }

    /// `advance` for the timed rider (`new_rider`; `stop_times`: the planner's, `rd`: the rider's): its map at the
    /// points as `rider::rider_minutes` gives it from their egress table, whole minutes by rank ([rank][point], 255 not
    /// reached) and each point's trip count.
    #[allow(clippy::too_many_arguments)]
    pub fn advance_rider(&mut self, g: &WalkGraph, src: &Sources, exit_stops: &[i32], p: &Points, stop_times: &[i32],
                         n_it: usize, n_stops: usize, direct: &[i32], r: Rules, coords: Option<(&[i32], &[i32])>,
                         rd: &RiderInputs, more: &mut dyn FnMut() -> bool) -> Option<(Vec<u8>, Vec<u8>)> {
        use crate::propagation::TIMED_RANKS;
        use crate::raptor::UNREACHED;
        assert!(self.rider, "the show up and go rider's search: advance");
        if !self.rows_done(g, src, exit_stops, p, stop_times, n_it, n_stops, direct, r, coords, Some(rd), more) {
            return None;
        }
        let secs = &self.plain.rider.as_ref().unwrap().secs;
        let n = p.edge.len();
        let mut out = vec![u8::MAX; TIMED_RANKS * n];
        let mut counts = vec![0u8; n];
        let (mut pm, mut trips, mut minutes, mut copy) = (crate::rider::PointMinutes::default(), Vec::new(), Vec::new(), Vec::new());
        let mut vals = [0i32; TIMED_RANKS];
        for q in 0..n {
            let row = &secs[q * n_it..(q + 1) * n_it];
            if row.iter().all(|&x| x == UNREACHED) {
                continue;
            }
            pm.secs.clear();
            pm.walk.clear();
            pm.early.clear();
            for &x in row {
                let un = x == UNREACHED;
                pm.secs.push(if un { UNREACHED } else { x & (RIDER_EARLY - 1) });
                pm.walk.push(!un && x & RIDER_WALK != 0);
                pm.early.push(!un && x & RIDER_EARLY != 0);
            }
            let k = crate::rider::rider_values(&pm, rd.early_s, &mut trips, &mut minutes, &mut copy, &mut vals);
            if k > 0 {
                for (j, &v) in vals.iter().enumerate() {
                    // as rider_minutes: past the trip limit not reached (the walk all the way as it is)
                    if v < r.max_travel_time_s || v == direct[q] {
                        out[j * n + q] = (v / 60).min(254) as u8;
                    }
                }
                counts[q] = k.min(255) as u8;
            }
        }
        Some((out, counts))
    }
}

/// `rows`' minute for a point not reached within the trip limit.
const NO_MINUTE: u8 = u8::MAX;

/// `search_minutes`' rows, run a few at a time: whole minutes to the points [point][minute]
/// (NO_MINUTE: not reached within the trip limit, under 256 minutes) and, unless `sound` (the
/// dominance minding every rule), the points to route again.
struct Rows {
    /// the next row
    it: usize,
    labels: Labels,
    /// the time of day each stop's labels started from
    seeded: Vec<i64>,
    /// key past which no label can better a point (from the last row)
    bound: i64,
    /// the same by where the points' edge ends lie
    late: Option<Late>,
    times: Vec<u8>,
    flags: Vec<bool>,
    /// the exits' same-edge rule (split_walks): (point, exit, mm)
    same_edge: Vec<(u32, u32, i32)>,
    /// the stops starting labels (plain ones and exits'), sorted
    sources: Vec<i32>,
    /// per source stop: not leaving through exits
    plain: Vec<bool>,
    sound: bool,
    /// The timed rider (`advance` given `RiderInputs`): per label origin its stop (the stops', then one per exit
    /// and stop leaving through it: an exit's labels start per stop, `entry_exit` their exit), and the rider's
    /// times to the points [point][minute] (`RIDER_*`: walked, the early margin; UNREACHED); `times` stays empty.
    rider: Option<RiderRows>,
    origin_stop: Vec<i32>,
    entry_exit: Vec<u32>,
}

/// `Rows`' state for the timed rider.
struct RiderRows {
    secs: Vec<i32>,
    /// per point, this row's best (whole second of the day, stop)
    best: Vec<(i64, i32)>,
}

/// The timed rider's times for the finer map (rider.rs, ticket #60): the planner's times are the search's
/// `stop_times`, these the rider's along the same plans, [stop][minute] (`RiderTimes::ridden`), and the early margin.
pub struct RiderInputs<'a> {
    pub ridden: &'a [i32],
    pub early_s: i32,
}

/// A rider's time to a point that walked all the way (`Rows`' rider times).
const RIDER_WALK: i32 = 1 << 30;
/// A rider's time with the plan's early margin.
const RIDER_EARLY: i32 = 1 << 29;

impl Rows {
    #[allow(clippy::too_many_arguments)]
    fn new(g: &WalkGraph, src: &Sources, exit_stops: &[i32], p: &Points, n_it: usize, n_stops: usize, r: &Rules, sound: bool,
           rider: bool) -> Self {
        assert!(r.max_travel_time_s <= 255 * 60, "minutes kept in a byte");
        let n = p.edge.len();
        let ns = src.vertex.len();
        let plain: Vec<bool> = src.stop_id.iter().map(|s| exit_stops.binary_search(s).is_err()).collect();
        let mut same_edge: Vec<(u32, u32, i32)> = Vec::new();
        if let Some(e) = src.exits {
            let mut on_edge: HashMap<i32, Vec<u32>> = HashMap::new();
            for (q, &edge) in p.edge.iter().enumerate() {
                if edge >= 0 {
                    on_edge.entry(edge).or_default().push(q as u32);
                }
            }
            for i in 0..e.edge.len() {
                for &q in on_edge.get(&e.edge[i]).map(Vec::as_slice).unwrap_or(&[]) {
                    let c = e.dte[i].wrapping_add((e.d0[i] - p.d0[q as usize]).wrapping_abs()).wrapping_add(p.dte[q as usize]);
                    if (0..=r.limit_mm).contains(&c) {
                        same_edge.push((q, i as u32, c));
                    }
                }
            }
        }
        let sources: Vec<i32> = {
            let mut v: Vec<i32> = (0..ns).filter(|&i| plain[i] && src.vertex[i] >= 0).map(|i| src.stop_id[i]).collect();
            if let Some(e) = src.exits {
                v.extend_from_slice(e.stops);
            }
            v.sort_unstable();
            v.dedup();
            v
        };
        let (mut origin_stop, mut entry_exit) = (Vec::new(), Vec::new());
        if rider {
            origin_stop = src.stop_id.to_vec();
            if let Some(e) = src.exits {
                origin_stop.extend_from_slice(e.stops);
                for i in 0..e.edge.len() {
                    entry_exit.extend(std::iter::repeat_n(i as u32, e.offsets[i + 1] - e.offsets[i]));
                }
            }
        }
        let rider = rider.then(|| RiderRows { secs: vec![crate::raptor::UNREACHED; n * n_it], best: Vec::new() });
        let times = if rider.is_some() { Vec::new() } else { vec![NO_MINUTE; n * n_it] };
        Rows { it: 0, labels: Labels::new(2 * g.n_vertices()), seeded: vec![i64::MAX; n_stops], bound: i64::MAX, late: None,
               times, flags: vec![false; n], same_edge, sources, plain, sound, rider, origin_stop, entry_exit }
    }

    /// Runs rows until all are done (true) or `more` (asked after each row) says stop.
    // Rows run from the latest departure to the earliest (raptor's iterations): a stop's arrival,
    // as a time of day, only gets earlier, so the labels are kept from row to row and only the
    // stops arriving earlier than before start again (as range RAPTOR does). Keys are times of day
    // (s, from the earliest departure: never negative) * speed + cost.
    #[allow(clippy::too_many_arguments)]
    fn advance(&mut self, g: &WalkGraph, src: &Sources, p: &Points, stop_times: &[i32], n_it: usize, n_stops: usize,
               direct: &[i32], r: Rules, coords: Option<(&[i32], &[i32])>, ridden: Option<&RiderInputs>,
               more: &mut dyn FnMut() -> bool) -> bool {
        use crate::raptor::UNREACHED;
        let near = coords.map(|(lat, lon)| Near::new(lat, lon, p));
        let near = near.as_ref();
        let n = p.edge.len();
        let ns = src.vertex.len();
        let speed = r.speed_mm_per_s as i64;
        let Rows { it: next, labels, seeded, bound, late, times, flags, same_edge, sources, plain, sound, rider, origin_stop,
                   entry_exit } = self;
        let sound = *sound;
        let mut dom = Dom::new(near, src.envs, ns, &r, p, !sound);
        if rider.is_some() {
            dom.rider_stops = Some(origin_stop);
        }
        let dom = dom;
        // an exit label's exit: its origin less the stops' (the rider's: one origin per exit and stop)
        let exit_of = |o: usize| -> usize { if entry_exit.is_empty() { o - ns } else { entry_exit[o - ns] as usize } };
        while *next < n_it {
            let it = *next;
            let row = &stop_times[it * n_stops..(it + 1) * n_stops];
            let dep = r.step_s as i64 * (n_it - 1 - it) as i64; // this row's departure, from the earliest
            let max_key = (r.max_travel_time_s as i64 + dep) * speed; // key / speed - dep >= max: no use
            // a stop's time of day this row (None: unreached or too late)
            let at = |stop: i32| -> Option<i64> {
                let t = row[stop as usize];
                (t < r.max_travel_time_s).then_some(t as i64 + dep)
            };
            // the labels kept must still be valid: started at or after this row's arrival, or of no use now
            let fresh = it == 0 || sources.iter().any(|&st| {
                let p = seeded[st as usize];
                p != i64::MAX && match at(st) { Some(a) => a > p, None => (p - dep) < r.max_travel_time_s as i64 }
            });
            if fresh {
                labels.clear();
                seeded.iter_mut().for_each(|x| *x = i64::MAX);
            }
            let improved = |st: i32| -> Option<i64> {
                let a = at(st)?;
                (a < seeded[st as usize]).then_some(a)
            };
            let mut starts: Vec<(i32, i64)> = Vec::new(); // (stop, time of day) starting again
            for &st in sources.iter() {
                if let Some(a) = improved(st) {
                    starts.push((st, a));
                }
            }
            for &(st, a) in &starts {
                seeded[st as usize] = a;
            }
            let start_of = |st: i32| -> Option<i64> { starts.binary_search_by_key(&st, |x| x.0).ok().map(|k| starts[k].1) };
            for i in 0..ns {
                if !plain[i] || src.vertex[i] < 0 {
                    continue;
                }
                if let Some(a) = start_of(src.stop_id[i]) {
                    // the stop's vertex at 0, not itself reached (stop_egress)
                    let l = Label { key: a * speed, walk: 0, cost: 0, origin: i as u32 };
                    labels.relax(g, src.vertex[i] as usize, false, l, r.limit_mm, max_key, &dom, if fresh { None } else { late.as_ref() });
                }
            }
            // exits: each of their stops' arrival plus its traversal, from the exit's two ends as split_walks seeds them
            if let Some(e) = src.exits {
                for i in 0..e.edge.len() {
                    if e.edge[i] < 0 {
                        continue;
                    }
                    for k in e.offsets[i]..e.offsets[i + 1] {
                        let Some(a) = start_of(e.stops[k]) else { continue };
                        let (base, trav) = (a * speed + e.mm[k], e.mm[k].min(i32::MAX as i64) as i32);
                        for (v, d) in [(e.v1[i], e.d1[i].wrapping_add(e.dte[i])), (e.v0[i], e.d0[i].wrapping_add(e.dte[i]))] {
                            if v >= 0 && !near.is_some_and(|n| d as i64 + n.bound_mm(v as usize) > r.limit_mm as i64) {
                                let origin = (ns + if rider.is_some() { k } else { i }) as u32;
                                labels.add((v as u32) << 1, Label { key: base + d as i64, walk: d, cost: trav.saturating_add(d),
                                                                    origin }, &dom);
                            }
                        }
                    }
                }
            }
            // the points' times of day can only get earlier than the last row's: no label beyond the latest matters
            let stop_key = if fresh { max_key } else { (*bound).min(max_key) };
            labels.run(g, r.limit_mm, max_key, &dom, stop_key, if fresh { None } else { late.as_ref() });
            let key_bound: Vec<i64> = if let (Some(rr), Some(rd)) = (rider.as_mut(), ridden) {
                rider_points(rr, rd, origin_stop, entry_exit, labels, src, p, same_edge, flags, direct, row, it, n_it, dep,
                             &r, sound, ns)
            } else {
                // to the points
                let best_at = |q: usize, labels: &Labels| -> i64 {
                    let mut best = i64::MAX;
                    for (v, along) in [(p.v0[q], p.d0[q]), (p.v1[q], p.d1[q])] {
                        let extra = along as i64 + p.dte[q] as i64;
                        for st in [(v as usize) << 1, (v as usize) << 1 | 1] {
                            for l in labels.list(st) {
                                let key = l.key + extra;
                                if key >= best {
                                    continue;
                                }
                                let o = l.origin as usize;
                                if o < ns {
                                    let [lat0, lat1, lon0, lon1] = src.envs[o];
                                    if !(p.lat[q] < lat1 && p.lat[q] > lat0 && p.lon[q] < lon1 && p.lon[q] > lon0) {
                                        continue;
                                    }
                                } else {
                                    let e = src.exits.unwrap();
                                    if e.edge[exit_of(o)] == p.edge[q] || l.walk as i64 + extra > r.limit_mm as i64 {
                                        continue;
                                    }
                                }
                                if (l.cost as i64 + extra) / speed >= r.egress_limit_s as i64 {
                                    continue;
                                }
                                best = key;
                            }
                        }
                    }
                    best
                };
                let secs = |key: i64| -> i64 { key / speed - dep }; // the point's travel time this row
                for q in 0..n {
                    let mut t = direct[q];
                    if p.edge[q] >= 0 {
                        let k = best_at(q, labels);
                        if k != i64::MAX && secs(k) < r.max_travel_time_s as i64 {
                            t = t.min(secs(k) as i32);
                        }
                    }
                    // (the direct walk isn't held to the trip limit, as in propagation::propagate)
                    times[q * n_it + it] = if t == UNREACHED { NO_MINUTE } else { (t / 60).min(NO_MINUTE as i32 - 1) as u8 };
                    if !sound && !flags[q] && p.edge[q] >= 0 {
                        // a label better than the answer but invalid here (not by its cost): a dropped one may have counted
                        'f: for (v, along) in [(p.v0[q], p.d0[q]), (p.v1[q], p.d1[q])] {
                            let extra = along as i64 + p.dte[q] as i64;
                            for st in [(v as usize) << 1, (v as usize) << 1 | 1] {
                                for l in labels.list(st) {
                                    if secs(l.key + extra) >= t as i64 { continue; }
                                    let o = l.origin as usize;
                                    let bad = if o < ns {
                                        let [lat0, lat1, lon0, lon1] = src.envs[o];
                                        !(p.lat[q] < lat1 && p.lat[q] > lat0 && p.lon[q] < lon1 && p.lon[q] > lon0)
                                    } else { l.walk as i64 + extra > r.limit_mm as i64 };
                                    if bad {
                                        flags[q] = true;
                                        break 'f;
                                    }
                                }
                            }
                        }
                    }
                }
                if let Some(e) = src.exits {
                    for &(q, i, c) in same_edge.iter() {
                        for k in e.offsets[i as usize]..e.offsets[i as usize + 1] {
                            let Some(a) = at(e.stops[k]) else { continue };
                            if (e.mm[k] + c as i64) / speed >= r.egress_limit_s as i64 {
                                continue;
                            }
                            let s = secs(a * speed + e.mm[k] + c as i64);
                            let x = &mut times[q as usize * n_it + it];
                            if s < r.max_travel_time_s as i64 && ((s / 60) as u8) < *x {
                                *x = (s / 60) as u8;
                            }
                        }
                    }
                }
                // per point, the key from which a label betters it no more: the end of its minute
                (0..n).map(|q| {
                    let t = times[q * n_it + it];
                    if t == NO_MINUTE { i64::MAX } else { (t as i64 * 60 + 60 + dep) * speed }
                }).collect()
            };
            *bound = 0;
            for q in 0..n {
                if p.edge[q] < 0 {
                    continue;
                }
                if key_bound[q] == i64::MAX {
                    *bound = i64::MAX;
                    break;
                }
                *bound = (*bound).max(key_bound[q]); // the point's time is under its minute's end
            }
            *late = near.map(|nr| {
                let mut cells = vec![i64::MIN; CELLS * CELLS];
                for q in 0..n {
                    if p.edge[q] < 0 {
                        continue;
                    }
                    for (v, along) in [(p.v0[q] as usize, p.d0[q]), (p.v1[q] as usize, p.d1[q])] {
                        let (i, j) = Dom::cell(&dom.grid, nr.lat[v] as f64, nr.lon[v] as f64);
                        let k = if key_bound[q] == i64::MAX { i64::MAX } else { key_bound[q] - along as i64 - p.dte[q] as i64 };
                        cells[i * CELLS + j] = cells[i * CELLS + j].max(k);
                    }
                }
                Late { range_max: range_max(&cells, i64::MIN) }
            });
            *next += 1;
            if *next < n_it && !more() {
                return false;
            }
        }
        true
    }
}

/// A row of `Rows` for the timed rider (`rider::point_minutes`' choice from the labels): per point, the plan with the
/// least planned arrival (whole seconds; among equal ones the least stop, the egress table's first entry), or the walk
/// all the way when it is no slower; the rider's time along that plan in `rr.secs`. Flags the points where a label
/// before the answer is not valid (as the plain rows do). Returns per point the key from which a label betters it no
/// more (i64::MAX: not reached).
#[allow(clippy::too_many_arguments)]
fn rider_points(rr: &mut RiderRows, rd: &RiderInputs, origin_stop: &[i32], entry_exit: &[u32], labels: &Labels, src: &Sources, p: &Points,
                same_edge: &[(u32, u32, i32)], flags: &mut [bool], direct: &[i32], row: &[i32], it: usize, n_it: usize,
                dep: i64, r: &Rules, sound: bool, ns: usize) -> Vec<i64> {
    use crate::raptor::UNREACHED;
    use crate::rider::{EARLY_BIT, RIDE_NONE};
    let n = p.edge.len();
    let speed = r.speed_mm_per_s as i64;
    let max_tt = r.max_travel_time_s as i64;
    let RiderRows { secs, best } = rr;
    let exit_of = |o: usize| entry_exit[o - ns] as usize;
    // a label's validity at point q (its envelope, or its exit's walk and edge) and its egress limit
    let valid = |l: &Label, q: usize, extra: i64| -> bool {
        let o = l.origin as usize;
        if o < ns {
            let [lat0, lat1, lon0, lon1] = src.envs[o];
            if !(p.lat[q] < lat1 && p.lat[q] > lat0 && p.lon[q] < lon1 && p.lon[q] > lon0) {
                return false;
            }
        } else {
            let e = src.exits.unwrap();
            if e.edge[exit_of(o)] == p.edge[q] || l.walk as i64 + extra > r.limit_mm as i64 {
                return false;
            }
        }
        (l.cost as i64 + extra) / speed < r.egress_limit_s as i64
    };
    best.clear();
    best.resize(n, (i64::MAX, i32::MAX));
    for q in 0..n {
        if p.edge[q] < 0 {
            continue;
        }
        let mut b = (i64::MAX, i32::MAX);
        for (v, along) in [(p.v0[q], p.d0[q]), (p.v1[q], p.d1[q])] {
            let extra = along as i64 + p.dte[q] as i64;
            for st in [(v as usize) << 1, (v as usize) << 1 | 1] {
                for l in labels.list(st) {
                    let c = ((l.key + extra) / speed, origin_stop[l.origin as usize]);
                    if c < b && c.0 - dep < max_tt && valid(l, q, extra) {
                        b = c;
                    }
                }
            }
        }
        best[q] = b;
    }
    // the exits' same-edge rule (split_walks)
    if let Some(e) = src.exits {
        for &(q, i, c) in same_edge {
            for k in e.offsets[i as usize]..e.offsets[i as usize + 1] {
                let t = row[e.stops[k] as usize];
                if t >= r.max_travel_time_s || (e.mm[k] + c as i64) / speed >= r.egress_limit_s as i64 {
                    continue;
                }
                let cand = (((t as i64 + dep) * speed + e.mm[k] + c as i64) / speed, e.stops[k]);
                if cand.0 - dep < max_tt && cand < best[q as usize] {
                    best[q as usize] = cand;
                }
            }
        }
    }
    let mut key_bound = vec![i64::MAX; n];
    for q in 0..n {
        let (t, stop) = best[q];
        let planned = (t != i64::MAX).then(|| t - dep); // the plan's arrival, from this row's departure
        let d = direct[q];
        let walk = d != UNREACHED && planned.is_none_or(|x| d as i64 <= x);
        debug_assert!(d == UNREACHED || (0..RIDER_EARLY).contains(&d), "a walk of {d} s");
        secs[q * n_it + it] = if walk {
            d | RIDER_WALK
        } else if let Some(x) = planned {
            let ride = rd.ridden[stop as usize * n_it + it];
            if ride == RIDE_NONE {
                UNREACHED
            } else {
                let egress = x - row[stop as usize] as i64;
                let v = (ride & !EARLY_BIT) as i64 + egress;
                if v < max_tt { v as i32 | if ride & EARLY_BIT != 0 { RIDER_EARLY } else { 0 } } else { UNREACHED }
            }
        } else {
            UNREACHED
        };
        // labels a whole second later than the plan, or no earlier than the walk, change nothing
        let m = match (planned, d != UNREACHED) {
            (Some(x), true) => Some(x.min(d as i64)),
            (Some(x), false) => Some(x),
            (None, true) => Some(d as i64),
            (None, false) => None,
        };
        key_bound[q] = m.map_or(i64::MAX, |m| (m + 1 + dep) * speed);
        if !sound && !flags[q] && p.edge[q] >= 0 {
            // a label before the answer but invalid here (not by its cost): a dropped one may have counted
            'f: for (v, along) in [(p.v0[q], p.d0[q]), (p.v1[q], p.d1[q])] {
                let extra = along as i64 + p.dte[q] as i64;
                for st in [(v as usize) << 1, (v as usize) << 1 | 1] {
                    for l in labels.list(st) {
                        let c = ((l.key + extra) / speed, origin_stop[l.origin as usize]);
                        if c >= best[q] || c.0 - dep >= max_tt || (d != UNREACHED && c.0 - dep >= d as i64) {
                            continue;
                        }
                        let o = l.origin as usize;
                        let bad = if o < ns {
                            let [lat0, lat1, lon0, lon1] = src.envs[o];
                            !(p.lat[q] < lat1 && p.lat[q] > lat0 && p.lon[q] < lon1 && p.lon[q] > lon0)
                        } else {
                            l.walk as i64 + extra > r.limit_mm as i64
                        };
                        if bad {
                            flags[q] = true;
                            break 'f;
                        }
                    }
                }
            }
        }
    }
    key_bound
}

// ---- the lattice's points (fine.py tile_points) ----------------------------------------------

/// The grid's projection (EPSG:3035, ETRS89 Lambert azimuthal equal-area on GRS80) back to
/// degrees (lat, lon), as PROJ inverts it (ETRS89 taken as WGS84, as pyproj does here).
pub fn laea_3035_inverse(x: f64, y: f64) -> (f64, f64) {
    const A: f64 = 6378137.0;
    const F: f64 = 1.0 / 298.257222101;
    const LAT0: f64 = 52.0;
    const LON0: f64 = 10.0;
    const X0: f64 = 4321000.0;
    const Y0: f64 = 3210000.0;
    let es = F * (2.0 - F);
    let e = es.sqrt();
    let q = |s: f64| (1.0 - es) * (s / (1.0 - es * s * s) - (0.5 / e) * ((1.0 - e * s) / (1.0 + e * s)).ln());
    let qp = q(1.0);
    let rq = (0.5 * qp).sqrt();
    let (s0, c0) = LAT0.to_radians().sin_cos();
    let sinb1 = q(s0) / qp;
    let cosb1 = (1.0 - sinb1 * sinb1).sqrt();
    let dd = c0 / ((1.0 - es * s0 * s0).sqrt() * rq * cosb1);
    // PROJ laea e_inverse (oblique), on coordinates over the semi-major axis
    let (mut px, mut py) = ((x - X0) / A, (y - Y0) / A);
    px /= dd;
    py *= dd;
    let rho = px.hypot(py);
    if rho < 1e-10 {
        return (LAT0, LON0);
    }
    let sce = 2.0 * (0.5 * rho / rq).asin();
    let (s, c) = sce.sin_cos();
    px *= s;
    let ab = c * sinb1 + py * s * cosb1 / rho;
    py = rho * cosb1 * c - py * sinb1 * s;
    let lam = px.atan2(py);
    // the latitude whose authalic latitude is asin(ab): q(phi) = ab * qp, by Newton's method
    let target = ab * qp;
    let mut phi = ab.asin();
    for _ in 0..20 {
        let (sp, cp) = phi.sin_cos();
        let w = 1.0 - es * sp * sp;
        let step = w * w / (2.0 * cp) * (target / (1.0 - es) - sp / w + (0.5 / e) * ((1.0 - e * sp) / (1.0 + e * sp)).ln());
        phi += step;
        if step.abs() < 1e-15 {
            break;
        }
    }
    (phi.to_degrees(), LON0 + lam.to_degrees())
}

/// Tile (tx, ty)'s points of the lattice of `step_m` (`size` a side, row 0 south): their LAEA
/// centres from the grid's lower-left corner (x0, y0), in degrees (lat, lon).
pub fn tile_points(x0: f64, y0: f64, step_m: f64, size: usize, tx: i32, ty: i32) -> (Vec<f64>, Vec<f64>) {
    let (mut lat, mut lon) = (Vec::with_capacity(size * size), Vec::with_capacity(size * size));
    for j in 0..size {
        let y = y0 + (ty as f64 * size as f64 + j as f64 + 0.5) * step_m;
        for i in 0..size {
            let x = x0 + (tx as f64 * size as f64 + i as f64 + 0.5) * step_m;
            let (la, lo) = laea_3035_inverse(x, y);
            lat.push(la);
            lon.push(lo);
        }
    }
    (lat, lon)
}

/// Fixed-degree box (min lat, max lat, min lon, max lon) around coordinates, `metres` wider each way.
pub fn fixed_box(lat: impl Iterator<Item = f64>, lon: impl Iterator<Item = f64>, metres: f64) -> Option<[i32; 4]> {
    let (mut y0, mut y1, mut x0, mut x1) = (f64::MAX, f64::MIN, f64::MAX, f64::MIN);
    for (y, x) in lat.zip(lon) {
        (y0, y1, x0, x1) = (y0.min(y), y1.max(y), x0.min(x), x1.max(x));
    }
    if y0 > y1 {
        return None;
    }
    let r_lat = metres / 111_111.111 * 1e7 + 1000.0;
    let north = (y0.abs().max(y1.abs()) / 1e7).to_radians().cos().max(0.1);
    let r_lon = r_lat / north;
    Some([(y0 - r_lat) as i32, (y1 + r_lat) as i32, (x0 - r_lon) as i32, (x1 + r_lon) as i32])
}

/// A stop's envelope (fine.py `stop_envelopes`): its point in fixed degrees, expanded by 2000 m
/// (whole fixed units), in degrees (min lat, max lat, min lon, max lon).
pub fn stop_envelope(fixed_lat: i32, fixed_lon: i32) -> [f64; 4] {
    const ENVELOPE_M: f64 = 2000.0;
    const EARTH_CIRCUMFERENCE_M: f64 = 40041438.5;
    let (fy, fx) = (fixed_lat as f64, fixed_lon as f64);
    let deg_lat = ENVELOPE_M / EARTH_CIRCUMFERENCE_M * 360.0;
    let dy = (deg_lat * 1e7).trunc();
    let lat = fy.abs() / 1e7;
    let dx = (deg_lat / lat.to_radians().cos() * 1e7).trunc();
    [(fy - dy) / 1e7, (fy + dy) / 1e7, (fx - dx) / 1e7, (fx + dx) / 1e7]
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;
    use crate::propagation::{propagate, EgressTable, PropagationParams};
    use crate::raptor::UNREACHED;
    use crate::streets::{ALLOWS_PEDESTRIAN, LINK};

    struct Rng(u64);
    impl Rng {
        fn next(&mut self) -> u64 {
            self.0 = self.0.wrapping_mul(6364136223846793005).wrapping_add(1442695040888963407);
            self.0 >> 33
        }
        fn below(&mut self, n: u64) -> u64 {
            self.next() % n
        }
    }

    /// A random case: streets (a grid with gaps and link edges), points on them, stops with envelopes that bind,
    /// exits with long traversals (the egress time limit binds), arrivals that sometimes go back in time.
    pub(crate) struct Case {
        pub(crate) g: WalkGraph,
        lat: Vec<i32>,
        lon: Vec<i32>,
        pub(crate) pt: OwnedPoints,
        n_pts: usize,
        pub(crate) origins: Vec<i32>,
        pub(crate) ids: Vec<i32>,
        pub(crate) envs: Vec<[f64; 4]>,
        pub(crate) x: ([Vec<i32>; 6], Vec<usize>, Vec<i32>, Vec<i64>),
        pub(crate) exit_stops: Vec<i32>,
        pub(crate) limit_mm: i32,
        n_it: usize,
        n_stops: usize,
        stop_times: Vec<i32>,
        direct: Vec<i32>,
    }

    impl Case {
        pub(crate) fn new(seed: u64) -> Self {
        let mut rng = Rng(seed);
        let (w, h) = (40usize, 40usize);
        let nv = w * h;
        let (lat0, lon0, dy, dx) = (488_000_000i32, 23_000_000i32, 900i32, 1_365i32); // ~100 m apart
        let lat: Vec<i32> = (0..nv).map(|v| lat0 + (v / w) as i32 * dy).collect();
        let lon: Vec<i32> = (0..nv).map(|v| lon0 + (v % w) as i32 * dx).collect();
        let (mut from, mut to, mut len, mut flags) = (Vec::new(), Vec::new(), Vec::new(), Vec::new());
        for v in 0..nv {
            for u in [v + 1, v + w] {
                if (u == v + 1 && (v + 1) % w == 0) || u >= nv || rng.below(10) == 0 {
                    continue; // the grid's edge, or a gap
                }
                from.push(v as i32);
                to.push(u as i32);
                len.push(100_000 + rng.below(30_000) as i32);
                let link = if rng.below(15) == 0 { LINK } else { 0 };
                flags.push(ALLOWS_PEDESTRIAN | link);
                flags.push(if rng.below(20) == 0 { 0 } else { ALLOWS_PEDESTRIAN | link }); // some one-way
            }
        }
        // points on random edges
        let n_pts = 600;
        let (mut pe, mut p0, mut p1, mut pd0, mut pd1, mut pdte, mut plat, mut plon) =
            (vec![], vec![], vec![], vec![], vec![], vec![], vec![], vec![]);
        for _ in 0..n_pts {
            if rng.below(30) == 0 {
                for v in [&mut pe, &mut p0, &mut p1, &mut pd0, &mut pd1, &mut pdte] {
                    v.push(-1);
                }
                plat.push(48.85);
                plon.push(2.35);
                continue;
            }
            let e = rng.below(from.len() as u64) as usize;
            let f = rng.below(1000) as f64 / 1000.0;
            let d0 = (len[e] as f64 * f) as i32;
            pe.push(e as i32);
            p0.push(from[e]);
            p1.push(to[e]);
            pd0.push(d0);
            pd1.push(len[e] - d0);
            pdte.push(rng.below(40_000) as i32);
            let (a, b) = (from[e] as usize, to[e] as usize);
            plat.push((lat[a] as f64 * (1.0 - f) + lat[b] as f64 * f) / 1e7);
            plon.push((lon[a] as f64 * (1.0 - f) + lon[b] as f64 * f) / 1e7);
        }
        // stops: their vertex, id, an envelope of 300 m to 1.5 km around them
        let n_stops = 150;
        let mut origins = Vec::new();
        let mut ids = Vec::new();
        let mut envs = Vec::new();
        for s in 0..n_stops {
            let v = rng.below(nv as u64) as usize;
            origins.push(if rng.below(25) == 0 { -1 } else { v as i32 });
            ids.push(s as i32);
            let r = (300.0 + rng.below(1200) as f64) / 111_111.0;
            let (y, x) = (lat[v] as f64 / 1e7, lon[v] as f64 / 1e7);
            envs.push([y - r, y + r, x - r / 0.66, x + r / 0.66]);
        }
        // exits: on random edges, each to a few stops (traversals up to 1.2 km)
        let n_exits = 40;
        let (mut ee, mut e0, mut e1, mut ed0, mut ed1, mut edte) = (vec![], vec![], vec![], vec![], vec![], vec![]);
        let (mut eoff, mut est, mut emm) = (vec![0usize], vec![], vec![]);
        for k in 0..n_exits {
            // some exits on the points' own edges (the same-edge rule)
            let e = if k % 3 == 0 && pe[k] >= 0 { pe[k] as usize } else { rng.below(from.len() as u64) as usize };
            let d0 = rng.below(len[e] as u64) as i32;
            ee.push(e as i32);
            e0.push(from[e]);
            e1.push(to[e]);
            ed0.push(d0);
            ed1.push(len[e] - d0);
            edte.push(rng.below(100_000) as i32);
            for _ in 0..1 + rng.below(3) {
                est.push(rng.below(n_stops as u64) as i32);
                emm.push(rng.below(1_200_000) as i64);
            }
            eoff.push(est.len());
        }
        let mut exit_stops = est.clone();
        exit_stops.sort_unstable();
        exit_stops.dedup();
        let limit_mm = 1_500_000;
        // arrivals: vehicles every h s from a phase, the ride b s; latest departure first; some stops never
        // reached, and now and then one arriving later for an earlier departure (labels start afresh)
        let n_it = 20;
        let mut stop_times = vec![UNREACHED; n_it * n_stops];
        for s in 0..n_stops {
            if rng.below(8) == 0 {
                continue;
            }
            let (hw, ph, b) = (120 + rng.below(600) as i64, rng.below(600) as i64, 60 + rng.below(4000) as i64);
            for it in 0..n_it {
                let dep = 60 * (n_it - 1 - it) as i64;
                let mut arr = ((dep - ph).max(0) + hw - 1) / hw * hw + ph + b;
                if rng.below(200) == 0 {
                    arr += 300;
                }
                stop_times[it * n_stops + s] = (arr - dep) as i32;
            }
        }
        let direct: Vec<i32> = (0..n_pts).map(|_| if rng.below(4) == 0 { rng.below(1800) as i32 } else { UNREACHED }).collect();
            let g = WalkGraph::new(&from, &to, &len, &flags, nv).unwrap();
            let pt = OwnedPoints { edge: pe, v0: p0, v1: p1, d0: pd0, d1: pd1, dte: pdte, lat: plat, lon: plon };
            Case { g, lat, lon, pt, n_pts, origins, ids, envs, x: ([ee, e0, e1, ed0, ed1, edte], eoff, est, emm), exit_stops,
                   limit_mm, n_it, n_stops, stop_times, direct }
        }

        pub(crate) fn exits(&self) -> Exits<'_> {
            let ([ee, e0, e1, ed0, ed1, edte], eoff, est, emm) = &self.x;
            Exits { edge: ee, v0: e0, v1: e1, d0: ed0, d1: ed1, dte: edte, offsets: eoff, stops: est, mm: emm }
        }
    }

    /// search_minutes against the egress table it stands for (egress_points, then propagate), on random cases.
    #[test]
    fn search_minutes_is_the_tables_propagation() {
        for seed in 1..=30u64 {
            let c = Case::new(seed);
            let (g, pts, exits) = (&c.g, c.pt.view(), c.exits());
            let (origins, ids, envs, exit_stops, limit_mm, n_it, n_stops) = (&c.origins, &c.ids, &c.envs, &c.exit_stops, c.limit_mm, c.n_it, c.n_stops);
            let (stop_times, direct, n_pts, lat, lon) = (&c.stop_times, &c.direct, c.n_pts, &c.lat, &c.lon);
            let (speed, egress_s, max_s) = (1333, 1800, 3000);
            // the tables' way
            let (off, st, co) = egress_points(g, origins, ids, envs, Some(&exits), exit_stops, limit_mm, &pts);
            let table = EgressTable { offsets: off.iter().map(|&x| x as usize).collect(), stops: st, costs_mm: co };
            let prm = PropagationParams { speed_mm_per_s: speed, egress_limit_s: egress_s, max_travel_time_s: max_s };
            let want = propagate(&table, stop_times, n_it, n_stops, direct, prm, &[50.0]).remove(0);
            // the search's
            let src = Sources { vertex: origins, stop_id: ids, envs, exits: Some(&exits) };
            let r = Rules { speed_mm_per_s: speed, egress_limit_s: egress_s, max_travel_time_s: max_s, percentile: 50.0, limit_mm, step_s: 60 };
            for coords in [Some((lat.as_slice(), lon.as_slice())), None] {
                let got = search_minutes(g, &src, exit_stops, &pts, stop_times, n_it, n_stops, direct, r, coords);
                let bad: Vec<_> = (0..n_pts).filter(|&q| got[q] != want[q]).map(|q| (q, want[q], got[q])).collect();
                assert!(bad.is_empty(), "seed {seed}, coordinates {}: {} points differ, e.g. {:?}", coords.is_some(), bad.len(), &bad[..bad.len().min(5)]);
            }
        }
    }

    /// The timed rider's search (search_rider_minutes) against its map from the egress table (egress_points, then
    /// rider::rider_minutes), ranks and trip counts, on random cases: at the walking speed and at a speed that puts
    /// many walks in the same second, with arrivals in seconds and on whole minutes (many plans arriving in the same
    /// second: the least stop is taken), riders earlier and later than planned, with the early margin or not riding.
    #[test]
    fn rider_search_is_the_tables_rider() {
        use crate::rider::{rider_minutes, RiderTimes, EARLY_BIT, RIDE_NONE};
        let mut ties = 0usize;
        for seed in 1..=24u64 {
            let mut c = Case::new(seed);
            let mut rng = Rng(seed * 7919);
            let (n_it, n_stops) = (c.n_it, c.n_stops);
            if seed % 2 == 0 {
                for t in c.stop_times.iter_mut().filter(|t| **t != UNREACHED) {
                    *t = *t / 60 * 60;
                }
            }
            let mut planned = vec![UNREACHED; n_it * n_stops];
            let mut ridden = vec![RIDE_NONE; n_it * n_stops];
            for it in 0..n_it {
                for s in 0..n_stops {
                    let t = c.stop_times[it * n_stops + s];
                    planned[s * n_it + it] = t;
                    if t != UNREACHED && rng.below(15) != 0 {
                        let r = (t as i64 + rng.below(600) as i64 - 200).max(0) as i32;
                        ridden[s * n_it + it] = r | if rng.below(5) == 0 { EARLY_BIT } else { 0 };
                    }
                }
            }
            let rt = RiderTimes::from_i32(n_it, &planned, &ridden, None);
            let ridden = rt.ridden_i32();
            let (g, pts, exits) = (&c.g, c.pt.view(), c.exits());
            let (off, st, co) = egress_points(g, &c.origins, &c.ids, &c.envs, Some(&exits), &c.exit_stops, c.limit_mm, &pts);
            let table = EgressTable { offsets: off.iter().map(|&x| x as usize).collect(), stops: st, costs_mm: co };
            let src = Sources { vertex: &c.origins, stop_id: &c.ids, envs: &c.envs, exits: Some(&exits) };
            for speed in [1333, 40_000] {
                let (egress_s, max_s, early_s) = (1800, 3000, 180);
                // ties: points where two stops' planned arrivals plus walks fall in the same second at some minute
                for q in 0..c.n_pts {
                    for it in 0..n_it {
                        let mut seen = std::collections::HashMap::new();
                        for k in table.offsets[q]..table.offsets[q + 1] {
                            let t = rt.planned(table.stops[k] as usize * n_it + it);
                            if t != UNREACHED {
                                *seen.entry(t + table.costs_mm[k] / speed).or_insert(0) += 1;
                            }
                        }
                        ties += seen.values().filter(|&&v| v > 1).count();
                    }
                }
                let prm = PropagationParams { speed_mm_per_s: speed, egress_limit_s: egress_s, max_travel_time_s: max_s };
                let want = rider_minutes(&table, &rt, n_stops, &c.direct, prm, early_s);
                let r = Rules { speed_mm_per_s: speed, egress_limit_s: egress_s, max_travel_time_s: max_s, percentile: 50.0,
                                limit_mm: c.limit_mm, step_s: 60 };
                let rd = RiderInputs { ridden: &ridden, early_s };
                for coords in [Some((c.lat.as_slice(), c.lon.as_slice())), None] {
                    let got = search_rider_minutes(g, &src, &c.exit_stops, &pts, &c.stop_times, n_it, n_stops, &c.direct, r,
                                                   coords, &rd);
                    let n = c.n_pts;
                    let bad: Vec<_> = (0..n).filter(|&q| got.1[q] != want.1[q] || (0..8).any(|j| got.0[j * n + q] != want.0[j * n + q]))
                        .map(|q| (q, want.0[q], got.0[q], want.1[q], got.1[q])).collect();
                    assert!(bad.is_empty(), "seed {seed}, speed {speed}, coordinates {}: {} points differ, e.g. {:?}",
                            coords.is_some(), bad.len(), &bad[..bad.len().min(5)]);
                    assert!((0..n).filter(|&q| want.1[q] > 0).count() > n / 4, "seed {seed}: too few points reached");
                }
            }
        }
        assert!(ties > 1000, "only {ties} ties");
    }

    /// The lattice's points: the projection's inverse at its origin and a known point.
    #[test]
    fn laea_inverse() {
        let (la, lo) = laea_3035_inverse(4321000.0, 3210000.0);
        assert!((la - 52.0).abs() < 1e-12 && (lo - 10.0).abs() < 1e-12);
        // pyproj: EPSG:3035 (3760000, 2890000) -> 48.8519... (checked to 1e-12 degrees against pyproj in tests/test_fine.py)
        let (la, lo) = laea_3035_inverse(3760000.0, 2890000.0);
        assert!((47.0..50.0).contains(&la) && (1.0..4.0).contains(&lo));
    }
}
