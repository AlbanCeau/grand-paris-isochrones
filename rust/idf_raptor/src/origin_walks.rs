//! The walks from many origins to some of the grid's points, kept for the points reached only (whole matrices, ticket
//! #82). The minutes are `query::access_from_walk`'s direct times. It writes a time for each of the grid's points and each
//! street vertex at every origin. Here a thread keeps its arrays from one origin to the next, and reads and clears only
//! what the walk reached.

use crate::propagation::{direct_time, direct_times, OriginSplit};
use crate::query::{access_through, walk_limit_s, Streets, LINK_RADIUS_M};
use crate::raptor::UNREACHED;
use crate::streets::walk_vertices;
use std::sync::atomic::{AtomicUsize, Ordering::Relaxed};
use std::sync::Mutex;

/// Per origin, the points reached (their rank in `points`, ascending) and the whole minutes to them, CSR.
pub struct OriginWalks {
    pub off: Vec<i64>,
    pub points: Vec<i32>,
    pub minutes: Vec<u8>,
    /// Whether the origin is linked to the streets. One that is not reaches nothing, by any mode.
    pub linked: Vec<bool>,
}

/// The walks from `at` (lat, lon) to the grid points `points`.
pub fn origin_walks(st: &Streets, at: &[(f64, f64)], points: &[usize], threads: usize) -> Result<OriginWalks, String> {
    if st.shared_grid.is_some() {
        return Err("origin walks: not on a master network's shared grid".into());
    }
    let (n, s) = (st.walk.n_vertices(), st.settings);
    if walk_limit_s(st.settings) <= 0 || points.iter().any(|&p| p >= st.grid.edge.len()) {
        return Err("origin walks: no walking limit, or a point out of range".into());
    }
    // the points at each end of their edge
    let link = |i: usize| {
        let (g, p) = (st.grid, points[i]);
        [g.edge[p], g.vertex0[p], g.vertex1[p], g.distance0_mm[p], g.distance1_mm[p], g.distance_to_edge_mm[p]]
    };
    let ends = |i: usize| {
        let [e, a, b, ..] = link(i);
        [Some(a), (b != a).then_some(b)].into_iter().flatten().filter(move |_| e >= 0).map(|v| v as usize)
    };
    let mut off = vec![0u32; n + 1];
    (0..points.len()).for_each(|i| ends(i).for_each(|v| off[v + 1] += 1));
    (0..n).for_each(|v| off[v + 1] += off[v]);
    let (mut fill, mut here) = (off.clone(), vec![0u32; off[n] as usize]);
    (0..points.len()).for_each(|i| ends(i).for_each(|v| {
        here[fill[v] as usize] = i as u32;
        fill[v] += 1;
    }));

    let rows = walk_each(st, at, threads, || (vec![0u32; points.len()], 0), |(timed, me), reached, best, origin| {
        *me += 1; // `timed`: the last origin a point was timed for
        let mut row = vec![];
        for &(v, _) in reached {
            for &i in &here[off[v as usize] as usize..off[v as usize + 1] as usize] {
                if std::mem::replace(&mut timed[i as usize], *me) != *me {
                    let t = direct_time(&link(i as usize), best, s.walk_mm, s.off_mm, Some(origin));
                    if t != UNREACHED {
                        row.push((i as i32, (t / 60).min(255) as u8));
                    }
                }
            }
        }
        row.sort_unstable();
        row
    });
    let mut w = OriginWalks { off: vec![0], points: vec![], minutes: vec![], linked: vec![] };
    for row in rows {
        w.linked.push(row.is_some());
        for (i, t) in row.unwrap_or_default() {
            w.points.push(i);
            w.minutes.push(t);
        }
        w.off.push(w.points.len() as i64);
    }
    Ok(w)
}

/// The stops the walks from `at` reach and the seconds to them, CSR: `query::access_from_walk`'s `stops` and `secs`, in
/// its order. An origin not linked to the streets has none.
pub fn origin_stops(st: &Streets, at: &[(f64, f64)], threads: usize) -> Result<(Vec<i64>, Vec<i32>, Vec<i32>), String> {
    let (s, limit) = (st.settings, walk_limit_s(st.settings));
    if limit <= 0 {
        return Err("origin stops: no walking limit".into());
    }
    let rows = walk_each(st, at, threads, || (), |_, _, best, origin| {
        // -1: a stop without a street
        let (stops, secs): (Vec<i32>, Vec<i32>) = st.stop_vertex.iter().zip(st.stop).filter(|(&v, _)| v >= 0)
            .map(|(&v, &stop)| (stop, best[v as usize])).filter(|x| x.1 < limit).unzip();
        match st.entrances {
            Some((link, pw)) => {
                let to_entrance = direct_times(link, best, s.walk_mm, s.off_mm, Some(origin));
                access_through(&stops, &secs, &to_entrance, s.off_mm, limit, pw)
            }
            None => (stops, secs),
        }
    });
    let (mut off, mut stops, mut secs) = (vec![0], vec![], vec![]);
    for (a, b) in rows.into_iter().map(Option::unwrap_or_default) {
        stops.extend(a);
        secs.extend(b);
        off.push(stops.len() as i64);
    }
    Ok((off, stops, secs))
}

/// `f` of each origin's walk, on `threads` threads: the vertices reached (and the seconds, in no order), the seconds of
/// every vertex (`UNREACHED`), where the origin is linked. `new`: what a thread keeps from one origin to the next. None:
/// not linked.
fn walk_each<S, R: Send>(st: &Streets, at: &[(f64, f64)], threads: usize, new: impl Fn() -> S + Sync,
                         f: impl Fn(&mut S, &[(i32, i32)], &[i32], OriginSplit) -> R + Sync) -> Vec<Option<R>> {
    const CHUNK: usize = 256;
    let (n, s, limit) = (st.walk.n_vertices(), st.settings, walk_limit_s(st.settings));
    let next = AtomicUsize::new(0);
    let done: Vec<Mutex<Vec<Option<R>>>> = (0..at.len().div_ceil(CHUNK)).map(|_| Default::default()).collect();
    std::thread::scope(|scope| {
        for _ in 0..threads.max(1) {
            scope.spawn(|| {
                let (mut dist, mut best, mut kept) = (vec![UNREACHED; 2 * n], vec![UNREACHED; n], new());
                loop {
                    let c = next.fetch_add(1, Relaxed);
                    if c >= done.len() {
                        break;
                    }
                    let out = at[c * CHUNK..((c + 1) * CHUNK).min(at.len())].iter().map(|&(lat, lon)| {
                        let sp = st.snapper.find_split_member(lat, lon, LINK_RADIUS_M, st.member)?;
                        let o = sp.distance_to_edge_mm / s.off_mm;
                        let secs = |d: i32| o + (((d / 1000) as f32) / s.walk_speed_mode) as i32; // query::origin_walk
                        let seeds = [(sp.vertex1, secs(sp.distance1_mm)), (sp.vertex0, secs(sp.distance0_mm))];
                        let reached = walk_vertices(st.walk, &seeds, s.walk_speed_mode, limit, &mut dist);
                        reached.iter().for_each(|&(v, t)| best[v as usize] = t);
                        let row = f(&mut kept, &reached, &best, OriginSplit { edge: sp.edge, distance0_mm: sp.distance0_mm,
                                                                             distance_to_edge_mm: sp.distance_to_edge_mm });
                        reached.iter().for_each(|&(v, _)| best[v as usize] = UNREACHED);
                        Some(row)
                    }).collect();
                    *done[c].lock().unwrap() = out;
                }
            });
        }
    });
    done.into_iter().flat_map(|c| c.into_inner().unwrap()).collect()
}
