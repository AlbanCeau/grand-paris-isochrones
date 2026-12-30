// ---------- cells outside the network (/api/fill, live.fill_layer) ----------
// Inside the network: cells routed from (residents or jobs, their neighbours, the rest of the petite
// couronne, within 1 km of a heavy-rail station). Every other cell takes its nearest inside cell's
// values, a walk across country at fill.kmh away. An isochrone's unreached cells (each walk
// around transit stops at 30 min, a trip on foot all the way at 120) are filled the same way, from the reached cells around them (chamfer distance on the 200 m lattice).
const fill = { ready: null };
function loadFill() {
  return fill.ready || (fill.ready = (async () => {
    const r = await apiFetch("/api/fill");
    if (!r.ok) throw new Error(`fill: ${r.status}`);
    const m = JSON.parse(r.headers.get("X-Meta")), buf = await r.arrayBuffer(), N = m.n_cells, B = m.n_out;
    const ix = new Uint16Array(buf, 0, N), iy = new Uint16Array(buf, 2 * N, N);
    let o = 4 * N;
    const out = new Uint32Array(buf.slice(o, o + 4 * B)); o += 4 * B;
    const near = new Uint32Array(buf.slice(o, o + 4 * B)); o += 4 * B;
    const walk = new Uint16Array(buf.slice(o, o + 2 * B));  // tenths of a minute
    const W = m.width, H = m.height, lattice = new Int32Array(W * H).fill(-1);
    for (let k = 0; k < N; k++) lattice[iy[k] * W + ix[k]] = k;
    const outWalk = new Float32Array(N + 1).fill(-1);  // walk from the nearest inside cell, -1 inside
    for (let b = 0; b < B; b++) outWalk[out[b]] = walk[b] / 10;
    Object.assign(fill, { error: null, meta: m, out, near, walk, W, H, lattice, outWalk, ix, iy, step: 200 / (m.kmh * 1000 / 60) });
    return fill;
  })().catch(err => { fill.ready = null; fill.error = err; throw err; }));  // asked for again when next needed
}
// A "time to reach" layer (/api/needed) extended to the outside cells (the reach layers: 55-reach.js)
function extendNeeded(nd) {
  const m = nd.meta, n = m.n, L = m.n_levels, add = [];
  for (let b = 0; b < fill.out.length; b++) if (nd.inv[fill.out[b]] < 0 && nd.inv[fill.near[b]] >= 0) add.push(b);
  const n2 = n + add.length, mins = new Uint8Array(2 * L * n2), idx = new Uint32Array(n2);
  idx.set(nd.idx);
  add.forEach((b, i) => { idx[n + i] = fill.out[b]; nd.inv[fill.out[b]] = n + i; });
  for (let w = 0; w < 2; w++) for (let l = 0; l < L; l++) {
    const src = (w * L + l) * n, dst = (w * L + l) * n2;
    mins.set(nd.mins.subarray(src, src + n), dst);
    add.forEach((b, i) => {
      const v = nd.mins[src + nd.inv[fill.near[b]]], t = Math.ceil(v + fill.walk[b] / 10);
      mins[dst + n + i] = v === 255 || t > m.max_minutes ? 255 : t;
    });
  }
  return { idx, inv: nd.inv, mins, meta: { ...m, n: n2 } };
}
// An origin attached to a path cut off from the streets (stairs leading nowhere step-free) reaches a
// handful of cells, a remote farm thousands: filling from so few would draw rings around the click.
const CUT_OFF_CELLS = 20;
function cutOff(tt) {  // the number of cells reached when the origin is cut off, else 0
  let n = 0;
  for (let k = 0; k < LIVE.n_cells && n < CUT_OFF_CELLS; k++) if (tt[k] < 255) n++;
  return n < CUT_OFF_CELLS ? n : 0;
}
// An isochrone's cells left unreached: the best reached cell around them plus the walk at fill.kmh
// (two chamfer passes, twice; reached cells keep their routed time). Returns the filled cells.
function fillUnreached(tt, limit = LIVE.max_minutes, tags = null) {  // tags: a filled cell takes its source's
  if (!fill.lattice) return [];
  const { W, H, lattice, step } = fill, diag = step * Math.SQRT2, d = new Float32Array(W * H).fill(Infinity);
  const fixed = new Uint8Array(W * H), src = tags ? new Int32Array(W * H).fill(-1) : null;
  for (let p = 0; p < W * H; p++) { const k = lattice[p]; if (k >= 0 && tt[k] < 255) { d[p] = tt[k]; fixed[p] = 1; if (src) src[p] = p; } }
  const relax = src ? (p, q, c) => { if (d[q] + c < d[p]) { d[p] = d[q] + c; src[p] = src[q]; } }
                    : (p, q, c) => { if (d[q] + c < d[p]) d[p] = d[q] + c; };
  for (let round = 0; round < 2; round++) {
    for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
      const p = y * W + x;
      if (fixed[p] || lattice[p] < 0) continue;
      if (x > 0) relax(p, p - 1, step);
      if (y > 0) { relax(p, p - W, step); if (x > 0) relax(p, p - W - 1, diag); if (x < W - 1) relax(p, p - W + 1, diag); }
    }
    for (let y = H - 1; y >= 0; y--) for (let x = W - 1; x >= 0; x--) {
      const p = y * W + x;
      if (fixed[p] || lattice[p] < 0) continue;
      if (x < W - 1) relax(p, p + 1, step);
      if (y < H - 1) { relax(p, p + W, step); if (x < W - 1) relax(p, p + W + 1, diag); if (x > 0) relax(p, p + W - 1, diag); }
    }
  }
  const filled = [];
  for (let p = 0; p < W * H; p++) {
    const k = lattice[p];
    if (k < 0 || fixed[p] || d[p] === Infinity) continue;
    const t = Math.ceil(d[p] - 1e-6);
    if (t < limit) { tt[k] = t; filled.push(k); if (tags) tags[k] = tags[lattice[src[p]]]; }
  }
  return filled;
}
const jobsOfGrid = () => stat.jobsByGrid || (stat.jobsByGrid = (() => { const a = new Float64Array(LIVE.n_cells + 1);
  DATA.grid.cell.forEach((g, f) => a[g] = DATA.grid.jobs[f]); return a; })());
function addFilledReach(P, J, tt, filled) {  // the panel's residents / jobs within T, with the filled cells
  if (!P || !filled.length) return;
  const pop = popOfGrid(), jobs = jobsOfGrid();
  for (const k of filled) {
    if (!pop[k] && !jobs[k]) continue;
    for (let i = tt[k]; i < P.length; i++) { P[i] += pop[k]; J[i] += jobs[k]; }
  }
}


