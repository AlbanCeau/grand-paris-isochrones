//! Travel times from every origin at once: one backward pass over the timetable, for whole matrices (ticket #82; not in
//! R5). The minutes are those of the search (`raptor::Worker`) and the propagation (`propagation.rs`), or the pair is
//! listed as in doubt and the caller computes it again with them (matrix_pass.py). Nothing else: a request or a
//! timetable the argument below does not hold for is refused (`Backward::new`), never answered wrong.
//!
//! **The idea.** A point's time at a departure minute is the lowest, over the boardings the origin can walk to, of the
//! earliest arrival from that boarding. The second part does not depend on the origin. So it is computed once per
//! boarding (a trip at a stop), latest first, from the boardings that follow it: stay on the trip, or alight and walk
//! to the point, or alight, walk and board again. Then each origin takes the minimum over its own boardings, minute by
//! minute. Points go by blocks of `D`, a boarding's label being a vector of `D` values.
//!
//! **Whole minutes.** Every step is a minimum and rounding down keeps the order: floor(min(a, b)) = min(floor(a),
//! floor(b)), and the same for a rank among 60 values. The seconds are needed only to know which trips can be boarded.
//!
//! **Why the minutes are the search's.** A boarding has two labels, one never later than the search and one never
//! earlier. Where an origin gets the same minute from both, that is the search's. Where it does not, the pair is in doubt.
//! - The first takes every journey the search can make, and some it can't: more rides than the limit.
//! - The second (`sure`) takes only journeys the search does at least as well: no more rides than the limit, and the
//!   slowest trip it may hold where trips overtake.
//!
//! They differ on one label in a thousand, so the second is stored only there.
//!
//! **Trips that overtake.** The search boards the first trip to leave, even when a later one, x, overtakes it
//! (`unsafe_boardings`). So only who reaches the stop once the trip before has left boards x: the labels of the boardings
//! that leave no later than that trip do not have it (`Overtaken::after`). And who reaches the stop in time for x may hold
//! a trip that left before it: the second label rides the slowest of those, stop by stop (`Overtaken::slowest`).
//!
//! **Why each holds, by induction on the rides.** The search has a time at a stop, the lowest it found. When it found it,
//! it boarded there the first trip to leave after, or kept one that leaves before: these are boardings of the first label,
//! which is thus never later. A journey of the second label is at the stop at that time or later. So when it boards x, the
//! search boards x or holds a trip that leaves before x, and along the way it changes only for a trip that leaves before
//! the one it holds.

use crate::propagation::EgressTable;
use crate::raptor::{Request, Transit};

/// Points per block.
pub const D: usize = 256;
/// A label: the arrival in whole minutes after the window's start, then its rides (`RIDES`: that many or more). The lowest
/// label is the earliest, then the one with the fewest rides.
const LOW_BITS: u32 = 5;
const RIDES: u16 = (1 << LOW_BITS) - 1;
const NONE: u16 = u16::MAX;
type V = [u16; D];
/// A label's minutes alone, `FAR` not reached: what the origins read.
type B = [u8; D];

/// No label, no boarding.
const NO: u32 = u32::MAX;
/// On a label's number, for the origins: its two bounds differ.
const TWO: u32 = 1 << 31;

/// Minutes byte of a point not reached.
pub const FAR: u8 = 255;

#[inline(always)]
fn vmin<T: Copy + Ord>(a: &mut [T; D], b: &[T; D]) {
    for i in 0..D {
        a[i] = a[i].min(b[i]);
    }
}

/// A label with one more ride. `RIDES` stays, so the count never runs into the minutes (NONE stays too).
#[inline(always)]
fn ride(l: u16) -> u16 {
    l + (l & RIDES < RIDES) as u16
}

/// One ride from a stop of a trip to the next.
#[derive(Clone, Copy)]
struct Hop {
    trip: u32,
    stop: u32,
    dep: i32,
    to: u32,
    arr: i32,
    pickup: bool,
    dropoff: bool,
    /// Its number in `Backward::overtaken`, or `NO`.
    mark: u32,
}

/// A boarding of a trip x where the search may take, or already hold, one that arrives later (`unsafe_boardings`).
struct Overtaken {
    /// When the trip before x leaves: who is there by then boards that one. None: not known, the search may always board x.
    after: Option<i32>,
    /// The slowest trip the search may hold instead: where and when it lets off, (stop, arrival), and the boardings that
    /// gives. Empty: not known.
    slowest: (Vec<(u32, i32)>, Vec<u32>),
}

/// Whether pattern `p`'s trips leave every stop in the order they are listed.
fn leave_in_order(t: &Transit, p: usize) -> bool {
    let len = t.pattern_offsets[p + 1] - t.pattern_offsets[p];
    let dep = |k: usize, i: usize| t.departures[t.time_offsets[p] + k * len + i];
    (1..t.n_trips[p]).all(|k| (0..len).all(|i| dep(k - 1, i) <= dep(k, i)))
}

/// Per boarding of pattern `p`, [trip x][position i]: whether the search, at the stop in time for x, may arrive later
/// than x further on. It boards the first trip to leave (the first listed among equals), and changes to an earlier one
/// along the way when it can. So a boarding is safe when, at i and at every later position, every trip leaving before x
/// (or with it, listed before) is no later than x at every stop after. By induction the trip the search holds is then
/// never later than x.
///
/// `no_overtaking` tells the search it may take the first trip listed that has not left. Where the departures are not
/// in that order although the flag is set, no boarding of the pattern is safe.
fn unsafe_boardings(t: &Transit, p: usize) -> Vec<Vec<bool>> {
    let (n, len) = (t.n_trips[p], t.pattern_offsets[p + 1] - t.pattern_offsets[p]);
    let at = |k: usize| t.time_offsets[p] + k * len;
    let (dep, arr) = (|k: usize, i: usize| t.departures[at(k) + i], |k: usize, i: usize| t.arrivals[at(k) + i]);
    let leave_in_order = leave_in_order(t, p);
    if t.no_overtaking[p] && !leave_in_order {
        return vec![vec![true; len]; n];
    }
    let mut out = vec![vec![false; len]; n];
    // in order one after the other: in order for every pair, every boarding is safe
    if leave_in_order && (1..n).all(|k| (0..len).all(|i| arr(k - 1, i) <= arr(k, i))) {
        return out;
    }
    for (x, row) in out.iter_mut().enumerate() {
        for y in (0..n).filter(|&y| y != x) {
            let mut later = false; // y after x at a stop further on
            let mut bad = false;
            for i in (0..len).rev() {
                bad |= later && (dep(y, i), y) < (dep(x, i), x);
                row[i] |= bad;
                later |= dep(y, i) > dep(x, i) || arr(y, i) > arr(x, i);
            }
        }
    }
    out
}

impl Overtaken {
    /// Trip x boarded at position i of pattern p. `gives`: adds the boardings that alighting at a stop at a time gives.
    /// Arrivals from `end` on are too late.
    fn new(t: &Transit, p: usize, x: usize, i: usize, end: i32, gives: &mut dyn FnMut(usize, i32, &mut Vec<u32>)) -> Overtaken {
        let mut slowest = (vec![], vec![]);
        if t.no_overtaking[p] && !leave_in_order(t, p) {
            return Overtaken { after: None, slowest }; // boarded in the order listed, whatever leaves first
        }
        let (a, n, len) = (t.pattern_offsets[p], t.n_trips[p], t.pattern_offsets[p + 1] - t.pattern_offsets[p]);
        let at = |k: usize| t.time_offsets[p] + k * len;
        let leaves = |k: usize, i: usize| (t.departures[at(k) + i], k); // the order the search boards in
        let after = (0..n).filter(|&y| leaves(y, i) < leaves(x, i)).map(|y| leaves(y, i).0).max();
        let mut held: Vec<usize> = (0..n).filter(|&y| leaves(y, i) <= leaves(x, i)).collect();
        for j in i + 1..len {
            let arr = held.iter().map(|&y| t.arrivals[at(y) + j]).max().unwrap();
            if t.dropoff[a + j] && arr < end {
                let s = t.pattern_stops[a + j] as usize;
                slowest.0.push((s as u32, arr));
                gives(s, arr, &mut slowest.1);
            }
            // there it may change to any trip that leaves before the one it holds
            let last = held.iter().map(|&y| leaves(y, j)).max().unwrap();
            held = (0..n).filter(|&y| leaves(y, j) < last || held.contains(&y)).collect();
        }
        Overtaken { after, slowest }
    }
}

/// One request's timetable, ready for the pass over any block of points.
pub struct Backward {
    /// Latest departure first, within a trip the later position first: every ride that can follow one comes before it.
    hops: Vec<Hop>,
    n_trips: usize,
    n_stops: usize,
    /// Per hop boardable at its start: the next later one at the same stop (`NO`: none).
    next: Vec<u32>,
    /// Per hop: the boardings that alighting at its end gives, CSR.
    then_off: Vec<u32>,
    then: Vec<u32>,
    /// Per stop: its boardings, latest first, CSR.
    at_off: Vec<u32>,
    at: Vec<u32>,
    overtaken: Vec<Overtaken>,
    /// (boarding, the overtaken one that may follow it), by boarding. These are not in the chain (`next`).
    may_follow: Vec<(u32, u32)>,
    from_time: i32,
    n_min: usize,
    limit_min: i32,
    wait: i32,
    max_rides: u16,
    egress_limit_s: i32,
}

impl Backward {
    /// The timetable of `r`'s window, for egress walks under `egress_limit_s`. Err: what the pass does not cover.
    pub fn new(t: &Transit, r: &Request, egress_limit_s: i32) -> Result<Backward, String> {
        let no = |what: &str| Err(format!("the backward pass does not cover {what}"));
        let (window, limit) = (r.to_time - r.from_time, r.max_trip_duration_minutes);
        if window <= 0 || window % 60 != 0 || window / 60 > 64 {
            return no("a window that is not 1 to 64 whole minutes");
        }
        if limit <= 0 || window / 60 + limit > FAR as i32 + 1 {
            return no("a window and a trip limit over 256 minutes together");
        }
        if r.max_rides == 0 || r.max_rides >= RIDES as usize {
            return no("over 30 rides");
        }
        // in 16 bits. So the latest arrival, in minutes, is always under NONE's
        if !(1..=u16::MAX as i32).contains(&egress_limit_s) {
            return no("an egress limit this long");
        }
        if r.board_wait_sec < 0 || r.walk_speed_mm_per_s <= 0 {
            return no("a negative wait or walking speed");
        }
        if t.transfer_masks.is_some() {
            return no("a master network's timetable");
        }
        if t.gtfs_transfers.as_chunks::<2>().0.iter().chain(t.street_transfers.as_chunks::<2>().0).any(|p| p[1] < 0) {
            return no("a transfer that takes less than no time");
        }
        // arrivals from here on are too late at every minute
        let end = r.to_time - 60 + limit * 60;
        let mut hops: Vec<(Hop, u32)> = vec![];
        let mut marked: Vec<[usize; 3]> = vec![]; // the overtaken boardings: (pattern, trip, position)
        let mut n_trips = 0u32;
        for p in (0..t.running.len()).filter(|&p| t.running[p]) {
            let (a, len) = (t.pattern_offsets[p], t.pattern_offsets[p + 1] - t.pattern_offsets[p]);
            let mut marks = None;
            for k in 0..t.n_trips[p] {
                let base = t.time_offsets[p] + k * len;
                let mut any = false;
                for i in 0..len.saturating_sub(1) {
                    let (dep, arr) = (t.departures[base + i], t.arrivals[base + i + 1]);
                    if arr < dep || t.departures[base + i + 1] < dep {
                        return no("a trip that goes back in time");
                    }
                    if dep > r.from_time + r.board_wait_sec && arr < end {
                        let marks = marks.get_or_insert_with(|| unsafe_boardings(t, p));
                        let mark = if marks[k][i] && t.pickup[a + i] { marked.len() as u32 } else { NO };
                        if mark != NO {
                            marked.push([p, k, i]);
                        }
                        let h = Hop { trip: n_trips, stop: t.pattern_stops[a + i] as u32, dep, to: t.pattern_stops[a + i + 1] as u32,
                                      arr, pickup: t.pickup[a + i], dropoff: t.dropoff[a + i + 1], mark };
                        hops.push((h, i as u32));
                        any = true;
                    }
                }
                n_trips += any as u32;
            }
        }
        hops.sort_by(|x, y| y.0.dep.cmp(&x.0.dep).then(y.1.cmp(&x.1)));
        let hops: Vec<Hop> = hops.into_iter().map(|h| h.0).collect();

        let mut lists: Vec<Vec<u32>> = vec![vec![]; t.n_stops];
        let mut next = vec![NO; hops.len()];
        let mut overtaking = vec![false; t.n_stops];
        hops.iter().filter(|h| h.mark != NO).for_each(|h| overtaking[h.stop as usize] = true);
        // the stops that alighting at one gives, and the time each is ready to board at
        let max_mm = r.walk_speed_mm_per_s.wrapping_mul(r.max_walk_time_minutes.wrapping_mul(60)); // as the search
        let around = |s: usize, arr: i32, look: &mut dyn FnMut(u32, i32)| {
            look(s as u32, arr + r.board_wait_sec);
            for q in t.gtfs_transfers[t.gtfs_transfer_offsets[s]..t.gtfs_transfer_offsets[s + 1]].as_chunks::<2>().0 {
                look(q[0] as u32, arr + q[1] + r.board_wait_sec);
            }
            for q in t.street_transfers[t.street_transfer_offsets[s]..t.street_transfer_offsets[s + 1]].as_chunks::<2>().0 {
                if q[1] < max_mm {
                    look(q[0] as u32, arr + q[1] / r.walk_speed_mm_per_s + r.board_wait_sec);
                }
            }
        };
        // the first boarding of a stop's list leaving after `at`: the last of the list that does. The later ones are in its
        // label (`next`)
        let first = |l: &[u32], at: i32| l[..l.partition_point(|&e| hops[e as usize].dep > at)].last().copied();
        let (mut then_off, mut then) = (vec![0u32], vec![]);
        // per trip: the boardings its later stops already give, (stop, boarding). The trip's vector has them
        let mut given: Vec<Vec<(u32, u32)>> = vec![vec![]; n_trips as usize];
        for (c, x) in hops.iter().enumerate() {
            if x.dropoff {
                let g = &mut given[x.trip as usize];
                around(x.to as usize, x.arr, &mut |stop, at| {
                    let Some(e) = first(&lists[stop as usize], at) else { return };
                    // boardings are numbered latest first: a later number at the stop has this one in its label, but for the
                    // overtaken ones
                    if !overtaking[stop as usize] {
                        match g.iter_mut().find(|y| y.0 == stop) {
                            Some(y) if y.1 >= e => return,
                            Some(y) => y.1 = e,
                            None => g.push((stop, e)),
                        }
                    }
                    then.push(e);
                });
            }
            then_off.push(then.len() as u32);
            if x.pickup {
                let l = &mut lists[x.stop as usize];
                if let Some(&e) = l.last() {
                    next[c] = e;
                }
                l.push(c as u32);
            }
        }
        let overtaken: Vec<Overtaken> = marked.iter().map(|&[p, x, i]| {
            Overtaken::new(t, p, x, i, end, &mut |s, arr, then| {
                around(s, arr, &mut |stop, at| then.extend(first(&lists[stop as usize], at)));
            })
        }).collect();
        let mut may_follow = vec![];
        for (c, x) in hops.iter().enumerate().filter(|h| h.1.mark != NO) {
            if let Some(after) = overtaken[x.mark as usize].after {
                let l = &lists[x.stop as usize][lists[x.stop as usize].partition_point(|&e| e < c as u32)..];
                may_follow.extend(l.iter().take_while(|&&e| hops[e as usize].dep > after).map(|&e| (e, x.mark)));
            }
        }
        may_follow.sort_unstable();
        let (mut at_off, mut at) = (vec![0u32], vec![]);
        for l in &lists {
            at.extend_from_slice(l);
            at_off.push(at.len() as u32);
        }
        Ok(Backward { hops, n_trips: n_trips as usize, n_stops: t.n_stops, next, then_off, then, at_off, at, overtaken, may_follow,
                      from_time: r.from_time, n_min: r.n_minutes(), limit_min: limit, wait: r.board_wait_sec,
                      max_rides: r.max_rides as u16, egress_limit_s })
    }

    pub fn n_minutes(&self) -> usize {
        self.n_min
    }
    pub fn n_stops(&self) -> usize {
        self.n_stops
    }

    /// Boardings in the window, of which where the search may take a later trip.
    pub fn n_boardings(&self) -> (usize, usize) {
        (self.at.len(), self.at.iter().filter(|&&c| self.hops[c as usize].mark != NO).count())
    }

    /// Every origin's boardings. Origin o walks to `stops[off[o]..off[o + 1]]` in `secs`. `order`: the origins in the
    /// order they are computed (each once): neighbours one after the other read the same labels.
    pub fn origins(&self, off: &[i64], stops: &[i32], secs: &[i32], order: &[u32], threads: usize) -> Result<Origins, String> {
        let n = order.len();
        let mut seen = vec![false; n];
        if off.len() != n + 1 || stops.len() != secs.len() || off.first() != Some(&0) || off[n] != stops.len() as i64
            || off.windows(2).any(|w| w[0] > w[1])
            || stops.iter().any(|&s| s < 0 || s as usize >= self.n_stops)
            || order.iter().any(|&o| o as usize >= n || std::mem::replace(&mut seen[o as usize], true))
        {
            return Err("origins: offsets, stops or order out of range".into());
        }
        if secs.iter().any(|&s| s < 0) {
            return Err("origins: a walk that takes less than no time".into());
        }
        let per = n.div_ceil(threads.max(1)).max(1);
        let parts: Vec<(Vec<u32>, Vec<u32>)> = std::thread::scope(|sc| {
            let hs: Vec<_> = order.chunks(per).map(|part| {
                sc.spawn(move || {
                    let (mut to, mut out) = (vec![], vec![]);
                    // per trip: the origin that has it (its number + 1), and from which boarding
                    let mut has = vec![(0u32, 0u32); self.n_trips];
                    for &o in part {
                        let r = off[o as usize] as usize..off[o as usize + 1] as usize;
                        self.boardings(o + 1, &stops[r.clone()], &secs[r], &mut has, &mut to, &mut out);
                    }
                    (to, out)
                })
            }).collect();
            hs.into_iter().map(|h| h.join().unwrap()).collect()
        });
        let (mut to, mut boards) = (vec![0u32], vec![]);
        for (o, x) in parts {
            let base = boards.len() as u32;
            to.extend(o.iter().map(|v| v + base));
            boards.extend(x);
        }
        Ok(Origins { off: to, boards, order: order.to_vec() })
    }

    /// One origin's boardings, minute by minute from the latest departure. One is left out when the origin already has,
    /// for every trip it adds, that trip from the same position or an earlier one: its label has nothing new.
    fn boardings(&self, me: u32, stops: &[i32], secs: &[i32], has: &mut [(u32, u32)], off: &mut Vec<u32>, out: &mut Vec<u32>) {
        let mut ptr: Vec<u32> = stops.iter().map(|&s| self.at_off[s as usize]).collect();
        for m in (0..self.n_min).rev() {
            let dep = self.from_time + 60 * m as i32;
            for ((&s, &w), ptr) in stops.iter().zip(secs).zip(&mut ptr) {
                let first = *ptr;
                while *ptr < self.at_off[s as usize + 1] && self.hops[self.at[*ptr as usize] as usize].dep > dep + w + self.wait {
                    *ptr += 1;
                }
                let mut adds = false;
                for &e in &self.at[first as usize..*ptr as usize] {
                    let x = &self.hops[e as usize];
                    let h = &mut has[x.trip as usize];
                    if x.mark != NO {
                        adds = true; // for some minutes only: not kept in `has`
                    } else if h.0 != me || h.1 < e {
                        // within a trip, an earlier position is a later number
                        *h = (me, e);
                        adds = true;
                    }
                }
                if adds {
                    out.push(self.at[*ptr as usize - 1]);
                }
            }
            off.push(out.len() as u32);
        }
    }

    /// The pass over the timetable for one block: every boarding's label, in `w`. `near`: per stop, the block's points it
    /// gives, (point, seconds).
    fn labels(&self, near_off: &[u32], near: &[(u16, u16)], w: &mut Work, n: &mut Counts) {
        w.clear(self);
        let near = |s: u32| &near[near_off[s as usize] as usize..near_off[s as usize + 1] as usize];
        let minute = |at: i32, walk: u16| (((at + walk as i32 - self.from_time) / 60) << LOW_BITS) as u16;
        let mut may_follow = &self.may_follow[..];
        let most = self.max_rides;
        for (c, x) in self.hops.iter().enumerate() {
            // `w.trip[k]`: the label of being on the trip, from this hop on
            let k = x.trip as usize;
            if x.dropoff {
                for &(d, s) in near(x.to) {
                    let l = minute(x.arr, s);
                    w.trip[k][d as usize] = w.trip[k][d as usize].min(l);
                    if w.trip_sure[k] != NO {
                        let t = &mut w.sure[w.trip_sure[k] as usize][d as usize];
                        *t = l.min(*t);
                    }
                    w.some[k] = true;
                }
                for &e in &self.then[self.then_off[c] as usize..self.then_off[c + 1] as usize] {
                    let v = w.at[e as usize];
                    if v != NO {
                        if w.trip_sure[k] != NO || w.board_sure[v as usize] != NO {
                            w.ride_on_sure(k, v);
                        }
                        vmin(&mut w.trip[k], &w.board[v as usize]);
                        w.some[k] = true;
                        n.minimums += 1;
                    }
                }
            }
            if !x.pickup {
                continue;
            }
            // the label of boarding here or later at this stop: with one more ride than from the seat
            let later = if self.next[c] == NO { NO } else { w.chain[self.next[c] as usize] };
            w.chain[c] = later;
            if w.some[k] {
                let after = if later == NO { &[NONE; D] } else { &w.board[later as usize] };
                let (mut differs, mut over) = (0u16, 0u16);
                for i in 0..D {
                    let v = ride(w.trip[k][i]).min(after[i]);
                    differs |= v ^ after[i];
                    over |= ((v != NONE) & (v & RIDES > most)) as u16;
                    w.fresh[i] = v;
                }
                if over != 0 || x.mark != NO || w.trip_sure[k] != NO || later != NO && w.board_sure[later as usize] != NO {
                    let own = if x.mark == NO { None } else { Some(&self.overtaken[x.mark as usize]) };
                    w.chain[c] = self.two_bounds(x, own, later, w, |s, at, v| {
                        near(s).iter().for_each(|&(d, s)| v[d as usize] = v[d as usize].min(minute(at, s)));
                    });
                } else if differs != 0 {
                    // kept only when it improves on the next boarding at the stop
                    w.chain[c] = w.keep(None);
                }
            }
            w.at[c] = w.chain[c];
            let n = may_follow.iter().take_while(|y| y.0 == c as u32).count();
            if n > 0 {
                w.fresh = w.label(w.chain[c]);
                may_follow[..n].iter().for_each(|y| vmin(&mut w.fresh, &w.overtaken[y.1 as usize]));
                let sure = w.sure_label(w.chain[c]);
                w.at[c] = w.keep(Some(sure));
                may_follow = &may_follow[n..];
            }
        }
        n.labels += w.kept as u64;
    }

    /// The label of boarding `x` or later (`later`) at its stop, where its two bounds may differ. `near`: lowers a label by
    /// the points a stop gives, reached at a time. An overtaken boarding with a time it may be made after (`own`) is kept
    /// apart, in `w.overtaken`.
    #[inline(never)]
    fn two_bounds(&self, x: &Hop, own: Option<&Overtaken>, later: u32, w: &mut Work, near: impl Fn(u32, i32, &mut V)) -> u32 {
        let k = x.trip as usize;
        let sure = match own {
            None if w.trip_sure[k] == NO => w.trip[k],
            None => w.sure[w.trip_sure[k] as usize],
            Some(o) => {
                let mut v = [NONE; D];
                o.slowest.0.iter().for_each(|&(s, at)| near(s, at, &mut v));
                o.slowest.1.iter().for_each(|&e| vmin(&mut v, &w.sure_label(w.chain[e as usize])));
                v
            }
        };
        let (after, after_sure) = (w.label(later), w.sure_label(later));
        let mut mine = w.trip[k].map(ride);
        if own.is_some_and(|o| o.after.is_some()) {
            w.overtaken[x.mark as usize] = mine;
            mine = [NONE; D];
        }
        let mut both = sure.map(|l| if ride(l) & RIDES > self.max_rides { NONE } else { ride(l) });
        vmin(&mut mine, &after);
        vmin(&mut both, &after_sure);
        if mine == after && both == after_sure {
            return later;
        }
        w.fresh = mine;
        w.keep(Some(both))
    }

    /// The block's minutes from every origin, after `labels`: `out[origin]`, `FAR` not reached, the value of rank `rank`
    /// (0: the lowest) over the window's minutes. `walk`: per origin, the block's points reached on foot, (point, minutes).
    /// `linked[o]` false: the origin reaches nothing. Pairs whose two bounds give another minute go to `doubt`.
    #[allow(clippy::too_many_arguments)]
    fn minutes(&self, og: &Origins, walk_off: &[u32], walk: &[(u16, u8)], linked: &[bool], rank: usize, w: &Work,
               out: &mut [B], doubt: &mut Vec<(u32, u16)>, n: &mut Counts) {
        for (k, &o) in og.order.iter().enumerate() {
            let foot = &walk[walk_off[o as usize] as usize..walk_off[o as usize + 1] as usize];
            let dst = &mut out[o as usize];
            dst.fill(FAR);
            if !linked[o as usize] {
                continue;
            }
            let walked = |a: &mut B| foot.iter().for_each(|&(d, t)| a[d as usize] = a[d as usize].min(t));
            let two = self.origin(og, k, rank, w, |v| &w.bytes[v as usize], dst, n);
            walked(dst);
            if two {
                let mut sure = [FAR; D];
                self.origin(og, k, rank, w, |v| w.sure_bytes(v), &mut sure, n);
                walked(&mut sure);
                doubt.extend((0..D).filter(|&d| dst[d] != sure[d]).map(|d| (o, d as u16)));
            }
        }
    }

    /// The minutes by vehicle of the k-th origin computed, from one of the two bounds (`label`: by number). Returned:
    /// whether the two differ on a label it takes.
    #[allow(clippy::too_many_arguments)]
    fn origin<'a>(&self, og: &Origins, k: usize, rank: usize, w: &Work, label: impl Fn(u32) -> &'a B, dst: &mut B, n: &mut Counts) -> bool {
        // the arrivals, for the departure minutes they hold for: (minutes to the first departure with other arrivals, how many)
        let mut runs = [(0u8, 0u8); 64];
        let mut arrivals = [[FAR; D]; 64];
        let mut cur = [FAR; D];
        let (mut r, mut two) = (0, false);
        for i in 0..self.n_min {
            let mut last = NO;
            for &e in og.of(k, i, self.n_min) {
                let v = w.of_origins[e as usize];
                if v != NO && v != last {
                    vmin(&mut cur, label(v & !TWO));
                    two |= v & TWO != 0;
                    last = v;
                    n.origin_minimums += 1;
                }
            }
            // one minute in six changes an arrival: the others lengthen the run
            if last != NO && (r == 0 || cur != arrivals[r - 1]) {
                arrivals[r] = cur;
                runs[r].0 = (self.n_min - i) as u8;
                r += 1;
            }
            if r > 0 {
                runs[r - 1].1 += 1;
            }
        }
        if r > 0 {
            select(&runs[..r], &arrivals[..r], rank, self.limit_min as u8, dst);
        }
        two
    }

    /// Block `b`: points `b D..(b + 1) D` of `table` (the last block's missing points are not reached).
    #[allow(clippy::too_many_arguments)]
    pub fn block(&self, b: usize, table: &EgressTable, speed_mm_per_s: i32, og: &Origins, walks: &Walks, linked: &[bool], rank: usize,
                 w: &mut Work) -> Block {
        let points = b * D..((b + 1) * D).min(table.offsets.len() - 1);
        let mut n = Counts::default();
        let t0 = std::time::Instant::now();
        let (near_off, near) = by_stop(table, points.clone(), self.n_stops, speed_mm_per_s, self.egress_limit_s);
        self.labels(&near_off, &near, w, &mut n);
        let t1 = std::time::Instant::now();
        let (walk_off, walk) = walks.to(points);
        w.for_origins((self.n_min as i32 - 1 + self.limit_min) as u8);
        let mut out = Block { minutes: vec![[FAR; D]; og.order.len()], doubt: vec![], counts: n };
        self.minutes(og, &walk_off, &walk, linked, rank, w, &mut out.minutes, &mut out.doubt, &mut n);
        n.labels_s = (t1 - t0).as_secs_f64();
        n.minutes_s = t1.elapsed().as_secs_f64();
        out.counts = n;
        out
    }
}

/// Per point, the travel time of rank `rank` (0: the lowest) over the departure minutes, by halving 0..max. max: not
/// reached. Run (h, n): the arrivals of the n departures at minutes h - 1, h - 2... The others reach nothing.
#[inline(never)]
fn select(runs: &[(u8, u8)], arrivals: &[B], rank: usize, max: u8, out: &mut B) {
    let need = rank as u8 + 1;
    let (mut lo, mut hi) = ([0u8; D], [max; D]); // the answer is in lo..=hi
    for _ in 0..8 - max.leading_zeros() {
        let mut mid = [0u8; D];
        for d in 0..D {
            mid[d] = lo[d] + (hi[d] - lo[d]) / 2;
        }
        // the departures that arrive within mid: those at minute arrival - mid or after
        let mut n = [0u8; D];
        for (&(h, len), a) in runs.iter().zip(arrivals) {
            for d in 0..D {
                n[d] += mid[d].saturating_add(h).saturating_sub(a[d]).min(len);
            }
        }
        for d in 0..D {
            let ok = n[d] >= need;
            hi[d] = if ok { mid[d] } else { hi[d] };
            lo[d] = if ok { lo[d] } else { (mid[d] + 1).min(hi[d]) };
        }
    }
    for d in 0..D {
        out[d] = if lo[d] >= max { FAR } else { lo[d] };
    }
}

/// `table`'s rows `points` turned round: per stop, (point in the block, seconds) under the limit, CSR.
fn by_stop(table: &EgressTable, points: std::ops::Range<usize>, n_stops: usize, speed: i32, limit_s: i32) -> (Vec<u32>, Vec<(u16, u16)>) {
    let each = |f: &mut dyn FnMut(usize, usize, i32)| {
        for (i, d) in points.clone().enumerate() {
            for k in table.offsets[d]..table.offsets[d + 1] {
                let s = table.costs_mm[k] / speed;
                if s < limit_s {
                    f(i, table.stops[k] as usize, s);
                }
            }
        }
    };
    let mut off = vec![0u32; n_stops + 1];
    each(&mut |_, s, _| off[s + 1] += 1);
    (0..n_stops).for_each(|s| off[s + 1] += off[s]);
    let mut at = off.clone();
    let mut out = vec![(0u16, 0u16); off[n_stops] as usize];
    each(&mut |i, s, w| {
        out[at[s] as usize] = (i as u16, w as u16);
        at[s] += 1;
    });
    (off, out)
}

/// Every origin's boardings (`Backward::origins`), in the order they are computed.
pub struct Origins {
    /// The k-th origin computed, i-th minute from the latest: `boards[off[k n + i]..off[k n + i + 1]]`.
    off: Vec<u32>,
    boards: Vec<u32>,
    order: Vec<u32>,
}

impl Origins {
    #[inline]
    fn of(&self, k: usize, i: usize, n_min: usize) -> &[u32] {
        &self.boards[self.off[k * n_min + i] as usize..self.off[k * n_min + i + 1] as usize]
    }
    pub fn len(&self) -> usize {
        self.order.len()
    }
    pub fn is_empty(&self) -> bool {
        self.order.is_empty()
    }
    pub fn n_boardings(&self) -> usize {
        self.boards.len()
    }
}

/// The points each origin reaches on foot (origin_walks.rs), CSR: points ascending, whole minutes.
pub struct Walks<'a> {
    pub off: &'a [i64],
    pub points: &'a [i32],
    pub minutes: &'a [u8],
}

impl Walks<'_> {
    /// Also that every walk is under the trip limit: the propagation keeps a longer one, the pass has no value for it.
    pub fn check(&self, n_origins: usize, p: &Backward) -> Result<(), String> {
        let ok = self.off.len() == n_origins + 1 && self.points.len() == self.minutes.len() && self.off[0] == 0
            && self.off[n_origins] == self.points.len() as i64
            && self.off.windows(2).all(|w| w[0] <= w[1] && self.points[w[0] as usize..w[1] as usize].windows(2).all(|p| p[0] < p[1]));
        if !ok {
            return Err("walks: offsets or points out of order".into());
        }
        if self.minutes.iter().any(|&m| m as i32 >= p.limit_min) {
            return Err("the backward pass does not cover a walk over the trip limit".into());
        }
        Ok(())
    }

    /// Those to `points`, numbered from its start.
    fn to(&self, points: std::ops::Range<usize>) -> (Vec<u32>, Vec<(u16, u8)>) {
        let (mut off, mut out) = (vec![0u32], vec![]);
        for r in self.off.windows(2) {
            let l = &self.points[r[0] as usize..r[1] as usize];
            for q in l.partition_point(|&d| (d as usize) < points.start)..l.partition_point(|&d| (d as usize) < points.end) {
                out.push(((l[q] as usize - points.start) as u16, self.minutes[r[0] as usize + q]));
            }
            off.push(out.len() as u32);
        }
        (off, out)
    }
}

/// One block's result: its minutes origin by origin, and the pairs in doubt (origin, point in the block).
pub struct Block {
    pub minutes: Vec<[u8; D]>,
    pub doubt: Vec<(u32, u16)>,
    pub counts: Counts,
}

/// What a block took: vector minimums (over the timetable, for the origins), labels kept, core seconds of the two parts.
#[derive(Default, Clone, Copy, Debug)]
pub struct Counts {
    pub minimums: u64,
    pub origin_minimums: u64,
    pub labels: u64,
    pub labels_s: f64,
    pub minutes_s: f64,
}

impl Counts {
    pub fn add(&mut self, o: &Counts) {
        self.minimums += o.minimums;
        self.origin_minimums += o.origin_minimums;
        self.labels += o.labels;
        self.labels_s += o.labels_s;
        self.minutes_s += o.minutes_s;
    }
}

/// A thread's vectors, kept from block to block (~200 MB on the region's timetable). Labels go by number: `board`, the
/// first bound, and `board_sure`, the number of the second in `sure` (NO: the same).
pub struct Work {
    trip: Vec<V>,
    /// Per trip, the number of its second bound in `sure` (NO: the same).
    trip_sure: Vec<u32>,
    some: Vec<bool>,
    board: Vec<V>,
    board_sure: Vec<u32>,
    sure: Vec<V>,
    /// Labels of this block (`board` keeps its room).
    kept: usize,
    /// Per hop, the label of boarding there or later at its stop (NO: reaches nothing), then without the overtaken
    /// boardings that end (`may_follow`).
    at: Vec<u32>,
    chain: Vec<u32>,
    /// Per overtaken boarding, its own label.
    overtaken: Vec<V>,
    fresh: V,
    /// `board`, `sure` and `at` as the origins read them.
    bytes: Vec<B>,
    sure_b: Vec<B>,
    of_origins: Vec<u32>,
}

impl Work {
    pub fn new(p: &Backward) -> Work {
        Work { trip: vec![[NONE; D]; p.n_trips], trip_sure: vec![], some: vec![], board: vec![], board_sure: vec![], sure: vec![],
               kept: 0, at: vec![], chain: vec![], overtaken: vec![], fresh: [NONE; D], bytes: vec![], sure_b: vec![], of_origins: vec![] }
    }

    fn clear(&mut self, p: &Backward) {
        fn all<T: Clone>(v: &mut Vec<T>, n: usize, x: T) {
            v.clear();
            v.resize(n, x);
        }
        all(&mut self.trip, p.n_trips, [NONE; D]);
        all(&mut self.trip_sure, p.n_trips, NO);
        all(&mut self.some, p.n_trips, false);
        all(&mut self.at, p.hops.len(), NO);
        all(&mut self.chain, p.hops.len(), NO);
        all(&mut self.overtaken, p.overtaken.len(), [NONE; D]);
        self.board_sure.clear();
        self.sure.clear();
        self.kept = 0;
    }

    /// `fresh` as a label, with its second bound where it differs: its number.
    fn keep(&mut self, sure: Option<V>) -> u32 {
        if self.board.len() == self.kept {
            self.board.push(self.fresh);
        } else {
            self.board[self.kept] = self.fresh;
        }
        self.kept += 1;
        self.board_sure.push(match sure {
            Some(v) if v != self.fresh => {
                self.sure.push(v);
                self.sure.len() as u32 - 1
            }
            _ => NO,
        });
        self.kept as u32 - 1
    }

    fn label(&self, v: u32) -> V {
        if v == NO { [NONE; D] } else { self.board[v as usize] }
    }

    fn sure_label(&self, v: u32) -> V {
        if v == NO || self.board_sure[v as usize] == NO { self.label(v) } else { self.sure[self.board_sure[v as usize] as usize] }
    }

    /// The second bound of trip k, lowered by that of label v, before the first is.
    fn ride_on_sure(&mut self, k: usize, v: u32) {
        if self.trip_sure[k] == NO {
            self.sure.push(self.trip[k]);
            self.trip_sure[k] = self.sure.len() as u32 - 1;
        }
        let l = self.sure_label(v);
        vmin(&mut self.sure[self.trip_sure[k] as usize], &l);
    }

    /// The labels in bytes. `most`: the last minute that counts. A label with none has no number.
    fn for_origins(&mut self, most: u8) {
        let byte = |v: &V| v.map(|l| (l >> LOW_BITS).min(FAR as u16) as u8);
        self.bytes.clear();
        self.bytes.extend(self.board[..self.kept].iter().map(byte));
        self.sure_b.clear();
        self.sure_b.extend(self.sure.iter().map(byte));
        let number: Vec<u32> = (0..self.kept).map(|v| {
            let least = self.bytes[v].iter().fold(FAR, |a, &x| a.min(x));
            if least >= most {
                NO
            } else if self.board_sure[v] != NO && self.sure_b[self.board_sure[v] as usize] != self.bytes[v] {
                v as u32 | TWO
            } else {
                v as u32
            }
        }).collect();
        self.of_origins.clear();
        self.of_origins.extend(self.at.iter().map(|&v| if v == NO { NO } else { number[v as usize] }));
    }

    fn sure_bytes(&self, v: u32) -> &B {
        let s = self.board_sure[v as usize];
        if s == NO { &self.bytes[v as usize] } else { &self.sure_b[s as usize] }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::propagation::{percentile_index, propagate, PropagationParams};
    use crate::raptor::tests::{random_network, Rng};
    use crate::raptor::{Shared, Worker, UNREACHED};

    const H8: i32 = 8 * 3600;

    fn request(minutes: i32, max_rides: usize, limit: i32) -> Request {
        Request { from_time: H8, to_time: H8 + 60 * minutes, max_rides, max_trip_duration_minutes: limit, walk_speed_mm_per_s: 1333,
                  max_walk_time_minutes: 30, board_wait_sec: 10 }
    }

    /// Points with walks from random stops, some with none.
    fn random_egress(rng: &mut Rng, n_stops: usize, n: usize) -> EgressTable {
        let (mut offsets, mut stops, mut costs_mm) = (vec![0], vec![], vec![]);
        for _ in 0..n {
            for _ in 0..rng.next(6) {
                stops.push(rng.next(n_stops as u64) as i32);
                costs_mm.push(rng.next(2_600_000) as i32);
            }
            offsets.push(stops.len());
        }
        EgressTable { offsets, stops, costs_mm }
    }

    /// The search's and the propagation's minutes from an origin, FAR not reached.
    fn searched(t: &Transit, r: &Request, table: &EgressTable, access: &[(i32, i32)], direct: &[i32], percentile: f64) -> Vec<u8> {
        let (s, w): (Vec<i32>, Vec<i32>) = access.iter().copied().unzip();
        let times = Worker::new(t, *r, &s, &w).route();
        let p = PropagationParams { speed_mm_per_s: 1333, egress_limit_s: 1800, max_travel_time_s: r.max_trip_duration_minutes * 60 };
        propagate(table, &times, r.n_minutes(), t.n_stops, direct, p, &[percentile])[0]
            .iter().map(|&m| if m >= UNREACHED { FAR } else { m as u8 }).collect()
    }

    /// Every pair of a random case, compared: (pairs, in doubt, differ and in doubt, reached). Panics on a pair that
    /// differs without a doubt, or later than the search.
    fn compare(rng: &mut Rng, t: &Transit, r: Request, percentile: f64) -> [usize; 4] {
        let p = Backward::new(t, &r, 1800).unwrap();
        let (n_points, n_origins) = (1 + rng.next(600) as usize, 1 + rng.next(6) as usize);
        let table = random_egress(rng, t.n_stops, n_points);
        let (mut access, mut direct): (Vec<Vec<(i32, i32)>>, Vec<Vec<i32>>) = (vec![], vec![]);
        for _ in 0..n_origins {
            // a stop once, under the trip limit: the search asserts that every access stop gets earlier with each minute
            let most = 1800.min(60 * r.max_trip_duration_minutes as u64);
            let mut a: Vec<(i32, i32)> = (0..rng.next(8)).map(|_| (rng.next(t.n_stops as u64) as i32, rng.next(most) as i32)).collect();
            a.sort_unstable();
            a.dedup_by_key(|x| x.0);
            access.push(a);
            direct.push((0..n_points).map(|_| if rng.chance(10) { rng.next(60 * r.max_trip_duration_minutes as u64) as i32 } else { UNREACHED }).collect());
        }
        let mut off = vec![0i64];
        access.iter().for_each(|a| off.push(off.last().unwrap() + a.len() as i64));
        let (s, w): (Vec<i32>, Vec<i32>) = access.iter().flatten().copied().unzip();
        let mut order: Vec<u32> = (0..n_origins as u32).collect();
        order.rotate_left(rng.next(n_origins as u64) as usize);
        let og = p.origins(&off, &s, &w, &order, 1 + rng.next(3) as usize).unwrap();
        let (mut wo, mut wp, mut wm) = (vec![0i64], vec![], vec![]);
        for d in &direct {
            for (i, &x) in d.iter().enumerate().filter(|x| *x.1 != UNREACHED) {
                wp.push(i as i32);
                wm.push((x / 60) as u8);
            }
            wo.push(wp.len() as i64);
        }
        let walks = Walks { off: &wo, points: &wp, minutes: &wm };
        walks.check(n_origins, &p).unwrap();
        let rank = percentile_index(r.n_minutes(), percentile);
        let mut work = Work::new(&p);
        let blocks: Vec<Block> = (0..n_points.div_ceil(D))
            .map(|b| p.block(b, &table, 1333, &og, &walks, &vec![true; n_origins], rank, &mut work)).collect();
        let mut n = [0; 4];
        for o in 0..n_origins {
            let want = searched(t, &r, &table, &access[o], &direct[o], percentile);
            for (d, &e) in want.iter().enumerate() {
                let (b, i) = (&blocks[d / D], d % D);
                let (got, doubt) = (b.minutes[o][i], b.doubt.contains(&(o as u32, i as u16)));
                assert!(got == e || (doubt && got < e), "origin {o} point {d}: pass {got}, search {e}, in doubt: {doubt}");
                n[0] += 1;
                n[1] += doubt as usize;
                n[2] += (got != e) as usize;
                n[3] += (e != FAR) as usize;
            }
        }
        n
    }

    fn sum(a: &mut [usize; 4], b: [usize; 4]) {
        a.iter_mut().zip(b).for_each(|(x, y)| *x += y);
    }

    /// The pass's minutes are the search's or the pair is in doubt, on random networks: overtaking trips, few rides
    /// allowed, stops visited twice, any percentile, limits that cut journeys short.
    #[test]
    fn the_pass_is_the_search_or_says_so_on_random_networks() {
        let mut rng = Rng(0x51_7C_C1_B7_27_22_0A_95);
        let mut n = [0; 4];
        for case in 0..3000 {
            let t = random_network(&mut rng);
            let r = request(1 + rng.next(64) as i32, 1 + rng.next(8) as usize, 20 + rng.next(150) as i32);
            sum(&mut n, compare(&mut rng, &t, r, [50.0, 50.0, 5.0, 95.0][case % 4]));
        }
        println!("pairs {}, in doubt {}, differ {}, reached {}", n[0], n[1], n[2], n[3]);
        assert!(n[3] > n[0] / 20 && n[1] > 1000 && n[2] > 100, "the cases are too easy: {n:?}");
        // random trips overtake far more than real ones: half the pairs reached are in doubt, the others prove something
        assert!(n[3] - n[1] > n[3] / 3, "nearly everything in doubt: {n:?}");
    }

    /// The same with `no_overtaking` set where trips do overtake: the search then takes the first trip listed.
    #[test]
    fn a_wrong_overtaking_flag_is_not_trusted() {
        let mut rng = Rng(0xD1_B5_4A_32_D1_92_ED_03);
        let mut n = [0; 4];
        for _ in 0..1000 {
            let mut t = random_network(&mut rng);
            t.no_overtaking = Shared::new(vec![true; t.running.len()]);
            let r = request(30, 1 + rng.next(8) as usize, 120);
            sum(&mut n, compare(&mut rng, &t, r, 50.0));
        }
        assert!(n[2] > 100, "the flag never mattered: {n:?}");
    }

    /// One pattern per trip of two stops, `hops[k]`: (from, to, leaves, arrives).
    fn single_rides(n_stops: usize, hops: &[(i32, i32, i32, i32)]) -> Transit {
        let n = hops.len();
        let (mut off, mut pats) = (vec![0], vec![]);
        for s in 0..n_stops as i32 {
            pats.extend(hops.iter().enumerate().filter(|h| h.1.0 == s || h.1.1 == s).map(|h| h.0 as u32));
            off.push(pats.len());
        }
        let times = Shared::new(hops.iter().flat_map(|h| [h.2, h.3]).collect::<Vec<i32>>());
        Transit {
            n_stops, pattern_offsets: Shared::new((0..=n).map(|k| 2 * k).collect()),
            pattern_stops: Shared::new(hops.iter().flat_map(|h| [h.0, h.1]).collect()), pickup: Shared::new(vec![true; 2 * n]),
            dropoff: Shared::new(vec![true; 2 * n]), running: vec![true; n], no_overtaking: Shared::new(vec![true; n]),
            n_trips: Shared::new(vec![1; n]), time_offsets: Shared::new((0..n).map(|k| 2 * k).collect()), departures: times.clone(),
            arrivals: times, stop_pattern_offsets: Shared::new(off), stop_patterns: Shared::new(pats),
            street_transfer_offsets: Shared::new(vec![0; n_stops + 1]), street_transfers: Shared::new(vec![]),
            gtfs_transfer_offsets: Shared::new(vec![0; n_stops + 1]), gtfs_transfers: Shared::new(vec![]), transfer_masks: None,
        }
    }

    /// Journeys of 1 to 100 rides, one after the other: the count of rides never runs over into the minutes, so every
    /// point beyond the limit is in doubt or not reached, and none under it is.
    #[test]
    fn a_hundred_rides_stay_in_doubt() {
        let n = 100;
        let hops: Vec<(i32, i32, i32, i32)> = (0..n).map(|k| (k, k + 1, H8 + 60 + 60 * k, H8 + 90 + 60 * k)).collect();
        let t = single_rides(n as usize + 1, &hops);
        let r = request(1, 8, 200);
        let p = Backward::new(&t, &r, 1800).unwrap();
        let table = EgressTable { offsets: (0..=n as usize + 1).collect(), stops: (0..=n).collect(), costs_mm: vec![0; n as usize + 1] };
        let og = p.origins(&[0, 1], &[0], &[0], &[0], 1).unwrap();
        let b = p.block(0, &table, 1333, &og, &Walks { off: &[0, 0], points: &[], minutes: &[] }, &[true], 0, &mut Work::new(&p));
        let want = searched(&t, &r, &table, &[(0, 0)], &vec![UNREACHED; n as usize + 1], 50.0);
        assert_eq!(want.iter().filter(|&&m| m != FAR).count(), 8);
        for d in 1..=n as usize {
            assert_eq!(b.minutes[0][d], d as u8, "point {d}");
            assert_eq!(b.doubt.contains(&(0, d as u16)), d > 8, "point {d}");
        }
    }

    /// Two trips that swap places between the second and the third stop, one that keeps its place.
    #[test]
    fn a_boarding_is_unsafe_only_before_an_overtaking() {
        let mut t = single_rides(4, &[(0, 1, H8, H8)]);
        t.pattern_offsets = Shared::new(vec![0, 4]);
        t.pattern_stops = Shared::new(vec![0, 1, 2, 3]);
        t.pickup = Shared::new(vec![true; 4]);
        t.dropoff = Shared::new(vec![true; 4]);
        t.n_trips = Shared::new(vec![3]);
        let times = Shared::new(vec![0, 100, 400, 500, 50, 150, 300, 450, 900, 1000, 1100, 1200]);
        (t.departures, t.arrivals) = (times.clone(), times);
        t.no_overtaking = Shared::new(vec![false]);
        // the second trip, faster: the search boards the first, which leaves before it, at the first two stops
        assert_eq!(unsafe_boardings(&t, 0), vec![vec![false; 4], vec![true, true, false, false], vec![false; 4]]);
        t.no_overtaking = Shared::new(vec![true]);
        assert!(unsafe_boardings(&t, 0).iter().flatten().all(|&x| x));
    }

    #[test]
    fn what_the_argument_does_not_hold_for_is_refused() {
        let good = single_rides(2, &[(0, 1, H8 + 600, H8 + 900)]);
        let r = request(60, 8, 120);
        assert!(Backward::new(&good, &r, 1800).is_ok());
        let no = |t: &Transit, r: Request, limit: i32, what: &str| match Backward::new(t, &r, limit) {
            Ok(_) => panic!("accepted: {what}"),
            Err(e) => assert!(e.contains(what), "{e}"),
        };
        no(&good, Request { to_time: r.from_time, ..r }, 1800, "window");
        no(&good, Request { to_time: r.from_time + 65 * 60, ..r }, 1800, "window");
        no(&good, Request { to_time: r.from_time + 90, ..r }, 1800, "window");
        no(&good, Request { max_trip_duration_minutes: 197, ..r }, 1800, "trip limit");
        assert!(Backward::new(&good, &Request { max_trip_duration_minutes: 196, ..r }, 1800).is_ok());
        no(&good, Request { max_rides: 31, ..r }, 1800, "rides");
        no(&good, Request { max_rides: 0, ..r }, 1800, "rides");
        no(&good, Request { board_wait_sec: -1, ..r }, 1800, "negative wait");
        no(&good, r, 70_000, "egress limit");
        no(&single_rides(2, &[(0, 1, H8 + 900, H8 + 600)]), r, 1800, "back in time");
        // leaves the second stop before the first, though it arrives there after
        let mut t = good.clone();
        t.departures = Shared::new(vec![H8 + 600, H8 + 500]);
        no(&t, r, 1800, "back in time");
        let mut t = good.clone();
        t.gtfs_transfer_offsets = Shared::new(vec![0, 2, 2]);
        t.gtfs_transfers = Shared::new(vec![1, -5]);
        no(&t, r, 1800, "transfer");
        let mut t = good.clone();
        t.transfer_masks = Some(crate::raptor::TransferMasks { street: Shared::new(vec![]), gtfs: Shared::new(vec![]), member: 0 });
        no(&t, r, 1800, "master network");
        let p = Backward::new(&good, &r, 1800).unwrap();
        assert!(p.origins(&[0, 1], &[0], &[-1], &[0], 1).is_err());
        assert!(Walks { off: &[0, 1], points: &[0], minutes: &[119] }.check(1, &p).is_ok());
        assert!(Walks { off: &[0, 1], points: &[0], minutes: &[120] }.check(1, &p).unwrap_err().contains("walk over the trip limit"));
        assert!(p.origins(&[0, 1], &[2], &[0], &[0], 1).is_err());
        assert!(p.origins(&[0, 1, 1], &[0], &[0], &[0, 0], 1).is_err());
    }
}
