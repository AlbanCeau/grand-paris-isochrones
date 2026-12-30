//! Routes, not only times: one departure minute of R5's FastRaptorWorker with
//! predecessors kept, for showing which lines reach a place (live map hover).
//!
//! Same rules as `raptor::Worker` (board wait, pick-up / drop-off, earliest
//! scheduled departure, transfers only from stops reached by a vehicle, trip
//! duration limit), as a fresh search for a single minute: its arrival times
//! equal the worker's with a one-minute window (tested below and from Python).
//! The batch paths (`raptor`, `gpu_raptor`) are untouched.

use crate::raptor::{BitSet, Request, Transit, UNREACHED};

const NONE: i32 = -1;
/// `bt_from` for a stop reached by the access walk.
pub const FROM_ACCESS: i32 = -2;
/// `bt_from` for a stop whose best time is its arrival by vehicle.
pub const FROM_VEHICLE: i32 = -1;

/// How a stop is reached in a round:
/// - `nt_*`: the arrival by vehicle: time, pattern, trip, boarding stop and its
///   departure time, and the round in which it was set (kept in later rounds);
/// - `bt_*`: the best time including transfers, and where it came from: a stop
///   (walking transfer), FROM_VEHICLE or FROM_ACCESS.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Label {
    pub nt_time: i32,
    pub nt_pattern: i32,
    pub nt_trip: i32,
    pub nt_board: i32,
    pub nt_board_time: i32,
    pub nt_round: i32,
    pub bt_time: i32,
    pub bt_from: i32,
}

const NOT_REACHED: Label = Label { nt_time: UNREACHED, nt_pattern: NONE, nt_trip: NONE, nt_board: NONE, nt_board_time: NONE,
                                   nt_round: NONE, bt_time: UNREACHED, bt_from: NONE };

/// A stop's label from a round on, until the next one: `before`, the one it replaces (NO_ENTRY: not reached).
struct Entry {
    label: Label,
    round: u32,
    before: u32,
}

const NO_ENTRY: u32 = u32::MAX;

/// The searches of `route_paths`, one after the other in the same arrays (the trip detail's: a departure each): a search
/// writes the stops it reaches and no other, and the next one clears those.
///
/// A round starts from the previous one's labels (R5's minMergePrevious). They aren't copied: a stop keeps its labels in a
/// chain, one for each round that improved it, and most have one or two.
pub struct Paths {
    entries: Vec<Entry>,
    /// Per stop, its last label (NO_ENTRY: not reached).
    head: Vec<u32>,
    /// Per stop, the last label's `bt_time` and `nt_time`: nearly every arrival and walk is compared with them and dropped,
    /// its stop's label never read.
    best: Vec<i32>,
    by_vehicle: Vec<i32>,
    /// Stops the search has reached, in any round.
    reached: BitSet,
    /// Stops whose best time improved in the previous round, in this one, and those reached by a vehicle in this one.
    updated: BitSet,
    now_updated: BitSet,
    nt_updated: BitSet,
    explore: BitSet,
}

pub fn route_paths(transit: &Transit, request: &Request, access_stops: &[i32], access_times: &[i32], departure: i32) -> Paths {
    let mut p = Paths::new(transit);
    p.search(transit, request, access_stops, access_times, departure, request.max_trip_duration_minutes * 60);
    p
}

impl Paths {
    pub fn new(transit: &Transit) -> Self {
        let set = || BitSet::new(transit.n_stops);
        Paths { entries: Vec::new(), head: vec![NO_ENTRY; transit.n_stops], best: vec![UNREACHED; transit.n_stops],
                by_vehicle: vec![UNREACHED; transit.n_stops], reached: set(), updated: set(), now_updated: set(),
                nt_updated: set(), explore: BitSet::new(transit.running.len()) }
    }

    /// How `stop` is reached after `round` vehicles at most.
    #[inline]
    pub fn at(&self, round: usize, stop: usize) -> &Label {
        let mut e = self.head[stop];
        while e != NO_ENTRY {
            let x = &self.entries[e as usize];
            if x.round as usize <= round {
                return &x.label;
            }
            e = x.before;
        }
        &NOT_REACHED
    }

    /// The label of `stop` in round `r`, the last one, to improve: a new one from the round before's, if it has none yet.
    #[inline]
    fn improve(&mut self, r: usize, stop: usize) -> &mut Label {
        let e = self.head[stop];
        if e == NO_ENTRY || self.entries[e as usize].round as usize != r {
            let label = self.entries.get(e as usize).map_or(NOT_REACHED, |x| x.label);
            self.head[stop] = self.entries.len() as u32;
            self.entries.push(Entry { label, round: r as u32, before: e });
            self.reached.set(stop);
        }
        &mut self.entries[self.head[stop] as usize].label
    }

    /// A stop reached at its best time so far, `time`, from `from` (`bt_from`), in round `r`.
    #[inline]
    fn reach(&mut self, r: usize, stop: usize, time: i32, from: i32) {
        self.best[stop] = time;
        let x = self.improve(r, stop);
        (x.bt_time, x.bt_from) = (time, from);
    }

    /// The departure's search, in place of the one before it. Arrivals `within_s` seconds after the departure or later are
    /// not reached: under the trip limit (R5's), those before it are the same, times and paths, since nothing on the way to
    /// an arrival comes after it.
    pub fn search(&mut self, transit: &Transit, request: &Request, access_stops: &[i32], access_times: &[i32], departure: i32,
                  within_s: i32) {
        let limit = departure + within_s.min(request.max_trip_duration_minutes * 60);
        for s in self.reached.ones() {
            (self.head[s], self.best[s], self.by_vehicle[s]) = (NO_ENTRY, UNREACHED, UNREACHED);
        }
        self.entries.clear();
        for set in [&mut self.reached, &mut self.updated] {
            set.clear();
        }
        for (&s, &t) in access_stops.iter().zip(access_times) {
            let time = t + departure;
            if time < limit && time < self.best[s as usize] {
                self.reach(0, s as usize, time, FROM_ACCESS);
                self.updated.set(s as usize);
            }
        }
        for r in 1..=request.max_rides {
            if self.updated.words.iter().all(|&w| w == 0) {
                break; // this round and those after it are the previous one
            }
            self.round(transit, request, r, limit);
            std::mem::swap(&mut self.updated, &mut self.now_updated);
        }
    }

    fn round(&mut self, transit: &Transit, request: &Request, r: usize, limit: i32) {
        for set in [&mut self.now_updated, &mut self.nt_updated, &mut self.explore] {
            set.clear();
        }
        for stop in self.updated.ones() {
            for &pat in &transit.stop_patterns[transit.stop_pattern_offsets[stop]..transit.stop_pattern_offsets[stop + 1]] {
                if transit.running[pat as usize] {
                    self.explore.set(pat as usize);
                }
            }
        }
        // the sets are read while the labels are written: out of `self` for the round
        let (explore, updated) = (std::mem::take(&mut self.explore.words), std::mem::take(&mut self.updated.words));
        let (explore, updated) = (BitSet { words: explore }, BitSet { words: updated });
        for pat in explore.ones() {
            let (off, end) = (transit.pattern_offsets[pat], transit.pattern_offsets[pat + 1]);
            let len = end - off;
            let base = transit.time_offsets[pat];
            let dep = |trip: i32, s: usize| transit.departures[base + trip as usize * len + s];
            let (stops, pickup, dropoff) = (&transit.pattern_stops[off..end], &transit.pickup[off..end], &transit.dropoff[off..end]);
            let mut arrivals: &[i32] = &[]; // the trip's on board
            let (mut on_trip, mut board, mut board_time) = (NONE, NONE, NONE);
            for (s, ((&stop, &pickup), &dropoff)) in stops.iter().zip(pickup).zip(dropoff).enumerate() {
                let stop = stop as usize;
                if on_trip != NONE && dropoff {
                    let t = arrivals[s];
                    // a stop's best time is never over its arrival by vehicle: one that doesn't beat the second beats neither
                    if t < limit && t < self.by_vehicle[stop] {
                        self.by_vehicle[stop] = t;
                        let x = self.improve(r, stop);
                        *x = Label { nt_time: t, nt_pattern: pat as i32, nt_trip: on_trip, nt_board: board, nt_board_time: board_time,
                                     nt_round: r as i32, ..*x };
                        self.nt_updated.set(stop);
                        if t < self.best[stop] {
                            self.reach(r, stop, t, FROM_VEHICLE);
                            self.now_updated.set(stop);
                        }
                    }
                }
                if updated.get(stop) && pickup {
                    let earliest = self.at(r - 1, stop).bt_time + request.board_wait_sec;
                    if on_trip != NONE && earliest >= dep(on_trip, s) {
                        continue;
                    }
                    let new_trip = if on_trip != NONE && transit.no_overtaking[pat] {
                        let mut best = on_trip;
                        let mut c = on_trip - 1;
                        while c >= 0 && dep(c, s) > earliest {
                            best = c;
                            c -= 1;
                        }
                        best
                    } else {
                        let (mut best, mut best_dep) = (NONE, i32::MAX);
                        for t in 0..transit.n_trips[pat] as i32 {
                            let d = dep(t, s);
                            if d > earliest && d < best_dep {
                                best = t;
                                best_dep = d;
                                if transit.no_overtaking[pat] {
                                    break;
                                }
                            }
                        }
                        best
                    };
                    if new_trip != on_trip {
                        on_trip = new_trip;
                        let row = base + on_trip as usize * len;
                        arrivals = &transit.arrivals[row..row + len];
                        board = stop as i32;
                        board_time = dep(on_trip, s);
                    }
                }
            }
        }
        if r < request.max_rides {
            let walk_mm = request.walk_speed_mm_per_s;
            let max_walk_mm = walk_mm.wrapping_mul(request.max_walk_time_minutes.wrapping_mul(60));
            // doTransfers, from the stops reached by a vehicle this round
            let from = BitSet { words: std::mem::take(&mut self.nt_updated.words) };
            for stop in from.ones() {
                let from_time = self.by_vehicle[stop];
                let (a, b) = (transit.gtfs_transfer_offsets[stop], transit.gtfs_transfer_offsets[stop + 1]);
                for (j, &[target, secs]) in transit.gtfs_transfers[a..b].as_chunks::<2>().0.iter().enumerate() {
                    let (target, t) = (target as usize, from_time + secs);
                    // a master's member: its own pairs only (Transit::transfer_masks)
                    if t < limit && t < self.best[target] && transit.gtfs_transfer_ok(a / 2 + j) {
                        self.reach(r, target, t, stop as i32);
                        self.now_updated.set(target);
                    }
                }
                let (a, b) = (transit.street_transfer_offsets[stop], transit.street_transfer_offsets[stop + 1]);
                for (j, &[target, mm]) in transit.street_transfers[a..b].as_chunks::<2>().0.iter().enumerate() {
                    // walked in less than `left` seconds, else the stop's time stands: compared in mm, no division
                    let target = target as usize;
                    let left = self.best[target].min(limit) as i64 - from_time as i64;
                    if mm < max_walk_mm && (mm as i64) < left * walk_mm as i64 && transit.street_transfer_ok(a / 2 + j) {
                        self.reach(r, target, from_time + mm / walk_mm, stop as i32);
                        self.now_updated.set(target);
                    }
                }
            }
            self.nt_updated = from;
        }
        (self.explore, self.updated) = (explore, updated);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::raptor::{Shared, Worker};

    fn rnd(state: &mut u64, n: u64) -> u64 {
        *state ^= *state << 13;
        *state ^= *state >> 7;
        *state ^= *state << 17;
        *state % n
    }

    /// Random networks: arrivals by vehicle in the last round equal the worker's for each single minute.
    #[test]
    fn same_times_as_the_worker() {
        let mut seed = 88172645463325252u64;
        for _ in 0..40 {
            let n_stops = 30 + rnd(&mut seed, 40) as usize;
            let n_pat = 5 + rnd(&mut seed, 15) as usize;
            let (mut po, mut ps, mut to, mut deps, mut arrs, mut nt) = (vec![0usize], vec![], vec![], vec![], vec![], vec![]);
            let mut noov = vec![];
            for _ in 0..n_pat {
                let len = 2 + rnd(&mut seed, 8) as usize;
                let stops: Vec<i32> = (0..len).map(|_| rnd(&mut seed, n_stops as u64) as i32).collect();
                let trips = 1 + rnd(&mut seed, 6) as usize;
                to.push(deps.len());
                for t in 0..trips {
                    let mut time = 7 * 3600 + (t as i32) * 600 + rnd(&mut seed, 300) as i32;
                    for _ in 0..len {
                        arrs.push(time);
                        time += rnd(&mut seed, 60) as i32;
                        deps.push(time);
                        time += 60 + rnd(&mut seed, 400) as i32;
                    }
                }
                let d: &[i32] = &deps[to[to.len() - 1]..];
                noov.push((len..d.len()).all(|i| d[i - len] <= d[i])); // no trip leaves a stop before the one ahead of it
                ps.extend(stops);
                po.push(ps.len());
                nt.push(trips);
            }
            let mut spo = vec![0usize];
            let mut sp = vec![];
            for s in 0..n_stops {
                for p in 0..n_pat {
                    if ps[po[p]..po[p + 1]].contains(&(s as i32)) {
                        sp.push(p as u32);
                    }
                }
                spo.push(sp.len());
            }
            let mut sto = vec![0usize];
            let mut st = vec![];
            for _ in 0..n_stops {
                for _ in 0..rnd(&mut seed, 3) {
                    st.push(rnd(&mut seed, n_stops as u64) as i32);
                    st.push(rnd(&mut seed, 900_000) as i32);
                }
                sto.push(st.len());
            }
            let n_ps = ps.len();
            let transit = Transit {
                n_stops,
                pattern_offsets: Shared::new(po),
                pattern_stops: Shared::new(ps),
                pickup: Shared::new(vec![true; n_ps]),
                dropoff: Shared::new(vec![true; n_ps]),
                running: vec![true; n_pat],
                no_overtaking: Shared::new(noov),
                n_trips: Shared::new(nt),
                time_offsets: Shared::new(to),
                departures: Shared::new(deps),
                arrivals: Shared::new(arrs),
                stop_pattern_offsets: Shared::new(spo),
                stop_patterns: Shared::new(sp),
                street_transfer_offsets: Shared::new(sto),
                street_transfers: Shared::new(st),
                gtfs_transfer_offsets: Shared::new(vec![0; n_stops + 1]),
                gtfs_transfers: Shared::new(vec![]),
                transfer_masks: None,
            };
            let access_stops: Vec<i32> = (0..3).map(|_| rnd(&mut seed, n_stops as u64) as i32).collect();
            let access_times: Vec<i32> = (0..3).map(|_| rnd(&mut seed, 600) as i32).collect();
            for minute in [0, 7, 23] {
                let from = 7 * 3600 + minute * 60;
                let req = Request { from_time: from, to_time: from + 60, max_rides: 4, max_trip_duration_minutes: 120,
                                    walk_speed_mm_per_s: 1300, max_walk_time_minutes: 20, board_wait_sec: crate::raptor::MINIMUM_BOARD_WAIT_SEC };
                let w = Worker::new(&transit, req, &access_stops, &access_times).route();
                let p = route_paths(&transit, &req, &access_stops, &access_times, from);
                for s in 0..n_stops {
                    let expect = if w[s] == UNREACHED { UNREACHED } else { w[s] + from };
                    assert_eq!(p.at(req.max_rides, s).nt_time, expect, "stop {s}, minute {minute}");
                }
            }
        }
    }

    /// A search in the arrays of others, cut at a time of its own: what a fresh one finds before that time, times and
    /// paths, in every round, and nothing after it.
    #[test]
    fn a_search_in_used_arrays_cut_short_is_the_fresh_one() {
        let mut rng = crate::raptor::tests::Rng(0x2545F4914F6CDD1D);
        let (mut same, mut cut) = (0usize, 0usize);
        for case in 0..900 {
            let t = crate::raptor::tests::random_network(&mut rng);
            let from_time = 7 * 3600 + 1800 + rng.next(3600) as i32;
            let request = Request { from_time, to_time: from_time + 60, max_rides: 1 + rng.next(6) as usize,
                                    max_trip_duration_minutes: 5 + rng.next(90) as i32, walk_speed_mm_per_s: 900 + rng.next(800) as i32,
                                    max_walk_time_minutes: 3 + rng.next(30) as i32,
                                    board_wait_sec: crate::raptor::MINIMUM_BOARD_WAIT_SEC };
            let (stops, secs): (Vec<i32>, Vec<i32>) =
                (0..1 + rng.next(5)).map(|_| (rng.next(t.n_stops as u64) as i32, rng.next(900) as i32)).unzip();
            let mut used = Paths::new(&t);
            for _ in 0..5 {
                let departure = from_time + 60 * rng.next(60) as i32;
                let within = 1 + rng.next(60 * request.max_trip_duration_minutes as u64) as i32;
                let whole = route_paths(&t, &request, &stops, &secs, departure);
                used.search(&t, &request, &stops, &secs, departure, within);
                for r in 0..=request.max_rides {
                    for s in 0..t.n_stops {
                        let (a, b) = (whole.at(r, s), used.at(r, s));
                        let vehicle = |x: &Label| (x.nt_time, x.nt_pattern, x.nt_trip, x.nt_board, x.nt_board_time, x.nt_round);
                        let (v, w) = if a.nt_time < departure + within { (*a, 1) } else { (NOT_REACHED, 0) };
                        assert_eq!(vehicle(b), vehicle(&v), "case {case}, round {r}, stop {s}: by vehicle");
                        let best = if a.bt_time < departure + within { (a.bt_time, a.bt_from) } else { (UNREACHED, NONE) };
                        assert_eq!((b.bt_time, b.bt_from), best, "case {case}, round {r}, stop {s}: best");
                        same += w;
                        cut += (w == 0 && a.nt_time != UNREACHED) as usize;
                    }
                }
            }
        }
        assert!(same > 50_000 && cut > 50_000, "same {same}, cut {cut}");
    }
}
