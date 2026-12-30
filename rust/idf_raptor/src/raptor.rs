//! Port of R5's `FastRaptorWorker` + `RaptorState` (v7.5), scheduled routes only.
//!
//! The goal is byte-identical output: for every departure minute, the last
//! round's `bestNonTransferTimes`, as travel times in seconds, exactly as
//! `FastRaptorWorker.route()` returns them. Only the state that influences that
//! output is kept: `bestTimes`, `bestNonTransferTimes` and the two "updated"
//! sets. R5's wait / in-vehicle time components and path fields only feed
//! assertions and path reconstruction, so they are left out.
//!
//! Not ported: frequency-based (headway) trips and Monte Carlo draws. The
//! Python side refuses networks with frequencies (IDFM has none).

use crate::rows::StopRows;

pub const UNREACHED: i32 = i32::MAX;
const DEPARTURE_STEP_SEC: i32 = 60;
/// R5's MINIMUM_BOARD_WAIT_SEC: the default of `Request::board_wait_sec`, kept by the checks against R5.
pub const MINIMUM_BOARD_WAIT_SEC: i32 = 60;
const NONE: i32 = -1;

/// Fixed-size bitset with ascending iteration, standing in for java.util.BitSet.
#[derive(Clone)]
pub struct BitSet {
    pub(crate) words: Vec<u64>,
}

impl BitSet {
    pub fn new(n: usize) -> Self {
        BitSet {
            words: vec![0; n.div_ceil(64)],
        }
    }
    #[inline]
    pub fn set(&mut self, i: usize) {
        self.words[i >> 6] |= 1u64 << (i & 63);
    }
    #[inline]
    pub fn get(&self, i: usize) -> bool {
        (self.words[i >> 6] >> (i & 63)) & 1 == 1
    }
    pub fn clear(&mut self) {
        self.words.fill(0);
    }
    /// Indices of set bits, ascending (like iterating with nextSetBit).
    pub fn ones(&self) -> impl Iterator<Item = usize> + '_ {
        self.words.iter().enumerate().flat_map(|(w, &word)| {
            let mut bits = word;
            std::iter::from_fn(move || {
                if bits == 0 {
                    return None;
                }
                let t = bits.trailing_zeros() as usize;
                bits &= bits - 1;
                Some(w * 64 + t)
            })
        })
    }
}

/// An array timetables share: the timetables of a master network's members (the web version: they differ by
/// `running` and the transfers only), and a timetable's copies without some modes. Cloned in O(1), so such a
/// timetable costs its own arrays, not ~45 MB of trips again.
pub type Shared<T> = std::sync::Arc<Vec<T>>;

/// The transit data FastRaptorWorker reads, flattened into arrays.
/// Pattern indices are R5's `transitLayer.tripPatterns` indices.
#[derive(Clone)]
pub struct Transit {
    pub n_stops: usize,
    /// Pattern p's stops are `pattern_stops[pattern_offsets[p]..pattern_offsets[p+1]]`.
    pub pattern_offsets: Shared<usize>,
    pub pattern_stops: Shared<i32>,
    /// Parallel to `pattern_stops`: pick-up / drop-off allowed (R5: != PickDropType.NONE).
    pub pickup: Shared<bool>,
    pub dropoff: Shared<bool>,
    /// R5 `filteredPatterns.runningScheduledPatterns`.
    pub running: Vec<bool>,
    /// R5 `FilteredPattern.noScheduledOvertaking`.
    pub no_overtaking: Shared<bool>,
    /// Number of running scheduled trips per pattern (R5 `runningScheduledTrips`, same order).
    pub n_trips: Shared<usize>,
    /// Start of pattern p's times in `departures` / `arrivals`:
    /// trip t, stop s is at `time_offsets[p] + t * len(p) + s`.
    pub time_offsets: Shared<usize>,
    pub departures: Shared<i32>,
    pub arrivals: Shared<i32>,
    /// `transitLayer.patternsForStop`, CSR.
    pub stop_pattern_offsets: Shared<usize>,
    pub stop_patterns: Shared<u32>,
    /// `transitLayer.streetTransfers`, CSR of (target stop, distance mm) pairs.
    pub street_transfer_offsets: Shared<usize>,
    pub street_transfers: Shared<i32>,
    /// `transitLayer.gtfsTransfers`, CSR of (target stop, seconds) pairs.
    pub gtfs_transfer_offsets: Shared<usize>,
    pub gtfs_transfers: Shared<i32>,
    /// A master network's transfers, shared by its members' timetables (the web version): which pairs are this
    /// timetable's. None: all of them.
    pub transfer_masks: Option<TransferMasks>,
}

/// Per transfer pair (street, GTFS), the members of a master network it belongs to, and the member a timetable is
/// for: its transfers are the pairs with that bit, read in the master's order (each member's own order: wasm.rs).
#[derive(Clone)]
pub struct TransferMasks {
    pub street: Shared<u8>,
    pub gtfs: Shared<u8>,
    pub member: u32,
}

impl Transit {
    /// Whether street transfer pair `k` (`street_transfers[2k..2k + 2]`) is this timetable's.
    #[inline]
    pub fn street_transfer_ok(&self, k: usize) -> bool {
        self.transfer_masks.as_ref().is_none_or(|m| (m.street[k] >> m.member) & 1 == 1)
    }

    /// Whether GTFS transfer pair `k` (`gtfs_transfers[2k..2k + 2]`) is this timetable's.
    #[inline]
    pub fn gtfs_transfer_ok(&self, k: usize) -> bool {
        self.transfer_masks.as_ref().is_none_or(|m| (m.gtfs[k] >> m.member) & 1 == 1)
    }
}

/// The request fields FastRaptorWorker uses.
#[derive(Clone, Copy, Debug)]
pub struct Request {
    pub from_time: i32,
    pub to_time: i32,
    pub max_rides: usize,
    pub max_trip_duration_minutes: i32,
    /// `(int) (request.walkSpeed * 1000)`, computed in float32 like Java.
    pub walk_speed_mm_per_s: i32,
    pub max_walk_time_minutes: i32,
    /// Seconds between reaching a stop and boarding there: R5's 60 (MINIMUM_BOARD_WAIT_SEC) in the checks against R5,
    /// the model's own (config.BOARD_WAIT_S, ticket #52) otherwise.
    pub board_wait_sec: i32,
}

impl Request {
    pub fn n_minutes(&self) -> usize {
        ((self.to_time - self.from_time) / 60) as usize // getTimeWindowLengthMinutes
    }
}

/// RaptorState, reduced to the fields that determine travel times.
///
/// Unlike R5's, the two time arrays are not clipped at each departure minute: a time at or past `limit()` is a stale
/// value from a later minute and means unreached (`set_departure_time`). The search reads times only at stops
/// updated this minute, which are always below the limit. **Any other reader of `best_times` or
/// `best_non_transfer_times` must treat values at or past `limit()` as unreached** (as `Worker::route_inner` does).
#[derive(Clone)]
struct State {
    departure_time: i32,
    max_duration_seconds: i32,
    best_times: Vec<i32>,
    best_non_transfer_times: Vec<i32>,
    stops_updated: BitSet,
    non_transfer_stops_updated: BitSet,
    /// Stops whose times (or tags) `min_merge_previous` may have changed this minute: the only stops besides the
    /// two updated sets where this state can differ from the previous minute's end (`min_merge_previous`).
    touched: BitSet,
    /// Line tags (see `Worker::with_tags`), parallel to the two time arrays; empty when not
    /// tracked. Never read by the search: times are the same with or without them.
    best_tags: Vec<i32>,
    best_non_transfer_tags: Vec<i32>,
    /// Tests: R5's dense passes instead (every stop clipped at each minute, merged at each round), the reference
    /// the sparse ones are checked against.
    #[cfg(test)]
    dense: bool,
}

/// Tag of a stop reached by the access walk only (and, for a point, walked all the way).
pub const TAG_WALK: i32 = 0;

/// The tag a vehicle carries: for a heavy pattern (`pattern_tag >= 0`, a line id), that
/// line with the feeder bit clear; for a feeder (bus, tram: -1), the boarding stop's tag
/// with the feeder bit set (a feeder alone: 1).
#[inline]
pub fn ride_tag(pattern_tag: i32, board_tag: i32) -> i32 {
    if pattern_tag >= 0 {
        (pattern_tag + 1) << 1
    } else {
        board_tag | 1
    }
}

impl State {
    fn new(n_stops: usize, max_duration_seconds: i32, departure_time: i32) -> Self {
        State {
            departure_time,
            max_duration_seconds,
            best_times: vec![UNREACHED; n_stops],
            best_non_transfer_times: vec![UNREACHED; n_stops],
            stops_updated: BitSet::new(n_stops),
            non_transfer_stops_updated: BitSet::new(n_stops),
            touched: BitSet::new(n_stops),
            best_tags: Vec::new(),
            best_non_transfer_tags: Vec::new(),
            #[cfg(test)]
            dense: false,
        }
    }

    /// Clock time from which a stop is unreached: the trip duration limit.
    #[inline]
    fn limit(&self) -> i32 {
        self.departure_time + self.max_duration_seconds
    }

    fn track_tags(&mut self) {
        self.best_tags = vec![TAG_WALK; self.best_times.len()];
        self.best_non_transfer_tags = vec![TAG_WALK; self.best_times.len()];
    }

    /// RaptorState.setTimeAtStop
    ///
    /// A stop's best time is never over its best one by vehicle: an arrival by vehicle that doesn't beat the second beats
    /// neither, and most don't.
    #[inline(always)]
    fn set_time_at_stop(&mut self, stop: usize, time: i32, transfer: bool, tag: i32) -> bool {
        let to_beat = if transfer { self.best_times[stop] } else { self.best_non_transfer_times[stop] };
        if time >= to_beat || time >= self.limit() {
            return false;
        }
        let tags = !self.best_tags.is_empty();
        if !transfer {
            self.best_non_transfer_times[stop] = time;
            self.non_transfer_stops_updated.set(stop);
            if tags {
                self.best_non_transfer_tags[stop] = tag;
            }
        }
        if time < self.best_times[stop] {
            self.best_times[stop] = time;
            self.stops_updated.set(stop);
            if tags {
                self.best_tags[stop] = tag;
            }
        }
        true
    }

    /// RaptorState.setDepartureTime (with ENABLE_OPTIMIZATION_CLEAR_LONG_PATHS); `step`: the
    /// decrement (R5: one minute; longer steps sample the window, see Worker::with_step)
    ///
    /// R5 also resets every time at or past the new limit to unreached, a pass over all stops and rounds each
    /// minute. Here they stay, stale, and mean unreached (see `State`): the same search, since a new time is
    /// written only below the limit (`set_time_at_stop`), so it beats a stale value as it beats UNREACHED, and
    /// boarding and transfers read times only at stops updated this minute.
    fn set_departure_time(&mut self, departure_time: i32, step: i32) {
        assert_eq!(
            self.departure_time - departure_time,
            step,
            "Departure times may only be decremented by one step."
        );
        self.departure_time = departure_time;
        self.stops_updated.clear();
        self.non_transfer_stops_updated.clear();
        self.touched.clear();
        #[cfg(test)]
        if self.dense {
            let max_clock_time = self.limit();
            for t in self.best_times.iter_mut().chain(self.best_non_transfer_times.iter_mut()) {
                if *t >= max_clock_time {
                    *t = UNREACHED;
                }
            }
        }
    }

    /// RaptorState.minMergePrevious (ties prefer the previous round; values are equal either way), only at the
    /// stops where it can change something: those where the previous round's state changed this minute (its
    /// updated sets, and its own `touched`). This state's `touched` becomes that set.
    ///
    /// Exact: at the end of every minute each state's times are at most the previous round's, with the same tag
    /// where they are equal (the merge makes it so, and the round then only lowers times; at the start all are
    /// UNREACHED and TAG_WALK). At a stop where the previous state has not changed since, the merge (`p <= t`
    /// takes p and its tag) leaves this state as it is. For the same reason a stop where the merge took nothing new is
    /// no longer `touched`: the rounds after have nothing to take from it either.
    fn min_merge_previous(&mut self, previous: &State) {
        #[cfg(test)]
        if self.dense {
            return self.min_merge_previous_dense(previous);
        }
        let tags = !self.best_tags.is_empty();
        for (w, word) in self.touched.words.iter_mut().enumerate() {
            let mut bits = previous.touched.words[w]
                | previous.stops_updated.words[w]
                | previous.non_transfer_stops_updated.words[w];
            *word = 0;
            while bits != 0 {
                let bit = bits.trailing_zeros();
                let s = w * 64 + bit as usize;
                bits &= bits - 1;
                let mut changed = false;
                let (t, p) = (&mut self.best_times[s], previous.best_times[s]);
                if p < *t || (tags && p == *t && self.best_tags[s] != previous.best_tags[s]) {
                    *t = p;
                    if tags {
                        self.best_tags[s] = previous.best_tags[s];
                    }
                    changed = true;
                }
                let (t, p) = (&mut self.best_non_transfer_times[s], previous.best_non_transfer_times[s]);
                if p < *t || (tags && p == *t && self.best_non_transfer_tags[s] != previous.best_non_transfer_tags[s]) {
                    *t = p;
                    if tags {
                        self.best_non_transfer_tags[s] = previous.best_non_transfer_tags[s];
                    }
                    changed = true;
                }
                *word |= (changed as u64) << bit;
            }
        }
    }

    /// R5's merge at every stop: the reference for `min_merge_previous`.
    #[cfg(test)]
    fn min_merge_previous_dense(&mut self, previous: &State) {
        if !self.best_tags.is_empty() {
            // times and tags in one pass each (same result as the two loops below, then the tags)
            for ((t, g), (&p, &pg)) in self.best_times.iter_mut().zip(self.best_tags.iter_mut())
                .zip(previous.best_times.iter().zip(&previous.best_tags))
            {
                if p <= *t {
                    *t = p;
                    *g = pg;
                }
            }
            for ((t, g), (&p, &pg)) in self.best_non_transfer_times.iter_mut().zip(self.best_non_transfer_tags.iter_mut())
                .zip(previous.best_non_transfer_times.iter().zip(&previous.best_non_transfer_tags))
            {
                if p <= *t {
                    *t = p;
                    *g = pg;
                }
            }
            return;
        }
        for (t, &p) in self.best_times.iter_mut().zip(&previous.best_times) {
            if p <= *t {
                *t = p;
            }
        }
        for (t, &p) in self
            .best_non_transfer_times
            .iter_mut()
            .zip(&previous.best_non_transfer_times)
        {
            if p <= *t {
                *t = p;
            }
        }
    }
}

/// The trip a pattern was last ridden on in a round, from position `from` to the pattern's end (`Ridden::NONE`: none).
///
/// Riding it again in the same round at an earlier departure, from there or further on, changes nothing: each arrival was
/// compared with the stop's time, and since then that time can only have gone down, and the trip limit come earlier. So the
/// scan of the pattern goes on for its other boardings only (`Worker::do_scheduled_search_for_round`). Most rides are of
/// that kind: a minute earlier, the next bus is still the same one.
#[derive(Clone, Copy)]
struct Ridden {
    trip: u16,
    from: u16,
}

impl Ridden {
    const NONE: Ridden = Ridden { trip: u16::MAX, from: u16::MAX };

    /// NONE where 16 bits don't hold it: the trip is then ridden again.
    fn new(trip: i32, from: usize) -> Ridden {
        match (u16::try_from(trip), u16::try_from(from)) {
            (Ok(trip), Ok(from)) if trip != u16::MAX => Ridden { trip, from },
            _ => Ridden::NONE,
        }
    }

    /// Whether `trip` boarded at position `from` was ridden already.
    #[inline]
    fn holds(self, trip: i32, from: usize) -> bool {
        self.trip as i32 == trip && self.from as usize <= from && self.trip != u16::MAX
    }
}

pub struct Worker<'a> {
    transit: &'a Transit,
    request: Request,
    access_stops: &'a [i32],
    access_times: &'a [i32],
    states: Vec<State>,
    /// The patterns that run (`Transit::running`).
    running: BitSet,
    patterns_to_explore: BitSet,
    /// Per round and pattern.
    ridden: Vec<Vec<Ridden>>,
    step: i32,
    /// Per pattern: a heavy line's id (>= 0) or -1 for a feeder; empty = no tags.
    pattern_tags: &'a [i32],
    /// Tests: the states' R5 dense passes (`State::dense`).
    #[cfg(test)]
    dense: bool,
}

impl<'a> Worker<'a> {
    pub fn new(
        transit: &'a Transit,
        request: Request,
        access_stops: &'a [i32],
        access_times: &'a [i32],
    ) -> Self {
        assert_eq!(access_stops.len(), access_times.len());
        let mut running = BitSet::new(transit.running.len());
        (0..transit.running.len()).filter(|&p| transit.running[p]).for_each(|p| running.set(p));
        Worker {
            transit,
            request,
            access_stops,
            access_times,
            states: Vec::new(),
            running,
            patterns_to_explore: BitSet::new(transit.running.len()),
            ridden: Vec::new(),
            step: DEPARTURE_STEP_SEC,
            pattern_tags: &[],
            #[cfg(test)]
            dense: false,
        }
    }

    /// Track, with each stop's times, the last heavy line ridden to get there and whether a
    /// feeder was ridden after it (`ride_tag`): `pattern_tags` per pattern, a line id or -1.
    /// Times are unchanged; read the tags with `route_tagged`.
    pub fn with_tags(mut self, pattern_tags: &'a [i32]) -> Self {
        assert_eq!(pattern_tags.len(), self.transit.running.len(), "one tag per pattern");
        self.pattern_tags = pattern_tags;
        self
    }

    /// Departures every `step_s` seconds instead of every minute (a multiple of 60 dividing
    /// the window): fewer searches, the window sampled. Not R5's: the web version's fast mode.
    pub fn with_step(mut self, step_s: i32) -> Self {
        assert!(step_s >= 60 && step_s % 60 == 0, "step: whole minutes");
        self.step = step_s;
        self
    }

    /// Searches (departure times) per query.
    pub fn n_iterations(&self) -> usize {
        ((self.request.to_time - self.request.from_time) / self.step) as usize
    }

    /// FastRaptorWorker.route(): travel time (s) to each stop, for each departure
    /// minute from the latest to the earliest, flattened [iteration][stop].
    pub fn route(&mut self) -> Vec<i32> {
        self.route_layout(false)
    }

    /// Like `route`, optionally laid out [stop][iteration] (what propagation reads).
    pub fn route_layout(&mut self, stop_major: bool) -> Vec<i32> {
        self.route_inner(stop_major, None)
    }

    /// Like `route` (iteration-major), with each arrival's tag (`with_tags`), same layout.
    pub fn route_tagged(&mut self) -> (Vec<i32>, Vec<i32>) {
        self.route_tagged_layout(false)
    }

    /// `route_tagged`, both optionally laid out [stop][iteration] (`route_layout`).
    pub fn route_tagged_layout(&mut self, stop_major: bool) -> (Vec<i32>, Vec<i32>) {
        assert!(!self.pattern_tags.is_empty(), "route_tagged needs with_tags");
        let mut tags = vec![TAG_WALK; self.n_iterations() * self.transit.n_stops];
        let times = self.route_inner(stop_major, Some(&mut tags));
        (times, tags)
    }

    fn route_inner(&mut self, stop_major: bool, mut tags_out: Option<&mut Vec<i32>>) -> Vec<i32> {
        let n_stops = self.transit.n_stops;
        let n_iterations = self.n_iterations();
        let mut out = vec![UNREACHED; n_iterations * n_stops];
        let mut departure_time = self.request.to_time - self.step;
        let mut iterations = 0;
        while departure_time >= self.request.from_time {
            self.run_raptor_for_departure_minute(departure_time);
            let state = &self.states[self.request.max_rides];
            let arrivals = &state.best_non_transfer_times;
            // times at or past the limit are stale: unreached (State). Those stops keep what `out` and the tags
            // start with: UNREACHED, and TAG_WALK as R5's dense passes leave an unreached stop's tag.
            let limit = state.limit();
            assert!(
                iterations < n_iterations,
                "Unexpected number of iterations."
            );
            for (s, &a) in arrivals.iter().enumerate() {
                if a >= limit {
                    continue;
                }
                let i = if stop_major {
                    s * n_iterations + iterations
                } else {
                    iterations * n_stops + s
                };
                out[i] = a - departure_time;
                if let Some(tags) = tags_out.as_deref_mut() {
                    tags[i] = state.best_non_transfer_tags[s];
                }
            }
            iterations += 1;
            departure_time -= self.step;
        }
        assert_eq!(iterations, n_iterations, "Unexpected number of iterations.");
        out
    }

    /// `route` as rows of 16 bits, what a click's propagation reads (`rows::StopRows`), with the tags of `with_tags`: the
    /// same times and tags. The trip limit must fit (`StopRows::fits`).
    ///
    /// `route` writes every reached stop at every departure. Here only the stops where the last round's state may have
    /// changed this minute are looked at (its `touched` and its updated set, as `State::min_merge_previous` relies on):
    /// elsewhere the arrival is the one of the minute after, a minute further away. So a stop's row is written from one
    /// change to the next, not a value a minute, each in another place in memory.
    pub fn route_rows(&mut self) -> StopRows {
        let (n_stops, n_it, step) = (self.transit.n_stops, self.n_iterations(), self.step);
        let limit_s = self.request.max_trip_duration_minutes * 60;
        assert!(StopRows::fits(limit_s), "a trip limit past 16 bits of seconds");
        let tagged = !self.pattern_tags.is_empty();
        assert!(self.pattern_tags.iter().all(|&t| ride_tag(t, 1) <= u16::MAX as i32), "a line tag past 16 bits");
        let mut out = if tagged { StopRows::tagged(n_it, n_stops) } else { StopRows::new(n_it, n_stops) };
        let last = self.request.to_time - step;
        // per stop, its arrival (clock time) and tag, and the departure they are there since
        let mut kept = vec![(UNREACHED, TAG_WALK, 0usize); n_stops];
        let mut write = |s: usize, (a, tag, since): (i32, i32, usize), to: usize| {
            if a != UNREACHED {
                out.fill(s, since..to, a - (last - step * since as i32), step, limit_s, tag);
            }
        };
        for it in 0..n_it {
            self.run_raptor_for_departure_minute(last - step * it as i32);
            let state = &self.states[self.request.max_rides];
            for (w, (&t, &u)) in state.touched.words.iter().zip(&state.non_transfer_stops_updated.words).enumerate() {
                let mut bits = t | u;
                while bits != 0 {
                    let s = w * 64 + bits.trailing_zeros() as usize;
                    bits &= bits - 1;
                    let a = state.best_non_transfer_times[s];
                    let tag = if tagged { state.best_non_transfer_tags[s] } else { TAG_WALK };
                    if (a, tag) != (kept[s].0, kept[s].1) {
                        write(s, kept[s], it);
                        kept[s] = (a, tag, it);
                    }
                }
            }
        }
        for (s, &k) in kept.iter().enumerate() {
            write(s, k, n_it);
        }
        out
    }

    // On its own, not inlined into its callers: a browser compiles a function in earnest once it has run enough, and the
    // code already running stays as it is. A click's search in one call ran on the quick code from start to end.
    #[inline(never)]
    fn run_raptor_for_departure_minute(&mut self, departure_time: i32) {
        if self.states.is_empty() {
            self.initialize_schedule_state(departure_time);
        } else {
            self.advance_scheduled_search_to_previous_minute(departure_time);
        }
        let max_rides = self.request.max_rides;
        for round in 1..=max_rides {
            let (before, after) = self.states.split_at_mut(round);
            let previous = &before[round - 1];
            let state = &mut after[0];
            state.min_merge_previous(previous);
            Self::do_scheduled_search_for_round(
                self.transit,
                &self.running,
                &mut self.patterns_to_explore,
                previous,
                state,
                &mut self.ridden[round - 1],
                self.pattern_tags,
                self.request.board_wait_sec,
            );
            if round < max_rides {
                Self::do_transfers(self.transit, &self.request, state);
            }
        }
    }

    fn initialize_schedule_state(&mut self, departure_time: i32) {
        let max_duration = self.request.max_trip_duration_minutes * 60;
        self.states = (0..=self.request.max_rides)
            .map(|_| State::new(self.transit.n_stops, max_duration, departure_time))
            .collect();
        if !self.pattern_tags.is_empty() {
            self.states.iter_mut().for_each(State::track_tags);
        }
        #[cfg(test)]
        self.states.iter_mut().for_each(|s| s.dense = self.dense);
        self.ridden = vec![vec![Ridden::NONE; self.transit.running.len()]; self.request.max_rides];
        let s0 = &mut self.states[0];
        for (&stop, &t) in self.access_stops.iter().zip(self.access_times) {
            s0.set_time_at_stop(stop as usize, t + departure_time, true, TAG_WALK);
        }
    }

    fn advance_scheduled_search_to_previous_minute(&mut self, departure_time: i32) {
        for s in self.states.iter_mut() {
            s.set_departure_time(departure_time, self.step);
        }
        let s0 = &mut self.states[0];
        for (&stop, &t) in self.access_stops.iter().zip(self.access_times) {
            let updated = s0.set_time_at_stop(stop as usize, t + departure_time, true, TAG_WALK);
            assert!(
                updated,
                "Stepping departure time back one minute should always update access stops."
            );
        }
    }

    /// FastRaptorWorker.doScheduledSearchForRound (retainPaths = false)
    #[inline(never)] // as `run_raptor_for_departure_minute`
    fn do_scheduled_search_for_round(
        transit: &Transit,
        running: &BitSet,
        to_explore: &mut BitSet,
        input: &State,
        output: &mut State,
        ridden: &mut [Ridden],
        pattern_tags: &[i32],
        board_wait_sec: i32,
    ) {
        let tags = !pattern_tags.is_empty();
        // patternsToExploreInNextRound(input, runningScheduledPatterns, withinMinute = true)
        to_explore.clear();
        for stop in input.stops_updated.ones() {
            let (a, b) = (
                transit.stop_pattern_offsets[stop],
                transit.stop_pattern_offsets[stop + 1],
            );
            for &p in &transit.stop_patterns[a..b] {
                to_explore.set(p as usize);
            }
        }
        for (x, r) in to_explore.words.iter_mut().zip(&running.words) {
            *x &= r;
        }
        let updated = &input.stops_updated;
        for p in to_explore.ones() {
            let (off, end) = (transit.pattern_offsets[p], transit.pattern_offsets[p + 1]);
            let len = end - off;
            let base = transit.time_offsets[p];
            let n_trips = transit.n_trips[p];
            let no_overtaking = transit.no_overtaking[p];
            let dep = |trip: i32, s: usize| transit.departures[base + trip as usize * len + s];
            let pattern_tag = if tags { pattern_tags[p] } else { -1 };
            let mut on_trip = NONE;
            let mut on_tag = TAG_WALK;
            let last = ridden[p];
            #[cfg(test)]
            let last = if output.dense { Ridden::NONE } else { last };
            // where the trip was boarded, and whether its arrivals further on were compared already (`Ridden`)
            let (mut boarded, mut known) = (0, true);
            let mut arrivals: &[i32] = &[]; // the trip's on board
            let (stops, pickup, dropoff) = (&transit.pattern_stops[off..end], &transit.pickup[off..end], &transit.dropoff[off..end]);
            for (s, ((&stop, &pickup), &dropoff)) in stops.iter().zip(pickup).zip(dropoff).enumerate() {
                let stop = stop as usize;
                if !known && dropoff {
                    output.set_time_at_stop(stop, arrivals[s], false, on_tag);
                }
                if updated.get(stop) && pickup {
                    let earliest_board_time = input.best_times[stop] + board_wait_sec;
                    if on_trip != NONE && earliest_board_time >= dep(on_trip, s) {
                        continue;
                    }
                    let new_trip = if on_trip != NONE && no_overtaking {
                        // checkEarlierScheduledDeparture
                        let mut best = on_trip;
                        let mut candidate = on_trip;
                        loop {
                            candidate -= 1;
                            if candidate < 0 {
                                break;
                            }
                            if dep(candidate, s) > earliest_board_time {
                                best = candidate;
                            } else {
                                break;
                            }
                        }
                        best
                    } else {
                        // findEarliestScheduledDeparture
                        let mut best = NONE;
                        let mut best_departure = i32::MAX;
                        for t in 0..n_trips as i32 {
                            let d = dep(t, s);
                            if d > earliest_board_time && d < best_departure {
                                best = t;
                                best_departure = d;
                                if no_overtaking {
                                    break;
                                }
                            }
                        }
                        best
                    };
                    if new_trip != on_trip {
                        assert!(
                            new_trip != NONE,
                            "Should never change from being on a trip to on no trip."
                        );
                        on_trip = new_trip;
                        let row = base + on_trip as usize * len;
                        arrivals = &transit.arrivals[row..row + len];
                        (boarded, known) = (s, last.holds(new_trip, s));
                        if tags {
                            on_tag = ride_tag(pattern_tag, input.best_tags[stop]);
                        }
                    }
                }
            }
            if !known {
                ridden[p] = Ridden::new(on_trip, boarded);
            }
        }
    }

    /// FastRaptorWorker.doTransfers
    #[inline(never)] // as `run_raptor_for_departure_minute`
    fn do_transfers(transit: &Transit, request: &Request, state: &mut State) {
        let walk_mm = request.walk_speed_mm_per_s;
        let max_walk_mm = walk_mm.wrapping_mul(request.max_walk_time_minutes.wrapping_mul(60));
        let limit = state.limit();
        // Iterate over a snapshot: setTimeAtStop with transfer = true never adds to this set.
        let updated: Vec<usize> = state.non_transfer_stops_updated.ones().collect();
        // a master's member: its own pairs (the masks read once, not through the Option at each pair)
        let (gm, sm) = match &transit.transfer_masks {
            Some(m) => (Some((&m.gtfs[..], m.member)), Some((&m.street[..], m.member))),
            None => (None, None),
        };
        let ok = |m: Option<(&[u8], u32)>, k: usize| m.is_none_or(|(mk, me)| (mk[k] >> me) & 1 == 1);
        for stop in updated {
            let from_time = state.best_non_transfer_times[stop];
            let tag = if state.best_non_transfer_tags.is_empty() { TAG_WALK } else { state.best_non_transfer_tags[stop] };
            let (a, b) = (
                transit.gtfs_transfer_offsets[stop],
                transit.gtfs_transfer_offsets[stop + 1],
            );
            for (j, pair) in transit.gtfs_transfers[a..b].as_chunks::<2>().0.iter().enumerate() {
                if ok(gm, a / 2 + j) {
                    state.set_time_at_stop(pair[0] as usize, from_time + pair[1], true, tag);
                }
            }
            let (a, b) = (
                transit.street_transfer_offsets[stop],
                transit.street_transfer_offsets[stop + 1],
            );
            for (j, pair) in transit.street_transfers[a..b].as_chunks::<2>().0.iter().enumerate() {
                let (distance_mm, best) = (pair[1], state.best_times[pair[0] as usize]);
                // walked in less than `left` seconds, else the stop's time stands: compared in mm, no division
                let left = best.min(limit) as i64 - from_time as i64;
                if distance_mm < max_walk_mm && (distance_mm as i64) < left * walk_mm as i64 && ok(sm, a / 2 + j) {
                    let walk_s = distance_mm / walk_mm;
                    assert!(walk_s >= 0, "Transfer walk time must be positive.");
                    state.set_time_at_stop(pair[0] as usize, from_time + walk_s, true, tag);
                }
            }
        }
    }
}

/// Threads for the multi-core variants: the machine's cores, at most 8 (1 in the browser), or
/// the IDF_RAPTOR_THREADS environment variable (benchmarks, tests).
pub fn n_threads() -> usize {
    if cfg!(target_arch = "wasm32") {
        return 1;
    }
    if let Some(n) = std::env::var("IDF_RAPTOR_THREADS").ok().and_then(|v| v.parse::<usize>().ok()) {
        return n.max(1);
    }
    std::thread::available_parallelism().map_or(1, |n| n.get()).min(8)
}

/// Runs `f` on `n` scoped threads, or once on this thread when `n` is 1 (the browser has none).
/// `f` takes its work from a shared queue until it is empty.
pub fn on_threads<F: Fn() + Sync>(n: usize, f: F) {
    if n <= 1 {
        f();
        return;
    }
    std::thread::scope(|sc| {
        for _ in 0..n {
            sc.spawn(&f);
        }
    });
}

/// Minutes each chunk of `route_tagged_parallel` searches before its own (later departures,
/// discarded): a range search reuses later minutes' arrivals, which can reach a few stops a
/// search starting cold does not. The effect can last the whole window (only 60 minutes of
/// warm-up made every stop time identical on 150 origins); 6 minutes makes the points' minutes
/// identical on scripts/engine_regression.py's 2000 origins (with none: 3 origins, 1 min on a
/// few cells), while 1 origin in 4 still has ~18 of its 3.2 million stop-time entries differ. Hence the
/// tagged search for the map's line colours only; the time maps keep R5's exact search.
/// Override with the IDF_RAPTOR_WARMUP environment variable (tests).
pub const WARMUP_MINUTES: usize = 6;  // without: differences up to 5 minutes into a chunk; 5 gives 2000/2000 identical

fn warmup_minutes() -> usize {
    std::env::var("IDF_RAPTOR_WARMUP").ok().and_then(|v| v.parse().ok()).unwrap_or(WARMUP_MINUTES)
}

/// `Worker::with_tags(..).route_tagged()` with the departure window cut into chunks searched on
/// separate threads, each chunk warmed up on the `WARMUP_MINUTES` before it: close to the single
/// range search's times but not always equal at every stop (see there); tags can also differ
/// between journeys of equal time.
pub fn route_tagged_parallel(
    transit: &Transit,
    request: Request,
    access_stops: &[i32],
    access_times: &[i32],
    pattern_tags: &[i32],
) -> (Vec<i32>, Vec<i32>) {
    let n_it = request.n_minutes();
    let n_chunks = n_threads().min(n_it).max(1);
    if n_chunks == 1 {
        return Worker::new(transit, request, access_stops, access_times).with_tags(pattern_tags).route_tagged();
    }
    let warmup = warmup_minutes();
    let bounds: Vec<(usize, usize)> = (0..n_chunks).map(|c| (c * n_it / n_chunks, (c + 1) * n_it / n_chunks)).collect();
    let parts: Vec<(Vec<i32>, Vec<i32>)> = std::thread::scope(|sc| {
        let handles: Vec<_> = bounds
            .iter()
            .map(|&(i0, i1)| {
                // iteration i departs at to_time - 60 (i + 1): rows i0..i1 are this chunk, latest first,
                // after `skip` warm-up rows
                let skip = warmup.min(i0);
                let sub = Request {
                    from_time: request.to_time - DEPARTURE_STEP_SEC * i1 as i32,
                    to_time: request.to_time - DEPARTURE_STEP_SEC * (i0 - skip) as i32,
                    ..request
                };
                let n = transit.n_stops;
                sc.spawn(move || {
                    let (mut t, mut g) = Worker::new(transit, sub, access_stops, access_times).with_tags(pattern_tags).route_tagged();
                    t.drain(..skip * n);
                    g.drain(..skip * n);
                    (t, g)
                })
            })
            .collect();
        handles.into_iter().map(|h| h.join().unwrap()).collect()
    });
    let mut times = Vec::with_capacity(n_it * transit.n_stops);
    let mut tags = Vec::with_capacity(n_it * transit.n_stops);
    for (t, g) in parts {
        times.extend(t);
        tags.extend(g);
    }
    (times, tags)
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;

    const H8: i32 = 8 * 3600;

    /// Stops 0-1-2 on pattern 0 (two trips), and a pattern 1 from stop 3 to 4.
    /// Street transfer 2 -> 3 of 600 m.
    fn network(pickup0: bool, dropoff1: bool) -> Transit {
        let m = |h: i32, mi: i32| h * 3600 + mi * 60;
        Transit {
            n_stops: 5,
            pattern_offsets: Shared::new(vec![0, 3, 5]),
            pattern_stops: Shared::new(vec![0, 1, 2, 3, 4]),
            pickup: Shared::new(vec![pickup0, true, true, true, true]),
            dropoff: Shared::new(vec![true, dropoff1, true, true, true]),
            running: vec![true, true],
            no_overtaking: Shared::new(vec![true, true]),
            n_trips: Shared::new(vec![2, 1]),
            time_offsets: Shared::new(vec![0, 6]),
            // pattern 0: trip 0 departs 08:05, trip 1 departs 08:20, 10 min per leg
            // pattern 1: one trip leaving stop 3 at 08:40, arriving stop 4 at 08:50
            departures: Shared::new(vec![
                m(8, 5),
                m(8, 15),
                m(8, 25),
                m(8, 20),
                m(8, 30),
                m(8, 40),
                m(8, 40),
                m(8, 50),
            ]),
            arrivals: Shared::new(vec![
                m(8, 5),
                m(8, 15),
                m(8, 25),
                m(8, 20),
                m(8, 30),
                m(8, 40),
                m(8, 40),
                m(8, 50),
            ]),
            stop_pattern_offsets: Shared::new(vec![0, 1, 2, 3, 4, 5]),
            stop_patterns: Shared::new(vec![0, 0, 0, 1, 1]),
            street_transfer_offsets: Shared::new(vec![0, 0, 0, 2, 2, 2]),
            street_transfers: Shared::new(vec![3, 600_000]),
            gtfs_transfer_offsets: Shared::new(vec![0; 6]),
            gtfs_transfers: Shared::new(vec![]),
            transfer_masks: None,
        }
    }

    fn req(from_min: i32, minutes: i32, max_rides: usize, max_minutes: i32) -> Request {
        Request {
            from_time: H8 + from_min * 60,
            to_time: H8 + (from_min + minutes) * 60,
            max_rides,
            max_trip_duration_minutes: max_minutes,
            walk_speed_mm_per_s: 1333,
            max_walk_time_minutes: 30, board_wait_sec: crate::raptor::MINIMUM_BOARD_WAIT_SEC
        }
    }

    fn run(t: &Transit, r: Request, access: &[(i32, i32)]) -> Vec<Vec<i32>> {
        let (s, a): (Vec<i32>, Vec<i32>) = access.iter().cloned().unzip();
        let flat = Worker::new(t, r, &s, &a).route();
        flat.chunks(t.n_stops).map(|c| c.to_vec()).collect()
    }

    #[test]
    fn stop_major_layout_is_the_transpose() {
        let t = network(true, true);
        let r = req(0, 7, 3, 120);
        let (s, a) = (vec![0, 3], vec![30, 300]);
        let rows = Worker::new(&t, r, &s, &a).route_layout(false);
        let cols = Worker::new(&t, r, &s, &a).route_layout(true);
        for it in 0..7 {
            for st in 0..t.n_stops {
                assert_eq!(rows[it * t.n_stops + st], cols[st * 7 + it]);
            }
        }
    }

    #[test]
    fn bitset_iterates_ascending() {
        let mut b = BitSet::new(200);
        for i in [3, 64, 0, 199, 127] {
            b.set(i);
        }
        assert_eq!(b.ones().collect::<Vec<_>>(), vec![0, 3, 64, 127, 199]);
        b.clear();
        assert_eq!(b.ones().count(), 0);
    }

    #[test]
    fn rows_are_latest_minute_first_and_exclude_access_stop() {
        let t = network(true, true);
        let out = run(&t, req(0, 2, 2, 120), &[(0, 0)]);
        assert_eq!(out.len(), 2);
        // row 0 departs 08:01, boards 08:05 trip: stop 1 at 08:15, stop 2 at 08:25
        assert_eq!(out[0][..3], [UNREACHED, 14 * 60, 24 * 60]);
        assert_eq!(out[1][..3], [UNREACHED, 15 * 60, 25 * 60]); // departs 08:00
    }

    #[test]
    fn needs_a_full_minute_and_a_strictly_later_departure() {
        let t = network(true, true);
        // arrive at stop 0 at 08:04:00: earliest board 08:05:00, departure must be later -> 08:20 trip
        let out = run(&t, req(0, 1, 1, 120), &[(0, 4 * 60)]);
        assert_eq!(out[0][1], 30 * 60);
        // arrive at 08:03:59: the 08:05 trip departs after 08:04:59
        let out = run(&t, req(0, 1, 1, 120), &[(0, 4 * 60 - 1)]);
        assert_eq!(out[0][1], 15 * 60);
    }

    #[test]
    fn board_wait_is_the_request_s() {
        // reach stop 0 at 08:04:30: R5's 60 s wait misses the 08:05 trip, a 10 s wait (ticket #52) catches it
        let t = network(true, true);
        assert_eq!(run(&t, req(0, 1, 1, 120), &[(0, 270)])[0][1], 30 * 60);
        let short = Request { board_wait_sec: 10, ..req(0, 1, 1, 120) };
        assert_eq!(run(&t, short, &[(0, 270)])[0][1], 15 * 60);
    }

    #[test]
    fn pickup_and_dropoff_flags() {
        assert!(run(&network(false, true), req(0, 1, 1, 120), &[(0, 0)])[0]
            .iter()
            .all(|&v| v == UNREACHED));
        let out = run(&network(true, false), req(0, 1, 1, 120), &[(0, 0)]);
        assert_eq!(out[0][1], UNREACHED); // no drop-off at stop 1
        assert_eq!(out[0][2], 25 * 60);
    }

    #[test]
    fn transfer_needs_a_second_ride_and_respects_walk_speed() {
        let t = network(true, true);
        assert_eq!(run(&t, req(0, 1, 1, 120), &[(0, 0)])[0][4], UNREACHED); // one ride only
                                                                            // 600 m at 1333 mm/s = 450 s: at stop 3 by 08:32:30, boards 08:40, arrives 08:50
        assert_eq!(run(&t, req(0, 1, 2, 120), &[(0, 0)])[0][4], 50 * 60);
    }

    #[test]
    fn duration_cap_is_strict() {
        let t = network(true, true);
        // stop 2 reached 25 min after an 08:00 departure: not reported when the cap is 25 min
        let out = run(&t, req(0, 1, 1, 25), &[(0, 0)]);
        assert_eq!(out[0][1], 15 * 60);
        assert_eq!(out[0][2], UNREACHED);
    }

    #[test]
    fn tags_leave_times_alone_and_follow_the_last_heavy_line() {
        let t = network(true, true);
        let r = req(0, 30, 3, 120);
        let (s, a) = (vec![0, 3], vec![30, 300]);
        let plain = Worker::new(&t, r, &s, &a).route();
        // pattern 0 heavy (line 7), pattern 1 a feeder
        let pt = [7, -1];
        let (times, tags) = Worker::new(&t, r, &s, &a).with_tags(&pt).route_tagged();
        assert_eq!(plain, times);
        for (it, (row_t, row_g)) in times.chunks(5).zip(tags.chunks(5)).enumerate() {
            for st in [1, 2] {
                if row_t[st] != UNREACHED {
                    assert_eq!(row_g[st], 16, "minute {it} stop {st}");
                }
            }
            // stop 4 by the feeder: from stop 3 walked to (feeder alone) or after line 7
            if row_t[4] != UNREACHED {
                assert!(row_g[4] == 1 || row_g[4] == 17, "minute {it}: {}", row_g[4]);
            }
        }
        // only via line 7 then the feeder: access to stop 0 only
        let (times, tags) = Worker::new(&t, req(0, 1, 3, 120), &[0], &[0]).with_tags(&pt).route_tagged();
        assert_eq!(times[4], 50 * 60);
        assert_eq!(tags[4], 17);
        // feeder alone: access to stop 3 only
        let (_, tags) = Worker::new(&t, req(0, 1, 3, 120), &[3], &[0]).with_tags(&pt).route_tagged();
        assert_eq!(tags[4], 1);
    }

    #[test]
    fn parallel_tagged_search_gives_the_same_times() {
        let t = network(true, true);
        let r = req(0, 30, 3, 120);
        let (s, a) = (vec![0, 3], vec![30, 300]);
        let pt = [7, -1];
        let (seq, _) = Worker::new(&t, r, &s, &a).with_tags(&pt).route_tagged();
        let (par, _) = route_tagged_parallel(&t, r, &s, &a, &pt);
        assert_eq!(seq, par);
    }

    #[test]
    fn range_raptor_matches_independent_searches() {
        // Each departure minute alone must give the same row as inside the range search.
        let t = network(true, true);
        let range = run(&t, req(0, 30, 3, 120), &[(0, 30), (3, 300)]);
        for (row, minute) in range.iter().zip((0..30).rev()) {
            let single = run(&t, req(minute, 1, 3, 120), &[(0, 30), (3, 300)]);
            assert_eq!(*row, single[0], "minute {minute}");
        }
    }

    /// `route_inner` as R5 has it, on states with R5's dense passes (`State::dense`): every stop written each
    /// minute, an unreached one as UNREACHED with the tag its state holds. The reference for the sparse search.
    fn route_dense(mut w: Worker, stop_major: bool) -> (Vec<i32>, Vec<i32>) {
        w.dense = true;
        let (n_stops, n_iterations) = (w.transit.n_stops, w.n_iterations());
        let tagged = !w.pattern_tags.is_empty();
        let mut out = vec![UNREACHED; n_iterations * n_stops];
        let mut tags = vec![TAG_WALK; if tagged { n_iterations * n_stops } else { 0 }];
        let mut departure_time = w.request.to_time - w.step;
        let mut iterations = 0;
        while departure_time >= w.request.from_time {
            w.run_raptor_for_departure_minute(departure_time);
            let state = &w.states[w.request.max_rides];
            for s in 0..n_stops {
                let a = state.best_non_transfer_times[s];
                let i = if stop_major { s * n_iterations + iterations } else { iterations * n_stops + s };
                out[i] = if a == UNREACHED { UNREACHED } else { a - departure_time };
                if tagged {
                    tags[i] = state.best_non_transfer_tags[s];
                }
            }
            iterations += 1;
            departure_time -= w.step;
        }
        (out, tags)
    }

    /// xorshift64*: random networks without a dependency.
    pub(crate) struct Rng(pub(crate) u64);
    impl Rng {
        pub(crate) fn next(&mut self, m: u64) -> u64 {
            self.0 ^= self.0 >> 12;
            self.0 ^= self.0 << 25;
            self.0 ^= self.0 >> 27;
            self.0.wrapping_mul(0x2545F4914F6CDD1D) % m.max(1)
        }
        pub(crate) fn chance(&mut self, pct: u64) -> bool {
            self.next(100) < pct
        }
    }

    /// A random network shaped like R5's (trips sorted by first departure, overtaking flagged as FilteredPattern
    /// does, stops visited twice, street and GTFS transfers), up to ~4 bitset words of stops.
    pub(crate) fn random_network(rng: &mut Rng) -> Transit {
        let n_stops = 5 + rng.next(250) as usize;
        let n_patterns = 1 + rng.next(60) as usize;
        let (mut po, mut ps, mut pick, mut drop) = (vec![0usize], vec![], vec![], vec![]);
        let (mut running, mut noov, mut n_trips, mut toff) = (vec![], vec![], vec![], vec![]);
        let (mut deps, mut arrs) = (vec![], vec![]);
        for _ in 0..n_patterns {
            let len = 2 + rng.next(10) as usize;
            for _ in 0..len {
                ps.push(rng.next(n_stops as u64) as i32);
                pick.push(!rng.chance(10));
                drop.push(!rng.chance(10));
            }
            po.push(ps.len());
            let n = rng.next(20) as usize;
            let mut trips: Vec<(Vec<i32>, Vec<i32>)> = (0..n)
                .map(|_| {
                    let mut t = 7 * 3600 + rng.next(3 * 3600) as i32;
                    let (mut d, mut a) = (vec![], vec![]);
                    for _ in 0..len {
                        a.push(t);
                        t += rng.next(90) as i32;
                        d.push(t);
                        t += 30 + rng.next(600) as i32;
                    }
                    (d, a)
                })
                .collect();
            trips.sort_by_key(|(d, _)| d[0]);
            let overtakes = trips.windows(2).any(|w| w[0].0.iter().zip(&w[1].0).any(|(x, y)| x > y));
            running.push(!rng.chance(10));
            noov.push(!overtakes);
            n_trips.push(n);
            toff.push(deps.len());
            for (d, a) in trips {
                deps.extend(d);
                arrs.extend(a);
            }
        }
        let (mut spo, mut sp) = (vec![0usize], vec![]);
        for s in 0..n_stops as i32 {
            for p in 0..n_patterns {
                if ps[po[p]..po[p + 1]].contains(&s) {
                    sp.push(p as u32);
                }
            }
            spo.push(sp.len());
        }
        let (mut so, mut st, mut go, mut gt) = (vec![0usize], vec![], vec![0usize], vec![]);
        for _ in 0..n_stops {
            for _ in 0..rng.next(5) {
                st.push(rng.next(n_stops as u64) as i32);
                st.push(rng.next(1_500_000) as i32);
            }
            so.push(st.len());
            if rng.chance(15) {
                gt.push(rng.next(n_stops as u64) as i32);
                gt.push(rng.next(400) as i32);
            }
            go.push(gt.len());
        }
        Transit {
            n_stops,
            pattern_offsets: Shared::new(po),
            pattern_stops: Shared::new(ps),
            pickup: Shared::new(pick),
            dropoff: Shared::new(drop),
            running,
            no_overtaking: Shared::new(noov),
            n_trips: Shared::new(n_trips),
            time_offsets: Shared::new(toff),
            departures: Shared::new(deps),
            arrivals: Shared::new(arrs),
            stop_pattern_offsets: Shared::new(spo),
            stop_patterns: Shared::new(sp),
            street_transfer_offsets: Shared::new(so),
            street_transfers: Shared::new(st),
            gtfs_transfer_offsets: Shared::new(go),
            gtfs_transfers: Shared::new(gt),
            transfer_masks: None,
        }
    }

    /// One pattern of `len` stops and `n` trips, arrivals and departures the same (`times`, [trip][stop]).
    fn one_pattern(len: usize, n: usize, times: Vec<i32>) -> Transit {
        let times = Shared::new(times);
        Transit {
            n_stops: len,
            pattern_offsets: Shared::new(vec![0, len]),
            pattern_stops: Shared::new((0..len as i32).collect()),
            pickup: Shared::new(vec![true; len]),
            dropoff: Shared::new(vec![true; len]),
            running: vec![true],
            no_overtaking: Shared::new(vec![false]),
            n_trips: Shared::new(vec![n]),
            time_offsets: Shared::new(vec![0]),
            departures: times.clone(),
            arrivals: times,
            stop_pattern_offsets: Shared::new((0..=len).collect()),
            stop_patterns: Shared::new(vec![0; len]),
            street_transfer_offsets: Shared::new(vec![0; len + 1]),
            street_transfers: Shared::new(vec![]),
            gtfs_transfer_offsets: Shared::new(vec![0; len + 1]),
            gtfs_transfers: Shared::new(vec![]),
            transfer_masks: None,
        }
    }

    /// 16-bit rows count from each departure, not from midnight: trips at 26:00 (93,600 s) fit. The longest trip limit
    /// they hold is 1,092 minutes, nine times the map's 120, and a time one second under it is kept.
    #[test]
    fn rows_hold_trips_after_midnight_and_the_longest_limit() {
        let minutes = 65_535 / 60;
        let limit = minutes * 60;
        let from = 26 * 3600;
        for (ride, reached) in [(limit - 1, true), (limit, false)] {
            // the only departure, `ride` seconds after the window's last minute to its arrival
            let last = from + 60 * 9;
            let t = one_pattern(2, 1, vec![last + 120, last + ride]);
            let request = Request { from_time: from, to_time: from + 600, max_rides: 2, max_trip_duration_minutes: minutes,
                                    walk_speed_mm_per_s: 1000, max_walk_time_minutes: 30, board_wait_sec: 10 };
            let worker = || Worker::new(&t, request, &[0], &[0]);
            let (rows, want) = (worker().route_rows(), worker().route_layout(true));
            assert_eq!(rows.by_stop(), want, "a ride of {ride} s");
            assert_eq!(rows.at(1, 0), if reached { ride } else { UNREACHED });
            assert!((1..10).all(|it| rows.at(1, it) == UNREACHED)); // a minute earlier, a minute too long
        }
        assert!(crate::rows::StopRows::fits(limit) && !crate::rows::StopRows::fits(65_536));
    }

    /// Stale times left in place and merges only where the previous round changed: the same times and tags as
    /// R5's dense passes, on random networks where the trip limit cuts journeys short, in both layouts, with
    /// longer steps too. The rows of 16 bits are compared with the same.
    #[test]
    fn sparse_search_equals_the_dense_one_on_random_networks() {
        let mut rng = Rng(0x9E3779B97F4A7C15);
        let (mut reached, mut stale) = (0usize, 0usize);
        for case in 0..2000 {
            let t = random_network(&mut rng);
            let step = 60 * (1 + rng.next(3) as i32);
            let minutes = step / 60 * (1 + rng.next(30) as i32);
            let from_time = 7 * 3600 + 1800 + rng.next(3600) as i32;
            let request = Request {
                from_time,
                to_time: from_time + 60 * minutes,
                max_rides: 1 + rng.next(6) as usize,
                max_trip_duration_minutes: 5 + rng.next(60) as i32,
                walk_speed_mm_per_s: 900 + rng.next(800) as i32,
                max_walk_time_minutes: 3 + rng.next(30) as i32,
                board_wait_sec: if rng.chance(50) { 10 } else { MINIMUM_BOARD_WAIT_SEC },
            };
            let mut stops: Vec<i32> = (0..1 + rng.next(8)).map(|_| rng.next(t.n_stops as u64) as i32).collect();
            stops.sort();
            stops.dedup(); // one access time per stop, as in R5's map
            // under the trip limit, as R5's access search leaves them
            let secs: Vec<i32> = stops.iter().map(|_| rng.next(60 * request.max_trip_duration_minutes as u64) as i32).collect();
            let pt: Vec<i32> = (0..t.running.len()).map(|_| if rng.chance(40) { rng.next(20) as i32 } else { -1 }).collect();
            let stop_major = rng.chance(50);
            let worker = || Worker::new(&t, request, &stops, &secs).with_step(step);
            let (want, want_tags) = route_dense(worker().with_tags(&pt), stop_major);
            let mut w = worker().with_tags(&pt);
            let (got, got_tags) = w.route_tagged_layout(stop_major);
            assert_eq!(got, want, "case {case}: times {request:?} step {step}");
            assert_eq!(got_tags, want_tags, "case {case}: tags {request:?} step {step}");
            assert_eq!(worker().route_layout(stop_major), want, "case {case}: untagged {request:?} step {step}");
            assert_eq!(route_dense(worker(), stop_major).0, want, "case {case}: dense untagged");
            let (rows, plain) = (worker().with_tags(&pt).route_rows(), worker().route_rows());
            for s in 0..t.n_stops {
                let mut least = UNREACHED;
                for it in 0..rows.n_it() {
                    let i = if stop_major { s * rows.n_it() + it } else { it * t.n_stops + s };
                    assert_eq!((rows.at(s, it), rows.tag(s, it)), (want[i], want_tags[i]), "case {case}: rows, stop {s}, {it}");
                    assert_eq!(plain.at(s, it), want[i], "case {case}: untagged rows, stop {s}, {it}");
                    least = least.min(want[i]);
                }
                assert_eq!(rows.least()[s] as i32, least.min(crate::rows::NO_TIME as i32), "case {case}: least, stop {s}");
                assert!(rows.row(s)[rows.n_it()..].iter().all(|&x| x == crate::rows::NO_TIME));
            }
            reached += want.iter().filter(|&&v| v != UNREACHED).count();
            let last = &w.states[request.max_rides];
            stale += last.best_non_transfer_times.iter().filter(|&&v| v >= last.limit() && v != UNREACHED).count();
        }
        // enough journeys, and enough cut short by the limit with their times left in place, to mean something
        assert!(reached > 100_000 && stale > 5_000, "reached {reached}, stale {stale}");
    }
}
