//! Cells reached through their doors (prototype, NOTES.md 2026-12-11).
//!
//! A cell's doors are the street vertices in it or at the ends of its points' edges. Each door
//! gets the median walking distance from it to the cell's sample points (lattice points linked to
//! the streets: two edge ends at `d0` / `d1` along the edge, plus `dte` off the street). The time
//! to the cell is then min over doors of (arrival at the door + its median): one egress table per
//! cell, the min over its doors per stop, so routing costs what it costs today. A door in a pocket
//! (stairs leading nowhere step-free, an expressway reaching only interchanges) has a huge or
//! infinite median and never wins.
//!
//! The search from a door is by distance (mm), link edges (stop attachments) excluded, and stops
//! as soon as half the cell's points are settled: a point's distance is final once the search key
//! passes it (its other edge end can only add).

use std::cmp::Reverse;
use std::collections::{BinaryHeap, HashMap};
use std::sync::atomic::{AtomicUsize, Ordering};

use crate::streets::WalkGraph;

/// The cell's sample points: per point its edge ends, the distance along the edge to each, and
/// the distance off the street (mm). `v0 < 0`: not linked.
pub struct CellPoints<'a> {
    pub v0: &'a [i32],
    pub v1: &'a [i32],
    pub d0: &'a [i32],
    pub d1: &'a [i32],
    pub dte: &'a [i32],
}

/// A point further than this from any street isn't by one: not kept where another of its cell is (doors.py MAX_DTE_M).
pub const MAX_DTE_MM: i32 = 100_000;

pub const UNREACHED: i32 = i32::MAX;

struct DoorSearch {
    dist: Vec<i32>,
    touched: Vec<u32>,
}

impl DoorSearch {
    fn new(n: usize) -> Self {
        Self { dist: vec![UNREACHED; n], touched: Vec::new() }
    }

    /// Median distance (mm) from `door` to the cell's points (`at`: vertex -> (point, extra mm)),
    /// `n_points` of them; UNREACHED if fewer than half are within `limit_mm`.
    fn median(&mut self, g: &WalkGraph, door: usize, at: &HashMap<u32, Vec<(u32, i32)>>, n_points: usize,
              limit_mm: i32, done: &mut [bool]) -> i32 {
        let need = n_points.div_ceil(2);
        if need == 0 {
            return UNREACHED;
        }
        done.iter_mut().for_each(|d| *d = false);
        let mut heap: BinaryHeap<Reverse<(i32, u32)>> = BinaryHeap::new();
        let mut pending: BinaryHeap<Reverse<(i32, u32)>> = BinaryHeap::new();
        let mut count = 0usize;
        self.dist[door] = 0;
        self.touched.push(door as u32);
        heap.push(Reverse((0, door as u32)));
        let mut result = UNREACHED;
        'search: while let Some(Reverse((d, u))) = heap.pop() {
            if d > self.dist[u as usize] {
                continue;
            }
            if d > limit_mm {
                break;
            }
            // every pending point at or below d is final
            while let Some(&Reverse((v, p))) = pending.peek() {
                if v > d {
                    break;
                }
                pending.pop();
                if !done[p as usize] {
                    done[p as usize] = true;
                    count += 1;
                    if count == need {
                        result = v;
                        break 'search;
                    }
                }
            }
            if let Some(pts) = at.get(&u) {
                for &(p, extra) in pts {
                    if !done[p as usize] {
                        pending.push(Reverse((d.saturating_add(extra), p)));
                    }
                }
            }
            let (a, b) = g.out_range(u as usize);
            for k in a..b {
                let (t, len) = g.out_edge(k);
                if t & 1 == 1 {
                    continue; // a stop's link edge
                }
                let w = (t >> 1) as usize;
                let nd = d.saturating_add(len);
                if nd < self.dist[w] {
                    if self.dist[w] == UNREACHED {
                        self.touched.push(w as u32);
                    }
                    self.dist[w] = nd;
                    heap.push(Reverse((nd, w as u32)));
                }
            }
        }
        if result == UNREACHED && count < need {
            // the search ended (graph exhausted or past the limit): the rest of the pending points are final
            while let Some(Reverse((v, p))) = pending.pop() {
                if v > limit_mm {
                    break;
                }
                if !done[p as usize] {
                    done[p as usize] = true;
                    count += 1;
                    if count == need {
                        result = v;
                        break;
                    }
                }
            }
        }
        for &v in &self.touched {
            self.dist[v as usize] = UNREACHED;
        }
        self.touched.clear();
        result
    }
}

/// Median walking distance (mm) from each door to its cell's points. Cells as CSR: points
/// `point_offsets` into `pts`, doors `door_offsets` into `doors`. Returns one value per door
/// (UNREACHED: more than half the cell's points beyond `limit_mm`). Runs on all cores.
pub fn door_medians(g: &WalkGraph, point_offsets: &[i64], pts: &CellPoints, door_offsets: &[i64], doors: &[i32],
                    limit_mm: i32) -> Vec<i32> {
    let n_cells = point_offsets.len() - 1;
    let mut out = vec![UNREACHED; doors.len()];
    let threads = std::thread::available_parallelism().map_or(1, |n| n.get()).min(n_cells.max(1));
    let next = AtomicUsize::new(0);
    const CHUNK: usize = 32;
    let parts: Vec<Vec<(usize, i32)>> = std::thread::scope(|scope| {
        let handles: Vec<_> = (0..threads)
            .map(|_| {
                scope.spawn(|| {
                    let mut search = DoorSearch::new(g.n_vertices());
                    let mut found = Vec::new();
                    let mut done = Vec::new();
                    loop {
                        let start = next.fetch_add(CHUNK, Ordering::Relaxed);
                        if start >= n_cells {
                            break;
                        }
                        for c in start..(start + CHUNK).min(n_cells) {
                            let (p0, p1) = (point_offsets[c] as usize, point_offsets[c + 1] as usize);
                            let mut at: HashMap<u32, Vec<(u32, i32)>> = HashMap::new();
                            let mut n = 0u32;
                            for i in p0..p1 {
                                if pts.v0[i] >= 0 {
                                    at.entry(pts.v0[i] as u32).or_default().push((n, pts.d0[i] + pts.dte[i]));
                                    at.entry(pts.v1[i] as u32).or_default().push((n, pts.d1[i] + pts.dte[i]));
                                }
                                n += 1; // unlinked points count as unreachable
                            }
                            done.resize(n as usize, false);
                            for k in door_offsets[c] as usize..door_offsets[c + 1] as usize {
                                let d = doors[k];
                                if d >= 0 && (d as usize) < g.n_vertices() {
                                    let m = search.median(g, d as usize, &at, n as usize, limit_mm, &mut done[..n as usize]);
                                    found.push((k, m));
                                }
                            }
                        }
                    }
                    found
                })
            })
            .collect();
        handles.into_iter().map(|h| h.join().unwrap()).collect()
    });
    for part in parts {
        for (k, m) in part {
            out[k] = m;
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    const P: i32 = crate::streets::ALLOWS_PEDESTRIAN;

    #[test]
    fn median_of_a_line_and_a_cut_off_door() {
        // 0 -100m- 1 -100m- 2 -100m- 3 ; vertex 4 alone (a pocket)
        let g = WalkGraph::new(&[0, 1, 2], &[1, 2, 3], &[100_000, 100_000, 100_000], &[P; 6], 5).unwrap();
        // points at each of 0..3 (on edge 0-1 at 0 / 100 m etc.)
        let v0 = [0, 1, 2, 3];
        let v1 = [0, 1, 2, 3];
        let z = [0, 0, 0, 0];
        let pts = CellPoints { v0: &v0, v1: &v1, d0: &z, d1: &z, dte: &z };
        let m = door_medians(&g, &[0, 4], &pts, &[0, 3], &[0, 1, 4], 1_000_000);
        // from 0: 0, 100, 200, 300 -> need 2 -> 100 m; from 1: 0, 100, 100, 200 -> 100 m; from 4: none
        assert_eq!(m, vec![100_000, 100_000, UNREACHED]);
    }
}

/// The cells' egress tables (CSR by cell, stops ascending, mm) from their doors: per stop, min over
/// the cell's doors of (stop to door + door's median), as `fine::egress_points` builds a point's
/// table (R5's 2 km stop searches, the stop's envelope, station exits re-costing `exit_stops`), with
/// each door a point exactly on its vertex. Doors: `door_vertex`, `door_lat`/`door_lon` (the
/// envelope test), `door_cell`, `door_med` (mm; cut-off doors left out by the caller). One pass per
/// stop and per exit, keeping the best per cell: nothing per door is stored.
#[allow(clippy::too_many_arguments)]
pub fn door_egress(g: &WalkGraph, origins: &[i32], stop_ids: &[i32], envs: &[[f64; 4]],
                   exits: Option<&crate::fine::Exits>, exit_stops: &[i32], limit_mm: i32, door_vertex: &[i32],
                   door_lat: &[f64], door_lon: &[f64], door_cell: &[u32], door_med: &[i32], n_cells: usize)
                   -> (Vec<i64>, Vec<i32>, Vec<i32>) {
    let nv = g.n_vertices();
    // doors by vertex (CSR)
    let mut voff = vec![0u32; nv + 1];
    for &v in door_vertex {
        voff[v as usize + 1] += 1;
    }
    for v in 0..nv {
        voff[v + 1] += voff[v];
    }
    let mut next = voff.clone();
    let mut items = vec![0u32; door_vertex.len()];
    for (k, &v) in door_vertex.iter().enumerate() {
        items[next[v as usize] as usize] = k as u32;
        next[v as usize] += 1;
    }
    let best_per_cell = |reached: Vec<(i32, i32)>, env: Option<[f64; 4]>| -> Vec<(u32, i64)> {
        let mut c: Vec<(u32, i64)> = Vec::new();
        for (v, d) in reached {
            for &k in &items[voff[v as usize] as usize..voff[v as usize + 1] as usize] {
                let k = k as usize;
                if let Some([lat0, lat1, lon0, lon1]) = env {
                    if !(door_lat[k] < lat1 && door_lat[k] > lat0 && door_lon[k] < lon1 && door_lon[k] > lon0) {
                        continue;
                    }
                }
                c.push((door_cell[k], d as i64 + door_med[k] as i64));
            }
        }
        c.sort_unstable();
        c.dedup_by_key(|x| x.0);
        c
    };
    // stops (those leaving through exits are re-costed below)
    let per_stop = crate::fine::parallel(nv, origins.len(), |i, search| {
        let o = origins[i];
        if o < 0 || exit_stops.binary_search(&stop_ids[i]).is_ok() {
            return Vec::new();
        }
        best_per_cell(search.run(g, Some(o as usize), &[], limit_mm), Some(envs[i]))
    });
    let mut trip: Vec<(u32, i32, i64)> = Vec::new();
    for (i, v) in per_stop.into_iter().enumerate() {
        trip.extend(v.into_iter().map(|(c, k)| (c, stop_ids[i], k)));
    }
    if let Some(e) = exits {
        let per_exit = crate::fine::parallel(nv, e.edge.len(), |i, search| {
            if e.edge[i] < 0 {
                return Vec::new();
            }
            let seeds = [(e.v1[i], e.d1[i].wrapping_add(e.dte[i])), (e.v0[i], e.d0[i].wrapping_add(e.dte[i]))];
            best_per_cell(search.run(g, None, &seeds, limit_mm), None)
        });
        for (i, v) in per_exit.into_iter().enumerate() {
            for (c, w) in v {
                for k in e.offsets[i]..e.offsets[i + 1] {
                    trip.push((c, e.stops[k], e.mm[k] + w));
                }
            }
        }
    }
    // by cell, stops ascending, the least cost of each
    trip.sort_unstable();
    trip.dedup_by_key(|t| (t.0, t.1));
    let mut offsets = vec![0i64; n_cells + 1];
    for t in &trip {
        offsets[t.0 as usize + 1] += 1;
    }
    for c in 0..n_cells {
        offsets[c + 1] += offsets[c];
    }
    let stops = trip.iter().map(|t| t.1).collect();
    let costs = trip.iter().map(|t| t.2.min(i32::MAX as i64 - 1) as i32).collect();
    (offsets, stops, costs)
}

#[cfg(test)]
mod egress_tests {
    use super::*;

    const P: i32 = crate::streets::ALLOWS_PEDESTRIAN;

    #[test]
    fn min_over_doors_per_stop() {
        // stop at 0; 0 -10m- 1 -10m- 2; cell 0 has doors 1 (median 50 m) and 2 (median 5 m)
        let g = WalkGraph::new(&[0, 1], &[1, 2], &[10_000, 10_000], &[P; 4], 3).unwrap();
        let env = [[-1.0, 1.0, -1.0, 1.0]];
        let (o, s, c) = door_egress(&g, &[0], &[7], &env, None, &[], 2_000_000, &[1, 2], &[0.0, 0.0], &[0.0, 0.0],
                                    &[0, 0], &[50_000, 5_000], 1);
        assert_eq!((o, s, c), (vec![0, 1], vec![7], vec![25_000])); // via door 2: 20 m + 5 m
    }
}

/// The points' street ends by vertex (CSR), to read their walks off a search's vertices: per end (point, along +
/// off-street mm).
struct PointEnds<'a> {
    offsets: Vec<u32>,
    items: Vec<(u32, i32)>,
    lat: &'a [f64],
    lon: &'a [f64],
    cell: &'a [u32],
    cell_n: &'a [u32],
}

impl<'a> PointEnds<'a> {
    fn new(n_vertices: usize, pts: &CellPoints, lat: &'a [f64], lon: &'a [f64], cell: &'a [u32], cell_n: &'a [u32]) -> Self {
        let mut offsets = vec![0u32; n_vertices + 1];
        for i in 0..pts.v0.len() {
            if pts.v0[i] >= 0 {
                offsets[pts.v0[i] as usize + 1] += 1;
                offsets[pts.v1[i] as usize + 1] += 1;
            }
        }
        for v in 0..n_vertices {
            offsets[v + 1] += offsets[v];
        }
        let mut next = offsets.clone();
        let mut items = vec![(0u32, 0i32); offsets[n_vertices] as usize];
        for i in 0..pts.v0.len() {
            if pts.v0[i] >= 0 {
                for (v, d) in [(pts.v0[i], pts.d0[i]), (pts.v1[i], pts.d1[i])] {
                    items[next[v as usize] as usize] = (i as u32, d + pts.dte[i]);
                    next[v as usize] += 1;
                }
            }
        }
        Self { offsets, items, lat, lon, cell, cell_n }
    }

    /// Per cell with at least half its points reached, the median (mm) of its points' walks, from a search's vertices
    /// (`reached`) and within `env`. `walks`: each point's own walk kept (point, mm), points ascending, for
    /// `stop_median_walk`. None: the table, nothing kept.
    fn medians(&self, reached: Vec<(i32, i32)>, env: Option<[f64; 4]>, walks: Option<&mut Vec<(u32, i64)>>) -> Vec<(u32, i64)> {
        let mut c: Vec<(u32, i64)> = Vec::new(); // (point, mm)
        for (v, d) in reached {
            for &(p, extra) in &self.items[self.offsets[v as usize] as usize..self.offsets[v as usize + 1] as usize] {
                if let Some([lat0, lat1, lon0, lon1]) = env {
                    let (la, lo) = (self.lat[p as usize], self.lon[p as usize]);
                    if !(la < lat1 && la > lat0 && lo < lon1 && lo > lon0) {
                        continue;
                    }
                }
                c.push((p, d as i64 + extra as i64));
            }
        }
        c.sort_unstable();
        c.dedup_by_key(|x| x.0); // each point's least
        if let Some(w) = walks {
            w.clone_from(&c);
        }
        let mut by_cell: Vec<(u32, i64)> = c.into_iter().map(|(p, d)| (self.cell[p as usize], d)).collect();
        by_cell.sort_unstable();
        let mut out = Vec::new();
        let mut i = 0;
        while i < by_cell.len() {
            let cell = by_cell[i].0;
            let mut j = i;
            while j < by_cell.len() && by_cell[j].0 == cell {
                j += 1;
            }
            let need = (self.cell_n[cell as usize] as usize).div_ceil(2);
            if need > 0 && j - i >= need {
                out.push((cell, by_cell[i + need - 1].1));
            }
            i = j;
        }
        out
    }
}

/// Where a walk from exit `i` starts on the streets: its edge's two ends, the way to them walked.
fn exit_seeds(e: &crate::fine::Exits, i: usize) -> [(i32, i32); 2] {
    [(e.v1[i], e.d1[i].wrapping_add(e.dte[i])), (e.v0[i], e.d0[i].wrapping_add(e.dte[i]))]
}

/// The cells' egress tables (CSR by cell, stops ascending, mm) by stop medians: per stop, the median
/// over the cell's points of the walk from the stop to the point (min over its two edge ends + along
/// + off the street), points not reached counting as infinite; a cell enters a stop's table when at
/// least half its points are reached. Stops' searches and envelopes and the exits' re-costing as
/// `fine::egress_points`. Points: per point `v0`, `v1`, `d0`, `d1`, `dte` (mm), `lat`, `lon`, its
/// cell `point_cell`; `cell_n`: points per cell (the median's denominator).
#[allow(clippy::too_many_arguments)]
pub fn stop_medians(g: &WalkGraph, origins: &[i32], stop_ids: &[i32], envs: &[[f64; 4]],
                    exits: Option<&crate::fine::Exits>, exit_stops: &[i32], limit_mm: i32, pts: &CellPoints,
                    lat: &[f64], lon: &[f64], point_cell: &[u32], cell_n: &[u32]) -> (Vec<i64>, Vec<i32>, Vec<i32>) {
    let nv = g.n_vertices();
    let n_cells = cell_n.len();
    let ends = PointEnds::new(nv, pts, lat, lon, point_cell, cell_n);
    let per_stop = crate::fine::parallel(nv, origins.len(), |i, search| {
        let o = origins[i];
        if o < 0 || exit_stops.binary_search(&stop_ids[i]).is_ok() {
            return Vec::new();
        }
        ends.medians(search.run(g, Some(o as usize), &[], limit_mm), Some(envs[i]), None)
    });
    let mut trip: Vec<(u32, i32, i64)> = Vec::new();
    for (i, v) in per_stop.into_iter().enumerate() {
        trip.extend(v.into_iter().map(|(c, k)| (c, stop_ids[i], k)));
    }
    if let Some(e) = exits {
        let per_exit = crate::fine::parallel(nv, e.edge.len(), |i, search| {
            if e.edge[i] < 0 {
                return Vec::new();
            }
            ends.medians(search.run(g, None, &exit_seeds(e, i), limit_mm), None, None)
        });
        for (i, v) in per_exit.into_iter().enumerate() {
            for (c, w) in v {
                for k in e.offsets[i]..e.offsets[i + 1] {
                    trip.push((c, e.stops[k], e.mm[k] + w));
                }
            }
        }
    }
    trip.sort_unstable();
    trip.dedup_by_key(|t| (t.0, t.1));
    let mut offsets = vec![0i64; n_cells + 1];
    for t in &trip {
        offsets[t.0 as usize + 1] += 1;
    }
    for c in 0..n_cells {
        offsets[c + 1] += offsets[c];
    }
    (offsets, trip.iter().map(|t| t.1).collect(), trip.iter().map(|t| t.2.min(i32::MAX as i64 - 1) as i32).collect())
}

/// An entry of `stop_medians`' table with the walk it is the length of (the trip detail, ticket #78: what the table's own
/// search walked, not another one).
#[derive(Debug, PartialEq)]
pub struct MedianWalk {
    /// The entry, mm: the way to the exit, if any, then the streets.
    pub mm: i32,
    /// The exit it leaves the station by (index into the exits) and the mm to it. None: from the stop.
    pub exit: Option<(usize, i64)>,
    /// The sample point the walk ends at: the cell's median one (the first of them when several are as far).
    pub point: usize,
    /// The street vertices walked: from the stop's own, or an end of the exit's edge, to an end of the point's.
    pub path: Vec<u32>,
}

/// `stop_medians`' entry for one stop and one cell, with its walk: the same searches from the stop or its exits, the same
/// medians (`PointEnds::medians`), the one that gives the entry run with its trace. `pts`, `lat`, `lon`: the cell's
/// sample points alone. `exits`: those of the stop. `place`: where the street vertices are (streets.rs `before`). None: no
/// entry in the table.
#[allow(clippy::too_many_arguments)]
pub fn stop_median_walk(g: &WalkGraph, origin: i32, env: [f64; 4], exits: Option<&crate::fine::Exits>, limit_mm: i32,
                        pts: &CellPoints, lat: &[f64], lon: &[f64], place: crate::streets::Place) -> Option<MedianWalk> {
    let nv = g.n_vertices();
    let n = pts.v0.len();
    let (cell, cell_n) = (vec![0u32; n], [n as u32]);
    let ends = PointEnds::new(nv, pts, lat, lon, &cell, &cell_n);
    let from_stop = |search: &mut crate::fine::Search, trace| search.run_traced(g, Some(origin as usize), &[], limit_mm, trace);
    let from_exit = |i: usize, search: &mut crate::fine::Search, trace| {
        search.run_traced(g, None, &exit_seeds(exits.unwrap(), i), limit_mm, trace)
    };
    // the exit that gives the entry: the least of the way to it and its median, as the table's re-costing
    let exit = match exits {
        None => None,
        Some(e) => {
            let out = crate::fine::parallel(nv, e.edge.len(), |i, search| {
                if e.edge[i] < 0 { None } else { ends.medians(from_exit(i, search, None), None, None).pop() }
            });
            let ways = |i: usize| (e.offsets[i]..e.offsets[i + 1]).map(|k| e.mm[k]).min();
            Some((0..out.len()).filter_map(|i| Some((ways(i)? + out[i]?.1, i, ways(i)?))).min().map(|(_, i, mm)| (i, mm))?)
        }
    };
    if exit.is_none() && origin < 0 {
        return None;
    }
    // that search again with its trace
    let (mut trace, mut walks) = (crate::streets::WalkTrace::new(place), Vec::new());
    let mut search = crate::fine::Search::new(nv);
    let (_, median) = match exit {
        Some((i, _)) => ends.medians(from_exit(i, &mut search, Some(&mut trace)), None, Some(&mut walks)),
        None => ends.medians(from_stop(&mut search, Some(&mut trace)), Some(env), Some(&mut walks)),
    }.pop()?;
    let point = walks.iter().find(|w| w.1 == median)?.0 as usize;
    let to = |v: i32, d: i32| (trace.best(v as usize) as i64 + (d + pts.dte[point]) as i64, place(v as u32), v);
    let (_, _, end) = to(pts.v0[point], pts.d0[point]).min(to(pts.v1[point], pts.d1[point]));
    let mut path = trace.path_to(end as usize)?;
    if exit.is_none() {
        path.insert(0, origin as u32); // the search starts from the stop without reporting it
    }
    let mm = (exit.map_or(0, |x| x.1) + median).min(i32::MAX as i64 - 1) as i32;
    Some(MedianWalk { mm, exit, point, path })
}

#[cfg(test)]
mod stop_median_tests {
    use super::*;

    const P: i32 = crate::streets::ALLOWS_PEDESTRIAN;

    #[test]
    fn median_over_the_cells_points() {
        // stop at 0; 0 -10m- 1 -10m- 2 -10m- 3; cell 0: points at 1, 2, 3 (on the vertices) and one unlinked
        let g = WalkGraph::new(&[0, 1, 2], &[1, 2, 3], &[10_000; 3], &[P; 6], 4).unwrap();
        let pts = CellPoints { v0: &[1, 2, 3, -1], v1: &[1, 2, 3, -1], d0: &[0; 4], d1: &[0; 4], dte: &[0; 4] };
        let env = [[-1.0, 1.0, -1.0, 1.0]];
        let z = [0.0; 4];
        let (o, s, c) = stop_medians(&g, &[0], &[9], &env, None, &[], 2_000_000, &pts, &z, &z, &[0, 0, 0, 0], &[4]);
        // distances 10, 20, 30 m and one unreached: need 2 -> 20 m
        assert_eq!((o, s, c), (vec![0, 1], vec![9], vec![20_000]));
    }
    /// On random streets, with stops walked from and stations left by their exits: a (stop, cell) has a walk where the
    /// table has an entry, of the same mm, and its streets, edge by edge, with the way to the exit and its two ends off
    /// the streets, add up to it.
    #[test]
    fn a_tables_entry_is_as_long_as_the_walk_traced() {
        let (mut from_stops, mut from_exits, mut none) = (0, 0, 0);
        for seed in 0..6 {
            let c = crate::fine::tests::Case::new(seed);
            let p = &c.pt;
            let n = p.v0.len();
            // cells of 4 x 4 street corners (the towns are 40 x 40), the points not linked in the first
            let cell: Vec<u32> = p.v0.iter().map(|&v| if v < 0 { 0 } else { (v as u32 % 40) / 4 + (v as u32 / 160) * 10 }).collect();
            let mut cell_n = vec![0u32; 100];
            cell.iter().for_each(|&k| cell_n[k as usize] += 1);
            let pts = CellPoints { v0: &p.v0, v1: &p.v1, d0: &p.d0, d1: &p.d1, dte: &p.dte };
            let e = c.exits();
            let (off, stops, mm) = stop_medians(&c.g, &c.origins, &c.ids, &c.envs, Some(&e), &c.exit_stops, c.limit_mm, &pts,
                                                &p.lat, &p.lon, &cell, &cell_n);
            for k in (seed as usize % 3..100).step_by(3) {
                let which: Vec<usize> = (0..n).filter(|&i| cell[i] as usize == k).collect();
                let q = crate::fine::OwnedPoints::pick(&p.view(), &which);
                let own = CellPoints { v0: &q.v0, v1: &q.v1, d0: &q.d0, d1: &q.d1, dte: &q.dte };
                let row = off[k] as usize..off[k + 1] as usize;
                for (i, &stop) in c.ids.iter().enumerate() {
                    let want = stops[row.clone()].iter().position(|&s| s == stop).map(|x| mm[row.start + x]);
                    // the stop's exits, one each
                    let ways: Vec<(usize, i64)> = (0..e.edge.len())
                        .flat_map(|x| (e.offsets[x]..e.offsets[x + 1]).filter(|&y| e.stops[y] == stop).map(move |y| (x, y)))
                        .map(|(x, y)| (x, e.mm[y])).collect();
                    let col = |a: &[i32]| ways.iter().map(|w| a[w.0]).collect::<Vec<i32>>();
                    let (ee, e0, e1, d0, d1, dte) = (col(e.edge), col(e.v0), col(e.v1), col(e.d0), col(e.d1), col(e.dte));
                    let (eo, es): (Vec<usize>, Vec<i32>) = ((0..=ways.len()).collect(), vec![stop; ways.len()]);
                    let em: Vec<i64> = ways.iter().map(|w| w.1).collect();
                    let x = crate::fine::Exits { edge: &ee, v0: &e0, v1: &e1, d0: &d0, d1: &d1, dte: &dte, offsets: &eo,
                                                 stops: &es, mm: &em };
                    let w = stop_median_walk(&c.g, c.origins[i], c.envs[i], (!ways.is_empty()).then_some(&x), c.limit_mm,
                                             &own, &q.lat, &q.lon, &|v| (v as i32 / 40, v as i32 % 40));
                    assert_eq!(w.as_ref().map(|w| w.mm), want, "seed {seed}, cell {k}, stop {stop}");
                    let Some(w) = w else { none += 1; continue };
                    let (a, z) = (w.path[0] as i32, *w.path.last().unwrap() as i32);
                    let start = match w.exit {
                        Some((i, inside)) => {
                            from_exits += 1;
                            inside + exit_seeds(&x, i).iter().filter(|s| s.0 == a).map(|s| s.1 as i64).min().unwrap()
                        }
                        None => {
                            from_stops += 1;
                            assert_eq!(a, c.origins[i]);
                            0
                        }
                    };
                    let edge = |f: u32, t: u32| {
                        let (x, y) = c.g.out_range(f as usize);
                        (x..y).map(|k| c.g.out_edge(k)).filter(|x| x.0 >> 1 == t).map(|x| x.1 as i64).min().unwrap()
                    };
                    let end = [(q.v0[w.point], q.d0[w.point]), (q.v1[w.point], q.d1[w.point])].iter().filter(|x| x.0 == z)
                        .map(|x| (x.1 + q.dte[w.point]) as i64).min().unwrap();
                    assert_eq!(start + w.path.windows(2).map(|x| edge(x[0], x[1])).sum::<i64>() + end, w.mm as i64,
                               "seed {seed}, cell {k}, stop {stop}: {w:?}");
                }
            }
        }
        assert!(from_stops > 500 && from_exits > 500 && none > 500, "{from_stops} {from_exits} {none}");
    }
}
