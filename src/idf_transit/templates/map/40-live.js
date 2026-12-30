// ---------- live isochrones (served by `idf-transit live`) ----------
// The server returns one byte per 200 m cell (minutes, 255 = not reachable);
// a pixel -> cell index downloaded once maps them onto a Web Mercator canvas.
const LIVE = DATA.live;
// The static site (idf_transit/static_site.py, LIVE.static): the live server's /api calls answered by
// static files and by a Web Worker running the engine in WebAssembly (engine/worker.js). Same responses.
const staticApi = { worker: null, calls: new Map(), next: 0 };
function workerCall(op, args) {
  if (!staticApi.worker) {
    const q = new URLSearchParams({ ...(LOW_MEMORY ? { low: 1 } : {}), ...(LIVE.engine ? { v: LIVE.engine } : {}) });
    staticApi.worker = new Worker(`engine/worker.js${q.size ? "?" + q : ""}`, { type: "module" });  // versioned: worker.js V
    staticApi.worker.onmessage = ({ data }) => {
      if (data.progress) { if (!staticApi.quiet) showProgress(data.progress); return; }  // a network downloading
      const c = staticApi.calls.get(data.id);
      staticApi.calls.delete(data.id);
      if (data.error) c.reject(new Error(data.error)); else c.resolve(data.result);
      if (!staticApi.calls.size) downloadEnded();  // a download runs inside a call: none left, none running
      engineGrown(data.mem);
    };
  }
  return new Promise((resolve, reject) => {
    const id = ++staticApi.next;
    staticApi.calls.set(id, { resolve, reject });
    staticApi.worker.postMessage({ id, op, args });
  });
}
// A small device leaving the isochrone tab (80-tabs.js setTab): the worker ended, which gives its WebAssembly memory
// (~200 MB, never shrinking while it lives) back at once; dropping the engine inside the worker would only free it
// at a later garbage collection, too late if the next network is built first. The next call starts a new worker.
function workerStop() {
  if (!staticApi.worker) return;
  staticApi.worker.terminate();
  staticApi.worker = null;
  for (const c of staticApi.calls.values()) c.reject(new Error("superseded"));
  staticApi.calls.clear();
  downloadEnded();
}
// A 2 GB device: the engine's WebAssembly memory never shrinks while its worker lives, and each kind of query leaves
// it at its own high-water mark (the timed rider's searches some 15-30 MB above show up and go's). Past
// ENGINE_CEILING, the worker is ended at an idle moment (no call under way, no isochrone asked, after IDLE_MS of
// quiet) and a new one builds the network again in the background (warm, ~3-4 s on the tablet): the memory is given
// back and the high-water capped, at the cost of that rebuild (a click during it waits for it). The map, its
// origin and its minutes stay on the page, a hover route is routed again by the new worker. At most once every
// RECYCLE_GAP_MS (ticket #41).
const ENGINE_CEILING = 200e6, IDLE_MS = 2000, RECYCLE_GAP_MS = 30000;
function engineGrown(mem) {
  if (!TINY_MEMORY || !LIVE?.static || !(mem > ENGINE_CEILING)) return;
  clearTimeout(staticApi.recycle);
  staticApi.recycle = setTimeout(engineRecycle, IDLE_MS);
}
function engineRecycle() {
  staticApi.recycle = null;
  if (!staticApi.worker || stat.tab !== "iso") return;  // off the isochrone tab, the worker ends anyway (setTab)
  const busy = staticApi.calls.size || live.busy || live.pending || staticApi.downloading;
  const wait = busy ? IDLE_MS : (staticApi.recycled || 0) + RECYCLE_GAP_MS - performance.now();
  if (wait > 0) { staticApi.recycle = setTimeout(engineRecycle, wait); return; }
  staticApi.recycled = performance.now();
  workerStop();
  staticApi.quiet = true;  // no download bar: the files come from the browser's cache
  workerCall("warm", scenario()).catch(() => {}).finally(() => { staticApi.quiet = false; });
}
// A download cut short (the network switched during it, its files later found already fetched) posts no last
// progress: without this the flag stayed set and held back the worker's restart past ENGINE_CEILING (ticket #41).
function downloadEnded() {
  if (!staticApi.downloading) return;
  staticApi.downloading = false;
  const el = document.getElementById("live-progress");
  if (el) el.style.display = "none";
}
// Download progress of a network (worker.js posts {id, loaded, total} bytes): a bar under the hint.
function showProgress({ id, loaded, total }) {
  const el = document.getElementById("live-progress");
  if (!el) return;
  const done = loaded >= total;
  staticApi.downloading = !done;
  el.style.display = done ? "none" : "";
  if (done) return;
  const mb = x => (x / 1e6).toFixed(x < 1e7 ? 1 : 0);
  el.querySelector("i").style.width = `${Math.round(100 * loaded / total)}%`;
  const name = id === "current" ? tr("the network") : L`the “${scenarioLabel()}” network`;
  el.querySelector("span").textContent = L`Downloading ${name} (once): ${mb(loaded)} of ${mb(total)} MB. ` +
    (id === "current" ? tr("You can click already: the isochrone shows once it's here.") : "");
}
// The static site starts fetching the current network as soon as the page runs, not once the map is drawn.
if (LIVE && LIVE.static) {
  staticApi.warm = workerCall("warm", "current");
  // before any isochrone, building the network tells how fast this machine is (about as long as one exact isochrone)
  staticApi.warm.then(r => { if (live.exactMs == null && r.build_ms) live.exactMs = r.build_ms; }).catch(() => {});
}
async function unpackFetch(url) {  // a .brotli file of the static site, decoded by the engine (worker.js "read"); null if missing
  const buf = await workerCall("read", String(new URL(url, location.href)));
  // a small device off the isochrone tab: the worker started only to decode this file (~40 MB of engine memory)
  // ends once nothing else waits on it (workerStop), a moment later: the reach maps' pieces follow one another
  // (55-reach.js), and starting another worker takes a few hundred ms
  clearTimeout(staticApi.idle);
  if (LOW_MEMORY) staticApi.idle = setTimeout(() => { if (stat.tab !== "iso" && !staticApi.calls.size) workerStop(); }, 500);
  return buf ? new Response(buf) : null;
}
// On localhost, report what the map shows to the server it came from (idf_transit/debuglog.py:
// outputs/debug/, scripts/last_click.py), to point at anomalies. Never on a public host.
const DEBUG = ["127.0.0.1", "localhost"].includes(location.hostname);
function debugPost(kind, body, type = "application/json") {
  if (!DEBUG) return;
  fetch(`/__debug/${kind}`, { method: "POST", headers: { "Content-Type": type }, body }).catch(() => {});
}
function debugState() {
  return { time: new Date().toISOString(), url: location.href, static: !!LIVE.static,
           tab: document.querySelector("#tabs button.on")?.dataset.tab, scenario: scenario(), ref: liveRef() || null,
           dep: document.getElementById("live-dep").value, timed: timedOn(), off: offModes(), mode: liveMode(),
           panel: ["live-hint", "live-cut-v", "live-reach", "live-timing"].map(id => {
             const e = document.getElementById(id); return e ? e.innerText.trim() : ""; }).filter(Boolean).join("\n") };
}
async function apiFetch(path) {
  if (!LIVE || !LIVE.static) return fetch(path);
  const u = new URL(path, location.href), q = u.searchParams, sc = q.get("scenario") || "current";
  const json = (v, meta) => new Response(JSON.stringify(v), { headers: meta ? { "X-Meta": JSON.stringify(meta) } : {} });
  const notFound = () => new Response("not computed yet", { status: 404 });
  try {
    switch (u.pathname) {
      case "/api/index": return await unpackFetch("data/index.bin.brotli");
      case "/api/scenarios": return await fetch("data/scenarios.json");
      case "/api/scenario_lines": return await fetch(`data/lines/${encodeURIComponent(sc)}.json`);
      case "/api/reach": {  // one piece (55-reach.js); its network's description, once
        const name = encodeURIComponent(sc), metas = staticApi.reachMeta ??= {}, forget = () => { delete metas[name]; return null; };
        const [m, body] = await Promise.all([
          metas[name] ??= fetch(`data/reach/${name}.json`).then(r => r.ok ? r.text() : forget(), e => { forget(); throw e; }),
          unpackFetch(`data/reach/${name}/${q.get("part")}.bin.brotli`)]);
        return m && body ? new Response(await body.arrayBuffer(), { headers: { "X-Meta": m } }) : notFound();
      }
      case "/api/onehour": case "/api/needed": {
        const kind = u.pathname.slice(5), t = +(q.get("minutes") || 60);
        const name = encodeURIComponent(sc) + (kind === "onehour" && t !== 60 ? `-${t}min` : "");  // other city time budgets
        const m = await fetch(`data/${kind}/${name}.json`);
        if (!m.ok) return notFound();
        const body = await unpackFetch(`data/${kind}/${name}.bin.brotli`);
        return new Response(await body.arrayBuffer(), { headers: { "X-Meta": await m.text() } });
      }
      case "/api/fill": {
        const m = await fetch("data/fill.json");
        if (!m.ok) return notFound();
        const body = await unpackFetch("data/fill.bin.brotli");
        return new Response(await body.arrayBuffer(), { headers: { "X-Meta": await m.text() } });
      }
      case "/api/markers": return await fetch(`data/markers/${encodeURIComponent(sc)}.json`);
      case "/api/fine": {  // the finer map, zoomed in (ticket #25); not with line colours (no tags)
        if (q.get("tags") === "1") return notFound();
        const tiles = (q.get("tiles") || "").split(",").filter(Boolean).map(t => t.split(".").map(Number));
        const r = await workerCall("fine", { lat: +q.get("lat"), lon: +q.get("lon"), dep: q.get("dep") || "08:00", scenario: sc,
          ref: q.get("ref") || null, off: (q.get("off") || "").split(",").filter(Boolean), tiles, step: +(q.get("step") || 50),
          timed: q.get("timed") === "1", real: q.get("real") === "1", walks: q.get("walks") !== "0" });
        return new Response(r.body, { headers: { "X-Meta": JSON.stringify(r.meta) } });
      }
      case "/api/warm": return json(await workerCall("warm", sc));
      case "/api/available": return json({ city: [45, 60, 75, 90], reach: true });  // the export has every tab
      case "/api/tt": {
        const op = q.get("walks") === "1" ? "walks" : "tt";  // liveWalks
        const r = await workerCall(op, { lat: +q.get("lat"), lon: +q.get("lon"), dep: q.get("dep") || "08:00", scenario: sc,
          ref: q.get("ref") || "current", baseline: q.get("baseline") !== "0", off: (q.get("off") || "").split(",").filter(Boolean),
          step: +(q.get("step") || 60), tags: q.get("tags") === "1", timed: q.get("timed") === "1", real: q.get("real") === "1" });
        if (r.same) return new Response(null, { status: 204 });
        return new Response(r.body, { headers: { "X-Meta": JSON.stringify(r.meta) } });
      }
      case "/api/route":
        return json(await workerCall("route", { lat: +q.get("lat"), lon: +q.get("lon"), dep: q.get("dep") || "08:00",
          scenario: sc, ref: q.get("ref") || null, cell: +q.get("cell"), off: (q.get("off") || "").split(",").filter(Boolean),
          timed: q.get("timed") === "1", real: q.get("real") === "1", walks: q.get("walks") !== "0" }));
      case "/api/detail":  // the trip detail (41-detail.js)
        return json(await workerCall("detail", { lat: +q.get("lat"), lon: +q.get("lon"), dep: q.get("dep") || "08:00",
          scenario: sc, ref: q.get("ref") || null, cell: +q.get("cell"), off: (q.get("off") || "").split(",").filter(Boolean),
          timed: q.get("timed") === "1" }));
      case "/api/walks":
        return json(await workerCall("journey", { lat: +q.get("lat"), lon: +q.get("lon"), scenario: sc, cell: +q.get("cell"),
          stops: (q.get("stops") || "").split(",").filter(Boolean).map(x => x.split("-").map(Number)) }));
    }
  } catch (err) {
    const msg = String(err.message || err);  // superseded: a newer map or finer map was asked for (worker.js)
    return new Response(msg, { status: msg === "superseded" ? 409 : 502, statusText: msg });
  }
  return notFound();
}
const live = { idx: null, tt: null, base: null, meta: null, cut: 60, busy: false, pending: null, origin: null,
               lut: new Uint32Array(256), canvas: null, ctx: null, img: null, px: null, col: null, flag: null, first: true };
const RAMP_RGB = ISO_COLORS.map(h => [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16)));
function rampAt(t) {  // continuous along ISO_COLORS, t = 0 (short, dark) .. 1 (long, light)
  const x = t * (RAMP_RGB.length - 1), i = Math.min(Math.floor(x), RAMP_RGB.length - 2), f = x - i;
  return RAMP_RGB[i].map((c, k) => Math.round(c + f * (RAMP_RGB[i + 1][k] - c)));
}
// the isochrone's bands: the finest of LIVE_STEPS with at most LIVE_MAX_BANDS bands up to the cut-off (5 min up to
// 35, 10 up to 70), else the last (15 min, as many as the cut-off needs)
const LIVE_STEPS = [5, 10, 15], LIVE_MAX_BANDS = 7;
const liveBandStep = () => LIVE_STEPS.find(s => Math.ceil(live.cut / s) <= LIVE_MAX_BANDS) || LIVE_STEPS[LIVE_STEPS.length - 1];
function liveBands() {
  const s = liveBandStep(), n = Math.ceil(live.cut / s);
  return Array.from({ length: n }, (_, k) => ({ lo: k * s, hi: Math.min((k + 1) * s, live.cut),
                                              rgb: rampAt(n > 1 ? k / (n - 1) : 0) }));
}
function liveLegend() {
  const bands = liveBands(), step = liveBandStep();
  document.getElementById("live-cut-v").textContent = `${live.cut} min`;
  live.lut.fill(0);
  for (let m = 0; m < live.cut; m++) {  // minutes are whole minutes rounded down: m < cut is "within cut"
    const [r, g, b] = bands[Math.floor(m / step)].rgb;
    live.lut[m] = ((200 << 24) | (b << 16) | (g << 8) | r) >>> 0;
  }
  scaleInto("live-", bands.map(b => `rgb(${b.rgb})`), [0, ...bands.map(b => b.hi)]);
  liveStats();
}
function liveStats() {
  const el = document.getElementById("live-reach"), big = document.getElementById("live-big");
  if (!live.meta) { el.innerHTML = ""; if (big) big.innerHTML = ""; return; }
  const P = live.meta.reach_pop, J = live.meta.reach_jobs, T = LIVE.totals;
  const BP = live.meta.base_reach_pop, BJ = live.meta.base_reach_jobs, rid = live.meta.ref;  // the compared network
  // one line per row: the value and its relative change; the absolute change on hover
  const cellOf = (V, B, i) => !B ? `<td>${short1(V[i])}</td>` :
    `<td class="v2" title="${signed(V[i] - B[i])} vs ${nameOf(rid)} (${short1(B[i])})">${short1(V[i])}` +
    `<span class="chg ${V[i] > B[i] ? "up" : V[i] < B[i] ? "down" : ""}">${pct(V[i], B[i])}</span></td>`;
  // the time budget's residents and jobs, large, as in the access views (the user)
  if (big) {
    const c = live.cut - 1, vs = (V, B) => B ? ` · ${pct(V[c], B[c])}` : "";
    big.innerHTML = `<div><b>${short1(P[c])}</b><span>${L`residents within ${live.cut} min (${Math.round(100 * P[c] / T.pop)}%)`}${vs(P, BP)}</span></div>` +
      `<div><b>${short1(J[c])}</b><span>${L`jobs (${Math.round(100 * J[c] / T.jobs)}%)`}${vs(J, BJ)}</span></div>`;
  }
  el.innerHTML = L`<tr><th></th><th>Within</th><th>Residents</th><th>Jobs</th></tr>` + liveBands().map(b =>
    `<tr><td style="text-align:left;width:18px"><i style="background:rgb(${b.rgb})"></i></td><td class="cut">${b.hi} min</td>` +
    cellOf(P, BP, b.hi - 1) + cellOf(J, BJ, b.hi - 1) + `</tr>`).join("") +
    L`<tr><td></td><td class="k">share</td><td>${Math.round(100 * P[live.cut - 1] / T.pop)}%</td>` +
    `<td>${Math.round(100 * J[live.cut - 1] / T.jobs)}%</td></tr>` +
    (BP ? `<tr><td></td><td colspan="3" class="k" style="text-align:left;padding-top:4px">` +
      L`% change vs ${textOf(rid)}, same click and departure; hover a figure for the absolute change.</td></tr>` : "");
}
// Time gained against the current network (same click and departure), classes:
// 0 = not shown (beyond the cut-off on both networks), 1 = no change, 2.. = GAIN_KEYS,
// NEW_CLS = reachable now but not within the routing limit before, SLOWER_CLS = slower.
const GAIN_KEYS = [
  { lo: 1, color: "#c7e9c0", label: tr("1–4 min faster") }, { lo: 5, color: "#a1d99b", label: tr("5–9 min faster") },
  { lo: 10, color: "#74c476", label: tr("10–14 min faster") }, { lo: 15, color: "#41ab5d", label: tr("15–19 min faster") },
  { lo: 20, color: "#238b45", label: tr("20–29 min faster") }, { lo: 30, color: "#00592a", label: tr("30 min or more faster") },
];
const LOSS_KEYS = [
  { lo: 1, color: "#fdd0a2", label: tr("1–4 min slower") }, { lo: 5, color: "#fdae6b", label: tr("5–9 min slower") },
  { lo: 10, color: "#fd8d3c", label: tr("10–14 min slower") }, { lo: 15, color: "#f16913", label: tr("15–19 min slower") },
  { lo: 20, color: "#d94801", label: tr("20–29 min slower") }, { lo: 30, color: "#8c2d04", label: tr("30 min or more slower") },
];
const NEW_CLS = 2 + GAIN_KEYS.length, SLOWER_CLS = NEW_CLS + 1, GONE_CLS = SLOWER_CLS + LOSS_KEYS.length;
// before any isochrone, the scale already shows the comparison asked for (the user): with a network to compare with
const gainMode = () => (live.tt ? !!live.base : !!liveRef()) && liveMode() !== "time" && !lineMode() && !speedMode();
// Colour by straight-line speed: the distance as the crow flies from the click to each place, over its travel time
// (km/h): how directly the network gets there, whatever the distance. Times are whole minutes rounded down, so a
// place's time is taken as the middle of its minute (t + 0.5); the click's own cell (0 min) shows the walking speed.
const speedMode = () => document.getElementById("live-color").value === "speed";
const SPEED_KEYS = [  // lower bound of each colour, km/h
  { lo: 0, color: "#440154" }, { lo: 4, color: "#46327e" }, { lo: 8, color: "#365c8d" }, { lo: 12, color: "#277f8e" },
  { lo: 16, color: "#1fa187" }, { lo: 20, color: "#4ac16d" }, { lo: 25, color: "#a0da39" }, { lo: 30, color: "#fde725" }];
function speedClass(kmh) { let c = 0; while (c + 1 < SPEED_KEYS.length && kmh >= SPEED_KEYS[c + 1].lo) c++; return c; }
function kmFromOrigin(u, v) {  // lattice coordinates (200 m units) to km from the click
  const [u0, v0] = live.originUV || (live.originUV = latticeAt(live.origin.lng, live.origin.lat));
  return 0.2 * Math.hypot(u - u0, v - v0);
}
function speedOf(km, minutes) {
  if (!(minutes >= 0)) return null;
  return minutes === 0 ? (fill.meta?.kmh || 4.8) : km / ((minutes + 0.5) / 60);
}
function liveSpeedDraw(col) {  // cells by straight-line speed within the cut-off; the legend
  const tt = live.tt, cut = live.cut;
  const speedRGBA = SPEED_KEYS.map(k => rgba(k.color, 210));
  col.fill(0);
  if (fill.ix) for (let k = 0; k < LIVE.n_cells; k++) {
    if (tt[k] >= cut) continue;
    const s = speedOf(kmFromOrigin(fill.ix[k], fill.iy[k]), tt[k]);
    if (s !== null) col[k] = speedRGBA[speedClass(s)];
  }
  liveSpeedScale();
}
function liveSpeedScale() {
  scaleInto("live-", SPEED_KEYS.map(k => k.color), SPEED_KEYS.map(k => k.lo));
  document.getElementById("live-unit").textContent =
    L`km/h: straight-line distance from the click over the travel time, within ${live.cut} min.`;
}
// Colour by last rail mode: per cell, the tag of its median journey (Bundle.travel_times_tagged): 0 walked all
// the way, else (route + 1) << 1 | feeder, route the last metro / RER / Transilien / tram line ridden (none: 1, a bus
// only), feeder set when a bus follows it (drawn hatched).
const lineMode = () => document.getElementById("live-color").value === "line";
const WALK_RGB = [205, 205, 205], FEEDER_RGB = [120, 120, 120], HATCH_PX = 7;  // stripe period, screen pixels
function lineName(l) {
  return l.mode === "rer" ? `RER ${l.name}` : l.mode === "transilien" ? (l.name === "TER" ? "TER" : `Transilien ${l.name}`)
    : /^\d/.test(l.name) ? `M${l.name}` : l.name;
}
function tagInfo(tag) {  // display name and RGB of a tag's line (null: walking / a bus or tram only)
  const l = live.lineById && live.lineById.get((tag >> 1) - 1);
  if (!l) return null;
  return { name: lineName(l), rgb: [1, 3, 5].map(i => parseInt(l.color.slice(i, i + 2), 16)) };
}
function tagText(tag) {
  if (tag === 0) return tr("walking all the way");
  if (tag === 1) return tr("bus only");
  const i = tagInfo(tag);
  return (i ? i.name : tr("a rail line")) + (tag & 1 ? tr(", then bus") : "");
}
function tagRGBA(t) {  // a line tag's colour on the map (packed RGBA, as the canvas pixels)
  const [r, g, b] = t === 0 ? WALK_RGB : t === 1 ? FEEDER_RGB : (tagInfo(t) || { rgb: FEEDER_RGB }).rgb;
  return ((225 << 24) | (b << 16) | (g << 8) | r) >>> 0;
}
function liveLineDraw(col) {  // cells by line colour within the cut-off; the hatch: a bus or tram after the line
  const tt = live.tt, tags = live.tags, cut = live.cut;
  const solid = new Map();
  for (const t of new Set(tags)) solid.set(t, tagRGBA(t));
  const flag = live.flag || (live.flag = new Uint8Array(col.length));
  for (let k = 0; k < col.length; k++) {
    if (tt[k] >= cut) { col[k] = 0; flag[k] = 0; continue; }
    const t = tags[k];
    col[k] = solid.get(t);
    flag[k] = (t & 1) && t > 1 ? 1 : 0;
  }
  const h = hatch();
  h.on = true;
  h.dirty = true;  // the mask painted when the squares show (drawHatch)
  liveLineKeys();
}
// The hatch is drawn in screen space, on a transparent canvas over the map, so its stripes keep the same size at
// every zoom: the mask (canvas pixels, like the isochrone's) is placed with the map's transform, then striped.
// The maps are drawn cell by cell (live.col, stat.col: a colour per cell; live.flag: hatched or not), which smooth
// drawing (60-smooth.js) reads. The square layers' canvases (live-tt, stat) are painted pixel by pixel from them and
// sent to their map textures only while they show: until the squares are first shown (smooth drawing off, or no
// WebGL2), the canvases are 2x1 and have no pixel array, and the hatch has no mask (2 x 9.4 MB of ImageData, more on
// the GPU, for nothing on a 2 GB tablet: ticket #41).
const rasterStale = new Set();
function rasterUpload(id, now = false) {  // now: shown though smooth drawing is on (its layer not ready)
  if (!now && typeof smoothOn === "function" && smoothOn()) { rasterStale.add(id); return; }
  rasterStale.delete(id);
  const s = id === "stat" ? stat : live;
  if (!s.col) return;  // nothing drawn yet
  if (!s.img) {  // the first time the squares show: the canvas at its size, and its pixels
    s.canvas.width = LIVE.width; s.canvas.height = LIVE.height;
    s.img = s.ctx.createImageData(LIVE.width, LIVE.height);
    s.px = new Uint32Array(s.img.data.buffer);
  }
  const idx = live.idx, px = s.px, col = s.col;
  for (let p = 0; p < idx.length; p++) px[p] = col[idx[p]];
  s.ctx.putImageData(s.img, 0, 0);
  if (glLost) return;  // no style meanwhile: MapLibre's copy of the source reads the canvas at the restore (60-smooth.js)
  const src = map.getSource(id);
  src.play(); requestAnimationFrame(() => requestAnimationFrame(() => src.pause()));  // upload once
}
function hatch() {  // the hatch's overlay (its mask: drawHatch, when the squares show)
  if (live.hatch) return live.hatch;
  const over = document.createElement("canvas");
  over.width = over.height = 0;
  over.style.cssText = "position:absolute;left:0;top:0;pointer-events:none";
  map.getCanvasContainer().after(over);
  live.hatch = { mask: null, mctx: null, mimg: null, mpx: null, over, ctx: over.getContext("2d"), on: false, dirty: false };
  map.on("render", drawHatch);
  return live.hatch;
}
function drawHatch() {
  const h = live.hatch;
  if (!h) return;
  if (!h.on || smoothOn() || stat.tab !== "iso" || map.getLayoutProperty("live-tt", "visibility") === "none") {
    // nothing to stripe (smooth drawing stripes in its shader): the overlay emptied once, its memory given back
    if (h.over.width) { h.over.width = h.over.height = 0; h.pattern = null; }
    return;
  }
  if (h.dirty) {  // the mask from the cells' flags, painted pixel by pixel
    if (!h.mask) {
      h.mask = document.createElement("canvas");
      h.mask.width = LIVE.width; h.mask.height = LIVE.height;
      h.mctx = h.mask.getContext("2d"); h.mimg = h.mctx.createImageData(LIVE.width, LIVE.height);
      h.mpx = new Uint32Array(h.mimg.data.buffer);
    }
    const idx = live.idx, flag = live.flag, mpx = h.mpx;
    for (let p = 0; p < idx.length; p++) mpx[p] = flag[idx[p]] ? 0xff000000 : 0;
    h.mctx.putImageData(h.mimg, 0, 0); h.dirty = false;
  }
  const c = map.getCanvas(), dpr = window.devicePixelRatio || 1, w = c.clientWidth, ht = c.clientHeight;
  if (h.over.width !== Math.round(w * dpr) || h.over.height !== Math.round(ht * dpr)) {
    h.over.width = Math.round(w * dpr); h.over.height = Math.round(ht * dpr);
    h.over.style.width = `${w}px`; h.over.style.height = `${ht}px`; h.pattern = null;
  }
  const ctx = h.ctx;
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.clearRect(0, 0, h.over.width, h.over.height);
  if (!h.pattern) {  // white "/" stripes, HATCH_PX apart on screen
    const T = Math.round(HATCH_PX * dpr), tile = document.createElement("canvas");
    tile.width = tile.height = T;
    const tc = tile.getContext("2d");
    tc.strokeStyle = "rgba(255,255,255,0.8)"; tc.lineWidth = T * 0.32;
    tc.beginPath();
    for (const o of [-T, 0, T]) { tc.moveTo(o, T); tc.lineTo(o + T, 0); }
    tc.stroke();
    h.pattern = ctx.createPattern(tile, "repeat");
  }
  const [tl, tr, , bl] = LIVE.corners.map(ll => map.project(ll));
  ctx.setTransform((tr.x - tl.x) / LIVE.width * dpr, (tr.y - tl.y) / LIVE.width * dpr,
                   (bl.x - tl.x) / LIVE.height * dpr, (bl.y - tl.y) / LIVE.height * dpr, tl.x * dpr, tl.y * dpr);
  ctx.imageSmoothingEnabled = false;
  ctx.drawImage(h.mask, 0, 0);
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.globalCompositeOperation = "source-in";
  ctx.fillStyle = h.pattern;
  ctx.fillRect(0, 0, h.over.width, h.over.height);
  ctx.globalCompositeOperation = "source-over";
}
// The line tags drawn on the part of the map in sight: the view, less what the panel covers. From the pixel index the
// isochrone is drawn with, unpopulated cells included (they are coloured too).
function tagsInView() {
  const seen = new Set(), tt = live.tt, tags = live.tags, cut = live.cut, W = LIVE.width, H = LIVE.height;
  const [tl, , br] = LIVE.corners.map(c => map.project(c)), box = map.getContainer().getBoundingClientRect();
  const kx = W / (br.x - tl.x), ky = H / (br.y - tl.y), p = document.querySelector(".panel").getBoundingClientRect();
  const px = x => (x - box.left - tl.x) * kx, py = y => (y - box.top - tl.y) * ky;  // screen to the index's pixels
  const x0 = Math.max(0, Math.floor(px(box.left))), x1 = Math.min(W, Math.ceil(px(box.right)));
  const y0 = Math.max(0, Math.floor(py(box.top))), y1 = Math.min(H, Math.ceil(py(box.bottom)));
  const [pl, pr, pt, pb] = p.width && p.height ? [px(p.left), px(p.right), py(p.top), py(p.bottom)] : [0, 0, 0, 0];
  for (let y = y0; y < y1; y++) {
    const under = y >= pt && y + 1 <= pb;
    for (let x = x0, i = y * W + x0; x < x1; x++, i++) {
      if (under && x >= pl && x + 1 <= pr) continue;
      const k = live.idx[i];
      if (tt[k] < cut) seen.add(tags[k]);
    }
  }
  return seen;
}
function liveLineKeys() {  // residents within the cut-off by last heavy line, solid and hatched
  const tt = live.tt, tags = live.tags, pop = popOfGrid(), cut = live.cut, by = new Map();
  let walk = 0, feeder = 0, total = 0;
  for (let k = 0; k < LIVE.n_cells; k++) {
    if (tt[k] >= cut || !pop[k]) continue;
    const t = tags[k], v = pop[k];
    total += v;
    if (t === 0) { walk += v; continue; }
    if (t === 1) { feeder += v; continue; }
    const i = tagInfo(t), name = i ? i.name : tr("Other");
    const e = by.get(name) || by.set(name, { rgb: i ? i.rgb : FEEDER_RGB, solid: 0, hatched: 0, tags: new Set() }).get(name);
    if (t & 1) e.hatched += v; else e.solid += v;
    e.tags.add(t);
  }
  live.byLine = { rows: [...by.entries()].sort((a, b) => (b[1].solid + b[1].hatched) - (a[1].solid + a[1].hatched)), walk, feeder, total };
  liveLinesInView();
}
// The legend of the line colours: the lines in sight only (the user), at each drawing and when the map stops moving. The
// shares stay those of all the residents within the cut-off. A shorter list makes a shorter panel, which uncovers some map:
// looked at once more then.
function liveLinesInView() {
  if (!live.byLine || !live.tags || !lineMode()) return;
  const panel = document.querySelector(".panel"), before = panel.offsetHeight;
  liveLineRows(tagsInView());
  if (panel.offsetHeight < before) liveLineRows(tagsInView());
}
function liveLineRows(seen) {
  const { walk, feeder, total } = live.byLine;
  const rows = live.byLine.rows.map(([n, e]) => [n, { ...e, on: [...e.tags].some(t => !(t & 1) && seen.has(t)), over: [...e.tags].some(t => t & 1 && seen.has(t)) }])
    .filter(([, e]) => e.on || e.over);
  const MAX = 14, shown = rows.slice(0, MAX), rest = rows.slice(MAX);
  const sw = (rgb, hatched) => `<i style="background:${hatched
    ? `repeating-linear-gradient(135deg, rgba(255,255,255,.8) 0 2px, transparent 2px 5px), rgb(${rgb})`
    : `rgb(${rgb})`}"></i>`;
  const pc = v => total ? `${Math.round(100 * v / total)}%` : "";
  const row = (swatches, label, v, title = "") => `<div class="key" title="${title}">${swatches}${label}<span class="v">${pc(v)}</span></div>`;
  // what the two swatches mean, in the legend itself (the note below is hidden when the legend is pinned, map.html):
  // a neutral grey, so they read as the hatch's key and not as a line. Only what the map shows: the hatched swatch
  // when a bus follows somewhere, the rows with residents, the shared colours of lines both on the map.
  const solid = rows.some(([, e]) => e.on), hatched = rows.some(([, e]) => e.over);
  const cap = solid && hatched ? `<div class="caps"><div class="key">${sw(KEY_RGB, false)}${tr("then on foot")}</div>` +
    `<div class="key">${sw(KEY_RGB, true)}${tr("then a bus")}</div></div>` : "";
  const byColour = new Map();
  for (const [n, e] of rows) { const c = e.rgb.join(); byColour.set(c, [...(byColour.get(c) || []), n]); }
  const shared = [...byColour.values()].filter(ns => ns.length > 1).map(ns => ns.join(L` and `));
  document.getElementById("live-lines").innerHTML = cap +
    shown.map(([n, e]) => row((e.on ? sw(e.rgb, false) : "") + (e.over ? sw(e.rgb, true) : ""), n, e.solid + e.hatched,
      L`${short1(e.solid)} residents walk from ${n}, ${short1(e.hatched)} take a bus after it`)).join("") +
    (rest.length ? row(`<i style="background:linear-gradient(90deg, ${rest.slice(0, 4).map(([, e]) => `rgb(${e.rgb})`).join(", ")}${rest.length < 2 ? ", #fff" : ""})"></i>`, L`${rest.length} other lines`, rest.reduce((a, [, e]) => a + e.solid + e.hatched, 0)) : "") +
    (feeder && seen.has(1) ? row(sw(FEEDER_RGB, false), tr("Bus only"), feeder) : "") + (walk && seen.has(0) ? row(sw(WALK_RGB, false), tr("Walking only"), walk) : "") +
    `<div class="unit">` + L`Residents within ${live.cut} min by the last metro, RER, Transilien or tram line of their fastest journey (median departure).` +
    " " + tr("Only the lines in view are listed.") +
    (hatched ? " " + tr("Hatched swatch: a bus after it.") : "") +
    (shared.length ? " " + L`Same colour on the map: ${shared.join(", ")}.` +
      `<span class="live-only"> ${tr("Hover a cell for its line.")}</span>` : "") + "</div>";
}
const KEY_RGB = [150, 150, 150];  // the hatch's key: a neutral grey
const popOfGrid = () => stat.popByGrid || (stat.popByGrid = (() => { const a = new Float64Array(LIVE.n_cells + 1);
  DATA.grid.cell.forEach((g, f) => a[g] = DATA.grid.pop[f]); return a; })());
function gainClass(v, b, cut, lost) {  // a place's class on the comparison map (0: beyond the cut-off on both networks)
  // v: minutes on this network, b: on the compared one (255 = not reachable within the routing limit)
  // A future network against today's shows the minutes gained only (the user, 2026-12-25: said on the About page, the RER E
  // to Mantes): a place slower than today, or no longer within the cut-off, is "no gain". Lost: step-free against the walker.
  if (v >= cut && b >= cut) return 0;
  if (v >= cut) return lost ? GONE_CLS : 1;  // within the cut-off before, not any more
  let c;
  if (b >= cut) {  // within the cut-off now, not before
    if (lost) return 1;
    if (live.showNew) return NEW_CLS;
    // not reachable before within the routing limit: the time before is unknown, past the limit. Grade by the
    // least it can have gained (limit + 1 - v), else every edge cell reads "30 min or more" (a dark ring)
    const g = (b === 255 ? LIVE.max_minutes + 1 : b) - v; c = 2; while (c - 1 < GAIN_KEYS.length && g >= GAIN_KEYS[c - 1].lo) c++;
    return c;
  }
  if (v > b && !lost) return 1;
  if (v > b) { const l = v - b; c = SLOWER_CLS; while (c - SLOWER_CLS + 1 < LOSS_KEYS.length && l >= LOSS_KEYS[c - SLOWER_CLS + 1].lo) c++; return c; }
  if (v === b || lost) return 1;
  const g = b - v; c = 2; while (c - 1 < GAIN_KEYS.length && g >= GAIN_KEYS[c - 1].lo) c++;
  return c;
}
function liveGainClasses() {
  // "lost" (step-free vs the same network for an able-bodied walker): no gains. A step-free journey is never
  // faster; the engine's residue (1 min on a few cells, tests/test_stepfree_routing.py) counts as same time.
  const n = LIVE.n_cells, tt = live.tt, base = live.base, cut = live.cut, pop = popOfGrid(), lost = liveMode() === "lost";
  const cls = live.gcls || (live.gcls = new Uint8Array(n + 1)), res = new Float64Array(GONE_CLS + 1);
  cls.fill(0);
  for (let k = 0; k < n; k++) {
    const c = gainClass(tt[k], base[k], cut, lost);
    if (!c) continue;
    cls[k] = c; res[c] += pop[k];
  }
  return { cls, res };
}
function liveGainLut() {
  if (live.glut) return live.glut;
  const lut = new Uint32Array(256);
  lut[1] = rgba("#9e9e9e", 70);
  GAIN_KEYS.forEach((k, i) => lut[2 + i] = rgba(k.color, 220));
  lut[NEW_CLS] = rgba("#2166ac", 220);  // "newly within", when its toggle is on (otherwise graded by time gained)
  LOSS_KEYS.forEach((k, i) => lut[SLOWER_CLS + i] = rgba(k.color, 220));
  lut[GONE_CLS] = rgba("#3f007d", 220);
  return live.glut = lut;
}
// The comparison's colour scale, as the travel time's (the user): no gain (or the same time) in grey, then the minutes
// gained (or lost, step-free against the walker), the tick at each edge between two colours. The classes that aren't minutes
// (newly within the cut-off, no longer within it) are named under it; the residents per class are in the roll-down.
function liveGainScale(res) {
  const ref = live.meta?.ref || liveRef(), lost = liveMode() === "lost", same = { color: "#d3d3d3" };  // #9e9e9e at the map's opacity, on white
  const keys = lost ? LOSS_KEYS : GAIN_KEYS;
  scaleInto("live-", [same, ...keys].map(k => k.color), [0, ...keys.map(k => k.lo)]);
  const other = (color, text) => ` <span style="color:${color}">${text}</span>`;
  document.getElementById("live-unit").innerHTML =
    (lost ? L`Minutes lost vs ${textOf(ref)}.` : L`Minutes gained vs ${textOf(ref)}.`) +
    (res[GONE_CLS] > 0 ? other("#3f007d", L`In purple: no longer within ${live.cut} min.`) : "");
  // the places newly within the cut-off, and whether they show in blue: with the scale, not in the roll-down (the user)
  document.getElementById("live-new").innerHTML = lost ? "" :
    L`<label class="key" style="cursor:pointer" title="Cells within ${live.cut} min now but not on the compared network: ` +
    L`shown in blue, or by time gained (unticked; over 120 min before counts as 30 min or more)">` +
    `<input type="checkbox" id="show-new"${live.showNew ? " checked" : ""}>` +
    L`<i style="background:#2166ac"></i>Newly within ${live.cut} min` +
    `<span class="v">${live.showNew && live.tt ? short1(res[NEW_CLS]) + tr(" res.") : ""}</span></label>`;
}
function liveGainKeys(res) {
  const row = (color, label, r, a) => `<div class="key"><i style="background:${color}${a ? ";opacity:.45" : ""}"></i>${label}` +
    L`<span class="v">${short1(r)} res.</span></div>`;
  liveGainScale(res);
  document.getElementById("live-keys").innerHTML =
    (liveMode() === "lost" ? "" : GAIN_KEYS.map((k, i) => row(k.color, k.label, res[2 + i])).reverse().join("")) +
    row("#9e9e9e", liveMode() === "lost" ? tr("Same time") : tr("No gain"), res[1], true) +
    LOSS_KEYS.map((k, i) => res[SLOWER_CLS + i] > 0 ? row(k.color, k.label, res[SLOWER_CLS + i]) : "").join("") +
    (res[GONE_CLS] > 0 ? row("#3f007d", L`No longer within ${live.cut} min`, res[GONE_CLS]) : "") +
    L`<div class="unit">Cells within ${live.cut} min on either network (vs ${textOf(live.meta.ref)}); residents per class. ` +
    L`Times are medians over the departure window, in whole minutes.</div>`;
}
function liveTimeScale(named) {  // the time ramp back (the other colourings write their own)
  const bands = liveBands();
  if (named) document.getElementById("live-unit").textContent = tr("Travel time, minutes");
  scaleInto("live-", bands.map(b => `rgb(${b.rgb})`), [0, ...bands.map(b => b.hi)]);
}
function liveDraw() {  // the isochrone and its scale; before the first one, the scale alone
  const t = performance.now(), gain = gainMode(), lines = lineMode() && !!live.tags;
  const speed = speedMode(), drawn = !!live.tt;
  document.getElementById("live-legend").style.display = lines ? "none" : "";
  const turns = turnsSync("live-scale", (drawn ? !!live.base : true) && !lineMode() && !speed);  // another colouring compares nothing
  document.getElementById("live-unit").style.display = speed || gain || turns ? "" : "none";
  document.getElementById("live-new").style.display = gain ? "" : "none";
  document.getElementById("live-keys").style.display = gain && drawn ? "" : "none";
  document.getElementById("live-lines").style.display = lines ? "" : "none";
  if (!drawn) {
    if (speed) liveSpeedScale();
    else if (gain) liveGainScale(new Float64Array(GONE_CLS + 1));
    else liveTimeScale(turns);
    return 0;
  }
  const col = live.col || (live.col = new Uint32Array(LIVE.n_cells + 1));
  if (live.hatch) live.hatch.on = lines;
  if (lines) liveLineDraw(col);
  else if (speed) liveSpeedDraw(col);
  else if (gain) {
    const { cls, res } = liveGainClasses(), lut = liveGainLut();
    for (let k = 0; k < col.length; k++) col[k] = lut[cls[k]];
    liveGainKeys(res);
  } else {
    const tt = live.tt, lut = live.lut;
    for (let k = 0; k < col.length; k++) col[k] = lut[tt[k]];
    liveTimeScale(turns);
  }
  rasterUpload("live-tt");
  smoothUpload("live-tt", col, lines ? live.flag : null).then(fineSync);
  drawHatch();
  if (typeof hoverRefresh === "function") hoverRefresh();  // the panel under a still pointer: the new map's figures
  return performance.now() - t;
}
// Slow machines (the web version, an exact isochrone over SLOW_MS): a quick preview first, with departures
// every PREVIEW_STEP s instead of every minute (scripts/web_speed.py: a minute or two off at most places),
// then the exact map. Dragging the origin uses previews while it moves, the exact map once it rests.
const SLOW_MS = 450, PREVIEW_STEP = 300;
// A small device comparing two networks goes straight to the exact map: it holds one network at a time, so the
// preview and then the exact map each rebuilt a network (worker.js tt), ~50-100 MB of garbage per build on a 2 GB tablet.
// Timed departures have no preview: trips are told apart minute by minute (propagation.rs timed_pick).
const previewStep = () => LIVE.static && live.exactMs > SLOW_MS && !(LOW_MEMORY && liveRef() && liveRef() !== scenario())
  && !timedOn() ? PREVIEW_STEP : 60;
// A timed departure (propagation.rs timed_pick) is the median over the trips that can be caught, each counted once. A
// network that only adds lines to the compared one (gainRef) adds trips, among them some arriving earlier but taking
// longer, so that median can rise where every trip of today still runs: a timed traveller can always take today's.
// So against gainRef, a cell timed slower than on the compared network takes its time, and its route is the compared
// network's (routeRow). The same hides the real losses of the RER E to Mantes, which takes line J's trains (the user: not
// shown, said on the About page; gainClass for a departure at random). Marks the cells changed (null: none can be). P, J: reach curves to update (or null).
function clampTimed(tt, base, meta, P, J) {
  if (!meta.timed || !meta.ref || meta.ref !== gainRef()) return null;
  const pop = P ? popOfGrid() : null, jobs = P ? jobsOfGrid() : null, out = new Uint8Array(tt.length);
  for (let k = 0; k < base.length; k++) {
    const b = base[k], t = tt[k];
    if (!(b < t)) continue;
    out[k] = 1; tt[k] = b;
    if (P && (pop[k] || jobs[k])) for (let i = b; i < Math.min(t, P.length); i++) { P[i] += pop[k]; J[i] += jobs[k]; }
  }
  return out;
}
// A departure timed to the timetable (bundle.py Bundle.percentile; the web version: wasm.rs net_set_percentile), not the
// median over the window
const timedOn = () => !!document.getElementById("live-timed")?.checked;
// Does the map count the delays (settings.map_delays: a build option, on by default)? LIVE.delays is false when not
const delaysOn = () => LIVE.delays !== false;
// the networks with their delays (as_run.py): for a departure at random, a timed one still rides the published timetable
const realOn = () => delaysOn() && !timedOn();
// what the tabs' explanations add when their matrices count the delays (tab_layers, access-maps)
const delaysSaid = () => delaysOn() ? " " + tr("Delays counted, on average.") : "";
// the note under the departure options: with the delays, for a departure at random only
function delaysNote() {
  const e = document.getElementById("live-delays-note");
  if (e) e.style.display = realOn() ? "" : "none";
}
function liveHint() {
  document.getElementById("live-hint").innerHTML = (scenario() !== "current" ? `<b>${scenarioLabel()}.</b> ` : "") + (live.hintHtml || "");
}
// Draws a click's answer (/api/tt): its bytes and what is said of them. `again`: the same click with more of its walks.
async function liveShow(buf, meta, lngLat, again = false) {
  if (again) liveHint();
  live.meta = meta;
  if (live.meta.off && live.meta.off.length)
    document.getElementById("live-hint").innerHTML += L` <b>Without ${live.meta.off.join(", ")}</b> (unchecked below).`;
  if (live.meta.timed) document.getElementById("live-hint").innerHTML += ` <b>${tr("Departures timed to the timetable.")}</b>`;
  if (live.meta.real) document.getElementById("live-hint").innerHTML += ` <b>${tr("Delays counted, on average.")}</b>`;
  live.tt = new Uint8Array(LIVE.n_cells + 1); live.tt.set(buf.subarray(0, LIVE.n_cells)); live.tt[LIVE.n_cells] = 255;
  live.base = null;  // liveRef()'s times for the same click
  if (live.meta.baseline && buf.length >= 2 * LIVE.n_cells) {
    live.base = new Uint8Array(LIVE.n_cells + 1); live.base.set(buf.subarray(LIVE.n_cells, 2 * LIVE.n_cells));
    live.base[LIVE.n_cells] = 255;
  }
  live.clamped = live.base ? clampTimed(live.tt, live.base, live.meta, live.meta.reach_pop, live.meta.reach_jobs) : null;
  live.tags = null;  // line tags (colour by last heavy line), after the times
  if (live.meta.tagged) {
    const off = (live.base ? 2 : 1) * LIVE.n_cells;
    live.tags = new Uint16Array(LIVE.n_cells + 1);
    live.tags.set(new Uint16Array(buf.slice(off, off + 2 * LIVE.n_cells).buffer));
    live.lineById = new Map((live.meta.lines || []).map(l => [l.id, l]));
  }
  try { await loadFill(); } catch (err) { /* no fill: R5's cells only */ }
  live.filled = new Uint8Array(LIVE.n_cells + 1);
  const reached = cutOff(live.tt);  // nothing filled in from a cut-off origin (50-fill.js)
  live.cutOff = reached > 0;
  if (live.cutOff) document.getElementById("live-hint").innerHTML +=
    L` <b>This point is cut off:</b> it attaches to a path the walk can't leave ` +
    L`(${reached} cell${reached > 1 ? "s" : ""} reached), so nothing is filled in. Try a click a few metres away.`;
  const ff = live.cutOff ? [] : fillUnreached(live.tt, LIVE.max_minutes, live.tags);
  ff.forEach(k => live.filled[k] = 1);
  addFilledReach(live.meta.reach_pop, live.meta.reach_jobs, live.tt, ff);
  if (live.base && !live.cutOff) {
    const bf = fillUnreached(live.base);
    // A filled cell's time (its neighbours plus a straight walk) is a guess, and an optimistic one. Against a
    // network the shown one only adds lines to (gainRef: the current network for a GPE stage), the shown time
    // is a bound: the compared network can't be faster. So a compared cell filled in below the shown network's
    // time takes that time, else the guess reads as "slower with the new lines" where the routing never says so.
    if (live.meta.ref && live.meta.ref === gainRef())
      for (const k of bf) if (live.tt[k] < 255 && live.tt[k] > live.base[k]) live.base[k] = live.tt[k];
    addFilledReach(live.meta.base_reach_pop, live.meta.base_reach_jobs, live.base, bf);
  }
  live.origin = lngLat; live.originUV = null;
  if (!glLost) map.getSource("live-origin").setData({ type: "Feature", geometry: { type: "Point", coordinates: [lngLat.lng, lngLat.lat] } });
  liveDraw();
  liveStats();
}
// The map shown is another click's, or another setting's, while the one asked for computes: greyed until it comes (the user), after
// STALE_MS, so that a fast computer never flickers. Its colours are in a texture already: one frame, nothing drawn again (60-smooth.js).
const STALE_MS = 300;
function liveStale(on) {
  if (!!live.stale === on) return;
  live.stale = on;
  staleSquares();
  map.triggerRepaint();
}
async function liveQuery(lngLat, step = previewStep()) {
  if (!live.idx) return;
  live.asked = lngLat;  // the latest point asked for, drawn or not yet (liveRequery)
  if (live.busy) { live.pending = { lngLat, step }; return; }  // keep only the latest request
  live.busy = true;
  let path = null, key = null;  // key: the map asked for, a preview or not
  // not a preview while its exact map computes (the same map, coarser), nor the previews that follow the origin dragged
  const grey = setTimeout(() => { if (live.origin && !live.dragging && key !== live.shown) liveStale(true); }, STALE_MS);
  const t0 = performance.now();
  const timing = document.getElementById("live-timing");
  const note = setTimeout(() => {  // something is happening: the marker now, a note if it takes a while
    timing.style.display = "";
    timing.innerHTML = `<span class="computing">${staticApi.downloading ? tr("The isochrone will show once the network is downloaded (progress above)…")
                                                                        : tr("Computing the isochrone…")}</span>`;
  }, 150);
  if (!glLost && map.getSource("live-origin"))  // (a lost context: no style until it is back, 60-smooth.js)
    map.getSource("live-origin").setData({ type: "Feature", geometry: { type: "Point", coordinates: [lngLat.lng, lngLat.lat] } });
  try {
    const dep = document.getElementById("live-dep").value, sc = scenario();
    const slow = sc === "current" ? null : setTimeout(() => {  // another network: its bundle may be loading
      document.getElementById("live-hint").textContent = L`Loading the “${scenarioLabel()}” network…`;
    }, 800);
    path = `/api/tt?lat=${lngLat.lat.toFixed(6)}&lon=${lngLat.lng.toFixed(6)}&dep=${dep}&scenario=${encodeURIComponent(sc)}&ref=${encodeURIComponent(liveRef() || "current")}&off=${offModes().join(",")}` +
                             (step !== 60 ? `&step=${step}` : "") + (lineMode() ? "&tags=1" : "") + (timedOn() ? "&timed=1" : "") + (realOn() ? "&real=1" : "");
    key = path.replace(/&step=\d+/, "");
    const r = await apiFetch(path);
    if (slow) clearTimeout(slow);
    liveHint();
    if (!r.ok) throw new Error(`server: ${r.status} ${(await r.text()).slice(0, 200)}`);  // the engine's own message
    const buf = new Uint8Array(await r.arrayBuffer());
    await liveShow(buf, JSON.parse(r.headers.get("X-Meta")), lngLat);
    live.shown = key;
    if (live.first) { live.first = false; document.querySelector('input[name="density"][value="none"]').click(); }
    // the live server searches both networks at once (engine_ms: the wall time); the web version one after the other
    const each = live.meta.engine_ms / (live.meta.baseline && LIVE.static ? 2 : 1);
    // how long an exact isochrone takes here: a running average (clicks differ: Paris costs more than the countryside)
    if (step === 60) live.exactMs = live.exactMs == null ? each : (live.exactMs + each) / 2; else live.previewMs = each;
    const el = document.getElementById("live-timing");
    el.style.display = "";
    el.innerHTML = (step !== 60 ? `<span class="computing">Preview (departures every ${step / 60} min); the exact map follows…</span><br>` : "") +
      L`<b>${Math.round(performance.now() - t0)} ms</b> click → map`;  // the headline only (phases: DEBUG log)
    live.lastStep = step;
    dashSync();  // the networks at the address (45-address.js)
    if (DEBUG) {
      debugPost("click", JSON.stringify({ ...debugState(), lat: +lngLat.lat.toFixed(6), lon: +lngLat.lng.toFixed(6),
                                          cell: gridAt(lngLat), step, meta: live.meta }));
      debugPost("minutes", buf, "application/octet-stream");
      map.once("render", () => map.getCanvas().toBlob(b => b && debugPost("snapshot", b, "image/png")));
      map.triggerRepaint();
    }
  } catch (err) {
    document.getElementById("live-hint").textContent = `Error: ${err.message}. ${LIVE.static ? "" : "Is idf-transit live still running?"}`;
  } finally {
    clearTimeout(note); clearTimeout(grey);
    live.busy = false;
    if (!live.pending || live.dragging) liveStale(false);  // (another one asked for meanwhile: this one is out of date too)
    if (live.pending) { const p = live.pending; live.pending = null; liveQuery(p.lngLat, p.step); }
    else if (step !== 60) { if (!live.moving) liveQuery(lngLat, 60); }  // the preview's exact map
    else if (live.origin) {
      detailRefresh();  // the open trip detail follows (41-detail.js)
      if (live.meta?.walks === "later" && live.origin === lngLat) liveWalks(path);
    }
  }
}
// The web version draws a click before the walks all the way that take more streets (worker.js answered): asked for now, and
// the map drawn again if they change a cell of it. The hover box and the finer map go without them until then
// (`walksOff`, fineWanted). A new click drops them.
async function liveWalks(path) {
  const meta = live.meta, here = () => live.meta === meta && !live.busy;
  try {
    const r = await apiFetch(path + "&walks=1");
    if (here() && r.status === 204) meta.walks = "in";
    else if (here() && r.ok) await liveShow(new Uint8Array(await r.arrayBuffer()), JSON.parse(r.headers.get("X-Meta")), live.origin, true);
    else meta.walks = "off";
  } catch (err) { meta.walks = "off"; }  // the streets didn't come: the map stays without
  if (live.meta === meta) fineSync();
}
const walksOff = () => ["later", "off"].includes(live.meta?.walks) ? "&walks=0" : "";
// A setting changed (network, step-free, departure, modes, colours needing line tags): the isochrone again, from the
// latest point asked for. Not live.origin, the point drawn: during a click's first computation it is still empty, so
// the change was lost and the old settings' result drawn under the new ones (a step-free box ticked meanwhile showed
// line 3); and while a new click computes it is the previous point, which replaced the new click.
function liveRequery(step) {
  if (live.asked) liveQuery(live.asked, step);
}
function gridAt(lngLat) {  // index of the 200 m cell under a point (load_grid order), null = outside
  if (!live.idx) return null;
  const [[w, n], [e], [, s]] = LIVE.corners, merc = lat => Math.log(Math.tan(Math.PI / 4 + lat * Math.PI / 360));
  const x = Math.floor((lngLat.lng - w) / (e - w) * LIVE.width);
  const y = Math.floor((merc(n) - merc(lngLat.lat)) / (merc(n) - merc(s)) * LIVE.height);
  if (x < 0 || y < 0 || x >= LIVE.width || y >= LIVE.height) return null;
  const k = live.idx[y * LIVE.width + x];
  return k < LIVE.n_cells ? k : null;
}
// Lines used to reach a cell (hover, isochrone tab): fetched after a short pause over it,
// cached per cell for the current click; /api/route gives the journey at the median minute.
const ROUTE_DELAY_MS = 150;
const QUERY_MODES = ["metro", "rer", "transilien", "tram", "bus"];  // bundle.MODES: unchecked ones leave the isochrone
// "Disable the lines" (#modes-off) unchecked: the modes unchecked are only hidden from the map, the isochrone keeps them
const offModes = () => document.getElementById("modes-off")?.checked === false ? []
  : QUERY_MODES.filter(m => !document.querySelector(`input[data-group="${m}"]`).checked);
function lineBadge(l) {
  const name = l.type === 1 ? `M${l.line}` : l.type === 2 && /^[A-E]$/.test(l.line) ? `RER ${l.line}`
    : l.type === 3 ? `Bus ${l.line}` : l.line;
  const c = l.color ? `#${l.color.replace("#", "")}` : "#777";
  const [r, g, b] = [1, 3, 5].map(i => parseInt(c.slice(i, i + 2), 16));
  return badge(name, c, 0.299 * r + 0.587 * g + 0.114 * b > 160 ? "#000" : "#fff");
}
function routeHtml(r) {
  if (!r) return '<span class="k">…</span>';
  if (r.minutes === null) return tr("not reachable");
  if (r.walk_only) return onWheels() ? tr("without transit all the way") : tr("walk all the way");
  if (!r.legs.length) return "";
  const named = r.legs.every(l => l.line !== undefined);
  if (r.egress_s !== undefined && r.legs.every(l => l.walk_s !== undefined)) return tripHtml(r, named);
  return named ? r.legs.map(lineBadge).join(" › ") : L`${r.legs.length} vehicle${r.legs.length > 1 ? "s" : ""}`;
}
// The trip leg by leg (query.rs breakdown, the user's design of 2026-12-23): a figure for each walk, a clock for each
// wait, the line for each ride, the minutes under each (rounded one by one, under 30 s left out), then a bar in
// proportion to the times. One line: the hover box widens to it (fitInfo).
const TRIP_WALK = `<svg width="12" height="18" viewBox="0 0 12 18" fill="none" stroke="#555" stroke-width="1.6" stroke-linecap="round"><circle cx="6.5" cy="2.6" r="1.8" fill="#555" stroke="none"/><path d="M6 5.5 L5.2 10.5 M5.2 10.5 L3 16.5 M5.2 10.5 L8.2 13.2 L8.8 16.5 M5.8 6.5 L3 9 M5.8 6.5 L8.8 8.8"/></svg>`;
// on a step-free network, a wheelchair instead (the user)
const TRIP_WHEELS = `<svg width="16" height="18" viewBox="0 0 16 18" fill="none" stroke="#555" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><circle cx="6" cy="2.4" r="1.8" fill="#555" stroke="none"/><path d="M6 5.8 L6.6 10.4 H11 L13 15.3 L14.8 14.7 M6.2 7.8 H10 M4.2 9.3 A4.2 4.2 0 1 0 10.8 13.9"/></svg>`;
const onWheels = () => !!live.meta?.scenario?.endsWith("-stepfree"), walkIcon = () => onWheels() ? TRIP_WHEELS : TRIP_WALK;
// a line's pictogram, drawn in the style of Paris' signage (not the operators' files): the metro a disc with its number,
// the RER and trains a rounded square with their letter, the tram and the bus a rounded bar with their name
function roundel(l) {
  const c = l.color ? `#${l.color.replace("#", "")}` : "#777";
  const [r, g, b] = [1, 3, 5].map(i => parseInt(c.slice(i, i + 2), 16));
  const ink = 0.299 * r + 0.587 * g + 0.114 * b > 160 ? "#000" : "#fff";
  const kind = l.type === 1 ? "metro" : l.type === 2 ? "rail" : l.type === 0 ? "tram" : "bus";
  return `<span class="rd ${kind}" style="background:${c};color:${ink}">${l.line}</span>`;
}
function tripHtml(r, named) {  // the user's design B: walks and rides, each ride's wait before it in grey (+n)
  const m = s => Math.round(s / 60), steps = [];
  const step = (ic, t, title) => steps.push(`<div class="step" title="${title}">${ic}<sub>${t}</sub></div>`);
  const walk = s => { if (m(s)) step(walkIcon(), m(s), onWheels() ? L`without transit, ${m(s)} min` : L`walk, ${m(s)} min`); };
  r.legs.forEach(l => {
    walk(l.walk_s);
    const w = m(l.wait_s);
    step(named ? roundel(l) : tr("ride"), m(l.ride_s) + (w ? `<span class="w">+${w}</span>` : ""),
         (named ? `${l.from} → ${l.to}` : "") + (w ? L`, wait ${w} min` : ""));
  });
  walk(r.egress_s);
  // the chevron drawn, not a character: a font's "›" sits off the middle of its own box
  const chev = '<span class="chev"><svg width="7" height="12" viewBox="0 0 7 12" aria-hidden="true"><path d="M1 1l5 5-5 5" ' +
    'fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg></span>';
  return `<div class="strip">${steps.join(chev)}</div>` +
    (r.legs.some(l => m(l.wait_s)) ? `<div class="k trip-note">${tr("+ : wait before boarding")}</div>` : "");
}
// A dead zone round the interface on the map (the user): a click within UI_MARGIN px of a control (the networks, the
// card, the view menu, Parameters, the zoom, the export, the credits, the hover box) starts no isochrone, so a button
// just missed, or a gap between two, doesn't route from under it.
const UI_MARGIN = 12;
function nearUi(pt) {
  const m = map.getContainer().getBoundingClientRect(), x = m.left + pt.x, y = m.top + pt.y;
  for (const el of document.querySelectorAll(".maplibregl-ctrl, #info")) {
    if (el.offsetParent === null) continue;  // hidden
    const r = el.getBoundingClientRect();
    if (r.width && x > r.left - UI_MARGIN && x < r.right + UI_MARGIN && y > r.top - UI_MARGIN && y < r.bottom + UI_MARGIN) return true;
  }
  return false;
}
// each chevron halfway between the two icons it separates (the user): a stage is as wide as its minutes, so the
// chevrons would sit between the stages' boxes, not between their icons
function centreChevrons(strip) {
  if (!strip) return;
  for (const c of strip.querySelectorAll(".chev")) {
    c.style.transform = "";
    const p = c.previousElementSibling?.firstElementChild, n = c.nextElementSibling?.firstElementChild;
    if (!p || !n) continue;
    const P = p.getBoundingClientRect(), N = n.getBoundingClientRect(), C = c.getBoundingClientRect();
    c.style.transform = `translateX(${((P.right + N.left) / 2 - (C.left + C.width / 2)).toFixed(1)}px)`;
  }
}
function fitInfo() {  // the hover box fitted to its trip (no empty space, the user), up to 720 px, not on phones
  const box = document.getElementById("info"), s = box && box.querySelector(".strip");
  if (!box) return;
  if (PHONE_MQ.matches) { centreChevrons(s); return; }
  // a trip, or a line's or station's name alone (no table): the box fitted to it, as even on every side
  const fit = s || !box.querySelector("table");
  box.style.width = fit ? "max-content" : "";
  box.style.maxWidth = s ? "720px" : fit ? "264px" : "";  // names wrap as before
  // a place's travel time (the isochrone): never narrower than 4:3, width to height (the user)
  if (stat.tab === "iso" && box.style.display !== "none" && (s || box.querySelector("td.tt"))) {
    const r = box.getBoundingClientRect();
    if (r.width * 3 < r.height * 4) box.style.width = `${Math.ceil(r.height * 4 / 3)}px`;
  }
  centreChevrons(s);  // once the box has its width
}
function routeRow(k) {
  if (!live.origin || !live.meta) return "";
  const off = walksOff(), key = `${live.meta.scenario}|${live.meta.ref}|${live.origin.lat}|${live.origin.lng}|${live.meta.departure}|${(live.meta.off || []).join(",")}|${live.meta.timed ? 1 : 0}|${live.meta.real ? 1 : 0}|${off}`;
  if (live.routeKey !== key) { live.routeKey = key; live.routes = new Map(); }
  if (!live.routes.has(k)) {
    clearTimeout(live.routeTimer);
    live.routeTimer = setTimeout(async () => {
      const routes = live.routes;  // this map's: an answer that comes after another is drawn isn't its
      if (routes.has(k)) return;
      const dep = document.getElementById("live-dep").value;
      try {
        const r = await apiFetch(`/api/route?lat=${live.origin.lat.toFixed(6)}&lon=${live.origin.lng.toFixed(6)}&dep=${dep}` +
                              `&scenario=${encodeURIComponent(live.clamped && live.clamped[k] ? live.meta.ref : live.meta.scenario)}&cell=${k}&off=${(live.meta.off || []).join(",")}` +
                              (live.meta.timed ? "&timed=1" : "") + (live.meta.real ? "&real=1" : "") +
                              (live.meta.timed && live.meta.ref && !(live.clamped && live.clamped[k]) ? `&ref=${encodeURIComponent(live.meta.ref)}` : "") + off);
        if (!r.ok) throw new Error(`server: ${r.status}`);
        routes.set(k, await r.json());
      } catch (err) { routes.set(k, { minutes: null, legs: [], error: err.message }); }
      if (live.routes !== routes) return;
      const el = document.getElementById("route-row");
      if (el && +el.dataset.cell === k) { el.innerHTML = routeHtml(live.routes.get(k)); fitInfo(); infoHtml = null; }  // (95-hover.js)
      if (DEBUG) debugPost("hover", JSON.stringify({ ...debugState(), origin: { lat: +live.origin.lat.toFixed(6),
        lon: +live.origin.lng.toFixed(6) }, cell: k, minutes: live.tt[k], base: live.base ? live.base[k] : null,
        route: live.routes.get(k), card: document.getElementById("info").innerText }));
    }, ROUTE_DELAY_MS);
  }
  // the time shown may be a finer point's (liveTimeText), the route is the 200 m cell's (no longer said: the user)
  return `<tr><td colspan="3"><div id="route-row" data-cell="${k}">${routeHtml(live.routes.get(k))}</div></td></tr>`;
}
function fineAt(lngLat) {  // the finer map's minutes (and line tag) at a point, or null outside it
  const f = live.fine;
  if (!f || !f.shown || !lngLat || typeof fineDraw !== "function") return null;
  const [u, v] = latticeAt(lngLat.lng, lngLat.lat), [tx, ty] = tileOf(u, v);
  const e = f.src.get(`${tx}.${ty}`);  // the tile as drawn: at the view's step, or another's while it comes
  if (!e) return null;  // a tile not routed: the 200 m map there
  const per = e.size / FINE_TILE, gi = Math.floor((u + 0.5) * per) - tx * e.size, gj = Math.floor((v + 0.5) * per) - ty * e.size;
  const i = gj * e.size + gi;
  return e.mins[i] < 255 ? { m: e.mins[i], r: e.ref ? e.ref[i] : null, tag: e.tags ? e.tags[i] : null, step: e.step } : null;
}
// The hover box's row when the map shows straight-line speed: the speed on the network shown, the compared one's and
// the gain, then the travel time (the shown network's only) and the distance. m, b: minutes (b: null, no comparison).
function liveSpeedText(m, b) {
  if (!live.hoverLngLat) return "";
  if (!(m < 255)) return L`over ${LIVE.max_minutes} minutes`;
  const [u, v] = latticeAt(live.hoverLngLat.lng, live.hoverLngLat.lat), km = kmFromOrigin(u, v);
  const s = Math.round(speedOf(km, m)), sb = b !== null && b < 255 ? Math.round(speedOf(km, b)) : null;
  const cmp = b === null || slowerThanToday(m, b) ? ""
    : sb === null ? L` <span class="k">(${nameOf(live.meta?.ref)}: over ${LIVE.max_minutes} min)</span>`
    : L` <span class="k">(${nameOf(live.meta?.ref)}: ${sb} km/h, ${s >= sb ? "+" : "−"}${Math.abs(s - sb)} km/h)</span>`;
  return L`<b>${s} km/h</b>${cmp}<br><span class="k">${m} min, ${dec(km.toFixed(1))} km as the crow flies</span>`;
}
// The compared network's time in the hover box: not said where the shown network is slower than today's (gainClass)
const slowerThanToday = (v, b) => v > b && !!live.meta?.ref && live.meta.ref === gainRef();
function liveTimeText(k) {  // "20 minutes (walker: 35 minutes)" for a grid cell: vs the compared network
  if (speedMode()) {  // the speeds instead (the finer point's when zoomed in, as the map draws it)
    const fp = fineAt(live.hoverLngLat);
    live.hoverFine = !!fp;
    const m = fp ? fp.m : live.tt[k], b = !live.base ? null : fp && fp.r !== null ? fp.r : live.base[k];
    return liveSpeedText(m, b);
  }
  const t = v => v < 255 ? minutesText(v) : L`over ${LIVE.max_minutes} minutes`;
  const fp = fineAt(live.hoverLngLat);  // zoomed in: the finer point under the pointer (the map draws it)
  live.hoverFine = !!fp;
  if (fp) {
    const own = t(fp.m) + (fp.tag !== null ? ` <span class="k">(${tagText(fp.tag)})</span>` : "");  // (no "N m point": the user)
    if (!live.base) return own;
    if (fp.r === null)  // the other network's finer map isn't in (line colours): no difference across resolutions
      return L`${own} <span class="k">(${nameOf(live.meta?.ref)}: ${t(live.base[k])}${""})</span>`;
    if (slowerThanToday(fp.m, fp.r)) return own;
    const d = fp.r < 255 && fp.r !== fp.m ? L`, ${Math.abs(fp.r - fp.m)} min ${fp.r > fp.m ? "faster" : "slower"}` : "";
    return L`${own} <span class="k">(${nameOf(live.meta?.ref)}: ${t(fp.r)}${d})</span>`;
  }
  const v = live.tt[k], across = live.filled && live.filled[k]
    ? L` <span class="k">(outside the network: the last stretch on foot at ${fill.meta.kmh} km/h)</span>` : "";
  const via = live.tags && v < 255 ? ` <span class="k">(${tagText(live.tags[k])})</span>` : "";
  if (!live.base) return t(v) + via + across;
  const b = live.base[k];
  if (slowerThanToday(v, b)) return t(v) + via + across;
  const d = v < 255 && b < 255 && v !== b ? L`, ${Math.abs(b - v)} min ${b > v ? "faster" : "slower"}` : "";
  return L`${t(v)}${via} <span class="k">(${nameOf(live.meta?.ref)}: ${t(b)}${d})</span>`;
}
async function initLive() {
  document.getElementById("live-section").style.display = "";
  const sel = document.getElementById("live-dep");
  // 05:00 to 23:30, then the night after (00:00 to 04:30)
  for (let i = 0; i < 48; i++) {
    const h = (5 + Math.floor(i / 2)) % 24, m = i % 2 ? "30" : "00";
    const v = `${String(h).padStart(2, "0")}:${m}`;
    sel.add(new Option(h < 5 ? `${v} ${tr("(night)")}` : v, v, false, v === "08:00"));
  }
  sel.addEventListener("change", () => liveRequery());
  {  // timed departures: two checkboxes, one of them always ticked
    document.getElementById("live-timed-row").style.display = "";
    // two checkboxes, one of them always ticked: ticking one unticks the other
    const [rnd, tmd] = ["live-untimed", "live-timed"].map(id => document.getElementById(id));
    for (const [a, b] of [[rnd, tmd], [tmd, rnd]])
      a.addEventListener("change", () => { b.checked = !a.checked; delaysNote(); liveRequery(); });
    delaysNote();
  }
  document.getElementById("live-color").addEventListener("change", () => {  // tags are fetched only when shown
    if (lineMode() && live.asked && (live.busy || !live.tags)) liveRequery(60); else liveDraw();
  });
  document.getElementById("live-cut").addEventListener("input", e => { live.cut = +e.target.value; liveLegend(); liveDraw(); dashRender(); });
  live.cut = +document.getElementById("live-cut").value || live.cut;  // the thumb and the label agree from the start
  document.getElementById("live-new").addEventListener("change", e => {  // the "newly within" toggle
    if (e.target.id === "show-new") { live.showNew = e.target.checked; live.glut = null; liveDraw(); }
  });
  document.getElementById("live-mode").addEventListener("change", () => {  // another comparison: refetch
    if (live.asked && (live.busy || (live.meta?.ref || null) !== liveRef())) liveRequery(); else liveDraw();
  });
  liveLegend();
  initAddress();

  live.canvas = document.createElement("canvas");
  // 2x1 until the squares show (rasterUpload sizes it), not 1x1: MapLibre gives a square power-of-two texture a mipmap
  // filter, which it keeps once the canvas grows, and the squares were drawn black
  live.canvas.width = 2; live.canvas.height = 1;
  live.ctx = live.canvas.getContext("2d");
  map.addSource("live-tt", { type: "canvas", canvas: live.canvas, coordinates: LIVE.corners, animate: false });
  map.addLayer({ id: "live-tt", type: "raster", source: "live-tt",
    paint: { "raster-opacity": zoomOpacity(0.85), "raster-resampling": "nearest", "raster-fade-duration": 0,
             "raster-saturation": 0, "raster-saturation-transition": { duration: 0 } } }, "communes");
  map.addSource("live-origin", { type: "geojson", data: { type: "FeatureCollection", features: [] }, ...GEO_LOW });
  map.addLayer({ id: "live-origin", type: "circle", source: "live-origin",
    paint: { "circle-radius": 6, "circle-color": "#111", "circle-stroke-color": "#fff", "circle-stroke-width": 2.5 } });

  stat.canvas = document.createElement("canvas");
  stat.canvas.width = 2; stat.canvas.height = 1;  // the same
  stat.ctx = stat.canvas.getContext("2d");
  map.addSource("stat", { type: "canvas", canvas: stat.canvas, coordinates: LIVE.corners, animate: false });
  map.addLayer({ id: "stat", type: "raster", source: "stat", layout: { visibility: "none" },
    paint: { "raster-opacity": zoomOpacity(0.88), "raster-resampling": "nearest", "raster-fade-duration": 0 } }, "communes");
  initTabs();
  initSmooth();
  map.on("moveend", () => { if (typeof fineSync === "function") fineSync(); });
  map.on("moveend", liveLinesInView);
  map.on("move", () => { if (typeof fineMoved === "function") fineMoved(); });  // tiles asked for during the move
  document.getElementById("fine-detail")?.addEventListener("change", () => { if (typeof fineSync === "function") fineSync(); });

  const t = performance.now();
  live.idx = new Uint32Array(await (await apiFetch("/api/index")).arrayBuffer());
  loadFill();  // cells outside the network (reach tabs) and the lattice (isochrone fill): not awaited
  live.hintHtml = "";  // no standing help: the line says only what differs (another network, a state, an error)
  document.getElementById("live-hint").innerHTML = live.hintHtml;
  if (LIVE.static) {  // the engine runs in this page: fetch the current network now
    fetch("version.json").then(r => r.json()).then(v => console.log("web version", v)).catch(() => {});
    apiFetch("/api/warm?scenario=current").then(async r => {
      const hint = document.getElementById("live-hint");
      if (!r.ok) { hint.textContent = L`Could not load the network: ${await r.text()}`; return; }
      if (!live.origin && scenario() === "current") hint.innerHTML = live.hintHtml;
    });
  }
  console.log(`pixel index: ${LIVE.width}×${LIVE.height} in ${Math.round(performance.now() - t)} ms`);
  openLink().catch(err => console.warn("link:", err));  // a link's isochrone (98-link.js)
  map.on("click", e => {
    if (nearUi(e.point)) return;  // on or beside a control: a missed button, not a place (the user)
    if (PHONE_MQ.matches && live.origin) { mobileCard(e); return; }  // a phone: the place's card first (97-mobile.js)
    if (stat.tab !== "iso") { if (PHONE_MQ.matches) mobileCard(e); return; }
    const hb = [[e.point.x - 6, e.point.y - 6], [e.point.x + 6, e.point.y + 6]];
    if (map.queryRenderedFeatures(hb, { layers: ["live-origin"] }).length) return;  // a press on the origin: dragging it
    const mk = map.queryRenderedFeatures(hb, { layers: visibleLayers(MARKER_LAYERS) })[0];
    if (mk) { const [lng, lat] = mk.geometry.coordinates; liveQuery({ lng, lat }, previewStep()); }
    else liveQuery(e.lngLat, previewStep());
  });
  // Drag the origin: press on its dot and move it, the isochrone follows (previews while it moves where an
  // exact isochrone takes over 300 ms, the exact map once it rests or is dropped). Mouse and one finger.
  const point = ll => ({ type: "Feature", geometry: { type: "Point", coordinates: [ll.lng, ll.lat] } });
  function startDrag(e) {
    if (stat.tab !== "iso" || !live.origin) return;
    e.preventDefault();  // the map doesn't pan
    live.dragging = true;
    map.getCanvas().style.cursor = "grabbing";
    info.style.display = "none";
    let last = null, still = null, preview = false;
    const move = ev => {
      last = ev.lngLat;
      map.getSource("live-origin").setData(point(last));
      const step = live.exactMs > 300 ? PREVIEW_STEP : 60;
      preview = live.moving = step !== 60;
      liveQuery(last, step);
      clearTimeout(still);
      if (preview) still = setTimeout(() => { live.moving = preview = false; liveQuery(last, 60); }, 400);
    };
    const end = () => {
      map.off("mousemove", move); map.off("touchmove", move);
      clearTimeout(still);
      live.dragging = live.moving = false;
      map.getCanvas().style.cursor = "";
      if (last && preview) liveQuery(last, 60);  // dropped during a preview: the exact map
      else { fineSync(); if (last && !live.busy) detailRefresh(); }  // the finer map and the trip detail, held back while dragging
    };
    map.on("mousemove", move); map.on("touchmove", move);
    map.once("mouseup", end); map.once("touchend", end);
  }
  map.on("mousedown", "live-origin", startDrag);
  map.on("touchstart", "live-origin", e => { if (e.points.length === 1) startDrag(e); });
  i18nRestore();  // after a change of language: the view, the settings and the click as they were (00-i18n.js)
  if (LIVE.static) {  // the pointer resting over the map: the worker fetches the streets around it before the click
    let rest = null;
    map.on("mousemove", e => {
      clearTimeout(rest);
      rest = setTimeout(() => {
        if (stat.tab !== "iso") return;
        for (const sc of new Set([scenario(), live.meta?.baseline ? liveRef() : null].filter(Boolean)))
          workerCall("prefetch", { scenario: sc, lat: e.lngLat.lat, lon: e.lngLat.lng }).catch(() => {});
      }, 120);
    });
  }
}

