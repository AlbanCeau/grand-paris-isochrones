//! A search's times as propagation reads them: per stop a row of 16-bit seconds, one per departure minute.
//!
//! Half the bytes of `raptor`'s i32 times, and minimums of 16-bit lanes with a saturating addition, which SIMD has
//! (WebAssembly's included). The times are the same: an arrival is under the trip limit (120 min: 7,200 s) or not
//! reached.

use crate::raptor::{TAG_WALK, UNREACHED};

/// Not reached.
pub const NO_TIME: u16 = u16::MAX;

/// A row's departures are read this many at a time: rows are padded to a multiple of it, with NO_TIME.
pub const LANES: usize = 32;

/// A window's search as one point's journeys read it: seconds to a stop at a departure, the latest departure first,
/// UNREACHED kept.
pub trait Arrivals {
    /// Departures.
    fn n_it(&self) -> usize;
    fn at(&self, stop: usize, it: usize) -> i32;
}

impl Arrivals for StopRows {
    fn n_it(&self) -> usize {
        self.n_it
    }
    #[inline]
    fn at(&self, stop: usize, it: usize) -> i32 {
        StopRows::at(self, stop, it)
    }
}

/// `raptor::Worker::route`'s times: [departure][stop].
pub struct ByDeparture<'a> {
    pub times: &'a [i32],
    pub n_stops: usize,
}

impl Arrivals for ByDeparture<'_> {
    fn n_it(&self) -> usize {
        self.times.len() / self.n_stops
    }
    #[inline]
    fn at(&self, stop: usize, it: usize) -> i32 {
        self.times[it * self.n_stops + stop]
    }
}

/// [stop][departure], the latest departure first: seconds after the departure, NO_TIME where not reached.
pub struct StopRows {
    n_it: usize,
    stride: usize,
    times: Vec<u16>,
    /// Per stop, its least time over the departures.
    least: Vec<u16>,
    /// The line tags (`raptor::Worker::with_tags`), laid out as `times`; empty without them.
    tags: Vec<u16>,
}

impl StopRows {
    /// Nothing reached.
    pub fn new(n_it: usize, n_stops: usize) -> Self {
        let stride = n_it.next_multiple_of(LANES);
        StopRows { n_it, stride, times: vec![NO_TIME; stride * n_stops], least: vec![NO_TIME; n_stops], tags: Vec::new() }
    }

    /// `new`, with line tags (TAG_WALK where not reached).
    pub fn tagged(n_it: usize, n_stops: usize) -> Self {
        let mut out = Self::new(n_it, n_stops);
        out.tags = vec![TAG_WALK as u16; out.times.len()];
        out
    }

    /// Whether times under `limit_s` fit.
    pub fn fits(limit_s: i32) -> bool {
        (0..=NO_TIME as i32).contains(&limit_s)
    }

    /// From i32 times under `limit_s` (`fits`), those at or past it as not reached: `at(stop, departure)`.
    pub fn from_times(n_it: usize, n_stops: usize, limit_s: i32, at: impl Fn(usize, usize) -> i32) -> Self {
        assert!(Self::fits(limit_s));
        let mut out = Self::new(n_it, n_stops);
        for (s, (row, least)) in out.times.chunks_exact_mut(out.stride.max(1)).zip(&mut out.least).enumerate() {
            for (it, x) in row[..n_it].iter_mut().enumerate() {
                let t = at(s, it);
                *x = if t < limit_s { t as u16 } else { NO_TIME };
                *least = (*least).min(*x);
            }
        }
        out
    }

    /// The same with line tags: `tag(stop, departure)`.
    #[cfg(test)]
    pub fn with_tags(mut self, tag: impl Fn(usize, usize) -> i32) -> Self {
        self.tags = vec![TAG_WALK as u16; self.times.len()];
        for s in 0..self.n_stops() {
            for it in 0..self.n_it {
                self.tags[s * self.stride + it] = tag(s, it) as u16;
            }
        }
        self
    }

    pub fn n_it(&self) -> usize {
        self.n_it
    }

    pub fn n_stops(&self) -> usize {
        self.least.len()
    }

    /// Per stop, its least time over the departures.
    pub fn least(&self) -> &[u16] {
        &self.least
    }

    /// A stop's times, padded to a multiple of LANES.
    #[inline]
    pub fn row(&self, stop: usize) -> &[u16] {
        &self.times[stop * self.stride..(stop + 1) * self.stride]
    }

    /// As `raptor::Worker::route_layout(true)` gives them: i32, no padding.
    pub fn by_stop(&self) -> Vec<i32> {
        (0..self.n_stops()).flat_map(|s| (0..self.n_it).map(move |it| self.at(s, it))).collect()
    }

    /// Values in a row, the padding included.
    pub fn stride(&self) -> usize {
        self.stride
    }

    /// The time at a stop for a departure (UNREACHED: not reached).
    #[inline]
    pub fn at(&self, stop: usize, it: usize) -> i32 {
        match self.times[stop * self.stride + it] {
            NO_TIME => UNREACHED,
            t => t as i32,
        }
    }

    /// The line tag of the arrival at a stop for a departure.
    #[inline]
    pub fn tag(&self, stop: usize, it: usize) -> i32 {
        self.tags[stop * self.stride + it] as i32
    }

    /// The line tags let go, the times kept.
    pub fn drop_tags(&mut self) {
        self.tags = Vec::new();
    }

    /// Writes a stop's times for departures `its`, `step` seconds apart: the same arrival at each, `first` seconds after
    /// the first of them, not reached where that makes `limit_s` or more. And its tag, where reached.
    pub(crate) fn fill(&mut self, stop: usize, its: std::ops::Range<usize>, first: i32, step: i32, limit_s: i32, tag: i32) {
        if first >= limit_s || its.is_empty() {
            return;
        }
        // from one departure to the next, a step earlier, the same arrival takes a step more: the first ones are reached
        let n = its.len().min(((limit_s - 1 - first) / step) as usize + 1);
        let at = stop * self.stride + its.start;
        for (i, x) in self.times[at..at + n].iter_mut().enumerate() {
            *x = (first + step * i as i32) as u16;
        }
        if !self.tags.is_empty() {
            self.tags[at..at + n].fill(tag as u16);
        }
        self.least[stop] = self.least[stop].min(first as u16);
    }
}
