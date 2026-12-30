//! Egress table pruning without changing any result: drop the (point, stop)
//! entries that can never give a point its best time.
//!
//! Propagation reads, per stop, the best time of arrival *by vehicle*
//! (`best_non_transfer_times`: access stops and walking transfers never count),
//! plus the walk from the stop to the point. Take an entry (point P, stop s,
//! walk e_s). Every arrival at s by vehicle is an alighting at some position i
//! of a running pattern p, from a trip τ. If a later position j of p (drop-off
//! allowed) is a stop s' of P's table with walk e_j, and for every trip of p
//! `arrival_j - arrival_i + e_j < e_s`, then staying on τ to s' reaches P
//! strictly earlier. RAPTOR does stay on: the scan that set s's time goes on
//! down the pattern and sets s' no later (switching to an earlier trip on the
//! way only lowers the time when arrivals never decrease with the trip index,
//! which is checked, together with R5's `noScheduledOvertaking`; other
//! patterns never dominate). The time limit drops nothing either: if
//! `t_s + e_s` is under it, so is `t_s'`. So when every alighting position
//! of s is dominated, on every timetable, the entry is never the minimum and
//! never ties it (strict inequality: hover routes pick the first minimum in
//! table order, which is kept). Entries at or beyond the egress walk limit
//! are never read and go too. Taking modes out removes whole patterns, so the
//! pruning holds for any subset of patterns.

use crate::propagation::EgressTable;
use crate::raptor::{Transit, UNREACHED};
use std::collections::HashMap;

/// An egress table's arrays, borrowed: an `EgressTable`'s, or arrays mapped from a bundle's files (the Python
/// `Egress.pruned_from`: the table pruned without a whole copy of it in memory first).
#[derive(Clone, Copy)]
pub struct TableView<'a> {
    pub offsets: &'a [usize],
    pub stops: &'a [i32],
    pub costs_mm: &'a [i32],
}

impl<'a> From<&'a EgressTable> for TableView<'a> {
    fn from(t: &'a EgressTable) -> Self {
        TableView { offsets: &t.offsets, stops: &t.stops, costs_mm: &t.costs_mm }
    }
}

/// Per pattern: may it dominate (no overtaking, arrivals non-decreasing with
/// the trip index at every stop)?
fn dominating(t: &Transit) -> Vec<bool> {
    (0..t.running.len())
        .map(|p| {
            if !t.running[p] || !t.no_overtaking[p] {
                return false;
            }
            let len = t.pattern_offsets[p + 1] - t.pattern_offsets[p];
            let base = t.time_offsets[p];
            (1..t.n_trips[p]).all(|k| {
                (0..len).all(|s| t.arrivals[base + k * len + s] >= t.arrivals[base + (k - 1) * len + s])
            })
        })
        .collect()
}

/// Which entries of `table` to keep (see the module doc). `walk_mm`: the egress
/// speed (`costs_mm / walk_mm` seconds, as propagation computes it);
/// `limit_s`: the egress walk limit; `transits`: every timetable queries use.
pub fn egress_keep(table: &EgressTable, walk_mm: i32, limit_s: i32, transits: &[&Transit]) -> Vec<bool> {
    egress_keep_within(table, walk_mm, limit_s, transits, 0)
}

/// `egress_keep` with a tolerance: an entry also goes when the later stop arrives at most
/// `tol_s` seconds later (lossy: results can be up to `tol_s` later; 0 = exact).
pub fn egress_keep_within<'a>(table: impl Into<TableView<'a>>, walk_mm: i32, limit_s: i32, transits: &[&Transit],
                              tol_s: i32) -> Vec<bool> {
    let table = table.into();
    let n_points = table.offsets.len() - 1;
    let n_stops = transits.iter().map(|t| t.n_stops).max().unwrap_or(0)
        .max(table.stops.iter().map(|&s| s as usize + 1).max().unwrap_or(0));
    let dom: Vec<Vec<bool>> = transits.iter().map(|t| dominating(t)).collect();
    // max over trips of arrival_j - arrival_i, memoised per (timetable, pattern, i, j)
    let mut ride: HashMap<(usize, usize, usize, usize), i32> = HashMap::new();
    let mut secs_at = vec![UNREACHED; n_stops];
    let mut keep = vec![false; table.stops.len()];
    for point in 0..n_points {
        let (a, b) = (table.offsets[point], table.offsets[point + 1]);
        for k in a..b {
            let e = table.costs_mm[k] / walk_mm;
            if e < limit_s {
                let st = table.stops[k] as usize;
                secs_at[st] = secs_at[st].min(e);
            }
        }
        for k in a..b {
            let e = table.costs_mm[k] / walk_mm;
            if e >= limit_s {
                continue;
            }
            let s = table.stops[k] as usize;
            let mut needed = false;
            'timetables: for (ti, t) in transits.iter().enumerate() {
                if s >= t.n_stops {
                    continue;
                }
                for &p in &t.stop_patterns[t.stop_pattern_offsets[s]..t.stop_pattern_offsets[s + 1]] {
                    let p = p as usize;
                    if !t.running[p] {
                        continue;
                    }
                    let (off, end) = (t.pattern_offsets[p], t.pattern_offsets[p + 1]);
                    let len = end - off;
                    for i in 0..len {
                        if t.pattern_stops[off + i] as usize != s || !t.dropoff[off + i] {
                            continue;
                        }
                        if !dom[ti][p] {
                            needed = true;
                            break 'timetables;
                        }
                        let dominated = (i + 1..len).any(|j| {
                            let sj = t.pattern_stops[off + j] as usize;
                            let ej = secs_at[sj];
                            if !t.dropoff[off + j] || ej == UNREACHED || ej >= e {
                                return false;
                            }
                            let m = *ride.entry((ti, p, i, j)).or_insert_with(|| {
                                let base = t.time_offsets[p];
                                (0..t.n_trips[p])
                                    .map(|tr| t.arrivals[base + tr * len + j] - t.arrivals[base + tr * len + i])
                                    .max()
                                    .unwrap_or(0)
                            });
                            (m as i64) + (ej as i64) < e as i64 + tol_s as i64
                        });
                        if !dominated {
                            needed = true;
                            break 'timetables;
                        }
                    }
                }
            }
            keep[k] = needed;
        }
        for k in a..b {
            secs_at[table.stops[k] as usize] = UNREACHED;
        }
    }
    keep
}

/// The table without the entries `keep` flags off (its arrays at their size: no spare capacity kept for good).
pub fn filter<'a>(table: impl Into<TableView<'a>>, keep: &[bool]) -> EgressTable {
    let table = table.into();
    let n = keep.iter().filter(|&&k| k).count();
    let mut out = EgressTable { offsets: Vec::with_capacity(table.offsets.len()), stops: Vec::with_capacity(n),
                                costs_mm: Vec::with_capacity(n) };
    out.offsets.push(0);
    for point in 0..table.offsets.len() - 1 {
        for k in table.offsets[point]..table.offsets[point + 1] {
            if keep[k] {
                out.stops.push(table.stops[k]);
                out.costs_mm.push(table.costs_mm[k]);
            }
        }
        out.offsets.push(out.stops.len());
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::propagation::{propagate, PropagationParams};
    use crate::raptor::{Request, Shared, Worker};

    struct Rng(u64);
    impl Rng {
        fn next(&mut self, m: u64) -> u64 {
            self.0 ^= self.0 << 13;
            self.0 ^= self.0 >> 7;
            self.0 ^= self.0 << 17;
            self.0 % m
        }
    }

    /// A random timetable: patterns over a few stops, trips in order, some
    /// overtaking, some without drop-off, transfers between stops.
    fn transit(r: &mut Rng, n_stops: usize) -> Transit {
        let n_pat = 3 + r.next(6) as usize;
        let (mut po, mut ps, mut pu, mut dr) = (vec![0usize], vec![], vec![], vec![]);
        let (mut run, mut nov, mut nt, mut to, mut dep, mut arr) = (vec![], vec![], vec![], vec![], vec![], vec![]);
        for _ in 0..n_pat {
            let len = 2 + r.next(6) as usize;
            for _ in 0..len {
                ps.push(r.next(n_stops as u64) as i32);
                pu.push(r.next(6) != 0);
                dr.push(r.next(6) != 0);
            }
            po.push(ps.len());
            let trips = 1 + r.next(8) as usize;
            let overtake = r.next(4) == 0;
            to.push(dep.len());
            let mut start = 7 * 3600 + r.next(600) as i32;
            for _ in 0..trips {
                let mut t = start + if overtake { r.next(900) as i32 } else { 0 };
                for _ in 0..len {
                    let a = t;
                    let d = a + r.next(60) as i32;
                    arr.push(a);
                    dep.push(d);
                    t = d + 60 + r.next(400) as i32;
                }
                start += 120 + r.next(600) as i32;
            }
            run.push(r.next(8) != 0);
            nov.push(!overtake);
            nt.push(trips);
        }
        let mut spo = vec![0usize];
        let mut spat = vec![];
        for s in 0..n_stops {
            for p in 0..n_pat {
                if ps[po[p]..po[p + 1]].contains(&(s as i32)) {
                    spat.push(p as u32);
                }
            }
            spo.push(spat.len());
        }
        let (mut sto, mut st) = (vec![0usize], vec![]);
        for s in 0..n_stops {
            if r.next(3) == 0 {
                st.extend_from_slice(&[((s + 1) % n_stops) as i32, 50_000 + r.next(300_000) as i32]);
            }
            sto.push(st.len() / 2);
        }
        let sto: Vec<usize> = sto.iter().map(|&x| x * 2).collect();
        Transit {
            n_stops, pattern_offsets: Shared::new(po), pattern_stops: Shared::new(ps), pickup: Shared::new(pu), dropoff: Shared::new(dr), running: run,
            no_overtaking: Shared::new(nov), n_trips: Shared::new(nt), time_offsets: Shared::new(to), departures: Shared::new(dep), arrivals: Shared::new(arr),
            stop_pattern_offsets: Shared::new(spo), stop_patterns: Shared::new(spat), street_transfer_offsets: Shared::new(sto), street_transfers: Shared::new(st),
            gtfs_transfer_offsets: Shared::new(vec![0; n_stops + 1]), gtfs_transfers: Shared::new(vec![]), transfer_masks: None,
        }
    }

    #[test]
    fn pruned_table_gives_identical_minutes_and_first_minimum() {
        let mut r = Rng(0x2545F4914F6CDD1D);
        let mut pruned_total = 0;
        for case in 0..300 {
            let n_stops = 4 + r.next(10) as usize;
            let t = transit(&mut r, n_stops);
            let n_points = 6;
            let mut table = EgressTable { offsets: vec![0], stops: vec![], costs_mm: vec![] };
            for _ in 0..n_points {
                let mut ss: Vec<i32> = (0..n_stops as i32).filter(|_| r.next(2) == 0).collect();
                ss.sort();
                for s in ss {
                    table.stops.push(s);
                    table.costs_mm.push(r.next(2_600_000) as i32);
                }
                table.offsets.push(table.stops.len());
            }
            let walk_mm = 1333;
            let prm = PropagationParams { speed_mm_per_s: walk_mm, egress_limit_s: 1800, max_travel_time_s: 7200 };
            let keep = egress_keep(&table, walk_mm, 1800, &[&t]);
            pruned_total += keep.iter().filter(|&&k| !k).count();
            let small = filter(&table, &keep);
            let access: Vec<i32> = (0..n_stops as i32).filter(|_| r.next(3) == 0).collect();
            if access.is_empty() {
                continue;
            }
            let secs: Vec<i32> = access.iter().map(|_| r.next(600) as i32).collect();
            let req = Request { from_time: 7 * 3600, to_time: 8 * 3600, max_rides: 1 + r.next(4) as usize,
                                max_trip_duration_minutes: 30 + r.next(90) as i32, walk_speed_mm_per_s: walk_mm,
                                max_walk_time_minutes: 30, board_wait_sec: crate::raptor::MINIMUM_BOARD_WAIT_SEC };
            let st = Worker::new(&t, req, &access, &secs).route_layout(false);
            let n_it = req.n_minutes();
            let direct: Vec<i32> = (0..n_points).map(|_| if r.next(2) == 0 { UNREACHED } else { r.next(5000) as i32 }).collect();
            for pct in [50.0, 5.0, 95.0] {
                let full = propagate(&table, &st, n_it, n_stops, &direct, prm, &[pct]);
                let less = propagate(&small, &st, n_it, n_stops, &direct, prm, &[pct]);
                assert_eq!(full, less, "case {case}, percentile {pct}");
            }
            // the first minimum per point and minute (what hover routes pick) is a kept entry
            for it in 0..n_it {
                let row = &st[it * n_stops..(it + 1) * n_stops];
                for pt in 0..n_points {
                    let best = |tb: &EgressTable| {
                        (tb.offsets[pt]..tb.offsets[pt + 1])
                            .filter_map(|k| {
                                let e = tb.costs_mm[k] / walk_mm;
                                let tt = row[tb.stops[k] as usize];
                                (e < 1800 && tt < 7200 && tt + e < 7200).then_some((tt + e, tb.stops[k]))
                            })
                            .min_by_key(|x| x.0)
                    };
                    assert_eq!(best(&table), best(&small), "case {case}, minute {it}, point {pt}");
                }
            }
        }
        assert!(pruned_total > 100, "the test should prune something ({pruned_total})");
    }
}
