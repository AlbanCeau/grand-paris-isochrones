//! The query engine for the browser: a plain C ABI over `query` (no
//! wasm-bindgen, no JS dependencies). Build:
//!
//!     cargo build --release --target wasm32-unknown-unknown --no-default-features --features wasm
//!
//! Protocol (idf_transit/web/engine.js drives it): the page allocates a buffer
//! (`alloc`), copies an array into it and hands it over with `stage(name, ptr,
//! len, dtype)`; `net_build` / `transit_build` consume the staged arrays and
//! return a handle (0 = error, see `error_ptr`). Queries write their result to
//! a buffer read with `out_ptr` / `out_len`. Single-threaded (a Web Worker).

use crate::on_foot::Places;
use crate::propagation::{CompactEgress, Linkage, MemberEgress};
use crate::query::{Access, Blocks, Network, Pathways, Settings, StreetStore};
use crate::raptor::{Shared, TransferMasks, Transit, UNREACHED};
use crate::rider::{Planner, PlannerRules, RiderTimes};
use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::{Rc, Weak};
use std::sync::Arc;

use crate::answer::{MAX_MINUTES, UNREACHED_BYTE};

/// The system allocator, counting: the bytes allocated now and at most since `heap_peak_reset` (WebAssembly
/// memory never shrinks: its size is the peak, not what is held; ticket #41).
struct Counting;
static mut HEAP_LIVE: usize = 0;
static mut HEAP_PEAK: usize = 0;
unsafe impl std::alloc::GlobalAlloc for Counting {
    unsafe fn alloc(&self, l: std::alloc::Layout) -> *mut u8 {
        let p = std::alloc::System.alloc(l);
        if !p.is_null() { HEAP_LIVE += l.size(); HEAP_PEAK = HEAP_PEAK.max(HEAP_LIVE); }
        p
    }
    unsafe fn dealloc(&self, p: *mut u8, l: std::alloc::Layout) {
        std::alloc::System.dealloc(p, l);
        HEAP_LIVE -= l.size();
    }
    unsafe fn realloc(&self, p: *mut u8, l: std::alloc::Layout, n: usize) -> *mut u8 {
        let q = std::alloc::System.realloc(p, l, n);
        if !q.is_null() { HEAP_LIVE = HEAP_LIVE - l.size() + n; HEAP_PEAK = HEAP_PEAK.max(HEAP_LIVE); }
        q
    }
}
#[global_allocator]
static ALLOC: Counting = Counting;
/// Bytes allocated now.
#[no_mangle]
pub extern "C" fn heap_live() -> f64 { unsafe { HEAP_LIVE as f64 } }
/// Most bytes allocated at once since the last reset; resets it to now.
#[no_mangle]
pub extern "C" fn heap_peak_reset() -> f64 { unsafe { let p = HEAP_PEAK; HEAP_PEAK = HEAP_LIVE; p as f64 } }

#[link(wasm_import_module = "env")]
extern "C" {
    /// performance.now(), from the page (engine.js): timing of a query's phases.
    fn now_ms() -> f64;
}

fn now() -> f64 {
    unsafe { now_ms() }
}

/// (net, transit, lat bits, lon bits, from_time, step between departures)
type SearchKey = (u32, u32, u64, u64, i32, i32);
/// A click's stop times (its access walk is in `last_access`).
type Search = crate::rows::StopRows;

#[derive(Default)]
struct State {
    staged: HashMap<String, (u32, Vec<u8>)>,
    nets: Vec<Option<Network>>,
    transits: Vec<Option<Transit>>,
    /// The last search: (net, transit, lat, lon, from_time) -> access, stop times.
    last: Option<(SearchKey, Option<Search>)>,
    /// The last click's access walk: (net, lat bits, lon bits) -> access (None: not linked).
    last_access: Option<((u32, u64, u64), Option<Access>)>,
    out: Vec<u8>,
    error: String,
    /// The last query's phases, ms: access walk, transit search, propagation.
    timing: [f64; 3],
    /// Per timetable handle: its patterns' line tags (`transit_set_tags`).
    tags: HashMap<u32, Vec<i32>>,
    /// Per network handle: what its finer map needs beyond the network (`net_build`).
    fine_nets: HashMap<u32, FineNet>,
    /// Lattice tiles' points and linkage, (net, step, tx, ty) -> tile, the last used last.
    fine_tiles: Vec<((u32, i32, i32, i32), FineTile)>,
    pending_fine: Option<FineNet>,
    /// The finer map under way (`fine_start`, `fine_run`).
    fine_job: Option<FineJob>,
    /// Networks built from now on keep their streets' vertex coordinates sparse (`set_sparse_streets`).
    sparse_streets: bool,
    /// A timed departure's trip counts on the compared network, one per grid point (`set_keep`): the median over
    /// that many trips at most (propagation::timed_pick_keep). None: alone.
    keep: Option<Vec<u8>>,
    /// Networks' lines (`lines_build`), by handle.
    lines: Vec<Option<crate::answer::Lines>>,
    /// Where the grid's points are (`set_places`), for the trips entirely on foot (on_foot.rs).
    places: Option<Places>,
    /// The points of the streets that come without them (`set_shapes`), for the trip detail's walks.
    shapes: Option<Arc<crate::snap::Shapes>>,
    /// Residents and jobs per grid point, for the reach curves (`set_weights`).
    weights: Option<(Vec<f64>, Vec<f64>)>,
    /// Whether the last `answer` kept the compared network's trip counts (a timed comparison).
    kept: bool,
    /// A master network's day as its members' timetables share it (`transit_build`), by key, while a timetable
    /// uses it (ticket #45 step 10: one copy of a master's data, each network a member mask over it).
    cores: HashMap<String, TransitCore>,
    /// A master network's egress table as its members' networks share it (`net_build`), by key, while a network
    /// uses it.
    egresses: HashMap<String, Arc<CompactEgress>>,
    /// A master network's street store (`StreetStore`), by key, while a network uses it (the networks hold it).
    street_stores: HashMap<String, Weak<RefCell<StreetStore>>>,
    /// The timed rider's planners (`planner_build`), by handle, and the timetables they plan on
    /// (`transit_set_planner`): a timetable with one answers timed maps and routes with the rider (ticket #60).
    planners: Vec<Option<Arc<Planner>>>,
    transit_planner: HashMap<u32, Arc<Planner>>,
    /// The last timed rider searches, as `last` (the access walk is in `last_access`: a query loads its click's
    /// streets first, which walks again for another network), the latest last; with the plans' tags or not.
    last_riders: Vec<(SearchKey, Option<(RiderTimes, bool)>)>,
    /// How many timed rider searches are kept (`set_riders_kept`): 1, or 2 off the low-memory mode, a timed
    /// comparison's two networks (its hover routes and finer maps read either).
    riders_kept: usize,
}

impl State {
    /// Lets go of the shared arrays no timetable or network uses any more (the cache holds one reference).
    fn drop_unused(&mut self) {
        self.cores.retain(|_, c| Arc::strong_count(&c.departures) > 1);
        self.egresses.retain(|_, e| Arc::strong_count(e) > 1);
    }
}

/// The compared network's trip counts for the timed maps and routes that follow (staged as `keep`, u8 per grid
/// point; nothing staged: cleared). 1 = done, 0 = error.
#[no_mangle]
pub extern "C" fn set_keep() -> u32 {
    with(|s| {
        if !has(s, "keep") {
            s.keep = None;
            return 1;
        }
        match bytes(s, "keep") {
            Ok(k) => { s.keep = Some(k); 1 }
            Err(e) => fail(s, e),
        }
    })
}

/// A network's station exits as the finer map leaves through them (fine::Exits): the outbound
/// pathways by entrance (CSR: stops, mm) and the stops having one (sorted).
#[derive(Default)]
struct FineNet {
    exit_offsets: Vec<usize>,
    exit_stops: Vec<i32>,
    exit_mm: Vec<i64>,
    stops_with_exits: Vec<i32>,
}

/// A tile's points (degrees) and their linkage (edge, v0, v1, d0, d1, dte; None until snapped).
struct FineTile {
    lat: Vec<f64>,
    lon: Vec<f64>,
    link: Option<[Vec<i32>; 6]>,
}

/// Points kept in `fine_tiles` (~70 bytes each).
const FINE_CACHE_POINTS: usize = 600_000;

thread_local! {
    static STATE: RefCell<State> = RefCell::new(State::default());
}

fn with<R>(f: impl FnOnce(&mut State) -> R) -> R {
    STATE.with(|s| f(&mut s.borrow_mut()))
}

// ---- memory ---------------------------------------------------------------
#[no_mangle]
pub extern "C" fn alloc(len: usize) -> *mut u8 {
    let mut v = Vec::<u8>::with_capacity(len.max(1));
    let p = v.as_mut_ptr();
    std::mem::forget(v);
    p
}

/// Frees a buffer from `alloc` that wasn't staged.
///
/// # Safety
/// `ptr` and `len` must come from one `alloc` call.
#[no_mangle]
pub unsafe extern "C" fn dealloc(ptr: *mut u8, len: usize) {
    drop(Vec::from_raw_parts(ptr, 0, len.max(1)));
}

/// Hands an `alloc` buffer of `len` bytes over as array `name`. dtype: 0 = u8
/// (bool), 1 = i32, 2 = i64, 3 = f64, 4 = u16 (little-endian).
///
/// # Safety
/// `ptr` must come from `alloc(len)`, `name_ptr` must point to `name_len` UTF-8 bytes.
#[no_mangle]
pub unsafe extern "C" fn stage(name_ptr: *const u8, name_len: usize, ptr: *mut u8, len: usize, dtype: u32) {
    let name = String::from_utf8_lossy(std::slice::from_raw_parts(name_ptr, name_len)).into_owned();
    let data = Vec::from_raw_parts(ptr, len, len.max(1));
    with(|s| s.staged.insert(name, (dtype, data)));
}

/// Decodes a brotli stream (the static site's files, static_site.py `_br`) from an
/// `alloc` buffer of `len` bytes, which it frees, into `out`. 1 = done, 0 = error.
/// The caller copies `out` and then calls `out_free`, so a large file doesn't keep
/// its size reserved in the heap.
///
/// # Safety
/// `ptr` must come from `alloc(len)`.
#[no_mangle]
pub unsafe extern "C" fn unbrotli(ptr: *mut u8, len: usize) -> u32 {
    unbrotli_sized(ptr, len, 0)
}

/// `unbrotli` with the decoded size known (`out_len` bytes; 0: unknown): the output is reserved once at that size.
/// Grown by doubling instead, an 18.8 MB array passed through 16 and 32 MB buffers at once, and WebAssembly memory
/// never shrinks: the page kept that peak for good (the web version on a 2 GB tablet, 2026-12-14).
///
/// # Safety
/// `ptr` must come from `alloc(len)`.
#[no_mangle]
pub unsafe extern "C" fn unbrotli_sized(ptr: *mut u8, len: usize, out_len: usize) -> u32 {
    let input = Vec::from_raw_parts(ptr, len, len.max(1));
    let mut out = Vec::with_capacity(if out_len > 0 { out_len } else { len * 4 });
    let r = brotli_decompressor::BrotliDecompress(&mut &input[..], &mut out);
    drop(input);
    with(|s| match r {
        Ok(()) => {
            s.out = out;
            1
        }
        Err(e) => {
            s.error = format!("brotli: {e}");
            0
        }
    })
}

/// `stage` from a brotli stream: decodes the `alloc` buffer of `len` bytes (freed) straight into array `name`
/// (`out_len`: its decoded size, 0 unknown). The decoded bytes never pass through JavaScript, where each was a
/// copy (~60-100 MB a network) left to the garbage collector: on a 2 GB tablet, the margin that killed the page.
/// 1 = done, 0 = error.
///
/// # Safety
/// `ptr` must come from `alloc(len)`, `name_ptr` must point to `name_len` UTF-8 bytes.
#[no_mangle]
pub unsafe extern "C" fn stage_brotli(name_ptr: *const u8, name_len: usize, ptr: *mut u8, len: usize, dtype: u32,
                                      out_len: usize) -> u32 {
    let name = String::from_utf8_lossy(std::slice::from_raw_parts(name_ptr, name_len)).into_owned();
    let input = Vec::from_raw_parts(ptr, len, len.max(1));
    let mut out = Vec::with_capacity(if out_len > 0 { out_len } else { len * 4 });
    let r = brotli_decompressor::BrotliDecompress(&mut &input[..], &mut out);
    drop(input);
    with(|s| match r {
        Ok(()) => {
            s.staged.insert(name, (dtype, out));
            1
        }
        Err(e) => {
            s.error = format!("brotli ({name}): {e}");
            0
        }
    })
}

/// A small device (the page's LOW_MEMORY): networks built after this keep the coordinates of the street vertices
/// loaded only (a map), not arrays over the region's vertices (14 MB). Same results; the finer map, off there,
/// would be slower (no coordinates for its spatial shortcut).
#[no_mangle]
pub extern "C" fn set_sparse_streets(on: u32) {
    with(|s| s.sparse_streets = on != 0);
}

/// How many timed rider searches are kept (1 by default: a 2 GB device's memory; 2 elsewhere: a timed comparison
/// keeps both networks' for its hover routes and finer maps, +13 MB).
#[no_mangle]
pub extern "C" fn set_riders_kept(n: u32) {
    with(|s| {
        s.riders_kept = (n as usize).max(1);
        let drop = s.last_riders.len().saturating_sub(s.riders_kept);
        s.last_riders.drain(..drop);
    })
}

/// Releases `out` (after a large result was copied out).
#[no_mangle]
pub extern "C" fn out_free() {
    with(|s| s.out = Vec::new());
}

#[no_mangle]
pub extern "C" fn out_ptr() -> *const u8 {
    with(|s| s.out.as_ptr())
}

#[no_mangle]
pub extern "C" fn out_len() -> usize {
    with(|s| s.out.len())
}

#[no_mangle]
pub extern "C" fn error_ptr() -> *const u8 {
    with(|s| s.error.as_ptr())
}

#[no_mangle]
pub extern "C" fn error_len() -> usize {
    with(|s| s.error.len())
}

/// Departures searched every `step_s` seconds (60: exact, R5's; more: faster, the window
/// sampled). 1 = done, 0 = error.
#[no_mangle]
pub extern "C" fn net_set_step(net: u32, step_s: i32) -> u32 {
    with(|s| {
        let Some(Some(n)) = s.nets.get_mut(net as usize - 1) else { return fail(s, "no such network".into()) };
        if step_s < 60 || step_s % 60 != 0 || (n.settings.window_min * 60) % step_s != 0 {
            return fail(s, format!("step {step_s}: whole minutes dividing the window"));
        }
        n.settings.step_s = step_s;  // part of the last search's key: no reuse across steps
        1
    })
}

/// The reduction over the window: R5's percentile (0, 100], or `propagation::TIMED` (0): a departure timed to the
/// timetable (`timed_pick`), for maps, routes and finer maps alike. 1 = done, 0 = error.
#[no_mangle]
pub extern "C" fn net_set_percentile(net: u32, percentile: f64) -> u32 {
    with(|s| {
        let Some(Some(n)) = s.nets.get_mut(net as usize - 1) else { return fail(s, "no such network".into()) };
        if !(percentile == crate::propagation::TIMED || (percentile > 0.0 && percentile <= 100.0)) {
            return fail(s, format!("percentile {percentile}: in (0, 100], or 0 for a timed departure"));
        }
        n.settings.percentiles[0] = percentile;
        1
    })
}

/// The last query's phase `i` in ms: 0 access walk, 1 transit search, 2 propagation.
#[no_mangle]
pub extern "C" fn timing(i: u32) -> f64 {
    with(|s| s.timing.get(i as usize).copied().unwrap_or(-1.0))
}

// ---- staged arrays --------------------------------------------------------
fn take(s: &mut State, name: &str) -> Result<(u32, Vec<u8>), String> {
    s.staged.remove(name).ok_or_else(|| format!("array {name} not staged"))
}

/// A staged integer array decoded straight into `T` by `f` (no wider copy on the way: WebAssembly memory never
/// shrinks, so a transient i64 copy of a 6 M-entry array would stay reserved for the page's life).
fn decode<T>(s: &mut State, name: &str, f: impl Fn(i64) -> Option<T>, what: &str) -> Result<Vec<T>, String> {
    let (dtype, b) = take(s, name)?;
    let bad = || format!("{name}: {what}");
    let mut out = Vec::new();
    match dtype {
        0 => { out.reserve_exact(b.len()); for &x in &b { out.push(f(x as i64).ok_or_else(bad)?); } }
        1 => { let c = b.as_chunks::<4>().0; out.reserve_exact(c.len());
               for x in c { out.push(f(i32::from_le_bytes(*x) as i64).ok_or_else(bad)?); } }
        2 => { let c = b.as_chunks::<8>().0; out.reserve_exact(c.len());
               for x in c { out.push(f(i64::from_le_bytes(*x)).ok_or_else(bad)?); } }
        4 => { let c = b.as_chunks::<2>().0; out.reserve_exact(c.len());
               for x in c { out.push(f(u16::from_le_bytes(*x) as i64).ok_or_else(bad)?); } }
        _ => return Err(format!("{name}: not an integer array")),
    }
    Ok(out)
}

fn ints(s: &mut State, name: &str) -> Result<Vec<i64>, String> {
    decode(s, name, Some, "")
}

fn i32s(s: &mut State, name: &str) -> Result<Vec<i32>, String> {
    decode(s, name, |x| i32::try_from(x).ok(), "beyond i32")
}

fn usizes(s: &mut State, name: &str) -> Result<Vec<usize>, String> {
    decode(s, name, |x| usize::try_from(x).ok(), "negative")
}

fn bools(s: &mut State, name: &str) -> Result<Vec<bool>, String> {
    decode(s, name, |x| Some(x != 0), "")
}

/// A staged u8 array as it is (the egress seconds' byte planes).
fn bytes(s: &mut State, name: &str) -> Result<Vec<u8>, String> {
    match take(s, name)? {
        (0, b) => Ok(b),
        _ => Err(format!("{name}: not a u8 array")),
    }
}

fn has(s: &State, name: &str) -> bool {
    s.staged.contains_key(name)
}

fn linkage(s: &mut State, prefix: &str) -> Result<Linkage, String> {
    Ok(Linkage {
        edge: i32s(s, &format!("{prefix}link0"))?,
        vertex0: i32s(s, &format!("{prefix}link1"))?,
        vertex1: i32s(s, &format!("{prefix}link2"))?,
        distance0_mm: i32s(s, &format!("{prefix}link3"))?,
        distance1_mm: i32s(s, &format!("{prefix}link4"))?,
        distance_to_edge_mm: i32s(s, &format!("{prefix}link5"))?,
    })
}

fn push<T>(v: &mut Vec<Option<T>>, x: T) -> u32 {
    v.push(Some(x));
    v.len() as u32 // handles start at 1
}

fn fail(s: &mut State, e: String) -> u32 {
    s.error = e;
    s.staged.clear();
    0
}

// ---- building -------------------------------------------------------------
/// A network whose streets come block by block (`net_add_block`), from staged
/// arrays: net.params (i32: n_vertices, n_pairs, n_points, then the block grid
/// lat0, lon0, dlat, dlon, nrow, ncol, then the network's member bit in its
/// master network), streets.stop_vertex, streets.stop, egress.counts /
/// egress.stops (delta-coded per point) / egress.secs (u16) / egress.member (the
/// master's pruned egress table, prune.rs), and when present entrances.link*
/// and pathways.*.
#[no_mangle]
pub extern "C" fn net_build(walk_speed_mode: f32, walk_mm: i32, off_mm: i32, max_walk_min: i32, max_trip_min: i32,
                            max_rides: u32, window_min: i32, percentile: f64, board_wait_sec: i32) -> u32 {
    with(|s| {
        let mut new_egress = None;
        let r = (|| -> Result<Network, String> {
            let params = i32s(s, "net.params")?;
            let [nv, np, npts, lat0, lon0, dlat, dlon, nrow, ncol, member, secs_step] = params[..] else {
                return Err("net.params: 11 values".into());
            };
            if !(0..8).contains(&member) {
                return Err("net.params: member bit 0-7".into());
            }
            let (n_vertices, n_pairs, n_points) = (nv as usize, np as usize, npts as usize);
            let (egress, new) = member_egress(s, n_points, member as u32, secs_step, walk_mm)?;
            new_egress = new;
            let entrances = if has(s, "entrances.link0") {
                let link = linkage(s, "entrances.")?;
                let pw = Pathways {
                    entrance: i32s(s, "pathways.entrance")?,
                    stop: i32s(s, "pathways.stop")?,
                    mm: ints(s, "pathways.mm")?,
                    station_stops: i32s(s, "pathways.station_stops")?,
                };
                Some((link, pw))
            } else {
                None
            };
            let mut fine = FineNet::default();
            if has(s, "pathways.out_entrance") {
                let (ent, st, mm) = (i32s(s, "pathways.out_entrance")?, i32s(s, "pathways.out_stop")?, ints(s, "pathways.out_mm")?);
                let n_ent = entrances.as_ref().map_or(0, |(l, _)| l.edge.len());
                if st.len() != ent.len() || mm.len() != ent.len() || ent.iter().any(|&e| e < 0 || e as usize >= n_ent) {
                    return Err("pathways.out_*: inconsistent".into());
                }
                let mut order: Vec<usize> = (0..ent.len()).collect();
                order.sort_by_key(|&k| ent[k]);
                let mut offsets = vec![0usize; n_ent + 1];
                for &e in &ent {
                    offsets[e as usize + 1] += 1;
                }
                for e in 0..n_ent {
                    offsets[e + 1] += offsets[e];
                }
                fine.exit_stops = order.iter().map(|&k| st[k]).collect();
                fine.exit_mm = order.iter().map(|&k| mm[k]).collect();
                fine.exit_offsets = offsets;
                fine.stops_with_exits = st.clone();
                fine.stops_with_exits.sort_unstable();
                fine.stops_with_exits.dedup();
            }
            // the stops without a street, written with another vertex in the files (web_master.py): -1, as in a bundle
            let mut stop_vertex = i32s(s, "streets.stop_vertex")?;
            if has(s, "streets.no_vertex") {
                for i in i32s(s, "streets.no_vertex")? {
                    *stop_vertex.get_mut(i as usize).ok_or("streets.no_vertex: out of range")? = -1;
                }
            }
            s.pending_fine = Some(fine);
            // the master's street store, shared with its other member networks (`net.streets`: its key)
            let key = if has(s, "net.streets") { strings(s, "net.streets")?.pop() } else { None };
            s.street_stores.retain(|_, w| w.strong_count() > 0);
            let streets = match key.as_ref().and_then(|k| s.street_stores.get(k)).and_then(|w| w.upgrade()) {
                Some(st) => st,
                None => {
                    let n_blocks = (nrow.max(0) * ncol.max(0)) as usize;
                    let st = Rc::new(RefCell::new(StreetStore::new(n_vertices, n_pairs, n_points, n_blocks, s.sparse_streets)?));
                    if let Some(k) = key {
                        s.street_stores.insert(k, Rc::downgrade(&st));
                    }
                    st
                }
            };
            let walk = {
                let st = streets.borrow();
                if st.snapper.n_vertices() != n_vertices || st.grid.mask.len() != n_points
                    || st.loaded.len() != (nrow.max(0) * ncol.max(0)) as usize {
                    return Err("net.streets: another network's streets".into());
                }
                st.walk_for(member as u32)
            };
            Ok(Network {
                settings: Settings { walk_speed_mode, walk_mm, off_mm, max_walk_min, max_trip_min,
                                     max_rides: max_rides as usize, window_min, percentiles: vec![percentile], step_s: 60,
                                     board_wait_sec },
                streets,
                walk,
                n_vertices,
                stop_vertex,
                stop: i32s(s, "streets.stop")?,
                n_points,
                egress,
                entrances,
                blocks: Some(Blocks::new([lat0, lon0, dlat, dlon, nrow, ncol], member as u32)),
            })
        })();
        match r {
            Ok(n) => {
                s.staged.clear();
                if let Some((k, t)) = new_egress {
                    s.egresses.insert(k, t);
                }
                let h = push(&mut s.nets, n);
                let fine = s.pending_fine.take().unwrap_or_default();
                s.fine_nets.insert(h, fine);
                h
            }
            Err(e) => fail(s, e),
        }
    })
}

/// A master network's egress table from its staged arrays (net_build): `egress.counts`,
/// `egress.stops` (delta-coded per point), the walking seconds as `egress.secs` or (static_site
/// master_egress) `egress.secs_lo` / `_hi` (each minus the previous point's for the same stop
/// and rank, zigzag, two byte planes; bins of `secs_step` s, 1: exact). Every member's entries:
/// a member reads its own through its bits (`member_egress`). Decoded into u16 arrays a step at
/// a time, freeing each staged array once read: WebAssembly memory never shrinks, so the peak
/// stays reserved (i32 copies of everything took ~100 MB).
fn master_egress(s: &mut State, n_points: usize, secs_step: i32, walk_mm: i32) -> Result<CompactEgress, String> {
    let bad = || "egress arrays are inconsistent".to_string();
    let counts = decode(s, "egress.counts", |x| u32::try_from(x).ok(), "negative")?;
    if counts.len() != n_points {
        return Err(bad());
    }
    let mut offsets = Vec::with_capacity(n_points + 1);
    offsets.push(0u32);
    for &c in &counts {
        offsets.push(offsets.last().unwrap().checked_add(c).ok_or_else(bad)?);
    }
    drop(counts);
    let n = *offsets.last().unwrap() as usize;
    // stops: undo the deltas within each point
    let mut stops = decode(s, "egress.stops", |x| u16::try_from(x).ok(), "beyond u16")?;
    if stops.len() != n {
        return Err(bad());
    }
    for w in offsets.windows(2) {
        for k in w[0] as usize + 1..w[1] as usize {
            stops[k] = stops[k].checked_add(stops[k - 1]).ok_or("egress stops beyond u16")?;
        }
    }
    // seconds (bins): as is, or undo the prediction from the previous point's entry with the same
    // (stop, rank among the point's entries for that stop)
    let mut secs: Vec<u16> = if has(s, "egress.secs_lo") {
        let (lo, hi) = (bytes(s, "egress.secs_lo")?, bytes(s, "egress.secs_hi")?);
        if lo.len() != n || hi.len() != n {
            return Err(bad());
        }
        let mut v: Vec<u16> = Vec::with_capacity(n);
        for (p, w) in offsets.windows(2).enumerate() {
            let (a, b) = (w[0] as usize, w[1] as usize);
            let (pa, pb) = if p > 0 { (offsets[p - 1] as usize, a) } else { (0, 0) };
            let (mut j, mut rank, mut prank) = (pa, 0, 0);
            for k in a..b {
                let z = (hi[k] as i32) << 8 | lo[k] as i32;
                let mut x = (z >> 1) ^ -(z & 1);
                rank = if k > a && stops[k] == stops[k - 1] { rank + 1 } else { 0 };
                while j < pb && (stops[j], prank) < (stops[k], rank) {
                    j += 1;
                    prank = if j < pb && j > pa && stops[j] == stops[j - 1] { prank + 1 } else { 0 };
                }
                if j < pb && stops[j] == stops[k] && prank == rank {
                    x += v[j] as i32;
                }
                v.push(u16::try_from(x).map_err(|_| "egress seconds beyond u16")?);
            }
        }
        v
    } else {
        decode(s, "egress.secs", |x| u16::try_from(x).ok(), "beyond u16")?
    };
    if secs.len() != n {
        return Err(bad());
    }
    // rounded (secs_step > 1): the bin's middle (static_site.master_egress)
    let (step, mid) = (secs_step.max(1), (secs_step.max(1) - 1) / 2);
    if step > 1 {
        for x in secs.iter_mut() {
            *x = u16::try_from(*x as i32 * step + mid).map_err(|_| "egress seconds beyond u16")?;
        }
    }
    Ok(CompactEgress { offsets, stops, secs, walk_mm })
}

/// A member's egress (`MemberEgress`): its master's table, from key `net.egress` when another member's network
/// holds it (`net_has_egress`), else decoded from the staged arrays (`master_egress`), and the member's bits from
/// `egress.member`. Also returns the table to keep under its key when it was decoded here.
type NewEgress = Option<(String, Arc<CompactEgress>)>;
fn member_egress(s: &mut State, n_points: usize, member: u32, secs_step: i32, walk_mm: i32)
                 -> Result<(MemberEgress, NewEgress), String> {
    let key = if has(s, "net.egress") { strings(s, "net.egress")?.pop() } else { None };
    let (table, new) = match key.as_ref().and_then(|k| s.egresses.get(k)) {
        Some(t) => (t.clone(), None),
        None => {
            let t = Arc::new(master_egress(s, n_points, secs_step, walk_mm)?);
            (t.clone(), key.map(|k| (k, t)))
        }
    };
    if table.offsets.len() != n_points + 1 || table.walk_mm != walk_mm {
        return Err("egress table: another network's (points, walking speed)".into());
    }
    let bits = member_bits(s, "egress.member", member, table.stops.len())?;
    Ok((MemberEgress { table, bits }, new))
}

/// One bit per item, set where the item is the member's: bit `member` of the staged u8 masks `name` (every item
/// when they aren't staged, a network alone), read straight from the staged bytes.
fn member_bits(s: &mut State, name: &str, member: u32, n: usize) -> Result<Vec<u64>, String> {
    let mut bits = vec![0u64; n.div_ceil(64)];
    if !has(s, name) {
        for k in 0..n {
            bits[k >> 6] |= 1 << (k & 63);
        }
        return Ok(bits);
    }
    let m = bytes(s, name)?;
    if m.len() != n {
        return Err(format!("{name}: one flag per item"));
    }
    for (k, &x) in m.iter().enumerate() {
        if (x >> member) & 1 == 1 {
            bits[k >> 6] |= 1 << (k & 63);
        }
    }
    Ok(bits)
}

/// Adds street block `block` to a network: `len` bytes from `alloc` (the
/// gunzipped block file; 0: a block without streets). `for_walks` 1: what a walk takes only (`StreetStore::walked`), for the
/// blocks `on_foot`, `fine_on_foot`, `route` and `detail` ask for. 1 = done, 0 = error.
///
/// # Safety
/// `ptr` must come from `alloc(len)`; it is freed here.
#[no_mangle]
pub unsafe extern "C" fn net_add_block(net: u32, block: u32, ptr: *mut u8, len: usize, for_walks: u32) -> u32 {
    let bytes = Vec::from_raw_parts(ptr, len, len.max(1));
    with(|s| {
        let Some(Some(n)) = s.nets.get_mut(net as usize - 1) else { return fail(s, "no such network".into()) };
        // the last click's walk stays: it was kept because every street it needed was here (`access`), and its search with it
        match n.add_block(block, &bytes, for_walks != 0) {
            Ok(()) => 1,
            Err(e) => fail(s, e),
        }
    })
}

/// Whether street block `block` is loaded in a network's store (by it or another member of its master: the
/// store is the only record of what is loaded, as it may be dropped and made again). 1 = loaded.
#[no_mangle]
pub extern "C" fn net_block_loaded(net: u32, block: u32) -> u32 {
    with(|s| match s.nets.get(net as usize - 1).and_then(|n| n.as_ref()) {
        Some(n) => n.streets.borrow().loaded.get(block as usize).copied().unwrap_or(false) as u32,
        None => 0,
    })
}

/// Empties a network's street store (all its master's networks share it: `StreetStore::reset`), past the page's
/// budget of pairs (worker.js): the clicks that follow read their blocks again. 1 = done, 0 = error.
#[no_mangle]
pub extern "C" fn net_streets_reset(net: u32) -> u32 {
    with(|s| {
        let Some(Some(n)) = s.nets.get(net as usize - 1) else { return fail(s, "no such network".into()) };
        let store = n.streets.clone();
        if let Err(e) = store.borrow_mut().reset() {
            return fail(s, e);
        }
        // the networks on this store let go of the old walk graph now, not at their next click
        for n in s.nets.iter_mut().flatten().filter(|n| Rc::ptr_eq(&n.streets, &store)) {
            if let Some(bl) = n.blocks.as_mut() {
                n.walk = store.borrow().walk_for(bl.member);
                bl.sync_walk(store.borrow().version());
            }
        }
        s.last_access = None;
        s.fine_tiles.clear();
        1
    })
}

/// The street pairs a network's store holds (the streets loaded for its master's members).
#[no_mangle]
pub extern "C" fn net_street_pairs(net: u32) -> u32 {
    with(|s| s.nets.get(net as usize - 1).and_then(|n| n.as_ref()).map_or(0, |n| n.streets.borrow().n_pairs_loaded() as u32))
}

/// The street blocks a click at (lat, lon) still needs, as u32s in the output
/// buffer; returns their count (0: ready to query) or -1 on error. Call again
/// after loading them: the walk may reach further.
#[no_mangle]
pub extern "C" fn net_need(net: u32, lat: f64, lon: f64) -> i32 {
    with(|s| match access(s, net, lat, lon) {
        Ok(missing) => {
            s.out = missing.iter().flat_map(|b| b.to_le_bytes()).collect();
            missing.len() as i32
        }
        Err(e) => {
            s.error = e;
            -1
        }
    })
}

/// The click's access walk, kept in `last_access`; Ok(missing blocks).
fn access(s: &mut State, net: u32, lat: f64, lon: f64) -> Result<Vec<u32>, String> {
    let key = (net, lat.to_bits(), lon.to_bits());
    let n = s.nets.get_mut(net as usize - 1).and_then(|n| n.as_mut()).ok_or("no such network")?;
    n.prepare()?; // the same click with more streets since (`net_add_block`): the finer map walks on them
    if s.last_access.as_ref().is_some_and(|(k, _)| *k == key) {
        return Ok(Vec::new());
    }
    // another point: the last click's walk and search let go first, not after this walk (its vertex times, its stop
    // times: ~20 MB less at the browser engine's peak, ticket #41); asked again, they are computed again (the same)
    s.last_access = None;
    s.last = None;
    let t = now();
    let r = n.access(lat, lon);
    s.timing[0] = now() - t;
    match r {
        Ok(acc) => {
            s.last_access = Some((key, acc));
            Ok(Vec::new())
        }
        Err(missing) => Ok(missing),
    }
}

/// A master network's transfers from staged `<pre>_offsets` (per stop, into the pairs), `<pre>_targets`
/// (delta-coded per stop), `<pre>_values` and `<pre>_member`: the CSR of (target, value) pairs as Transit holds
/// them, every member's, and per pair its members (`Transit::transfer_masks`; all of them when `_member` isn't
/// staged). `<pre>_secs` instead of `<pre>_values`: street transfers in whole seconds at the walking speed
/// `walk_mm` (mm/s), turned back into millimetres: the search divides them by that speed again (same seconds) and
/// compares them with the walk limit (same answer, see static_site).
type MasterTransfers = (Shared<usize>, Shared<i32>, Shared<u8>);
fn master_transfers(s: &mut State, pre: &str, n_stops: usize, walk_mm: i32) -> Result<MasterTransfers, String> {
    let off = usizes(s, &format!("{pre}_offsets"))?;
    let mut tg = i32s(s, &format!("{pre}_targets"))?;
    let val = if has(s, &format!("{pre}_secs")) {
        i32s(s, &format!("{pre}_secs"))?.into_iter().map(|x| x * walk_mm).collect()
    } else {
        i32s(s, &format!("{pre}_values"))?
    };
    let masks = if has(s, &format!("{pre}_member")) { bytes(s, &format!("{pre}_member"))? } else { vec![u8::MAX; tg.len()] };
    if off.len() != n_stops + 1 || val.len() != tg.len() || masks.len() != tg.len() || off[n_stops] != tg.len() {
        return Err(format!("{pre}: inconsistent"));
    }
    let (mut o, mut pairs) = (Vec::with_capacity(n_stops + 1), Vec::with_capacity(2 * tg.len()));
    o.push(0);
    for st in 0..n_stops {
        for k in off[st]..off[st + 1] {
            if k > off[st] {
                tg[k] += tg[k - 1];
            }
            pairs.extend_from_slice(&[tg[k], val[k]]);
        }
        o.push(pairs.len());
    }
    Ok((Shared::new(o), Shared::new(pairs), Shared::new(masks)))
}

/// A timetable from staged arrays transit.* (static_site.py `encode_transit`):
/// a bundle's transit-<date>/ with arrivals coded as each trip's hops minus the
/// previous trip's (`arrival_codes`), departures as dwell over arrivals, and
/// transfers delta-coded; for a family's master network, the member's patterns
/// (`pattern_member`) and transfers only. `member`: the bit in the masks.
#[no_mangle]
pub extern "C" fn transit_build(n_stops: u32, member: u32, walk_mm: i32) -> u32 {
    with(|s| {
        let mut new_core = None;
        let r = (|| -> Result<Transit, String> {
            let n_stops = n_stops as usize;
            // the master's day, decoded once for all its members (`transit.core`: its key)
            let key = if has(s, "transit.core") { strings(s, "transit.core")?.pop() } else { None };
            let core = match key.as_ref().and_then(|k| s.cores.get(k)) {
                Some(c) => c.clone(),
                None => {
                    let c = transit_core(s, n_stops, walk_mm)?;
                    new_core = key.map(|k| (k, c.clone()));
                    c
                }
            };
            if core.walk_mm != walk_mm || core.street_transfer_offsets.len() != n_stops + 1 {
                return Err("transit.core: another network's timetable (stops, walking speed)".into());
            }
            // the member's patterns: the master's running ones with its bit; its transfers: the pairs with its bit
            let running = core.running.iter().zip(core.pattern_member.iter()).map(|(&r, &m)| r && (m >> member) & 1 == 1).collect();
            let t = Transit {
                n_stops,
                pattern_offsets: core.pattern_offsets,
                pattern_stops: core.pattern_stops,
                pickup: core.pickup,
                dropoff: core.dropoff,
                running,
                no_overtaking: core.no_overtaking,
                n_trips: core.n_trips,
                time_offsets: core.time_offsets,
                departures: core.departures,
                arrivals: core.arrivals,
                stop_pattern_offsets: core.stop_pattern_offsets,
                stop_patterns: core.stop_patterns,
                street_transfer_offsets: core.street_transfer_offsets,
                street_transfers: core.street_transfers,
                gtfs_transfer_offsets: core.gtfs_transfer_offsets,
                gtfs_transfers: core.gtfs_transfers,
                transfer_masks: Some(TransferMasks { street: core.street_masks, gtfs: core.gtfs_masks, member }),
            };
            let np = t.running.len();
            let ok = t.pattern_offsets.len() == np + 1
                && t.pattern_offsets[np] == t.pattern_stops.len()
                && t.stop_pattern_offsets.len() == t.n_stops + 1
                && t.street_transfer_offsets.len() == t.n_stops + 1
                && t.gtfs_transfer_offsets.len() == t.n_stops + 1
                && t.pickup.len() == t.pattern_stops.len()
                && t.n_trips.len() == np
                && t.time_offsets.len() == np
                && (0..np).all(|p| {
                    t.time_offsets[p] + t.n_trips[p] * (t.pattern_offsets[p + 1] - t.pattern_offsets[p])
                        <= t.departures.len()
                });
            if !ok {
                return Err("timetable arrays are inconsistent".into());
            }
            Ok(t)
        })();
        match r {
            Ok(t) => {
                s.staged.clear();
                if let Some((k, c)) = new_core {
                    s.cores.insert(k, c);
                }
                push(&mut s.transits, t)
            }
            Err(e) => fail(s, e),
        }
    })
}

/// What the timetables of a master network's members share for one day (`transit_build`): every array but which
/// patterns run for the member and its transfers. ~45 MB for the region's day: decoded once, not once a network.
#[derive(Clone)]
struct TransitCore {
    pattern_offsets: Shared<usize>,
    pattern_stops: Shared<i32>,
    pickup: Shared<bool>,
    dropoff: Shared<bool>,
    no_overtaking: Shared<bool>,
    n_trips: Shared<usize>,
    time_offsets: Shared<usize>,
    departures: Shared<i32>,
    arrivals: Shared<i32>,
    stop_pattern_offsets: Shared<usize>,
    stop_patterns: Shared<u32>,
    /// The master's running patterns, and per pattern its members.
    running: Vec<bool>,
    pattern_member: Vec<u8>,
    /// Every member's transfers, with their members (`master_transfers`), at the walking speed `walk_mm`.
    street_transfer_offsets: Shared<usize>,
    street_transfers: Shared<i32>,
    street_masks: Shared<u8>,
    gtfs_transfer_offsets: Shared<usize>,
    gtfs_transfers: Shared<i32>,
    gtfs_masks: Shared<u8>,
    walk_mm: i32,
}

/// The shared arrays from the staged transit.* files.
fn transit_core(s: &mut State, n_stops: usize, walk_mm: i32) -> Result<TransitCore, String> {
    let pattern_offsets = usizes(s, "transit.pattern_offsets")?;
    let n_trips = usizes(s, "transit.n_trips")?;
    let time_offsets = usizes(s, "transit.time_offsets")?;
    let np = n_trips.len();
    if pattern_offsets.len() != np + 1 || time_offsets.len() != np {
        return Err("timetable arrays are inconsistent".into());
    }
    let mut arrivals = i32s(s, "transit.arrival_codes")?;
    let mut dwell = i32s(s, "transit.dwell")?;
    for p in 0..np {
        let (len, n, base) = (pattern_offsets[p + 1] - pattern_offsets[p], n_trips[p], time_offsets[p]);
        if base + n * len > arrivals.len() {
            return Err("timetable arrays are inconsistent".into());
        }
        for t in 0..n {  // hops of trip t = codes + hops of trip t - 1
            for k in 0..len {
                if t > 0 {
                    arrivals[base + t * len + k] += arrivals[base + (t - 1) * len + k];
                }
            }
        }
        for t in (0..n).rev() {  // hops -> times (after the next trip used this trip's hops)
            for k in 1..len {
                arrivals[base + t * len + k] += arrivals[base + t * len + k - 1];
            }
        }
    }
    if dwell.len() != arrivals.len() {
        return Err("transit.dwell: one per arrival".into());
    }
    for (d, a) in dwell.iter_mut().zip(&arrivals) {  // departures = arrivals + dwell, in place (no third copy)
        *d += a;
    }
    let mut departures = dwell;
    let mut no_overtaking = bools(s, "transit.no_overtaking")?;
    if has(s, "stretch.gaps") {  // the network with its delays (stretch.rs), under a key of its own
        let (gaps, ride) = (f64s(s, "stretch.gaps")?, f64s(s, "stretch.ride")?);
        crate::stretch::stretch(&pattern_offsets, &n_trips, &time_offsets, &mut departures, &mut arrivals,
                                &mut no_overtaking, &gaps, &ride)?;
    }
    let (street_transfer_offsets, street_transfers, street_masks) = master_transfers(s, "transit.street", n_stops, walk_mm)?;
    let (gtfs_transfer_offsets, gtfs_transfers, gtfs_masks) = master_transfers(s, "transit.gtfs", n_stops, 1)?;
    let running = bools(s, "transit.running")?;
    let pattern_member = if has(s, "transit.pattern_member") { bytes(s, "transit.pattern_member")? } else { vec![u8::MAX; np] };
    if running.len() != np || pattern_member.len() != np {
        return Err("transit.running, transit.pattern_member: one per pattern".into());
    }
    Ok(TransitCore {
        running,
        pattern_member,
        street_transfer_offsets, street_transfers, street_masks, gtfs_transfer_offsets, gtfs_transfers, gtfs_masks, walk_mm,
        pattern_offsets: Shared::new(pattern_offsets),
        pattern_stops: Shared::new(i32s(s, "transit.pattern_stops")?),
        pickup: Shared::new(bools(s, "transit.pickup")?),
        dropoff: Shared::new(bools(s, "transit.dropoff")?),
        no_overtaking: Shared::new(no_overtaking),
        n_trips: Shared::new(n_trips),
        time_offsets: Shared::new(time_offsets),
        departures: Shared::new(departures),
        arrivals: Shared::new(arrivals),
        stop_pattern_offsets: Shared::new(usizes(s, "transit.stop_pattern_offsets")?),
        stop_patterns: Shared::new(i32s(s, "transit.stop_patterns")?.into_iter().map(|p| p as u32).collect()),
    })
}

/// Reads a key (`len` UTF-8 bytes at `ptr`, from `alloc`; freed by the caller).
unsafe fn key_at(ptr: *const u8, len: usize) -> String {
    String::from_utf8_lossy(std::slice::from_raw_parts(ptr, len)).into_owned()
}

/// Whether the timetable arrays of key `transit.core` are held (another member's timetable for that day uses
/// them): `transit_build` then needs nothing staged (a member's patterns and transfers are bits in them). 1 = held.
///
/// # Safety
/// `ptr` must point to `len` bytes.
#[no_mangle]
pub unsafe extern "C" fn transit_has_core(ptr: *const u8, len: usize) -> u32 {
    let k = key_at(ptr, len);
    with(|s| s.cores.contains_key(&k) as u32)
}

/// Whether the master egress table of key `net.egress` is held (another member's network uses it): `net_build`
/// then needs the member's bits only (`egress.member`). 1 = held.
///
/// # Safety
/// `ptr` must point to `len` bytes.
#[no_mangle]
pub unsafe extern "C" fn net_has_egress(ptr: *const u8, len: usize) -> u32 {
    let k = key_at(ptr, len);
    with(|s| s.egresses.contains_key(&k) as u32)
}

/// A copy of a timetable without the patterns flagged in the staged u8 array
/// `off` (one per pattern): modes taken out.
#[no_mangle]
pub extern "C" fn transit_without(handle: u32) -> u32 {
    with(|s| {
        let off = match bools(s, "off") {
            Ok(o) => o,
            Err(e) => return fail(s, e),
        };
        let Some(Some(t)) = s.transits.get(handle as usize - 1) else { return fail(s, "no such timetable".into()) };
        if off.len() != t.running.len() {
            return fail(s, "off: one flag per pattern".into());
        }
        let mut t = t.clone();
        for (r, o) in t.running.iter_mut().zip(off) {
            *r &= !o;
        }
        push(&mut s.transits, t)
    })
}

/// Line tags for a timetable's patterns (staged i32 `ptags`: a heavy line's id or -1), for
/// `travel_times_tagged`. 1 = done, 0 = error.
#[no_mangle]
pub extern "C" fn transit_set_tags(handle: u32) -> u32 {
    with(|s| {
        let tags = match i32s(s, "ptags") {
            Ok(t) => t,
            Err(e) => return fail(s, e),
        };
        let Some(Some(t)) = s.transits.get(handle as usize - 1) else { return fail(s, "no such timetable".into()) };
        if tags.len() != t.running.len() || tags.iter().any(|&x| x < -1) {
            return fail(s, "ptags: one per pattern, -1 or a line id".into());
        }
        s.tags.insert(handle, tags);
        1
    })
}

#[no_mangle]
pub extern "C" fn transit_free(handle: u32) {
    with(|s| {
        s.tags.remove(&handle);
        s.transit_planner.remove(&handle);
        if let Some(t) = s.transits.get_mut(handle as usize - 1) {
            *t = None;
        }
        if s.last.as_ref().is_some_and(|(k, _)| k.1 == handle) {
            s.last = None;
        }
        s.last_riders.retain(|(k, _)| k.1 != handle);
        s.drop_unused();
    })
}

#[no_mangle]
pub extern "C" fn net_free(handle: u32) {
    with(|s| {
        s.fine_nets.remove(&handle);
        s.fine_tiles.retain(|(k, _)| k.0 != handle);
        if s.fine_job.as_ref().is_some_and(|j| j.net == handle) {
            s.fine_job = None;
        }
        if let Some(n) = s.nets.get_mut(handle as usize - 1) {
            *n = None;
        }
        if s.last.as_ref().is_some_and(|(k, _)| k.0 == handle) {
            s.last = None;
        }
        s.last_riders.retain(|(k, _)| k.0 != handle);
        if s.last_access.as_ref().is_some_and(|(k, _)| k.0 == handle) {
            s.last_access = None;
        }
        s.drop_unused();
    })
}

// ---- queries --------------------------------------------------------------
/// The access walk and transit search for a click, kept for the next call with
/// the same arguments (the isochrone, then hover routes). False if not linked.
fn search(s: &mut State, net: u32, transit: u32, lat: f64, lon: f64, from_time: i32) -> Result<bool, String> {
    let step = s.nets.get(net as usize - 1).and_then(|n| n.as_ref()).map_or(60, |n| n.settings.step_s);
    let key = (net, transit, lat.to_bits(), lon.to_bits(), from_time, step);
    if s.last.as_ref().is_none_or(|(k, _)| *k != key) {
        s.last = None;  // the previous click's times freed before this search, not after (6.9 MB less at the peak)
        s.last_riders.clear();
        s.out = Vec::new();  // the last answer, copied out by the page already (up to 2.7 MB: timed bytes)
        if !access(s, net, lat, lon)?.is_empty() {
            return Err("street blocks missing (net_need first)".into());
        }
        let n = s.nets[net as usize - 1].as_ref().unwrap();
        let t = s.transits.get(transit as usize - 1).and_then(|t| t.as_ref()).ok_or("no such timetable")?;
        let acc = s.last_access.as_ref().unwrap().1.as_ref();
        let t0 = now();
        let found = acc.map(|acc| n.stop_times(t, acc, from_time, None));
        s.timing[1] = now() - t0;
        s.last = Some((key, found));
    }
    Ok(s.last.as_ref().unwrap().1.is_some())
}

/// Whether a timed query on (`net`, `transit`) is the timed rider's: a timed network (`net_set_percentile`) and a
/// timetable with a planner (`transit_set_planner`).
fn rider_planner(s: &State, net: u32, transit: u32) -> Option<Arc<Planner>> {
    let n = s.nets.get(net as usize - 1)?.as_ref()?;
    if n.settings.percentiles[0] != crate::propagation::TIMED {
        return None;
    }
    s.transit_planner.get(&transit).cloned()
}

/// The timed rider's search for a click (query::rider_times), kept for the next call with the same arguments (the
/// map, then hover routes), as `search`. `tagged`: with the plans' line tags (the timetable's, `transit_set_tags`).
/// False if not linked.
fn rider_search(s: &mut State, net: u32, transit: u32, planner: &Planner, lat: f64, lon: f64, from_time: i32,
                tagged: bool) -> Result<bool, String> {
    let key = (net, transit, lat.to_bits(), lon.to_bits(), from_time, 60);
    let hit = s.last_riders.iter().position(|(k, r)| *k == key && (!tagged || r.as_ref().is_none_or(|x| x.1)));
    if let Some(i) = hit {
        let r = s.last_riders.remove(i);
        s.last_riders.push(r);  // the latest last: the one read
    } else {
        // the searches let go before this one, not after: the same click untagged, and all but the kept ones
        s.last_riders.retain(|(k, _)| *k != key);
        let drop = s.last_riders.len().saturating_sub(s.riders_kept.max(1) - 1);
        s.last_riders.drain(..drop);
        s.last = None;
        s.out = Vec::new();  // the last answer, copied out by the page already (up to 2.7 MB: timed bytes)
        if !access(s, net, lat, lon)?.is_empty() {
            return Err("street blocks missing (net_need first)".into());
        }
        let ptags = if tagged {
            Some(s.tags.get(&transit).cloned().ok_or("no line tags for this timetable (transit_set_tags first)")?)
        } else {
            None
        };
        let n = s.nets[net as usize - 1].as_ref().unwrap();
        let t = s.transits.get(transit as usize - 1).and_then(|t| t.as_ref()).ok_or("no such timetable")?;
        let acc = s.last_access.as_ref().unwrap().1.as_ref();
        let t0 = now();
        let found = acc.map(|acc| {
            (crate::query::rider_times(&n.settings, t, planner, &acc.stops, &acc.secs, from_time, ptags.as_deref()),
             tagged)
        });
        s.timing[1] = now() - t0;
        s.last_riders.push((key, found));
    }
    // the walk of this click and network (a hit: its streets were loaded first, which walked again if need be)
    if !access(s, net, lat, lon)?.is_empty() {
        return Err("street blocks missing (net_need first)".into());
    }
    Ok(s.last_riders.last().unwrap().1.is_some())
}

/// A click's search alone, kept for its hover routes (the timed rider's on a timed network whose timetable has a
/// planner, else the show up and go one): a 2 GB device answering a map from the minutes it kept searches again for
/// the routes, ahead of them when idle (worker.js searchWhenIdle). 1 linked, 0 not linked, -1 error.
#[no_mangle]
pub extern "C" fn net_search(net: u32, transit: u32, lat: f64, lon: f64, from_time: i32) -> i32 {
    with(|s| {
        let found = match rider_planner(s, net, transit) {
            Some(p) => rider_search(s, net, transit, &p, lat, lon, from_time, false),
            None => search(s, net, transit, lat, lon, from_time),
        };
        match found {
            Ok(linked) => linked as i32,
            Err(e) => {
                s.error = e;
                -1
            }
        }
    })
}

/// Minutes to every grid point, one byte each (255 = not within the trip
/// limit), in the output buffer; for a timed departure, then each point's trip count, one byte each, then the
/// minutes by rank 1..TIMED_RANKS (one row each: against a compared network, propagation::timed_rank, worker.js
/// keepTimed). Returns the point count, or -1 on error.
#[no_mangle]
pub extern "C" fn travel_times(net: u32, transit: u32, lat: f64, lon: f64, from_time: i32) -> i32 {
    with(|s| {
        if let Some(planner) = rider_planner(s, net, transit) {
            return travel_times_rider(s, net, transit, &planner, lat, lon, from_time);
        }
        let linked = match search(s, net, transit, lat, lon, from_time) {
            Ok(l) => l,
            Err(e) => {
                s.error = e;
                return -1;
            }
        };
        let n = s.nets[net as usize - 1].as_ref().unwrap();
        let n_points = n.n_points;
        s.out = if linked {
            let st = s.last.as_ref().unwrap().1.as_ref().unwrap();
            let acc = s.last_access.as_ref().unwrap().1.as_ref().unwrap();
            let t0 = now();
            let timed = n.settings.percentiles[0] == crate::propagation::TIMED;
            let byte = |m: i32| if m == UNREACHED { UNREACHED_BYTE } else { m.clamp(0, MAX_MINUTES) as u8 };
            if timed {
                let (m, c) = n.travel_times_timed(acc, st);
                s.timing[2] = now() - t0;
                let mut out = Vec::with_capacity(m.len() + n_points);
                out.extend_from_slice(&m[..n_points]);
                out.extend_from_slice(&c);
                out.extend_from_slice(&m[n_points..]);
                out
            } else {
                let tt = n.travel_times(acc, st);
                s.timing[2] = now() - t0;
                tt.into_iter().map(byte).collect()
            }
        } else {
            let timed = n.settings.percentiles[0] == crate::propagation::TIMED;
            let mut out = vec![UNREACHED_BYTE; n_points]; // not linked: R5 returns all unreached
            if timed {  // no trips: counts 0, the dropped rows unreached
                out.resize(2 * n_points, 0);
                out.resize((1 + crate::propagation::TIMED_RANKS) * n_points, UNREACHED_BYTE);
            }
            out
        };
        n_points as i32
    })
}

/// `travel_times` for the timed rider (ticket #60): the same layout as a timed departure's (minutes, counts, ranks).
fn travel_times_rider(s: &mut State, net: u32, transit: u32, planner: &Planner, lat: f64, lon: f64,
                      from_time: i32) -> i32 {
    let linked = match rider_search(s, net, transit, planner, lat, lon, from_time, false) {
        Ok(l) => l,
        Err(e) => {
            s.error = e;
            return -1;
        }
    };
    let n = s.nets[net as usize - 1].as_ref().unwrap();
    let n_points = n.n_points;
    s.out = if linked {
        let t = s.transits[transit as usize - 1].as_ref().unwrap();
        let (rt, _) = s.last_riders.last().unwrap().1.as_ref().unwrap();
        let acc = s.last_access.as_ref().unwrap().1.as_ref().unwrap();
        let t0 = now();
        let (m, c) = crate::query::travel_times_rider(&n.settings, &n.egress, t, planner, &acc.direct, rt);
        s.timing[2] = now() - t0;
        let mut out = Vec::with_capacity(m.len() + n_points);
        out.extend_from_slice(&m[..n_points]);
        out.extend_from_slice(&c);
        out.extend_from_slice(&m[n_points..]);
        out
    } else {
        let mut out = vec![UNREACHED_BYTE; n_points];
        out.resize(2 * n_points, 0);
        out.resize((1 + crate::propagation::TIMED_RANKS) * n_points, UNREACHED_BYTE);
        out
    };
    n_points as i32
}

/// `travel_times` with each point's line tag (Network::travel_times_tagged; the timetable's
/// tags from `transit_set_tags`): the minutes, one byte per point, then the tags, u16 per
/// point (little-endian). The search is kept for `route`, as `travel_times`'. Returns the
/// point count, or -1 on error.
#[no_mangle]
pub extern "C" fn travel_times_tagged(net: u32, transit: u32, lat: f64, lon: f64, from_time: i32) -> i32 {
    with(|s| {
        if let Some(planner) = rider_planner(s, net, transit) {
            return travel_times_tagged_rider(s, net, transit, &planner, lat, lon, from_time);
        }
        let Some(ptags) = s.tags.get(&transit).cloned() else {
            s.error = "no line tags for this timetable (transit_set_tags first)".into();
            return -1;
        };
        let step = s.nets.get(net as usize - 1).and_then(|n| n.as_ref()).map_or(60, |n| n.settings.step_s);
        if let Err(e) = access(s, net, lat, lon).and_then(|m| if m.is_empty() { Ok(()) } else { Err("street blocks missing (net_need first)".into()) }) {
            s.error = e;
            return -1;
        }
        s.last = None;  // as `search`: the previous click's times freed before this search
        let n = s.nets[net as usize - 1].as_ref().unwrap();
        let Some(Some(t)) = s.transits.get(transit as usize - 1) else {
            s.error = "no such timetable".into();
            return -1;
        };
        let n_points = n.n_points;
        let acc = s.last_access.as_ref().unwrap().1.as_ref();
        let (out, found) = match acc {
            Some(acc) => {
                let t0 = now();
                let mut st = n.stop_times(t, acc, from_time, Some(&ptags));
                let t1 = now();
                let (m, g) = n.travel_times_tagged(acc, &st);
                st.drop_tags();
                s.timing[1] = t1 - t0;
                s.timing[2] = now() - t1;
                let mut out: Vec<u8> = m.iter()
                    .map(|&m| if m == UNREACHED { UNREACHED_BYTE } else { m.clamp(0, MAX_MINUTES) as u8 })
                    .collect();
                for (&m, &g) in m.iter().zip(&g) {
                    let g = if m == UNREACHED { 0 } else { g.clamp(0, u16::MAX as i32) as u16 };
                    out.extend_from_slice(&g.to_le_bytes());
                }
                (out, Some(st))
            }
            None => {
                let mut out = vec![UNREACHED_BYTE; n_points];
                out.resize(3 * n_points, 0);
                (out, None)
            }
        };
        s.last = Some(((net, transit, lat.to_bits(), lon.to_bits(), from_time, step), found));
        s.out = out;
        n_points as i32
    })
}

/// `travel_times_tagged` for the timed rider (ticket #60): the same layout.
fn travel_times_tagged_rider(s: &mut State, net: u32, transit: u32, planner: &Planner, lat: f64, lon: f64,
                             from_time: i32) -> i32 {
    let linked = match rider_search(s, net, transit, planner, lat, lon, from_time, true) {
        Ok(l) => l,
        Err(e) => {
            s.error = e;
            return -1;
        }
    };
    let n = s.nets[net as usize - 1].as_ref().unwrap();
    let n_points = n.n_points;
    s.out = if linked {
        let t = s.transits[transit as usize - 1].as_ref().unwrap();
        let (rt, _) = s.last_riders.last().unwrap().1.as_ref().unwrap();
        let acc = s.last_access.as_ref().unwrap().1.as_ref().unwrap();
        let t0 = now();
        let (m, g) = crate::query::travel_times_rider_tagged(&n.settings, &n.egress, t, planner, &acc.direct, rt);
        s.timing[2] = now() - t0;
        let mut out: Vec<u8> =
            m.iter().map(|&m| if m == UNREACHED { UNREACHED_BYTE } else { m.clamp(0, MAX_MINUTES) as u8 }).collect();
        for (&m, &g) in m.iter().zip(&g) {
            let g = if m == UNREACHED { 0 } else { g.clamp(0, u16::MAX as i32) as u16 };
            out.extend_from_slice(&g.to_le_bytes());
        }
        out
    } else {
        let mut out = vec![UNREACHED_BYTE; n_points];
        out.resize(3 * n_points, 0);
        out
    };
    n_points as i32
}

/// Where the grid's points are: staged `places.ix` and `places.iy` (u16, one per point), their columns and rows on the 200 m
/// lattice from its lower-left corner (`x0`, `y0`, EPSG:3035). Or staged `places.lat` and `places.lon` (f64), points on no
/// lattice (parity_web.py's small networks). 1 = done, 0 = error.
#[no_mangle]
pub extern "C" fn set_places(x0: f64, y0: f64) -> u32 {
    with(|s| {
        let r = (|| {
            if s.staged.contains_key("places.lat") {
                return Places::new(None, &f64s(s, "places.lat")?, &f64s(s, "places.lon")?);
            }
            let (ix, iy) = (i32s(s, "places.ix")?, i32s(s, "places.iy")?);
            if ix.len() != iy.len() {
                return Err("places: a column and a row per grid point".into());
            }
            let at = |k: i32, o: f64| o + (k as f64 + 0.5) * 200.0;
            let (lat, lon): (Vec<f64>, Vec<f64>) =
                ix.iter().zip(&iy).map(|(&i, &j)| crate::fine::laea_3035_inverse(at(i, x0), at(j, y0))).unzip();
            Places::new(None, &lat, &lon)
        })();
        match r {
            Ok(p) => {
                s.places = Some(p);
                1
            }
            Err(e) => fail(s, e),
        }
    })
}

/// What a walk that may need more streets gives: `out`'s i32s written and their count returned, or the blocks still needed
/// (u32) and minus their count less one (-2: one block), or -1, an error.
fn or_blocks(s: &mut State, r: Result<Result<Vec<i32>, Vec<u32>>, String>) -> i32 {
    match r {
        Ok(Ok(v)) => {
            s.out = v.iter().flat_map(|x| x.to_le_bytes()).collect();
            v.len() as i32
        }
        Ok(Err(blocks)) => {
            s.out = blocks.iter().flat_map(|x| x.to_le_bytes()).collect();
            -1 - blocks.len() as i32
        }
        Err(e) => {
            s.error = e;
            -1
        }
    }
}

/// The last step of a click's minutes (on_foot.rs, ticket #88): the points reached sooner on foot all the way than in the
/// staged `foot.m` (u8, one per grid point, 255 not reached), as `or_blocks`: a point then the walk's seconds, for each. With
/// blocks still needed: `net_add_block`, then again. `now` 1: no walk if a point to look for is in a block that isn't loaded.
#[no_mangle]
pub extern "C" fn on_foot(net: u32, lat: f64, lon: f64, now: u32) -> i32 {
    with(|s| {
        let r = (|| {
            let m = bytes(s, "foot.m")?;
            let to = s.places.as_ref().filter(|p| p.len() == m.len()).ok_or("one minute per grid point (set_places first)")?;
            faster_on_foot(&mut s.nets, net, lat, lon, to, &m, now != 0)
        })();
        or_blocks(s, r)
    })
}

/// `on_foot` for the points of the staged tiles of the finer map (`fine.tiles`, after `fine_need` gave 0): `foot.m` has one
/// minute per point, tiles one after the other.
#[no_mangle]
pub extern "C" fn fine_on_foot(net: u32, lat: f64, lon: f64, step_m: i32, x0: f64, y0: f64) -> i32 {
    with(|s| {
        let r = (|| {
            let m = bytes(s, "foot.m")?;
            let keys = fine_keys(s)?;
            let idx = fine_cached(s, net, step_m, &keys, x0, y0)?;
            let (mut link, mut la, mut lo) = (Vec::with_capacity(m.len()), Vec::with_capacity(m.len()), Vec::with_capacity(m.len()));
            for &i in &idx {
                let t = &s.fine_tiles[i].1;
                let l = t.link.as_ref().ok_or("tiles not linked (fine_need first)")?;
                link.extend((0..t.lat.len()).map(|k| [l[0][k], l[1][k], l[2][k], l[3][k], l[4][k], l[5][k]]));
                la.extend_from_slice(&t.lat);
                lo.extend_from_slice(&t.lon);
            }
            if m.len() != la.len() {
                return Err("foot.m: one minute per point".into());
            }
            faster_on_foot(&mut s.nets, net, lat, lon, &Places::new(Some(link), &la, &lo)?, &m, false)
        })();
        or_blocks(s, r)
    })
}

/// `Network::faster_on_foot` as (point, seconds) one after the other.
fn faster_on_foot(nets: &mut [Option<Network>], net: u32, lat: f64, lon: f64, to: &Places, minutes: &[u8], now: bool)
                  -> Result<Result<Vec<i32>, Vec<u32>>, String> {
    let n = nets.get_mut(net as usize - 1).and_then(|n| n.as_mut()).ok_or("no such network")?;
    n.prepare()?;
    Ok(n.faster_on_foot(lat, lon, to, minutes, now).map(|v| v.into_iter().flat_map(|(i, t)| [i as i32, t]).collect()))
}

/// The route to grid point `cell` (Network::route_to) as i32s in the output
/// buffer: minutes (-1 = not reached), departure (s), walk_only, exact (-1 =
/// unknown), number of legs, then per leg pattern, board stop, alight stop,
/// board time, alight time. `walks`: 1, as the minutes after `on_foot`; 0, as those before. Returns the number of i32s, -1 on
/// error, less when streets are still needed (`or_blocks`).
#[no_mangle]
pub extern "C" fn route(net: u32, transit: u32, lat: f64, lon: f64, from_time: i32, cell: u32, walks: u32) -> i32 {
    with(|s| {
        let r = match route_of(s, net, transit, lat, lon, from_time, cell, walks != 0) {
            Ok(Ok(r)) => r,
            Ok(Err(blocks)) => return or_blocks(s, Ok(Err(blocks))),
            Err(e) => return or_blocks(s, Err(e)),
        };
        let mut v = vec![r.minutes.unwrap_or(-1), r.departure_s, r.walk_only as i32, r.exact.map_or(-1, |e| e as i32),
                         r.legs.len() as i32];
        for leg in &r.legs {
            v.extend_from_slice(leg);
        }
        s.out = v.iter().flat_map(|x| x.to_le_bytes()).collect();
        v.len() as i32
    })
}

/// The route to grid point `cell` (Network::route_to), with `walks` on foot all the way when sooner (Network::or_on_foot); not
/// linked: not reached, no legs, the departure asked. Err within: the street blocks still needed.
#[allow(clippy::too_many_arguments)]
fn route_of(s: &mut State, net: u32, transit: u32, lat: f64, lon: f64, from_time: i32, cell: u32, walks: bool)
            -> Result<Result<crate::query::Route, Vec<u32>>, String> {
    let r = around_transit(s, net, transit, lat, lon, from_time, cell)?;
    if !walks {
        return Ok(Ok(r));
    }
    let n = s.nets[net as usize - 1].as_mut().unwrap();
    n.prepare()?;
    let grid = s.places.as_ref().filter(|p| p.len() == n.n_points).ok_or("where the grid's points are (set_places first)")?;
    Ok(n.or_on_foot(lat, lon, cell as usize, grid, r))
}

/// `route_of` before the walk all the way.
fn around_transit(s: &mut State, net: u32, transit: u32, lat: f64, lon: f64, from_time: i32, cell: u32)
                  -> Result<crate::query::Route, String> {
    if let Some(planner) = rider_planner(s, net, transit) {
        if !rider_search(s, net, transit, &planner, lat, lon, from_time, false)? {
            return Ok(crate::query::Route { departure_s: from_time, ..Default::default() });
        }
        let n = s.nets[net as usize - 1].as_ref().unwrap();
        if cell as usize >= n.n_points {
            return Err("cell out of range".into());
        }
        let t = s.transits[transit as usize - 1].as_ref().unwrap();
        let (rt, _) = s.last_riders.last().unwrap().1.as_ref().unwrap();
        let acc = s.last_access.as_ref().unwrap().1.as_ref().unwrap();
        let keep = crate::propagation::keep_of(s.keep.as_deref().filter(|k| k.len() == n.n_points), cell as usize);
        return Ok(crate::query::rider_route(&n.settings, &n.egress, t, &planner, &acc.stops, &acc.secs,
                                            acc.direct[cell as usize], rt, from_time, cell as usize, keep));
    }
    let linked = search(s, net, transit, lat, lon, from_time)?;
    if !linked {
        return Ok(crate::query::Route { departure_s: from_time, ..Default::default() });
    }
    let n = s.nets[net as usize - 1].as_ref().unwrap();
    if cell as usize >= n.n_points {
        return Err("cell out of range".into());
    }
    let t = s.transits[transit as usize - 1].as_ref().unwrap();
    let st = s.last.as_ref().unwrap().1.as_ref().unwrap();
    let acc = s.last_access.as_ref().unwrap().1.as_ref().unwrap();
    let keep = crate::propagation::keep_of(s.keep.as_deref().filter(|k| k.len() == n.n_points), cell as usize);
    Ok(n.route_to(t, acc, st, from_time, cell as usize, keep))
}

// ---- the query layer (answer.rs, ticket #45 step 7): the live server's own code --------------------------------
/// Strings staged as UTF-8, each followed by a NUL.
fn strings(s: &mut State, name: &str) -> Result<Vec<String>, String> {
    let b = bytes(s, name)?;
    match b.split_last() {
        None => Ok(Vec::new()),
        Some((0, rest)) => Ok(rest.split(|&c| c == 0).map(|x| String::from_utf8_lossy(x).into_owned()).collect()),
        Some(_) => Err(format!("{name}: strings each end with a NUL")),
    }
}

fn f64s(s: &mut State, name: &str) -> Result<Vec<f64>, String> {
    match take(s, name)? {
        (3, b) => Ok(b.as_chunks::<8>().0.iter().map(|c| f64::from_le_bytes(*c)).collect()),
        _ => Err(format!("{name}: not an f64 array")),
    }
}

/// A network's lines (answer::Lines) from staged lines.pattern_route (i32), lines.pattern_mode (u8: an index into
/// MODES, others "other"), lines.route_type (i32), lines.route_name, lines.route_color, lines.stop_name (strings).
/// Returns a handle, 0 on error.
#[no_mangle]
pub extern "C" fn lines_build() -> u32 {
    with(|s| {
        let built = (|| {
            crate::answer::Lines::new(i32s(s, "lines.pattern_route")?, bytes(s, "lines.pattern_mode")?,
                                      strings(s, "lines.route_name")?, i32s(s, "lines.route_type")?,
                                      strings(s, "lines.route_color")?, strings(s, "lines.stop_name")?)
        })();
        match built {
            Ok(l) => push(&mut s.lines, l),
            Err(e) => fail(s, e),
        }
    })
}

#[no_mangle]
pub extern "C" fn lines_free(handle: u32) {
    with(|s| {
        if let Some(l) = s.lines.get_mut(handle as usize - 1) {
            *l = None;
        }
    })
}

/// Per pattern its rail line or -1 (Lines::pattern_tags), as i32s in the output buffer. Returns the count, -1 on
/// error.
#[no_mangle]
pub extern "C" fn lines_pattern_tags(handle: u32) -> i32 {
    with(|s| {
        let Some(Some(l)) = s.lines.get(handle as usize - 1) else {
            s.error = "no such lines".into();
            return -1;
        };
        let t = l.pattern_tags();
        s.out = t.iter().flat_map(|x| x.to_le_bytes()).collect();
        t.len() as i32
    })
}

/// The timed rider's planner (rider::Planner, ticket #60) for the timetables of a master network: from staged
/// planner.offsets (i32, CSR by the stop changed from, n_stops + 1), planner.targets (i32, delta-coded within a
/// stop), planner.secs (i32: IDFM's declared change times as published) and planner.rules (i32: the extra over the
/// model's change where nothing is declared, the same-stop margin, the early margin and its wait). Returns a handle,
/// 0 on error.
#[no_mangle]
pub extern "C" fn planner_build(n_stops: u32) -> u32 {
    with(|s| {
        let built = (|| -> Result<Planner, String> {
            let off = usizes(s, "planner.offsets")?;
            let mut tg = i32s(s, "planner.targets")?;
            let secs = i32s(s, "planner.secs")?;
            let r = i32s(s, "planner.rules")?;
            let [undeclared_extra_s, same_stop_s, early_s, early_headway_s] = r[..] else {
                return Err("planner.rules: four values".into());
            };
            let n = n_stops as usize;
            if off.len() != n + 1 || off[n] != tg.len() {
                return Err("planner.offsets: inconsistent".into());
            }
            for st in 0..n {
                for k in off[st] + 1..off[st + 1] {
                    tg[k] += tg[k - 1];
                }
            }
            Planner::new(n, off, tg, secs, PlannerRules { undeclared_extra_s, same_stop_s, early_s, early_headway_s })
        })();
        match built {
            Ok(p) => push(&mut s.planners, Arc::new(p)),
            Err(e) => fail(s, e),
        }
    })
}

#[no_mangle]
pub extern "C" fn planner_free(handle: u32) {
    with(|s| {
        if let Some(p) = s.planners.get_mut(handle as usize - 1) {
            *p = None;
        }
    })
}

/// A timetable's timed maps and routes become the timed rider's (`planner`: a `planner_build` handle; 0: the timed
/// pick again). 1 = done, 0 = error.
#[no_mangle]
pub extern "C" fn transit_set_planner(transit: u32, planner: u32) -> u32 {
    with(|s| {
        let Some(Some(t)) = s.transits.get(transit as usize - 1) else { return fail(s, "no such timetable".into()) };
        if planner == 0 {
            s.transit_planner.remove(&transit);
            return 1;
        }
        let Some(Some(p)) = s.planners.get(planner as usize - 1) else { return fail(s, "no such planner".into()) };
        if p.n_stops() != t.n_stops {
            return fail(s, "the planner's stops are not the timetable's".into());
        }
        s.transit_planner.insert(transit, p.clone());
        s.last_riders.retain(|(k, _)| k.1 != transit);  // this timetable's searches only
        1
    })
}

/// Residents then jobs per grid point (staged `weights`, f64, 2 x points), for the reach curves. 1 = done, 0 = error.
#[no_mangle]
pub extern "C" fn set_weights() -> u32 {
    with(|s| match f64s(s, "weights") {
        Ok(w) if w.len() % 2 == 0 => {
            let jobs = w[w.len() / 2..].to_vec();
            let mut pop = w;
            pop.truncate(jobs.len());
            pop.shrink_to_fit();  // the staged array held both halves (2.4 MB kept for nothing)
            s.weights = Some((pop, jobs));
            1
        }
        Ok(_) => fail(s, "weights: residents then jobs".into()),
        Err(e) => fail(s, e),
    })
}

/// The timetable date (yyyymmdd) of a departure at `secs` on the representative `day` (the night rule).
#[no_mangle]
pub extern "C" fn departure_date(day: i32, secs: i32) -> i32 {
    crate::answer::departure(day, secs)
}

/// An answer (answer::answer) from staged arrays: answer.m (u8, this network's minutes), optionally answer.counts
/// and answer.ranks (u8: a timed map's trip counts and its minutes by rank 1..TIMED_RANKS, row after row),
/// answer.tags (u16: a tagged map's line tags), answer.ref_m and answer.ref_counts (the compared network's), and
/// strings answer.scenario, answer.ref, answer.off. Output: the body, then the meta's JSON (UTF-8). Returns the body's
/// length, -1 on error; `answer_kept` says whether the minutes kept the compared network's counts.
#[no_mangle]
pub extern "C" fn answer(lines: u32, date: i32, secs: i32, timed: u32) -> i32 {
    with(|s| {
        let made = (|| -> Result<(Vec<u8>, String, bool), String> {
            let m = bytes(s, "answer.m")?;
            let n = m.len();
            let opt8 = |s: &mut State, k: &str| -> Result<Option<Vec<u8>>, String> {
                if has(s, k) { bytes(s, k).map(Some) } else { Ok(None) }
            };
            let counts = opt8(s, "answer.counts")?;
            let ranks = opt8(s, "answer.ranks")?.map(|r| [m.clone(), r].concat());
            let tags = if has(s, "answer.tags") { Some(i32s(s, "answer.tags")?) } else { None };
            let ref_m = opt8(s, "answer.ref_m")?;
            let ref_counts = opt8(s, "answer.ref_counts")?;
            let scenario = strings(s, "answer.scenario")?.into_iter().next().unwrap_or_default();
            let reference = if has(s, "answer.ref") { strings(s, "answer.ref")?.into_iter().next() } else { None };
            let off = if has(s, "answer.off") { strings(s, "answer.off")? } else { Vec::new() };
            let size_ok = counts.as_ref().is_none_or(|c| c.len() == n)
                && ranks.as_ref().is_none_or(|r| r.len() == crate::propagation::TIMED_RANKS * n)
                && tags.as_ref().is_none_or(|t| t.len() == n)
                && ref_m.as_ref().is_none_or(|x| x.len() == n)
                && ref_counts.as_ref().is_none_or(|x| x.len() == n);
            if !size_ok {
                return Err("answer: one value per grid point".into());
            }
            let Some(Some(l)) = s.lines.get(lines as usize - 1) else { return Err("no such lines".into()) };
            let Some((pop, jobs)) = &s.weights else { return Err("no weights (set_weights first)".into()) };
            if pop.len() != n {
                return Err("weights: one per grid point".into());
            }
            let a = crate::answer::Side { m, counts, ranks, tags };
            let b = ref_m.map(|m| crate::answer::Side { m, counts: ref_counts, ..Default::default() });
            let ask = crate::answer::Ask { scenario: &scenario, reference: reference.as_deref(), off: &off, date, secs,
                                           timed: timed != 0 };
            let (body, meta, kept) = crate::answer::answer(a, b, &ask, l, pop, jobs);
            Ok((body, meta, kept.is_some()))
        })();
        match made {
            Ok((body, meta, kept)) => {
                let n = body.len();
                s.kept = kept;
                s.out = body;
                s.out.extend_from_slice(meta.as_bytes());
                n as i32
            }
            Err(e) => {
                s.staged.retain(|k, _| !k.starts_with("answer."));
                s.error = e;
                -1
            }
        }
    })
}

/// Whether the last `answer`'s minutes kept the compared network's trip counts (the hover routes read them then).
#[no_mangle]
pub extern "C" fn answer_kept() -> u32 {
    with(|s| s.kept as u32)
}

/// The route to grid point `cell` as the hover box reads it (answer::route_json, `lines`' names): JSON in the output
/// buffer. `walks` as `route`. Returns its length, -1 on error, less when streets are still needed (`or_blocks`).
#[no_mangle]
#[allow(clippy::too_many_arguments)]
pub extern "C" fn route_named(net: u32, transit: u32, lat: f64, lon: f64, from_time: i32, cell: u32, lines: u32, walks: u32) -> i32 {
    with(|s| {
        let r = match route_of(s, net, transit, lat, lon, from_time, cell, walks != 0) {
            Ok(Ok(r)) => r,
            Ok(Err(blocks)) => return or_blocks(s, Ok(Err(blocks))),
            Err(e) => return or_blocks(s, Err(e)),
        };
        let Some(Some(l)) = s.lines.get(lines as usize - 1) else {
            s.error = "no such lines".into();
            return -1;
        };
        if r.legs.iter().any(|leg| leg[0] < 0 || leg[0] as usize >= l.pattern_route.len()) {
            s.error = "route: pattern beyond the lines".into();
            return -1;
        }
        s.out = crate::answer::route_json(l, &r).into_bytes();
        s.out.len() as i32
    })
}

// ---- the trip detail (ticket #75): nothing of it runs or is kept for a click without its panel ------------------
/// Every departure minute's journey to grid point `cell` (Network::detail), or the timed rider's trips on a timed network
/// (Network::rider_detail, `set_keep` as `route`), as the panel reads them (answer::detail_json,
/// `lines`' names): JSON in the output buffer, an empty list when the click isn't linked. The click's own search, the one
/// kept for its map where it is still there. Returns its length, -1 on error, less when streets are still needed (`or_blocks`).
#[no_mangle]
pub extern "C" fn detail(net: u32, transit: u32, lat: f64, lon: f64, from_time: i32, cell: u32, lines: u32) -> i32 {
    with(|s| {
        let r = (|| {
            let planner = rider_planner(s, net, transit);  // timed to the timetable: the timed rider's trips instead
            let linked = match &planner {
                Some(p) => rider_search(s, net, transit, p, lat, lon, from_time, false)?,
                None => search(s, net, transit, lat, lon, from_time)?,
            };
            if !linked {
                return Ok(Ok("[]".into()));
            }
            let n = s.nets[net as usize - 1].as_mut().unwrap();
            n.prepare()?;
            if cell as usize >= n.n_points {
                return Err("cell out of range".into());
            }
            let grid = s.places.as_ref().filter(|p| p.len() == n.n_points).ok_or("where the grid's points are (set_places first)")?;
            let t = s.transits[transit as usize - 1].as_ref().unwrap();
            let acc = s.last_access.as_ref().unwrap().1.as_ref().unwrap();
            let l = s.lines.get(lines as usize - 1).and_then(|l| l.as_ref()).ok_or("no such lines")?;
            let found = match &planner {
                Some(p) => {
                    let (rt, _) = s.last_riders.last().unwrap().1.as_ref().unwrap();
                    let keep = crate::propagation::keep_of(s.keep.as_deref().filter(|k| k.len() == n.n_points), cell as usize);
                    n.rider_detail(t, p, acc, rt, (lat, lon), from_time, cell as usize, grid, keep)
                }
                None => n.detail(t, acc, s.last.as_ref().unwrap().1.as_ref().unwrap(), (lat, lon), from_time, cell as usize, grid),
            };
            Ok(match found {
                Err(blocks) => Err(blocks),
                Ok((routes, _)) if routes.iter().flat_map(|r| &r.legs).any(|leg| leg[0] < 0 || leg[0] as usize >= l.pattern_route.len()) =>
                    return Err("detail: pattern beyond the lines".into()),
                Ok((routes, shown)) => Ok(crate::answer::detail_json(l, &routes, shown)),
            })
        })();
        json_or_blocks(s, r)
    })
}

/// The walks of a journey of the panel (answer::walks_json): from the click to `first`, from `last` to grid point `cell`, or,
/// `first` -1, on foot all the way. The cell: its column and row on the 200 m lattice from (`x0`, `y0`). Staged:
/// detail.entrance_lat, detail.entrance_lon (f64), where the network's entrances are. Returns as `detail`.
#[no_mangle]
#[allow(clippy::too_many_arguments)]
pub extern "C" fn detail_walks(net: u32, lat: f64, lon: f64, cell: u32, first: i32, last: i32, ix: i32, iy: i32, x0: f64, y0: f64) -> i32 {
    with(|s| {
        let r = (|| {
            let (ent_lat, ent_lon) = (f64s(s, "detail.entrance_lat")?, f64s(s, "detail.entrance_lon")?);
            let missing = access(s, net, lat, lon)?;
            if !missing.is_empty() {
                return Ok(Err(missing));
            }
            let n = s.nets[net as usize - 1].as_ref().unwrap();
            if cell as usize >= n.n_points {
                return Err("cell out of range".into());
            }
            n.streets.borrow_mut().snapper.shapes = s.shapes.clone();
            if first < 0 {
                let grid = s.places.as_ref().filter(|p| p.len() == n.n_points).ok_or("where the grid's points are (set_places first)")?;
                return Ok(n.walk_all(lat, lon, cell as usize, grid).map(|w| crate::answer::walks_json(&[("direct", w.as_ref())])));
            }
            // the stop's ways out, by entrance as in the network's own files
            let f = s.fine_nets.get(&net).ok_or("no such network")?;
            let n_ent = f.exit_offsets.len().saturating_sub(1);
            if ent_lat.len() != n_ent || ent_lon.len() != n_ent {
                return Err(format!("detail.entrance_*: {} places for {n_ent} entrances", ent_lat.len()));
            }
            let ways: Vec<_> = (0..n_ent).flat_map(|e| (f.exit_offsets[e]..f.exit_offsets[e + 1]).map(move |k| (e, k)))
                .filter(|&(_, k)| f.exit_stops[k] == last).map(|(e, k)| (e, (ent_lat[e], ent_lon[e]), f.exit_mm[k])).collect();
            let (lats, lons) = crate::fine::tile_points(x0, y0, 25.0, 8, ix, iy);
            let end = match n.walk_out(last, cell as usize, (&lats, &lons), &ways) {
                Ok(w) => w,
                Err(blocks) => return Ok(Err(blocks)),
            };
            let mut start = n.walk_in(lat, lon, first);
            if let Some(w) = start.as_mut().filter(|w| w.entrance >= 0) {
                w.coords.push((ent_lat[w.entrance as usize], ent_lon[w.entrance as usize])); // to the entrance taken
            }
            Ok(Ok(crate::answer::walks_json(&[("access", start.as_ref()), ("egress", end.as_ref())])))
        })();
        json_or_blocks(s, r)
    })
}

/// Takes the points of the streets that come without them (snap.rs Shapes) from staged `detail.shapes` (i32), once: the walks
/// `detail_walks` gives are drawn with them.
#[no_mangle]
pub extern "C" fn set_shapes() -> u32 {
    with(|s| match i32s(s, "detail.shapes").and_then(|a| crate::snap::Shapes::new(&a).ok_or("detail.shapes: inconsistent".into())) {
        Ok(x) => {
            s.shapes = Some(Arc::new(x));
            1
        }
        Err(e) => fail(s, e),
    })
}

/// `or_blocks` for a JSON text.
fn json_or_blocks(s: &mut State, r: Result<Result<String, Vec<u32>>, String>) -> i32 {
    match r {
        Ok(Ok(text)) => {
            s.out = text.into_bytes();
            s.out.len() as i32
        }
        Ok(Err(blocks)) => or_blocks(s, Ok(Err(blocks))),
        Err(e) => or_blocks(s, Err(e)),
    }
}

// ---- the finer map (fine.rs, ticket #25) ------------------------------------
/// The tiles staged as `fine.tiles` (i32 pairs tx, ty).
fn fine_keys(s: &mut State) -> Result<Vec<(i32, i32)>, String> {
    let t = i32s(s, "fine.tiles")?;
    if t.len() % 2 != 0 {
        return Err("fine.tiles: (tx, ty) pairs".into());
    }
    Ok(t.chunks(2).map(|c| (c[0], c[1])).collect())
}

fn fine_size(step_m: i32) -> Result<usize, String> {
    match step_m {
        10 | 25 | 50 | 100 => Ok((2000 / step_m) as usize),
        _ => Err("lattice step: 10, 25, 50 or 100 m".into()),
    }
}

/// The cache's tiles for a request, made (points only) where missing, moved last; their indices.
fn fine_cached(s: &mut State, net: u32, step_m: i32, keys: &[(i32, i32)], x0: f64, y0: f64) -> Result<Vec<usize>, String> {
    let size = fine_size(step_m)?;
    for &(tx, ty) in keys {
        let key = (net, step_m, tx, ty);
        let tile = match s.fine_tiles.iter().position(|(k, _)| *k == key) {
            Some(i) => s.fine_tiles.remove(i).1,
            None => {
                let (lat, lon) = crate::fine::tile_points(x0, y0, step_m as f64, size, tx, ty);
                FineTile { lat, lon, link: None }
            }
        };
        s.fine_tiles.push((key, tile));
    }
    // the oldest go past the budget, never the request's
    let wanted = keys.len();
    let mut total: usize = s.fine_tiles.iter().map(|(_, t)| t.lat.len()).sum();
    while total > FINE_CACHE_POINTS && s.fine_tiles.len() > wanted {
        total -= s.fine_tiles.remove(0).1.lat.len();
    }
    let n = s.fine_tiles.len();
    Ok((n - wanted..n).collect())
}

/// The street blocks the staged tiles (`fine.tiles`) of lattice `step_m` still need, as u32s in the
/// output buffer; returns their count (0: ready for `fine_minutes`) or -1 on error. First those to
/// link the points (within the link radius), then, once linked, those within 2 km of their edges'
/// ends (every walk to a point stays there): call again after loading them. (x0, y0): the grid's
/// lower-left corner (EPSG:3035).
#[no_mangle]
pub extern "C" fn fine_need(net: u32, step_m: i32, x0: f64, y0: f64) -> i32 {
    with(|s| {
        let r = (|| -> Result<Vec<u32>, String> {
            let keys = fine_keys(s)?;
            let idx = fine_cached(s, net, step_m, &keys, x0, y0)?;
            let n = s.nets.get(net as usize - 1).and_then(|n| n.as_ref()).ok_or("no such network")?;
            let store = n.streets.borrow();
            let member = n.blocks.as_ref().map(|b| b.member);
            let missing = |bx: Option<[i32; 4]>| -> Vec<u32> {
                match (&n.blocks, bx) {
                    (Some(bl), Some(b)) => bl.in_box(b[0], b[1], b[2], b[3]).into_iter().filter(|&k| !store.loaded[k as usize]).collect(),
                    _ => Vec::new(),
                }
            };
            // to link the points
            let unlinked: Vec<usize> = idx.iter().copied().filter(|&i| s.fine_tiles[i].1.link.is_none()).collect();
            let pts = || unlinked.iter().flat_map(|&i| s.fine_tiles[i].1.lat.iter().map(|y| y * 1e7));
            let pts_lon = || unlinked.iter().flat_map(|&i| s.fine_tiles[i].1.lon.iter().map(|x| x * 1e7));
            let m = missing(crate::fine::fixed_box(pts(), pts_lon(), crate::query::LINK_RADIUS_M + 100.0));
            if !m.is_empty() {
                return Ok(m);
            }
            for &i in &unlinked {
                let t = &s.fine_tiles[i].1;
                let mut link: [Vec<i32>; 6] = Default::default();
                for (&la, &lo) in t.lat.iter().zip(&t.lon) {
                    let sp = store.snapper.find_split_member(la, lo, crate::query::LINK_RADIUS_M, member);
                    let v = sp.map_or([-1, -1, -1, -1, -1, -1], |p| [p.edge, p.vertex0, p.vertex1, p.distance0_mm,
                                                                    p.distance1_mm, p.distance_to_edge_mm]);
                    for k in 0..6 {
                        link[k].push(v[k]);
                    }
                }
                let link = Some(link);
                s.fine_tiles[i].1.link = link;
            }
            // the walks to them
            let mut ends_lat = Vec::new();
            let mut ends_lon = Vec::new();
            for &i in &idx {
                let l = s.fine_tiles[i].1.link.as_ref().unwrap();
                for q in 0..l[0].len() {
                    if l[0][q] >= 0 {
                        for v in [l[1][q], l[2][q]] {
                            let (a, b) = store.snapper.vertex(v as usize);
                            ends_lat.push(a as f64);
                            ends_lon.push(b as f64);
                        }
                    }
                }
            }
            Ok(missing(crate::fine::fixed_box(ends_lat.into_iter(), ends_lon.into_iter(), crate::streets::DISTANCE_TABLE_LIMIT_MM as f64 / 1000.0 + 100.0)))
        })();
        match r {
            Ok(m) => {
                s.out = m.iter().flat_map(|b| b.to_le_bytes()).collect();
                m.len() as i32
            }
            Err(e) => {
                s.staged.clear();
                s.error = e;
                -1
            }
        }
    })
}

/// A finer map's search under way (`fine_start`, `fine_run`): its inputs, owned, and its state.
struct FineJob {
    net: u32,
    points: crate::fine::OwnedPoints,
    direct: Vec<i32>,
    origins: Vec<i32>,
    ids: Vec<i32>,
    envs: Vec<[f64; 4]>,
    /// exits: edge, v0, v1, d0, d1, dte; CSR offsets, stops, mm
    exits: [Vec<i32>; 6],
    exit_offsets: Vec<usize>,
    exit_stops: Vec<i32>,
    exit_mm: Vec<i64>,
    stops_with_exits: Vec<i32>,
    stop_times: Vec<i32>,
    n_it: usize,
    n_stops: usize,
    rules: crate::fine::Rules,
    search: Option<crate::fine::MinutesSearch>,
    /// The timed rider's (ticket #60): its times along the plans [stop][minute] and early margin; then `stop_times`
    /// are the planner's, and the stops only those the search starts from (in order: `ids`, `exit_stops` and
    /// `stops_with_exits` renumbered)
    rider: Option<(Vec<i32>, i32)>,
    /// the answer, once there
    done: Option<Vec<u8>>,
}

/// The inputs of a click's finer map for the staged tiles (`fine.tiles`, after `fine_need` gave 0).
#[allow(clippy::too_many_arguments)]
fn fine_job(s: &mut State, net: u32, transit: u32, lat: f64, lon: f64, from_time: i32, step_m: i32, x0: f64, y0: f64) -> Result<FineJob, String> {
    let keys = fine_keys(s)?;
    let idx = fine_cached(s, net, step_m, &keys, x0, y0)?;
    if idx.iter().any(|&i| s.fine_tiles[i].1.link.is_none()) {
        return Err("tiles not linked (fine_need first)".into());
    }
    if !access(s, net, lat, lon)?.is_empty() {
        return Err("street blocks missing (net_need first)".into());
    }
    // a timed query with a planner: the timed rider's (rider_planner), as the 200 m map's
    let planner = rider_planner(s, net, transit);
    let linked = match &planner {
        Some(p) => rider_search(s, net, transit, p, lat, lon, from_time, false)?,
        None => search(s, net, transit, lat, lon, from_time)?,
    };
    let n_points: usize = idx.iter().map(|&i| s.fine_tiles[i].1.lat.len()).sum();
    let n = s.nets[net as usize - 1].as_ref().unwrap();
    let fnet = s.fine_nets.get(&net).ok_or("no such network")?;
    let t = s.transits.get(transit as usize - 1).and_then(|t| t.as_ref()).ok_or("no such timetable")?;
    let set = &n.settings;
    let rules = crate::fine::Rules { speed_mm_per_s: set.walk_mm, egress_limit_s: set.max_walk_min * 60,
                                     max_travel_time_s: set.max_trip_min * 60, percentile: set.percentiles[0],
                                     limit_mm: crate::streets::DISTANCE_TABLE_LIMIT_MM, step_s: set.step_s };
    // the points, all tiles together
    let mut p: [Vec<i32>; 6] = Default::default();
    let (mut plat, mut plon) = (Vec::with_capacity(n_points), Vec::with_capacity(n_points));
    for &i in &idx {
        let tile = &s.fine_tiles[i].1;
        let l = tile.link.as_ref().unwrap();
        for k in 0..6 {
            p[k].extend_from_slice(&l[k]);
        }
        plat.extend_from_slice(&tile.lat);
        plon.extend_from_slice(&tile.lon);
    }
    let [edge, v0, v1, d0, d1, dte] = p;
    let points = crate::fine::OwnedPoints { edge, v0, v1, d0, d1, dte, lat: plat, lon: plon };
    let mut job = FineJob { net, points, direct: Vec::new(), origins: Vec::new(), ids: Vec::new(), envs: Vec::new(),
                            exits: Default::default(), exit_offsets: vec![0], exit_stops: Vec::new(), exit_mm: Vec::new(),
                            stops_with_exits: fnet.stops_with_exits.clone(), stop_times: Vec::new(), n_it: 0, n_stops: t.n_stops,
                            rules, search: None, rider: None, done: None };
    if !linked {
        let mut out = vec![UNREACHED_BYTE; n_points]; // not linked: R5 returns all unreached
        if planner.is_some() {
            out.resize(2 * n_points, 0);
            out.resize((1 + crate::propagation::TIMED_RANKS) * n_points, UNREACHED_BYTE);
        }
        job.done = Some(out);
        return Ok(job);
    }
    let acc = s.last_access.as_ref().unwrap().1.as_ref().unwrap();
    let pt = &job.points;
    let linkage = Linkage { edge: pt.edge.clone(), vertex0: pt.v0.clone(), vertex1: pt.v1.clone(), distance0_mm: pt.d0.clone(),
                            distance1_mm: pt.d1.clone(), distance_to_edge_mm: pt.dte.clone() };
    job.direct = crate::propagation::direct_times(&linkage, &acc.vertex_times, set.walk_mm, set.off_mm, Some(acc.origin));
    // the stops whose envelope meets the points' box (fine.py egress_table)
    let fold = |v: &[f64]| v.iter().fold((f64::MAX, f64::MIN), |(a, b), &x| (a.min(x), b.max(x)));
    let ((la0, la1), (lo0, lo1)) = (fold(&pt.lat), fold(&pt.lon));
    for (i, &v) in n.stop_vertex.iter().enumerate() {
        if v < 0 {
            continue;
        }
        let (fl, fo) = n.streets.borrow().snapper.vertex(v as usize);
        if fl == 0 && fo == 0 {
            continue; // its block isn't loaded: beyond any walk to the points
        }
        let e = crate::fine::stop_envelope(fl, fo);
        if e[1] > la0 && e[0] < la1 && e[3] > lo0 && e[2] < lo1 {
            job.origins.push(v);
            job.ids.push(n.stop[i]);
            job.envs.push(e);
        }
    }
    // the exits within reach (their edge's first end within 2 km of the points, with a margin)
    if let Some((el, _)) = &n.entrances {
        let margin = (2600.0 / 111_111.111, 2600.0 / 111_111.111 / (la1.abs().to_radians().cos().max(0.1)));
        for e in 0..el.edge.len() {
            let (a, b) = (fnet.exit_offsets.get(e).copied().unwrap_or(0), fnet.exit_offsets.get(e + 1).copied().unwrap_or(0));
            if el.edge[e] < 0 || a == b {
                continue;
            }
            let (fl, fo) = n.streets.borrow().snapper.vertex(el.vertex0[e] as usize);
            let (y, x) = (fl as f64 / 1e7, fo as f64 / 1e7);
            if (fl == 0 && fo == 0) || y < la0 - margin.0 || y > la1 + margin.0 || x < lo0 - margin.1 || x > lo1 + margin.1 {
                continue;
            }
            for (k, a) in [&el.edge, &el.vertex0, &el.vertex1, &el.distance0_mm, &el.distance1_mm, &el.distance_to_edge_mm].iter().enumerate() {
                job.exits[k].push(a[e]);
            }
            job.exit_stops.extend_from_slice(&fnet.exit_stops[a..b]);
            job.exit_mm.extend_from_slice(&fnet.exit_mm[a..b]);
            job.exit_offsets.push(job.exit_stops.len());
        }
    }
    if let Some(p) = &planner {
        // the planner's and the rider's times of the stops the search starts from only (a few thousand of the
        // network's ~54,000: the copies stay small), renumbered in their order (the least stop first among equal plans)
        let (rt, _) = s.last_riders.last().unwrap().1.as_ref().unwrap();
        let mut used: Vec<i32> = job.ids.iter().chain(job.exit_stops.iter()).copied().collect();
        used.sort_unstable();
        used.dedup();
        let local = |st: &i32| used.binary_search(st).unwrap() as i32;
        job.ids = job.ids.iter().map(local).collect();
        job.exit_stops = job.exit_stops.iter().map(local).collect();
        job.stops_with_exits = job.stops_with_exits.iter().filter_map(|st| used.binary_search(st).ok().map(|k| k as i32)).collect();
        let (n_it, m) = (rt.n_it, used.len());
        job.n_it = n_it;
        job.n_stops = m;
        job.stop_times = vec![UNREACHED; n_it * m];
        let mut ridden = vec![crate::rider::RIDE_NONE; m * n_it];
        for (k, &st) in used.iter().enumerate() {
            for it in 0..n_it {
                job.stop_times[it * m + k] = rt.planned(st as usize * n_it + it);
                ridden[k * n_it + it] = rt.ridden(st as usize * n_it + it);
            }
        }
        job.rider = Some((ridden, p.rules.early_s));
        return Ok(job);
    }
    // the search's times are [stop][minute] (rows::StopRows); the finer map reads [minute][stop]
    let st = s.last.as_ref().unwrap().1.as_ref().unwrap();
    job.n_it = st.n_it();
    job.stop_times = vec![UNREACHED; job.n_it * t.n_stops];
    for stop in 0..t.n_stops {
        for it in 0..job.n_it {
            job.stop_times[it * t.n_stops + stop] = st.at(stop, it);
        }
    }
    Ok(job)
}

/// Advances `job` for `budget_ms` at most (after a row): Ok(true) once done (`job.done`).
fn fine_advance(nets: &[Option<Network>], job: &mut FineJob, budget_ms: f64) -> Result<bool, String> {
    if job.done.is_some() {
        return Ok(true);
    }
    let n = nets.get(job.net as usize - 1).and_then(|n| n.as_ref()).ok_or("the network is gone")?;
    let x = &job.exits;
    let exits = crate::fine::Exits { edge: &x[0], v0: &x[1], v1: &x[2], d0: &x[3], d1: &x[4], dte: &x[5],
                                     offsets: &job.exit_offsets, stops: &job.exit_stops, mm: &job.exit_mm };
    let src = crate::fine::Sources { vertex: &job.origins, stop_id: &job.ids, envs: &job.envs,
                                     exits: if x[0].is_empty() { None } else { Some(&exits) } };
    let pts = job.points.view();
    let t0 = now();
    let store = n.streets.borrow();
    if let Some((ridden, early_s)) = &job.rider {
        let search = job.search.get_or_insert_with(|| crate::fine::MinutesSearch::new_rider(&n.walk, &src, &job.stops_with_exits,
                                                                                            &pts, job.n_it, job.n_stops, job.rules));
        let rd = crate::fine::RiderInputs { ridden, early_s: *early_s };
        let r = search.advance_rider(&n.walk, &src, &job.stops_with_exits, &pts, &job.stop_times, job.n_it, job.n_stops,
                                     &job.direct, job.rules, store.snapper.dense_coords(), &rd, &mut || now() - t0 < budget_ms);
        return Ok(match r {
            // travel_times' timed layout: the minutes (as the server's bytes), the trip counts, the minutes by rank 1..
            Some((ranks, counts)) => {
                let n = counts.len();
                let mut out: Vec<u8> = ranks[..n].iter().map(|&b| if b == UNREACHED_BYTE { b } else { b.min(MAX_MINUTES as u8) }).collect();
                out.extend_from_slice(&counts);
                out.extend_from_slice(&ranks[n..]);
                job.done = Some(out);
                true
            }
            None => false,
        });
    }
    let search = job.search.get_or_insert_with(|| crate::fine::MinutesSearch::new(&n.walk, &src, &job.stops_with_exits, &pts,
                                                                                  job.n_it, job.n_stops, job.rules));
    let r = search.advance(&n.walk, &src, &job.stops_with_exits, &pts, &job.stop_times, job.n_it, job.n_stops, &job.direct,
                           job.rules, store.snapper.dense_coords(), &mut || now() - t0 < budget_ms);
    Ok(match r {
        Some(m) => {
            job.done = Some(m.into_iter().map(|m| if m == UNREACHED { UNREACHED_BYTE } else { m.clamp(0, MAX_MINUTES) as u8 }).collect());
            true
        }
        None => false,
    })
}

/// Starts the finer map of a click for the staged tiles (`fine.tiles`, after `fine_need` gave 0),
/// replacing any under way: run it with `fine_run`. Returns the point count, or -1 on error.
#[no_mangle]
pub extern "C" fn fine_start(net: u32, transit: u32, lat: f64, lon: f64, from_time: i32, step_m: i32, x0: f64, y0: f64) -> i32 {
    with(|s| {
        s.fine_job = None;
        match fine_job(s, net, transit, lat, lon, from_time, step_m, x0, y0) {
            Ok(job) => {
                let k = job.points.edge.len() as i32;
                s.fine_job = Some(job);
                k
            }
            Err(e) => {
                s.staged.clear();
                s.error = e;
                -1
            }
        }
    })
}

/// Runs the finer map started for about `budget_ms` (whole rows: a row can take longer). 1: done, its
/// minutes in the output buffer (one byte per point, 255 = not within the trip limit, tiles one
/// after the other, row 0 south; the timed rider's: then each point's trip count and its minutes by rank 1..
/// TIMED_RANKS, as `travel_times`, for `fine_keep`); 0: not yet; -1: error.
#[no_mangle]
pub extern "C" fn fine_run(budget_ms: f64) -> i32 {
    with(|s| {
        let State { nets, fine_job, out, error, .. } = s;
        let Some(job) = fine_job.as_mut() else {
            *error = "no finer map under way (fine_start first)".into();
            return -1;
        };
        match fine_advance(nets, job, budget_ms) {
            Ok(true) => {
                *out = fine_job.take().unwrap().done.unwrap();
                1
            }
            Ok(false) => 0,
            Err(e) => {
                *fine_job = None;
                *error = e;
                -1
            }
        }
    })
}

/// Drops the finer map under way.
#[no_mangle]
pub extern "C" fn fine_cancel() {
    with(|s| s.fine_job = None);
}

/// `fine_start`, then `fine_run` to the end: the minutes in the output buffer. Returns the point
/// count, or -1 on error.
#[no_mangle]
pub extern "C" fn fine_minutes(net: u32, transit: u32, lat: f64, lon: f64, from_time: i32, step_m: i32, x0: f64, y0: f64) -> i32 {
    let n = fine_start(net, transit, lat, lon, from_time, step_m, x0, y0);
    if n < 0 {
        return -1;
    }
    match fine_run(f64::INFINITY) {
        1 => n,
        _ => -1,
    }
}

/// A timed finer map against a compared network (answer::keep_timed, as the 200 m map's `answer`): from staged
/// keep.ranks (u8, TIMED_RANKS rows of `n`, row 0 the median), keep.counts and keep.ref_counts (u8, `n`), this
/// network's minutes over as many trips as the compared one has, in the output buffer. Returns `n`, or -1 on error.
#[no_mangle]
pub extern "C" fn fine_keep(n: u32) -> i32 {
    with(|s| {
        let r = (|| -> Result<Vec<u8>, String> {
            let ranks = bytes(s, "keep.ranks")?;
            let counts = bytes(s, "keep.counts")?;
            let ref_counts = bytes(s, "keep.ref_counts")?;
            let n = n as usize;
            if ranks.len() != crate::propagation::TIMED_RANKS * n || counts.len() != n || ref_counts.len() != n {
                return Err("fine_keep: ranks, counts and ref_counts of n points".into());
            }
            Ok(crate::answer::keep_timed(&ranks, &counts, &ref_counts))
        })();
        match r {
            Ok(m) => {
                s.out = m;
                n as i32
            }
            Err(e) => {
                fail(s, e);
                -1
            }
        }
    })
}
