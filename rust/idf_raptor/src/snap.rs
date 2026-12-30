//! Port of R5's `StreetLayer.findSplit(lat, lon, radius, WALK)` (R5 v7.5.1,
//! `Split.find`): the point on the nearest linkable street edge where an
//! origin joins the street network. With it a live isochrone needs no JVM.
//!
//! R5 semantics reproduced exactly:
//! - all geometry runs in fixed-point degrees (`(int) (deg * 1e7)`), longitudes
//!   scaled by `cosLat = FastMath.cos(FastMath.toRadians(lat))` (commons-math3,
//!   ported below: it differs from libm in the last bit for ~15% of latitudes);
//! - candidate edges: forward (even) edges that are not `LINK` edges and whose
//!   both directions allow walking and are `LINKABLE`;
//! - per segment: the projection fraction of JTS `LineSegment.segmentFraction`
//!   on longitudes divided by cosLat and truncated to int, the projected point
//!   truncated to int, squared distance `(long)(dlon * cosLat)^2 + dlat^2`;
//! - kept if strictly inside the radius; best = lowest (distance, edge, segment);
//! - `findSplit` searches 300 m first, then the full radius: since the best split
//!   within 300 m is also the best within any larger radius, one search with
//!   the full radius gives the same answer, but the two-step search is kept
//!   (it is faster: most points are near a street);
//! - distances along the edge and to it as in `Split.find` (float arithmetic in
//!   the same order, same truncations, clamped to the edge length).
//!
//! The spatial index is R5's `IntHashGrid` reproduced, quirks included: its
//! candidate set decides the answer, because it has false negatives. Bins of
//! 0.0018° x (0.0018 / 0.7)°, keys `Math.round(coord / binSize)`; an edge is
//! inserted per segment over the envelope from the segment's first point to
//! that point *minus* the segment (`dX = x[i] - x[i+1]` added to x[i]): the
//! mirror image of the segment. A 300 m search can then miss the nearest edge
//! and settle for a farther one, as R5 does. Envelopes spanning over 100,000
//! bins are skipped (R5 logs "Visiting too many spatial index cells").

#![allow(clippy::approx_constant)] // literals copied from commons-math, kept as written

use std::collections::HashMap;
use std::hash::BuildHasherDefault;
use std::sync::Arc;

use crate::on_foot::Spread;

const FIXED_FACTOR: f64 = 1e7;
const METERS_PER_DEGREE_LAT: f64 = 111111.111;
pub const INITIAL_LINK_RADIUS_METERS: f64 = 300.0;
pub const LINK_RADIUS_METERS: f64 = 1600.0;
const LINK: i32 = 1 << 14;
const ALLOWS_PEDESTRIAN: i32 = 1 << 15;
const LINKABLE: i32 = 1 << 20;
const MAX_VISIT: i64 = 100_000;

/// A pair the snapper links to: forward edge not a LINK edge, both directions
/// walkable and LINKABLE.
pub fn linkable(flag_fwd: i32, flag_bwd: i32) -> bool {
    let ok = |f: i32| f & ALLOWS_PEDESTRIAN != 0 && f & LINKABLE != 0;
    flag_fwd & LINK == 0 && ok(flag_fwd) && ok(flag_bwd)
}

// --------------------------------------------------------------------------- //
// commons-math3 3.6.1 FastMath.toRadians and FastMath.cos (first quadrant)
// --------------------------------------------------------------------------- //
const SINE_TABLE_A: [f64; 14] = [
    0.0, 0.1246747374534607, 0.24740394949913025, 0.366272509098053, 0.4794255495071411, 0.5850973129272461,
    0.6816387176513672, 0.7675435543060303, 0.8414709568023682, 0.902267575263977, 0.9489846229553223,
    0.9808930158615112, 0.9974949359893799, 0.9985313415527344,
];
const SINE_TABLE_B: [f64; 14] = [
    0.0, -4.068233003401932E-9, 9.755392680573412E-9, 1.9987994582857286E-8, -1.0902938113007961E-8,
    -3.9986783938944604E-8, 4.23719669792332E-8, -5.207000323380292E-8, 2.800552834259E-8, 1.883511811213715E-8,
    -3.5997360512765566E-9, 4.116164446561962E-8, 5.0614674548127384E-8, -1.0129027912496858E-9,
];
const COSINE_TABLE_A: [f64; 14] = [
    1.0, 0.9921976327896118, 0.9689123630523682, 0.9305076599121094, 0.8775825500488281, 0.8109631538391113,
    0.7316888570785522, 0.6409968137741089, 0.5403022766113281, 0.4311765432357788, 0.3153223395347595,
    0.19454771280288696, 0.07073719799518585, -0.05417713522911072,
];
const COSINE_TABLE_B: [f64; 14] = [
    0.0, 3.4439717236742845E-8, 5.865827662008209E-8, -3.7999795083850525E-8, 1.184154459111628E-8,
    -3.43338934259355E-8, 1.1795268640216787E-8, 4.438921624363781E-8, 2.925681159240093E-8,
    -2.6437112632041807E-8, 2.2860509143963117E-8, -4.813899778443457E-9, 3.6725170580355583E-9,
    2.0217439756338078E-10,
];
const EIGHTHS: [f64; 14] = [0.0, 0.125, 0.25, 0.375, 0.5, 0.625, 0.75, 0.875, 1.0, 1.125, 1.25, 1.375, 1.5, 1.625];
const HEX_40000000: f64 = 1073741824.0;

fn double_high_part(d: f64) -> f64 {
    if d > -f64::MIN_POSITIVE && d < f64::MIN_POSITIVE {
        return d;
    }
    f64::from_bits(d.to_bits() & 0xFFFF_FFFF_C000_0000)
}

pub fn fm_to_radians(x: f64) -> f64 {
    if x.is_infinite() || x == 0.0 {
        return x;
    }
    let facta = 0.01745329052209854;
    let factb = 1.997844754509471E-9;
    let xa = double_high_part(x);
    let xb = x - xa;
    let mut result = xb * factb + xb * facta + xa * factb + xa * facta;
    if result == 0.0 {
        result *= x;
    }
    result
}

fn poly_sine(x: f64) -> f64 {
    let x2 = x * x;
    let mut p = 2.7553817452272217E-6;
    p = p * x2 + -1.9841269659586505E-4;
    p = p * x2 + 0.008333333333329196;
    p = p * x2 + -0.16666666666666666;
    p * x2 * x
}

fn poly_cosine(x: f64) -> f64 {
    let x2 = x * x;
    let mut p = 2.479773539153719E-5;
    p = p * x2 + -0.0013888888689039883;
    p = p * x2 + 0.041666666666621166;
    p = p * x2 + -0.49999999999999994;
    p * x2
}

fn sin_q(xa: f64, xb: f64) -> f64 {
    let idx = ((xa * 8.0) + 0.5) as i32 as usize;
    let epsilon = xa - EIGHTHS[idx];
    let (sint_a, sint_b, cost_a, cost_b) = (SINE_TABLE_A[idx], SINE_TABLE_B[idx], COSINE_TABLE_A[idx], COSINE_TABLE_B[idx]);
    let mut sin_eps_a = epsilon;
    let mut sin_eps_b = poly_sine(epsilon);
    let cos_eps_a = 1.0;
    let cos_eps_b = poly_cosine(epsilon);
    let temp = sin_eps_a * HEX_40000000;
    let temp2 = (sin_eps_a + temp) - temp;
    sin_eps_b += sin_eps_a - temp2;
    sin_eps_a = temp2;

    let mut a = 0.0f64;
    let mut b = 0.0f64;
    let mut t = sint_a;
    let mut c = a + t;
    let mut d = -(c - a - t);
    a = c;
    b += d;
    t = cost_a * sin_eps_a;
    c = a + t;
    d = -(c - a - t);
    a = c;
    b += d;
    b = b + sint_a * cos_eps_b + cost_a * sin_eps_b;
    b = b + sint_b + cost_b * sin_eps_a + sint_b * cos_eps_b + cost_b * sin_eps_b;
    if xb != 0.0 {
        t = ((cost_a + cost_b) * (cos_eps_a + cos_eps_b) - (sint_a + sint_b) * (sin_eps_a + sin_eps_b)) * xb;
        c = a + t;
        d = -(c - a - t);
        a = c;
        b += d;
    }
    a + b
}

fn cos_q(xa: f64, xb: f64) -> f64 {
    let pi2a = 1.5707963267948966;
    let pi2b = 6.123233995736766E-17;
    let a = pi2a - xa;
    let mut b = -(a - pi2a + xa);
    b += pi2b - xb;
    sin_q(a, b)
}

/// `FastMath.cos` for |x| <= pi/2 (any latitude in radians); None beyond.
pub fn fm_cos(x: f64) -> Option<f64> {
    let xa = x.abs();
    if xa.is_nan() || xa > 1.5707963267948966 {
        return None;
    }
    Some(cos_q(xa, 0.0))
}

/// R5's projection factor: `FastMath.cos(FastMath.toRadians(lat))`.
pub fn cos_lat(lat: f64) -> Option<f64> {
    fm_cos(fm_to_radians(lat))
}

// --------------------------------------------------------------------------- //
// Split.find
// --------------------------------------------------------------------------- //
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Split {
    pub edge: i32,
    pub seg: i32,
    pub vertex0: i32,
    pub vertex1: i32,
    pub distance0_mm: i32,
    pub distance1_mm: i32,
    pub distance_to_edge_mm: i32,
    /// The split point on the edge, fixed degrees (R5's `Split.fixedLat`/`fixedLon`: where a split vertex goes).
    pub fixed_lat: i32,
    pub fixed_lon: i32,
}

/// Per-thread candidate scratch for `Snapper::find`.
#[derive(Default)]
struct Scratch {
    stamp: Vec<u32>,
    gen: u32,
    list: Vec<u32>,
}

thread_local! {
    static SCRATCH: std::cell::RefCell<Scratch> = std::cell::RefCell::new(Scratch::default());
}

/// A map by number, only ever looked up: a cheap hash (the standard one took 100 to 350 ms of a click's streets on a tablet).
type ByNumber<K, V> = HashMap<K, V, BuildHasherDefault<Spread>>;

pub struct Snapper {
    lat: Vec<i32>, // per vertex, fixed degrees (empty when `sparse`)
    lon: Vec<i32>,
    // streets loaded block by block on a small device (`empty` with `sparse`): the loaded vertices' coordinates only,
    // not two arrays over the region's 1.75 M vertices (14 MB of the web engine's memory)
    sparse: Option<ByNumber<u32, (i32, i32)>>,
    n_vertices: usize,
    from: Vec<i32>, // per edge pair
    to: Vec<i32>,
    lengths_mm: Vec<i32>,
    geom_range: Vec<(u32, u32)>, // per edge pair, its points in geom (lat, lon, lat, lon...)
    geom: Vec<i32>,
    // IntHashGrid over linkable pairs: bin (`bin_key`) -> pairs
    bins: ByNumber<u64, Vec<u32>>,
    // per indexed pair, its points' box (min lat, max lat, min lon, max lon), fixed degrees:
    // a lower bound on any split's distance, to skip pairs that can't win (same answer)
    bbox: Vec<[i32; 4]>,
    x_bin: f64,
    y_bin: f64,
    // streets loaded block by block (`empty`, `add`): each loaded pair's slot in the per-pair arrays above, which
    // hold the loaded pairs only (a map over the loaded pairs, not an array over the region's 2.4 M: 9.4 MB of the
    // web engine's memory); None: every pair at its own index (`new`). Pair ids (in `bins`, and the edge numbers
    // they give) stay the network's, so splits and their tie-breaks are unchanged.
    slot: Option<ByNumber<u32, u32>>,
    // per pair slot, the master network members it belongs to (`add_member`: one snapper for a master's member
    // networks, the web version; ticket #45 step 10); empty: every pair is the network's
    member_masks: Vec<u8>,
    /// The intermediate points of the pairs that came without theirs (`Shapes`), for the walks drawn. None: every pair has them.
    pub shapes: Option<Arc<Shapes>>,
}

/// The intermediate points of streets a click can't link to, that the site's street blocks leave out (static_site.py
/// master_blocks): needed to draw a walk along them, never to time it. Staged as one array (`shapes_file`): the unit (fixed
/// degrees), how many pairs and points, the pairs (deltas), each one's points, then the points' latitudes and longitudes,
/// each from the point before it along its street, the first from the street's first corner.
pub struct Shapes {
    unit: i32,
    pairs: Vec<i32>,
    offsets: Vec<usize>,
    steps: Vec<i32>, // latitudes, then longitudes
}

impl Shapes {
    pub fn new(a: &[i32]) -> Option<Self> {
        let (&[unit, n, points], rest) = a.split_first_chunk::<3>()?;
        let (n, points) = (usize::try_from(n).ok()?, usize::try_from(points).ok()?);
        if rest.len() != 2 * n + 2 * points {
            return None;
        }
        let pairs: Vec<i32> = rest[..n].iter().scan(0, |sum, d| { *sum += d; Some(*sum) }).collect();
        let ends = rest[n..2 * n].iter().scan(0, |sum, &k| { *sum += k as usize; Some(*sum) });
        let offsets: Vec<usize> = std::iter::once(0).chain(ends).collect();
        (offsets[n] == points).then(|| Self { unit, pairs, offsets, steps: rest[2 * n..].to_vec() })
    }

    /// Pair `pair`'s points from its first corner `from`, fixed (lat, lon). Empty: a straight street.
    fn of(&self, pair: usize, from: (i32, i32)) -> Vec<(i32, i32)> {
        let Ok(k) = self.pairs.binary_search(&(pair as i32)) else { return Vec::new() };
        let (lats, lons) = self.steps.split_at(self.steps.len() / 2);
        let mut at = from;
        (self.offsets[k]..self.offsets[k + 1]).map(|i| {
            at = (at.0 + lats[i] * self.unit, at.1 + lons[i] * self.unit);
            at
        }).collect()
    }
}

/// Java's `Math.round(double)`: floor(x + 1/2), computed exactly.
fn java_round(x: f64) -> i64 {
    let f = x.floor();
    (if x - f >= 0.5 { f + 1.0 } else { f }) as i64
}

/// A bin's column and row in one number: each fits 32 bits (a bin is 0.0018 degrees or more).
#[inline]
fn bin_key(kx: i64, ky: i64) -> u64 {
    (kx as u32 as u64) << 32 | ky as u32 as u64
}

/// IntHashGrid.visit's key range for an envelope, None if over MAX_VISIT bins.
fn key_range(minx: f64, miny: f64, maxx: f64, maxy: f64, x_bin: f64, y_bin: f64) -> Option<(i64, i64, i64, i64)> {
    let (kx0, kx1) = (java_round(minx / x_bin), java_round(maxx / x_bin));
    let (ky0, ky1) = (java_round(miny / y_bin), java_round(maxy / y_bin));
    if (kx1 - kx0) * (ky1 - ky0) > MAX_VISIT {
        return None;
    }
    Some((kx0, ky0, kx1, ky1))
}

/// JTS LineSegment((x0, y0), (x1, y1)).segmentFraction((x, y)).
fn segment_fraction(x0: f64, y0: f64, x1: f64, y1: f64, x: f64, y: f64) -> f64 {
    let pf = if x == x0 && y == y0 {
        0.0
    } else if x == x1 && y == y1 {
        1.0
    } else {
        let dx = x1 - x0;
        let dy = y1 - y0;
        let len = dx * dx + dy * dy;
        if len <= 0.0 { f64::NAN } else { ((x - x0) * dx + (y - y0) * dy) / len }
    };
    if pf < 0.0 {
        0.0
    } else if pf > 1.0 || pf.is_nan() {
        1.0
    } else {
        pf
    }
}

impl Snapper {
    /// From R5's VertexStore (`fixedLats`, `fixedLons`) and EdgeStore (per pair:
    /// `fromVertices`, `toVertices`, `lengths_mm`, geometries as CSR of fixed
    /// (lat, lon) pairs; per directed edge: `flags`).
    #[allow(clippy::too_many_arguments)]
    pub fn new(
        lat: Vec<i32>,
        lon: Vec<i32>,
        from: Vec<i32>,
        to: Vec<i32>,
        lengths_mm: Vec<i32>,
        flags: &[i32],
        geom_offsets: Vec<usize>,
        geom: Vec<i32>,
    ) -> Result<Self, String> {
        let pairs = from.len();
        let nv = lat.len();
        if lon.len() != nv || to.len() != pairs || lengths_mm.len() != pairs || flags.len() != 2 * pairs
            || geom_offsets.len() != pairs + 1
        {
            return Err("inconsistent array lengths".into());
        }
        if geom_offsets[pairs] != geom.len() || geom_offsets.windows(2).any(|w| w[1] < w[0] || (w[1] - w[0]) % 2 != 0) {
            return Err("bad geometry offsets".into());
        }
        if from.iter().chain(to.iter()).any(|&v| v < 0 || v as usize >= nv) {
            return Err("edge vertex out of range".into());
        }
        let geom_range = geom_offsets.windows(2).map(|w| (w[0] as u32, w[1] as u32)).collect();
        let mut s = Snapper::empty_with(lat, lon, from, to, lengths_mm, geom_range, geom);
        for p in 0..pairs {
            if linkable(flags[2 * p], flags[2 * p + 1]) {
                s.insert(p);
            }
        }
        Ok(s)
    }

    fn empty_with(lat: Vec<i32>, lon: Vec<i32>, from: Vec<i32>, to: Vec<i32>, lengths_mm: Vec<i32>,
                  geom_range: Vec<(u32, u32)>, geom: Vec<i32>) -> Self {
        let y_bin = (0.0018f64 * FIXED_FACTOR) as i32;
        let x_bin = (y_bin as f64 / 0.7) as i32;
        let n_pairs = from.len();
        let n_vertices = lat.len();
        Snapper { lat, lon, sparse: None, n_vertices, from, to, lengths_mm, geom_range, geom, bins: HashMap::default(),
                  bbox: vec![[0; 4]; n_pairs], x_bin: x_bin as f64, y_bin: y_bin as f64, slot: None,
                  member_masks: Vec::new(), shapes: None }
    }

    /// Pair `p`'s index in the per-pair arrays.
    #[inline]
    fn at(&self, p: usize) -> usize {
        match &self.slot { None => p, Some(m) => m[&(p as u32)] as usize }
    }

    /// Whether pair `p` is in (streets loaded block by block).
    pub fn has(&self, p: usize) -> bool {
        self.slot.as_ref().is_none_or(|m| m.contains_key(&(p as u32)))
    }

    /// A snapper with no edges yet, for streets loaded block by block (`add`): the per-pair arrays grow with
    /// the pairs loaded (a click's blocks are a few % of the region's 2.4 M pairs; the web version's memory).
    /// `sparse`: the loaded vertices' coordinates in a map rather than arrays over every vertex (less memory,
    /// slower lookups; `coords` is then None).
    pub fn empty(n_vertices: usize, _n_pairs: usize, sparse: bool) -> Self {
        let (lat, lon) = if sparse { (Vec::new(), Vec::new()) } else { (vec![0; n_vertices], vec![0; n_vertices]) };
        let mut s = Self::empty_with(lat, lon, Vec::new(), Vec::new(), Vec::new(), Vec::new(), Vec::new());
        s.n_vertices = n_vertices;
        if sparse {
            s.sparse = Some(HashMap::default());
        }
        s.slot = Some(HashMap::default());
        s
    }

    /// Sets a vertex's fixed coordinates (streets loaded block by block).
    pub fn set_vertex(&mut self, v: usize, lat: i32, lon: i32) {
        match &mut self.sparse {
            Some(m) => {
                m.insert(v as u32, (lat, lon));
            }
            None => {
                self.lat[v] = lat;
                self.lon[v] = lon;
            }
        }
    }

    /// A vertex's fixed coordinates (lat, lon; 0 where not loaded yet).
    #[inline]
    pub fn vertex(&self, v: usize) -> (i32, i32) {
        match &self.sparse {
            Some(m) => m.get(&(v as u32)).copied().unwrap_or((0, 0)),
            None => (self.lat[v], self.lon[v]),
        }
    }

    /// Adds edge pair `p` (its vertices set first), indexed if linkable. The
    /// index of a pair depends on its geometry only, so a snapper holding every
    /// pair that passes near a point finds the same split there as the full one.
    #[allow(clippy::too_many_arguments)]
    pub fn add(&mut self, p: usize, from: i32, to: i32, length_mm: i32, flag_fwd: i32, flag_bwd: i32, geom: &[i32]) {
        let a = self.geom.len() as u32;
        self.geom.extend_from_slice(geom);
        let range = (a, self.geom.len() as u32);
        if self.slot.is_none() {
            self.from[p] = from;
            self.to[p] = to;
            self.lengths_mm[p] = length_mm;
            self.geom_range[p] = range;
        } else {
            let k = self.from.len() as u32;
            self.slot.as_mut().unwrap().insert(p as u32, k);
            self.from.push(from);
            self.to.push(to);
            self.lengths_mm.push(length_mm);
            self.geom_range.push(range);
            self.bbox.push([0; 4]);
        }
        if linkable(flag_fwd, flag_bwd) {
            self.insert(p);
        }
    }

    /// `add` for a snapper a master network's members share: `mask`, the members the pair belongs to (bit per
    /// member), read by `find_split_member`. Every pair added so (streets loaded block by block).
    #[allow(clippy::too_many_arguments)]
    pub fn add_member(&mut self, p: usize, from: i32, to: i32, length_mm: i32, flag_fwd: i32, flag_bwd: i32, geom: &[i32],
                      mask: u8) {
        assert!(self.slot.is_some() && self.member_masks.len() == self.from.len(), "add_member: block by block only");
        self.member_masks.push(mask);
        self.add(p, from, to, length_mm, flag_fwd, flag_bwd, geom);
    }

    /// IntHashGrid.insert(edge.getGeometry(), e): floating coordinates
    fn insert(&mut self, p: usize) {
        let mut bb = [i32::MAX, i32::MIN, i32::MAX, i32::MIN];
        self.for_each_point(p, |la, lo| {
            bb = [bb[0].min(la), bb[1].max(la), bb[2].min(lo), bb[3].max(lo)];
        });
        let i = self.at(p);
        self.bbox[i] = bb;
        let mut pts: Vec<(f64, f64)> = Vec::new();
        self.for_each_point(p, |la, lo| pts.push((lo as f64 / FIXED_FACTOR, la as f64 / FIXED_FACTOR)));
        let mut keys: Vec<(i64, i64)> = Vec::new();
        for w in pts.windows(2) {
            let ((x0, y0), (x1, y1)) = (w[0], w[1]);
            let (dx, dy) = (x0 - x1, y0 - y1);
            let segments = ((dx.abs() / self.x_bin).max(dy.abs() / self.y_bin) as i32).max(1);
            let seg_frac = 1.0 / segments as f64;
            for k in 0..segments {
                let ax = ((x0 + dx * seg_frac * k as f64) * FIXED_FACTOR) as i32 as f64;
                let ay = ((y0 + dy * seg_frac * k as f64) * FIXED_FACTOR) as i32 as f64;
                let bx = ((x0 + dx * seg_frac * (k + 1) as f64) * FIXED_FACTOR) as i32 as f64;
                let by = ((y0 + dy * seg_frac * (k + 1) as f64) * FIXED_FACTOR) as i32 as f64;
                if let Some((kx0, ky0, kx1, ky1)) = key_range(ax.min(bx), ay.min(by), ax.max(bx), ay.max(by), self.x_bin, self.y_bin) {
                    for kx in kx0..=kx1 {
                        for ky in ky0..=ky1 {
                            keys.push((kx, ky));
                        }
                    }
                }
            }
        }
        keys.sort_unstable();
        keys.dedup();
        for &k in &keys {
            self.bins.entry(bin_key(k.0, k.1)).or_default().push(p as u32);
        }
    }

    fn for_each_point(&self, p: usize, mut f: impl FnMut(i32, i32)) {
        let i = self.at(p);
        let (a, b) = (self.from[i] as usize, self.to[i] as usize);
        let (la, lo) = self.vertex(a);
        f(la, lo);
        let (g0, g1) = self.geom_range[i];
        for k in (g0 as usize..g1 as usize).step_by(2) {
            f(self.geom[k], self.geom[k + 1]);
        }
        let (la, lo) = self.vertex(b);
        f(la, lo);
    }

    /// EdgeStore.Edge.forEachSegment: (seg, lat0, lon0, lat1, lon1), forward.
    fn for_each_segment(&self, p: usize, mut f: impl FnMut(i32, i32, i32, i32, i32)) {
        let mut prev: Option<(i32, i32)> = None;
        let mut s = 0;
        self.for_each_point(p, |la, lo| {
            if let Some((pla, plo)) = prev {
                f(s, pla, plo, la, lo);
                s += 1;
            }
            prev = Some((la, lo));
        });
    }

    pub fn n_vertices(&self) -> usize {
        self.n_vertices
    }

    // ----------------------------------------------------------------------- //
    // Editing, as the network build does (build::link: R5's associateStops). Dense snappers only (`new`).
    // ----------------------------------------------------------------------- //

    /// Appends a vertex (`VertexStore.addVertexFixed`), returns its index.
    pub fn push_vertex(&mut self, lat: i32, lon: i32) -> usize {
        assert!(self.sparse.is_none() && self.slot.is_none(), "editing a dense snapper only");
        self.lat.push(lat);
        self.lon.push(lon);
        self.n_vertices += 1;
        self.n_vertices - 1
    }

    /// Number of edge pairs.
    pub fn n_pairs(&self) -> usize {
        self.from.len()
    }

    /// Pair `p`: (from, to, length_mm).
    pub fn pair(&self, p: usize) -> (i32, i32, i32) {
        let i = self.at(p);
        (self.from[i], self.to[i], self.lengths_mm[i])
    }

    /// From a split point along its edge to the edge's end `v` (vertex0 or vertex1), as OSM draws it: the split point,
    /// then the edge's own points up to `v`. (lat, lon), degrees.
    pub fn split_to_vertex(&self, sp: &Split, v: i32) -> Vec<(f64, f64)> {
        let p = (sp.edge >> 1) as usize;
        let i = self.at(p);
        let deg = |(la, lo): (i32, i32)| (la as f64 / 1e7, lo as f64 / 1e7);
        let mut full = vec![deg(self.vertex(self.from[i] as usize))];
        let (a, b) = self.geom_range[i];
        full.extend(self.geom[a as usize..b as usize].chunks(2).map(|c| deg((c[0], c[1]))));
        full.push(deg(self.vertex(self.to[i] as usize)));
        let seg = (sp.seg.max(0) as usize).min(full.len() - 2);
        let mut out = vec![deg((sp.fixed_lat, sp.fixed_lon))];
        // a street that loops back to its own corner: both ways round lead to `v`, the search takes the shorter
        let loops = self.from[i] == self.to[i];
        if v == self.from[i] && !(loops && sp.distance1_mm < sp.distance0_mm) {
            out.extend(full[..=seg].iter().rev());
        } else {
            out.extend(&full[seg + 1..]);
        }
        out
    }

    /// The streets a walk takes (the vertices of the engine's own search, its trace), as OSM draws them: each step's edge
    /// pair with its intermediate points, in the walk's direction. Several between the same two vertices: the one as long
    /// as the step in `g`, the graph walked (a shorter one may not be walkable), the first in the network's order, however
    /// loaded; member `member`'s only (as `find_split_member`). (lat, lon), degrees.
    pub fn path_coords(&self, member: Option<u32>, g: &crate::streets::WalkGraph, vertices: &[u32]) -> Vec<(f64, f64)> {
        use std::collections::HashMap;
        let key = |a: u32, b: u32| (a.min(b), a.max(b));
        // per step: its length, and its pair (its number, its index here)
        let mut want: HashMap<(u32, u32), (Option<i32>, Option<(usize, usize)>)> =
            vertices.windows(2).map(|w| (key(w[0], w[1]), (g.step_mm(w[0], w[1]), None))).collect();
        let mut look = |p: usize, i: usize| {
            let (f, t) = (self.from[i], self.to[i]);
            if f < 0 || t < 0 || member.is_some_and(|m| self.member_masks.get(i).is_some_and(|mask| mask >> m & 1 == 0)) {
                return;
            }
            if let Some((mm, pair)) = want.get_mut(&key(f as u32, t as u32)) {
                if pair.is_none_or(|known| p < known.0) && *mm == Some(self.lengths_mm[i].max(1)) { // the graph's: at least 1 mm
                    *pair = Some((p, i));
                }
            }
        };
        match &self.slot {
            None => (0..self.from.len()).for_each(|p| look(p, p)),
            Some(slots) => slots.iter().for_each(|(&p, &i)| look(p as usize, i as usize)),
        }
        let deg = |(la, lo): (i32, i32)| (la as f64 / 1e7, lo as f64 / 1e7);
        let mut out = Vec::new();
        if let Some(&v0) = vertices.first() {
            out.push(deg(self.vertex(v0 as usize)));
        }
        for w in vertices.windows(2) {
            if let Some((_, Some((pair, p)))) = want.get(&key(w[0], w[1])) {
                let (a, b) = self.geom_range[*p];
                let mut pts: Vec<(f64, f64)> = self.geom[a as usize..b as usize].chunks(2).map(|c| deg((c[0], c[1]))).collect();
                if let (true, Some(s)) = (pts.is_empty(), &self.shapes) {
                    pts = s.of(*pair, self.vertex(self.from[*p] as usize)).into_iter().map(deg).collect();
                }
                if self.from[*p] as u32 == w[0] { out.extend(pts); } else { out.extend(pts.into_iter().rev()); }
            }
            out.push(deg(self.vertex(w[1] as usize)));
        }
        out
    }

    /// Pair `p`'s intermediate points (fixed lat, lon, lat, lon...).
    pub fn pair_geom(&self, p: usize) -> &[i32] {
        let (a, b) = self.geom_range[self.at(p)];
        &self.geom[a as usize..b as usize]
    }

    /// Appends an edge pair (`EdgeStore.addStreetPair` then `setGeometry`), returns its index. `index`: put it in
    /// the spatial index by its envelope (`IntHashGrid.insert(edge.getEnvelope(), edge)`), as R5 does with the pair
    /// after a split; link pairs aren't indexed.
    pub fn push_pair(&mut self, from: i32, to: i32, length_mm: i32, geom: &[i32], index: bool) -> usize {
        assert!(self.sparse.is_none() && self.slot.is_none(), "editing a dense snapper only");
        let a = self.geom.len() as u32;
        self.geom.extend_from_slice(geom);
        self.from.push(from);
        self.to.push(to);
        self.lengths_mm.push(length_mm);
        self.geom_range.push((a, self.geom.len() as u32));
        self.bbox.push([0; 4]);
        let p = self.from.len() - 1;
        if index {
            self.insert_envelope(p);
        }
        p
    }

    /// Pair `p` ends at `to` after `length_mm`, keeping its first `n_points` intermediate points: the first part
    /// of a split, edited in place. Its spatial index entries stay (R5: "its envelope will only shrink").
    pub fn truncate_pair(&mut self, p: usize, to: i32, length_mm: i32, n_points: usize) {
        let i = self.at(p);
        self.to[i] = to;
        self.lengths_mm[i] = length_mm;
        let (a, b) = self.geom_range[i];
        self.geom_range[i] = (a, (a + 2 * n_points as u32).min(b));
        self.bbox[i] = self.points_box(p); // a tighter lower bound, still a lower bound
    }

    fn points_box(&self, p: usize) -> [i32; 4] {
        let mut bb = [i32::MAX, i32::MIN, i32::MAX, i32::MIN];
        self.for_each_point(p, |la, lo| {
            bb = [bb[0].min(la), bb[1].max(la), bb[2].min(lo), bb[3].max(lo)];
        });
        bb
    }

    /// IntHashGrid.insert(edge.getEnvelope(), edge): every bin of the pair's envelope (fixed lon, lat).
    fn insert_envelope(&mut self, p: usize) {
        let bb = self.points_box(p);
        let i = self.at(p);
        self.bbox[i] = bb;
        let (minlat, maxlat, minlon, maxlon) = (bb[0] as f64, bb[1] as f64, bb[2] as f64, bb[3] as f64);
        if let Some((kx0, ky0, kx1, ky1)) = key_range(minlon, minlat, maxlon, maxlat, self.x_bin, self.y_bin) {
            for kx in kx0..=kx1 {
                for ky in ky0..=ky1 {
                    self.bins.entry(bin_key(kx, ky)).or_default().push(p as u32);
                }
            }
        }
    }

    /// The vertices and pairs as arrays: fixed lats, lons; per pair from, to, lengths_mm; geometry as CSR.
    #[allow(clippy::type_complexity)]
    pub fn into_arrays(self) -> (Vec<i32>, Vec<i32>, Vec<i32>, Vec<i32>, Vec<i32>, Vec<usize>, Vec<i32>) {
        assert!(self.slot.is_none() && self.sparse.is_none());
        let mut offsets = Vec::with_capacity(self.from.len() + 1);
        let mut geom = Vec::with_capacity(self.geom.len());
        offsets.push(0);
        for &(a, b) in &self.geom_range {
            geom.extend_from_slice(&self.geom[a as usize..b as usize]);
            offsets.push(geom.len());
        }
        (self.lat, self.lon, self.from, self.to, self.lengths_mm, offsets, geom)
    }

    /// Every vertex's fixed coordinates as arrays (0 where not loaded yet), None when kept sparse.
    pub fn dense_coords(&self) -> Option<(&[i32], &[i32])> {
        self.sparse.is_none().then(|| (self.lat.as_slice(), self.lon.as_slice()))
    }

    /// StreetLayer.findSplit(lat, lon, radius_m, WALK).
    pub fn find_split(&self, lat: f64, lon: f64, radius_m: f64) -> Option<Split> {
        self.find_split_member(lat, lon, radius_m, None)
    }

    /// `find_split` on member `member`'s pairs only (`add_member`; None: every pair). The best split is the lowest
    /// (distance², edge) among the candidates, whatever their order, so leaving the other members' pairs out finds
    /// the split the member's own snapper finds.
    pub fn find_split_member(&self, lat: f64, lon: f64, radius_m: f64, member: Option<u32>) -> Option<Split> {
        if radius_m > INITIAL_LINK_RADIUS_METERS {
            if let Some(s) = self.find(lat, lon, INITIAL_LINK_RADIUS_METERS, member) {
                return Some(s);
            }
        }
        self.find(lat, lon, radius_m, member)
    }

    /// Split.find.
    fn find(&self, lat: f64, lon: f64, radius_m: f64, member: Option<u32>) -> Option<Split> {
        let masks = match member {
            Some(m) if !self.member_masks.is_empty() => Some((&self.member_masks, m)),
            _ => None,
        };
        let fixed_lat = (lat * FIXED_FACTOR) as i32;
        let fixed_lon = (lon * FIXED_FACTOR) as i32;
        let cos_lat = cos_lat(lat)?;
        let radius_fixed_lat = ((radius_m / METERS_PER_DEGREE_LAT) * FIXED_FACTOR) as i32 as i64;
        let radius_fixed_lon = (radius_fixed_lat as f64 / cos_lat) as i32 as i64;
        let squared_radius = radius_fixed_lat * radius_fixed_lat;
        // StreetLayer.findEdgesInEnvelope: envelope expanded by the radii
        let (fx0, fy0) = (fixed_lon as f64, fixed_lat as f64);
        let (rx, ry) = (radius_fixed_lon as f64, radius_fixed_lat as f64);
        let (kx0, ky0, kx1, ky1) = key_range(fx0 - rx, fy0 - ry, fx0 + rx, fy0 + ry, self.x_bin, self.y_bin)?;
        // best: (distance², edge, seg, frac)
        let mut best: Option<(i64, i32, i32, f64, i32, i32)> = None;
        // the candidates, each once (a per-thread stamp per pair: no sort, no allocation). The
        // order doesn't matter: the best is the lowest (distance², edge), and an edge's segments
        // are still visited in order (the first of equal segments wins, as before)
        let seen = SCRATCH.with(|sc| {
            let mut sc = sc.borrow_mut();
            let n = self.from.len();
            if sc.stamp.len() < n {
                sc.stamp.resize(n, 0);
            }
            sc.gen = sc.gen.wrapping_add(1);
            if sc.gen == 0 {
                sc.stamp.iter_mut().for_each(|x| *x = 0);
                sc.gen = 1;
            }
            let gen = sc.gen;
            let mut list = std::mem::take(&mut sc.list);
            list.clear();
            for kx in kx0..=kx1 {
                for ky in ky0..=ky1 {
                    if let Some(b) = self.bins.get(&bin_key(kx, ky)) {
                        for &p in b {
                            let i = self.at(p as usize);
                            if masks.is_some_and(|(mk, m)| (mk[i] >> m) & 1 == 0) {
                                continue;  // another member's
                            }
                            if sc.stamp[i] != gen {
                                sc.stamp[i] = gen;
                                list.push(p);
                            }
                        }
                    }
                }
            }
            list
        });
        let fx = (fixed_lon as f64 / cos_lat) as i32 as f64;
        let fy = fixed_lat as f64;
        for &p in &seen {
            let edge = 2 * p as i32;
            // lower bound: the projected point lies in the pair's box (the fraction is clamped), so
            // |dlon| >= the box's lon gap and |dlat| >= its lat gap, and the truncations are monotone
            let [la0, la1, lo0, lo1] = self.bbox[self.at(p as usize)];
            let gx = (lo0 as i64 - fixed_lon as i64).max(fixed_lon as i64 - lo1 as i64).max(0);
            let gy = (la0 as i64 - fixed_lat as i64).max(fixed_lat as i64 - la1 as i64).max(0);
            let lx = (gx as f64 * cos_lat) as i64;
            let lb = lx * lx + gy * gy;
            if lb >= squared_radius {
                continue;
            }
            if let Some((bd, be, ..)) = best {
                if lb > bd || (lb == bd && edge > be) {
                    continue;
                }
            }
            self.for_each_segment(p as usize, |seg, lat0, lon0, lat1, lon1| {
                let frac = segment_fraction(
                    (lon0 as f64 / cos_lat) as i32 as f64, lat0 as f64,
                    (lon1 as f64 / cos_lat) as i32 as f64, lat1 as f64, fx, fy,
                );
                let plon = (lon0 as f64 + frac * (lon1 - lon0) as f64) as i32;
                let plat = (lat0 as f64 + frac * (lat1 - lat0) as f64) as i32;
                let dx = ((plon - fixed_lon) as f64 * cos_lat) as i64;
                let dy = (plat - fixed_lat) as i64;
                let d2 = dx * dx + dy * dy;
                if d2 < squared_radius {
                    let better = match best {
                        None => true,
                        Some((bd, be, ..)) => d2 < bd || (d2 == bd && edge < be),
                    };
                    if better {
                        best = Some((d2, edge, seg, frac, plat, plon));
                    }
                }
            });
        }
        SCRATCH.with(|sc| sc.borrow_mut().list = seen);
        let (d2, edge, best_seg, frac, fixed_lat, fixed_lon) = best?;
        let p = (edge >> 1) as usize;
        let mut length_before = 0.0f64;
        self.for_each_segment(p, |seg, lat0, lon0, lat1, lon1| {
            if seg <= best_seg {
                let dx = (lon1 - lon0) as f64 * cos_lat;
                let dy = (lat1 - lat0) as f64;
                let mut length = (dx * dx + dy * dy).sqrt();
                if seg == best_seg {
                    length *= frac;
                }
                length_before += length;
            }
        });
        let i = self.at(p);
        let length_mm = self.lengths_mm[i];
        let before_deg = (length_before as i32) as f64 / FIXED_FACTOR;
        let mut d0 = (before_deg * METERS_PER_DEGREE_LAT * 1000.0) as i32;
        if d0 < 0 {
            d0 = 0;
        }
        if d0 > length_mm {
            d0 = length_mm;
        }
        let to_edge_deg = (d2 as f64).sqrt() / FIXED_FACTOR;
        Some(Split {
            edge,
            seg: best_seg,
            vertex0: self.from[i],
            vertex1: self.to[i],
            distance0_mm: d0,
            distance1_mm: length_mm - d0,
            distance_to_edge_mm: (to_edge_deg * METERS_PER_DEGREE_LAT * 1000.0) as i32,
            fixed_lat,
            fixed_lon,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn to_radians_matches_known_values() {
        assert_eq!(fm_to_radians(0.0), 0.0);
        assert_eq!(fm_to_radians(180.0), 3.141592653589793);
    }

    #[test]
    fn segment_fraction_clamps() {
        assert_eq!(segment_fraction(0.0, 0.0, 10.0, 0.0, -5.0, 1.0), 0.0);
        assert_eq!(segment_fraction(0.0, 0.0, 10.0, 0.0, 15.0, 1.0), 1.0);
        assert_eq!(segment_fraction(0.0, 0.0, 10.0, 0.0, 5.0, 3.0), 0.5);
        assert_eq!(segment_fraction(1.0, 1.0, 1.0, 1.0, 5.0, 3.0), 1.0); // zero length: NaN -> 1
    }

    /// The way from a point to the end of its street, on a street between two corners and on one that loops back to its
    /// corner: the shorter way round, which the searches take (it was always drawn from the loop's start).
    #[test]
    fn the_way_to_a_streets_end_is_the_one_walked() {
        // corner 0, a street east to corner 1, and a square loop from corner 0: north, east, south, back
        let (d, lat0, lon0) = (9_000, 488_000_000, 23_000_000);
        let geom = vec![lat0 + d, lon0, lat0 + d, lon0 - d, lat0, lon0 - d];
        let s = Snapper::new(vec![lat0, lat0], vec![lon0, lon0 + d], vec![0, 0], vec![1, 0], vec![66_000, 332_000],
                             &[ALLOWS_PEDESTRIAN | LINKABLE; 4], vec![0, 0, 6], geom).unwrap();
        let at = |la: i32, lo: i32| (la as f64 / 1e7, lo as f64 / 1e7);
        let way = |la: i32, lo: i32, v: i32| {
            let sp = s.find_split(at(la, lo).0, at(la, lo).1, 300.0).unwrap();
            (sp.edge >> 1, s.split_to_vertex(&sp, v))
        };
        let corner = at(lat0, lon0);
        // near the loop's start: straight back; near its end: on to the corner, not all the way round
        let (edge, first) = way(lat0 + d / 2, lon0, 0);
        assert_eq!((edge, first.len(), first[1]), (1, 2, corner));
        let (edge, last) = way(lat0, lon0 - d / 2, 0);
        assert_eq!((edge, last.len(), last[1]), (1, 2, corner));
        // a street with two ends: to the one asked
        assert_eq!(way(lat0 - 10, lon0 + d / 2, 0).1[1], corner);
        assert_eq!(way(lat0 - 10, lon0 + d / 2, 1).1[1], at(lat0, lon0 + d));
    }

    /// Two streets between the same two corners, the shorter not walkable: the walk is drawn on the one it took.
    #[test]
    fn a_step_is_drawn_on_the_street_walked() {
        let (d, lat0, lon0) = (9_000, 488_000_000, 23_000_000);
        let (from, to, mm) = (vec![0, 0], vec![1, 1], vec![66_000, 266_000]);
        let flags = [0, 0, ALLOWS_PEDESTRIAN, ALLOWS_PEDESTRIAN];
        let s = Snapper::new(vec![lat0, lat0], vec![lon0, lon0 + d], from.clone(), to.clone(), mm.clone(), &flags, vec![0, 0, 4],
                             vec![lat0 + d, lon0, lat0 + d, lon0 + d]).unwrap();
        let g = crate::streets::WalkGraph::new(&from, &to, &mm, &flags, 2).unwrap();
        let lats = |path: &[u32]| s.path_coords(None, &g, path).iter().map(|c| (c.0 * 1e7).round() as i32 - lat0).collect::<Vec<_>>();
        assert_eq!(lats(&[0, 1]), vec![0, d, d, 0]);
        assert_eq!(lats(&[1, 0]), vec![0, d, d, 0]);
        // the streets without their points, which come apart (the site's): straight, then as before
        let mut bare = Snapper::new(vec![lat0, lat0], vec![lon0, lon0 + d], from.clone(), to.clone(), mm.clone(), &flags, vec![0; 3], vec![]).unwrap();
        let drawn = |s: &Snapper, path: &[u32]| s.path_coords(None, &g, path);
        assert_eq!(drawn(&bare, &[0, 1]).len(), 2);
        bare.shapes = Shapes::new(&[100, 1, 2, 1, 2, d / 100, 0, 0, d / 100]).map(Arc::new);
        for path in [[0, 1], [1, 0]] {
            assert_eq!(drawn(&bare, &path), drawn(&s, &path));
        }
        assert!(Shapes::new(&[100, 1, 2, 1, 3, 0, 0, 0, 0]).is_none()); // points missing
    }
}
