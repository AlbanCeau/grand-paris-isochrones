//! Trips made entirely on foot (ticket #88). Every walk to, from and between stops is limited to 30 minutes, as R5 has
//! it. A trip on foot all the way has no other limit than any trip's, 120 minutes. This is a last step on finished
//! minutes: the search, the propagation and the backward pass don't know of it.
//!
//! **Why it can come last.** The walk takes the same time at every departure. So the median over the departures of "the
//! faster of transit and the walk" is the faster of the median and the walk, in seconds, and in whole minutes too.
//!
//! **What is skipped** (the user's rule: "if the fastest transit trip is slower than the walking speed in a straight line,
//! check walking"). A walk is never faster than the straight line at walking speed. So:
//!
//! - only the points whose minutes are over their straight line's are looked at (`Places::to_check`), and over the limit
//!   of the walks around transit: the minutes given count any walk under it already;
//! - the walk goes through a corner only when a straight line from there still arrives in time at one of them (`Late`).
//!
//! The minutes are those of a walk searched to 120 minutes for every point (the tests here, tests/test_on_foot.py, and
//! matrix_pass.py on a few origins of every matrix).

use std::collections::HashMap;
use std::hash::{BuildHasherDefault, Hasher};

use crate::propagation::{direct_time_ends, OriginSplit};
use crate::query::{walk_seeds, Streets, LINK_RADIUS_M};
use crate::raptor::UNREACHED;
use crate::streets::{before, WalkGraph};

/// Metres of a degree of latitude, and of a degree of longitude at the equator.
const DEGREE_M: f64 = 111_195.0;
/// How much shorter than our straight line a street may be: R5 measures its streets by another formula (0.18% shorter at
/// most in Île-de-France's networks), and a degree of longitude is taken at the origin's latitude (0.09% at 10 km).
const SHORTER: f64 = 0.01;
/// Seconds the walk's roundings can take off it: each of its three parts off the search is rounded down, and a length to
/// the metre below. A step of the search is rounded up.
const ROUNDED_S: f64 = 6.0;

/// The points walked to (cells): how each is linked to the streets, and where it is.
pub struct Places {
    /// edge, vertex0, vertex1, distance0, distance1, distance to the edge. None: these are the grid's points, all of them
    /// in its order, linked as the network has them (`Streets::link`: the browser, where links come with the streets)
    link: Option<Vec<[i32; 6]>>,
    /// `flat`
    north: Vec<f32>,
    east: Vec<f32>,
}

/// The middle of Paris: latitude, longitude.
const MIDDLE: (f64, f64) = (48.86, 2.34);

/// Degrees of latitude and longitude from the middle of Paris, in metres at the equator.
fn flat(lat: f64, lon: f64) -> (f32, f32) {
    (((lat - MIDDLE.0) * DEGREE_M) as f32, ((lon - MIDDLE.1) * DEGREE_M) as f32)
}

/// `flat`'s place, in ten-millionths of a degree.
fn place(north: f32, east: f32) -> (i32, i32) {
    (((north as f64 / DEGREE_M + MIDDLE.0) * 1e7) as i32, ((east as f64 / DEGREE_M + MIDDLE.1) * 1e7) as i32)
}

impl Places {
    /// Points linked to the streets as `link`, each at its (`lat`, `lon`).
    pub fn new(link: Option<Vec<[i32; 6]>>, lat: &[f64], lon: &[f64]) -> Result<Places, String> {
        if lat.len() != lon.len() || link.as_ref().is_some_and(|l| l.len() != lat.len()) {
            return Err("places: one link, one latitude and one longitude per point".into());
        }
        let (north, east) = lat.iter().zip(lon).map(|(&la, &lo)| flat(la, lo)).unzip();
        Ok(Places { link, north, east })
    }

    /// Point `i` alone, linked as `link`.
    pub fn only(&self, i: usize, link: [i32; 6]) -> Places {
        Places { link: Some(vec![link]), north: vec![self.north[i]], east: vec![self.east[i]] }
    }

    pub fn len(&self) -> usize {
        self.north.len()
    }

    pub fn is_empty(&self) -> bool {
        self.north.is_empty()
    }

    /// The points that a walk from `at` could reach in fewer minutes than `minutes` (over `max`: `max`), into `out`: those
    /// nearer than what those minutes cover in a straight line. Not those of `counted` minutes or fewer: a walk of fewer
    /// than `counted` is in `minutes` already.
    fn to_check(&self, at: (f64, f64), minutes: &[u8], (counted, max): (u8, u8), speed: f64, out: &mut Vec<u32>) {
        const BLOCK: usize = 256;
        let ((n0, e0), shrink) = (flat(at.0, at.1), at.0.to_radians().cos() as f32);
        let (per_minute, more) = ((60.0 * speed * (1.0 + SHORTER)) as f32, (ROUNDED_S * speed * (1.0 + SHORTER)) as f32);
        let near = |i: usize| {
            let (dy, dx) = (self.north[i] - n0, (self.east[i] - e0) * shrink);
            let r = minutes[i].min(max) as f32 * per_minute + more;
            (minutes[i] > counted) & (dy * dy + dx * dx < r * r)
        };
        out.clear();
        for a in (0..minutes.len()).step_by(BLOCK) {
            let block = a..(a + BLOCK).min(minutes.len());
            if block.clone().fold(false, |any, i| any | near(i)) { // no early exit: the compiler makes it eight at a time
                out.extend(block.filter(|&i| near(i)).map(|i| i as u32));
            }
        }
    }
}

/// How late a walk may still be of use, by squares of the ground: from any place of one, at that second or later, no
/// straight line arrives at a point to check in fewer minutes than it has.
#[derive(Default)]
struct Late {
    /// of the first square's south-west corner (`flat`, a longitude's metres at the origin's latitude)
    south: f32,
    west: f32,
    shrink: f32,
    columns: usize,
    rows: usize,
    seconds: Vec<f32>,
    /// the longest of the minutes, in seconds: no walk of use beyond
    last: i32,
}

impl Late {
    /// A square's side, in metres.
    const SIDE: f32 = 250.0;

    /// For the points `check` of `to`, their `minutes` (over `max`: `max`), and a walk from `at`.
    fn fill(&mut self, to: &Places, check: &[u32], minutes: &[u8], max: u8, at: (f64, f64), speed: f64) {
        let per_metre = (1.0 / (speed * (1.0 + SHORTER))) as f32;
        self.shrink = at.0.to_radians().cos() as f32;
        let place = |i: u32| (to.north[i as usize], to.east[i as usize] * self.shrink);
        let o = flat(at.0, at.1);
        let o = (o.0, o.1 * self.shrink);
        let (lo, hi) = check.iter().map(|&i| place(i)).fold((o, o), |(lo, hi), p| {
            ((lo.0.min(p.0), lo.1.min(p.1)), (hi.0.max(p.0), hi.1.max(p.1)))
        });
        (self.south, self.west) = lo;
        let squares = |a: f32, b: f32| ((b - a) / Self::SIDE) as usize + 1;
        (self.rows, self.columns) = (squares(lo.0, hi.0), squares(lo.1, hi.1));
        self.last = check.iter().map(|&i| minutes[i as usize].min(max) as i32 * 60).max().unwrap_or(0);
        self.seconds.clear();
        self.seconds.resize(self.rows * self.columns, f32::NEG_INFINITY);
        for &i in check {
            let ((y, x), k) = (place(i), self.square(to.north[i as usize], to.east[i as usize]));
            let centre = |c: usize| (c as f32 + 0.5) * Self::SIDE;
            let (dy, dx) = (y - lo.0 - centre(k / self.columns), x - lo.1 - centre(k % self.columns));
            let s = minutes[i as usize].min(max) as f32 * 60.0 + ROUNDED_S as f32 + (dy * dy + dx * dx).sqrt() * per_metre;
            self.seconds[k] = self.seconds[k].max(s);
        }
        // from a square's centre to another's, by steps to the 8 squares around: 1.0824 times the straight line at most
        let step = Self::SIDE * per_metre / 1.0824;
        let (h, w) = (self.rows as isize, self.columns as isize);
        let mut spread = |r: isize, c: isize, from: [(isize, isize, f32); 4]| {
            let mut best = self.seconds[(r * w + c) as usize];
            for (dr, dc, cost) in from {
                let (a, b) = (r + dr, c + dc);
                if a >= 0 && a < h && b >= 0 && b < w {
                    best = best.max(self.seconds[(a * w + b) as usize] - cost);
                }
            }
            self.seconds[(r * w + c) as usize] = best;
        };
        let across = step * std::f32::consts::SQRT_2;
        for r in 0..h {
            (0..w).for_each(|c| spread(r, c, [(0, -1, step), (-1, -1, across), (-1, 0, step), (-1, 1, across)]));
        }
        for r in (0..h).rev() {
            (0..w).rev().for_each(|c| spread(r, c, [(0, 1, step), (1, 1, across), (1, 0, step), (1, -1, across)]));
        }
        // a corner is anywhere in its square
        let half = Self::SIDE * std::f32::consts::FRAC_1_SQRT_2 * per_metre;
        self.seconds.iter_mut().for_each(|s| *s += half);
    }

    /// The square of a place (`flat`). Outside them all: the nearest, no further from any point to check.
    #[inline]
    fn square(&self, north: f32, east: f32) -> usize {
        let at = |x: f32, n: usize| ((x / Self::SIDE) as usize).min(n - 1); // under 0: 0
        at(north - self.south, self.rows) * self.columns + at(east * self.shrink - self.west, self.columns)
    }

    #[inline]
    fn useful(&self, (north, east): (f32, f32), t: i32) -> bool {
        (t as f32) < self.seconds[self.square(north, east)]
    }

    /// Where a walk that has come to `from` (each a place and its second) is likely to go on: the centres of the squares it
    /// would still be of use to reach, streets being `DETOUR` times the straight line. A guess, to load streets at once: the
    /// walk itself says what it needs.
    fn ahead(&self, from: &[((f32, f32), i32)], speed: f32) -> Vec<(i32, i32)> {
        let seeds: Vec<(u32, i32)> = from.iter().map(|&((n, e), t)| (self.square(n, e) as u32, t)).collect();
        let step = Self::SIDE * Self::DETOUR / speed / 1.04; // by steps to the 8 squares around, 4% over the straight line on average
        let (ground, mut found, mut queue) = (Squares { late: self, straight: step as i32, across: (step * std::f32::consts::SQRT_2) as i32 },
                                              Reached::default(), Queue::default());
        walk(&ground, &seeds, self.last, &mut found, &mut queue, |k, t| (t as f32) < self.seconds[k as usize]);
        let centre = |k: u32| {
            let (r, c) = (k as usize / self.columns, k as usize % self.columns);
            let north = self.south + (r as f32 + 0.5) * Self::SIDE;
            place(north, (self.west + (c as f32 + 0.5) * Self::SIDE) / self.shrink)
        };
        found.keys().map(|&k| centre(k)).collect()
    }

    const DETOUR: f32 = 1.3;
}

/// `Late`'s squares as a ground to walk on (`Late::ahead`): seconds from one to the next, straight or across.
struct Squares<'a> {
    late: &'a Late,
    straight: i32,
    across: i32,
}

impl Ways for Squares<'_> {
    fn from(&self, k: u32) -> impl Iterator<Item = (u32, i32)> {
        let (h, w) = (self.late.rows as i32, self.late.columns as i32);
        let (r, c) = (k as i32 / w, k as i32 % w);
        (0..9).filter(|&d| d != 4).map(move |d| (d / 3 - 1, d % 3 - 1))
            .filter(move |(dr, dc)| (0..h).contains(&(r + dr)) && (0..w).contains(&(c + dc)))
            .map(move |(dr, dc)| (((r + dr) * w + c + dc) as u32, if dr * dc == 0 { self.straight } else { self.across }))
    }
}

/// The walk graph made for many searches (whole matrices): each street in whole seconds at one speed, the corners
/// numbered along a Z-order curve (near on the ground, near in memory). The times are `walk_vertices`'.
pub struct Pavement {
    /// per street vertex its corner; u32::MAX: a stop's own vertex
    corner: Vec<u32>,
    /// CSR by corner: (to, seconds)
    off: Vec<u32>,
    to: Vec<(u32, u32)>,
    /// per corner (`flat`)
    place: Vec<(f32, f32)>,
}

const NONE: u32 = u32::MAX;

fn degrees((lat, lon): (i32, i32)) -> (f64, f64) {
    (lat as f64 / 1e7, lon as f64 / 1e7)
}

impl Pavement {
    /// `g` at `speed` (m/s), its vertices at `at` (snap.rs, ten-millionths of a degree). The stops' own vertices are left out: a link leads there and
    /// two in a row are not walked, so nothing goes through one. Err when a street does leave from one.
    pub fn new(g: &WalkGraph, speed: f32, at: impl Fn(usize) -> (i32, i32)) -> Result<Pavement, String> {
        let n = g.n_vertices();
        let streets = |v: usize| {
            let (a, z) = g.out_range(v);
            (a..z).filter(|&k| g.allows(k)).map(|k| g.out_edge(k)).filter(|e| e.0 & 1 == 0)
        };
        let (mut on_street, mut stop) = (vec![false; n], vec![false; n]);
        for v in 0..n {
            for (to, _) in streets(v) {
                on_street[v] = true;
                on_street[to as usize >> 1] = true;
            }
        }
        for v in 0..n {
            let (a, z) = g.out_range(v);
            for to in (a..z).filter(|&k| g.allows(k)).map(|k| g.out_edge(k).0).filter(|to| to & 1 == 1).map(|to| to as usize >> 1) {
                if on_street[v] && on_street[to] {
                    return Err(format!("a link leads from the street vertex {v} to another, {to}")); // a way through
                }
                stop[v] |= on_street[to];
                stop[to] |= on_street[v] && !on_street[to];
            }
        }
        // a corner on no street stays one: an origin and a point can share it, on streets closed to these walks
        let used: Vec<u32> = (0..n as u32).filter(|&v| on_street[v as usize] || !stop[v as usize]).collect();
        let (lat0, lon0) = used.iter().map(|&v| at(v as usize)).fold((i32::MAX, i32::MAX), |m, p| (m.0.min(p.0), m.1.min(p.1)));
        let spread = |x: i32| {
            let mut x = (x as u32 >> 8) as u64 & 0xFFFF; // 256 ten-millionths of a degree: about 3 m
            for (by, mask) in [(8, 0x00FF_00FF), (4, 0x0F0F_0F0F), (2, 0x3333_3333), (1, 0x5555_5555)] {
                x = (x | x << by) & mask;
            }
            x
        };
        let mut order = used;
        order.sort_by_cached_key(|&v| {
            let (lat, lon) = at(v as usize);
            spread(lat.wrapping_sub(lat0)) << 1 | spread(lon.wrapping_sub(lon0))
        });
        let mut corner = vec![NONE; n];
        order.iter().enumerate().for_each(|(c, &v)| corner[v as usize] = c as u32);
        let (mut off, mut to) = (vec![0u32], vec![]);
        for &v in &order {
            to.extend(streets(v as usize).map(|(t, mm)| {
                (corner[t as usize >> 1], seconds(mm, speed) as u32)
            }));
            off.push(to.len() as u32);
        }
        let place = order.iter().map(|&v| degrees(at(v as usize))).map(|(la, lo)| flat(la, lo)).collect();
        Ok(Pavement { corner, off, to, place })
    }

    /// `Places` with the ends of their streets as corners. Err when one ends at a stop's own vertex.
    pub fn places(&self, mut to: Places) -> Result<Places, String> {
        for end in to.link.as_mut().ok_or("places without their links")?.iter_mut().filter(|l| l[0] >= 0).flat_map(|l| &mut l[1..3]) {
            *end = Some(self.corner[*end as usize]).filter(|&c| c != NONE).ok_or("a point's street ends at a stop's own vertex")? as i32;
        }
        Ok(to)
    }
}

/// Where a search walks: from a node (a corner, or a search state of the streets), the nodes a street leads to and the seconds.
trait Ways {
    fn from(&self, node: u32) -> impl Iterator<Item = (u32, i32)>;
}

impl Ways for Pavement {
    #[inline]
    fn from(&self, c: u32) -> impl Iterator<Item = (u32, i32)> {
        self.to[self.off[c as usize] as usize..self.off[c as usize + 1] as usize].iter().map(|&(to, secs)| (to, secs as i32))
    }
}

/// The streets as they are, for one walk (the browser: they come by blocks). A node is a vertex and whether a link led there
/// (streets.rs, `walk_search`: two links in a row are not walked).
struct Bare<'a>(&'a WalkGraph, f32);

impl Ways for Bare<'_> {
    #[inline]
    fn from(&self, state: u32) -> impl Iterator<Item = (u32, i32)> {
        let (a, z) = self.0.out_range(state as usize >> 1);
        (a..z).filter(|&k| self.0.allows(k)).map(|k| self.0.out_edge(k)).filter(move |(next, _)| state & next & 1 == 0)
            .map(|(next, mm)| (next, seconds(mm, self.1)))
    }
}

/// A street's whole seconds, rounded up, one at least (streets.rs, `walk_search`).
#[inline]
fn seconds(mm: i32, speed: f32) -> i32 {
    (((mm as f64 / 1000.0) / speed as f64).ceil() as i32).max(1)
}

/// The best seconds found so far, by node.
trait Times {
    fn at(&self, node: u32) -> i32;
    fn set(&mut self, node: u32, t: i32);
}

impl Times for Vec<i32> {
    #[inline]
    fn at(&self, node: u32) -> i32 {
        self[node as usize]
    }
    #[inline]
    fn set(&mut self, node: u32, t: i32) {
        self[node as usize] = t;
    }
}

/// The nodes reached only: no array over the region's vertices (14 MB, on a tablet of 2 GB).
type Reached = HashMap<u32, i32, BuildHasherDefault<Spread>>;

impl Times for Reached {
    #[inline]
    fn at(&self, node: u32) -> i32 {
        self.get(&node).copied().unwrap_or(UNREACHED)
    }
    #[inline]
    fn set(&mut self, node: u32, t: i32) {
        self.insert(node, t);
    }
}

/// A hash for node numbers: one multiplication.
#[derive(Default)]
pub(crate) struct Spread(u64);

impl Hasher for Spread {
    fn finish(&self) -> u64 {
        self.0
    }
    fn write(&mut self, bytes: &[u8]) {
        bytes.iter().for_each(|&b| self.write_u32(b as u32));
    }
    #[inline]
    fn write_u32(&mut self, n: u32) {
        self.write_u64(n as u64);
    }
    #[inline]
    fn write_u64(&mut self, n: u64) {
        let x = (self.0 ^ n).wrapping_mul(0x9E37_79B9_7F4A_7C15);
        self.0 = x ^ x >> 32; // the map reads both ends of it
    }
}

/// The times streets.rs' `walk_search` gives from `seeds`, under `limit_s`: into `best`, the nodes reached into `queue` (one
/// more than once). `useful(node, seconds)`.
fn walk(ground: &impl Ways, seeds: &[(u32, i32)], limit_s: i32, best: &mut impl Times, queue: &mut Queue, useful: impl Fn(u32, i32) -> bool) {
    queue.first.clear();
    queue.first.resize(limit_s.max(0) as usize, NONE);
    queue.rows.clear();
    let push = |n: u32, t: i32, q: &mut Queue| {
        // a seed over the limit is kept, and goes nowhere
        let next = q.first.get_mut(t as usize).map_or(NONE, |f| std::mem::replace(f, q.rows.len() as u32));
        q.rows.push((n, next));
    };
    for &(n, t) in seeds {
        if t < best.at(n) {
            best.set(n, t);
            push(n, t, queue);
        }
    }
    // a bucket a second: every street takes one at least, so a bucket is complete when its turn comes
    for t in 0..limit_s {
        let mut k = queue.first[t as usize];
        while k != NONE {
            let (n, next) = queue.rows[k as usize];
            k = next;
            if best.at(n) != t {
                continue; // reached sooner since
            }
            for (to, secs) in ground.from(n) {
                let at = t + secs;
                if at < limit_s && at < best.at(to) && useful(to, at) {
                    best.set(to, at);
                    push(to, at, queue);
                }
            }
        }
    }
}

/// Corners by the second they are reached at: the first row of each second, and per row a corner and the next row.
#[derive(Default)]
struct Queue {
    first: Vec<u32>,
    rows: Vec<(u32, u32)>,
}

/// A thread's arrays, kept from one origin to the next.
#[derive(Default)]
pub struct Scratch {
    /// per corner: UNREACHED between two searches
    best: Vec<i32>,
    reached: Reached,
    queue: Queue,
    check: Vec<u32>,
    late: Late,
}

/// The points of `to` reached sooner on foot than in `minutes` (255: not reached) from `at` (lat, lon): each with the walk's
/// seconds, under the trip's limit. `minutes` count the walks under the limit around transit already (`Settings`,
/// max_walk_min). None when the origin can't be linked to the streets: it reaches nothing.
/// `pavement`: `st`'s streets made for many searches, and `to` its `places`. Without: `loaded(place)` says whether all the
/// streets from there are in `st` (a place in ten-millionths of a degree). Err: where the walk came and they aren't, and
/// where it is likely to go next. `now`: no walk when a point to look for is where the streets aren't, Err those points.
#[allow(clippy::type_complexity)]
pub fn faster_on_foot(st: &Streets, pavement: Option<&Pavement>, to: &Places, at: (f64, f64), minutes: &[u8], w: &mut Scratch,
                      now: bool, loaded: impl Fn((i32, i32)) -> bool) -> Result<Option<Vec<(u32, i32)>>, Vec<(i32, i32)>> {
    let s = st.settings;
    let [counted, max] = [s.max_walk_min, s.max_trip_min].map(|m| m.clamp(0, 254) as u8);
    let Some(sp) = st.snapper.find_split_member(at.0, at.1, LINK_RADIUS_M, st.member) else { return Ok(None) };
    let speed = s.walk_speed_mode;
    to.to_check(at, minutes, (counted, max), speed as f64, &mut w.check);
    if w.check.is_empty() {
        return Ok(Some(vec![]));
    }
    if now {
        let beyond: Vec<_> = w.check.iter().map(|&i| place(to.north[i as usize], to.east[i as usize])).filter(|&p| !loaded(p)).collect();
        if !beyond.is_empty() {
            return Err(beyond);
        }
    }
    w.late.fill(to, &w.check, minutes, max, at, speed as f64);
    let (seeds, late, limit_s) = (walk_seeds(s, &sp), &w.late, w.late.last);
    let origin = OriginSplit { edge: sp.edge, distance0_mm: sp.distance0_mm, distance_to_edge_mm: sp.distance_to_edge_mm };
    let sooner = |time: &dyn Fn(i32) -> i32| -> Vec<(u32, i32)> {
        w.check.iter().filter_map(|&i| {
            let l = to.link.as_ref().map_or_else(|| st.link(i as usize), |l| l[i as usize]);
            let t = direct_time_ends(&l, time, s.walk_mm, s.off_mm, Some(origin)).0;
            (t < minutes[i as usize].min(max) as i32 * 60).then_some((i, t))
        }).collect()
    };
    if let Some(p) = pavement {
        w.best.resize(p.place.len(), UNREACHED);
        let seeds = seeds.map(|(v, t)| (p.corner[v as usize], t));
        assert!(seeds.iter().all(|s| s.0 != NONE), "the origin's street ends at a stop's own vertex"); // snap.rs links to no such street
        walk(p, &seeds, limit_s, &mut w.best, &mut w.queue, |c, t| late.useful(p.place[c as usize], t));
        let best = &w.best;
        let out = sooner(&|c| best[c as usize]);
        w.queue.rows.drain(..).for_each(|(c, _)| w.best[c as usize] = UNREACHED);
        return Ok(Some(out));
    }
    w.reached.clear();
    walk(&Bare(st.walk, speed), &seeds.map(|(v, t)| ((v as u32) << 1, t)), limit_s, &mut w.reached, &mut w.queue, |state, t| {
        let (la, lo) = degrees(st.snapper.vertex(state as usize >> 1));
        late.useful(flat(la, lo), t)
    });
    let edge: Vec<((i32, i32), i32)> = w.reached.iter().map(|(&state, &t)| (st.snapper.vertex(state as usize >> 1), t))
        .filter(|&(at, _)| !loaded(at)).collect();
    if !edge.is_empty() {
        let from: Vec<_> = edge.iter().map(|&(at, t)| { let (la, lo) = degrees(at); (flat(la, lo), t) }).collect();
        return Err(edge.iter().map(|x| x.0).chain(late.ahead(&from, speed)).collect());
    }
    let reached = &w.reached;
    Ok(Some(sooner(&|v| reached.at((v as u32) << 1).min(reached.at((v as u32) << 1 | 1)))))
}

/// `faster_on_foot` from `at` to the one place of `to`, any walk under the trip's limit, with the way it went (the trip
/// detail): the seconds, and the street vertices walked, from an end of the origin's street to an end of the place's (none:
/// both on the same street). None: no such walk. Read from what that search reached; of several ways as long, `before`'s.
#[allow(clippy::type_complexity)]
pub fn way(st: &Streets, to: &Places, at: (f64, f64), w: &mut Scratch, loaded: impl Fn((i32, i32)) -> bool)
           -> Result<Option<(i32, Vec<u32>)>, Vec<(i32, i32)>> {
    assert!(to.len() == 1 && to.link.is_some(), "one place, with its link");
    let found = faster_on_foot(st, None, to, at, &[u8::MAX], w, false, loaded)?;
    let Some(&(_, secs)) = found.as_deref().and_then(<[_]>::first) else { return Ok(None) };
    let s = st.settings;
    let sp = st.snapper.find_split_member(at.0, at.1, LINK_RADIUS_M, st.member).expect("walked from");
    let origin = OriginSplit { edge: sp.edge, distance0_mm: sp.distance0_mm, distance_to_edge_mm: sp.distance_to_edge_mm };
    let (reached, link) = (&w.reached, to.link.as_ref().unwrap()[0]);
    let time = |v: i32| reached.at((v as u32) << 1).min(reached.at((v as u32) << 1 | 1));
    let (_, end) = direct_time_ends(&link, time, s.walk_mm, s.off_mm, Some(origin));
    if end < 0 {
        return Ok(Some((secs, vec![])));
    }
    let (ground, place) = (Bare(st.walk, s.walk_speed_mode), |v: u32| st.snapper.vertex(v as usize));
    let starts = walk_seeds(s, &sp).map(|(v, t)| ((v as u32) << 1, t));
    let mut from: HashMap<u32, u32, BuildHasherDefault<Spread>> = HashMap::default();
    for (&state, &t) in reached {
        for (next, more) in ground.from(state) {
            if reached.at(next) == t + more && from.get(&next).is_none_or(|&known| before(state, known, &place)) {
                from.insert(next, state);
            }
        }
    }
    let mut state = (end as u32) << 1;
    state |= (reached.at(state | 1) < reached.at(state)) as u32;
    let mut path = vec![state >> 1];
    while !starts.contains(&(state, reached.at(state))) {
        state = from[&state];
        path.push(state >> 1);
    }
    path.reverse();
    Ok(Some((secs, path)))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::query::tests::{settings, town};
    use crate::query::{access_from_walk, origin_walk};
    use crate::raptor::tests::Rng;
    use crate::streets::{walk_times, ALLOWS_PEDESTRIAN, LINK};

    /// The step gives the lower of the minutes and of a walk searched to the trip's limit for every point, whatever the
    /// minutes were: with the pavement and without, and the arrays left clean between origins.
    #[test]
    fn the_shortcut_is_the_whole_walk() {
        let mut rng = Rng(0x0F00_7A11_7E3A_0001);
        let (mut lowered, mut kept, mut far, mut cut) = (0usize, 0usize, 0usize, 0usize);
        for case in 0..80 {
            let (mut town, at) = town(&mut rng);
            // the town is 1.5 km wide: slow walks for long times
            let max = 5 + rng.next(120) as i32;
            town.s = settings(0.15 + rng.next(12) as f32 / 10.0, 1 + rng.next(30) as i32, max, 4, 60);
            (0..town.grid.edge.len()).filter(|_| rng.chance(10)).for_each(|k| town.grid.edge[k] = -1);
            let st = Streets { settings: &town.s, snapper: &town.snapper, member: None, walk: &town.walk, stop_vertex: &town.stop_vertex,
                               stop: &town.stop, grid: &town.grid, shared_grid: None, entrances: None };
            let links = |points: &[usize]| Some(points.iter().map(|&p| st.link(p)).collect());
            let whole = settings(town.s.walk_speed_mode, max, max, 4, 60);
            let points: Vec<usize> = (0..at.len()).rev().filter(|_| rng.chance(80)).collect();
            let (lat, lon): (Vec<f64>, Vec<f64>) = points.iter().map(|&p| at[p]).unzip();
            let places = || Places::new(links(&points), &lat, &lon).unwrap();
            let pavement = Pavement::new(&town.walk, town.s.walk_speed_mode, |v| town.snapper.vertex(v)).unwrap();
            let (plain, paved) = (places(), pavement.places(places()).unwrap());
            // the browser's: the grid's points, all of them, linked as the network has them
            let (all_lat, all_lon): (Vec<f64>, Vec<f64>) = at.iter().copied().unzip();
            let grid = Places::new(None, &all_lat, &all_lon).unwrap();
            let (mut w, mut wp) = (Scratch::default(), Scratch::default());
            for _ in 0..40 {
                let (la, lo) = at[rng.next(at.len() as u64) as usize];
                let from = (la, if rng.chance(5) { lo + 1.0 } else { lo });
                let top = 1 + rng.next(max as u64 + 10);
                // minutes as the map has them: the walks under the limit around transit are counted
                let short = origin_walk(&st, from.0, from.1).map(|w| access_from_walk(&st, w).direct);
                let minutes: Vec<u8> = points.iter().map(|&p| {
                    let t = if rng.chance(20) { 255 } else { rng.next(top) as u8 };
                    let d = short.as_ref().map_or(UNREACHED, |d| d[p]);
                    if d < max * 60 { t.min((d / 60) as u8) } else { t }
                }).collect();
                let got = faster_on_foot(&st, None, &plain, from, &minutes, &mut w, false, |_| true).unwrap();
                let paved = faster_on_foot(&st, Some(&pavement), &paved, from, &minutes, &mut wp, false, |_| true).unwrap();
                assert_eq!(got, paved, "case {case}: the pavement");
                let mut whole_grid = vec![0; at.len()];
                points.iter().zip(&minutes).for_each(|(&p, &m)| whole_grid[p] = m);
                let mut on_grid = faster_on_foot(&st, None, &grid, from, &whole_grid, &mut w, false, |_| true).unwrap();
                if let Some(g) = &mut on_grid {
                    g.iter_mut().for_each(|x| x.0 = points.iter().position(|&p| p == x.0 as usize).unwrap() as u32);
                    g.sort_unstable();
                }
                assert_eq!(got, on_grid, "case {case}: the grid's own links");
                let Some(walk) = origin_walk(&Streets { settings: &whole, ..st }, from.0, from.1) else {
                    assert!(got.is_none(), "case {case}");
                    far += 1;
                    continue;
                };
                let direct = access_from_walk(&Streets { settings: &whole, ..st }, walk).direct;
                let want: Vec<(u32, i32)> = points.iter().enumerate().filter_map(|(i, &p)| {
                    cut += (direct[p] != UNREACHED && direct[p] >= max * 60) as usize;
                    (direct[p] < max * 60 && direct[p] / 60 < minutes[i] as i32).then_some((i as u32, direct[p]))
                }).collect();
                lowered += want.len();
                kept += points.len() - want.len();
                assert_eq!(got.unwrap(), want, "case {case} from {from:?}");
            }
        }
        assert!(lowered > 20_000 && kept > 20_000 && far > 50 && cut > 20, "lowered {lowered}, kept {kept}, far {far}, cut {cut}");
    }

    /// The pavement's times are `walk_times`' at every street corner: streets of any length, some doubled or one way, stops
    /// at the end of a link. A link between two streets is refused.
    #[test]
    fn the_pavement_is_the_walk_graph() {
        let mut rng = Rng(0x0F00_7A11_7E3A_0002);
        let mut reached = 0;
        for case in 0..300 {
            let (streets, stops) = (2 + rng.next(60) as usize, rng.next(12) as usize);
            let n = streets + stops;
            let (mut from, mut to, mut len, mut flags) = (vec![], vec![], vec![], vec![]);
            for _ in 0..2 * streets {
                from.push(rng.next(streets as u64) as i32);
                to.push(rng.next(streets as u64) as i32);
                len.push(rng.next(400_000) as i32);
                let way = |yes: bool| if yes { ALLOWS_PEDESTRIAN } else { 0 };
                flags.extend([way(!rng.chance(5)), way(!rng.chance(5))]);
            }
            let open: Vec<i32> = (0..2 * streets).filter(|e| flags[2 * e] != 0).map(|e| from[e]).collect();
            for s in streets..n {
                from.push(s as i32);
                to.push(open[rng.next(open.len() as u64) as usize]);
                len.push(rng.next(50_000) as i32);
                flags.extend([ALLOWS_PEDESTRIAN | LINK; 2]);
            }
            let g = WalkGraph::new(&from, &to, &len, &flags, n).unwrap();
            let at: Vec<(i32, i32)> = (0..n).map(|_| (488_000_000 + rng.next(900_000) as i32, 23_000_000 + rng.next(900_000) as i32)).collect();
            let speed = 0.5 + rng.next(20) as f32 / 10.0;
            let p = Pavement::new(&g, speed, |v| at[v]).unwrap();
            let (mut best, mut q) = (vec![UNREACHED; n], Queue::default());
            for _ in 0..5 {
                let limit = 1 + rng.next(1500) as i32;
                let seeds = [0, 1].map(|_| {
                    let late = if rng.chance(10) { 3000 } else { 60 };
                    (rng.next(streets as u64) as i32, rng.next(late) as i32)
                });
                walk(&p, &seeds.map(|(v, t)| (p.corner[v as usize], t)), limit, &mut best, &mut q, |_, _| true);
                let mut bare = Reached::default();
                walk(&Bare(&g, speed), &seeds.map(|(v, t)| ((v as u32) << 1, t)), limit, &mut bare, &mut Queue::default(), |_, _| true);
                let want = walk_times(&g, &seeds, speed, limit);
                for v in 0..streets {
                    let got = best[p.corner[v] as usize];
                    assert_eq!(got, want[v], "case {case}, vertex {v}, limit {limit}");
                    let v = v as u32;
                    assert_eq!(bare.at(v << 1).min(bare.at(v << 1 | 1)), got, "case {case}, vertex {v}, limit {limit}: the streets as they are");
                    reached += (got != UNREACHED) as usize;
                }
                q.rows.drain(..).for_each(|(c, _)| best[c as usize] = UNREACHED);
                assert!(best.iter().all(|&t| t == UNREACHED), "case {case}: arrays left clean");
            }
        }
        assert!(reached > 10_000, "{reached}");
        let g = WalkGraph::new(&[0, 1, 2], &[1, 2, 3], &[1000; 3], &[ALLOWS_PEDESTRIAN, ALLOWS_PEDESTRIAN, ALLOWS_PEDESTRIAN | LINK,
                               ALLOWS_PEDESTRIAN | LINK, ALLOWS_PEDESTRIAN, ALLOWS_PEDESTRIAN], 4).unwrap();
        assert!(Pavement::new(&g, 1.3, |_| (0, 0)).is_err());
    }
}
