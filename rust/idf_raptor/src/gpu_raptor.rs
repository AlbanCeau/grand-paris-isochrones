//! GPU (wgpu / Metal) version of `raptor::Worker::route_layout(true)` for
//! batches of origins sharing one request. Byte-identical to the CPU port.
//!
//! The rounds and departure minutes stay sequential; each step of a round is a
//! parallel pass:
//! - begin minute: clear trips over the time limit and the "updated" flags
//!   (RaptorState.setDepartureTime), or reset everything on the first minute;
//! - access: walk times to stops into round 0;
//! - merge: round r takes the element-wise minimum with round r - 1, only at
//!   stops where round r - 1 fell during this minute (the others already hold
//!   it: each round ends every minute at most the previous one);
//! - scan: one invocation per (origin, running pattern), reading only round
//!   r - 1 and writing round r with atomicMin. Writes are minimums and the
//!   inputs don't change during the pass, so thread order doesn't matter. A
//!   stop's "updated" flag is set by any improving write, i.e. exactly when the
//!   final value is below the value at the start of the pass, which is what
//!   R5's bitsets record. Patterns with no updated stop never board, so
//!   scanning all running patterns equals scanning R5's patternsToExplore;
//! - transfers: from stops reached by transit this round, atomicMin;
//! - record: the last round's transit arrival times, as durations,
//!   minute-major (contiguous writes); one transpose at the end makes them
//!   stop-major.
//!
//! Trip lookup uses binary search when a pattern has no overtaking: departures
//! are then non-decreasing across trips at every stop, so the lowest trip index
//! departing after the boarding time is what R5's linear scans return.

use crate::raptor::{Request, Transit, UNREACHED};
use wgpu::util::DeviceExt;

const MAX_X: u32 = 65535;
const WG: u32 = 64;
const PARAMS_STRIDE: u64 = 256; // uniform dynamic offset alignment
const TILE: usize = 2048; // transpose workgroup memory (values)

const SHADER: &str = r#"
struct Params {
    n_stops: u32, n_patterns: u32, n_origins: u32, rounds: u32,
    round: u32, dep: i32, max_dur: i32, minute: u32,
    n_min: u32, first: u32, n_access: u32, pad: u32,
    board_wait: i32, pad1: u32, pad2: u32, pad3: u32,
}
@group(0) @binding(0) var<uniform> P: Params;
@group(0) @binding(1) var<storage, read> pat_info: array<vec4<u32>>;   // stop offset, length, time offset, trips
@group(0) @binding(2) var<storage, read> pat_noov: array<u32>;
@group(0) @binding(3) var<storage, read> pat_stops: array<u32>;        // stop | pickup << 30 | dropoff << 31
@group(0) @binding(4) var<storage, read> deps: array<i32>;
@group(0) @binding(5) var<storage, read> arrs: array<i32>;
@group(0) @binding(6) var<storage, read> xfer_off: array<u32>;
@group(0) @binding(7) var<storage, read> xfer: array<vec2<i32>>;       // target stop, seconds
@group(0) @binding(8) var<storage, read> acc: array<vec4<i32>>;        // origin, stop, seconds, -
@group(0) @binding(9) var<storage, read_write> best: array<atomic<i32>>;     // [origin][round][stop]
@group(0) @binding(10) var<storage, read_write> best_nt: array<atomic<i32>>;
@group(0) @binding(11) var<storage, read_write> upd: array<atomic<u32>>;
@group(0) @binding(12) var<storage, read_write> upd_nt: array<atomic<u32>>;
@group(0) @binding(13) var<storage, read_write> out: array<i32>;             // [origin][stop][minute]
@group(0) @binding(14) var<storage, read> sp_off: array<u32>;                // patterns at each stop (CSR)
@group(0) @binding(15) var<storage, read> sp: array<u32>;
@group(0) @binding(16) var<storage, read_write> explore: array<atomic<u32>>; // [round parity][origin][pattern] stamp
@group(0) @binding(17) var<storage, read_write> chg: array<atomic<u32>>;     // [origin][round][stop]: minute + 1 if best or best_nt fell this minute
@group(0) @binding(18) var<storage, read_write> tmp: array<i32>;             // [origin][minute][stop], transposed into out at the end

const UNREACHED: i32 = 2147483647;

fn flat(gid: vec3<u32>) -> u32 { return gid.x + gid.y * 65535u * 64u; }
// "Updated" flags hold the step (minute, round) that set them, so they never
// need clearing: a flag counts only if it matches the current step.
fn stamp(r: u32) -> u32 { return P.minute * (P.rounds + 2u) + r + 1u; }
// patterns through stop s are to be scanned in the round after r (patternsToExplore).
// Marks for round r + 1 and reads for round r use different halves (round parity),
// so marking during a scan never hides a pattern the same scan still has to do.
fn explore_idx(r: u32, k: u32, p: u32) -> u32 { return ((r % 2u) * P.n_origins + k) * P.n_patterns + p; }
fn mark_patterns(k: u32, s: u32, r: u32) {
    let st = stamp(r + 1u);
    for (var e = sp_off[s]; e < sp_off[s + 1u]; e++) { atomicStore(&explore[explore_idx(r + 1u, k, sp[e])], st); }
}
fn set_updated(k: u32, r: u32, s: u32) {
    let i = idx(k, r, s);
    if (atomicExchange(&upd[i], stamp(r)) != stamp(r)) { mark_patterns(k, s, r); }
}
fn idx(k: u32, r: u32, s: u32) -> u32 { return (k * (P.rounds + 1u) + r) * P.n_stops + s; }
fn changed(i: u32) { atomicStore(&chg[i], P.minute + 1u); }

@compute @workgroup_size(64)
fn begin_minute(@builtin(global_invocation_id) gid: vec3<u32>) {
    let i = flat(gid);
    if (i >= P.n_origins * (P.rounds + 1u) * P.n_stops) { return; }
    // First minute only. Later minutes skip R5's clearing of times over the limit:
    // every comparison during the search is against a candidate below the limit,
    // so a stale over-limit time and UNREACHED lead to the same decisions; the
    // recorded output applies the limit instead (see record).
    atomicStore(&best[i], UNREACHED);
    atomicStore(&best_nt[i], UNREACHED);
    atomicStore(&upd[i], 0u);
    atomicStore(&upd_nt[i], 0u);
    atomicStore(&chg[i], 0u);
}

@compute @workgroup_size(64)
fn access(@builtin(global_invocation_id) gid: vec3<u32>) {
    let e = flat(gid);
    if (e >= P.n_access) { return; }
    let a = acc[e];
    let t = a.z + P.dep;
    if (t >= P.dep + P.max_dur) { return; }
    let i = idx(u32(a.x), 0u, u32(a.y));
    if (t < atomicMin(&best[i], t)) { changed(i); set_updated(u32(a.x), 0u, u32(a.y)); }
}

@compute @workgroup_size(64)
fn merge(@builtin(global_invocation_id) gid: vec3<u32>) {
    let i = flat(gid);
    if (i >= P.n_origins * P.n_stops) { return; }
    let k = i / P.n_stops;
    let s = i % P.n_stops;
    let cur = idx(k, P.round, s);
    let prev = idx(k, P.round - 1u, s);
    // At the end of every minute each round is at most the previous one (this
    // merge ran last for it, and rounds only fall), so the minimum can differ
    // from round r's value only where round r - 1 fell during this minute.
    if (atomicLoad(&chg[prev]) != P.minute + 1u) { return; }
    var lowered = false;
    let b = atomicLoad(&best[prev]);
    if (b < atomicLoad(&best[cur])) { atomicStore(&best[cur], b); lowered = true; }
    let bn = atomicLoad(&best_nt[prev]);
    if (bn < atomicLoad(&best_nt[cur])) { atomicStore(&best_nt[cur], bn); lowered = true; }
    if (lowered) { changed(cur); }
}

fn set_transit(k: u32, s: u32, t: i32) {
    if (t >= P.dep + P.max_dur) { return; }
    let i = idx(k, P.round, s);
    if (t < atomicMin(&best_nt[i], t)) { atomicStore(&upd_nt[i], stamp(P.round)); changed(i); }
    if (t < atomicMin(&best[i], t)) { changed(i); set_updated(k, P.round, s); }
}

// lowest trip index in [lo, hi) departing after x (departures sorted), or -1
fn first_after(base: u32, len: u32, si: u32, lo: u32, hi: u32, x: i32) -> i32 {
    var l = lo;
    var h = hi;
    while (l < h) {
        let m = (l + h) / 2u;
        if (deps[base + m * len + si] > x) { h = m; } else { l = m + 1u; }
    }
    if (l < hi) { return i32(l); }
    return -1;
}

@compute @workgroup_size(64)
fn scan(@builtin(global_invocation_id) gid: vec3<u32>) {
    let i = flat(gid);
    if (i >= P.n_origins * P.n_patterns) { return; }
    let k = i / P.n_patterns;
    let p = i % P.n_patterns;
    if (atomicLoad(&explore[explore_idx(P.round, k, p)]) != stamp(P.round)) { return; }   // no stop of p updated last round
    let info = pat_info[p];
    let off = info.x;
    let len = info.y;
    let base = info.z;
    let n_trips = info.w;
    let noov = pat_noov[p] == 1u;
    let r_in = P.round - 1u;
    var on_trip = -1;
    for (var si = 0u; si < len; si++) {
        let code = pat_stops[off + si];
        let stop = code & 0x3FFFFFFFu;
        if (on_trip >= 0 && (code >> 31u) == 1u) {
            set_transit(k, stop, arrs[base + u32(on_trip) * len + si]);
        }
        let iin = idx(k, r_in, stop);
        if (atomicLoad(&upd[iin]) == stamp(r_in) && ((code >> 30u) & 1u) == 1u) {
            let earliest = atomicLoad(&best[iin]) + P.board_wait;
            if (on_trip >= 0 && earliest >= deps[base + u32(on_trip) * len + si]) { continue; }
            var new_trip = -1;
            if (noov) {
                // checkEarlierScheduledDeparture / findEarliestScheduledDeparture on sorted departures
                var hi = n_trips;
                if (on_trip >= 0) { hi = u32(on_trip) + 1u; }
                new_trip = first_after(base, len, si, 0u, hi, earliest);
            } else {
                var best_dep = 2147483647;
                for (var t = 0u; t < n_trips; t++) {
                    let d = deps[base + t * len + si];
                    if (d > earliest && d < best_dep) { new_trip = i32(t); best_dep = d; }
                }
            }
            if (new_trip != on_trip) { on_trip = new_trip; }
        }
    }
}

@compute @workgroup_size(64)
fn transfers(@builtin(global_invocation_id) gid: vec3<u32>) {
    let i = flat(gid);
    if (i >= P.n_origins * P.n_stops) { return; }
    let k = i / P.n_stops;
    let s = i % P.n_stops;
    let src = idx(k, P.round, s);
    if (atomicLoad(&upd_nt[src]) != stamp(P.round)) { return; }
    let t_src = atomicLoad(&best_nt[src]);
    let lim = P.dep + P.max_dur;
    for (var e = xfer_off[s]; e < xfer_off[s + 1u]; e++) {
        let x = xfer[e];
        let t = t_src + x.y;
        if (t < lim) {
            let j = idx(k, P.round, u32(x.x));
            if (t < atomicMin(&best[j], t)) { changed(j); set_updated(k, P.round, u32(x.x)); }
        }
    }
}

@compute @workgroup_size(64)
fn record(@builtin(global_invocation_id) gid: vec3<u32>) {
    let i = flat(gid);
    if (i >= P.n_origins * P.n_stops) { return; }
    let k = i / P.n_stops;
    let s = i % P.n_stops;
    let v = atomicLoad(&best_nt[idx(k, P.rounds, s)]);
    var d = UNREACHED;
    if (v < P.dep + P.max_dur) { d = v - P.dep; }   // R5's time limit, deferred (see begin_minute)
    tmp[(k * P.n_min + P.minute) * P.n_stops + s] = d;   // consecutive threads, consecutive addresses
}

// tmp [origin][minute][stop] -> out [origin][stop][minute], through workgroup
// memory: one workgroup per (origin, block of P.pad stops); both the reads
// (P.pad consecutive stops per minute) and the writes (P.pad * n_min
// consecutive values) are contiguous.
var<workgroup> tile: array<i32, 2048>;
@compute @workgroup_size(64)
fn transpose(@builtin(workgroup_id) wid: vec3<u32>, @builtin(local_invocation_id) lid: vec3<u32>) {
    let b = P.pad;
    let nb = (P.n_stops + b - 1u) / b;
    let g = wid.x + wid.y * 65535u;
    if (g >= P.n_origins * nb) { return; }   // same for the whole workgroup
    let k = g / nb;
    let s0 = (g % nb) * b;
    let n = P.n_min * b;
    for (var i = lid.x; i < n; i += 64u) {
        let s = s0 + i % b;
        if (s < P.n_stops) { tile[i] = tmp[(k * P.n_min + i / b) * P.n_stops + s]; }
    }
    workgroupBarrier();
    for (var i = lid.x; i < n; i += 64u) {
        let j = i / P.n_min;
        let s = s0 + j;
        if (s < P.n_stops) { out[(k * P.n_stops + s0) * P.n_min + i] = tile[(i % P.n_min) * b + j]; }
    }
}
"#;

#[repr(C)]
#[derive(Clone, Copy, bytemuck::Pod, bytemuck::Zeroable)]
struct Params {
    n_stops: u32,
    n_patterns: u32,
    n_origins: u32,
    rounds: u32,
    round: u32,
    dep: i32,
    max_dur: i32,
    minute: u32,
    n_min: u32,
    first: u32,
    n_access: u32,
    pad: u32,
    board_wait: i32,
    pad1: u32,
    pad2: u32,
    pad3: u32,
}

/// The transit network on the GPU, for one transfer walking speed and limit.
pub struct GpuRaptor {
    device: wgpu::Device,
    queue: wgpu::Queue,
    layout: wgpu::BindGroupLayout,
    pipelines: [wgpu::ComputePipeline; 7],
    statics: [wgpu::Buffer; 9],
    n_stops: usize,
    n_patterns: usize,
    pub walk_speed_mm_per_s: i32,
    pub max_walk_time_minutes: i32,
    pub adapter_name: String,
    /// Search buffers kept between batches (allocating and zero-filling ~2 GB
    /// per batch cost ~100 ms of GPU time); grown when a batch needs more.
    work: std::sync::Mutex<Option<Work>>,
}

/// best, best_nt, upd, upd_nt, chg (state size), out and tmp (output size), explore.
#[derive(Clone)]
struct Work {
    state: [wgpu::Buffer; 5],
    out: wgpu::Buffer,
    tmp: wgpu::Buffer,
    explore: wgpu::Buffer,
}

#[derive(Clone, Copy)]
enum Step {
    Begin = 0,
    Access,
    Merge,
    Scan,
    Transfers,
    Record,
    Transpose,
}

impl GpuRaptor {
    pub fn new(
        transit: &Transit,
        walk_speed_mm_per_s: i32,
        max_walk_time_minutes: i32,
    ) -> Result<Self, String> {
        let ctx = crate::gpu::context()?;
        let (device, queue) = (ctx.device.clone(), ctx.queue.clone());

        // Running scheduled patterns only (the others are never explored).
        let (mut info, mut noov, mut codes) = (vec![], vec![], vec![]);
        let (mut deps, mut arrs) = (vec![], vec![]);
        for p in 0..transit.running.len() {
            if !transit.running[p] {
                continue;
            }
            let (a, b) = (transit.pattern_offsets[p], transit.pattern_offsets[p + 1]);
            let len = b - a;
            let n = transit.n_trips[p];
            let t0 = transit.time_offsets[p];
            info.push([codes.len() as u32, len as u32, deps.len() as u32, n as u32]);
            noov.push(transit.no_overtaking[p] as u32);
            for i in a..b {
                let s = transit.pattern_stops[i] as u32;
                if s >= 1 << 30 {
                    return Err("too many stops for the GPU encoding".into());
                }
                codes
                    .push(s | (transit.pickup[i] as u32) << 30 | (transit.dropoff[i] as u32) << 31);
            }
            deps.extend_from_slice(&transit.departures[t0..t0 + n * len]);
            arrs.extend_from_slice(&transit.arrivals[t0..t0 + n * len]);
        }
        // Transfers with walking seconds, filtered as doTransfers does.
        let max_walk_mm = walk_speed_mm_per_s.wrapping_mul(max_walk_time_minutes.wrapping_mul(60));
        let (mut xoff, mut xfer) = (vec![0u32], vec![]);
        for s in 0..transit.n_stops {
            let (a, b) = (
                transit.gtfs_transfer_offsets[s],
                transit.gtfs_transfer_offsets[s + 1],
            );
            for (j, pair) in transit.gtfs_transfers[a..b].as_chunks::<2>().0.iter().enumerate() {
                if transit.gtfs_transfer_ok(a / 2 + j) {
                    xfer.push([pair[0], pair[1]]);
                }
            }
            let (a, b) = (
                transit.street_transfer_offsets[s],
                transit.street_transfer_offsets[s + 1],
            );
            for (j, pair) in transit.street_transfers[a..b].as_chunks::<2>().0.iter().enumerate() {
                if pair[1] < max_walk_mm && transit.street_transfer_ok(a / 2 + j) {
                    xfer.push([pair[0], pair[1] / walk_speed_mm_per_s]);
                }
            }
            xoff.push(xfer.len() as u32);
        }
        let n_patterns = info.len();
        // patterns through each stop, among the running ones (R5 patternsForStop, filtered)
        let mut at_stop: Vec<Vec<u32>> = vec![vec![]; transit.n_stops];
        for (cp, inf) in info.iter().enumerate() {
            for &code in &codes[inf[0] as usize..(inf[0] + inf[1]) as usize] {
                let s = (code & 0x3FFF_FFFF) as usize;
                if at_stop[s].last() != Some(&(cp as u32)) {
                    at_stop[s].push(cp as u32);
                }
            }
        }
        let mut sp_off = vec![0u32];
        let mut sp = vec![];
        for l in &at_stop {
            sp.extend_from_slice(l);
            sp_off.push(sp.len() as u32);
        }
        let nonempty = |mut v: Vec<u8>| {
            if v.is_empty() {
                v.extend_from_slice(&[0; 16]);
            }
            v
        };
        let init = |label: &str, bytes: Vec<u8>| {
            device.create_buffer_init(&wgpu::util::BufferInitDescriptor {
                label: Some(label),
                contents: &nonempty(bytes),
                usage: wgpu::BufferUsages::STORAGE,
            })
        };
        let statics = [
            init("pat_info", bytemuck::cast_slice(&info).to_vec()),
            init("pat_noov", bytemuck::cast_slice(&noov).to_vec()),
            init("pat_stops", bytemuck::cast_slice(&codes).to_vec()),
            init("deps", bytemuck::cast_slice(&deps).to_vec()),
            init("arrs", bytemuck::cast_slice(&arrs).to_vec()),
            init("xfer_off", bytemuck::cast_slice(&xoff).to_vec()),
            init("xfer", bytemuck::cast_slice(&xfer).to_vec()),
            init("sp_off", bytemuck::cast_slice(&sp_off).to_vec()),
            init("sp", bytemuck::cast_slice(&sp).to_vec()),
        ];
        let entry =
            |i: u32, ty: wgpu::BufferBindingType, dynamic: bool| wgpu::BindGroupLayoutEntry {
                binding: i,
                visibility: wgpu::ShaderStages::COMPUTE,
                ty: wgpu::BindingType::Buffer {
                    ty,
                    has_dynamic_offset: dynamic,
                    min_binding_size: None,
                },
                count: None,
            };
        use wgpu::BufferBindingType::{Storage, Uniform};
        let mut entries = vec![entry(0, Uniform, true)];
        entries.extend((1..9).map(|i| entry(i, Storage { read_only: true }, false)));
        entries.extend((9..14).map(|i| entry(i, Storage { read_only: false }, false)));
        entries.push(entry(14, Storage { read_only: true }, false));
        entries.push(entry(15, Storage { read_only: true }, false));
        entries.push(entry(16, Storage { read_only: false }, false));
        entries.push(entry(17, Storage { read_only: false }, false));
        entries.push(entry(18, Storage { read_only: false }, false));
        let layout = device.create_bind_group_layout(&wgpu::BindGroupLayoutDescriptor {
            label: Some("raptor"),
            entries: &entries,
        });
        let module = device.create_shader_module(wgpu::ShaderModuleDescriptor {
            label: Some("raptor"),
            source: wgpu::ShaderSource::Wgsl(SHADER.into()),
        });
        let pl = device.create_pipeline_layout(&wgpu::PipelineLayoutDescriptor {
            label: Some("raptor"),
            bind_group_layouts: &[Some(&layout)],
            immediate_size: 0,
        });
        let pipeline = |name: &str| {
            device.create_compute_pipeline(&wgpu::ComputePipelineDescriptor {
                label: Some(name),
                layout: Some(&pl),
                module: &module,
                entry_point: Some(name),
                compilation_options: Default::default(),
                cache: None,
            })
        };
        let pipelines = [
            "begin_minute",
            "access",
            "merge",
            "scan",
            "transfers",
            "record",
            "transpose",
        ]
        .map(pipeline);
        Ok(GpuRaptor {
            device,
            queue,
            layout,
            pipelines,
            statics,
            n_stops: transit.n_stops,
            n_patterns,
            walk_speed_mm_per_s,
            max_walk_time_minutes,
            adapter_name: ctx.name.clone(),
            work: std::sync::Mutex::new(None),
        })
    }

    /// Travel times (s) to every stop for each origin, [origin][stop][iteration],
    /// iteration 0 = latest departure minute: `Worker::route_layout(true)` per
    /// origin. `access[k]` = (stops, seconds) for origin k.
    pub fn route(
        &self,
        request: &Request,
        access: &[(Vec<i32>, Vec<i32>)],
    ) -> Result<Vec<i32>, String> {
        let Some((out, out_len)) = self.route_to_buffer(request, access)? else {
            return Ok(vec![]);
        };
        let dev = &self.device;
        let read = dev.create_buffer(&wgpu::BufferDescriptor {
            label: Some("read"),
            size: (out_len * 4).max(16),
            usage: wgpu::BufferUsages::MAP_READ | wgpu::BufferUsages::COPY_DST,
            mapped_at_creation: false,
        });
        let mut enc = dev.create_command_encoder(&wgpu::CommandEncoderDescriptor { label: None });
        enc.copy_buffer_to_buffer(&out, 0, &read, 0, out_len * 4);
        self.queue.submit([enc.finish()]);
        let (tx, rx) = std::sync::mpsc::channel();
        read.map_async(wgpu::MapMode::Read, .., move |r| {
            let _ = tx.send(r);
        });
        self.device
            .poll(wgpu::PollType::Wait {
                submission_index: None,
                timeout: None,
            })
            .map_err(|e| format!("GPU poll: {e}"))?;
        rx.recv()
            .map_err(|e| e.to_string())?
            .map_err(|e| format!("GPU map: {e}"))?;
        let view = read
            .get_mapped_range(..)
            .map_err(|e| format!("GPU map range: {e:?}"))?;
        let mut result: Vec<i32> = bytemuck::cast_slice(&view).to_vec();
        drop(view);
        read.unmap();
        result.truncate(out_len as usize);
        debug_assert!(result.iter().all(|&v| v == UNREACHED || v >= 0));
        Ok(result)
    }

    /// Free the working buffers kept between batches (reallocated when needed).
    pub fn release(&self) {
        if let Ok(mut w) = self.work.lock() {
            *w = None;
        }
    }

    /// Block until the GPU has finished all submitted work (profiling).
    pub fn wait(&self) -> Result<(), String> {
        self.device
            .poll(wgpu::PollType::Wait { submission_index: None, timeout: None })
            .map(|_| ())
            .map_err(|e| format!("GPU poll: {e}"))
    }

    /// Like `route`, leaving the result on the GPU: (buffer, number of i32 values),
    /// or None for an empty batch. The buffer can feed `GpuPropagator::propagate_from_buffer`.
    pub fn route_to_buffer(
        &self,
        request: &Request,
        access: &[(Vec<i32>, Vec<i32>)],
    ) -> Result<Option<(wgpu::Buffer, u64)>, String> {
        if request.walk_speed_mm_per_s != self.walk_speed_mm_per_s
            || request.max_walk_time_minutes != self.max_walk_time_minutes
        {
            return Err("request walking parameters differ from the GPU network's".into());
        }
        let k_n = access.len();
        let (s_n, p_n, rounds) = (self.n_stops, self.n_patterns, request.max_rides);
        let n_min = request.n_minutes();
        // iterations as in Worker::route: departure from to_time - 60 down to from_time
        let deps: Vec<i32> = (0..)
            .map(|i| request.to_time - 60 * (i + 1))
            .take_while(|&d| d >= request.from_time)
            .collect();
        if deps.len() != n_min {
            return Err("Unexpected number of iterations.".into());
        }
        if k_n == 0 {
            return Ok(None);
        }
        let mut acc: Vec<[i32; 4]> = vec![];
        for (k, (stops, secs)) in access.iter().enumerate() {
            if stops.len() != secs.len() || stops.iter().any(|&s| s < 0 || s as usize >= s_n) {
                return Err(format!("bad access for origin {k}"));
            }
            acc.extend(stops.iter().zip(secs).map(|(&s, &t)| [k as i32, s, t, 0]));
        }
        let state = (k_n * (rounds + 1) * s_n) as u64;
        let out_len = (k_n * s_n * n_min) as u64;
        if state.max(out_len) >= u32::MAX as u64 {
            return Err("batch too large".into());
        }
        let dev = &self.device;
        let buf = |label: &str, size: u64, usage| {
            dev.create_buffer(&wgpu::BufferDescriptor {
                label: Some(label),
                size: size.max(16),
                usage,
                mapped_at_creation: false,
            })
        };
        use wgpu::BufferUsages as U;
        let acc_buf = if acc.is_empty() {
            buf("acc", 16, U::STORAGE)
        } else {
            dev.create_buffer_init(&wgpu::util::BufferInitDescriptor {
                label: Some("acc"),
                contents: bytemuck::cast_slice(&acc),
                usage: U::STORAGE,
            })
        };
        // Kept between batches. The first minute's begin step resets the state
        // buffers (times and stamps); record and transpose overwrite all of tmp
        // and out; explore is cleared below (its stamps restart every batch).
        let explore_len = (2 * k_n * p_n * 4) as u64;
        let w = {
            let mut cache = self.work.lock().map_err(|_| "GPU state poisoned".to_string())?;
            let fits = cache.as_ref().is_some_and(|w| {
                w.state[0].size() >= state * 4 && w.out.size() >= out_len * 4 && w.explore.size() >= explore_len
            });
            if !fits {
                *cache = None; // free the old buffers first
                *cache = Some(Work {
                    state: ["best", "best_nt", "upd", "upd_nt", "chg"].map(|l| buf(l, state * 4, U::STORAGE)),
                    out: buf("out", out_len * 4, U::STORAGE | U::COPY_SRC),
                    tmp: buf("tmp", out_len * 4, U::STORAGE),
                    explore: buf("explore", explore_len, U::STORAGE | U::COPY_DST),
                });
            }
            cache.clone().unwrap()
        };
        let [best, best_nt, upd, upd_nt, chg] = &w.state;
        let (out, tmp, explore) = (&w.out, &w.tmp, &w.explore);
        if n_min > TILE {
            return Err(format!("at most {TILE} departure minutes on the GPU"));
        }
        let block = (TILE / n_min) as u32; // stops per transpose workgroup

        // one Params per (minute, round), selected by dynamic offset
        let mut table = vec![0u8; n_min * (rounds + 1) * PARAMS_STRIDE as usize];
        for (m, &dep) in deps.iter().enumerate() {
            for r in 0..=rounds {
                let p = Params {
                    n_stops: s_n as u32,
                    n_patterns: p_n as u32,
                    n_origins: k_n as u32,
                    rounds: rounds as u32,
                    round: r as u32,
                    dep,
                    max_dur: request.max_trip_duration_minutes * 60,
                    minute: m as u32,
                    n_min: n_min as u32,
                    first: (m == 0) as u32,
                    n_access: acc.len() as u32,
                    pad: block,
                    board_wait: request.board_wait_sec,
                    pad1: 0,
                    pad2: 0,
                    pad3: 0,
                };
                let o = (m * (rounds + 1) + r) * PARAMS_STRIDE as usize;
                table[o..o + std::mem::size_of::<Params>()].copy_from_slice(bytemuck::bytes_of(&p));
            }
        }
        let params = dev.create_buffer_init(&wgpu::util::BufferInitDescriptor {
            label: Some("params"),
            contents: &table,
            usage: U::UNIFORM,
        });
        let st = &self.statics;
        fn binding(i: u32, b: &wgpu::Buffer) -> wgpu::BindGroupEntry<'_> {
            wgpu::BindGroupEntry {
                binding: i,
                resource: b.as_entire_binding(),
            }
        }
        let bind = dev.create_bind_group(&wgpu::BindGroupDescriptor {
            label: Some("raptor"),
            layout: &self.layout,
            entries: &[
                wgpu::BindGroupEntry {
                    binding: 0,
                    resource: wgpu::BindingResource::Buffer(wgpu::BufferBinding {
                        buffer: &params,
                        offset: 0,
                        size: wgpu::BufferSize::new(std::mem::size_of::<Params>() as u64),
                    }),
                },
                binding(1, &st[0]),
                binding(2, &st[1]),
                binding(3, &st[2]),
                binding(4, &st[3]),
                binding(5, &st[4]),
                binding(6, &st[5]),
                binding(7, &st[6]),
                binding(8, &acc_buf),
                binding(9, best),
                binding(10, best_nt),
                binding(11, upd),
                binding(12, upd_nt),
                binding(13, out),
                binding(14, &st[7]),
                binding(15, &st[8]),
                binding(16, explore),
                binding(17, chg),
                binding(18, tmp),
            ],
        });
        let groups = |n: usize| {
            let g = (n as u32).div_ceil(WG);
            (g.min(MAX_X), g.div_ceil(MAX_X))
        };
        let mut steps: Vec<(Step, usize, usize, usize)> = vec![];
        for m in 0..n_min {
            if m == 0 {
                steps.push((Step::Begin, m, 0, k_n * (rounds + 1) * s_n));
            }
            if !acc.is_empty() {
                steps.push((Step::Access, m, 0, acc.len()));
            }
            for r in 1..=rounds {
                steps.push((Step::Merge, m, r, k_n * s_n));
                steps.push((Step::Scan, m, r, k_n * p_n));
                if r < rounds {
                    steps.push((Step::Transfers, m, r, k_n * s_n));
                }
            }
            steps.push((Step::Record, m, 0, k_n * s_n));
        }
        // one workgroup (WG invocations) per (origin, block of stops)
        steps.push((Step::Transpose, 0, 0, k_n * s_n.div_ceil(block as usize) * WG as usize));
        let encode = |pass: &mut wgpu::ComputePass, &(step, m, r, n): &(Step, usize, usize, usize)| {
            let offset = ((m * (rounds + 1) + r) as u64 * PARAMS_STRIDE) as u32;
            pass.set_pipeline(&self.pipelines[step as usize]);
            pass.set_bind_group(0, &bind, &[offset]);
            let (x, y) = groups(n);
            pass.dispatch_workgroups(x, y, 1);
        };
        // IDF_GPU_STEPS: GPU time per step kind (one pass per dispatch, timestamped)
        let profile = std::env::var_os("IDF_GPU_STEPS").is_some()
            && dev.features().contains(wgpu::Features::TIMESTAMP_QUERY)
            && 2 * steps.len() <= wgpu::QUERY_SET_MAX_QUERIES as usize;
        let mut enc = dev.create_command_encoder(&wgpu::CommandEncoderDescriptor { label: None });
        enc.clear_buffer(explore, 0, Some(explore_len)); // zero: no stamp is 0
        if !profile {
            let mut pass = enc.begin_compute_pass(&wgpu::ComputePassDescriptor {
                label: None,
                timestamp_writes: None,
            });
            for s in &steps {
                encode(&mut pass, s);
            }
        } else {
            let n_q = 2 * steps.len() as u32;
            let qs = dev.create_query_set(&wgpu::QuerySetDescriptor {
                label: None,
                ty: wgpu::QueryType::Timestamp,
                count: n_q,
            });
            for (i, s) in steps.iter().enumerate() {
                let mut pass = enc.begin_compute_pass(&wgpu::ComputePassDescriptor {
                    label: None,
                    timestamp_writes: Some(wgpu::ComputePassTimestampWrites {
                        query_set: &qs,
                        beginning_of_pass_write_index: Some(2 * i as u32),
                        end_of_pass_write_index: Some(2 * i as u32 + 1),
                    }),
                });
                encode(&mut pass, s);
            }
            let resolve = buf("resolve", n_q as u64 * 8, U::QUERY_RESOLVE | U::COPY_SRC);
            let read = buf("read", n_q as u64 * 8, U::MAP_READ | U::COPY_DST);
            enc.resolve_query_set(&qs, 0..n_q, &resolve, 0);
            enc.copy_buffer_to_buffer(&resolve, 0, &read, 0, n_q as u64 * 8);
            let t0 = std::time::Instant::now();
            self.queue.submit([enc.finish()]);
            read.map_async(wgpu::MapMode::Read, .., |_| {});
            self.wait()?;
            let wall = t0.elapsed().as_secs_f64() * 1e3;
            let view = read.get_mapped_range(..).map_err(|e| format!("{e:?}"))?;
            let ts: &[u64] = bytemuck::cast_slice(&view);
            let period = self.queue.get_timestamp_period() as f64 * 1e-6; // ms per tick
            let names = ["begin", "access", "merge", "scan", "transfers", "record", "transpose"];
            let mut tot = [(0f64, 0usize); 7];
            for (i, s) in steps.iter().enumerate() {
                let d = ts[2 * i + 1].saturating_sub(ts[2 * i]) as f64 * period;
                tot[s.0 as usize].0 += d;
                tot[s.0 as usize].1 += 1;
            }
            let sum: f64 = tot.iter().map(|t| t.0).sum();
            eprintln!(
                "gpu steps ({k_n} origins): {} | sum {sum:.1} ms, wall {wall:.1} ms",
                names
                    .iter()
                    .zip(tot)
                    .map(|(n, (t, c))| format!("{n} {t:.1} ms/{c}"))
                    .collect::<Vec<_>>()
                    .join(", ")
            );
            drop(view);
            read.unmap();
            return Ok(Some((out.clone(), out_len)));
        }
        self.queue.submit([enc.finish()]);
        Ok(Some((out.clone(), out_len)))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::raptor::{Shared, Worker};

    struct Rng(u64);
    impl Rng {
        fn next(&mut self, m: u64) -> u64 {
            self.0 ^= self.0 << 13;
            self.0 ^= self.0 >> 7;
            self.0 ^= self.0 << 17;
            self.0 % m.max(1)
        }
        fn chance(&mut self, pct: u64) -> bool {
            self.next(100) < pct
        }
    }

    /// Random network shaped like R5's: trips sorted by first departure, overtaking
    /// flagged as FilteredPattern does, some stops visited twice, transfers.
    fn network(rng: &mut Rng) -> Transit {
        let n_stops = 5 + rng.next(60) as usize;
        let n_patterns = 1 + rng.next(30) as usize;
        network_sized(rng, n_stops, n_patterns)
    }

    fn network_sized(rng: &mut Rng, n_stops: usize, n_patterns: usize) -> Transit {
        let (mut po, mut ps, mut pick, mut drop) = (vec![0usize], vec![], vec![], vec![]);
        let (mut running, mut noov, mut n_trips, mut toff) = (vec![], vec![], vec![], vec![]);
        let (mut deps, mut arrs) = (vec![], vec![]);
        for _ in 0..n_patterns {
            let len = 2 + rng.next(8) as usize;
            for _ in 0..len {
                ps.push(rng.next(n_stops as u64) as i32);
                pick.push(!rng.chance(10));
                drop.push(!rng.chance(10));
            }
            po.push(ps.len());
            let n = rng.next(14) as usize;
            let mut trips: Vec<(Vec<i32>, Vec<i32>)> = (0..n)
                .map(|_| {
                    let mut t = 7 * 3600 + rng.next(3 * 3600) as i32;
                    let (mut d, mut a) = (vec![], vec![]);
                    for _ in 0..len {
                        a.push(t);
                        t += rng.next(90) as i32; // dwell
                        d.push(t);
                        t += 30 + rng.next(600) as i32;
                    }
                    (d, a)
                })
                .collect();
            trips.sort_by_key(|(d, _)| d[0]);
            let overtakes = trips
                .windows(2)
                .any(|w| w[0].0.iter().zip(&w[1].0).any(|(x, y)| x > y));
            running.push(!rng.chance(10));
            noov.push(!overtakes);
            n_trips.push(n);
            toff.push(deps.len());
            for (d, a) in trips {
                deps.extend(d);
                arrs.extend(a);
            }
        }
        let mut spo = vec![0usize];
        let mut sp = vec![];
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
            for _ in 0..rng.next(4) {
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

    #[test]
    fn gpu_transit_search_equals_cpu_on_random_networks() {
        let mut rng = Rng(0xD1B54A32D192ED03);
        let mut compared = 0usize;
        for case in 0..300 {
            let t = network(&mut rng);
            let request = Request {
                from_time: 7 * 3600 + 1800 + rng.next(3600) as i32,
                to_time: 0,
                max_rides: 1 + rng.next(6) as usize,
                max_trip_duration_minutes: 20 + rng.next(120) as i32,
                walk_speed_mm_per_s: 900 + rng.next(800) as i32,
                max_walk_time_minutes: 3 + rng.next(30) as i32, board_wait_sec: crate::raptor::MINIMUM_BOARD_WAIT_SEC
            };
            let request = Request {
                to_time: request.from_time + 60 * (1 + rng.next(40) as i32),
                ..request
            };
            let gpu = match GpuRaptor::new(
                &t,
                request.walk_speed_mm_per_s,
                request.max_walk_time_minutes,
            ) {
                Ok(g) => g,
                Err(e) => panic!("GPU unavailable: {e}"),
            };
            let max_dur = request.max_trip_duration_minutes * 60;
            let access: Vec<(Vec<i32>, Vec<i32>)> = (0..1 + rng.next(6))
                .map(|_| {
                    let mut stops: Vec<i32> = (0..rng.next(8))
                        .map(|_| rng.next(t.n_stops as u64) as i32)
                        .collect();
                    stops.sort();
                    stops.dedup(); // one access time per stop, as in R5's map
                    let secs = stops
                        .iter()
                        .map(|_| rng.next(max_dur.min(1800) as u64) as i32)
                        .collect();
                    (stops, secs)
                })
                .collect();
            let got = gpu.route(&request, &access).unwrap();
            let n = t.n_stops * request.n_minutes();
            for (k, (s, a)) in access.iter().enumerate() {
                let want = Worker::new(&t, request, s, a).route_layout(true);
                assert_eq!(
                    &got[k * n..(k + 1) * n],
                    &want[..],
                    "case {case} origin {k} {request:?}"
                );
                compared += want.iter().filter(|&&v| v != UNREACHED).count();
            }
        }
        assert!(
            compared > 1000,
            "too few reached values to be a meaningful test: {compared}"
        );
    }

    /// Successive batches on one GpuRaptor reuse its buffers: larger, then
    /// smaller, with different rounds and windows, each equal to the CPU.
    #[test]
    fn gpu_reused_buffers_give_the_cpu_results() {
        let mut rng = Rng(0x9E3779B97F4A7C15);
        let t = network_sized(&mut rng, 300, 40);
        let (speed, walk) = (1300, 20);
        let gpu = GpuRaptor::new(&t, speed, walk).expect("GPU unavailable");
        for (case, (n_origins, rides, minutes)) in
            [(12, 4, 30), (3, 2, 10), (20, 6, 45), (1, 8, 60), (12, 3, 5), (7, 4, 30)].into_iter().enumerate()
        {
            let from_time = 7 * 3600 + 1800;
            let request = Request {
                from_time,
                to_time: from_time + 60 * minutes,
                max_rides: rides,
                max_trip_duration_minutes: 120,
                walk_speed_mm_per_s: speed,
                max_walk_time_minutes: walk, board_wait_sec: crate::raptor::MINIMUM_BOARD_WAIT_SEC
            };
            let access: Vec<(Vec<i32>, Vec<i32>)> = (0..n_origins)
                .map(|_| {
                    let mut stops: Vec<i32> = (0..1 + rng.next(6)).map(|_| rng.next(t.n_stops as u64) as i32).collect();
                    stops.sort();
                    stops.dedup();
                    let secs = stops.iter().map(|_| rng.next(1200) as i32).collect();
                    (stops, secs)
                })
                .collect();
            let got = gpu.route(&request, &access).unwrap();
            let n = t.n_stops * request.n_minutes();
            for (k, (s, a)) in access.iter().enumerate() {
                let want = Worker::new(&t, request, s, a).route_layout(true);
                assert_eq!(&got[k * n..(k + 1) * n], &want[..], "case {case} origin {k}");
            }
        }
    }

    #[test]
    fn gpu_transit_search_equals_cpu_on_a_large_network() {
        // many patterns and origins at once: concurrent marking and scanning
        let mut rng = Rng(0x8CB92BA72F3D8DD7);
        for case in 0..3 {
            let t = network_sized(&mut rng, 3000, 4000);
            let request = Request {
                from_time: 8 * 3600,
                to_time: 8 * 3600 + 20 * 60,
                max_rides: 6,
                max_trip_duration_minutes: 120,
                walk_speed_mm_per_s: 1333,
                max_walk_time_minutes: 20, board_wait_sec: crate::raptor::MINIMUM_BOARD_WAIT_SEC
            };
            let gpu = GpuRaptor::new(
                &t,
                request.walk_speed_mm_per_s,
                request.max_walk_time_minutes,
            )
            .unwrap();
            let access: Vec<(Vec<i32>, Vec<i32>)> = (0..48)
                .map(|_| {
                    let mut stops: Vec<i32> =
                        (0..30).map(|_| rng.next(t.n_stops as u64) as i32).collect();
                    stops.sort();
                    stops.dedup();
                    let secs = stops.iter().map(|_| rng.next(1200) as i32).collect();
                    (stops, secs)
                })
                .collect();
            let got = gpu.route(&request, &access).unwrap();
            let n = t.n_stops * request.n_minutes();
            let mut reached = 0;
            for (k, (s, a)) in access.iter().enumerate() {
                let want = Worker::new(&t, request, s, a).route_layout(true);
                assert_eq!(
                    &got[k * n..(k + 1) * n],
                    &want[..],
                    "case {case} origin {k}"
                );
                reached += want.iter().filter(|&&v| v != UNREACHED).count();
            }
            assert!(
                reached > 100_000,
                "case {case}: only {reached} reached values"
            );
        }
    }
}
