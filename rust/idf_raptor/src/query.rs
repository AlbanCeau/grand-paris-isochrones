//! One live isochrone end to end, as `idf_transit.bundle.Bundle` computes it:
//! snap the origin (snap), walk to stops and points (streets, propagation's
//! direct times), through station entrances (pathways), transit search
//! (raptor), propagation to the grid. Plus the hover route (`route_to`).
//!
//! The walk from the origin (`origin_walk`, `access_from_walk`) and the hover route (`route_to`)
//! are free functions over borrowed parts (`Streets`), shared by the browser (`Network`, the
//! `wasm` module) and the live server (`idf_raptor.Query` over a Python bundle's objects): one
//! implementation for both. scripts/web_identity.py checks the browser's whole query against the
//! live server's.

use crate::on_foot::Places;
use crate::paths::Paths;
use crate::propagation::{direct_time, direct_times, propagate_rows, propagate_tagged_rows, Egress, Linkage, MemberEgress, OriginSplit,
                         PropagationParams};
use crate::raptor::{Request, Transit, Worker, UNREACHED};
use crate::rider::{point_minutes, Planner, PointMinutes, RiderTimes, RiderWorker};
use crate::rows::{Arrivals, StopRows};
use crate::snap::Snapper;
use crate::streets::{walk_times, WalkGraph};
use std::cell::RefCell;
use std::collections::{BTreeSet, HashMap};
use std::rc::Rc;

/// StreetLayer.LINK_RADIUS_METERS (what StreetRouter.setOrigin uses).
pub const LINK_RADIUS_M: f64 = 1600.0;

/// The request settings of a bundle (settings.json).
#[derive(Clone, Debug)]
pub struct Settings {
    /// getSpeedForMode(WALK), m/s, float32 like Java.
    pub walk_speed_mode: f32,
    /// On-street and off-street speeds, `(int) (float speed * 1000)`.
    pub walk_mm: i32,
    pub off_mm: i32,
    pub max_walk_min: i32,
    pub max_trip_min: i32,
    pub max_rides: usize,
    pub window_min: i32,
    pub percentiles: Vec<f64>,
    /// Seconds between departures searched in the window: 60 as R5 (exact), longer to sample it.
    pub step_s: i32,
    /// Seconds between reaching a stop and boarding there (Request::board_wait_sec).
    pub board_wait_sec: i32,
}

/// Inbound entrance pathways: entrance, stop, length per pathway; the stops that have one.
pub struct Pathways {
    pub entrance: Vec<i32>,
    pub stop: Vec<i32>,
    pub mm: Vec<i64>,
    /// sorted
    pub station_stops: Vec<i32>,
}

/// One network's streets, grid and entrances (everything but the timetable).
pub struct Network {
    pub settings: Settings,
    /// The streets loaded (blocks, pairs, snapper, walk graph, grid linkage): shared by the member networks of a
    /// master network (`StreetStore`).
    pub streets: Rc<RefCell<StreetStore>>,
    /// The store's walk graph as this network walks it (its own edges: `WalkGraph::for_member`; `prepare`).
    pub walk: WalkGraph,
    pub n_vertices: usize,
    /// Street vertex of each stop with one (-1: none), and that stop.
    pub stop_vertex: Vec<i32>,
    pub stop: Vec<i32>,
    /// Grid points (the store's grid linkage has one per point).
    pub n_points: usize,
    pub egress: MemberEgress,
    pub entrances: Option<(Linkage, Pathways)>,
    /// Streets loaded block by block (the web version); None: all loaded.
    pub blocks: Option<Blocks>,
}

/// Streets cut into blocks over fixed-point coordinates (the web version
/// loads the ones a click needs; static_site.py writes them). A block holds
/// every walkable edge pair with an end in it, every linkable pair whose
/// geometry crosses it, the vertices of those pairs and the grid points linked
/// to an edge with an end in it. So a walk search gives exact times as long as
/// every vertex it reaches lies in a loaded block, and snapping is exact when
/// every block within the link radius is loaded: `Network::access` checks both.
pub struct Blocks {
    pub lat0: i32,
    pub lon0: i32,
    pub dlat: i32,
    pub dlon: i32,
    pub nrow: i32,
    pub ncol: i32,
    /// This network's bit in a master network's member masks.
    pub member: u32,
    /// The store's `version` the walk graph handle was taken at.
    walk_version: u64,
}

/// The streets loaded so far, for every member network of a master network (the web version; one network alone
/// is a master of one; ticket #45 step 10): the blocks read, each pair once with its members' bits, the snapper and
/// the walk graph over them, the grid's linkage. A block holds every member's pairs and linkages, so whichever
/// member reads it, it is read once for all; each member snaps (`Snapper::find_split_member`), walks
/// (`WalkGraph::for_member`) and links points (`SharedGrid`) on its own.
pub struct StreetStore {
    pub snapper: Snapper,
    /// Blocks read whole.
    pub loaded: Vec<bool>,
    /// Blocks read, whole or for walks only: their pairs, the places of their corners and the grid's links, not in the
    /// snapper. A trip on foot all the way can take streets 9 km around, where nobody clicked: that is over half of a
    /// pair's memory. What needs a street itself (a click there, a walk drawn) asks for the whole block (`loaded`).
    walked: Vec<bool>,
    /// Pairs loaded, one bit each.
    pair_seen: Vec<u64>,
    n_pairs: usize,
    /// Loaded walkable pairs: (from, to, length_mm, walk flag forward, backward), and their member bits.
    pairs: Vec<(i32, i32, i32, i32, i32)>,
    masks: Vec<u8>,
    /// Grows as pairs are added.
    version: u64,
    /// The walk graph over `pairs`, as of `walk_version` (rebuilt by the first member to walk after pairs came).
    walk: WalkGraph,
    walk_version: u64,
    pub grid: SharedGrid,
    n_vertices: usize,
    sparse: bool,
}

impl StreetStore {
    pub fn new(n_vertices: usize, n_pairs: usize, n_points: usize, n_blocks: usize, sparse: bool) -> Result<Self, String> {
        Ok(StreetStore { snapper: Snapper::empty(n_vertices, n_pairs, sparse), loaded: vec![false; n_blocks],
                         walked: vec![false; n_blocks],
                         pair_seen: vec![0; n_pairs.div_ceil(64)], n_pairs, pairs: Vec::new(), masks: Vec::new(),
                         version: 0, walk: WalkGraph::from_master_pairs(&[], &[], n_vertices)?, walk_version: 0,
                         grid: SharedGrid::new(n_points), n_vertices, sparse })
    }

    /// Empties the store (garbage collection: the web version's street budget, worker.js): no block read, no pair,
    /// no linkage. The next clicks read their blocks again, with the same results (a walk is exact whatever was
    /// loaded before). The networks take the empty walk graph at their next `prepare`.
    pub fn reset(&mut self) -> Result<(), String> {
        self.snapper = Snapper::empty(self.n_vertices, self.n_pairs, self.sparse);
        self.loaded.fill(false);
        self.walked.fill(false);
        self.pair_seen.fill(0);
        self.pairs = Vec::new();
        self.masks = Vec::new();
        self.version += 1;
        self.walk = WalkGraph::from_master_pairs(&[], &[], self.n_vertices)?;
        self.walk_version = self.version;
        self.grid.clear();
        Ok(())
    }

    /// The walk graph as member `member` walks it (as of now: `Network::prepare` refreshes it).
    pub fn walk_for(&self, member: u32) -> WalkGraph {
        self.walk.for_member(member)
    }

    /// Grows as pairs are added (and at a reset).
    pub fn version(&self) -> u64 {
        self.version
    }

    /// Pairs loaded (the store's size, for a memory budget).
    pub fn n_pairs_loaded(&self) -> usize {
        self.pairs.len()
    }
}

/// The grid's linkage as a master network's members share it: per point the first linkage read and the members
/// whose it is (`mask`; 0: none read), and where another member's differs, that member's (`alt`). A member reads
/// `link` where its bit is in `mask`, else its entry in `alt`, else the point is unlinked for it (`patch`).
pub struct SharedGrid {
    pub link: Linkage,
    pub mask: Vec<u8>,
    pub alt: HashMap<u32, Vec<(u8, [i32; 6])>>,
}

impl SharedGrid {
    pub fn new(n_points: usize) -> Self {
        let un = vec![-1; n_points];
        SharedGrid { link: Linkage { edge: un.clone(), vertex0: un.clone(), vertex1: un.clone(), distance0_mm: un.clone(),
                                     distance1_mm: un.clone(), distance_to_edge_mm: un },
                     mask: vec![0; n_points], alt: HashMap::new() }
    }

    fn clear(&mut self) {
        let g = &mut self.link;
        for a in [&mut g.edge, &mut g.vertex0, &mut g.vertex1, &mut g.distance0_mm, &mut g.distance1_mm, &mut g.distance_to_edge_mm] {
            a.fill(-1);
        }
        self.mask.fill(0);
        self.alt = HashMap::new();
    }

    fn get(&self, p: usize) -> [i32; 6] {
        let l = &self.link;
        [l.edge[p], l.vertex0[p], l.vertex1[p], l.distance0_mm[p], l.distance1_mm[p], l.distance_to_edge_mm[p]]
    }

    /// Point `p` linked as `l` for the members in `mask` (a block's entry; the same point comes again in the
    /// blocks of its edge's two ends).
    fn insert(&mut self, p: usize, l: [i32; 6], mask: u8) {
        if self.mask[p] == 0 {
            let g = &mut self.link;
            [g.edge[p], g.vertex0[p], g.vertex1[p], g.distance0_mm[p], g.distance1_mm[p], g.distance_to_edge_mm[p]] = l;
            self.mask[p] = mask;
        } else if self.get(p) == l {
            self.mask[p] |= mask;
        } else {
            let alt = self.alt.entry(p as u32).or_default();
            match alt.iter_mut().find(|(_, a)| *a == l) {
                Some((m, _)) => *m |= mask,
                None => alt.push((mask, l)),
            }
        }
    }

    /// Point `p` as member `member` is linked to it (edge -1: not, or not read yet).
    fn of(&self, member: u32, p: usize) -> [i32; 6] {
        if (self.mask[p] >> member) & 1 == 1 {
            return self.get(p);
        }
        let other = self.alt.get(&(p as u32)).and_then(|v| v.iter().find(|(am, _)| (am >> member) & 1 == 1));
        other.map_or([-1; 6], |(_, l)| *l)
    }

    /// Member `member`'s direct times from `direct` (computed on `link`): the points where its linkage is another
    /// (`alt`) or none, recomputed.
    pub fn patch(&self, member: u32, direct: &mut [i32], vertex_times: &[i32], on_mm: i32, off_mm: i32,
                 origin: Option<OriginSplit>) {
        for (p, &m) in self.mask.iter().enumerate() {
            if m == 0 || (m >> member) & 1 == 1 {
                continue; // nobody's (unlinked on `link` too), or the member's
            }
            direct[p] = match self.alt.get(&(p as u32)).and_then(|v| v.iter().find(|(am, _)| (am >> member) & 1 == 1)) {
                Some((_, l)) => direct_time(l, vertex_times, on_mm, off_mm, origin),
                None => UNREACHED,
            };
        }
    }
}

/// Block file magic ("IDFB") and version.
pub const BLOCK_MAGIC: i32 = 0x4246_4449;
pub const BLOCK_VERSION: i32 = 3;

impl Blocks {
    pub fn new(grid: [i32; 6], member: u32) -> Self {
        let [lat0, lon0, dlat, dlon, nrow, ncol] = grid;
        // walk_version: older than any store's, so the first `prepare` takes the walk graph
        Blocks { lat0, lon0, dlat, dlon, nrow, ncol, member, walk_version: u64::MAX }
    }

    /// The walk graph handle was just taken at store version `v`.
    pub fn sync_walk(&mut self, v: u64) {
        self.walk_version = v;
    }

    fn row_col(&self, lat: i32, lon: i32) -> (i32, i32) {
        ((lat - self.lat0).div_euclid(self.dlat), (lon - self.lon0).div_euclid(self.dlon))
    }

    /// The block holding a fixed-point coordinate (None: outside the grid, no streets).
    pub fn of(&self, lat: i32, lon: i32) -> Option<u32> {
        let (r, c) = self.row_col(lat, lon);
        (0 <= r && r < self.nrow && 0 <= c && c < self.ncol).then_some((r * self.ncol + c) as u32)
    }

    /// Blocks meeting the fixed-point box [lat0, lat1] x [lon0, lon1].
    pub fn in_box(&self, lat0: i32, lat1: i32, lon0: i32, lon1: i32) -> Vec<u32> {
        let (r0, c0) = self.row_col(lat0, lon0);
        let (r1, c1) = self.row_col(lat1, lon1);
        let mut out = Vec::new();
        for r in r0.max(0)..=r1.min(self.nrow - 1) {
            for c in c0.max(0)..=c1.min(self.ncol - 1) {
                out.push((r * self.ncol + c) as u32);
            }
        }
        out
    }
}

/// Little-endian i32 reader over a block file.
struct Reader<'a> {
    b: &'a [u8],
    at: usize,
}

impl Reader<'_> {
    fn ints(&mut self, n: usize) -> Result<Vec<i32>, String> {
        let end = self.at + 4 * n;
        if end > self.b.len() {
            return Err("block file truncated".into());
        }
        let v = self.b[self.at..end].as_chunks::<4>().0.iter().map(|c| i32::from_le_bytes(*c)).collect();
        self.at = end;
        Ok(v)
    }

    /// Delta-coded ascending values.
    fn deltas(&mut self, n: usize) -> Result<Vec<i32>, String> {
        let mut v = self.ints(n)?;
        for i in 1..n {
            v[i] = v[i].wrapping_add(v[i - 1]);
        }
        Ok(v)
    }
}

/// The walk from an origin: access stops and seconds, walk-only seconds to every point; the
/// walk's seconds to every street vertex and where the origin was linked (finer isochrones).
pub struct Access {
    pub stops: Vec<i32>,
    pub secs: Vec<i32>,
    pub direct: Vec<i32>,
    pub vertex_times: Vec<i32>,
    pub origin: OriginSplit,
}

/// What the walk from an origin reads, borrowed: a `Network`'s own parts, or the live server's
/// bundle objects (idf_raptor.Snapper, WalkGraph, Egress).
pub struct Streets<'a> {
    pub settings: &'a Settings,
    pub snapper: &'a Snapper,
    /// The network's bit when the snapper holds a master network's pairs (`StreetStore`); None: all its own.
    pub member: Option<u32>,
    pub walk: &'a WalkGraph,
    /// Street vertex of each stop with one (-1: none), and that stop.
    pub stop_vertex: &'a [i32],
    pub stop: &'a [i32],
    pub grid: &'a Linkage,
    /// A master's shared grid linkage (with `member`): the member's own where it differs from `grid`.
    pub shared_grid: Option<&'a SharedGrid>,
    pub entrances: Option<(&'a Linkage, &'a Pathways)>,
}

impl Streets<'_> {
    /// How point `p` of the grid is linked to the streets: edge (-1: not), vertex0, vertex1, distance0, distance1, distance
    /// to the edge.
    pub(crate) fn link(&self, p: usize) -> [i32; 6] {
        if let (Some(g), Some(m)) = (self.shared_grid, self.member) {
            return g.of(m, p);
        }
        let g = self.grid;
        [g.edge[p], g.vertex0[p], g.vertex1[p], g.distance0_mm[p], g.distance1_mm[p], g.distance_to_edge_mm[p]]
    }
}

/// The walk search from a snapped origin, before it is cut to the limits: seconds to every
/// vertex, R5's two initial states, and the split.
pub struct OriginWalk {
    pub all: Vec<i32>,
    pub initial: Vec<(i32, i32)>,
    pub split: crate::snap::Split,
}

/// Walking limit of access and direct legs (uniform), seconds.
pub fn walk_limit_s(s: &Settings) -> i32 {
    (s.max_trip_min * 60).min(s.max_walk_min * 60)
}

/// R5's two initial states from a snapped origin: the ends of its edge, and the seconds to each.
pub fn walk_seeds(s: &Settings, sp: &crate::snap::Split) -> [(i32, i32); 2] {
    let secs = |mm: i32| sp.distance_to_edge_mm / s.off_mm + (((mm / 1000) as f32) / s.walk_speed_mode) as i32;
    [(sp.vertex1, secs(sp.distance1_mm)), (sp.vertex0, secs(sp.distance0_mm))]
}

/// The origin snapped to the streets (findSplit), then walked (engine.walk_from_split); None
/// when it can't be linked.
pub fn origin_walk(st: &Streets, lat: f64, lon: f64) -> Option<OriginWalk> {
    origin_walk_with(st, lat, lon, None).map(|(w, _)| w)
}

/// `origin_walk`, and with `trace` (where the vertices are) its search's trace (streets::walk_times_traced): the trip
/// detail's (ticket #75).
pub fn origin_walk_with<'a>(st: &Streets, lat: f64, lon: f64, trace: Option<crate::streets::Place<'a>>)
                            -> Option<(OriginWalk, Option<crate::streets::WalkTrace<'a>>)> {
    let sp = st.snapper.find_split_member(lat, lon, LINK_RADIUS_M, st.member)?;
    let s = st.settings;
    let limit = walk_limit_s(s);
    let speed = s.walk_speed_mode;
    let seeds = walk_seeds(s, &sp);
    let [(_, t1), (_, t0)] = seeds;
    let mut initial = vec![(sp.vertex0, t0)];
    if sp.vertex1 == sp.vertex0 {
        initial[0].1 = t0.min(t1); // initial[v1] = min(t1, initial.get(v1, t1))
    } else {
        initial.push((sp.vertex1, t1));
    }
    let lim = if limit > 0 { limit } else { i32::MAX };
    let (all, tr) = match trace {
        Some(place) => {
            let (a, t) = crate::streets::walk_times_traced(st.walk, &seeds, speed, lim, place);
            (a, Some(t))
        }
        None => (walk_times(st.walk, &seeds, speed, lim), None),
    };
    Some((OriginWalk { all, initial, split: sp }, tr))
}

/// Access stops and direct times from an origin's walk (engine.reached_stops, cut_vertex_times,
/// the entrance pathways, the grid's direct times).
pub fn access_from_walk(st: &Streets, w: OriginWalk) -> Access {
    let s = st.settings;
    let limit = walk_limit_s(s);
    let OriginWalk { all, initial, split } = w;
    // engine.reached_stops: a stop without a street (-1) is not walked to (StreetRouter.getReachedStops)
    let (mut stops, mut secs) = (Vec::new(), Vec::new());
    for (&v, &stp) in st.stop_vertex.iter().zip(st.stop) {
        if v < 0 {
            continue;
        }
        let t = all[v as usize];
        if t != UNREACHED && t < limit {
            stops.push(stp);
            secs.push(t);
        }
    }
    // engine.cut_vertex_times, in the walk's own array (one array over the region's vertices, not two: ticket #41)
    let reached_all = all.iter().filter(|&&t| t != UNREACHED).count();
    let mut vt = all;
    for t in vt.iter_mut() {
        if *t >= limit {
            *t = UNREACHED;
        }
    }
    let reached_cut = vt.iter().filter(|&&t| t != UNREACHED).count();
    if reached_all != reached_cut {
        for &(v, t) in &initial {
            if vt[v as usize] == UNREACHED {
                vt[v as usize] = t;
            }
        }
    }
    let sp = &split;
    let origin = OriginSplit { edge: sp.edge, distance0_mm: sp.distance0_mm, distance_to_edge_mm: sp.distance_to_edge_mm };
    if let Some((link, pw)) = st.entrances {
        let to_entrance = direct_times(link, &vt, s.walk_mm, s.off_mm, Some(origin));
        (stops, secs) = access_through(&stops, &secs, &to_entrance, s.off_mm, limit, pw);
    }
    let mut direct = direct_times(st.grid, &vt, s.walk_mm, s.off_mm, Some(origin));
    if let (Some(g), Some(m)) = (st.shared_grid, st.member) {
        g.patch(m, &mut direct, &vt, s.walk_mm, s.off_mm, Some(origin));
    }
    Access { stops, secs, direct, vertex_times: vt, origin }
}

// ---- the walks of a journey, read from the engine (the trip detail, ticket #75: observability) ---------------------

/// The access walk the engine found from a click to `stop`, its walk all the way to a grid point, or the walk at the end,
/// read from its own searches (origin_walk_with's trace, on_foot.rs `way`, doors.rs `stop_median_walk`) and choices
/// (access_through_with's entrance, direct_time_end's edge end): coords (lat, lon) along the streets it walked; `total` the
/// engine's seconds (Access.secs for the stop, Access.direct for the grid point); `street` the part to the street point
/// (to_entrance or the vertex time, plus the link); `station_s` the pathway's seconds; `entrance` the one taken (-1: none).
#[derive(Debug)]
pub struct WalkLeg {
    pub coords: Vec<(f64, f64)>,
    pub total: i32,
    pub street: i32,
    pub station_s: i32,
    pub entrance: i32,
}

/// The street vertex of `stop` (-1: none).
fn stop_vertex(st: &Streets, stop: i32) -> i32 {
    st.stop.iter().position(|&x| x == stop).map_or(-1, |i| st.stop_vertex[i])
}

/// The walk at the end, drawn: `path`, the streets the egress table's own search walked (doors.rs `stop_median_walk`),
/// from the stop (its first vertex) or, through a station's exit, from there (`from`), to the cell's sample point `to`.
/// Points (lat, lon), linked to the streets as the table's were (`member`: a master network's). None: not linked.
pub fn end_coords(snapper: &crate::snap::Snapper, member: Option<u32>, walk: &WalkGraph, from: Option<(f64, f64)>, path: &[u32],
                  to: (f64, f64)) -> Option<Vec<(f64, f64)>> {
    let onto = |(lat, lon): (f64, f64), v: u32| {
        let split = snapper.find_split_member(lat, lon, crate::snap::LINK_RADIUS_METERS, member)?;
        let mut c = vec![(lat, lon)];
        c.extend(snapper.split_to_vertex(&split, v as i32));
        Some(c)
    };
    let mut coords = match from {
        Some(p) => onto(p, *path.first()?)?,
        None => Vec::new(),
    };
    coords.extend(snapper.path_coords(member, walk, path).into_iter().skip(from.is_some() as usize));
    coords.extend(onto(to, *path.last()?)?.into_iter().rev().skip(1));
    Some(coords)
}

/// `path`: the street vertices walked from the click. None, or none of them: along the click's own street.
fn leg_coords(st: &Streets, lat: f64, lon: f64, split: &crate::snap::Split, path: Option<Vec<u32>>) -> Vec<(f64, f64)> {
    let mut coords = vec![(lat, lon)];
    match path.filter(|vs| !vs.is_empty()) {
        Some(vs) => {
            coords.extend(st.snapper.split_to_vertex(split, vs[0] as i32));
            coords.extend(st.snapper.path_coords(st.member, st.walk, &vs).into_iter().skip(1));
        }
        None => coords.push((split.fixed_lat as f64 / 1e7, split.fixed_lon as f64 / 1e7)),  // along the click's edge
    }
    coords
}

pub fn access_leg(st: &Streets, lat: f64, lon: f64, stop: i32) -> Option<WalkLeg> {
    let s = st.settings;
    let place = |v: u32| st.snapper.vertex(v as usize);
    let (w, tr) = origin_walk_with(st, lat, lon, Some(&place))?;
    let (tr, split) = (tr?, w.split.clone());
    let path = |end: i32| (end >= 0).then(|| tr.path_to(end as usize)).flatten();
    let acc = access_from_walk(st, w);  // the engine's own access
    let k = acc.stops.iter().position(|&x| x == stop)?;
    let total = acc.secs[k];
    if let Some((link, pw)) = st.entrances.filter(|(_, pw)| pw.station_stops.binary_search(&stop).is_ok()) {
        // the engine's entrance for this stop: access_through on the engine's to_entrance, as access_from_walk runs it
        let to_entrance = direct_times(link, &acc.vertex_times, s.walk_mm, s.off_mm, Some(acc.origin));
        let mut chosen = Vec::new();
        access_through_with(&[], &[], &to_entrance, s.off_mm, walk_limit_s(s), pw, Some(&mut chosen));
        let row = *chosen.get(stop as usize)?;
        if row < 0 {
            return None;
        }
        let e = pw.entrance[row as usize] as usize;
        let l = [link.edge[e], link.vertex0[e], link.vertex1[e], link.distance0_mm[e], link.distance1_mm[e],
                 link.distance_to_edge_mm[e]];
        let (te, end) = crate::propagation::direct_time_end(&l, &acc.vertex_times, s.walk_mm, s.off_mm, Some(acc.origin));
        let station_s = pw.mm[row as usize].div_euclid(s.off_mm as i64) as i32;
        return Some(WalkLeg { coords: leg_coords(st, lat, lon, &split, path(end)), total, street: te, station_s, entrance: e as i32 });
    }
    let v = stop_vertex(st, stop);
    Some(WalkLeg { coords: leg_coords(st, lat, lon, &split, path(v)), total, street: total, station_s: 0, entrance: -1 })
}

/// The walk all the way to the one grid point of `to`, up to the trip's limit (on_foot.rs `way`). None: no such walk. Err:
/// where the streets are missing (`faster_on_foot`).
pub fn direct_leg(st: &Streets, lat: f64, lon: f64, to: &Places, loaded: impl Fn((i32, i32)) -> bool)
                  -> Result<Option<WalkLeg>, Vec<(i32, i32)>> {
    let Some((total, path)) = crate::on_foot::way(st, to, (lat, lon), &mut Default::default(), loaded)? else { return Ok(None) };
    let split = st.snapper.find_split_member(lat, lon, LINK_RADIUS_M, st.member).expect("walked from");
    Ok(Some(WalkLeg { coords: leg_coords(st, lat, lon, &split, Some(path)), total, street: total, station_s: 0, entrance: -1 }))
}

/// The request of a departure at `from_time` (the window, the limits) under `s`.
pub fn request(s: &Settings, from_time: i32) -> Request {
    Request {
        from_time,
        to_time: from_time + s.window_min * 60,
        max_rides: s.max_rides,
        max_trip_duration_minutes: s.max_trip_min,
        walk_speed_mm_per_s: s.off_mm,
        max_walk_time_minutes: s.max_walk_min,
        board_wait_sec: s.board_wait_sec,
    }
}

/// The transit search from an origin's access (R5's, one core, every `s.step_s` seconds): seconds per stop and
/// departure (what propagation reads). `pattern_tags`: with each arrival's line tag (`Worker::with_tags`; per pattern a
/// heavy line's id or -1).
pub fn stop_times(s: &Settings, transit: &Transit, acc: &Access, from_time: i32, pattern_tags: Option<&[i32]>) -> StopRows {
    let request = request(s, from_time);
    if acc.stops.is_empty() {
        let n_it = ((request.to_time - request.from_time) / s.step_s) as usize;
        return if pattern_tags.is_some() { StopRows::tagged(n_it, transit.n_stops) } else { StopRows::new(n_it, transit.n_stops) };
    }
    let mut w = Worker::new(transit, request, &acc.stops, &acc.secs).with_step(s.step_s);
    if let Some(t) = pattern_tags {
        w = w.with_tags(t);
    }
    w.route_rows()
}

fn params(s: &Settings) -> PropagationParams {
    PropagationParams { speed_mm_per_s: s.walk_mm, egress_limit_s: s.max_walk_min * 60,
                        max_travel_time_s: s.max_trip_min * 60 }
}

/// Bundle.travel_times on the CPU: whole minutes to every point at the first percentile, UNREACHED kept. The browser's
/// (`Network`) and the live server's (idf_raptor.Query) one code path.
pub fn travel_times<E: Egress + ?Sized>(s: &Settings, egress: &E, acc: &Access, stop_times: &StopRows) -> Vec<i32> {
    travel_times_on(1, s, egress, acc, stop_times)
}

/// `travel_times` with the propagation on `n_threads` threads (the live server's CPU clicks, a burst: ticket #46).
pub fn travel_times_on<E: Egress + ?Sized>(n_threads: usize, s: &Settings, egress: &E, acc: &Access, stop_times: &StopRows)
                                           -> Vec<i32> {
    propagate_rows(n_threads, egress, stop_times, &acc.direct, params(s), &s.percentiles).swap_remove(0)
}

/// `travel_times` for a timed departure: minutes by rank ([rank][point], one byte, 255 not reached) and each point's
/// trip count (propagation::propagate_timed_by_stop).
pub fn travel_times_timed<E: Egress + ?Sized>(s: &Settings, egress: &E, acc: &Access, stop_times: &StopRows) -> (Vec<u8>, Vec<u8>) {
    crate::propagation::propagate_timed_by_stop(egress, &stop_times.by_stop(), stop_times.n_it(), stop_times.n_stops(), &acc.direct,
                                                params(s))
}

/// What is amiss with a leg's walk (`Route::parts`): the time shown is not the one the engine's tables give
/// (`breakdown`; ticket #77).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum WalkIssue {
    /// No walk found (to the first stop, or between a change's two stops): shown as 0, its time within the wait.
    NotFound,
    /// The walk's own seconds, longer than the time there was before the vehicle left: shown shortened to fit.
    Cut(i32),
}

/// A hover route: the journey of the departure minute giving the median.
#[derive(Debug, Default)]
pub struct Route {
    /// Whole minutes (None: not reached).
    pub minutes: Option<i32>,
    pub departure_s: i32,
    pub walk_only: bool,
    /// Whether the journey takes the very time the map counts for this departure (`map_s` when not).
    pub exact: Option<bool>,
    /// (pattern, boarding stop, alighting stop, board time, alight time), in order.
    pub legs: Vec<[i32; 5]>,
    /// Per leg, seconds: the walk to its boarding stop (the access walk, then the change's), the wait there, the ride
    /// (`breakdown`). Empty when not computed.
    pub parts: Vec<[i32; 3]>,
    /// The walk from the last stop to the point, seconds.
    pub egress_s: Option<i32>,
    /// The walks of `parts` that aren't the engine's own as they are, by leg (none expected).
    pub issues: Vec<(usize, WalkIssue)>,
    /// `route_minute`, `exact` false: the seconds the map counts for this departure (its window's search), the
    /// journey's own time being another (a search of this minute alone).
    pub map_s: Option<i32>,
    /// The trip detail's journeys (`routes_all`, `rider_routes`): the seconds the map counts for this departure, whatever the journey's
    /// own. None: not reached.
    pub counted_s: Option<i32>,
    /// `rider_routes`: the map's time, but not one of the timed rider's trips: showing up at that minute is quicker than their
    /// median (rider::rider_pick_keep's cap).
    pub at_random: bool,
}

/// The walk between two stops at a change, seconds: none at the same stop, else the shortest transfer the search
/// takes (paths.rs doTransfers: IDFM's declared ones, the street ones under the walking limit). None: not found.
pub fn change_walk(transit: &Transit, request: &Request, from: usize, to: usize) -> Option<i32> {
    if from == to {
        return Some(0);
    }
    let walk_mm = request.walk_speed_mm_per_s;
    let max_walk_mm = walk_mm.wrapping_mul(request.max_walk_time_minutes.wrapping_mul(60));
    let (ga, sa) = (transit.gtfs_transfer_offsets[from], transit.street_transfer_offsets[from]);
    let gtfs = &transit.gtfs_transfers[ga..transit.gtfs_transfer_offsets[from + 1]];
    let street = &transit.street_transfers[sa..transit.street_transfer_offsets[from + 1]];
    let a = gtfs.chunks(2).enumerate()
        .filter(|&(j, c)| c[0] as usize == to && transit.gtfs_transfer_ok(ga / 2 + j))
        .map(|(_, c)| c[1]);
    let b = street.chunks(2).enumerate()
        .filter(|&(j, c)| c[0] as usize == to && c[1] < max_walk_mm && transit.street_transfer_ok(sa / 2 + j))
        .map(|(_, c)| c[1] / walk_mm);
    a.chain(b).min()
}

/// The hover route's times leg by leg (the user, 2026-12-23: walk, wait and ride): the walk to each boarding stop
/// (the access walk to the first, `acc_stops`/`acc_secs`, then each change's, `change_walk`), the wait there until
/// the vehicle leaves (the board wait and any margin included), the ride, then the walk at the end (`egress_s`).
/// Read from the route's own times: the parts and the end walk add up to its arrival less its departure. So a walk not
/// found (0 shown) or longer than the time there was (shortened to it, a wait of 0) can't be seen in the sum: neither
/// is expected, both are kept in `issues`.
pub fn breakdown(transit: &Transit, request: &Request, acc_stops: &[i32], acc_secs: &[i32], r: &mut Route,
                 egress_s: i32) {
    r.parts.clear();
    r.issues.clear();
    let mut at = r.departure_s;
    for (i, leg) in r.legs.iter().enumerate() {
        let board = leg[1] as usize;
        let found = if i == 0 {
            acc_stops.iter().position(|&st| st as usize == board).map(|k| acc_secs[k])
        } else {
            change_walk(transit, request, r.legs[i - 1][2] as usize, board)
        };
        let there_was = leg[3] - at;
        let walk = match found {
            None => {
                r.issues.push((i, WalkIssue::NotFound));
                0
            }
            Some(w) if w > there_was => {
                r.issues.push((i, WalkIssue::Cut(w)));
                there_was.max(0)
            }
            Some(w) => w,
        };
        r.parts.push([walk, there_was - walk, leg[4] - leg[3]]);
        at = leg[4];
    }
    r.egress_s = Some(egress_s);
}

impl Network {
    pub fn request(&self, from_time: i32) -> Request {
        request(&self.settings, from_time)
    }

    /// The network's parts the walk reads, with its street store (borrowed from `streets`).
    pub fn streets_in<'a>(&'a self, store: &'a StreetStore) -> Streets<'a> {
        Streets {
            settings: &self.settings,
            snapper: &store.snapper,
            member: self.blocks.as_ref().map(|b| b.member),
            walk: &self.walk,
            stop_vertex: &self.stop_vertex,
            stop: &self.stop,
            grid: &store.grid.link,
            shared_grid: Some(&store.grid),
            entrances: self.entrances.as_ref().map(|(l, p)| (l, p)),
        }
    }

    /// Adds a street block (the file format static_site.py `_block` writes, gunzipped; empty: a block without streets).
    /// `for_walks`: what a walk takes only (`StreetStore::walked`).
    pub fn add_block(&mut self, block: u32, bytes: &[u8], for_walks: bool) -> Result<(), String> {
        let bl = self.blocks.as_mut().ok_or("this network has all its streets")?;
        let mut store = self.streets.borrow_mut();
        if block as usize >= store.loaded.len() {
            return Err(format!("no block {block}"));
        }
        let walked = store.walked[block as usize];
        if store.loaded[block as usize] || (for_walks && walked) {
            return Ok(());  // read for another member of the master: everyone's pairs and linkages are in
        }
        if !bytes.is_empty() {
            let mut r = Reader { b: bytes, at: 0 };
            let h = r.ints(8)?;
            // coordinates (vertices, geometry) in units of `step` fixed degrees, from the
            // block's corner rounded down to a multiple of it: every block gives a vertex
            // the same position (step 1: exact; static_site.py master_blocks)
            let [magic, version, id, nv, np, ng, nc, step] = h[..] else { unreachable!() };
            if magic != BLOCK_MAGIC || version != BLOCK_VERSION || id != block as i32 || step < 1 {
                return Err(format!("block {block}: bad header"));
            }
            let (nv, np, ng, nc) = (nv as usize, np as usize, ng as usize, nc as usize);
            let (olat, olon) = (bl.lat0 + (block as i32 / bl.ncol) * bl.dlat, bl.lon0 + (block as i32 % bl.ncol) * bl.dlon);
            let (olat, olon) = (olat.div_euclid(step), olon.div_euclid(step));
            let v = r.deltas(nv)?;
            let (vlat, vlon) = (r.ints(nv)?, r.ints(nv)?);
            let p = r.deltas(np)?;
            let (pfrom, pto, plen) = (r.ints(np)?, r.ints(np)?, r.ints(np)?);
            let pf = r.ints(2 * np)?;
            let pwf = r.ints(2 * np)?;
            let pg = r.ints(np)?;
            let mut g = r.ints(ng)?;
            let c = r.deltas(nc)?;
            let link: Vec<Vec<i32>> = (0..6).map(|_| r.ints(nc)).collect::<Result<_, _>>()?;
            // member masks: a master network's pairs and grid linkages belong to some members only
            let (pmask, cmask) = (r.ints(np)?, r.ints(nc)?);
            if r.at != bytes.len() || v.iter().any(|&x| x < 0 || x as usize >= self.n_vertices)
                || p.iter().any(|&x| x < 0)
                || c.iter().any(|&x| x < 0 || x as usize >= self.n_points)
                || pmask.iter().chain(&cmask).any(|&m| !(0..=255).contains(&m))
                || pfrom.iter().chain(&pto).any(|&x| x < 0 || x as usize >= nv)
                || pg.iter().any(|&x| x < 0) || pg.iter().map(|&x| x as usize).sum::<usize>() != ng
            {
                return Err(format!("block {block}: inconsistent"));
            }
            if p.iter().any(|&x| x as usize >= store.n_pairs) {
                return Err(format!("block {block}: a pair beyond the store's"));
            }
            for (i, &vx) in v.iter().enumerate() {
                store.snapper.set_vertex(vx as usize, (olat + vlat[i]) * step, (olon + vlon[i]) * step);
            }
            for (k, x) in g.iter_mut().enumerate() {
                *x = (*x + if k % 2 == 0 { olat } else { olon }) * step;
            }
            // every member's pairs, each once: the other members' are skipped by their bits (snapping, walk graph)
            let mut at = 0;
            for i in 0..np {
                let n = pg[i] as usize;
                let pair = p[i] as usize;
                let new = store.pair_seen[pair >> 6] & (1 << (pair & 63)) == 0;
                let (a, b, mask) = (v[pfrom[i] as usize], v[pto[i] as usize], pmask[i] as u8);
                if !for_walks && (new || !store.snapper.has(pair)) {
                    store.snapper.add_member(pair, a, b, plen[i], pf[2 * i], pf[2 * i + 1], &g[at..at + n], mask);
                }
                if new {
                    store.pair_seen[pair >> 6] |= 1 << (pair & 63);
                    store.pairs.push((a, b, plen[i], pwf[2 * i], pwf[2 * i + 1]));
                    store.masks.push(mask);
                    store.version += 1;
                }
                at += n;
            }
            // every member's linkages: each reads its own (SharedGrid)
            for (i, &cell) in c.iter().enumerate().filter(|_| !walked) {
                let l = [link[0][i], link[1][i], link[2][i], link[3][i], link[4][i], link[5][i]];
                store.grid.insert(cell as usize, l, cmask[i] as u8);
            }
        }
        store.loaded[block as usize] = !for_walks;
        store.walked[block as usize] = true;
        Ok(())
    }

    /// After pairs were added to the store (by this network or another member): the store's walk graph rebuilt
    /// once for all, and this network's handle on it.
    pub fn prepare(&mut self) -> Result<(), String> {
        if let Some(bl) = self.blocks.as_mut() {
            let mut store = self.streets.borrow_mut();
            if store.walk_version != store.version {
                // the graph before goes first, not both at once (~20 MB of the web engine's peak with a long walk's streets)
                let none = WalkGraph::from_master_pairs(&[], &[], 0)?;
                (store.walk, self.walk) = (none.clone(), none);
                let g = WalkGraph::from_master_pairs(&store.pairs, &store.masks, self.n_vertices)?;
                store.walk = g;
                store.walk_version = store.version;
            }
            if bl.walk_version != store.version {
                self.walk = store.walk.for_member(bl.member);
                bl.walk_version = store.version;
            }
        }
        Ok(())
    }

    /// Street blocks the snapping at (lat, lon) needs that aren't loaded.
    fn missing_for_snap(&self, lat: f64, lon: f64) -> Vec<u32> {
        let Some(bl) = &self.blocks else { return Vec::new() };
        // Split.find's envelope: radii in fixed degrees (lon / cosLat), plus a margin
        let r_lat = (LINK_RADIUS_M / 111111.111 * 1e7) as i32 + 1000;
        let r_lon = (r_lat as f64 / crate::snap::cos_lat(lat).unwrap_or(0.5).max(0.1)) as i32 + 1000;
        let (fl, fo) = ((lat * 1e7) as i32, (lon * 1e7) as i32);
        let store = self.streets.borrow();
        bl.in_box(fl - r_lat, fl + r_lat, fo - r_lon, fo + r_lon).into_iter().filter(|&b| !store.loaded[b as usize]).collect()
    }

    /// The walk from an origin (`origin_walk`, `access_from_walk`): Ok(None) when it can't be
    /// linked; Err(blocks) when streets loaded block by block are missing some it needs (load
    /// them and ask again: the walk may then reach further blocks).
    pub fn access(&self, lat: f64, lon: f64) -> Result<Option<Access>, Vec<u32>> {
        let missing = self.missing_for_snap(lat, lon);
        if !missing.is_empty() {
            return Err(missing);
        }
        let store = self.streets.borrow();
        let st = self.streets_in(&store);
        let Some(w) = origin_walk(&st, lat, lon) else { return Ok(None) };
        if let Some(bl) = &self.blocks {
            let missing: BTreeSet<u32> = w.all.iter().enumerate()
                .filter(|(_, &t)| t != UNREACHED)
                .filter_map(|(v, _)| {
                    let (la, lo) = store.snapper.vertex(v);
                    bl.of(la, lo).filter(|&b| !store.loaded[b as usize])
                })
                .collect();
            if !missing.is_empty() {
                return Err(missing.into_iter().collect());
            }
        }
        Ok(Some(access_from_walk(&st, w)))
    }

    /// The points of `to` reached sooner on foot all the way than in `minutes`, and the walk's seconds (on_foot.rs): Err(blocks)
    /// as `access`, after which a click's streets are loaded, but for walks only (`add_block`). Empty when the origin can't be
    /// linked. `now`: gives up at once when a point to look for lies in a block that isn't loaded.
    pub fn faster_on_foot(&self, lat: f64, lon: f64, to: &Places, minutes: &[u8], now: bool) -> Result<Vec<(u32, i32)>, Vec<u32>> {
        let store = self.streets.borrow();
        let loaded = |at| self.missing(&store.walked, at).is_none();
        crate::on_foot::faster_on_foot(&self.streets_in(&store), None, to, (lat, lon), minutes, &mut Default::default(), now, loaded)
            .map(Option::unwrap_or_default).map_err(|at| self.blocks_of(&store.walked, at))
    }

    /// The block of a place whose streets aren't in: `read`, whole (`StreetStore::loaded`) or for walks (`walked`).
    fn missing(&self, read: &[bool], (la, lo): (i32, i32)) -> Option<u32> {
        self.blocks.as_ref().and_then(|bl| bl.of(la, lo)).filter(|&b| !read[b as usize])
    }

    /// The blocks to load for these places.
    fn blocks_of(&self, read: &[bool], at: Vec<(i32, i32)>) -> Vec<u32> {
        at.into_iter().filter_map(|p| self.missing(read, p)).collect::<BTreeSet<u32>>().into_iter().collect()
    }

    /// Grid point `cell` alone, linked as the network has it. `grid`: where the grid's points are.
    fn only(&self, grid: &Places, cell: usize) -> Places {
        let store = self.streets.borrow();
        let link = self.streets_in(&store).link(cell);
        grid.only(cell, link)
    }

    // ---- the trip detail in the browser (ticket #75) ----

    /// Every departure minute's journey to point `cell` (`routes_all`) and the map's index among them, a walk of any length
    /// counted where it is the faster: looked for only when it could be, by the slowest departure (on_foot.rs). Err(blocks)
    /// as `faster_on_foot`.
    #[allow(clippy::too_many_arguments)]
    pub fn detail(&self, transit: &Transit, acc: &Access, stop_times: &StopRows, (lat, lon): (f64, f64), from_time: i32, cell: usize,
                  grid: &Places) -> Result<(Vec<Route>, usize), Vec<u32>> {
        let s = &self.settings;
        let slowest = cell_minutes(s, &self.egress, acc.direct[cell], stop_times, cell).per_minute.into_iter().max();
        // a walk under the end of its minute may be the sooner by seconds: the minute after it
        let minutes = slowest.map_or(255, |t| if t < UNREACHED as i64 { (t / 60 + 1).min(254) as u8 } else { 255 });
        let walk = self.faster_on_foot(lat, lon, &self.only(grid, cell), &[minutes], false)?.first().map_or(UNREACHED, |w| w.1);
        Ok(routes_all(s, &self.egress, transit, &acc.stops, &acc.secs, acc.direct[cell].min(walk), stop_times,
                      self.request(from_time), cell))
    }

    /// `detail` for the timed rider: its trips (`rider_routes`), and the walk all the way when the map shows it (`or_on_foot`).
    #[allow(clippy::too_many_arguments)]
    pub fn rider_detail(&self, transit: &Transit, planner: &Planner, acc: &Access, rt: &RiderTimes, (lat, lon): (f64, f64),
                        from_time: i32, cell: usize, grid: &Places, keep: usize) -> Result<(Vec<Route>, usize), Vec<u32>> {
        let (s, direct) = (&self.settings, acc.direct[cell]);
        let map = rider_route(s, &self.egress, transit, planner, &acc.stops, &acc.secs, direct, rt, from_time, cell, keep);
        let minutes = map.minutes.map_or(u8::MAX, |m| m.clamp(0, 254) as u8);
        let walk = self.faster_on_foot(lat, lon, &self.only(grid, cell), &[minutes], false)?.first().map(|w| w.1);
        let trips = rider_routes(s, &self.egress, transit, planner, &acc.stops, &acc.secs, direct, rt, from_time, cell, keep);
        Ok(match walk {
            Some(secs) => routes_or_walk(trips, from_time, secs),
            None => trips,
        })
    }

    /// The walk from a click to `stop`, its streets loaded (`access_leg`).
    pub fn walk_in(&self, lat: f64, lon: f64, stop: i32) -> Option<WalkLeg> {
        let store = self.streets.borrow();
        let st = self.streets_in(&store);
        access_leg(&st, lat, lon, stop)
    }

    /// The walk all the way to point `cell` (`direct_leg`), drawn: Err(blocks) as `access`, whole ones.
    pub fn walk_all(&self, lat: f64, lon: f64, cell: usize, grid: &Places) -> Result<Option<WalkLeg>, Vec<u32>> {
        let to = self.only(grid, cell);
        let store = self.streets.borrow();
        let st = self.streets_in(&store);
        direct_leg(&st, lat, lon, &to, |at| self.missing(&store.loaded, at).is_none()).map_err(|at| self.blocks_of(&store.loaded, at))
    }

    /// The walk at the end, from `stop` to `cell`: the egress table's entry with the walk its build found for it (doors.rs
    /// `stop_median_walk`), to the cell's sample point at the median (`points`: all of them, latitudes and longitudes). `ways`:
    /// the stop's ways out, each an entrance (its index, where it is) and its mm. None: no entry. Err(blocks): the streets
    /// that a walk no longer than the entry's can take.
    pub fn walk_out(&self, stop: i32, cell: usize, points: (&[f64], &[f64]), ways: &[(usize, (f64, f64), i64)])
                    -> Result<Option<WalkLeg>, Vec<u32>> {
        let s = &self.settings;
        let Some(secs) = self.egress.range(cell).find(|&k| self.egress.stop(k) == stop as usize && self.egress.member(k))
            .map(|k| self.egress.secs(k, s.walk_mm)) else { return Ok(None) };
        let store = self.streets.borrow();
        let around = |metres: f64| -> Vec<u32> {
            let Some(bl) = &self.blocks else { return Vec::new() };
            let bx = crate::fine::fixed_box(points.0.iter().map(|y| y * 1e7), points.1.iter().map(|x| x * 1e7), metres);
            bx.map_or(Vec::new(), |b| bl.in_box(b[0], b[1], b[2], b[3])).into_iter().filter(|&b| !store.loaded[b as usize]).collect()
        };
        // the entry's walk to the least far half of the points stays within its length of them. 5 s more: the published
        // table's roundings (static_site.py ROUNDED)
        let reach = (secs + 5) as f64 * s.walk_mm as f64 / 1000.0 * 1.01;
        let missing = around(reach.max(crate::snap::INITIAL_LINK_RADIUS_METERS) + 100.0);
        if !missing.is_empty() {
            return Err(missing);
        }
        let st = self.streets_in(&store);
        // the points as the table's build has them (doors.py `samples`): those by a street if any is, else all that are linked
        let split = |i: usize, radius: f64| st.snapper.find_split_member(points.0[i], points.1[i], radius, st.member);
        let all = |radius: f64| (0..points.0.len()).filter_map(|i| Some((i, split(i, radius)?))).collect::<Vec<_>>();
        let mut linked = all(crate::snap::INITIAL_LINK_RADIUS_METERS);
        let near = |p: &(usize, crate::snap::Split)| p.1.distance_to_edge_mm <= crate::doors::MAX_DTE_MM;
        if linked.iter().any(near) {
            linked.retain(near);
        } else {
            let missing = around(LINK_RADIUS_M + 100.0);
            if !missing.is_empty() {
                return Err(missing);
            }
            linked = all(LINK_RADIUS_M);
        }
        let col = |f: fn(&crate::snap::Split) -> i32| linked.iter().map(|p| f(&p.1)).collect::<Vec<i32>>();
        let (v0, v1, d0, d1, dte) = (col(|p| p.vertex0), col(|p| p.vertex1), col(|p| p.distance0_mm), col(|p| p.distance1_mm),
                                     col(|p| p.distance_to_edge_mm));
        let (lat, lon): (Vec<f64>, Vec<f64>) = linked.iter().map(|p| (points.0[p.0], points.1[p.0])).unzip();
        let pts = crate::doors::CellPoints { v0: &v0, v1: &v1, d0: &d0, d1: &d1, dte: &dte };
        // the stop's ways out, as fine.rs has a station's exits
        let exits = st.entrances.filter(|_| !ways.is_empty()).map(|(l, _)| {
            let col = |a: &[i32]| ways.iter().map(|w| a[w.0]).collect::<Vec<i32>>();
            ([col(&l.edge), col(&l.vertex0), col(&l.vertex1), col(&l.distance0_mm), col(&l.distance1_mm), col(&l.distance_to_edge_mm)],
             (0..=ways.len()).collect::<Vec<usize>>(), vec![stop; ways.len()], ways.iter().map(|w| w.2).collect::<Vec<i64>>())
        });
        let exits = exits.as_ref().map(|([e, a, b, c0, c1, t], offsets, stops, mm)| crate::fine::Exits {
            edge: e, v0: a, v1: b, d0: c0, d1: c1, dte: t, offsets, stops, mm });
        let vertex = stop_vertex(&st, stop);
        let env = if vertex < 0 { [0.0; 4] } else { let (a, b) = st.snapper.vertex(vertex as usize); crate::fine::stop_envelope(a, b) };
        let place = |v: u32| st.snapper.vertex(v as usize);
        let Some(w) = crate::doors::stop_median_walk(st.walk, vertex, env, exits.as_ref(), crate::streets::DISTANCE_TABLE_LIMIT_MM, &pts,
                                                     &lat, &lon, &place) else { return Ok(None) };
        let way = w.exit.map(|(i, _)| ways[i]);
        let Some(coords) = end_coords(st.snapper, st.member, st.walk, way.map(|w| w.1), &w.path, (lat[w.point], lon[w.point])) else {
            return Ok(None);
        };
        // the propagation's division (bundle.py detail_walks)
        let (total, station_s) = (w.mm / s.walk_mm, (w.exit.map_or(0, |x| x.1) / s.walk_mm as i64) as i32);
        Ok(Some(WalkLeg { coords, total, street: total - station_s, station_s, entrance: way.map_or(-1, |w| w.0 as i32) }))
    }

    /// A hover route to point `cell`, or the walk all the way where it takes fewer minutes than `route`: `route_to` and
    /// `rider_route` know of walks under the limit around transit only. `grid`: where the grid's points are. Err(blocks) as
    /// `faster_on_foot`.
    pub fn or_on_foot(&self, lat: f64, lon: f64, cell: usize, grid: &Places, route: Route) -> Result<Route, Vec<u32>> {
        let to = self.only(grid, cell);
        let minutes = route.minutes.map_or(u8::MAX, |m| m.clamp(0, 254) as u8);
        Ok(match self.faster_on_foot(lat, lon, &to, &[minutes], false)?[..] {
            [(_, secs), ..] => Route { minutes: Some(secs / 60), departure_s: route.departure_s, walk_only: true, ..Default::default() },
            [] => route,
        })
    }

    /// Transit search: seconds per stop and departure minute, latest first (what propagation reads), with each arrival's
    /// line tag where `pattern_tags` are given.
    pub fn stop_times(&self, transit: &Transit, acc: &Access, from_time: i32, pattern_tags: Option<&[i32]>) -> StopRows {
        stop_times(&self.settings, transit, acc, from_time, pattern_tags)
    }

    /// Bundle.travel_times: whole minutes to every point (first percentile), UNREACHED kept.
    pub fn travel_times(&self, acc: &Access, stop_times: &StopRows) -> Vec<i32> {
        travel_times(&self.settings, &self.egress, acc, stop_times)
    }

    /// Bundle.travel_times_tagged: `travel_times` and each point's line tag, from `stop_times` with its tags.
    pub fn travel_times_tagged(&self, acc: &Access, stop_times: &StopRows) -> (Vec<i32>, Vec<i32>) {
        let s = &self.settings;
        propagate_tagged_rows(1, &self.egress, stop_times, &acc.direct, params(s), s.percentiles[0])
    }

    /// How the median time to point `cell` is reached (`route_to`).
    pub fn route_to(&self, transit: &Transit, acc: &Access, stop_times: &StopRows, from_time: i32, cell: usize, keep: usize) -> Route {
        route_to(&self.settings, &self.egress, transit, &acc.stops, &acc.secs, acc.direct[cell], stop_times,
                 self.request(from_time), cell, self.settings.percentiles[0], keep)
    }

    /// `travel_times` for a timed departure: minutes by rank ([rank][point], one byte, 255 not reached) and each
    /// point's trip count (propagation::propagate_timed_by_stop).
    pub fn travel_times_timed(&self, acc: &Access, stop_times: &StopRows) -> (Vec<u8>, Vec<u8>) {
        travel_times_timed(&self.settings, &self.egress, acc, stop_times)
    }
}

/// The hover route: how the median time to point `cell` is reached. The departure minute whose
/// time (the best stop arrival plus its egress walk, or the walk all the way: `direct_cell`) is
/// the median over the window searched (`stop_times`, latest departure first, `request`), then
/// that minute's journey from a single-minute search (paths.rs), back from its last
/// vehicle. Access: `acc_stops`, `acc_secs`.
#[allow(clippy::too_many_arguments)]
pub fn route_to<E: Egress + ?Sized>(s: &Settings, egress: &E, transit: &Transit, acc_stops: &[i32], acc_secs: &[i32],
                direct_cell: i32, stop_times: &impl Arrivals, request: Request, cell: usize,
                percentile: f64, keep: usize) -> Route {
    let c = cell_minutes(s, egress, direct_cell, stop_times, cell);
    let it = if percentile == crate::propagation::TIMED {
        // the timed departure's trip (propagation::timed_pick), as the map's minutes
        let m: Vec<i32> = c.per_minute.iter().map(|&t| t.min(UNREACHED as i64) as i32).collect();
        crate::propagation::timed_pick_keep(&m, direct_cell, s.step_s, keep).map_or(0, |(_, i, _)| i)
    } else {
        c.percentile_minute(percentile)
    };
    route_minute(s, transit, acc_stops, acc_secs, &c, request, it, &mut Paths::new(transit))
}

/// A grid point's time at each departure minute of the window (`route_to`, `routes_all`): its egress stops under the
/// walking limit with their walks, the walk all the way (`direct`), and per minute (latest departure first, as the
/// search's `stop_times`) the best arrival plus walk, or `direct` when no longer. Seconds, UNREACHED kept: the times
/// the map takes its median over (propagation).
struct CellMinutes {
    e_stops: Vec<usize>,
    e_secs: Vec<i64>,
    direct: i64,
    per_minute: Vec<i64>,
}

impl CellMinutes {
    /// The departure minute at R5's percentile of the times, the unreached ones as longest (the map's median).
    fn percentile_minute(&self, percentile: f64) -> usize {
        let n_it = self.per_minute.len();
        let mut order: Vec<usize> = (0..n_it).collect();
        order.sort_by_key(|&i| self.per_minute[i]); // stable
        order[((percentile / 100.0 * n_it as f64).ceil() as usize).max(1) - 1]
    }
}

fn cell_minutes<E: Egress + ?Sized>(s: &Settings, egress: &E, direct_cell: i32, stop_times: &impl Arrivals, cell: usize)
                                    -> CellMinutes {
    let (trip_s, egress_limit) = (s.max_trip_min as i64 * 60, s.max_walk_min as i64 * 60);
    let (mut e_stops, mut e_secs) = (Vec::new(), Vec::new());
    for k in egress.range(cell) {
        let secs = egress.secs(k, s.walk_mm) as i64;
        if secs < egress_limit && egress.member(k) {
            e_stops.push(egress.stop(k));
            e_secs.push(secs);
        }
    }
    let direct = direct_cell as i64;
    let un = UNREACHED as i64;
    let per_minute: Vec<i64> = (0..stop_times.n_it())
        .map(|i| {
            let best = e_stops.iter().zip(&e_secs)
                .filter_map(|(&st, &es)| {
                    let t = stop_times.at(st, i) as i64;
                    (t < un && t + es < trip_s).then_some(t + es)
                })
                .min()
                .unwrap_or(un);
            best.min(direct)
        })
        .collect();
    CellMinutes { e_stops, e_secs, direct, per_minute }
}

/// Every departure minute's journey to point `cell` (the trip detail panel, ticket #75): `route_to`'s per-minute
/// times and, for each minute of the window (latest departure first, as `stop_times`), the journey `route_to` builds
/// for its median minute, the same way. And that median minute, the map's: its index in the journeys.
#[allow(clippy::too_many_arguments)]
pub fn routes_all<E: Egress + ?Sized>(s: &Settings, egress: &E, transit: &Transit, acc_stops: &[i32], acc_secs: &[i32],
                  direct_cell: i32, stop_times: &impl Arrivals, request: Request, cell: usize) -> (Vec<Route>, usize) {
    let c = cell_minutes(s, egress, direct_cell, stop_times, cell);
    let mut p = Paths::new(transit);
    let routes = (0..c.per_minute.len()).map(|it| route_minute(s, transit, acc_stops, acc_secs, &c, request, it, &mut p)).collect();
    (routes, c.percentile_minute(s.percentiles[0]))
}

/// Minute `it`'s journey (`route_to`, `routes_all`): its time from the per-minute array, then its legs from a
/// single-minute search (in `p`'s arrays), back from its last vehicle.
#[allow(clippy::too_many_arguments)]
fn route_minute(s: &Settings, transit: &Transit, acc_stops: &[i32], acc_secs: &[i32], c: &CellMinutes, request: Request,
                it: usize, p: &mut Paths) -> Route {
    let CellMinutes { e_stops, e_secs, direct, per_minute } = c;
    let direct = *direct;
    let trip_s = s.max_trip_min as i64 * 60;
    let un = UNREACHED as i64;
    let t = per_minute[it];
    let dep_s = request.to_time - s.step_s * (it as i32 + 1);
    let mut out = Route {
        counted_s: (t < un).then_some(t as i32),
        minutes: (t < un).then_some((t / 60) as i32),
        departure_s: dep_s,
        walk_only: t < un && t == direct,
        ..Default::default()
    };
    if t >= un || out.walk_only {
        return out;
    }
    let single = Request { from_time: dep_s, to_time: dep_s + 60, ..request };
    let last = s.max_rides;
    // the stop that minute's journey ends at, by the single-minute search's own arrivals: (its place in e_stops, seconds),
    // searched up to `within` seconds
    let mut end = |within: i32| -> (Option<usize>, i64) {
        p.search(transit, &single, acc_stops, acc_secs, dep_s, within);
        let c2: Vec<i64> = e_stops.iter().zip(e_secs)
            .map(|(&st, &es)| {
                let arr = p.at(last, st).nt_time as i64;
                if arr < un && arr - dep_s as i64 + es < trip_s { arr - dep_s as i64 + es } else { un }
            })
            .collect();
        let k = (0..c2.len()).min_by_key(|&i| c2[i]); // first minimum, like argmin
        (k, k.map_or(un, |k| c2[k]))
    };
    // the window's search counts `t` for this minute, and this minute's alone nearly always finds it: looked for up to there
    // first, as nothing later is on the way to it (`Paths::search`). Else up to the trip's limit.
    let nearest = e_secs.iter().min().copied().unwrap_or(0);
    let (mut k, mut ck) = end((t - nearest + 1) as i32);
    if ck > t {
        (k, ck) = end(i32::MAX / 2);
    }
    if ck >= un || direct <= ck {
        out.minutes = Some((direct.min(t) / 60) as i32);
        out.walk_only = true;
        out.exact = Some(direct == t);
        out.map_s = (direct != t).then_some(t as i32);
        return out;
    }
    let mut stop = e_stops[k.unwrap()];
    let end_walk = e_secs[k.unwrap()] as i32;
    out.minutes = Some((ck / 60) as i32);
    out.exact = Some(ck == t);
    out.map_s = (ck != t).then_some(t as i32);
    let mut r = last;
    loop {
        // back from the last vehicle: alighting stop -> boarding stop -> how it was reached
        r = p.at(r, stop).nt_round as usize;
        let x = p.at(r, stop);
        let board = x.nt_board as usize;
        out.legs.push([x.nt_pattern, board as i32, stop as i32, x.nt_board_time, x.nt_time]);
        if r == 0 {
            break; // can't happen (round 0 has no vehicle); guards the index
        }
        r -= 1; // the boarding stop was reached in the previous round
        let frm = p.at(r, board).bt_from;
        if frm == -2 {
            break; // access walk
        }
        stop = if frm >= 0 { frm as usize } else { board };
    }
    out.legs.reverse();
    breakdown(transit, &single, acc_stops, acc_secs, &mut out, end_walk);
    out
}

// ---- the timed rider (rider.rs, ticket #60) -------------------------------------------------------------------

/// The timed rider's search from an origin's access (`rider::RiderWorker`): the planner's and the rider's times per
/// stop and departure minute, every minute of the window (`s.step_s` is not read: the timed mode has no preview).
/// `pattern_tags`: the plans' line tags too.
pub fn rider_times(s: &Settings, transit: &Transit, planner: &Planner, acc_stops: &[i32], acc_secs: &[i32],
                   from_time: i32, pattern_tags: Option<&[i32]>) -> RiderTimes {
    let request = request(s, from_time);
    if acc_stops.is_empty() {
        return RiderTimes::empty(s.window_min as usize, transit.n_stops, pattern_tags.is_some());
    }
    let w = RiderWorker::new(transit, planner, request, acc_stops, acc_secs);
    match pattern_tags {
        Some(t) => w.with_tags(t).route(),
        None => w.route(),
    }
}

/// `travel_times_timed` for the timed rider: minutes by rank ([rank][point], one byte, 255 not reached) and each
/// point's trip count (rider::rider_minutes).
pub fn travel_times_rider<E: Egress + ?Sized>(s: &Settings, egress: &E, transit: &Transit, planner: &Planner,
                                              direct: &[i32], rt: &RiderTimes) -> (Vec<u8>, Vec<u8>) {
    crate::rider::rider_minutes(egress, rt, transit.n_stops, direct, params(s), planner.rules.early_s)
}

/// The timed rider's map with each point's line tag (rider::rider_minutes_tagged).
pub fn travel_times_rider_tagged<E: Egress + ?Sized>(s: &Settings, egress: &E, transit: &Transit, planner: &Planner,
                                                     direct: &[i32], rt: &RiderTimes) -> (Vec<i32>, Vec<i32>) {
    crate::rider::rider_minutes_tagged(egress, rt, transit.n_stops, direct, params(s), planner.rules.early_s)
}

/// The timed rider's minutes to point `cell` (rider::point_minutes): per departure minute, latest first.
pub fn rider_point<E: Egress + ?Sized>(s: &Settings, egress: &E, transit: &Transit, direct_cell: i32, rt: &RiderTimes,
                                       cell: usize) -> PointMinutes {
    let useful = crate::rider::useful_stops(rt, transit.n_stops, s.max_trip_min * 60);
    let mut pm = PointMinutes::default();
    point_minutes(egress, rt, transit.n_stops, direct_cell, params(s), &useful, cell, &mut pm);
    pm
}

/// The hover route of the timed rider: the departure minute of its trip to point `cell` (rider::rider_pick_keep,
/// `keep` a compared network's trip count, usize::MAX alone), then that minute's plan, traced and ridden
/// (rider::traced_legs): the legs as ridden (the vehicle the rider takes, its times). `departure_s`: when the
/// rider leaves (the minute, less the early margin); `exact`: whether the traced ride gives the map's time.
#[allow(clippy::too_many_arguments)]
pub fn rider_route<E: Egress + ?Sized>(s: &Settings, egress: &E, transit: &Transit, planner: &Planner,
                                       acc_stops: &[i32], acc_secs: &[i32], direct_cell: i32, rt: &RiderTimes,
                                       from_time: i32, cell: usize, keep: usize) -> Route {
    let request = request(s, from_time);
    let pm = rider_point(s, egress, transit, direct_cell, rt, cell);
    let early_s = planner.rules.early_s;
    let Some((v, it, _)) = crate::rider::rider_pick_keep(&pm, early_s, keep) else {
        return Route { departure_s: from_time, ..Default::default() };
    };
    rider_journey(s, transit, planner, acc_stops, acc_secs, request, &pm, (v, it))
}

/// The timed rider's trips to point `cell` (the trip detail panel, ticket #75), latest departure first: those the map takes
/// its median over (rider::trips_of), each a journey as `rider_route`'s, and the index of the one whose time the map shows.
/// That one is a trip of its own when it isn't one of them (`Route::at_random`), at its departure's place in the list. A journey
/// that doesn't take the map's time for its departure says so, as `routes_all`'s. No trip: an empty list.
#[allow(clippy::too_many_arguments)]
pub fn rider_routes<E: Egress + ?Sized>(s: &Settings, egress: &E, transit: &Transit, planner: &Planner,
                                        acc_stops: &[i32], acc_secs: &[i32], direct_cell: i32, rt: &RiderTimes,
                                        from_time: i32, cell: usize, keep: usize) -> (Vec<Route>, usize) {
    let request = request(s, from_time);
    let pm = rider_point(s, egress, transit, direct_cell, rt, cell);
    let early_s = planner.rules.early_s;
    let Some((v, it, _)) = crate::rider::rider_pick_keep(&pm, early_s, keep) else {
        return (Vec::new(), 0);
    };
    let mut trips = crate::rider::trips_of(&pm, early_s);
    let one = trips.iter().position(|&t| t == (v, it));
    let shown = one.unwrap_or_else(|| {
        let at = trips.partition_point(|&(_, i)| i < it);
        trips.insert(at, (v, it));
        at
    });
    let mut routes: Vec<Route> = trips.iter().map(|&(v, it)| {
        let mut r = rider_journey(s, transit, planner, acc_stops, acc_secs, request, &pm, (v, it));
        if let (Some(false), Some(last), Some(end)) = (r.exact, r.legs.last(), r.egress_s) {
            r.minutes = Some((last[4] + end - r.departure_s) / 60);
            r.map_s = Some(v);
        }
        r
    }).collect();
    routes[shown].at_random = one.is_none();
    (routes, shown)
}

/// `rider_routes` with the walk all the way, `secs`, that takes fewer minutes than the map's trip (`Network::or_on_foot`): the
/// map's then, and the last. It leaves when one likes: the departure is the trip's it replaces.
pub fn routes_or_walk((mut routes, shown): (Vec<Route>, usize), from_time: i32, secs: i32) -> (Vec<Route>, usize) {
    let departure_s = routes.get(shown).map_or(from_time, |r| r.departure_s);
    routes.push(Route { minutes: Some(secs / 60), counted_s: Some(secs), departure_s, walk_only: true, ..Default::default() });
    let shown = routes.len() - 1;
    (routes, shown)
}

/// The timed rider's journey at minute `it` of the window, `v` seconds with its early margin if it has one (`rider_route`).
#[allow(clippy::too_many_arguments)]
fn rider_journey(s: &Settings, transit: &Transit, planner: &Planner, acc_stops: &[i32], acc_secs: &[i32], request: Request,
                 pm: &PointMinutes, (v, it): (i32, usize)) -> Route {
    let early_s = planner.rules.early_s;
    let dep_s = request.to_time - 60 * (it as i32 + 1);
    // the early margin can take a trip past the trip limit: not reached (the walk all the way as it is)
    let reached = v != UNREACHED && (v < s.max_trip_min * 60 || pm.walk[it]);
    let mut out = Route { minutes: reached.then_some(v / 60), counted_s: reached.then_some(v), departure_s: dep_s, ..Default::default() };
    if !reached {
        return out;
    }
    if pm.walk[it] {
        out.walk_only = true;
        out.exact = Some(true);
        return out;
    }
    let (stop, egress_s) = (pm.stop[it] as usize, pm.egress[it]);
    match crate::rider::traced_legs(transit, planner, request, acc_stops, acc_secs, dep_s, stop) {
        Some((legs, _)) => {
            let margin = if pm.early[it] && v != pm.secs[it] { early_s } else { 0 };
            out.departure_s = dep_s - margin;
            let ridden = legs.last().map_or(UNREACHED, |l| l[4]);
            out.exact = Some(ridden as i64 + egress_s as i64 - dep_s as i64 + margin as i64 == v as i64);
            out.legs = legs;
            breakdown(transit, &request, acc_stops, acc_secs, &mut out, egress_s);
        }
        None => out.exact = Some(false),
    }
    out
}

/// stations.access_through: access to stops with entrance pathways replaced by
/// the best (walk to an entrance + pathway) below `limit_s`, sorted by stop.
pub fn access_through(stops: &[i32], secs: &[i32], to_entrance: &[i32], walk_mm: i32, limit_s: i32, pw: &Pathways)
                      -> (Vec<i32>, Vec<i32>) {
    access_through_with(stops, secs, to_entrance, walk_mm, limit_s, pw, None)
}

/// `access_through`, and with `chosen` the pathway row each station stop is reached by (-1: none): the trip detail's.
pub fn access_through_with(stops: &[i32], secs: &[i32], to_entrance: &[i32], walk_mm: i32, limit_s: i32, pw: &Pathways,
                           mut chosen: Option<&mut Vec<i32>>) -> (Vec<i32>, Vec<i32>) {
    let n = pw.stop.iter().copied().max().map_or(0, |m| m as usize + 1);
    let mut best = vec![UNREACHED as i64; n];
    if let Some(c) = chosen.as_mut() {
        **c = vec![-1; n];
    }
    for i in 0..pw.entrance.len() {
        let te = to_entrance[pw.entrance[i] as usize] as i64;
        let cand = te + pw.mm[i].div_euclid(walk_mm as i64);
        if te < UNREACHED as i64 && cand < limit_s as i64 {
            let st = pw.stop[i] as usize;
            if cand < best[st] {
                if let Some(c) = chosen.as_mut() {
                    c[st] = i as i32;
                }
            }
            best[st] = best[st].min(cand);
        }
    }
    let mut pairs: Vec<(i32, i32)> = stops.iter().zip(secs)
        .filter(|(st, _)| pw.station_stops.binary_search(st).is_err())
        .map(|(&st, &t)| (st, t))
        .collect();
    pairs.extend(best.iter().enumerate().filter(|(_, &b)| b < UNREACHED as i64).map(|(st, &b)| (st as i32, b as i32)));
    pairs.sort_by_key(|p| p.0); // stable, as np.argsort(kind="stable")
    pairs.into_iter().unzip()
}

#[cfg(test)]
pub(crate) mod tests {
    //! The trip detail's engine code (tickets #75, #77): the breakdown, every departure's journey, the walks drawn.
    use super::*;
    use crate::propagation::percentile_index;
    use crate::raptor::tests::{random_network, Rng};
    use crate::rider::tests::{access, change_network, random_egress, req_at};
    use crate::snap::Split;
    use crate::streets::ALLOWS_PEDESTRIAN;

    const H8: i32 = 8 * 3600;

    pub(crate) fn settings(speed: f32, max_walk_min: i32, max_trip_min: i32, max_rides: usize, window_min: i32) -> Settings {
        let mm = (speed * 1000.0) as i32;
        Settings { walk_speed_mode: speed, walk_mm: mm, off_mm: mm, max_walk_min, max_trip_min, max_rides, window_min,
                   percentiles: vec![50.0], step_s: 60, board_wait_sec: 60 }
    }

    /// The parts always add up to the journey's own times. A walk not found, or longer than the time before the
    /// vehicle leaves, can't be seen in them: it is flagged.
    #[test]
    fn a_walk_not_found_or_shortened_is_flagged() {
        // 07:58, 60 s to stop 0, line A at 08:00 to stop 1 (08:10), a change to stop 2, line B at 08:11:40 (15 min)
        let broken = |change_mm: i32, acc: (&[i32], &[i32])| {
            let t = change_network(&[H8], &[H8 + 700], &[], 900, change_mm);
            let mut r = Route { departure_s: H8 - 120, legs: vec![[0, 0, 1, H8, H8 + 600], [1, 2, 3, H8 + 700, H8 + 1600]],
                                ..Default::default() };
            breakdown(&t, &req_at(H8 - 120, 1), acc.0, acc.1, &mut r, 240);
            let total = r.parts.iter().flatten().sum::<i32>() + r.egress_s.unwrap();
            assert_eq!(total, H8 + 1600 + 240 - (H8 - 120), "the parts add up, whatever is amiss");
            (r.parts, r.issues)
        };
        assert_eq!(broken(60_000, (&[0], &[60])), (vec![[60, 60, 600], [60, 40, 900]], vec![]));
        assert_eq!(broken(100_000, (&[0], &[120])), (vec![[120, 0, 600], [100, 0, 900]], vec![])); // just in time
        // the change takes 200 s, 100 s before the vehicle leaves; past the walking limit: no change known
        assert_eq!(broken(200_000, (&[0], &[60])), (vec![[60, 60, 600], [100, 0, 900]], vec![(1, WalkIssue::Cut(200))]));
        assert_eq!(broken(2_000_000, (&[0], &[60])), (vec![[60, 60, 600], [0, 100, 900]], vec![(1, WalkIssue::NotFound)]));
        // the first stop not among those walked to, or too far
        assert_eq!(broken(60_000, (&[3], &[60])), (vec![[0, 120, 600], [60, 40, 900]], vec![(0, WalkIssue::NotFound)]));
        assert_eq!(broken(60_000, (&[0], &[200])), (vec![[120, 0, 600], [60, 40, 900]], vec![(0, WalkIssue::Cut(200))]));
    }

    /// Every departure's journey on random networks: the one marked is the map's (its minutes `travel_times`', the
    /// median with the departures that don't arrive counted as longest, and the hover's journey), each one's parts add
    /// up to its minutes with every walk found, and `exact` is false where the map counts another time (`map_s`).
    #[test]
    fn every_departure_adds_up_and_the_maps_is_the_median_of_all() {
        let mut rng = Rng(0x9E3779B97F4A7C15);
        let (mut rode, mut partly, mut beyond, mut inexact) = (0usize, 0usize, 0usize, 0usize);
        for case in 0..400 {
            let t = random_network(&mut rng);
            let s = settings(0.9 + rng.next(8) as f32 / 10.0, 3 + rng.next(30) as i32, 20 + rng.next(80) as i32,
                             1 + rng.next(6) as usize, 1 + rng.next(60) as i32);
            let from_time = 7 * 3600 + 1800 + rng.next(3600) as i32;
            let (stops, secs) = access(&mut rng, &t, &request(&s, from_time));
            let n_points = 1 + rng.next(12) as usize;
            let egress = random_egress(&mut rng, n_points, t.n_stops);
            let direct = (0..n_points).map(|_| if rng.chance(80) { UNREACHED } else { rng.next(walk_limit_s(&s) as u64) as i32 })
                .collect();
            let acc = Access { stops, secs, direct, vertex_times: vec![],
                               origin: OriginSplit { edge: -1, distance0_mm: 0, distance_to_edge_mm: 0 } };
            let times = stop_times(&s, &t, &acc, from_time, None);
            let map = travel_times(&s, &egress, &acc, &times);
            for cell in 0..n_points {
                let (rs, m) = routes_all(&s, &egress, &t, &acc.stops, &acc.secs, acc.direct[cell], &times,
                                         request(&s, from_time), cell);
                assert_eq!(rs.len(), s.window_min as usize);
                let counted = |r: &Route| r.map_s.map(|t| t / 60).or(r.minutes).unwrap_or(UNREACHED);
                assert_eq!(counted(&rs[m]), map[cell], "case {case}, cell {cell}: the departure marked");
                let mut all: Vec<i32> = rs.iter().map(counted).collect();
                all.sort_unstable();
                assert_eq!(all[percentile_index(all.len(), 50.0)], map[cell], "case {case}, cell {cell}: the median");
                let hover = route_to(&s, &egress, &t, &acc.stops, &acc.secs, acc.direct[cell], &times,
                                     request(&s, from_time), cell, 50.0, usize::MAX);
                assert_eq!((hover.departure_s, hover.minutes, &hover.legs), (rs[m].departure_s, rs[m].minutes, &rs[m].legs));
                let arrive = rs.iter().filter(|r| r.minutes.is_some()).count();
                partly += (arrive > 0 && arrive < rs.len()) as usize;
                beyond += (arrive > 0 && map[cell] == UNREACHED) as usize;
                for r in &rs {
                    assert_eq!(r.exact == Some(false), r.map_s.is_some());
                    assert_eq!(r.counted_s.map(|t| t / 60), r.map_s.map(|t| t / 60).or(r.minutes), "case {case}, cell {cell}: {r:?}");
                    inexact += r.map_s.is_some() as usize;
                    if r.legs.is_empty() {
                        continue;
                    }
                    rode += 1;
                    assert_eq!(r.issues, vec![], "case {case}, cell {cell}: {r:?}");
                    assert!(r.parts.len() == r.legs.len() && r.parts.iter().flatten().all(|&x| x >= 0), "{r:?}");
                    let total = r.parts.iter().flatten().sum::<i32>() + r.egress_s.unwrap();
                    assert_eq!(Some(total / 60), r.minutes, "case {case}, cell {cell}: {r:?}");
                    assert_eq!(r.map_s.is_none_or(|t| t != total), true);
                    assert!(r.map_s.is_some() || r.counted_s == Some(total), "case {case}, cell {cell}: {r:?}");
                }
            }
        }
        assert!(rode > 5_000 && partly > 200 && beyond > 50 && inexact > 0,
                "rode {rode}, partly {partly}, beyond {beyond}, inexact {inexact}");
    }

    /// The timed rider's panel: the trips listed are those the map counts, as many as its trip count (one more, marked, when its
    /// time is none of theirs), the one marked is the hover's journey and has the map's minutes, the median of the trips where
    /// it is one of them, and each trip's parts add up.
    #[test]
    fn the_timed_riders_trips_are_the_maps_and_the_marked_one_its_time() {
        let mut rng = Rng(0xD1B54A32D192ED03);
        let (mut rode, mut several, mut random, mut none, mut early) = (0usize, 0usize, 0usize, 0usize, 0usize);
        for case in 0..400 {
            let t = random_network(&mut rng);
            let s = settings(0.9 + rng.next(8) as f32 / 10.0, 3 + rng.next(30) as i32, 20 + rng.next(80) as i32,
                             1 + rng.next(6) as usize, 20 + rng.next(41) as i32);
            let from_time = 7 * 3600 + 1800 + rng.next(3600) as i32;
            let (stops, secs) = access(&mut rng, &t, &request(&s, from_time));
            let n_points = 1 + rng.next(12) as usize;
            let egress = random_egress(&mut rng, n_points, t.n_stops);
            let direct: Vec<i32> = (0..n_points)
                .map(|_| if rng.chance(80) { UNREACHED } else { rng.next(walk_limit_s(&s) as u64) as i32 }).collect();
            let planner = Planner::without_declared(t.n_stops, crate::rider::PlannerRules::PRIM);
            let rt = rider_times(&s, &t, &planner, &stops, &secs, from_time, None);
            let (ranks, counts) = travel_times_rider(&s, &egress, &t, &planner, &direct, &rt);
            for cell in 0..n_points {
                let go = |keep| rider_routes(&s, &egress, &t, &planner, &stops, &secs, direct[cell], &rt, from_time, cell, keep);
                let hover = |keep| rider_route(&s, &egress, &t, &planner, &stops, &secs, direct[cell], &rt, from_time, cell, keep);
                let counted = |r: &Route| r.map_s.map(|t| t / 60).or(r.minutes);
                let (rs, m) = go(usize::MAX);
                let at = format!("case {case}, cell {cell}");
                if rs.is_empty() {
                    none += 1;
                    assert_eq!((hover(usize::MAX).minutes, counts[cell]), (None, 0), "{at}");
                    continue;
                }
                let map = (ranks[cell] != 255).then_some(ranks[cell] as i32);
                assert_eq!(counted(&rs[m]), map, "{at}: the trip marked");
                let trips = rs.iter().filter(|r| !r.at_random).count();
                assert!(map.is_none() || trips == counts[cell] as usize, "{at}: {trips} trips, {} on the map", counts[cell]);
                assert!(rs.iter().enumerate().all(|(i, r)| !r.at_random || i == m), "{at}");
                random += rs[m].at_random as usize;
                several += (trips > 1) as usize;
                let mut all: Vec<i32> = rs.iter().filter(|r| !r.at_random).map(|r| counted(r).unwrap_or(UNREACHED)).collect();
                all.sort_unstable();
                let median = all[percentile_index(all.len(), 50.0)];
                assert!(if rs[m].at_random { map.unwrap() <= median } else { map.unwrap_or(UNREACHED) == median }, "{at}: the median");
                // against a network with fewer trips: the map's then too
                for keep in [usize::MAX, 1, 2] {
                    let ((rs, m), h) = (go(keep), hover(keep));
                    assert_eq!((h.departure_s, h.minutes, &h.legs), (rs[m].departure_s, counted(&rs[m]), &rs[m].legs), "{at}, {keep}");
                }
                assert!(rs.iter().all(|r| r.counted_s.map(|t| t / 60) == counted(r)), "{at}: the seconds");
                for r in rs.iter().filter(|r| !r.legs.is_empty()) {
                    rode += 1;
                    early += (r.legs[0][3] - r.departure_s - r.parts[0][0] >= 180) as usize;
                    let total = r.parts.iter().flatten().sum::<i32>() + r.egress_s.unwrap();
                    assert_eq!((Some(total / 60), r.exact == Some(false)), (r.minutes, r.map_s.is_some()), "{at}: {r:?}");
                }
            }
        }
        assert!(rode > 2_000 && several > 500 && random > 5 && none > 100 && early > 100,
                "rode {rode}, several {several}, random {random}, none {none}, early {early}");
        // on foot all the way, sooner: the map's, and the last of the list
        let (rs, m) = routes_or_walk((vec![Route { minutes: Some(50), departure_s: H8, ..Default::default() }], 0), H8 - 60, 2_000);
        assert_eq!((rs.len(), m, rs[1].minutes, rs[1].walk_only, rs[1].departure_s), (2, 1, Some(33), true, H8));
        assert_eq!(routes_or_walk((vec![], 0), H8, 2_000).0[0].departure_s, H8);
    }

    /// Streets of a 12 x 12 grid of bent blocks (~100 m), a stop at every seventh corner, a station with two entrances.
    pub(crate) struct Town {
        pub s: Settings,
        pub snapper: Snapper,
        pub walk: WalkGraph,
        pub stop_vertex: Vec<i32>,
        pub stop: Vec<i32>,
        pub grid: Linkage,
        entrances: Linkage,
        pathways: Pathways,
    }

    /// Metres between two points (lat, lon), as R5 measures its streets.
    fn metres(a: (f64, f64), b: (f64, f64)) -> f64 {
        let (dy, dx) = (b.0 - a.0, (b.1 - a.1) * a.0.to_radians().cos());
        (dy * dy + dx * dx).sqrt() * 111_111.111
    }

    fn drawn(coords: &[(f64, f64)]) -> f64 {
        coords.windows(2).map(|w| metres(w[0], w[1])).sum()
    }

    pub(crate) fn town(rng: &mut Rng) -> (Town, Vec<(f64, f64)>) {
        const W: i32 = 12;
        let deg = |x: i32| x as f64 / 1e7;
        let (lat, lon): (Vec<i32>, Vec<i32>) =
            (0..W * W).map(|v| (488_000_000 + (v / W) * 9000, 23_000_000 + (v % W) * 13_650)).unzip();
        let (mut from, mut to, mut len, mut flags) = (vec![], vec![], vec![], vec![]);
        let (mut offsets, mut geom) = (vec![0usize], vec![]);
        for v in 0..W * W {
            for u in [v + 1, v + W] {
                if (u == v + 1 && u % W == 0) || u >= W * W || rng.chance(12) {
                    continue;
                }
                let (a, b) = (v as usize, u as usize);
                let mid = ((lat[a] + lat[b]) / 2 + rng.next(3000) as i32 - 1500, (lon[a] + lon[b]) / 2 + rng.next(4000) as i32 - 2000);
                let line = [(deg(lat[a]), deg(lon[a])), (deg(mid.0), deg(mid.1)), (deg(lat[b]), deg(lon[b]))];
                from.push(v);
                to.push(u);
                len.push((drawn(&line) * 1000.0) as i32);
                flags.extend([ALLOWS_PEDESTRIAN | 1 << 20; 2]); // walkable, linkable
                geom.extend([mid.0, mid.1]);
                offsets.push(geom.len());
            }
        }
        let walk = WalkGraph::new(&from, &to, &len, &flags, lat.len()).unwrap();
        let snapper = Snapper::new(lat, lon, from, to, len, &flags, offsets, geom).unwrap();
        let mut at = |n: usize| -> (Vec<(f64, f64)>, Linkage) {
            let pts: Vec<(f64, f64)> = (0..n).map(|_| (48.8 + rng.next(99_000) as f64 / 1e7, 2.3 + rng.next(150_000) as f64 / 1e7)).collect();
            let sp: Vec<Split> = pts.iter().map(|p| snapper.find_split(p.0, p.1, LINK_RADIUS_M).unwrap()).collect();
            let col = |f: fn(&Split) -> i32| sp.iter().map(f).collect::<Vec<i32>>();
            (pts, Linkage { edge: col(|s| s.edge), vertex0: col(|s| s.vertex0), vertex1: col(|s| s.vertex1),
                            distance0_mm: col(|s| s.distance0_mm), distance1_mm: col(|s| s.distance1_mm),
                            distance_to_edge_mm: col(|s| s.distance_to_edge_mm) })
        };
        let ((points, grid), (_, entrances)) = (at(60), at(2));
        let stop: Vec<i32> = (0..W * W / 7).collect();
        let station = stop.len() as i32; // no vertex of its own: reached through its entrances
        let pathways = Pathways { entrance: vec![0, 1], stop: vec![station; 2], mm: vec![150_000, 40_000], station_stops: vec![station] };
        let t = Town { s: settings(1.3, 30, 120, 4, 60), snapper, walk, stop_vertex: stop.iter().map(|k| k * 7).collect(), stop,
                       grid, entrances, pathways };
        (t, points)
    }

    /// A stop without a street (-1) is never walked to, as in R5 (StreetRouter.getReachedStops), wherever the last vertex
    /// is: here from beside it. The other stops keep their seconds.
    #[test]
    fn a_stop_without_a_street_is_not_walked_to() {
        let mut rng = Rng(0x0BAD_57EE_7000_0001);
        let mut beside = 0;
        for case in 0..30 {
            let (mut town, _) = town(&mut rng);
            let last = town.walk.n_vertices() - 1;
            let access = |t: &Town| {
                let st = Streets { settings: &t.s, snapper: &t.snapper, member: None, walk: &t.walk, stop_vertex: &t.stop_vertex,
                                   stop: &t.stop, grid: &t.grid, shared_grid: None, entrances: None };
                let (la, lo) = t.snapper.vertex(last);
                origin_walk(&st, la as f64 / 1e7 + 1e-5, lo as f64 / 1e7 - 1e-5).map(|w| access_from_walk(&st, w))
            };
            let Some(before) = access(&town) else { continue };
            let without = rng.next(town.stop.len() as u64) as usize;
            town.stop_vertex[without] = -1;
            let after = access(&town).unwrap();
            let want: Vec<(i32, i32)> = before.stops.iter().copied().zip(before.secs.iter().copied())
                .filter(|x| x.0 != town.stop[without]).collect();
            assert_eq!(after.stops.iter().copied().zip(after.secs.iter().copied()).collect::<Vec<_>>(), want, "case {case}");
            beside += (after.vertex_times[last] != UNREACHED) as usize;
        }
        assert!(beside > 20, "{beside}");
    }

    /// The walks the panel draws are the engine's: their seconds the access's and the direct walk's (`origin_walk`,
    /// `access_from_walk`: the map's), the street's part and the pathway's their sum, and the line drawn as long as
    /// those seconds at the street speed, but for each edge's rounding up to a second.
    #[test]
    fn the_walks_drawn_take_the_engines_seconds() {
        let mut rng = Rng(0x1234_5678_9ABC_DEF1);
        let (mut to_stops, mut by_entrance, mut on_foot) = (0usize, [0usize; 2], 0usize);
        for case in 0..30 {
            let (town, points) = town(&mut rng);
            let st = Streets { settings: &town.s, snapper: &town.snapper, member: None, walk: &town.walk, stop_vertex: &town.stop_vertex,
                               stop: &town.stop, grid: &town.grid, shared_grid: None, entrances: Some((&town.entrances, &town.pathways)) };
            let (lat, lon) = points[rng.next(points.len() as u64) as usize];
            let (lat, lon) = (lat + 1e-5, lon - 2e-5);
            let acc = access_from_walk(&st, origin_walk(&st, lat, lon).unwrap());
            // `rest_mm`: from the last street corner to the point, along its street and to it (not in the leg's line)
            let same_length = |w: &WalkLeg, rest_mm: i32| {
                let s = w.street as f64 - (drawn(&w.coords) + rest_mm as f64 / 1000.0) / 1.3;
                assert!(s > -4.0 && s < w.coords.len() as f64, "case {case}: {} s, {s:.1} s more than drawn", w.street);
            };
            let rest = |l: &Linkage, k: usize, w: &WalkLeg| {
                let end = *w.coords.last().unwrap();
                let is = |v: i32| { let (a, b) = town.snapper.vertex(v as usize); metres((a as f64 / 1e7, b as f64 / 1e7), end) < 0.01 };
                (if is(l.vertex0[k]) { l.distance0_mm[k] } else if is(l.vertex1[k]) { l.distance1_mm[k] } else { return None })
                    .checked_add(l.distance_to_edge_mm[k])
            };
            for (&stop, &secs) in acc.stops.iter().zip(&acc.secs) {
                let w = access_leg(&st, lat, lon, stop).expect("an access stop has its walk");
                assert_eq!(w.total, secs, "case {case}, stop {stop}");
                assert_eq!(w.street + w.station_s, w.total);
                if w.entrance < 0 {
                    same_length(&w, 0);
                    to_stops += 1;
                } else if let Some(mm) = rest(&town.entrances, w.entrance as usize, &w) {
                    same_length(&w, mm);
                    by_entrance[w.entrance as usize] += 1;
                }
            }
            assert!(access_leg(&st, lat, lon, 999).is_none());
            for (cell, &at) in points.iter().enumerate() {
                let to = Places::new(Some(vec![st.link(cell)]), &[at.0], &[at.1]).unwrap();
                let Some(w) = direct_leg(&st, lat, lon, &to, |_| true).unwrap() else {
                    assert!(acc.direct[cell] >= town.s.max_trip_min * 60, "case {case}, cell {cell}");
                    continue;
                };
                // further than the walks around transit: any trip's limit
                let same = if w.total < town.s.max_walk_min * 60 { w.total == acc.direct[cell] } else { w.total <= acc.direct[cell] };
                assert!(same, "case {case}, cell {cell}: {} for {}", w.total, acc.direct[cell]);
                if let Some(mm) = rest(&town.grid, cell, &w) {
                    same_length(&w, mm);
                    on_foot += 1;
                }
            }
        }
        assert!(to_stops > 300 && by_entrance.iter().all(|&n| n > 0) && on_foot > 800,
                "to stops {to_stops}, by entrance {by_entrance:?}, on foot {on_foot}");
    }

    /// Whole matrices' walks (origin_walks.rs) are the clicks' own, `access_from_walk`'s direct times and access stops: any
    /// walking limit and speed, several threads, points not linked, origins too far from a street, with entrances or not.
    #[test]
    fn many_origins_walk_as_one() {
        let mut rng = Rng(0x0F1E_2D3C_4B5A_6978);
        let (mut reached, mut far, mut n_stops, mut by_entrance) = (0usize, 0usize, 0usize, 0usize);
        for case in 0..60 {
            let (mut town, all) = town(&mut rng);
            town.s = settings(0.7 + rng.next(12) as f32 / 10.0, 1 + rng.next(30) as i32, 5 + rng.next(120) as i32, 4, 60);
            (0..town.grid.edge.len()).filter(|_| rng.chance(10)).for_each(|k| town.grid.edge[k] = -1);
            (0..town.stop.len()).filter(|_| rng.chance(10)).for_each(|k| town.stop_vertex[k] = -1); // no street
            let st = Streets { settings: &town.s, snapper: &town.snapper, member: None, walk: &town.walk, stop_vertex: &town.stop_vertex,
                               stop: &town.stop, grid: &town.grid, shared_grid: None,
                               entrances: (case % 2 == 0).then_some((&town.entrances, &town.pathways)) };
            let at: Vec<(f64, f64)> = (0..700).map(|_| {
                let p = all[rng.next(all.len() as u64) as usize];
                (p.0 + rng.next(20) as f64 * 1e-5, if rng.chance(5) { p.1 + 1.0 } else { p.1 })
            }).collect();
            let points: Vec<usize> = (0..town.grid.edge.len()).rev().filter(|_| rng.chance(80)).collect();
            let w = crate::origin_walks::origin_walks(&st, &at, &points, 1 + rng.next(3) as usize).unwrap();
            let (stop_off, stops, secs) = crate::origin_walks::origin_stops(&st, &at, 1 + rng.next(3) as usize).unwrap();
            for (o, &(lat, lon)) in at.iter().enumerate() {
                let access = stop_off[o] as usize..stop_off[o + 1] as usize;
                let got = w.off[o] as usize..w.off[o + 1] as usize;
                let Some(walk) = origin_walk(&st, lat, lon) else {
                    assert!(!w.linked[o] && got.is_empty() && access.is_empty(), "case {case}, origin {o}");
                    far += 1;
                    continue;
                };
                let Access { stops: s1, secs: s2, direct, .. } = access_from_walk(&st, walk);
                assert!(stops[access.clone()] == s1 && secs[access] == s2, "case {case}, origin {o}: access stops");
                n_stops += s1.len();
                by_entrance += s1.contains(&(town.stop.len() as i32)) as usize;
                let want: Vec<(i32, u8)> = points.iter().enumerate().filter(|p| direct[*p.1] != UNREACHED)
                    .map(|(i, &p)| (i as i32, (direct[p] / 60) as u8)).collect();
                let got: Vec<(i32, u8)> = got.map(|k| (w.points[k], w.minutes[k])).collect();
                assert!(w.linked[o] && got == want, "case {case}, origin {o}: {got:?}, one by one {want:?}");
                reached += want.len();
            }
        }
        assert!(reached > 100_000 && far > 500 && n_stops > 50_000 && by_entrance > 5_000,
                "reached {reached}, not linked {far}, access stops {n_stops}, by an entrance {by_entrance}");
    }
}
