//! Measurements for ticket #82 (a full matrix in under ten minutes). Behind the `lab` feature, off by default: nothing here
//! is in the engine that is shipped, and nothing in the engine calls it.
//!
//! - `count_search`: the CPU search (`raptor::Worker`, R5's rounds) with a counter at each operation, and what of it
//!   changes anything. Same times as the worker's (scripts/matrix_ops.py checks it).
//! - `count_propagation`: the same for the propagation to cells.
//!
//! The backward pass these counts led to is the engine's own since: backward.rs.

use crate::propagation::EgressTable;
use crate::raptor::{Request, Transit};

// ---- the present engine, counted ---------------------------------------------------------------------------------

/// What one origin's search does, and what of it changes anything. "Dense" figures (what the GPU's passes check) are
/// sizes times rounds and minutes: scripts/matrix_ops.py derives them.
#[derive(Default, Clone, Copy, Debug)]
pub struct SearchCounts {
    /// Rounds run (minutes x rides), those with a pattern to scan, those that lower a time.
    pub rounds: u64,
    pub rounds_scanning: u64,
    pub rounds_lowering: u64,
    /// Stops merged from the previous round, and those the merge lowers.
    pub merged: u64,
    pub merged_lowering: u64,
    /// Patterns scanned, those that lower a time.
    pub patterns: u64,
    pub patterns_lowering: u64,
    /// Stops visited along them, those visited on a trip, those from the boarding to the last time lowered.
    pub visits: u64,
    pub visits_riding: u64,
    pub visits_useful: u64,
    /// Arrivals tried at a stop, those that lower its vehicle time, its best time, and its best over every round.
    pub alights: u64,
    pub alights_lowering: u64,
    pub alights_lowering_best: u64,
    pub alights_lowering_any_round: u64,
    /// Transfers relaxed, those that lower a time, and that lower it over every round.
    pub transfers: u64,
    pub transfers_lowering: u64,
    pub transfers_lowering_any_round: u64,
    /// Stops updated by a vehicle, the transfers' sources.
    pub sources: u64,
    /// (stop, minute) values recorded that are reached, and those that differ from the minute after's arrival.
    pub recorded: u64,
    pub recorded_new: u64,
}

impl SearchCounts {
    pub fn fields(&self) -> Vec<(&'static str, u64)> {
        vec![("rounds", self.rounds), ("rounds_scanning", self.rounds_scanning), ("rounds_lowering", self.rounds_lowering),
             ("merged", self.merged), ("merged_lowering", self.merged_lowering), ("patterns", self.patterns),
             ("patterns_lowering", self.patterns_lowering), ("visits", self.visits), ("visits_riding", self.visits_riding),
             ("visits_useful", self.visits_useful), ("alights", self.alights), ("alights_lowering", self.alights_lowering),
             ("alights_lowering_best", self.alights_lowering_best),
             ("alights_lowering_any_round", self.alights_lowering_any_round), ("transfers", self.transfers),
             ("transfers_lowering", self.transfers_lowering),
             ("transfers_lowering_any_round", self.transfers_lowering_any_round), ("sources", self.sources),
             ("recorded", self.recorded), ("recorded_new", self.recorded_new)]
    }
}

struct Round {
    best: Vec<i32>,
    nt: Vec<i32>,
    upd: Vec<bool>,
    upd_nt: Vec<bool>,
    touched: Vec<bool>,
    list: Vec<u32>,
}

/// `raptor::Worker::route_layout(true)` with a count at each operation: the same rounds, the same times.
pub fn count_search(t: &Transit, r: &Request, stops: &[i32], secs: &[i32]) -> (Vec<i32>, SearchCounts) {
    let (n_s, n_m, k) = (t.n_stops, r.n_minutes(), r.max_rides);
    let dur = r.max_trip_duration_minutes * 60;
    let max_mm = r.walk_speed_mm_per_s * r.max_walk_time_minutes * 60;
    let unreached = crate::raptor::UNREACHED;
    let mut c = SearchCounts::default();
    let mut st: Vec<Round> = (0..=k).map(|_| Round { best: vec![unreached; n_s], nt: vec![unreached; n_s],
                                                     upd: vec![false; n_s], upd_nt: vec![false; n_s],
                                                     touched: vec![false; n_s], list: vec![] }).collect();
    let mut lowest = vec![unreached; n_s]; // over every round
    let mut out = vec![unreached; n_s * n_m];
    let mut last = vec![unreached; n_s];
    let mut explore = vec![false; t.running.len()];
    for it in 0..n_m {
        let dep = r.to_time - 60 * (it as i32 + 1);
        let lim = dep + dur;
        for s in st.iter_mut() {
            for &x in &s.list {
                let x = x as usize;
                s.upd[x] = false;
                s.upd_nt[x] = false;
                s.touched[x] = false;
            }
            s.list.clear();
        }
        for (&s, &w) in stops.iter().zip(secs) {
            let (s, a) = (s as usize, dep + w);
            if a < lim && a < st[0].best[s] {
                st[0].best[s] = a;
                lowest[s] = lowest[s].min(a);
                st[0].upd[s] = true;
                st[0].list.push(s as u32);
            }
        }
        for round in 1..=k {
            c.rounds += 1;
            let (a, b) = st.split_at_mut(round);
            let (prev, cur) = (&a[round - 1], &mut b[0]);
            for &x in &prev.list {
                let s = x as usize;
                if cur.touched[s] {
                    continue;
                }
                cur.touched[s] = true;
                cur.list.push(x);
                c.merged += 1;
                let low = prev.best[s] < cur.best[s] || prev.nt[s] < cur.nt[s];
                c.merged_lowering += low as u64;
                cur.best[s] = cur.best[s].min(prev.best[s]);
                cur.nt[s] = cur.nt[s].min(prev.nt[s]);
            }
            let mut pats: Vec<usize> = vec![];
            for &x in &prev.list {
                let s = x as usize;
                if prev.upd[s] {
                    for &p in &t.stop_patterns[t.stop_pattern_offsets[s]..t.stop_pattern_offsets[s + 1]] {
                        if t.running[p as usize] && !explore[p as usize] {
                            explore[p as usize] = true;
                            pats.push(p as usize);
                        }
                    }
                }
            }
            pats.sort_unstable();
            let mut lowered_any = false;
            for &p in &pats {
                explore[p] = false;
                c.patterns += 1;
                let (off, end) = (t.pattern_offsets[p], t.pattern_offsets[p + 1]);
                let (len, base) = (end - off, t.time_offsets[p]);
                let mut trip = usize::MAX;
                let (mut from, mut useful) = (0, 0);
                for i in 0..len {
                    let s = t.pattern_stops[off + i] as usize;
                    if trip != usize::MAX && t.dropoff[off + i] {
                        c.alights += 1;
                        let a = t.arrivals[base + trip * len + i];
                        if a < lim {
                            let (mut low, mut mark) = (false, false);
                            if a < cur.nt[s] {
                                cur.nt[s] = a;
                                cur.upd_nt[s] = true;
                                c.alights_lowering += 1;
                                (low, mark) = (true, true);
                            }
                            if a < cur.best[s] {
                                cur.best[s] = a;
                                cur.upd[s] = true;
                                c.alights_lowering_best += 1;
                                (low, mark) = (true, true);
                                if a < lowest[s] {
                                    lowest[s] = a;
                                    c.alights_lowering_any_round += 1;
                                }
                            }
                            if mark {
                                cur.list.push(s as u32);
                            }
                            if low {
                                useful = i + 1 - from;
                            }
                        }
                    }
                    if trip != usize::MAX {
                        c.visits_riding += 1;
                    }
                    if prev.upd[s] && t.pickup[off + i] {
                        let e = prev.best[s] + r.board_wait_sec;
                        if trip != usize::MAX && e >= t.departures[base + trip * len + i] {
                            continue;
                        }
                        let (mut new, mut first) = (usize::MAX, i32::MAX);
                        for q in 0..t.n_trips[p] {
                            let d = t.departures[base + q * len + i];
                            if d > e && d < first {
                                (new, first) = (q, d);
                                if t.no_overtaking[p] {
                                    break;
                                }
                            }
                        }
                        if new != trip {
                            if trip == usize::MAX {
                                from = i;
                            }
                            trip = new;
                        }
                    }
                }
                c.visits += len as u64;
                c.visits_useful += useful as u64;
                c.patterns_lowering += (useful > 0) as u64;
                lowered_any |= useful > 0;
            }
            c.rounds_scanning += !pats.is_empty() as u64;
            if round < k {
                let mut src: Vec<u32> = cur.list.iter().copied().filter(|&x| cur.upd_nt[x as usize]).collect();
                src.sort_unstable();
                src.dedup();
                c.sources += src.len() as u64;
                for &x in &src {
                    let s = x as usize;
                    let a = cur.nt[s];
                    let (g0, g1) = (t.gtfs_transfer_offsets[s], t.gtfs_transfer_offsets[s + 1]);
                    let (s0, s1) = (t.street_transfer_offsets[s], t.street_transfer_offsets[s + 1]);
                    let walks = t.gtfs_transfers[g0..g1].chunks(2).map(|q| (q[0], q[1])).chain(
                        t.street_transfers[s0..s1].chunks(2).filter(|q| q[1] < max_mm).map(|q| (q[0], q[1] / r.walk_speed_mm_per_s)));
                    for (to, w) in walks {
                        c.transfers += 1;
                        let (to, b) = (to as usize, a + w);
                        if b < lim && b < cur.best[to] {
                            cur.best[to] = b;
                            cur.upd[to] = true;
                            cur.list.push(to as u32);
                            c.transfers_lowering += 1;
                            lowered_any = true;
                            if b < lowest[to] {
                                lowest[to] = b;
                                c.transfers_lowering_any_round += 1;
                            }
                        }
                    }
                }
            }
            c.rounds_lowering += lowered_any as u64;
        }
        for s in 0..n_s {
            let a = st[k].nt[s];
            if a < lim {
                out[s * n_m + it] = a - dep;
                c.recorded += 1;
                c.recorded_new += (a != last[s]) as u64;
                last[s] = a;
            }
        }
    }
    (out, c)
}

/// What one origin's propagation reads, and what of it gives a point its time.
#[derive(Default, Clone, Copy, Debug)]
pub struct PropagationCounts {
    pub points: u64,
    /// Points with a time under the limit at one minute or more, by a stop.
    pub points_by_stop: u64,
    pub entries: u64,
    /// Entries whose stop is reached at one minute or more: those the engine reads, over every minute.
    pub entries_read: u64,
    /// Those that are the first to give the point its time at one minute or more, in seconds.
    pub entries_winning: u64,
    /// Those whose earliest time is under the point's upper bound (its lowest latest time, ticket #46).
    pub entries_in_bound: u64,
    /// Points left with one entry in bound.
    pub points_one_entry: u64,
    /// (point, minute) pairs whose arrival, in whole minutes, differs from the minute after's.
    pub arrivals_new: u64,
}

impl PropagationCounts {
    pub fn fields(&self) -> Vec<(&'static str, u64)> {
        vec![("points", self.points), ("points_by_stop", self.points_by_stop), ("entries", self.entries),
             ("entries_read", self.entries_read), ("entries_winning", self.entries_winning),
             ("entries_in_bound", self.entries_in_bound), ("points_one_entry", self.points_one_entry),
             ("arrivals_new", self.arrivals_new)]
    }
}

pub fn count_propagation(table: &EgressTable, by_stop: &[i32], n_it: usize, direct: &[i32], speed: i32, limit_s: i32,
                         max_tt: i32) -> PropagationCounts {
    let unreached = crate::raptor::UNREACHED;
    let mut c = PropagationCounts::default();
    let n_stops = by_stop.len() / n_it;
    let range: Vec<(i32, i32)> = (0..n_stops).map(|s| {
        let r = &by_stop[s * n_it..(s + 1) * n_it];
        (*r.iter().min().unwrap(), *r.iter().max().unwrap())
    }).collect();
    let mut best = vec![0i32; n_it];
    for (p, &d) in direct.iter().enumerate() {
        c.points += 1;
        let r = table.offsets[p]..table.offsets[p + 1];
        best.fill(d);
        let mut read: Vec<(usize, i32)> = vec![];
        let mut bound = d;
        for k in r {
            c.entries += 1;
            let (s, w) = (table.stops[k] as usize, table.costs_mm[k] / speed);
            if w >= limit_s || range[s].0 >= max_tt {
                continue;
            }
            c.entries_read += 1;
            read.push((s, w));
            if range[s].1 < max_tt && range[s].1 + w < max_tt {
                bound = bound.min(range[s].1 + w);
            }
        }
        let mut wins = vec![usize::MAX; n_it];
        for (q, &(s, w)) in read.iter().enumerate() {
            for i in 0..n_it {
                let x = by_stop[s * n_it + i];
                if x < max_tt && x + w < max_tt && x + w < best[i] {
                    best[i] = x + w;
                    wins[i] = q;
                }
            }
        }
        let mut w: Vec<usize> = wins.into_iter().filter(|&q| q != usize::MAX).collect();
        c.points_by_stop += !w.is_empty() as u64;
        w.sort_unstable();
        w.dedup();
        c.entries_winning += w.len() as u64;
        let inb = read.iter().filter(|&&(s, w)| range[s].0 + w < bound || bound == unreached).count() as u64;
        c.entries_in_bound += inb;
        c.points_one_entry += (inb == 1) as u64;
        let mut lastm = i32::MIN;
        for (i, &b) in best.iter().enumerate() {
            if b < unreached {
                let a = b / 60 - i as i32; // the arrival's clock minute, up to a constant
                c.arrivals_new += (a != lastm) as u64;
                lastm = a;
            }
        }
    }
    c
}
