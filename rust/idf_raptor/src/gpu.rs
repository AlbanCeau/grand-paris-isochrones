//! GPU (wgpu / Metal) version of `propagation::propagate`, for batches of origins.
//!
//! Same integer arithmetic as the CPU code, so results are byte-identical.
//! One workgroup per (origin, destination point), one invocation per departure
//! minute: each invocation takes the minimum over the point's stops for its
//! minute (reads of consecutive minutes coalesce), then the minutes are sorted
//! in workgroup memory (bitonic sort) and the percentile index read off.

use crate::propagation::{percentile_index, EgressTable};
use wgpu::util::DeviceExt;

/// Departure minutes per batch are limited by workgroup memory.
pub const MAX_ITERATIONS: usize = 256;
const WG: u32 = 64;
const MAX_X: u32 = 65535;

const SHADER: &str = r#"
struct Params {
    n_points: u32, n_stops: u32, n_it: u32, n_origins: u32,
    max_tt: i32, n_pct: u32, pct0: u32, pct1: u32,
    pct2: u32, pct3: u32, n_sort: u32, pad1: u32,
}
@group(0) @binding(0) var<uniform> P: Params;
@group(0) @binding(1) var<storage, read> offsets: array<u32>;
@group(0) @binding(2) var<storage, read> stops: array<u32>;
@group(0) @binding(3) var<storage, read> secs: array<i32>;
@group(0) @binding(4) var<storage, read> stop_times: array<i32>;     // [origin][stop][iteration]
@group(0) @binding(5) var<storage, read_write> stop_min: array<i32>; // [origin][stop]
@group(0) @binding(6) var<storage, read> direct: array<i32>;         // [origin][point]
@group(0) @binding(7) var<storage, read_write> out: array<i32>;      // [origin][percentile][point]

const UNREACHED: i32 = 2147483647;
const WG: u32 = 64u;
var<workgroup> best: array<i32, 256>;
var<workgroup> used: u32;
var<workgroup> sh_base: array<u32, 64>;
var<workgroup> sh_sec: array<i32, 64>;
var<workgroup> sh_keep: array<u32, 64>;
var<workgroup> sh_idx: array<u32, 64>;
var<workgroup> n_kept: u32;

fn pct_index(p: u32) -> u32 {
    switch p { case 0u: { return P.pct0; } case 1u: { return P.pct1; } case 2u: { return P.pct2; } default: { return P.pct3; } }
}

// Pass 1: minimum over the window per (origin, stop), to skip unreached stops.
@compute @workgroup_size(64)
fn stop_minimum(@builtin(global_invocation_id) gid: vec3<u32>) {
    let i = gid.x + gid.y * 65535u * WG;
    if (i >= P.n_origins * P.n_stops) { return; }
    var m = UNREACHED;
    let base = i * P.n_it;
    for (var it = 0u; it < P.n_it; it++) { m = min(m, stop_times[base + it]); }
    stop_min[i] = m;
}

// Pass 2: one workgroup per (origin, point), one invocation per departure minute.
@compute @workgroup_size(64)
fn propagate(@builtin(workgroup_id) wid: vec3<u32>, @builtin(local_invocation_id) lid: vec3<u32>) {
    let t = wid.x + wid.y * 65535u;
    let k = wid.z;
    if (t >= P.n_points) { return; }   // uniform across the workgroup
    let d = direct[k * P.n_points + t];
    for (var it = lid.x; it < P.n_it; it += WG) { best[it] = d; }
    let a = offsets[t];
    let b = offsets[t + 1u];
    var any_used = false;
    // Chunks of up to 64 (stop, seconds) pairs: the workgroup loads a chunk in
    // parallel (one pair per invocation), drops stops never reached in time, then
    // every invocation scans the kept pairs for its own departure minute.
    for (var c = a; c < b; c += WG) {
        let p = c + lid.x;
        var keep = 0u;
        if (p < b) {
            let s = stops[p];
            if (stop_min[k * P.n_stops + s] < P.max_tt) {
                keep = 1u;
                sh_base[lid.x] = (k * P.n_stops + s) * P.n_it;
                sh_sec[lid.x] = secs[p];
            }
        }
        sh_keep[lid.x] = keep;
        workgroupBarrier();
        // compact the kept pairs (prefix count by invocation 0; at most 64)
        if (lid.x == 0u) {
            var n = 0u;
            for (var j = 0u; j < WG; j++) {
                if (sh_keep[j] == 1u) { sh_idx[n] = j; n++; }
            }
            n_kept = n;
        }
        let n = workgroupUniformLoad(&n_kept);
        if (n > 0u) { any_used = true; }
        for (var it = lid.x; it < P.n_it; it += WG) {
            var m = best[it];
            for (var q = 0u; q < n; q++) {
                let j = sh_idx[q];
                let tm = stop_times[sh_base[j] + it];
                var cand = UNREACHED;
                if (tm < P.max_tt) {
                    let x = tm + sh_sec[j];
                    if (x < P.max_tt) { cand = x; }
                }
                m = min(m, cand);
            }
            best[it] = m;
        }
        workgroupBarrier();
    }
    // Cells no stop could improve keep their walk-only time: skip the sort.
    if (lid.x == 0u) { used = 0u; }
    workgroupBarrier();
    if (lid.x == 0u && any_used) { used = 1u; }
    if (workgroupUniformLoad(&used) == 0u) {
        if (lid.x == 0u) {
            var m = UNREACHED;
            if (d != UNREACHED) { m = d / 60; }
            for (var q = 0u; q < P.n_pct; q++) { out[(k * P.n_pct + q) * P.n_points + t] = m; }
        }
        return;
    }
    // Bitonic sort of n_sort (power of two) values, padded with UNREACHED: padding
    // sorts last and only values (not positions) are read, so order statistics below
    // n_it are those of the n_it real values.
    for (var it = P.n_it + lid.x; it < P.n_sort; it += WG) { best[it] = UNREACHED; }
    workgroupBarrier();
    for (var size = 2u; size <= P.n_sort; size <<= 1u) {
        for (var j = size >> 1u; j > 0u; j >>= 1u) {
            for (var i = lid.x; i < P.n_sort; i += WG) {
                let l = i ^ j;
                if (l > i) {
                    let x = best[i];
                    let y = best[l];
                    if ((x > y) == ((i & size) == 0u)) { best[i] = y; best[l] = x; }
                }
            }
            workgroupBarrier();
        }
    }
    if (lid.x < P.n_pct) {
        let v = best[pct_index(lid.x)];
        var m = UNREACHED;
        if (v != UNREACHED) { m = v / 60; }
        out[(k * P.n_pct + lid.x) * P.n_points + t] = m;
    }
}
"#;

/// Faster kernel when the GPU has 32-wide SIMD groups (Apple GPUs) and the window
/// is at most 64 minutes: one SIMD group per point, two minutes per invocation in
/// registers, stop lists broadcast within the group, bitonic sort by lane
/// exchanges. No workgroup memory and no barriers.
const SHADER_SUBGROUP: &str = r#"
struct Params {
    n_points: u32, n_stops: u32, n_it: u32, n_origins: u32,
    max_tt: i32, n_pct: u32, pct0: u32, pct1: u32,
    pct2: u32, pct3: u32, n_sort: u32, pad1: u32,
}
@group(0) @binding(0) var<uniform> P: Params;
@group(0) @binding(1) var<storage, read> offsets: array<u32>;
@group(0) @binding(2) var<storage, read> stops: array<u32>;
@group(0) @binding(3) var<storage, read> secs: array<i32>;
@group(0) @binding(4) var<storage, read> stop_times: array<i32>;     // [origin][stop][iteration]
@group(0) @binding(5) var<storage, read_write> stop_min: array<i32>; // [origin][stop]
@group(0) @binding(6) var<storage, read> direct: array<i32>;         // [origin][point]
@group(0) @binding(7) var<storage, read_write> out: array<i32>;      // [origin][percentile][point]

const UNREACHED: i32 = 2147483647;

fn pct_index(p: u32) -> u32 {
    switch p { case 0u: { return P.pct0; } case 1u: { return P.pct1; } case 2u: { return P.pct2; } default: { return P.pct3; } }
}

fn candidate(tm: i32, sec: i32) -> i32 {
    if (tm < P.max_tt) {
        let x = tm + sec;
        if (x < P.max_tt) { return x; }
    }
    return UNREACHED;
}

fn to_minutes(v: i32) -> i32 {
    if (v == UNREACHED) { return UNREACHED; }
    return v / 60;
}

@compute @workgroup_size(64)
fn propagate_sg(@builtin(workgroup_id) wid: vec3<u32>, @builtin(local_invocation_id) lid: vec3<u32>,
                @builtin(subgroup_invocation_id) lane: u32) {
    let t = (wid.x + wid.y * 65535u) * 2u + lid.x / 32u;   // one point per 32-wide SIMD group
    let k = wid.z;
    if (t >= P.n_points) { return; }   // same for the whole SIMD group
    let d = direct[k * P.n_points + t];
    let i0 = lane;
    let i1 = lane + 32u;
    var v0 = select(UNREACHED, d, i0 < P.n_it);   // padding to 64 stays UNREACHED
    var v1 = select(UNREACHED, d, i1 < P.n_it);
    let a = offsets[t];
    let b = offsets[t + 1u];
    var any_used = false;
    for (var c = a; c < b; c += 32u) {
        let p = c + lane;
        var keep = 0u;
        var base = 0u;
        var sec = 0;
        if (p < b) {
            let s = stops[p];
            if (stop_min[k * P.n_stops + s] < P.max_tt) {
                keep = 1u;
                base = (k * P.n_stops + s) * P.n_it;
                sec = secs[p];
            }
        }
        // only the kept pairs: a bit mask of them, visited lowest first
        var mask = subgroupBallot(keep == 1u).x;
        if (mask != 0u) { any_used = true; }
        loop {
            if (mask == 0u) { break; }
            let q = countTrailingZeros(mask);
            mask &= mask - 1u;
            let bq = subgroupShuffle(base, q);
            let sq = subgroupShuffle(sec, q);
            if (i0 < P.n_it) { v0 = min(v0, candidate(stop_times[bq + i0], sq)); }
            if (i1 < P.n_it) { v1 = min(v1, candidate(stop_times[bq + i1], sq)); }
        }
    }
    if (any_used) {
        // bitonic sort of the 64 values held as (v0 at lane, v1 at lane + 32)
        for (var size = 2u; size <= 64u; size <<= 1u) {
            for (var j = size >> 1u; j > 0u; j >>= 1u) {
                if (j == 32u) {
                    let lo = min(v0, v1);   // size == 64: ascending for both
                    v1 = max(v0, v1);
                    v0 = lo;
                } else {
                    let y0 = subgroupShuffleXor(v0, j);
                    let y1 = subgroupShuffleXor(v1, j);
                    let m0 = (i0 < (i0 ^ j)) == ((i0 & size) == 0u);
                    let m1 = (i1 < (i1 ^ j)) == ((i1 & size) == 0u);
                    v0 = select(max(v0, y0), min(v0, y0), m0);
                    v1 = select(max(v1, y1), min(v1, y1), m1);
                }
            }
        }
    }
    for (var q = 0u; q < P.n_pct; q++) {
        let idx = pct_index(q);
        var v = d;   // no stop helped: every real minute is the walk-only time
        if (any_used) { v = subgroupShuffle(select(v0, v1, idx >= 32u), idx & 31u); }
        if (lane == 0u) { out[(k * P.n_pct + q) * P.n_points + t] = to_minutes(v); }
    }
}
"#;

#[repr(C)]
#[derive(Clone, Copy, bytemuck::Pod, bytemuck::Zeroable)]
struct Params {
    n_points: u32,
    n_stops: u32,
    n_it: u32,
    n_origins: u32,
    max_tt: i32,
    n_pct: u32,
    pct: [u32; 4],
    n_sort: u32,
    pad: u32,
}

/// Per-batch buffers, kept and grown between calls.
struct Batch {
    times: wgpu::Buffer,
    stop_min: wgpu::Buffer,
    direct: wgpu::Buffer,
    out: wgpu::Buffer,
    read: wgpu::Buffer,
    params: wgpu::Buffer,
    sizes: [u64; 4],
}

/// Egress table filtered for one walking speed and egress limit, on the GPU.
pub struct GpuPropagator {
    device: wgpu::Device,
    queue: wgpu::Queue,
    layout: wgpu::BindGroupLayout,
    stop_min_pipeline: wgpu::ComputePipeline,
    propagate_pipeline: wgpu::ComputePipeline,
    subgroup_pipeline: Option<wgpu::ComputePipeline>,
    offsets: wgpu::Buffer,
    stops: wgpu::Buffer,
    secs: wgpu::Buffer,
    batch: Option<Batch>,
    order: Vec<u32>,
    n_points: usize,
    pub speed_mm_per_s: i32,
    pub egress_limit_s: i32,
    pub adapter_name: String,
}

/// One GPU device per process, shared by the transit search and propagation so
/// that stop times can stay on the GPU between the two.
pub struct GpuContext {
    pub device: wgpu::Device,
    pub queue: wgpu::Queue,
    pub name: String,
    /// 32-wide SIMD groups available and verified (see `probe_subgroups_are_32_aligned`).
    pub subgroups: bool,
}

static CONTEXT: std::sync::OnceLock<Result<std::sync::Arc<GpuContext>, String>> =
    std::sync::OnceLock::new();

/// The process-wide GPU context, created on first use.
pub fn context() -> Result<std::sync::Arc<GpuContext>, String> {
    CONTEXT
        .get_or_init(|| GpuContext::create().map(std::sync::Arc::new))
        .clone()
}

impl GpuContext {
    fn create() -> Result<Self, String> {
        let instance = wgpu::Instance::new(wgpu::InstanceDescriptor::new_without_display_handle());
        let adapter = pollster::block_on(instance.request_adapter(&wgpu::RequestAdapterOptions {
            power_preference: wgpu::PowerPreference::HighPerformance,
            ..Default::default()
        }))
        .map_err(|e| format!("no GPU adapter: {e}"))?;
        let info = adapter.get_info();
        // wgpu reports a bucketed size range; the actual width is probed below.
        let subgroups = adapter.features().contains(wgpu::Features::SUBGROUP)
            && info.subgroup_min_size <= 32
            && info.subgroup_max_size >= 32
            && std::env::var_os("IDF_GPU_NO_SUBGROUPS").is_none();
        let (device, queue) = pollster::block_on(adapter.request_device(&wgpu::DeviceDescriptor {
            label: Some("idf_raptor"),
            required_limits: adapter.limits(),
            required_features: (if subgroups {
                wgpu::Features::SUBGROUP
            } else {
                wgpu::Features::empty()
            }) | (adapter.features() & wgpu::Features::TIMESTAMP_QUERY),
            ..Default::default()
        }))
        .map_err(|e| format!("no GPU device: {e}"))?;
        let subgroups = subgroups && probe_subgroups_are_32_aligned(&device, &queue);
        let name = info.name.clone() + if subgroups { " (SIMD groups)" } else { "" };
        Ok(GpuContext {
            device,
            queue,
            name,
            subgroups,
        })
    }
}

/// The SIMD-group kernel assumes 32-wide groups made of consecutive invocations
/// (lane = local index % 32). Check on the device instead of trusting the report.
fn probe_subgroups_are_32_aligned(device: &wgpu::Device, queue: &wgpu::Queue) -> bool {
    let module = device.create_shader_module(wgpu::ShaderModuleDescriptor {
        label: Some("probe"),
        source: wgpu::ShaderSource::Wgsl(
            r#"
@group(0) @binding(0) var<storage, read_write> o: array<u32>;
@compute @workgroup_size(64)
fn probe(@builtin(global_invocation_id) g: vec3<u32>, @builtin(local_invocation_id) l: vec3<u32>,
         @builtin(subgroup_size) n: u32, @builtin(subgroup_invocation_id) lane: u32) {
    o[g.x] = select(0u, 1u, n == 32u && lane == l.x % 32u);
}
"#
            .into(),
        ),
    });
    let pipeline = device.create_compute_pipeline(&wgpu::ComputePipelineDescriptor {
        label: Some("probe"),
        layout: None,
        module: &module,
        entry_point: Some("probe"),
        compilation_options: Default::default(),
        cache: None,
    });
    let n = 64 * 64;
    let size = (n * 4) as u64;
    let out = device.create_buffer(&wgpu::BufferDescriptor {
        label: Some("probe"),
        size,
        usage: wgpu::BufferUsages::STORAGE | wgpu::BufferUsages::COPY_SRC,
        mapped_at_creation: false,
    });
    let read = device.create_buffer(&wgpu::BufferDescriptor {
        label: Some("probe read"),
        size,
        usage: wgpu::BufferUsages::MAP_READ | wgpu::BufferUsages::COPY_DST,
        mapped_at_creation: false,
    });
    let bind = device.create_bind_group(&wgpu::BindGroupDescriptor {
        label: Some("probe"),
        layout: &pipeline.get_bind_group_layout(0),
        entries: &[wgpu::BindGroupEntry {
            binding: 0,
            resource: out.as_entire_binding(),
        }],
    });
    let mut enc = device.create_command_encoder(&wgpu::CommandEncoderDescriptor { label: None });
    {
        let mut pass = enc.begin_compute_pass(&wgpu::ComputePassDescriptor {
            label: None,
            timestamp_writes: None,
        });
        pass.set_pipeline(&pipeline);
        pass.set_bind_group(0, &bind, &[]);
        pass.dispatch_workgroups(64, 1, 1);
    }
    enc.copy_buffer_to_buffer(&out, 0, &read, 0, size);
    queue.submit([enc.finish()]);
    let (tx, rx) = std::sync::mpsc::channel();
    read.map_async(wgpu::MapMode::Read, .., move |r| {
        let _ = tx.send(r);
    });
    if device
        .poll(wgpu::PollType::Wait {
            submission_index: None,
            timeout: None,
        })
        .is_err()
    {
        return false;
    }
    if !matches!(rx.recv(), Ok(Ok(()))) {
        return false;
    }
    let ok = match read.get_mapped_range(..) {
        Ok(view) => bytemuck::cast_slice::<u8, u32>(&view)
            .iter()
            .all(|&v| v == 1),
        Err(_) => false,
    };
    read.unmap();
    ok
}

fn entry(i: u32, ty: wgpu::BufferBindingType) -> wgpu::BindGroupLayoutEntry {
    wgpu::BindGroupLayoutEntry {
        binding: i,
        visibility: wgpu::ShaderStages::COMPUTE,
        ty: wgpu::BindingType::Buffer {
            ty,
            has_dynamic_offset: false,
            min_binding_size: None,
        },
        count: None,
    }
}

impl GpuPropagator {
    /// `order`: processing order of the points (a permutation of 0..n_points).
    /// Points processed together share nearby stops, so a spatial order (e.g. a
    /// Z-order curve) keeps those stops in cache. Results are the same either way.
    pub fn new(
        table: &EgressTable,
        speed_mm_per_s: i32,
        egress_limit_s: i32,
        order: Option<&[u32]>,
    ) -> Result<Self, String> {
        let ctx = context()?;
        let (device, queue) = (ctx.device.clone(), ctx.queue.clone());
        let subgroups = ctx.subgroups;

        // Seconds per (point, stop), as the CPU loop computes them; pairs over the
        // egress limit are dropped (the CPU loop skips them).
        let n_points = table.offsets.len() - 1;
        let order: Vec<u32> = match order {
            Some(o) => {
                let mut seen = vec![false; n_points];
                if o.len() != n_points
                    || o.iter().any(|&p| {
                        (p as usize) >= n_points || std::mem::replace(&mut seen[p as usize], true)
                    })
                {
                    return Err("order must be a permutation of the points".into());
                }
                o.to_vec()
            }
            None => (0..n_points as u32).collect(),
        };
        let (mut offsets, mut stops, mut secs) = (Vec::with_capacity(n_points + 1), vec![], vec![]);
        offsets.push(0u32);
        for &t in &order {
            let t = t as usize;
            for k in table.offsets[t]..table.offsets[t + 1] {
                let s = table.costs_mm[k] / speed_mm_per_s;
                if s < egress_limit_s {
                    stops.push(table.stops[k] as u32);
                    secs.push(s);
                }
            }
            offsets.push(stops.len() as u32);
        }
        if stops.is_empty() {
            stops.push(0);
            secs.push(0);
        }
        let init = |label: &str, contents: &[u8]| {
            device.create_buffer_init(&wgpu::util::BufferInitDescriptor {
                label: Some(label),
                contents,
                usage: wgpu::BufferUsages::STORAGE,
            })
        };
        let offsets = init("offsets", bytemuck::cast_slice(&offsets));
        let stops = init("stops", bytemuck::cast_slice(&stops));
        let secs = init("secs", bytemuck::cast_slice(&secs));
        use wgpu::BufferBindingType::{Storage, Uniform};
        let layout = device.create_bind_group_layout(&wgpu::BindGroupLayoutDescriptor {
            label: Some("propagate"),
            entries: &[
                entry(0, Uniform),
                entry(1, Storage { read_only: true }),
                entry(2, Storage { read_only: true }),
                entry(3, Storage { read_only: true }),
                entry(4, Storage { read_only: true }),
                entry(5, Storage { read_only: false }),
                entry(6, Storage { read_only: true }),
                entry(7, Storage { read_only: false }),
            ],
        });
        let module = device.create_shader_module(wgpu::ShaderModuleDescriptor {
            label: Some("propagate"),
            source: wgpu::ShaderSource::Wgsl(SHADER.into()),
        });
        let pl = device.create_pipeline_layout(&wgpu::PipelineLayoutDescriptor {
            label: Some("propagate"),
            bind_group_layouts: &[Some(&layout)],
            immediate_size: 0,
        });
        let pipeline = |entry_point: &str| {
            device.create_compute_pipeline(&wgpu::ComputePipelineDescriptor {
                label: Some(entry_point),
                layout: Some(&pl),
                module: &module,
                entry_point: Some(entry_point),
                compilation_options: Default::default(),
                cache: None,
            })
        };
        let stop_min_pipeline = pipeline("stop_minimum");
        let propagate_pipeline = pipeline("propagate");
        let subgroup_pipeline = subgroups.then(|| {
            let module = device.create_shader_module(wgpu::ShaderModuleDescriptor {
                label: Some("propagate_sg"),
                source: wgpu::ShaderSource::Wgsl(SHADER_SUBGROUP.into()),
            });
            device.create_compute_pipeline(&wgpu::ComputePipelineDescriptor {
                label: Some("propagate_sg"),
                layout: Some(&pl),
                module: &module,
                entry_point: Some("propagate_sg"),
                compilation_options: Default::default(),
                cache: None,
            })
        });
        let adapter_name = ctx.name.clone();
        Ok(GpuPropagator {
            device,
            queue,
            layout,
            stop_min_pipeline,
            propagate_pipeline,
            subgroup_pipeline,
            offsets,
            stops,
            secs,
            batch: None,
            order,
            n_points,
            speed_mm_per_s,
            egress_limit_s,
            adapter_name,
        })
    }

    /// Free the per-batch buffers (reallocated by the next call).
    pub fn release(&mut self) {
        self.batch = None;
    }

    fn ensure_batch_buffers(&mut self, sizes: [u64; 4]) {
        let fits = self
            .batch
            .as_ref()
            .is_some_and(|b| b.sizes.iter().zip(&sizes).all(|(have, need)| have >= need));
        if fits {
            return;
        }
        let dev = &self.device;
        let buf = |label: &str, size: u64, usage| {
            dev.create_buffer(&wgpu::BufferDescriptor {
                label: Some(label),
                size: size.max(4),
                usage,
                mapped_at_creation: false,
            })
        };
        use wgpu::BufferUsages as U;
        let [times, mins, direct, out] = sizes;
        let times = buf("stop_times", times, U::STORAGE | U::COPY_DST);
        let stop_min = buf("stop_min", mins, U::STORAGE);
        let direct = buf("direct", direct, U::STORAGE | U::COPY_DST);
        let out_buf = buf("out", out, U::STORAGE | U::COPY_SRC);
        let read = buf("read", out, U::MAP_READ | U::COPY_DST);
        let params = buf(
            "params",
            std::mem::size_of::<Params>() as u64,
            U::UNIFORM | U::COPY_DST,
        );
        self.batch = Some(Batch {
            times,
            stop_min,
            direct,
            out: out_buf,
            read,
            params,
            sizes,
        });
    }

    /// Percentiles in whole minutes for a batch of origins, [origin][percentile][point].
    /// `stop_times` is [origin][stop][iteration] (stop-major), `direct` [origin][point].
    #[allow(clippy::too_many_arguments)]
    pub fn propagate(
        &mut self,
        stop_times: &[i32],
        n_origins: usize,
        n_iterations: usize,
        n_stops: usize,
        direct: &[i32],
        max_travel_time_s: i32,
        percentiles: &[f64],
    ) -> Result<Vec<i32>, String> {
        if stop_times.len() != n_origins * n_iterations * n_stops {
            return Err("batch shapes do not match".into());
        }
        if n_origins == 0 {
            return Ok(vec![]);
        }
        self.ensure_batch_buffers(self.sizes(n_origins, n_iterations, n_stops, percentiles.len()));
        let times = self.batch.as_ref().unwrap().times.clone();
        self.queue
            .write_buffer(&times, 0, bytemuck::cast_slice(stop_times));
        self.propagate_from_buffer(
            &times,
            n_origins,
            n_iterations,
            n_stops,
            direct,
            max_travel_time_s,
            percentiles,
        )
    }

    fn sizes(
        &self,
        n_origins: usize,
        n_iterations: usize,
        n_stops: usize,
        n_pct: usize,
    ) -> [u64; 4] {
        [
            (n_origins * n_stops * n_iterations * 4) as u64,
            (n_origins * n_stops * 4) as u64,
            (n_origins * self.n_points * 4) as u64,
            (n_origins * n_pct * self.n_points * 4) as u64,
        ]
    }

    /// Same as `propagate`, reading stop times already on the GPU (same device),
    /// e.g. the transit search's output: nothing large crosses back to the CPU.
    #[allow(clippy::too_many_arguments)]
    pub fn propagate_from_buffer(
        &mut self,
        times: &wgpu::Buffer,
        n_origins: usize,
        n_iterations: usize,
        n_stops: usize,
        direct: &[i32],
        max_travel_time_s: i32,
        percentiles: &[f64],
    ) -> Result<Vec<i32>, String> {
        let n_points = self.n_points;
        if direct.len() != n_origins * n_points
            || times.size() < (n_origins * n_stops * n_iterations * 4) as u64
        {
            return Err("batch shapes do not match".into());
        }
        if n_iterations == 0 || n_iterations > MAX_ITERATIONS {
            return Err(format!(
                "1 to {MAX_ITERATIONS} departure minutes on the GPU"
            ));
        }
        if percentiles.is_empty() || percentiles.len() > 4 {
            return Err("1 to 4 percentiles on the GPU".into());
        }
        if n_origins == 0 {
            return Ok(vec![]);
        }
        let mut pct = [0u32; 4];
        for (i, &p) in percentiles.iter().enumerate() {
            pct[i] = percentile_index(n_iterations, p) as u32;
        }
        let params = Params {
            n_points: n_points as u32,
            n_stops: n_stops as u32,
            n_it: n_iterations as u32,
            n_origins: n_origins as u32,
            max_tt: max_travel_time_s,
            n_pct: percentiles.len() as u32,
            pct,
            n_sort: (n_iterations as u32).next_power_of_two(),
            pad: 0,
        };
        let out_bytes = (n_origins * percentiles.len() * n_points * 4) as u64;
        self.ensure_batch_buffers(self.sizes(n_origins, n_iterations, n_stops, percentiles.len()));
        let timing = std::env::var_os("IDF_GPU_TIMING").is_some();
        let t0 = std::time::Instant::now();
        let b = self.batch.as_ref().unwrap();
        self.queue
            .write_buffer(&b.params, 0, bytemuck::bytes_of(&params));
        // walk-only times in processing order
        let direct_ordered: Vec<i32> = (0..n_origins)
            .flat_map(|k| {
                self.order
                    .iter()
                    .map(move |&p| direct[k * n_points + p as usize])
            })
            .collect();
        self.queue
            .write_buffer(&b.direct, 0, bytemuck::cast_slice(&direct_ordered));
        fn binding(i: u32, b: &wgpu::Buffer) -> wgpu::BindGroupEntry<'_> {
            wgpu::BindGroupEntry {
                binding: i,
                resource: b.as_entire_binding(),
            }
        }
        let bind = self.device.create_bind_group(&wgpu::BindGroupDescriptor {
            label: Some("propagate"),
            layout: &self.layout,
            entries: &[
                binding(0, &b.params),
                binding(1, &self.offsets),
                binding(2, &self.stops),
                binding(3, &self.secs),
                binding(4, times),
                binding(5, &b.stop_min),
                binding(6, &b.direct),
                binding(7, &b.out),
            ],
        });
        let mut enc = self
            .device
            .create_command_encoder(&wgpu::CommandEncoderDescriptor { label: None });
        {
            let mut pass = enc.begin_compute_pass(&wgpu::ComputePassDescriptor {
                label: None,
                timestamp_writes: None,
            });
            pass.set_bind_group(0, &bind, &[]);
            pass.set_pipeline(&self.stop_min_pipeline);
            let groups = ((n_origins * n_stops) as u32).div_ceil(WG);
            pass.dispatch_workgroups(groups.min(MAX_X), groups.div_ceil(MAX_X), 1);
            match &self.subgroup_pipeline {
                Some(sg) if n_iterations <= 64 => {
                    pass.set_pipeline(sg);
                    let groups = (n_points as u32).div_ceil(2); // two points per workgroup
                    pass.dispatch_workgroups(
                        groups.min(MAX_X),
                        groups.div_ceil(MAX_X),
                        n_origins as u32,
                    );
                }
                _ => {
                    pass.set_pipeline(&self.propagate_pipeline);
                    let p = n_points as u32;
                    pass.dispatch_workgroups(p.min(MAX_X), p.div_ceil(MAX_X), n_origins as u32);
                }
            }
        }
        enc.copy_buffer_to_buffer(&b.out, 0, &b.read, 0, out_bytes);
        let t1 = std::time::Instant::now();
        self.queue.submit([enc.finish()]);
        let (tx, rx) = std::sync::mpsc::channel();
        b.read
            .map_async(wgpu::MapMode::Read, ..out_bytes, move |r| {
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
        let t2 = std::time::Instant::now();
        let view = b
            .read
            .get_mapped_range(..out_bytes)
            .map_err(|e| format!("GPU map range: {e:?}"))?;
        let ordered: &[i32] = bytemuck::cast_slice(&view);
        let mut out = vec![0i32; ordered.len()];
        for (row, src) in out.chunks_mut(n_points).zip(ordered.chunks(n_points)) {
            for (i, &p) in self.order.iter().enumerate() {
                row[p as usize] = src[i];
            }
        }
        drop(view);
        b.read.unmap();
        if timing {
            eprintln!(
                "gpu propagate: {n_origins} origins | upload {:.1} ms | GPU {:.1} ms | read back {:.1} ms",
                (t1 - t0).as_secs_f64() * 1e3,
                (t2 - t1).as_secs_f64() * 1e3,
                t2.elapsed().as_secs_f64() * 1e3
            );
        }
        Ok(out)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::propagation::{propagate, PropagationParams};
    use crate::raptor::UNREACHED;

    fn rng(seed: u64) -> impl FnMut(u64) -> u64 {
        let mut x = seed;
        move |m| {
            x ^= x << 13;
            x ^= x >> 7;
            x ^= x << 17;
            x % m
        }
    }

    fn check(n_stops: usize, n_pts: usize, k: usize, n_its: &[usize], seed: u64, shuffled: bool) {
        let mut rnd = rng(seed);
        let mut offsets = vec![0];
        let (mut stops, mut costs) = (vec![], vec![]);
        for _ in 0..n_pts {
            for _ in 0..rnd(40) {
                stops.push(rnd(n_stops as u64) as i32);
                costs.push(rnd(2_500_000) as i32);
            }
            offsets.push(stops.len());
        }
        let table = EgressTable {
            offsets,
            stops,
            costs_mm: costs,
        };
        let prm = PropagationParams {
            speed_mm_per_s: 1333,
            egress_limit_s: 1800,
            max_travel_time_s: 5400,
        };
        let order: Option<Vec<u32>> = shuffled.then(|| {
            let mut o: Vec<u32> = (0..n_pts as u32).collect();
            for i in (1..o.len()).rev() {
                o.swap(i, rnd(i as u64 + 1) as usize);
            }
            o
        });
        let mut gpu = match GpuPropagator::new(
            &table,
            prm.speed_mm_per_s,
            prm.egress_limit_s,
            order.as_deref(),
        ) {
            Ok(g) => g,
            Err(e) => panic!("GPU unavailable: {e}"),
        };
        println!("GPU adapter: {}", gpu.adapter_name);
        for &n_it in n_its {
            // iteration-major per origin, as FastRaptorWorker returns it, and its stop-major transpose
            let st: Vec<i32> = (0..k * n_it * n_stops)
                .map(|_| {
                    if rnd(3) == 0 {
                        UNREACHED
                    } else {
                        rnd(8000) as i32
                    }
                })
                .collect();
            let mut sm = vec![0; st.len()];
            for o in 0..k {
                for it in 0..n_it {
                    for s in 0..n_stops {
                        sm[(o * n_stops + s) * n_it + it] = st[(o * n_it + it) * n_stops + s];
                    }
                }
            }
            let direct: Vec<i32> = (0..k * n_pts)
                .map(|_| {
                    if rnd(2) == 0 {
                        UNREACHED
                    } else {
                        rnd(9000) as i32
                    }
                })
                .collect();
            let pct = [50.0, 5.0, 95.0, 100.0];
            let got = gpu
                .propagate(&sm, k, n_it, n_stops, &direct, prm.max_travel_time_s, &pct)
                .unwrap();
            for o in 0..k {
                let want = propagate(
                    &table,
                    &st[o * n_it * n_stops..(o + 1) * n_it * n_stops],
                    n_it,
                    n_stops,
                    &direct[o * n_pts..(o + 1) * n_pts],
                    prm,
                    &pct,
                );
                for (q, row) in want.iter().enumerate() {
                    let off = (o * pct.len() + q) * n_pts;
                    assert_eq!(
                        &got[off..off + n_pts],
                        &row[..],
                        "n_it {n_it} origin {o} pct {q}"
                    );
                }
            }
        }
    }

    #[test]
    fn gpu_equals_cpu_on_random_batches() {
        check(
            300,
            2000,
            5,
            &[1, 7, 60, 61, 64, 65, 130, 256],
            0x2545F4914F6CDD1D,
            false,
        );
    }

    #[test]
    fn gpu_equals_cpu_with_a_processing_order() {
        check(300, 2000, 3, &[60, 130], 0x51AB5EED, true);
    }

    #[test]
    fn gpu_equals_cpu_beyond_one_dispatch_row() {
        // more than 65,535 points: exercises the second workgroup dimension
        check(500, 70_000, 2, &[60], 0x9E3779B97F4A7C15, false);
    }
}
