//! The timed rider (ticket #60, the user's rule of 2026-12-21, NOTES.md "An adaptive margin at changes").
//!
//! Two riders. The show up and go rider is R5's search as it is (`raptor::Worker`), untouched. The timed rider:
//! - **plans** like a trip planner (PRIM): IDFM's declared change times as published (the raw feed's
//!   transfers.txt), 2 min at a same stop, the model's walk plus 2 min where IDFM declares nothing between two
//!   stops the model links; the first boarding as the model's (the walk to the stop and the boarding wait);
//! - **rides** the plan's stops with the model's own change times: at each change it stands on the planned platform
//!   and, from the moment it is ready, takes the vehicle that reaches the next planned stop first, of any line
//!   serving the two stops in that order (the user's refinement, NOTES.md 2026-12-21 "The timed rider en route":
//!   "will simply not wait for the next train or the next bus, and will take whichever line is faster to get them to
//!   their next transfer"). Earlier than planned when the model's change is shorter, later when it is longer;
//! - leaves the start 3 min early when the next vehicle to its first planned stop after the planned one is 15 min or
//!   more away (the early margin).
//!
//! The planner is R5's range RAPTOR with two labels per stop and round instead of one: the arrival by vehicle
//! (`nt`, what propagation reads, as R5's `bestNonTransferTimes`) and the time from which the stop's departures can
//! be boarded (`br`, R5's `bestTimes` with the same-stop margin added to an arrival by vehicle). Boarding takes a
//! trip leaving after `br` plus the boarding wait, as R5 (`dep > br + board_wait`); a planner's change time C
//! (board a trip leaving C or more after arriving, as PRIM) is stored as `C - board_wait - 1`. With the model's own
//! transfers, no margin (`PlannerRules::model`) the search is R5's, label for label (tested on random networks), and
//! the ride is the plan wherever a pattern's first trip to leave a stop is also the first to reach the next ones (R5
//! boards the first to leave, the rider takes the first to arrive).
//! Each label carries the ride along its plan: the rider's arrival (`rv`) for a vehicle label, the time the rider
//! stands on the platform (`rr`) for a boarding label, and whether the plan starts with the early margin. A ride is
//! computed when its label is set, from the boarding label's ride, so a journey's ride is worked out once along the
//! search's own tree, not again per stop and minute.
//!
//! Propagation (`rider_minutes`): per grid point and departure minute, the plan is the stop with the best planned
//! arrival plus its egress walk (or the walk all the way, the planner's choice); the rider's time is that stop's
//! ridden arrival plus the walk. Over the window the minutes are aggregated as the timed departure
//! (`propagation::timed_values`): each distinct ridden arrival is one trip, taken at the latest minute that rides to
//! it, plus the early margin of that minute's plan; the median over the trips, never above the median over the
//! minutes of the rider showing up and riding the plan. With the model's transfers and no margin, the same minutes
//! as `propagate_timed_by_stop` (tested).

use crate::propagation::{percentile_index, Egress, PropagationParams, TIMED_RANKS};
use crate::raptor::{ride_tag, BitSet, Request, Transit, TAG_WALK, UNREACHED};
use std::collections::HashMap;
use std::hash::{BuildHasherDefault, Hasher};
use std::sync::{Arc, Mutex, Weak};

/// A ridden time that can't be ridden (no vehicle to the next planned stop after the rider is ready).
pub const RIDE_NONE: i32 = i32::MAX;
/// `rr` of a boarding label reached by the access walk: the rider rides the planned trip.
const FIRST: i32 = i32::MIN;
/// The early margin's flag in `RiderTimes::ridden`.
pub const EARLY_BIT: i32 = 1 << 30;
const NONE: i32 = -1;
/// `br_from` of a boarding label: the same stop's arrival by vehicle, or the access walk (else the stop changed from).
pub const FROM_SAME: i32 = -1;
pub const FROM_ACCESS: i32 = -2;

/// The planner's margins.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct PlannerRules {
    /// Added to the model's change time where IDFM declares none (PRIM: the walk plus 2 min).
    pub undeclared_extra_s: i32,
    /// Re-boarding at the stop just alighted (PRIM: 2 min).
    pub same_stop_s: i32,
    /// The early margin at the start, and from which wait for the first line's next trip it applies.
    pub early_s: i32,
    pub early_headway_s: i32,
}

impl PlannerRules {
    /// PRIM's (results/prim_margins, NOTES.md 2026-12-21) and the user's start margin.
    pub const PRIM: PlannerRules =
        PlannerRules { undeclared_extra_s: 120, same_stop_s: 120, early_s: 180, early_headway_s: 15 * 60 };

    /// The model's own change times and no margin: the planner is then R5's search (tests).
    pub fn model(board_wait_sec: i32) -> Self {
        PlannerRules { undeclared_extra_s: board_wait_sec + 1, same_stop_s: board_wait_sec + 1, early_s: 0,
                       early_headway_s: i32::MAX }
    }
}

/// What the planner knows beyond the timetable: IDFM's declared change times between stops (as published), its
/// margins.
pub struct Planner {
    declared_offsets: Vec<usize>,
    declared_targets: Vec<i32>,
    declared_secs: Vec<i32>,
    pub rules: PlannerRules,
    /// The change times of the last timetable's transfer pairs (`changes`), kept from search to search.
    changes: Mutex<Option<Arc<Changes>>>,
}

/// The planner's change time of every transfer pair of a timetable's transfers, as `transfers` adds it to an arrival
/// (`declared` or the model's time plus `undeclared_extra_s`, less the boarding wait and 1 s), computed once for the
/// transfers and the walking settings instead of at each label a search sets (a binary search per pair: ~30% of
/// the search). 16 bits a pair (a master network's ~675,000 street pairs: 1.35 MB, ~4 ms to build), the same
/// seconds; a pair out of 16 bits: none kept (`fit`), each looked up as before.
struct Changes {
    /// The transfers they are for (a weak reference: the timetable's arrays aren't kept, and no other array can
    /// take their address while this one is held) and the settings.
    gtfs_of: Weak<Vec<i32>>,
    street_of: Weak<Vec<i32>>,
    walk_mm: i32,
    max_walk_mm: i32,
    adjust: i32,
    /// per GTFS pair, per street pair (within the walking limit, else 0: never read)
    gtfs: Vec<i16>,
    street: Vec<i16>,
    fit: bool,
}

impl Changes {
    fn of(&self, transit: &Transit, walk_mm: i32, max_walk_mm: i32, adjust: i32) -> bool {
        std::ptr::eq(self.gtfs_of.as_ptr(), Arc::as_ptr(&transit.gtfs_transfers))
            && std::ptr::eq(self.street_of.as_ptr(), Arc::as_ptr(&transit.street_transfers))
            && (self.walk_mm, self.max_walk_mm, self.adjust) == (walk_mm, max_walk_mm, adjust)
    }
}

impl Planner {
    /// `declared_*`: CSR by the stop changed from (`n_stops + 1` offsets), targets ascending within a stop, the
    /// declared seconds (PRIM's change time: board a trip leaving that much or more after arriving).
    pub fn new(n_stops: usize, declared_offsets: Vec<usize>, declared_targets: Vec<i32>, declared_secs: Vec<i32>,
               rules: PlannerRules) -> Result<Self, String> {
        if declared_offsets.len() != n_stops + 1 || declared_offsets[n_stops] != declared_targets.len()
            || declared_secs.len() != declared_targets.len() || declared_offsets.windows(2).any(|w| w[0] > w[1])
        {
            return Err("declared transfers: inconsistent CSR".into());
        }
        for s in 0..n_stops {
            let t = &declared_targets[declared_offsets[s]..declared_offsets[s + 1]];
            if t.windows(2).any(|w| w[0] >= w[1]) || t.iter().any(|&x| x < 0 || x as usize >= n_stops) {
                return Err(format!("declared transfers of stop {s}: targets not ascending or out of range"));
            }
        }
        Ok(Planner { declared_offsets, declared_targets, declared_secs, rules, changes: Mutex::new(None) })
    }

    /// No declared time.
    pub fn without_declared(n_stops: usize, rules: PlannerRules) -> Self {
        Planner::new(n_stops, vec![0; n_stops + 1], vec![], vec![], rules).unwrap()
    }

    /// The stops it knows.
    pub fn n_stops(&self) -> usize {
        self.declared_offsets.len() - 1
    }

    /// Resident bytes (memory reports), the change times kept (`changes`) included.
    pub fn bytes(&self) -> usize {
        let changes = self.changes.lock().unwrap().as_ref().map_or(0, |c| 2 * (c.gtfs.len() + c.street.len()));
        8 * self.declared_offsets.len() + 4 * (self.declared_targets.len() + self.declared_secs.len()) + changes
    }

    fn declared(&self, from: usize, to: i32) -> Option<i32> {
        let (a, b) = (self.declared_offsets[from], self.declared_offsets[from + 1]);
        self.declared_targets[a..b].binary_search(&to).ok().map(|k| self.declared_secs[a + k])
    }

    /// The planner's change time from `stop` to `target`, the model's being `model_s`, less `adjust` (`transfers`).
    #[inline]
    fn change(&self, stop: usize, target: i32, model_s: i32, adjust: i32) -> i32 {
        self.declared(stop, target).unwrap_or(model_s + self.rules.undeclared_extra_s) - adjust
    }

    /// The change times of `transit`'s transfer pairs for `request`'s walk (`Changes`): the last ones when they are
    /// for the same transfers and settings, else computed (and kept in their place). None: they don't fit 16 bits.
    fn changes(&self, transit: &Transit, request: &Request) -> Option<Arc<Changes>> {
        let walk_mm = request.walk_speed_mm_per_s;
        let max_walk_mm = walk_mm.wrapping_mul(request.max_walk_time_minutes.wrapping_mul(60));
        let adjust = request.board_wait_sec + 1;
        let mut kept = self.changes.lock().unwrap();
        if let Some(c) = kept.as_ref().filter(|c| c.of(transit, walk_mm, max_walk_mm, adjust)) {
            return c.fit.then(|| c.clone());
        }
        *kept = None; // the last ones let go first
        let narrow = |v: i32, fit: &mut bool| {
            *fit &= (i16::MIN as i32..=i16::MAX as i32).contains(&v);
            v as i16
        };
        let mut fit = true;
        let (mut gtfs, mut street) = (Vec::new(), Vec::new());
        for stop in 0..transit.n_stops {
            let (ga, gb) = (transit.gtfs_transfer_offsets[stop], transit.gtfs_transfer_offsets[stop + 1]);
            for c in transit.gtfs_transfers[ga..gb].as_chunks::<2>().0 {
                gtfs.push(narrow(self.change(stop, c[0], c[1], adjust), &mut fit));
            }
            let (sa, sb) = (transit.street_transfer_offsets[stop], transit.street_transfer_offsets[stop + 1]);
            for c in transit.street_transfers[sa..sb].as_chunks::<2>().0 {
                street.push(if c[1] < max_walk_mm { narrow(self.change(stop, c[0], c[1] / walk_mm, adjust), &mut fit) } else { 0 });
            }
        }
        let c = Arc::new(Changes { gtfs_of: Arc::downgrade(&transit.gtfs_transfers),
                                   street_of: Arc::downgrade(&transit.street_transfers), walk_mm, max_walk_mm, adjust,
                                   gtfs: if fit { gtfs } else { Vec::new() }, street: if fit { street } else { Vec::new() },
                                   fit });
        *kept = Some(c.clone());
        fit.then_some(c)
    }
}

/// The planner's and the rider's times per stop and departure minute, laid out [stop][minute] (latest departure
/// first, as `Worker::route_layout(true)`), 16 bits each (ticket #41: the browser engine's memory, half of i32's):
/// - `planned(i)`: R5's travel time (UNREACHED past the trip limit), seconds after the minute's departure. A plan is
///   under the trip limit (`RiderWorker::route` asserts that it fits, 120 min = 7,200 s on the map);
/// - `ridden(i)`: the rider's along the same plan, its early margin in `EARLY_BIT` (RIDE_NONE: can't be ridden or
///   not planned or not ridden within the trip limit: the ride is cut there, `scan_round`);
/// - `tag(i)`: the plan's line tag (`raptor::ride_tag`), when asked (`RiderWorker::with_tags` checks that they fit).
///
/// Reading them gives the i32 values the rider computed, bit for bit.
pub struct RiderTimes {
    pub n_it: usize,
    planned: Vec<u16>,
    ridden: Vec<u16>,
    /// `EARLY_BIT` of each ridden time, a bit per stop and minute
    early: Vec<u64>,
    tags: Option<Vec<u16>>,
}

/// No planned time (UNREACHED), no ride (RIDE_NONE).
pub const NO_TIME: u16 = u16::MAX;

impl RiderTimes {
    pub fn empty(n_it: usize, n_stops: usize, tagged: bool) -> Self {
        let n = n_it * n_stops;
        RiderTimes { n_it, planned: vec![NO_TIME; n], ridden: vec![NO_TIME; n], early: vec![0; n.div_ceil(64)],
                     tags: tagged.then(|| vec![TAG_WALK as u16; n]) }
    }

    /// From i32 times laid out as `planned`, `ridden` and `tag` read them (tests, inputs).
    pub fn from_i32(n_it: usize, planned: &[i32], ridden: &[i32], tags: Option<&[i32]>) -> Self {
        assert_eq!(planned.len(), ridden.len());
        let mut rt = RiderTimes::empty(n_it, planned.len() / n_it.max(1), tags.is_some());
        assert_eq!(rt.planned.len(), planned.len(), "times not a whole number of stops");
        for i in 0..planned.len() {
            rt.set(i, planned[i], ridden[i], tags.map_or(TAG_WALK, |t| t[i]));
        }
        rt
    }

    /// Stops times minutes.
    #[inline]
    pub fn len(&self) -> usize {
        self.planned.len()
    }

    #[inline]
    pub fn is_empty(&self) -> bool {
        self.planned.is_empty()
    }

    pub fn tagged(&self) -> bool {
        self.tags.is_some()
    }

    #[inline]
    pub fn planned(&self, i: usize) -> i32 {
        decode_planned(self.planned[i])
    }

    /// The planned times of a stop, every minute, as stored (`decode_planned`).
    #[inline]
    pub fn planned_row(&self, stop: usize) -> &[u16] {
        &self.planned[stop * self.n_it..(stop + 1) * self.n_it]
    }

    #[inline]
    pub fn ridden(&self, i: usize) -> i32 {
        let r = self.ridden[i];
        if r == NO_TIME {
            return RIDE_NONE;
        }
        r as i32 | if self.early[i / 64] >> (i % 64) & 1 == 1 { EARLY_BIT } else { 0 }
    }

    #[inline]
    pub fn tag(&self, i: usize) -> i32 {
        self.tags.as_ref().expect("rider times without tags")[i] as i32
    }

    /// Writes one stop and minute: a planned time under 65,535 s or UNREACHED, a ridden one (seconds, its
    /// `EARLY_BIT`) or RIDE_NONE, a tag of 16 bits.
    fn set(&mut self, i: usize, planned: i32, ridden: i32, tag: i32) {
        self.planned[i] = if planned == UNREACHED {
            NO_TIME
        } else {
            assert!((0..NO_TIME as i32).contains(&planned), "a planned time of {planned} s doesn't fit 16 bits");
            planned as u16
        };
        let (w, b) = (i / 64, 1u64 << (i % 64));
        self.early[w] &= !b;
        self.ridden[i] = if ridden == RIDE_NONE {
            NO_TIME
        } else {
            let secs = ridden & !EARLY_BIT;
            assert!(secs >= 0, "a ridden time of {secs} s");
            if ridden & EARLY_BIT != 0 {
                self.early[w] |= b;
            }
            assert!(secs < NO_TIME as i32, "a ridden time of {secs} s doesn't fit 16 bits");
            secs as u16
        };
        if let Some(t) = self.tags.as_mut() {
            assert!((0..=u16::MAX as i32).contains(&tag), "a tag of {tag} doesn't fit 16 bits");
            t[i] = tag as u16;
        }
    }

    /// The planned times as i32 (tests, Python).
    pub fn planned_i32(&self) -> Vec<i32> {
        (0..self.len()).map(|i| self.planned(i)).collect()
    }

    /// The ridden times as i32 (tests, Python).
    pub fn ridden_i32(&self) -> Vec<i32> {
        (0..self.len()).map(|i| self.ridden(i)).collect()
    }

    /// Resident bytes (memory reports).
    pub fn bytes(&self) -> usize {
        2 * (self.planned.len() + self.ridden.len() + self.tags.as_ref().map_or(0, |t| t.len())) + 8 * self.early.len()
    }
}

/// A stored planned time as the i32 the rider computed (UNREACHED for `NO_TIME`).
#[inline]
pub fn decode_planned(t: u16) -> i32 {
    if t == NO_TIME { UNREACHED } else { t as i32 }
}

/// A single minute's plan, traced (routes): per round and stop, flattened [round][stop]. A vehicle label's planned
/// pattern, trip and positions on it (boarding, alighting), a boarding label's round and where from: the path to a
/// stop, which `traced_legs` then rides.
#[derive(Clone, Default)]
struct Trace {
    nt_round: Vec<u8>,
    nt_pattern: Vec<i32>,
    nt_trip: Vec<i32>,
    nt_board_pos: Vec<u16>,
    nt_alight_pos: Vec<u16>,
    /// the ride's pattern and departure, when the search rides (tests: the rides along the search's tree)
    #[cfg(test)]
    nt_rpattern: Vec<i32>,
    #[cfg(test)]
    nt_rdep: Vec<i32>,
    br_round: Vec<u8>,
    br_from: Vec<i32>,
}

/// One round's labels (`raptor::State`'s, doubled, with the rides).
#[derive(Clone)]
struct PState {
    departure_time: i32,
    max_duration_seconds: i32,
    nt: Vec<i32>,
    br: Vec<i32>,
    /// rides: the rider's arrival of a vehicle label, the time on the platform of a boarding label (FIRST: from the
    /// access walk), the plan's early margin (bit 0 vehicle label, bit 1 boarding label); empty when the search
    /// doesn't ride (`rides`: a hover route's trace, ridden along its path only)
    rides: bool,
    rv: Vec<i32>,
    rr: Vec<i32>,
    early: Vec<u8>,
    /// line tags, 16 bits (`RiderWorker::with_tags` checks that they fit)
    nt_tag: Vec<u16>,
    br_tag: Vec<u16>,
    nt_upd: BitSet,
    br_upd: BitSet,
    touched: BitSet,
    trace: Option<Box<Trace>>,
}

impl PState {
    fn new(n: usize, max_duration_seconds: i32, departure_time: i32, tags: bool, trace: bool, rides: bool) -> Self {
        let m = if rides { n } else { 0 };
        PState {
            departure_time,
            max_duration_seconds,
            nt: vec![UNREACHED; n],
            br: vec![UNREACHED; n],
            rides,
            rv: vec![RIDE_NONE; m],
            rr: vec![RIDE_NONE; m],
            early: vec![0; m],
            nt_tag: if tags { vec![TAG_WALK as u16; n] } else { Vec::new() },
            br_tag: if tags { vec![TAG_WALK as u16; n] } else { Vec::new() },
            nt_upd: BitSet::new(n),
            br_upd: BitSet::new(n),
            touched: BitSet::new(n),
            trace: trace.then(|| Box::new(Trace {
                nt_round: vec![0; n], nt_pattern: vec![NONE; n], nt_trip: vec![NONE; n], nt_board_pos: vec![0; n],
                nt_alight_pos: vec![0; n], #[cfg(test)] nt_rpattern: vec![NONE; m], #[cfg(test)] nt_rdep: vec![NONE; m],
                br_round: vec![0; n], br_from: vec![NONE; n],
            })),
        }
    }

    #[inline]
    fn limit(&self) -> i32 {
        self.departure_time + self.max_duration_seconds
    }

    fn set_departure_time(&mut self, departure_time: i32) {
        assert_eq!(self.departure_time - departure_time, 60, "departure times step back one minute");
        self.departure_time = departure_time;
        self.nt_upd.clear();
        self.br_upd.clear();
        self.touched.clear();
    }

    /// `raptor::State::min_merge_previous`, both labels with their rides (ties take the previous round's).
    fn min_merge_previous(&mut self, previous: &PState) {
        let tags = !self.nt_tag.is_empty();
        for w in 0..self.touched.words.len() {
            let mut bits = previous.touched.words[w] | previous.nt_upd.words[w] | previous.br_upd.words[w];
            self.touched.words[w] = bits;
            while bits != 0 {
                let s = w * 64 + bits.trailing_zeros() as usize;
                bits &= bits - 1;
                if previous.nt[s] <= self.nt[s] {
                    self.nt[s] = previous.nt[s];
                    if self.rides {
                        self.rv[s] = previous.rv[s];
                        self.early[s] = (self.early[s] & 2) | (previous.early[s] & 1);
                    }
                    if tags {
                        self.nt_tag[s] = previous.nt_tag[s];
                    }
                    if let (Some(t), Some(pt)) = (self.trace.as_mut(), previous.trace.as_ref()) {
                        t.nt_round[s] = pt.nt_round[s];
                        t.nt_pattern[s] = pt.nt_pattern[s];
                        t.nt_trip[s] = pt.nt_trip[s];
                        t.nt_board_pos[s] = pt.nt_board_pos[s];
                        t.nt_alight_pos[s] = pt.nt_alight_pos[s];
                        #[cfg(test)]
                        if self.rides {
                            t.nt_rpattern[s] = pt.nt_rpattern[s];
                            t.nt_rdep[s] = pt.nt_rdep[s];
                        }
                    }
                }
                if previous.br[s] <= self.br[s] {
                    self.br[s] = previous.br[s];
                    if self.rides {
                        self.rr[s] = previous.rr[s];
                        self.early[s] = (self.early[s] & 1) | (previous.early[s] & 2);
                    }
                    if tags {
                        self.br_tag[s] = previous.br_tag[s];
                    }
                    if let (Some(t), Some(pt)) = (self.trace.as_mut(), previous.trace.as_ref()) {
                        t.br_round[s] = pt.br_round[s];
                        t.br_from[s] = pt.br_from[s];
                    }
                }
            }
        }
    }
}

/// A trip of a line from a stop to a stop: pattern, trip, departure, arrival.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Ride {
    pub pattern: u32,
    pub trip: i32,
    pub dep: i32,
    pub arr: i32,
}

/// The first trip of pattern `p` (`len` stops, times from `base`) leaving position `pos` after `after`, as R5 finds
/// it (`findEarliestScheduledDeparture`: the lowest departure, the first trip among equal ones).
fn first_trip_on(t: &Transit, p: usize, pos: usize, after: i32) -> Option<i32> {
    let len = t.pattern_offsets[p + 1] - t.pattern_offsets[p];
    let base = t.time_offsets[p];
    let n = t.n_trips[p];
    let dep = |k: usize| t.departures[base + k * len + pos];
    if t.no_overtaking[p] {
        // departures ascending with the trip: the first one after `after`
        let k = {
            let (mut lo, mut hi) = (0usize, n);
            while lo < hi {
                let mid = (lo + hi) / 2;
                if dep(mid) > after { hi = mid } else { lo = mid + 1 }
            }
            lo
        };
        return (k < n).then_some(k as i32);
    }
    let (mut best, mut best_dep) = (NONE, i32::MAX);
    for k in 0..n {
        let d = dep(k);
        if d > after && d < best_dep {
            best = k as i32;
            best_dep = d;
        }
    }
    (best != NONE).then_some(best)
}

/// The rider's search: R5's range RAPTOR planning with the planner's change times, each label with its ride.
pub struct RiderWorker<'a> {
    transit: &'a Transit,
    planner: &'a Planner,
    request: Request,
    access_stops: &'a [i32],
    access_times: &'a [i32],
    states: Vec<PState>,
    to_explore: BitSet,
    pattern_tags: &'a [i32],
    trace: bool,
    /// Whether the search rides each label (false: a hover route's trace, `traced_legs`, rides its path afterwards)
    rides: bool,
    /// (boarding stop, alighting stop) -> the patterns serving them in that order, with their positions
    positions: Positions,
    /// Rides cut at the trip limit (the user, 2026-12-22: a ride arriving past it is not reached, nothing past it is
    /// looked up or kept); false: the first version's rides to any hour (tests: the same maps and routes).
    cut: bool,
    /// The planner's change times of the timetable's pairs (`Planner::changes`), None: looked up per pair.
    changes: Option<Arc<Changes>>,
}

impl<'a> RiderWorker<'a> {
    pub fn new(transit: &'a Transit, planner: &'a Planner, request: Request, access_stops: &'a [i32],
               access_times: &'a [i32]) -> Self {
        assert_eq!(access_stops.len(), access_times.len());
        assert_eq!(planner.n_stops(), transit.n_stops, "the planner's stops are the timetable's");
        RiderWorker { transit, planner, request, access_stops, access_times, states: Vec::new(),
                      to_explore: BitSet::new(transit.running.len()), pattern_tags: &[], trace: false,
                      rides: true, positions: Positions::default(), cut: true, changes: planner.changes(transit, &request) }
    }

    /// The plans' line tags too (`Worker::with_tags`).
    pub fn with_tags(mut self, pattern_tags: &'a [i32]) -> Self {
        assert_eq!(pattern_tags.len(), self.transit.running.len(), "one tag per pattern");
        // a tag is a line's ((line + 1) << 1, a feeder's bit set at most): 16 bits (`RiderTimes`)
        assert!(pattern_tags.iter().all(|&t| t < (1 << 15) - 1), "a line tag past 16 bits");
        self.pattern_tags = pattern_tags;
        self
    }

    fn n_iterations(&self) -> usize {
        ((self.request.to_time - self.request.from_time) / 60) as usize
    }

    /// The planner's and the rider's times, [stop][minute] (`RiderTimes`).
    /// The rides kept up to: the trip limit, after the minute's departure.
    fn cut_s(&self) -> i32 {
        if self.cut { self.request.max_trip_duration_minutes * 60 } else { EARLY_BIT }
    }

    pub fn route(mut self) -> RiderTimes {
        let n = self.transit.n_stops;
        let n_it = self.n_iterations();
        let tagged = !self.pattern_tags.is_empty();
        // a planned time is under the trip limit: 16 bits (`RiderTimes`)
        assert!(self.request.max_trip_duration_minutes * 60 <= NO_TIME as i32, "a trip limit past 16 bits of seconds");
        let mut out = RiderTimes::empty(n_it, n, tagged);
        let mut departure_time = self.request.to_time - 60;
        let mut it = 0;
        while departure_time >= self.request.from_time {
            self.run_minute(departure_time);
            let st = &self.states[self.request.max_rides];
            let limit = st.limit();
            for s in 0..n {
                let a = st.nt[s];
                if a >= limit {
                    continue;
                }
                let rv = st.rv[s];
                let mut ridden = RIDE_NONE;
                if rv != RIDE_NONE {
                    let rel = rv as i64 - departure_time as i64;
                    // a label kept from a later minute can ride past this minute's limit: not reached
                    if (0..self.cut_s() as i64).contains(&rel) {
                        ridden = rel as i32 | if st.early[s] & 1 == 1 { EARLY_BIT } else { 0 };
                    }
                }
                out.set(s * n_it + it, a - departure_time, ridden, if tagged { st.nt_tag[s] as i32 } else { TAG_WALK });
            }
            it += 1;
            departure_time -= 60;
        }
        out
    }

    fn run_minute(&mut self, departure_time: i32) {
        if self.states.is_empty() {
            let max_duration = self.request.max_trip_duration_minutes * 60;
            let tags = !self.pattern_tags.is_empty();
            self.states = (0..=self.request.max_rides)
                .map(|_| PState::new(self.transit.n_stops, max_duration, departure_time, tags, self.trace, self.rides))
                .collect();
        } else {
            for s in self.states.iter_mut() {
                s.set_departure_time(departure_time);
            }
        }
        let s0 = &mut self.states[0];
        for (&stop, &t) in self.access_stops.iter().zip(self.access_times) {
            let (stop, time) = (stop as usize, t + departure_time);
            if time < s0.limit() && time < s0.br[stop] {
                s0.br[stop] = time;
                if s0.rides {
                    s0.rr[stop] = FIRST;
                    s0.early[stop] &= 1;
                }
                s0.br_upd.set(stop);
                if !s0.br_tag.is_empty() {
                    s0.br_tag[stop] = TAG_WALK as u16;
                }
                if let Some(t) = s0.trace.as_mut() {
                    t.br_round[stop] = 0;
                    t.br_from[stop] = FROM_ACCESS;
                }
            }
        }
        for round in 1..=self.request.max_rides {
            let (before, after) = self.states.split_at_mut(round);
            let previous = &before[round - 1];
            let state = &mut after[0];
            state.min_merge_previous(previous);
            scan_round(self.transit, self.planner, &self.request, &mut self.to_explore, previous, state,
                       self.pattern_tags, &mut self.positions, round, self.cut);
            if round < self.request.max_rides {
                transfers(self.transit, self.planner, self.changes.as_deref(), &self.request, state, round, self.cut);
            }
        }
    }
}

/// The patterns serving stop `board` then stop `alight`, with their positions (pick-up there, drop-off here; every
/// pair in that order where a pattern visits a stop twice), running or not, cached per click: per pair of stops a
/// range of one list (a click asks for ~60,000 pairs: one allocation, not one per pair; ticket #41).
#[derive(Default)]
struct Positions {
    /// (board << 32 | alight) -> start, end in `list`
    index: HashMap<u64, (u32, u32), BuildHasherDefault<PairHash>>,
    list: Vec<(u32, u32, u32)>,
    /// The first trips found leaving after `firsts_after` (patterns without overtaking): (pattern, position, trip or
    /// NONE). A boarding's rides to each next stop all start from the same moment and look up the same patterns.
    firsts: Vec<(u32, u32, i32)>,
    firsts_after: i32,
}

/// At most this many first trips remembered (a short list, searched in turn).
const FIRSTS_KEPT: usize = 64;

/// A pair of stops' hash for `Positions`: one multiply, its high half folded into the low (std's SipHash was ~10% of
/// a timed search).
#[derive(Default)]
struct PairHash(u64);

impl Hasher for PairHash {
    fn finish(&self) -> u64 {
        let z = self.0.wrapping_mul(0x9E37_79B9_7F4A_7C15);
        z ^ z >> 32
    }

    fn write(&mut self, bytes: &[u8]) {
        for &b in bytes {
            self.0 = (self.0.rotate_left(8)) ^ b as u64;
        }
    }

    fn write_u64(&mut self, x: u64) {
        self.0 = x;
    }
}

fn serving<'a>(t: &Transit, index: &mut HashMap<u64, (u32, u32), BuildHasherDefault<PairHash>>,
               list: &'a mut Vec<(u32, u32, u32)>, board: i32, alight: i32) -> &'a [(u32, u32, u32)] {
    let key = (board as u32 as u64) << 32 | alight as u32 as u64;
    let &mut (a, b) = index.entry(key).or_insert_with(|| {
        let start = list.len() as u32;
        let b = board as usize;
        let mut seen = Vec::new(); // a pattern listed twice at a stop it visits twice: once
        for &q in &t.stop_patterns[t.stop_pattern_offsets[b]..t.stop_pattern_offsets[b + 1]] {
            if seen.contains(&q) {
                continue;
            }
            seen.push(q);
            let (off, end) = (t.pattern_offsets[q as usize], t.pattern_offsets[q as usize + 1]);
            let stops = &t.pattern_stops[off..end];
            for bp in (0..stops.len()).filter(|&i| stops[i] == board && t.pickup[off + i]) {
                for ap in (bp + 1..stops.len()).filter(|&i| stops[i] == alight && t.dropoff[off + i]) {
                    list.push((q, bp as u32, ap as u32));
                }
            }
        }
        (start, list.len() as u32)
    });
    &list[a as usize..b as usize]
}

/// The trip of pattern `q` leaving position `bp` after `after` that reaches position `ap` first (the first trip in
/// the timetable among equal arrivals).
fn earliest_arrival_on(t: &Transit, q: usize, bp: usize, ap: usize, after: i32) -> Option<Ride> {
    let len = t.pattern_offsets[q + 1] - t.pattern_offsets[q];
    let base = t.time_offsets[q];
    let n = t.n_trips[q];
    let dep = |k: usize, pos: usize| t.departures[base + k * len + pos];
    let arr = |k: usize| t.arrivals[base + k * len + ap];
    let mut best: Option<Ride> = None;
    let consider = |k: usize, best: &mut Option<Ride>| {
        if best.is_none_or(|b| arr(k) < b.arr) {
            *best = Some(Ride { pattern: q as u32, trip: k as i32, dep: dep(k, bp), arr: arr(k) });
        }
    };
    if t.no_overtaking[q] {
        return Some(earliest_from(t, q, bp, ap, first_trip_on(t, q, bp, after)? as usize));
    } else {
        for k in 0..n {
            if dep(k, bp) > after {
                consider(k, &mut best);
            }
        }
    }
    best
}

/// `earliest_arrival_on` for a pattern without overtaking, `k0` its first trip leaving position `bp` after the
/// moment: departures ascend with the trip at every stop, so from `k0` a later trip can still arrive first (a longer
/// dwell), until one leaves the stop before `ap` no earlier than the best arrival (it can't arrive before it leaves
/// the stop before).
fn earliest_from(t: &Transit, q: usize, bp: usize, ap: usize, k0: usize) -> Ride {
    let len = t.pattern_offsets[q + 1] - t.pattern_offsets[q];
    let base = t.time_offsets[q];
    let (mut bk, mut ba) = (k0, t.arrivals[base + k0 * len + ap]);
    for k in k0 + 1..t.n_trips[q] {
        if t.departures[base + k * len + ap - 1] >= ba {
            break;
        }
        let a = t.arrivals[base + k * len + ap];
        if a < ba {
            (bk, ba) = (k, a);
        }
    }
    Ride { pattern: q as u32, trip: bk as i32, dep: t.departures[base + bk * len + bp], arr: ba }
}

/// `first_trip_on` for a pattern without overtaking, remembered for the moment `firsts` is for; `near`: a trip to
/// start from (the planned one: the rider is ready about when planned), walked to the first leaving after the moment
/// (departures ascend: the same trip as the binary search).
fn first_trip_kept(t: &Transit, firsts: &mut Vec<(u32, u32, i32)>, q: usize, bp: usize, after: i32,
                   near: Option<usize>) -> Option<usize> {
    if let Some(&(_, _, k)) = firsts.iter().find(|f| f.0 == q as u32 && f.1 == bp as u32) {
        return (k != NONE).then_some(k as usize);
    }
    let k = match near {
        Some(mut k) => {
            let len = t.pattern_offsets[q + 1] - t.pattern_offsets[q];
            let dep = |k: usize| t.departures[t.time_offsets[q] + k * len + bp];
            let n = t.n_trips[q];
            while k > 0 && dep(k - 1) > after {
                k -= 1;
            }
            while k < n && dep(k) <= after {
                k += 1;
            }
            if k < n { k as i32 } else { NONE }
        }
        None => first_trip_on(t, q, bp, after).unwrap_or(NONE),
    };
    if firsts.len() >= FIRSTS_KEPT {
        firsts.clear();
    }
    firsts.push((q as u32, bp as u32, k));
    (k != NONE).then_some(k as usize)
}

/// The ride from the planned boarding stop to the planned alighting stop (pattern `p`, positions `board_pos`,
/// `alight_pos`), the rider ready to leave after `after`: the vehicle that arrives first, among every running
/// pattern serving the two stops in that order, any line (the planned pattern at its planned positions first among
/// equal arrivals, then the earliest departure).
fn ride(t: &Transit, positions: &mut Positions, p: usize, board_pos: usize, alight_pos: usize, after: i32,
        planned_trip: i32) -> Option<Ride> {
    let board = t.pattern_stops[t.pattern_offsets[p] + board_pos];
    let alight = t.pattern_stops[t.pattern_offsets[p] + alight_pos];
    let Positions { index, list, firsts, firsts_after } = positions;
    if *firsts_after != after {
        firsts.clear();
        *firsts_after = after;
    }
    let mut on = |q: usize, bp: usize, ap: usize, near: Option<usize>| {
        if t.no_overtaking[q] {
            first_trip_kept(t, firsts, q, bp, after, near).map(|k0| earliest_from(t, q, bp, ap, k0))
        } else {
            earliest_arrival_on(t, q, bp, ap, after)
        }
    };
    let mut best = on(p, board_pos, alight_pos, Some(planned_trip as usize));
    for &(q, bp, ap) in serving(t, index, list, board, alight) {
        let (q, bp, ap) = (q as usize, bp as usize, ap as usize);
        if !t.running[q] || (q == p && bp == board_pos && ap == alight_pos) {
            continue;
        }
        if let Some(r) = on(q, bp, ap, None) {
            if best.is_none_or(|x| r.arr < x.arr || (r.arr == x.arr && x.pattern as usize != p && r.dep < x.dep)) {
                best = Some(r);
            }
        }
    }
    best
}

/// The next departure after `after` of any vehicle serving the planned boarding stop then the planned alighting
/// stop (the early margin: how long the rider would wait if they missed the planned one).
fn next_departure(t: &Transit, positions: &mut Positions, p: usize, board_pos: usize, alight_pos: usize, after: i32)
                  -> Option<i32> {
    let board = t.pattern_stops[t.pattern_offsets[p] + board_pos];
    let alight = t.pattern_stops[t.pattern_offsets[p] + alight_pos];
    let at = |q: usize, bp: usize| {
        let len = t.pattern_offsets[q + 1] - t.pattern_offsets[q];
        first_trip_on(t, q, bp, after).map(|k| t.departures[t.time_offsets[q] + k as usize * len + bp])
    };
    let mut best = at(p, board_pos);
    for &(q, bp, _) in serving(t, &mut positions.index, &mut positions.list, board, alight) {
        if t.running[q as usize] {
            if let Some(d) = at(q as usize, bp as usize) {
                best = Some(best.map_or(d, |x: i32| x.min(d)));
            }
        }
    }
    best
}

/// One round's pattern scan (`Worker::do_scheduled_search_for_round`), the boarding labels read, both labels set,
/// each new vehicle label with its ride.
#[allow(clippy::too_many_arguments)]
fn scan_round(transit: &Transit, planner: &Planner, request: &Request, to_explore: &mut BitSet, input: &PState,
              output: &mut PState, pattern_tags: &[i32], positions: &mut Positions,
              round: usize, cut: bool) {
    let bw = request.board_wait_sec;
    let rules = planner.rules;
    let same = rules.same_stop_s - bw - 1;
    let tags = !pattern_tags.is_empty();
    to_explore.clear();
    for stop in input.br_upd.ones() {
        for &p in &transit.stop_patterns[transit.stop_pattern_offsets[stop]..transit.stop_pattern_offsets[stop + 1]] {
            if transit.running[p as usize] {
                to_explore.set(p as usize);
            }
        }
    }
    let limit = output.limit();
    let rides = output.rides;
    for p in to_explore.ones() {
        let (off, end) = (transit.pattern_offsets[p], transit.pattern_offsets[p + 1]);
        let len = end - off;
        // a traced plan's positions on the pattern: 16 bits
        assert!(output.trace.is_none() || len <= u16::MAX as usize, "a pattern of {len} stops");
        let base = transit.time_offsets[p];
        let n_trips = transit.n_trips[p];
        let no_overtaking = transit.no_overtaking[p];
        let dep = |trip: i32, s: usize| transit.departures[base + trip as usize * len + s];
        let pattern_tag = if tags { pattern_tags[p] } else { -1 };
        let mut on_trip = NONE;
        // the boarding: position, the rider on the platform (FIRST: the access walk), the plan's early margin, tag
        let (mut b_pos, mut b_rr, mut b_early, mut on_tag) = (0usize, RIDE_NONE, 0u8, TAG_WALK);
        for s in 0..len {
            let stop = transit.pattern_stops[off + s] as usize;
            if on_trip != NONE && transit.dropoff[off + s] {
                let t = transit.arrivals[base + on_trip as usize * len + s];
                if t < limit {
                    let better_nt = t < output.nt[stop];
                    let b = t.saturating_add(same);
                    let better_br = b < output.br[stop] && b < limit;
                    if better_nt || better_br {
                        // the ride to here: the planned trip after the access walk, else the first vehicle to arrive here
                        // after the rider is ready on the boarding platform
                        let (rv, early, rpat, rdep) = if !rides {
                            (RIDE_NONE, 0, NONE, NONE) // not ridden here (a hover route's trace: `traced_legs`)
                        } else if b_rr == FIRST {
                            let planned = dep(on_trip, b_pos);
                            let early = if rules.early_s > 0 {
                                match next_departure(transit, positions, p, b_pos, s, planned) {
                                    Some(d) => d - planned >= rules.early_headway_s,
                                    None => true,
                                }
                            } else {
                                false
                            };
                            (t, early as u8, p as i32, planned)
                        } else if b_rr == RIDE_NONE || (cut && b_rr.saturating_add(bw) >= limit) {
                            // not ridden, or ready at the trip limit: any vehicle arrives past it (not reached)
                            (RIDE_NONE, b_early, NONE, NONE)
                        } else {
                            match ride(transit, positions, p, b_pos, s, b_rr.saturating_add(bw), on_trip) {
                                Some(r) if !cut || r.arr < limit => (r.arr, b_early, r.pattern as i32, r.dep),
                                _ => (RIDE_NONE, b_early, NONE, NONE),
                            }
                        };
                        if better_nt {
                            output.nt[stop] = t;
                            if rides {
                                output.rv[stop] = rv;
                                output.early[stop] = (output.early[stop] & 2) | early;
                            }
                            output.nt_upd.set(stop);
                            if tags {
                                output.nt_tag[stop] = on_tag as u16;
                            }
                            if let Some(tr) = output.trace.as_mut() {
                                tr.nt_round[stop] = round as u8;
                                tr.nt_pattern[stop] = p as i32;
                                tr.nt_trip[stop] = on_trip;
                                tr.nt_board_pos[stop] = b_pos as u16;
                                tr.nt_alight_pos[stop] = s as u16;
                                #[cfg(test)]
                                if rides {
                                    tr.nt_rpattern[stop] = rpat;
                                    tr.nt_rdep[stop] = rdep;
                                }
                            }
                            #[cfg(not(test))]
                            let _ = (rpat, rdep);
                        }
                        if better_br {
                            output.br[stop] = b;
                            if rides {
                                output.rr[stop] = rv; // the model's change at a same stop: none (the boarding wait)
                                output.early[stop] = (output.early[stop] & 1) | (early << 1);
                            }
                            output.br_upd.set(stop);
                            if tags {
                                output.br_tag[stop] = on_tag as u16;
                            }
                            if let Some(tr) = output.trace.as_mut() {
                                tr.br_round[stop] = round as u8;
                                tr.br_from[stop] = FROM_SAME;
                            }
                        }
                    }
                }
            }
            if input.br_upd.get(stop) && transit.pickup[off + s] {
                let earliest = input.br[stop] + bw;
                if on_trip != NONE && earliest >= dep(on_trip, s) {
                    continue;
                }
                let new_trip = if on_trip != NONE && no_overtaking {
                    let mut best = on_trip;
                    let mut c = on_trip - 1;
                    while c >= 0 && dep(c, s) > earliest {
                        best = c;
                        c -= 1;
                    }
                    best
                } else {
                    let (mut best, mut best_dep) = (NONE, i32::MAX);
                    for k in 0..n_trips as i32 {
                        let d = dep(k, s);
                        if d > earliest && d < best_dep {
                            best = k;
                            best_dep = d;
                            if no_overtaking {
                                break;
                            }
                        }
                    }
                    best
                };
                if new_trip != on_trip {
                    assert!(new_trip != NONE, "Should never change from being on a trip to on no trip.");
                    on_trip = new_trip;
                    b_pos = s;
                    if rides {
                        b_rr = input.rr[stop];
                        b_early = (input.early[stop] >> 1) & 1;
                    }
                    if tags {
                        on_tag = ride_tag(pattern_tag, input.br_tag[stop] as i32);
                    }
                }
            }
        }
    }
}

/// A stop's transfer pairs as `transfers` reads them, in its order (GTFS pairs, then street pairs within the walking
/// limit; this timetable's): (target, the model's time, the planner's change time less the boarding wait and 1 s).
fn change_pairs<'a>(transit: &'a Transit, planner: &'a Planner, changes: Option<&'a Changes>, request: &Request,
                    stop: usize) -> impl Iterator<Item = (i32, i32, i32)> + 'a {
    let walk_mm = request.walk_speed_mm_per_s;
    let max_walk_mm = walk_mm.wrapping_mul(request.max_walk_time_minutes.wrapping_mul(60));
    let adjust = request.board_wait_sec + 1; // a planner's change time C: board a trip leaving C or more later
    let (ga, gb) = (transit.gtfs_transfer_offsets[stop], transit.gtfs_transfer_offsets[stop + 1]);
    let (sa, sb) = (transit.street_transfer_offsets[stop], transit.street_transfer_offsets[stop + 1]);
    let gtfs = transit.gtfs_transfers[ga..gb].as_chunks::<2>().0.iter().enumerate()
        .filter(move |&(j, _)| transit.gtfs_transfer_ok(ga / 2 + j))
        .map(move |(j, c)| {
            let planned = changes.map_or_else(|| planner.change(stop, c[0], c[1], adjust), |ch| ch.gtfs[ga / 2 + j] as i32);
            (c[0], c[1], planned)
        });
    let street = transit.street_transfers[sa..sb].as_chunks::<2>().0.iter().enumerate()
        .filter(move |&(j, c)| c[1] < max_walk_mm && transit.street_transfer_ok(sa / 2 + j))
        .map(move |(j, c)| {
            let walk_s = c[1] / walk_mm;
            assert!(walk_s >= 0, "Transfer walk time must be positive.");
            let planned = changes.map_or_else(|| planner.change(stop, c[0], walk_s, adjust), |ch| ch.street[sa / 2 + j] as i32);
            (c[0], walk_s, planned)
        });
    gtfs.chain(street)
}

/// `Worker::do_transfers` with the planner's change times into the boarding labels (`changes`: computed once, else
/// looked up per pair), the rider's walk with the model's.
fn transfers(transit: &Transit, planner: &Planner, changes: Option<&Changes>, request: &Request, state: &mut PState,
             round: usize, cut: bool) {
    let updated: Vec<usize> = state.nt_upd.ones().collect();
    let tags = !state.nt_tag.is_empty();
    for stop in updated {
        let from_time = state.nt[stop];
        let rides = state.rides;
        let (rv, early) = if rides { (state.rv[stop], state.early[stop] & 1) } else { (RIDE_NONE, 0) };
        let tag = if tags { state.nt_tag[stop] as i32 } else { TAG_WALK };
        let limit = state.limit();
        for (target, model_s, planned) in change_pairs(transit, planner, changes, request, stop) {
            let t = from_time.saturating_add(planned);
            let target = target as usize;
            if t < limit && t < state.br[target] {
                state.br[target] = t;
                if rides {
                    // on the platform at the trip limit or later: any ride from there arrives past it (not reached)
                    state.rr[target] = match rv.saturating_add(model_s) {
                        _ if rv == RIDE_NONE => RIDE_NONE,
                        r if cut && r >= limit => RIDE_NONE,
                        r => r,
                    };
                    state.early[target] = (state.early[target] & 1) | (early << 1);
                }
                state.br_upd.set(target);
                if tags {
                    state.br_tag[target] = tag as u16;
                }
                if let Some(tr) = state.trace.as_mut() {
                    tr.br_round[target] = round as u8;
                    tr.br_from[target] = stop as i32;
                }
            }
        }
    }
}

// ---- propagation ------------------------------------------------------------------------------------------------

/// Departure minutes a minute apart (the timed mode has no coarser preview).
const STEP_S: i32 = 60;

/// Per departure minute, a grid point's rider: the time (seconds, UNREACHED), whether the plan walks all the way,
/// its early margin, the egress stop (u32::MAX: none) and its walk.
#[derive(Default)]
pub struct PointMinutes {
    pub secs: Vec<i32>,
    pub walk: Vec<bool>,
    pub early: Vec<bool>,
    pub stop: Vec<u32>,
    pub egress: Vec<i32>,
    best: Vec<i32>,
    /// per minute, the chosen stop while the entries are read
    ride: Vec<i32>,
}

/// `point_minutes`' packed key: an entry's index in its point's row in the low bits (rows of up to 1,024 entries,
/// times under 2^20 s; else three lanes).
const PACK_BITS: u32 = 10;

/// The rider's minutes to one point (`rider_minutes`): per departure minute the planner's choice (the stop with the
/// best planned arrival plus walk, the first in the table among equal ones, or the walk all the way when no
/// slower), the rider's time along it. `useful`: per stop, planned under the trip limit at some minute.
pub fn point_minutes<E: Egress + ?Sized>(table: &E, rt: &RiderTimes, n_stops: usize, direct: i32,
                                         params: PropagationParams, useful: &[bool], target: usize,
                                         out: &mut PointMinutes) {
    let packed = table.range(target).len() <= 1 << PACK_BITS && (0..=1 << (30 - PACK_BITS)).contains(&params.max_travel_time_s);
    point_minutes_as(table, rt, n_stops, direct, params, useful, target, out, packed)
}

/// `point_minutes`, the packed key or three lanes (tests: both).
#[allow(clippy::too_many_arguments)]
fn point_minutes_as<E: Egress + ?Sized>(table: &E, rt: &RiderTimes, n_stops: usize, direct: i32,
                                        params: PropagationParams, useful: &[bool], target: usize,
                                        out: &mut PointMinutes, packed: bool) {
    let n_it = rt.n_it;
    debug_assert_eq!(rt.len(), n_it * n_stops);
    let max_tt = params.max_travel_time_s;
    out.best.clear();
    out.best.resize(n_it, UNREACHED);
    // per minute, the chosen entry: its stop and walk in `ride` / `egress` (read as the entries are), i32 lanes so
    // that the loop vectorises (a minute keeps the first entry in the table among equal times)
    out.ride.clear();
    out.ride.resize(n_it, -1);
    out.egress.clear();
    out.egress.resize(n_it, 0);
    let range = table.range(target);
    if packed {
        // one lane: per minute the least (time << PACK_BITS | entry), the earliest time and among equal ones the
        // first entry in the table, as the three lanes below (~25% less propagation)
        let keys = &mut out.best[..n_it];
        for (j, k) in range.clone().enumerate() {
            let stop = table.stop(k);
            if !useful[stop] || !table.member(k) {
                continue;
            }
            let secs = table.secs(k, params.speed_mm_per_s);
            if secs >= params.egress_limit_s {
                continue;
            }
            let j = j as i32;
            for (b, &t) in keys.iter_mut().zip(rt.planned_row(stop)) {
                let cand = decode_planned(t).saturating_add(secs);
                *b = (*b).min(if cand < max_tt { cand << PACK_BITS | j } else { UNREACHED });
            }
        }
        for i in 0..n_it {
            let key = out.best[i];
            if key != UNREACHED {
                let k = range.start + (key & ((1 << PACK_BITS) - 1)) as usize;
                out.best[i] = key >> PACK_BITS;
                out.ride[i] = table.stop(k) as i32;
                out.egress[i] = table.secs(k, params.speed_mm_per_s);
            }
        }
    } else {
        let (best, chosen, walk_s) = (&mut out.best[..n_it], &mut out.ride[..n_it], &mut out.egress[..n_it]);
        for k in range {
            let stop = table.stop(k);
            if !useful[stop] || !table.member(k) {
                continue;
            }
            let secs = table.secs(k, params.speed_mm_per_s);
            if secs >= params.egress_limit_s {
                continue;
            }
            let times = rt.planned_row(stop);
            let st = stop as i32;
            for (((b, c), w), &t) in best.iter_mut().zip(chosen.iter_mut()).zip(walk_s.iter_mut()).zip(times) {
                let cand = decode_planned(t).saturating_add(secs);
                let cand = if cand < max_tt { cand } else { UNREACHED };
                let take = (cand < *b) as i32; // 0 or 1: selects by arithmetic, which vectorises
                *b = (*b).min(cand);
                *c += take * (st - *c);
                *w += take * (secs - *w);
            }
        }
    }
    out.secs.clear();
    out.walk.clear();
    out.early.clear();
    out.stop.clear();
    for i in 0..n_it {
        let b = out.best[i];
        if direct != UNREACHED && direct <= b {
            out.secs.push(direct);
            out.walk.push(true);
            out.early.push(false);
            out.stop.push(u32::MAX);
            continue;
        }
        out.walk.push(false);
        if b == UNREACHED {
            out.secs.push(UNREACHED);
            out.early.push(false);
            out.stop.push(u32::MAX);
            continue;
        }
        let stop = out.ride[i] as usize;
        out.stop.push(stop as u32);
        let r = rt.ridden(stop * n_it + i);
        if r == RIDE_NONE {
            out.secs.push(UNREACHED);
            out.early.push(false);
            continue;
        }
        let v = (r & !EARLY_BIT).saturating_add(out.egress[i]);
        out.secs.push(if v < max_tt { v } else { UNREACHED });
        out.early.push(r & EARLY_BIT != 0);
    }
}

/// The rider's trips over the window (`propagation::timed_values`, the rider's way): each distinct ridden arrival
/// over consecutive minutes is one trip, timed at the latest minute riding to it plus that plan's early margin; the
/// walk all the way one option. `trips`: their times, unsorted; returns the index in `trips` of the window's last
/// minute's trip when it is dropped (caught at the window's last minute, it may be caught later still), and each
/// trip's minute in `minutes`.
fn rider_trips(m: &PointMinutes, early_s: i32, trips: &mut Vec<i32>, minutes: &mut Vec<usize>) {
    trips.clear();
    minutes.clear();
    let mut last: Option<i64> = None;
    let mut walked = false;
    let mut first_at_zero = false;
    for (i, &t) in m.secs.iter().enumerate() {
        if t == UNREACHED {
            continue;
        }
        if m.walk[i] {
            if !walked {
                trips.push(t);
                minutes.push(i);
                walked = true;
            }
            last = None;
            continue;
        }
        let arrival = t as i64 - STEP_S as i64 * (i as i64 + 1);
        if last != Some(arrival) {
            if trips.is_empty() && i == 0 {
                first_at_zero = true;
            }
            trips.push(t + if m.early[i] { early_s } else { 0 });
            minutes.push(i);
            last = Some(arrival);
        }
    }
    if trips.len() > 1 && first_at_zero {
        trips.remove(0);
        minutes.remove(0);
    }
}

/// The trips the map takes its median over (`rider_trips`), latest departure first: seconds, minute. The trip detail's list.
pub fn trips_of(m: &PointMinutes, early_s: i32) -> Vec<(i32, usize)> {
    let (mut trips, mut minutes) = (Vec::new(), Vec::new());
    rider_trips(m, early_s, &mut trips, &mut minutes);
    trips.into_iter().zip(minutes).collect()
}

/// The median over the minutes of the rider showing up and riding the plan (no early margin): the cap.
fn minutes_median(m: &PointMinutes, copy: &mut Vec<i32>) -> i32 {
    copy.clear();
    copy.extend_from_slice(&m.secs);
    let mid = percentile_index(copy.len(), 50.0);
    *copy.select_nth_unstable(mid).1
}

/// `propagation::timed_values` for the rider: its times by rank (`out[j]`: the median rank lowered by j) and the
/// trip count (0: not reached).
pub fn rider_values(m: &PointMinutes, early_s: i32, trips: &mut Vec<i32>, minutes: &mut Vec<usize>,
                    copy: &mut Vec<i32>, out: &mut [i32; TIMED_RANKS]) -> usize {
    rider_trips(m, early_s, trips, minutes);
    if trips.is_empty() {
        return 0;
    }
    let n = trips.len();
    trips.sort_unstable();
    let median = minutes_median(m, copy);
    let top = percentile_index(n, 50.0);
    for (j, o) in out.iter_mut().enumerate() {
        *o = trips[top.saturating_sub(j)].min(median);
    }
    n
}

/// `propagation::timed_pick_keep` for the rider: the time, its minute (the trip's latest, or the median minute when
/// that is lower) and the trip count. `keep`: a compared network's trip count (usize::MAX: alone).
pub fn rider_pick_keep(m: &PointMinutes, early_s: i32, keep: usize) -> Option<(i32, usize, usize)> {
    rider_pick_keep_with(m, early_s, keep, &mut PickScratch::default())
}

/// `rider_pick_keep`'s working arrays, kept from point to point (`rider_minutes_tagged`).
#[derive(Default)]
pub struct PickScratch {
    trips: Vec<i32>,
    minutes: Vec<usize>,
    keys: Vec<(i32, u32)>,
}

/// `rider_pick_keep` in `scratch`: the trips' median among the `keep` fastest (the fastest first, among equal times
/// the latest departure, the first in `trips`), and the minutes' median (among equal times the latest), each picked
/// by its rank in (time, index) order: the element the stable sorts gave, without sorting.
pub fn rider_pick_keep_with(m: &PointMinutes, early_s: i32, keep: usize, scratch: &mut PickScratch)
                            -> Option<(i32, usize, usize)> {
    let PickScratch { trips, minutes, keys } = scratch;
    rider_trips(m, early_s, trips, minutes);
    if trips.is_empty() {
        return None;
    }
    let n = trips.len();
    let rank = |keys: &mut Vec<(i32, u32)>, r: usize| keys.select_nth_unstable(r).1.1 as usize;
    keys.clear();
    keys.extend(trips.iter().enumerate().map(|(k, &t)| (t, k as u32)));
    let k = rank(keys, percentile_index(keep.max(1).min(n), 50.0));
    keys.clear();
    keys.extend(m.secs.iter().enumerate().map(|(i, &t)| (t, i as u32)));
    let med = rank(keys, percentile_index(m.secs.len(), 50.0));
    Some(if m.secs[med] < trips[k] { (m.secs[med], med, n) } else { (trips[k], minutes[k], n) })
}

/// The rider's map (`propagation::propagate_timed_by_stop`'s form): whole minutes by rank ([rank][point], one byte,
/// 255 not reached, as a time the early margin takes past the trip limit) and each point's trip count (0 where not
/// reached).
pub fn rider_minutes<E: Egress + ?Sized>(table: &E, rt: &RiderTimes, n_stops: usize, direct: &[i32],
                                         params: PropagationParams, early_s: i32) -> (Vec<u8>, Vec<u8>) {
    let n_it = rt.n_it;
    assert_eq!(rt.len(), n_it * n_stops);
    let n_points = direct.len();
    assert_eq!(table.n_points(), n_points);
    let useful = useful_stops(rt, n_stops, params.max_travel_time_s);
    let mut out = vec![u8::MAX; TIMED_RANKS * n_points];
    let mut counts = vec![0u8; n_points];
    let (mut pm, mut trips, mut minutes, mut copy) = (PointMinutes::default(), Vec::new(), Vec::new(), Vec::new());
    let mut vals = [0i32; TIMED_RANKS];
    for target in 0..n_points {
        let r = table.range(target);
        if direct[target] == UNREACHED && !r.clone().any(|k| useful[table.stop(k)] && table.member(k)) {
            continue;
        }
        point_minutes(table, rt, n_stops, direct[target], params, &useful, target, &mut pm);
        let n = rider_values(&pm, early_s, &mut trips, &mut minutes, &mut copy, &mut vals);
        if n > 0 {
            for (j, &v) in vals.iter().enumerate() {
                // the early margin can take a trip past the trip limit: not reached (the walk all the way as it is)
                if v < params.max_travel_time_s || v == direct[target] {
                    out[j * n_points + target] = (v / 60).min(254) as u8;
                }
            }
            counts[target] = n.min(255) as u8;
        }
    }
    (out, counts)
}

/// The rider's map with each point's line tag (`propagation::propagate_tagged_by_stop` in timed mode): minutes
/// (UNREACHED kept) and the tag of the trip that gives them (TAG_WALK: walked).
pub fn rider_minutes_tagged<E: Egress + ?Sized>(table: &E, rt: &RiderTimes, n_stops: usize, direct: &[i32],
                                                params: PropagationParams, early_s: i32) -> (Vec<i32>, Vec<i32>) {
    let n_it = rt.n_it;
    assert!(rt.tagged(), "rider times without tags");
    let n_points = direct.len();
    let useful = useful_stops(rt, n_stops, params.max_travel_time_s);
    let (mut minutes, mut out_tags) = (vec![UNREACHED; n_points], vec![TAG_WALK; n_points]);
    let (mut pm, mut scratch) = (PointMinutes::default(), PickScratch::default());
    for target in 0..n_points {
        let r = table.range(target);
        if direct[target] == UNREACHED && !r.clone().any(|k| useful[table.stop(k)] && table.member(k)) {
            continue;
        }
        point_minutes(table, rt, n_stops, direct[target], params, &useful, target, &mut pm);
        let Some((v, it, _)) = rider_pick_keep_with(&pm, early_s, usize::MAX, &mut scratch) else { continue };
        if v == UNREACHED || (v >= params.max_travel_time_s && !pm.walk[it]) {
            continue; // past the trip limit (the early margin can take a trip there): not reached
        }
        minutes[target] = v / 60;
        if !pm.walk[it] {
            out_tags[target] = rt.tag(pm.stop[it] as usize * n_it + it);
        }
    }
    (minutes, out_tags)
}

pub fn useful_stops(rt: &RiderTimes, n_stops: usize, max_tt: i32) -> Vec<bool> {
    (0..n_stops).map(|s| rt.planned_row(s).iter().any(|&t| decode_planned(t) < max_tt)).collect()
}

// ---- the rider's journey (hover routes) ----------------------------------------------------------------------------

/// A traced single-minute plan, ridden: per leg (ridden pattern, boarding stop, alighting stop, ridden board time,
/// ridden alight time), in order; None when the stop's plan can't be ridden.
pub fn traced_legs(transit: &Transit, planner: &Planner, request: Request, access_stops: &[i32], access_times: &[i32],
                   departure: i32, stop: usize) -> Option<(Vec<[i32; 5]>, bool)> {
    // rides not cut at the trip limit here: a single minute's plan can differ from the map's (range search) and ride
    // past the limit, shown as it is (`exact` false), as before the cut (the same routes; nothing is kept)
    let mut w = RiderWorker::new(transit, planner, request, access_stops, access_times);
    w.cut = false;
    traced_legs_with(w, departure, stop)
}

/// `traced_legs` with the worker's settings (tests: rides not cut). The minute's plan is traced without riding its
/// labels (ticket #60: a hover route rode some 35,000 labels for one path of a few legs, and held their rides), then
/// its path is ridden, leg by leg from the access walk, as the search rides the labels along it: the planned trip
/// after the walk (and the early margin), then at each change the first vehicle to the next planned stop from the
/// moment the rider is ready on the planned platform (the model's change: none at the same stop, else the walk of the
/// pair the planner changed by). The same legs as riding every label (tested).
fn traced_legs_with(mut w: RiderWorker, departure: i32, stop: usize) -> Option<(Vec<[i32; 5]>, bool)> {
    let request = w.request;
    w.request = Request { from_time: departure, to_time: departure + 60, ..request };
    w.trace = true;
    w.rides = false;
    w.run_minute(departure);
    let t = w.transit;
    let n_rounds = request.max_rides;
    let st = &w.states;
    let last = &st[n_rounds];
    if last.nt[stop] >= last.limit() {
        return None;
    }
    // the path back from the stop: per leg the planned pattern, trip and positions, and the model's walk from the
    // leg before's alighting stop to its boarding stop (None: the same stop, or the access walk for the first)
    let mut path: Vec<(usize, i32, usize, usize, Option<i32>)> = Vec::new();
    let (mut r, mut s) = (n_rounds, stop);
    loop {
        let rr = st[r].trace.as_ref().unwrap().nt_round[s] as usize;
        let tr = st[rr].trace.as_ref().unwrap();
        if rr == 0 || tr.nt_pattern[s] < 0 {
            return None;
        }
        let p = tr.nt_pattern[s] as usize;
        let (bp, ap) = (tr.nt_board_pos[s] as usize, tr.nt_alight_pos[s] as usize);
        let board = t.pattern_stops[t.pattern_offsets[p] + bp] as usize;
        let rb = st[rr - 1].trace.as_ref().unwrap().br_round[board] as usize;
        let from = st[rb].trace.as_ref().unwrap().br_from[board];
        // a change: the first of the stop's pairs to give the boarding label its time (`transfers` sets a label on
        // a strictly earlier time only)
        let walk = (from >= 0).then(|| {
            let (from_time, br) = (st[rb].nt[from as usize], st[rb].br[board]);
            change_pairs(t, w.planner, w.changes.as_deref(), &w.request, from as usize)
                .find(|&(target, _, planned)| target as usize == board && from_time.saturating_add(planned) == br)
                .expect("the change that set a traced boarding label").1
        });
        path.push((p, tr.nt_trip[s], bp, ap, walk));
        if from == FROM_ACCESS {
            break;
        }
        (r, s) = (rb, if from == FROM_SAME { board } else { from as usize });
    }
    path.reverse();
    // ride it (`scan_round`'s rides, rides not cut)
    let rules = w.planner.rules;
    let mut positions = Positions::default();
    let (mut legs, mut rv, mut early) = (Vec::with_capacity(path.len()), RIDE_NONE, false);
    for (i, &(p, trip, bp, ap, walk)) in path.iter().enumerate() {
        let off = t.pattern_offsets[p];
        let (board, alight) = (t.pattern_stops[off + bp], t.pattern_stops[off + ap]);
        if i == 0 {
            // the access walk: the planned trip, and the early margin when the next vehicle is far
            let at = t.time_offsets[p] + trip as usize * (t.pattern_offsets[p + 1] - off);
            let planned = t.departures[at + bp];
            early = rules.early_s > 0
                && next_departure(t, &mut positions, p, bp, ap, planned).is_none_or(|d| d - planned >= rules.early_headway_s);
            rv = t.arrivals[at + ap];
            legs.push([p as i32, board, alight, planned, rv]);
            continue;
        }
        let ready = match walk {
            _ if rv == RIDE_NONE => RIDE_NONE,
            None => rv,
            Some(m) => rv.saturating_add(m),
        };
        let ride = if ready == RIDE_NONE { None } else { ride(t, &mut positions, p, bp, ap, ready.saturating_add(request.board_wait_sec), trip) };
        legs.push(match ride {
            Some(r) => [r.pattern as i32, board, alight, r.dep, r.arr],
            None => [NONE, board, alight, NONE, RIDE_NONE],
        });
        rv = ride.map_or(RIDE_NONE, |r| r.arr);
    }
    (rv != RIDE_NONE).then_some((legs, early))
}

/// `traced_legs_with` riding every label of the search, the legs read from the labels along the path (the first
/// version: the reference of the path's ride).
#[cfg(test)]
fn traced_legs_riding(mut w: RiderWorker, departure: i32, stop: usize) -> Option<(Vec<[i32; 5]>, bool)> {
    let request = w.request;
    w.request = Request { from_time: departure, to_time: departure + 60, ..request };
    w.trace = true;
    w.run_minute(departure);
    let t = w.transit;
    let n_rounds = request.max_rides;
    let st = &w.states;
    let last = &st[n_rounds];
    if last.nt[stop] >= last.limit() || last.rv[stop] == RIDE_NONE {
        return None;
    }
    let early = last.early[stop] & 1 == 1;
    let mut legs = Vec::new();
    let (mut r, mut s) = (n_rounds, stop);
    loop {
        let tr = st[r].trace.as_ref().unwrap();
        let rr = tr.nt_round[s] as usize;
        let tt = st[rr].trace.as_ref().unwrap();
        if rr == 0 || tt.nt_pattern[s] < 0 {
            return None;
        }
        let p = tt.nt_pattern[s] as usize;
        let board = t.pattern_stops[t.pattern_offsets[p] + tt.nt_board_pos[s] as usize] as usize;
        legs.push([tt.nt_rpattern[s], board as i32, s as i32, tt.nt_rdep[s], st[rr].rv[s]]);
        let prev = st[rr - 1].trace.as_ref().unwrap();
        let rb = prev.br_round[board] as usize;
        let from = st[rb].trace.as_ref().unwrap().br_from[board];
        if from == FROM_ACCESS {
            break;
        }
        (r, s) = (rb, if from == FROM_SAME { board } else { from as usize });
    }
    legs.reverse();
    Some((legs, early))
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;
    use crate::propagation::{propagate_timed_by_stop, EgressTable};
    use crate::raptor::tests::{random_network, Rng};
    use crate::raptor::{Shared, Worker, MINIMUM_BOARD_WAIT_SEC};

    pub(crate) fn random_egress(rng: &mut Rng, n_points: usize, n_stops: usize) -> EgressTable {
        let (mut offsets, mut stops, mut costs) = (vec![0usize], vec![], vec![]);
        for _ in 0..n_points {
            let mut row: Vec<i32> = (0..rng.next(6)).map(|_| rng.next(n_stops as u64) as i32).collect();
            row.sort();
            row.dedup();
            for s in row {
                stops.push(s);
                costs.push(rng.next(1_200_000) as i32);
            }
            offsets.push(stops.len());
        }
        EgressTable { offsets, stops, costs_mm: costs }
    }

    fn request(rng: &mut Rng, minutes: i32) -> Request {
        let from_time = 7 * 3600 + 1800 + rng.next(3600) as i32;
        Request {
            from_time,
            to_time: from_time + 60 * minutes,
            max_rides: 1 + rng.next(6) as usize,
            max_trip_duration_minutes: 20 + rng.next(80) as i32,
            walk_speed_mm_per_s: 900 + rng.next(800) as i32,
            max_walk_time_minutes: 3 + rng.next(30) as i32,
            board_wait_sec: if rng.chance(50) { 10 } else { MINIMUM_BOARD_WAIT_SEC },
        }
    }

    pub(crate) fn access(rng: &mut Rng, t: &Transit, r: &Request) -> (Vec<i32>, Vec<i32>) {
        let mut stops: Vec<i32> = (0..1 + rng.next(8)).map(|_| rng.next(t.n_stops as u64) as i32).collect();
        stops.sort();
        stops.dedup();
        let secs = stops.iter().map(|_| rng.next(60 * r.max_trip_duration_minutes as u64 / 2) as i32).collect();
        (stops, secs)
    }

    /// Whether a pattern's trips keep their order at every stop, departures and arrivals (`prune::dominating`'s
    /// criterion): the first trip to leave a stop is then the first to reach every later one.
    fn ordered(t: &Transit, p: usize) -> bool {
        let len = t.pattern_offsets[p + 1] - t.pattern_offsets[p];
        let base = t.time_offsets[p];
        t.no_overtaking[p] && (1..t.n_trips[p]).all(|k| {
            (0..len).all(|s| t.arrivals[base + k * len + s] >= t.arrivals[base + (k - 1) * len + s])
        })
    }

    /// (1) With the planner's change times the model's and no margin, the planner is R5's search (same times at every
    /// stop and minute). Riding, the rider is never later than its plan, and it is the plan wherever every pattern's
    /// trips keep their order (`ordered`): then the rider's minutes are today's timed pick, cell for cell and rank for
    /// rank, with the same trip counts. Where a later trip of a pattern arrives first (a shorter run between two
    /// stops), R5 (the planner) boards the first trip to leave and the rider the first to arrive: the rider is
    /// earlier than the plan there, by design (the user's rule: the first vehicle to the next planned stop).
    #[test]
    fn rider_with_the_models_changes_is_todays_timed_pick() {
        let mut rng = Rng(0x2545F4914F6CDD1D);
        let (mut reached, mut cells, mut earlier) = (0usize, 0usize, 0usize);
        for case in 0..1500 {
            let mut t = random_network(&mut rng);
            let minutes = 1 + rng.next(60) as i32;
            let r = request(&mut rng, minutes);
            let (stops, secs) = access(&mut rng, &t, &r);
            let planner = Planner::without_declared(t.n_stops, PlannerRules::model(r.board_wait_sec));
            // the network as drawn: R5's plan, never a later ride
            let want = Worker::new(&t, r, &stops, &secs).route_layout(true);
            let rt = RiderWorker::new(&t, &planner, r, &stops, &secs).route();
            assert_eq!(rt.planned_i32(), want, "case {case}: planned times");
            for (i, (&p, &q)) in rt.planned_i32().iter().zip(&rt.ridden_i32()).enumerate() {
                if p != UNREACHED {
                    assert!(q != RIDE_NONE && q <= p, "case {case}: entry {i}, ridden {q} planned {p}");
                    earlier += (q < p) as usize;
                }
            }
            // its patterns whose trips keep their order: the rider is the plan, its map the timed pick
            for p in 0..t.running.len() {
                t.running[p] &= ordered(&t, p);
            }
            let want = Worker::new(&t, r, &stops, &secs).route_layout(true);
            let rt = RiderWorker::new(&t, &planner, r, &stops, &secs).route();
            assert_eq!(rt.planned_i32(), want, "case {case}: planned times, ordered");
            for (i, (&p, &q)) in rt.planned_i32().iter().zip(&rt.ridden_i32()).enumerate() {
                if p == UNREACHED {
                    assert_eq!(q, RIDE_NONE, "case {case}: entry {i}");
                } else {
                    assert_eq!(q, p, "case {case}: entry {i}, ridden");
                    reached += 1;
                }
            }
            let n_points = 1 + rng.next(80) as usize;
            let table = random_egress(&mut rng, n_points, t.n_stops);
            let direct: Vec<i32> = (0..n_points)
                .map(|_| if rng.chance(30) { UNREACHED } else { rng.next(90 * 60) as i32 })
                .collect();
            let params = PropagationParams { speed_mm_per_s: r.walk_speed_mm_per_s, egress_limit_s: 20 * 60,
                                             max_travel_time_s: r.max_trip_duration_minutes * 60 };
            let n_it = rt.n_it;
            let (m0, c0) = propagate_timed_by_stop(&table, &want, n_it, t.n_stops, &direct, params);
            let (m1, c1) = rider_minutes(&table, &rt, t.n_stops, &direct, params, 0);
            assert_eq!(c1, c0, "case {case}: trip counts");
            assert_eq!(m1, m0, "case {case}: minutes by rank");
            cells += c0.iter().filter(|&&c| c > 0).count();
        }
        assert!(reached > 20_000 && cells > 3_000 && earlier > 1_000, "reached {reached}, cells {cells}, earlier {earlier}");
    }

    /// A line 0 -> 1 (pattern 0), and at stop 2 (a change from 1, or the same stop 1) two lines to stop 3: pattern 1
    /// (route 1) and pattern 2 (route 2), with their departures. `change_mm`: the street transfer 1 -> 2.
    pub(crate) fn change_network(first: &[i32], line_b: &[i32], line_c: &[i32], ride_s: i32, change_mm: i32) -> Transit {
        let (mut deps, mut toff) = (vec![], vec![]);
        let mut n_trips = vec![];
        for (k, times) in [first, line_b, line_c].iter().enumerate() {
            toff.push(deps.len());
            n_trips.push(times.len());
            for &d in times.iter() {
                deps.push(d);
                deps.push(d + if k == 0 { 600 } else { ride_s });
            }
        }
        Transit {
            n_stops: 4,
            pattern_offsets: Shared::new(vec![0, 2, 4, 6]),
            pattern_stops: Shared::new(vec![0, 1, 2, 3, 2, 3]),
            pickup: Shared::new(vec![true; 6]),
            dropoff: Shared::new(vec![true; 6]),
            running: vec![true; 3],
            no_overtaking: Shared::new(vec![true; 3]),
            n_trips: Shared::new(n_trips),
            time_offsets: Shared::new(toff),
            departures: Shared::new(deps.clone()),
            arrivals: Shared::new(deps),
            stop_pattern_offsets: Shared::new(vec![0, 1, 2, 4, 6]),
            stop_patterns: Shared::new(vec![0, 0, 1, 2, 1, 2]),
            street_transfer_offsets: Shared::new(vec![0, 0, 2, 2, 2]),
            street_transfers: Shared::new(vec![2, change_mm]),
            gtfs_transfer_offsets: Shared::new(vec![0; 5]),
            gtfs_transfers: Shared::new(vec![]),
            transfer_masks: None,
        }
    }

    pub(crate) fn req_at(from_time: i32, minutes: i32) -> Request {
        Request { from_time, to_time: from_time + 60 * minutes, max_rides: 4, max_trip_duration_minutes: 120,
                  walk_speed_mm_per_s: 1000, max_walk_time_minutes: 30, board_wait_sec: 10 }
    }

    const H8: i32 = 8 * 3600;

    /// (3) The user's Villiers case: the planner's change (IDFM declares 6 min) is longer than the model's (1 min) by
    /// more than the headway of the line changed to: the rider catches an earlier train than planned, and arrives
    /// earlier.
    #[test]
    fn a_shorter_change_than_planned_catches_an_earlier_train() {
        // line A: 08:00 from stop 0, at stop 1 at 08:10; line B from stop 2 every 3 min from 08:10, 15 min ride
        let line_b: Vec<i32> = (0..10).map(|k| H8 + 600 + 180 * k).collect();
        let t = change_network(&[H8], &line_b, &[], 900, 60_000); // 60 m: 60 s at 1 m/s
        // IDFM declares 6 min from 1 to 2
        let planner = Planner::new(4, vec![0, 0, 1, 1, 1], vec![2], vec![360], PlannerRules::PRIM).unwrap();
        let r = req_at(H8 - 120, 1); // leave 07:58, at stop 0 at 07:59 (60 s walk)
        let rt = RiderWorker::new(&t, &planner, r, &[0], &[60]).route();
        // planned: at stop 1 08:10, boards B at 08:16 or later (6 min): the 08:16 train, at stop 3 08:31
        assert_eq!(rt.planned(3), H8 + 31 * 60 - r.from_time);
        // ridden: on platform 2 at 08:11, boards after 08:11:10: the 08:13 train, at stop 3 08:28
        assert_eq!(rt.ridden(3) & !EARLY_BIT, H8 + 28 * 60 - r.from_time);
        // the same with the model's changes: no earlier train than planned
        let same = Planner::without_declared(4, PlannerRules::model(10));
        let rt = RiderWorker::new(&t, &same, r, &[0], &[60]).route();
        assert_eq!(rt.ridden(3), rt.planned(3));
        assert_eq!(rt.planned(3), H8 + 28 * 60 - r.from_time);
    }

    /// The other way: a change longer in the model than planned (a platform IDFM times short): the rider misses the
    /// planned train and takes the next one, later than planned.
    #[test]
    fn a_longer_change_than_planned_takes_the_lines_next_train() {
        let line_b: Vec<i32> = (0..10).map(|k| H8 + 600 + 300 * k).collect();
        let t = change_network(&[H8], &line_b, &[], 900, 400_000); // 400 s in the model
        let planner = Planner::new(4, vec![0, 0, 1, 1, 1], vec![2], vec![120], PlannerRules::PRIM).unwrap();
        let r = req_at(H8 - 120, 1);
        let rt = RiderWorker::new(&t, &planner, r, &[0], &[60]).route();
        // planned: at 08:10 plus 2 min, the 08:15 train; ridden: ready 08:16:40, the 08:20 one
        assert_eq!(rt.planned(3), H8 + 30 * 60 - r.from_time);
        assert_eq!(rt.ridden(3) & !EARLY_BIT, H8 + 35 * 60 - r.from_time);
    }

    /// The model's change time from stop `u` to stop `v` without the boarding wait (`transfers`' rule: the best of
    /// the GTFS and street pairs, 0 at the same stop), None if not linked.
    fn model_change(t: &Transit, r: &Request, u: usize, v: usize) -> Option<i32> {
        if u == v {
            return Some(0);
        }
        let max_mm = r.walk_speed_mm_per_s * r.max_walk_time_minutes * 60;
        let g = t.gtfs_transfers[t.gtfs_transfer_offsets[u]..t.gtfs_transfer_offsets[u + 1]].chunks(2)
            .filter(|c| c[0] as usize == v).map(|c| c[1]);
        let w = t.street_transfers[t.street_transfer_offsets[u]..t.street_transfer_offsets[u + 1]].chunks(2)
            .filter(|c| c[0] as usize == v && c[1] < max_mm).map(|c| c[1] / r.walk_speed_mm_per_s);
        g.chain(w).min()
    }

    /// (2) Any line, between the planned stops: two lines on a shared trunk from stop 2 to stop 3, the vehicle
    /// arriving first at the planned stop wins, whatever its line and whenever it leaves.
    #[test]
    fn the_rider_takes_the_first_vehicle_to_the_next_planned_stop() {
        // `b`, `c`: (departure from stop 2, arrival at stop 3) of line B (pattern 1) and line C (pattern 2)
        let trunk = |b: (i32, i32), c: (i32, i32)| {
            let mut t = change_network(&[H8], &[b.0], &[c.0], 0, 60_000);
            let mut d = t.departures.to_vec();
            (d[3], d[5]) = (b.1, c.1);
            t.departures = Shared::new(d.clone());
            t.arrivals = Shared::new(d);
            t
        };
        let planner = Planner::new(4, vec![0, 0, 1, 1, 1], vec![2], vec![360], PlannerRules::PRIM).unwrap();
        let r = req_at(H8 - 120, 1);
        // the planner (6 min from stop 1) can only catch B (08:16, at stop 3 08:36); the rider, ready at 08:11:10,
        // takes C (08:13), which arrives first (08:25)
        let t = trunk((H8 + 960, H8 + 36 * 60), (H8 + 780, H8 + 25 * 60));
        let rt = RiderWorker::new(&t, &planner, r, &[0], &[60]).route();
        assert_eq!(rt.planned(3), H8 + 36 * 60 - r.from_time);
        assert_eq!(rt.ridden(3) & !EARLY_BIT, H8 + 25 * 60 - r.from_time);
        let (legs, _) = traced_legs(&t, &planner, r, &[0], &[60], r.from_time, 3).unwrap();
        assert_eq!(legs, vec![[0, 0, 1, H8, H8 + 600], [2, 2, 3, H8 + 780, H8 + 25 * 60]]);
        // C leaves first (08:12) but arrives last (08:40): the rider waits for the planned B (08:16, 08:31)
        let t = trunk((H8 + 960, H8 + 31 * 60), (H8 + 720, H8 + 40 * 60));
        let rt = RiderWorker::new(&t, &planner, r, &[0], &[60]).route();
        assert_eq!(rt.ridden(3) & !EARLY_BIT, H8 + 31 * 60 - r.from_time);
        assert_eq!(rt.ridden(3) & !EARLY_BIT, rt.planned(3));
        // an express leaving later than a slow vehicle of the planned line still wins: B 08:13 at 08:40, C 08:20 at 08:30
        let planner = Planner::new(4, vec![0, 0, 1, 1, 1], vec![2], vec![120], PlannerRules::PRIM).unwrap();
        let t = trunk((H8 + 780, H8 + 40 * 60), (H8 + 1200, H8 + 30 * 60));
        let rt = RiderWorker::new(&t, &planner, r, &[0], &[60]).route();
        assert_eq!(rt.ridden(3) & !EARLY_BIT, H8 + 30 * 60 - r.from_time);
    }

    /// (2) on random networks: the rider never leaves the planned stops, boards after it is ready (the model's change
    /// and boarding wait), and each leg arrives as early as any vehicle of any line serving its two stops in that
    /// order allows (brute force over every pattern and trip).
    #[test]
    fn rides_keep_the_planned_stops_and_arrive_first_on_random_networks() {
        let mut rng = Rng(0x9E3779B97F4A7C15 ^ 77);
        let (mut legs_seen, mut other_pattern) = (0usize, 0usize);
        for case in 0..300 {
            let t = random_network(&mut rng);
            let r = Request { from_time: 7 * 3600 + 1800 + rng.next(3600) as i32, ..request(&mut rng, 1) };
            let r = Request { to_time: r.from_time + 60, ..r };
            let (stops, secs) = access(&mut rng, &t, &r);
            let rules = PlannerRules { undeclared_extra_s: rng.next(300) as i32, same_stop_s: rng.next(300) as i32,
                                       early_s: 180, early_headway_s: 900 };
            let planner = Planner::without_declared(t.n_stops, rules);
            let rt = RiderWorker::new(&t, &planner, r, &stops, &secs).route();
            let mut tw = RiderWorker::new(&t, &planner, r, &stops, &secs);
            tw.trace = true;
            tw.run_minute(r.from_time);
            for s in 0..t.n_stops {
                if rt.ridden(s) == RIDE_NONE {
                    continue;
                }
                let (legs, _) = traced_legs(&t, &planner, r, &stops, &secs, r.from_time, s)
                    .unwrap_or_else(|| panic!("case {case}: stop {s} ridden but not traced"));
                // the planned legs, from the same trace
                let st = &tw.states;
                let mut planned = Vec::new();
                let (mut rr, mut cur) = (r.max_rides, s);
                loop {
                    let k = st[rr].trace.as_ref().unwrap().nt_round[cur] as usize;
                    let tr = st[k].trace.as_ref().unwrap();
                    let b = t.pattern_stops[t.pattern_offsets[tr.nt_pattern[cur] as usize] + tr.nt_board_pos[cur] as usize] as usize;
                    planned.push((tr.nt_pattern[cur], b as i32, cur as i32));
                    let rb = st[k - 1].trace.as_ref().unwrap().br_round[b] as usize;
                    let from = st[rb].trace.as_ref().unwrap().br_from[b];
                    if from == FROM_ACCESS {
                        break;
                    }
                    (rr, cur) = (rb, if from == FROM_SAME { b } else { from as usize });
                }
                planned.reverse();
                assert_eq!(legs.len(), planned.len());
                let mut prev: Option<[i32; 5]> = None;
                for (l, p) in legs.iter().zip(&planned) {
                    assert_eq!((l[1], l[2]), (p.1, p.2), "case {case}: other stops");
                    if let Some(pl) = prev {
                        // ready on the planned platform; the first vehicle there of any pattern
                        let ready = pl[4] + model_change(&t, &r, pl[2] as usize, l[1] as usize).unwrap() + r.board_wait_sec;
                        assert!(l[3] > ready, "case {case}: left before ready");
                        let mut best = i32::MAX;
                        for q in 0..t.running.len() {
                            let (off, end) = (t.pattern_offsets[q], t.pattern_offsets[q + 1]);
                            let ps = &t.pattern_stops[off..end];
                            if !t.running[q] {
                                continue;
                            }
                            let len = end - off;
                            for bp in (0..ps.len()).filter(|&i| ps[i] == l[1] && t.pickup[off + i]) {
                                for ap in (bp + 1..ps.len()).filter(|&i| ps[i] == l[2] && t.dropoff[off + i]) {
                                    for k in 0..t.n_trips[q] {
                                        let base = t.time_offsets[q] + k * len;
                                        if t.departures[base + bp] > ready {
                                            best = best.min(t.arrivals[base + ap]);
                                        }
                                    }
                                }
                            }
                        }
                        assert_eq!(l[4], best, "case {case}: a vehicle arrives earlier");
                        other_pattern += (l[0] != p.0) as usize;
                    }
                    prev = Some(*l);
                    legs_seen += 1;
                }
                assert_eq!(legs.last().unwrap()[4], (rt.ridden(s) & !EARLY_BIT) + r.from_time);
            }
        }
        assert!(legs_seen > 2_000 && other_pattern >= 10, "legs {legs_seen}, on another pattern {other_pattern}");
    }

    /// The 16-bit store gives back the i32 times bit for bit: planned times up to the trip limit, unreached, rides
    /// with or without the early margin, none, and tags, also after an entry is written again.
    #[test]
    fn rider_times_store_every_time_exactly() {
        let planned = [0, 1, 7199, UNREACHED, 65_534, 300, 60, 61];
        let ridden = [0, 65_533, 7199, RIDE_NONE, 65_534 | EARLY_BIT, 7200, 1 | EARLY_BIT, 12 | EARLY_BIT];
        let tags = [0, 1, 2, 65_535, 3, 7, 0, 9];
        let mut rt = RiderTimes::from_i32(2, &planned, &ridden, Some(&tags));
        assert_eq!(rt.planned_i32(), planned);
        assert_eq!(rt.ridden_i32(), ridden);
        assert_eq!((0..8).map(|i| rt.tag(i)).collect::<Vec<_>>(), tags);
        rt.set(4, 10, 20, 4); // an early ride written over
        rt.set(3, 5, 7000 | EARLY_BIT, 1);
        assert_eq!((rt.planned(4), rt.ridden(4), rt.tag(4)), (10, 20, 4));
        assert_eq!((rt.planned(3), rt.ridden(3)), (5, 7000 | EARLY_BIT));
        assert!(std::panic::catch_unwind(|| RiderTimes::from_i32(1, &[0], &[86_460], None)).is_err(), "past 16 bits");
    }

    /// Rides cut at the trip limit (the user, 2026-12-22): nothing past the limit is ridden or kept, and nothing
    /// changes. On random networks with short trip limits (rides past them are many), against the first version's
    /// rides to any hour: the same planned times, the same ridden ones under the limit (none at or past it), the
    /// same maps (minutes by rank, trip counts, tagged minutes and tags), the same picked minute and trip per point
    /// (hover routes) and the same traced legs (the traced minute is not cut: its plan can differ from the
    /// map's and ride past the limit, a route shown as not exact, as before).
    #[test]
    fn rides_cut_at_the_trip_limit_change_nothing() {
        let mut rng = Rng(0xC0FFEE ^ 41);
        let (mut cut, mut kept, mut cells) = (0usize, 0usize, 0usize);
        for case in 0..600 {
            let t = random_network(&mut rng);
            let minutes = 1 + rng.next(30) as i32;
            let r = Request { max_trip_duration_minutes: 10 + rng.next(30) as i32, ..request(&mut rng, minutes) };
            let r = Request { to_time: r.from_time + 60 * minutes, ..r };
            let (stops, secs) = access(&mut rng, &t, &r);
            let rules = PlannerRules { undeclared_extra_s: rng.next(300) as i32, same_stop_s: rng.next(300) as i32,
                                       early_s: 180, early_headway_s: 600 };
            // declared change times shorter than the model's: rides later than planned, past the limit
            let (mut offsets, mut targets, mut dsecs) = (vec![0usize], vec![], vec![]);
            for u in 0..t.n_stops {
                let mut v: Vec<i32> = t.street_transfers[t.street_transfer_offsets[u]..t.street_transfer_offsets[u + 1]]
                    .chunks(2).chain(t.gtfs_transfers[t.gtfs_transfer_offsets[u]..t.gtfs_transfer_offsets[u + 1]].chunks(2))
                    .map(|c| c[0]).collect();
                v.sort_unstable();
                v.dedup();
                for x in v {
                    targets.push(x);
                    dsecs.push(rng.next(60) as i32);
                }
                offsets.push(targets.len());
            }
            let planner = Planner::new(t.n_stops, offsets, targets, dsecs, rules).unwrap();
            let ptags: Vec<i32> = (0..t.running.len()).map(|_| rng.next(5) as i32 - 1).collect();
            let new = RiderWorker::new(&t, &planner, r, &stops, &secs).with_tags(&ptags).route();
            let mut w = RiderWorker::new(&t, &planner, r, &stops, &secs).with_tags(&ptags);
            w.cut = false;
            let old = w.route();
            assert_eq!(new.planned_i32(), old.planned_i32(), "case {case}: planned");
            let lim = r.max_trip_duration_minutes * 60;
            for (i, (&a, &b)) in new.ridden_i32().iter().zip(&old.ridden_i32()).enumerate() {
                if b != RIDE_NONE && b & !EARLY_BIT >= lim {
                    assert_eq!(a, RIDE_NONE, "case {case}: entry {i} ridden past the limit");
                    cut += 1;
                } else {
                    assert_eq!(a, b, "case {case}: entry {i}");
                    kept += (a != RIDE_NONE) as usize;
                }
                assert_eq!(new.tag(i), old.tag(i), "case {case}: tag {i}");
            }
            let n_points = 1 + rng.next(60) as usize;
            let table = random_egress(&mut rng, n_points, t.n_stops);
            let direct: Vec<i32> = (0..n_points)
                .map(|_| if rng.chance(40) { UNREACHED } else { rng.next(lim as u64 + 600) as i32 })
                .collect();
            let params = PropagationParams { speed_mm_per_s: r.walk_speed_mm_per_s, egress_limit_s: 20 * 60,
                                             max_travel_time_s: lim };
            let early_s = rules.early_s;
            assert_eq!(rider_minutes(&table, &new, t.n_stops, &direct, params, early_s),
                       rider_minutes(&table, &old, t.n_stops, &direct, params, early_s), "case {case}: map");
            assert_eq!(rider_minutes_tagged(&table, &new, t.n_stops, &direct, params, early_s),
                       rider_minutes_tagged(&table, &old, t.n_stops, &direct, params, early_s), "case {case}: tags");
            let useful = useful_stops(&new, t.n_stops, lim);
            let (mut a, mut b) = (PointMinutes::default(), PointMinutes::default());
            for q in 0..n_points {
                point_minutes(&table, &new, t.n_stops, direct[q], params, &useful, q, &mut a);
                point_minutes(&table, &old, t.n_stops, direct[q], params, &useful, q, &mut b);
                assert_eq!((&a.secs, &a.walk, &a.stop, &a.egress), (&b.secs, &b.walk, &b.stop, &b.egress), "case {case}: point {q}");
                for keep in [usize::MAX, 1, 2] {
                    let (pa, pb) = (rider_pick_keep(&a, early_s, keep), rider_pick_keep(&b, early_s, keep));
                    assert_eq!(pa, pb, "case {case}: point {q} pick");
                    // the hover route: the picked minute's plan, traced and ridden
                    if let Some((v, it, _)) = pa {
                        if v < lim && !a.walk[it] {
                            cells += 1;
                            let dep = r.to_time - 60 * (it as i32 + 1);
                            let legs = traced_legs(&t, &planner, r, &stops, &secs, dep, a.stop[it] as usize);
                            let mut w = RiderWorker::new(&t, &planner, r, &stops, &secs);
                            w.cut = false;
                            assert_eq!(legs, traced_legs_with(w, dep, a.stop[it] as usize), "case {case}: legs, dep {dep} lim {lim} v {v} secs {} egress {} early {}", a.secs[it], a.egress[it], a.early[it]);
                        }
                    }
                }
            }
        }
        assert!(cut > 1_000 && kept > 10_000 && cells > 300, "cut {cut}, kept {kept}, routes {cells}");
    }

    /// (4) The early margin: 3 min more exactly when the first line's next trip after the planned one is 15 min or
    /// more later (or there is none).
    #[test]
    fn the_early_margin_applies_from_a_15_minute_wait() {
        for (gap, early) in [(14 * 60 + 59, false), (15 * 60, true), (15 * 60 + 1, true), (600, false), (0, true)] {
            // gap 0: no next trip
            let first: Vec<i32> = if gap == 0 { vec![H8] } else { vec![H8, H8 + gap] };
            let t = change_network(&first, &[], &[], 900, 60_000);
            let planner = Planner::without_declared(4, PlannerRules::PRIM);
            let r = req_at(H8 - 120, 1);
            let rt = RiderWorker::new(&t, &planner, r, &[0], &[60]).route();
            assert_eq!(rt.ridden(1) & EARLY_BIT != 0, early, "gap {gap}");
            // the map: the trip's time plus 3 min when early. One point at stop 1, 60 s away
            let table = EgressTable { offsets: vec![0, 1], stops: vec![1], costs_mm: vec![60_000] };
            let params = PropagationParams { speed_mm_per_s: 1000, egress_limit_s: 1800, max_travel_time_s: 7200 };
            let r = req_at(H8 - 3600, 60);
            let rt = RiderWorker::new(&t, &planner, r, &[0], &[60]).route();
            let (m, c) = rider_minutes(&table, &rt, 4, &[UNREACHED], params, 180);
            // leaves 08:00 - 10 s - 60 s at the latest whole minute: 07:58, at stop 1 08:10, the point 08:11: 13 min
            assert_eq!(c[0], 1);
            assert_eq!(m[0], if early { 16 } else { 13 }, "gap {gap}");
        }
    }

    /// A planner declaring change times on some of the model's pairs (ten in one: out of 16 bits when `wide`), with
    /// shorter and longer ones than the model's.
    fn declaring_planner(rng: &mut Rng, t: &Transit, rules: PlannerRules, wide: bool) -> Planner {
        let (mut offsets, mut targets, mut dsecs) = (vec![0usize], vec![], vec![]);
        for u in 0..t.n_stops {
            let mut v: Vec<i32> = t.street_transfers[t.street_transfer_offsets[u]..t.street_transfer_offsets[u + 1]]
                .chunks(2).chain(t.gtfs_transfers[t.gtfs_transfer_offsets[u]..t.gtfs_transfer_offsets[u + 1]].chunks(2))
                .map(|c| c[0]).collect();
            v.sort_unstable();
            v.dedup();
            for x in v {
                if rng.chance(50) {
                    targets.push(x);
                    dsecs.push(if wide && rng.chance(10) { 40_000 } else { rng.next(600) as i32 });
                }
            }
            offsets.push(targets.len());
        }
        Planner::new(t.n_stops, offsets, targets, dsecs, rules).unwrap()
    }

    /// The change times computed once per timetable (`Planner::changes`) give the search of change times looked up
    /// per pair, label for label: on random networks with declared times, tags, the planner kept across two
    /// timetables (its cache follows the timetable's transfers and the walking settings), and change times out of
    /// 16 bits (none kept: looked up as before).
    #[test]
    fn change_times_computed_once_are_the_looked_up_ones() {
        let mut rng = Rng(0xC4A9_6E5 ^ 60);
        let (mut cached, mut wide) = (0usize, 0usize);
        for case in 0..400 {
            let t = random_network(&mut rng);
            // the same stops, other walks between them (new transfer arrays)
            let street: Vec<i32> = t.street_transfers.chunks(2)
                .flat_map(|c| [c[0], (c[1] as i64 * (50 + rng.next(100) as i64) / 100) as i32]).collect();
            let t2 = Transit { street_transfers: Shared::new(street), ..t.clone() };
            let rules = PlannerRules { undeclared_extra_s: rng.next(300) as i32, same_stop_s: rng.next(300) as i32,
                                       early_s: 180, early_headway_s: 600 };
            let w = rng.chance(20);
            let planner = declaring_planner(&mut rng, &t, rules, w);
            for (k, net) in [&t, &t2, &t].into_iter().enumerate() {
                let minutes = 1 + rng.next(30) as i32;
                let r = request(&mut rng, minutes);
                let (stops, secs) = access(&mut rng, net, &r);
                let ptags: Vec<i32> = (0..net.running.len()).map(|_| rng.next(5) as i32 - 1).collect();
                let new = RiderWorker::new(net, &planner, r, &stops, &secs).with_tags(&ptags);
                cached += new.changes.is_some() as usize;
                wide += new.changes.is_none() as usize;
                let new = new.route();
                let mut w = RiderWorker::new(net, &planner, r, &stops, &secs).with_tags(&ptags);
                w.changes = None;
                let old = w.route();
                assert_eq!(new.planned_i32(), old.planned_i32(), "case {case}.{k}: planned");
                assert_eq!(new.ridden_i32(), old.ridden_i32(), "case {case}.{k}: ridden");
                assert!((0..new.len()).all(|i| new.tag(i) == old.tag(i)), "case {case}.{k}: tags");
            }
        }
        assert!(cached > 300 && wide > 20, "cached {cached}, out of 16 bits {wide}");
    }

    /// `point_minutes`' packed key gives the three lanes' choice: per minute the earliest time and, among equal ones,
    /// the first entry of the row (its stop and walk), on random rows with many ties (walks and times in whole
    /// minutes), stops listed twice, unreached and unridden minutes.
    #[test]
    fn packed_key_is_the_three_lanes() {
        let mut rng = Rng(0x9AC4 ^ 60);
        let (mut ties, mut points) = (0usize, 0usize);
        for case in 0..300 {
            let (n_it, n_stops) = (1 + rng.next(60) as usize, 1 + rng.next(40) as usize);
            let n = n_it * n_stops;
            let lim = 60 * (20 + rng.next(100) as i32);
            let planned: Vec<i32> = (0..n).map(|_| if rng.chance(20) { UNREACHED } else { 60 * rng.next(lim as u64 / 50) as i32 }).collect();
            let ridden: Vec<i32> = planned.iter().map(|&p| match p {
                UNREACHED => RIDE_NONE,
                _ if rng.chance(10) => RIDE_NONE,
                _ => p + rng.next(300) as i32 | if rng.chance(20) { EARLY_BIT } else { 0 },
            }).collect();
            let rt = RiderTimes::from_i32(n_it, &planned, &ridden, None);
            let n_points = 1 + rng.next(20) as usize;
            let (mut offsets, mut stops, mut costs) = (vec![0usize], vec![], vec![]);
            for _ in 0..n_points {
                for _ in 0..rng.next(30) {
                    stops.push(rng.next(n_stops as u64) as i32);
                    costs.push(60_000 * rng.next(25) as i32); // whole minutes at 1 m/s
                }
                offsets.push(stops.len());
            }
            let table = EgressTable { offsets, stops, costs_mm: costs };
            let params = PropagationParams { speed_mm_per_s: 1000, egress_limit_s: 20 * 60, max_travel_time_s: lim };
            let useful: Vec<bool> = (0..n_stops).map(|_| !rng.chance(10)).collect();
            let (mut a, mut b) = (PointMinutes::default(), PointMinutes::default());
            for q in 0..n_points {
                let direct = if rng.chance(50) { UNREACHED } else { 60 * rng.next(lim as u64 / 40) as i32 };
                point_minutes_as(&table, &rt, n_stops, direct, params, &useful, q, &mut a, true);
                point_minutes_as(&table, &rt, n_stops, direct, params, &useful, q, &mut b, false);
                assert_eq!((&a.secs, &a.walk, &a.early, &a.stop, &a.egress), (&b.secs, &b.walk, &b.early, &b.stop, &b.egress),
                           "case {case}: point {q}");
                points += 1;
                // minutes where two entries or more plan the same best time (the first one taken)
                for i in 0..n_it {
                    let c: Vec<i32> = table.range(q)
                        .filter(|&k| useful[table.stop(k)] && table.secs(k, 1000) < 20 * 60)
                        .map(|k| rt.planned(table.stop(k) * n_it + i).saturating_add(table.secs(k, 1000)))
                        .filter(|&c| c < lim).collect();
                    ties += c.iter().min().is_some_and(|m| c.iter().filter(|&x| x == m).count() > 1) as usize;
                }
            }
        }
        assert!(points > 2_000 && ties > 1_000, "points {points}, ties {ties}");
    }

    /// A hover route's trace without rides, its path ridden afterwards (`traced_legs_with`), gives the legs of the
    /// search riding every label (`traced_legs_riding`): every stop of 500 random networks with declared change
    /// times shorter and longer than the model's (rides earlier and later than planned, changes by GTFS and street
    /// pairs, ties), early margins, the same stop re-boarded, unridden plans.
    #[test]
    fn hover_trace_ridden_along_its_path_is_riding_every_label() {
        let mut rng = Rng(0x7EAC_E ^ 60);
        let (mut routes, mut legs, mut changes, mut none, mut early) = (0usize, 0usize, 0usize, 0usize, 0usize);
        for case in 0..500 {
            let t = random_network(&mut rng);
            let r = request(&mut rng, 1);
            let (stops, secs) = access(&mut rng, &t, &r);
            let rules = PlannerRules { undeclared_extra_s: rng.next(300) as i32, same_stop_s: rng.next(300) as i32,
                                       early_s: if rng.chance(70) { 180 } else { 0 }, early_headway_s: 60 * rng.next(20) as i32 };
            let planner = declaring_planner(&mut rng, &t, rules, false);
            let dep = r.from_time + 60 * rng.next(30) as i32;
            for s in 0..t.n_stops {
                let mut a = RiderWorker::new(&t, &planner, r, &stops, &secs);
                a.cut = false;
                let mut b = RiderWorker::new(&t, &planner, r, &stops, &secs);
                b.cut = false;
                let (got, want) = (traced_legs_with(a, dep, s), traced_legs_riding(b, dep, s));
                assert_eq!(got, want, "case {case}: stop {s}");
                match want {
                    Some((l, e)) => {
                        routes += 1;
                        legs += l.len();
                        changes += l.windows(2).filter(|w| w[0][2] != w[1][1]).count();
                        early += e as usize;
                    }
                    None => none += 1,
                }
            }
        }
        assert!(routes > 5_000 && legs > 10_000 && changes > 1_000 && none > 5_000 && early > 500,
                "routes {routes}, legs {legs}, changes {changes}, none {none}, early {early}");
    }

    /// The pick without sorting (`rider_pick_keep_with`, its arrays kept from point to point) is the first version's
    /// with two stable sorts: random minutes with many equal times and trips, walks, unreached minutes, the early
    /// margin, every `keep`.
    #[test]
    fn pick_by_rank_is_the_stable_sorts() {
        fn sorted(m: &PointMinutes, early_s: i32, keep: usize) -> Option<(i32, usize, usize)> {
            let (mut trips, mut minutes) = (Vec::new(), Vec::new());
            rider_trips(m, early_s, &mut trips, &mut minutes);
            if trips.is_empty() {
                return None;
            }
            let n = trips.len();
            let mut order: Vec<usize> = (0..n).collect();
            order.sort_by_key(|&k| trips[k]);
            order.truncate(keep.max(1));
            let k = order[percentile_index(order.len(), 50.0)];
            let mut by_minute: Vec<usize> = (0..m.secs.len()).collect();
            by_minute.sort_by_key(|&i| m.secs[i]);
            let med = by_minute[percentile_index(by_minute.len(), 50.0)];
            Some(if m.secs[med] < trips[k] { (m.secs[med], med, n) } else { (trips[k], minutes[k], n) })
        }
        let mut rng = Rng(0x51C7 ^ 60);
        let (mut scratch, mut picked) = (PickScratch::default(), 0usize);
        for case in 0..20_000 {
            let n_it = 1 + rng.next(60) as usize;
            let walk_s = if rng.chance(30) { 60 * rng.next(60) as i32 } else { UNREACHED };
            let arrive = |rng: &mut Rng| 60 * (30 + rng.next(8) as i32); // few arrivals: trips over several minutes
            let mut m = PointMinutes::default();
            for i in 0..n_it {
                let walk = walk_s != UNREACHED && rng.chance(20);
                let secs = if walk { walk_s } else if rng.chance(15) { UNREACHED } else { arrive(&mut rng) + 60 * (i as i32 + 1) };
                m.secs.push(secs);
                m.walk.push(walk);
                m.early.push(!walk && rng.chance(30));
            }
            for keep in [usize::MAX, 0, 1, 2, 3, 1 + rng.next(10) as usize] {
                let want = sorted(&m, 180, keep);
                assert_eq!(rider_pick_keep_with(&m, 180, keep, &mut scratch), want, "case {case}, keep {keep}");
                picked += want.is_some() as usize;
            }
        }
        assert!(picked > 100_000, "picked {picked}");
    }
}
