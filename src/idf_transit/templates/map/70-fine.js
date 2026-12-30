// ---------- finer isochrones when zoomed in (the live server's /api/fine: fine.py, ticket #25) ----------
// Off unless "Map detail" asks for it (FINE_DETAIL): on the web version, a view of Paris at 100 m kept a core busy
// for 5 to 10 s after each click or zoom, against 0.3 s for the click's own map (M4 Pro, 2026-12-30).
// From FINE_ZOOM on, the view's 2 km tiles of a finer lattice (100 m, down to 10 m: FINE_STEPS) are routed for
// the click (egress tables built on demand by the server, the same times as R5's for the grid's points) and drawn
// over the 200 m map, which leaves them a hole. Only tiles with a 200 m cell within the cut-off (or a little more)
// are asked for; the others, and points the search leaves unreached, take their 200 m cell's colour. Time, line
// colours and comparisons (the compared network's minutes for the same points come with them, except with line
// colours, whose 200 m map has this network's only).
// The web version routes them in the page's worker (wasm.rs fine_minutes: the same minutes, no egress tables, one
// thread), from FINE_STATIC_ZOOM on, without line colours. Timed departures: the timed rider's, as the 200 m map's
// (ticket #60: the plan to each point, the ridden time; a comparison keeps the compared network's trip counts).
//
// Tiles are kept per map (click, departure, network, modes, colouring: `base`) and lattice step, so a pan or a
// zoom back only routes the tiles it lacks, and a tile not yet routed at the view's step shows another step's
// (the nearest finer, else the nearest coarser). Requests go during a move or zoom, not after it (FINE_MOVE_MS),
// one at a time, the view's own tiles first (nearest the view's centre); when the view has them all, the worker or
// server goes on ahead (fineAhead): the tiles round the view, the view's middle at the next finer step, and the
// click's surroundings at 50 m, while the cache has room, as far as "Map detail" asks (FINE_DETAIL).
// In the web version a request for the view drops one going ahead.
const FINE_ZOOM = 10, FINE_TILE = 10, FINE_DELAY_MS = 120, FINE_MOVE_MS = 250, FINE_MARGIN_MIN = 3;
const FINE_STATIC_ZOOM = 13;
// the view's tiles routed at most (nearest its centre): the web worker routes a central Paris tile in a second or two
if (LIVE && LIVE.static && LOW_MEMORY && document.getElementById("detail-row")) document.getElementById("detail-row").style.display = "none";  // no finer map there (fineWanted)
const fineMaxTiles = () => LIVE.static ? (MOBILE ? 12 : 48) : 400;  // a phone: a few tiles
// the lattice step by zoom: about 2 to 4 screen pixels a point (fine.STEPS_M)
const FINE_STEPS = [[15, 10], [13, 25], [11, 50], [FINE_ZOOM, 100]];
// points per request: the server routes hundreds of tiles a second once its tables are built (8 threads), but
// builds a central tile's in about a second; the web worker one thread, a central tile in a second or two at 25 m,
// so small batches: a few tiles routed together are faster than one by one, but the worker's slices grow with the
// points (half a second for six 10 m tiles). Ahead of the view, smaller ones on the server too: a request for the
// view waits for them there. At least a tile.
const fineBatch = (ahead, step) => Math.max(1, Math.floor((LIVE.static ? (ahead ? 48e3 : 32e3) : (ahead ? 26e3 : 4e6)) / (2000 / step) ** 2));
// ahead of the view: the click's nearest tiles at FINE_AHEAD_STEP (fineAheadTiles); the view's middle at the next
// finer step (FINE_AHEAD_FINER tiles); and nothing ahead once the cache holds FINE_AHEAD_SHARE of FINE_CACHE_BYTES
const FINE_AHEAD_STEP = 50, FINE_AHEAD_FINER = 4, FINE_CACHE_BYTES = 96e6, FINE_AHEAD_SHARE = 0.75;
const fineAheadTiles = () => LIVE.static ? 48 : 96;
// one request in flight at a time (`busy`): the server answers them in turn, so requests for views already left
// would queue up for seconds; the latest wants are asked once the answer is in
const fineState = { seq: 0, timer: null, busy: null, base: null, cache: new Map(), bytes: 0, near: null, moved: 0 };
function latticeAt(lng, lat) {  // 200 m lattice coordinates of a point (cell centres at integers), as the shader
  const L = LIVE.lattice, x = (lng + 180) / 360, sn = Math.sin(lat * Math.PI / 180);
  const y = 0.5 - Math.log((1 + sn) / (1 - sn)) / (4 * Math.PI);
  const nx = (x - L.center[0]) / L.half[0], ny = (y - L.center[1]) / L.half[1];
  let u = 0, v = 0;
  L.terms.forEach(([i, j], t) => { const m = nx ** i * ny ** j; u += L.cu[t] * m; v += L.cv[t] * m; });
  return [u, v];
}
// "Map detail" (#fine-detail): the finest lattice step, and what is routed ahead of the view (0: nothing; 1: the
// tiles round it; 2: also its middle at the next finer step and the click's surroundings at 50 m). Standard (0, not
// in the list) has no finer map: the 200 m cells at every zoom. Detailed keeps to 100 m and the view: the finer steps
// cost far more (a 10 m tile of central Paris: seconds on one thread)
const FINE_DETAIL = { 1: { finest: 100, ahead: 0 }, 2: { finest: 25, ahead: 1 }, 3: { finest: 10, ahead: 2 } };
const fineDetail = () => FINE_DETAIL[document.getElementById("fine-detail")?.value] || null;
const fineStep = () => { const f = fineDetail().finest; return FINE_STEPS.find(([z, s]) => s >= f && map.getZoom() >= z)[1]; };
const fineFiner = step => {
  const k = FINE_STEPS.findIndex(([, s]) => s === step);
  return k > 0 && FINE_STEPS[k - 1][1] >= fineDetail().finest ? FINE_STEPS[k - 1][1] : null;
};
const tileOf = (u, v) => [Math.floor((u + 0.5) / FINE_TILE), Math.floor((v + 0.5) / FINE_TILE)];
const fineKey = (step, t) => `${step}|${t}`;
const entryBytes = e => e.size * e.size * (1 + (e.ref ? 1 : 0) + (e.tags ? 2 : 0));
function fineWithin() {  // (tx, ty) -> a 200 m cell of the tile within the cut-off, on this network or the compared
  const LW = fill.W, LH = fill.H, lat = fill.lattice, tt = live.tt, lim = live.cut + FINE_MARGIN_MIN, bt = live.base;
  return (tx, ty) => {  // one (gone from the cut-off: drawn on comparison maps); every tile without the lattice
    if (!lat || !tt) return true;
    for (let j = 0; j < FINE_TILE; j++) for (let i = 0; i < FINE_TILE; i++) {
      const u = tx * FINE_TILE + i, v = ty * FINE_TILE + j;
      if (u < 0 || v < 0 || u >= LW || v >= LH) continue;
      const k = lat[v * LW + u];
      if (k >= 0 && (tt[k] < lim || (bt && bt[k] < lim))) return true;
    }
    return false;
  };
}
function fineView() {  // the view's tiles to route (within the cut-off, nearest the view's centre first), its box
  if (map.getZoom() < (LIVE.static ? FINE_STATIC_ZOOM : FINE_ZOOM)) return null;
  const b = map.getBounds();
  const c = [[b.getWest(), b.getNorth()], [b.getEast(), b.getNorth()], [b.getEast(), b.getSouth()], [b.getWest(), b.getSouth()]]
    .map(([x, y]) => latticeAt(x, y));
  const us = c.map(p => p[0]), vs = c.map(p => p[1]);
  const [tx0, ty0] = tileOf(Math.min(...us), Math.min(...vs)), [tx1, ty1] = tileOf(Math.max(...us), Math.max(...vs));
  const ctr = map.getCenter(), [cu, cv] = latticeAt(ctr.lng, ctr.lat), within = fineWithin(), list = [];
  for (let ty = ty0; ty <= ty1; ty++) for (let tx = tx0; tx <= tx1; tx++)
    if (within(tx, ty)) list.push([tx, ty, ((tx + 0.5) * FINE_TILE - cu) ** 2 + ((ty + 0.5) * FINE_TILE - cv) ** 2]);
  list.sort((a, b) => a[2] - b[2]);
  const tiles = list.slice(0, fineMaxTiles()).map(([tx, ty]) => `${tx}.${ty}`);
  return { tiles, box: { tx0, tx1, ty0, ty1 }, step: fineStep(), centre: [cu, cv], within };
}
function fineWanted() {  // the map the finer tiles are for (its base) and the view's tiles (null below the zoom), or null
  const lay = smooth.layers.fine;
  if (!fineDetail()) return null;  // Standard: the 200 m map
  if (!lay || !lay.gl || !smoothOn() || stat.tab !== "iso" || !live.origin || !live.meta || live.dragging) return null;
  if (LIVE.static && lineMode()) return null;  // the web version's finer map has no line tags
  if (LIVE.static && LOW_MEMORY) return null;  // a phone or a small device: none (20-map.js)
  if (live.meta.walks === "later") return null;  // once the 200 m map has its walks all the way (40-live.js liveWalks)
  const tags = lineMode(), dep = document.getElementById("live-dep").value;
  const ref = live.base && live.meta.ref && !tags ? live.meta.ref : null;  // a comparison: both networks' minutes
  // base: the map asked for (click, departure, network, modes, colouring); the step is only its resolution
  const base = `lat=${live.origin.lat.toFixed(6)}&lon=${live.origin.lng.toFixed(6)}&dep=${dep}` +
    `&scenario=${encodeURIComponent(live.meta.scenario)}&off=${(live.meta.off || []).join(",")}&tags=${tags ? 1 : 0}` +
    (live.meta.timed ? "&timed=1" : "") + (live.meta.real ? "&real=1" : "") +
    (ref ? `&ref=${encodeURIComponent(ref)}` : "") + walksOff();
  return { base, tags, view: fineView() };
}
function fineEntry(t, step) {  // tile t's minutes at this step, else the nearest finer step's, else the nearest coarser
  const steps = FINE_STEPS.map(([, s]) => s);  // (coarsest last)
  const order = [step, ...steps.filter(s => s < step).reverse(), ...steps.filter(s => s > step)];
  for (const s of order) { const e = fineState.cache.get(fineKey(s, t)); if (e) return e; }
  return null;
}
function fineReset(base) {  // another map (or none): no tiles yet; an answer in flight is for the old one
  fineState.base = base; fineState.cache = new Map(); fineState.bytes = 0; fineState.near = null; fineState.seq++;
}
function fineNear() {  // the click's tiles within the cut-off, nearest first (once per map)
  if (fineState.near) return fineState.near;
  const LW = fill.W, LH = fill.H, lat = fill.lattice, tt = live.tt, bt = live.base, lim = live.cut + FINE_MARGIN_MIN;
  if (!lat || !tt) return [];
  const [ou, ov] = latticeAt(live.origin.lng, live.origin.lat), seen = new Set(), list = [];
  for (let v = 0; v < LH; v++) for (let u = 0; u < LW; u++) {
    const k = lat[v * LW + u];
    if (k < 0 || !(tt[k] < lim || (bt && bt[k] < lim))) continue;
    const [tx, ty] = tileOf(u, v), t = `${tx}.${ty}`;
    if (seen.has(t)) continue;
    seen.add(t);
    list.push([t, ((tx + 0.5) * FINE_TILE - ou) ** 2 + ((ty + 0.5) * FINE_TILE - ov) ** 2]);
  }
  list.sort((a, b) => a[1] - b[1]);
  return (fineState.near = list.slice(0, fineAheadTiles()).map(x => x[0]));
}
function* fineAhead(v) {  // [step, tiles] to route ahead of the view, in order (see the top and FINE_DETAIL)
  const level = fineDetail().ahead;
  if (!level) return;
  if (v) {
    const { tx0, tx1, ty0, ty1 } = v.box, [cu, cv] = v.centre, ring = [];
    for (let ty = ty0 - 1; ty <= ty1 + 1; ty++) for (let tx = tx0 - 1; tx <= tx1 + 1; tx++)
      if ((tx < tx0 || tx > tx1 || ty < ty0 || ty > ty1) && v.within(tx, ty))
        ring.push([`${tx}.${ty}`, ((tx + 0.5) * FINE_TILE - cu) ** 2 + ((ty + 0.5) * FINE_TILE - cv) ** 2]);
    ring.sort((a, b) => a[1] - b[1]);
    yield [v.step, ring.slice(0, fineMaxTiles()).map(x => x[0])];
    if (level < 2) return;
    const finer = fineFiner(v.step);
    if (finer) yield [finer, v.tiles.slice(0, FINE_AHEAD_FINER)];
  }
  if (level >= 2) yield [FINE_AHEAD_STEP, fineNear()];
}
function fineJob(w) {  // the next request: the view's tiles it lacks, else tiles ahead of it; or null
  const lacks = (step, tiles, ahead) => {
    const miss = tiles.filter(t => !fineState.cache.has(fineKey(step, t)));
    return miss.length ? { step, tiles: miss.slice(0, fineBatch(ahead, step)), ahead } : null;
  };
  const job = w.view && w.view.tiles.length ? lacks(w.view.step, w.view.tiles, false) : null;
  if (job || fineState.bytes > FINE_AHEAD_SHARE * FINE_CACHE_BYTES) return job;
  for (const [step, tiles] of fineAhead(w.view)) {
    const j = lacks(step, tiles, true);
    if (j) return j;
  }
  return null;
}
function fineSync() {  // after a draw, a move or an answer: show the tiles held for the view, and ask for more
  const w = fineWanted();
  if (!w) {
    if (!live.origin || live.dragging) fineReset(null);
    fineClear(); return;
  }
  if (w.base !== fineState.base) fineReset(w.base);
  fineDraw(w);
  fineSchedule();
}
function fineMoved() {  // during a move or zoom (throttled): the tiles held, and a request for the view as it is now
  const now = performance.now();
  if (now - fineState.moved < FINE_MOVE_MS) return;
  fineState.moved = now;
  fineSync();
}
function fineSchedule() {  // a request soon, unless one is in flight (asked again when it's in) or about to go
  const b = fineState.busy;
  if (fineState.timer || (b && !(LIVE.static && b.ahead))) return;
  fineState.timer = setTimeout(() => {
    fineState.timer = null;
    const w = fineWanted();
    if (!w || w.base !== fineState.base) return;
    const job = fineJob(w), cur = fineState.busy;
    if (!job || (cur && (job.ahead || !LIVE.static || !cur.ahead))) return;  // the web version: the view's drop those ahead
    fineQuery(w, job);
  }, FINE_DELAY_MS);
}
async function fineQuery(w, job) {
  const seq = ++fineState.seq, base = w.base, req = { seq, ahead: job.ahead };
  fineState.busy = req;
  let failed = false;  // then no follow-up request (a server error would repeat)
  try {
    const resp = await apiFetch(`/api/fine?${base}&step=${job.step}&tiles=${job.tiles.join(",")}`);
    if (resp.status === 409 || base !== fineState.base) return;  // dropped by the web version's worker, or another map
    if (!resp.ok) { failed = true; return; }
    const buf = new Uint8Array(await resp.arrayBuffer()), meta = JSON.parse(resp.headers.get("X-Meta"));
    if (base !== fineState.base) return;
    const S = meta.size, n = S * S, all = job.tiles.length * n, nb = meta.ref ? 2 * all : all;  // own minutes, the compared network's, tags
    const tags = w.tags ? new Uint16Array(buf.slice(nb, nb + 2 * all).buffer) : null;
    job.tiles.forEach((t, k) => {
      const e = { step: meta.step_m, size: S, mins: buf.slice(k * n, (k + 1) * n),
                  ref: meta.ref ? buf.slice(all + k * n, all + (k + 1) * n) : null, tags: tags ? tags.slice(k * n, (k + 1) * n) : null };
      if (e.ref) clampTimed(e.mins, e.ref, { timed: live.meta.timed, ref: meta.ref }, null, null);  // as the 200 m map (40-live.js)
      const old = fineState.cache.get(fineKey(e.step, t));
      if (old) fineState.bytes -= entryBytes(old);
      fineState.cache.set(fineKey(e.step, t), e);
      fineState.bytes += entryBytes(e);
    });
    fineEvict(w);
    if (w.tags) for (const l of meta.lines || []) if (!live.lineById.has(l.id)) live.lineById.set(l.id, l);
  } catch (err) { failed = true; }
  finally {
    if (fineState.busy === req) {  // (else a newer request replaced it: the web version's, for the view)
      fineState.busy = null;
      if (!failed) fineSync();
      else { const w2 = fineWanted(); if (w2 && w2.base === fineState.base) fineDraw(w2); }
    }
  }
}
function fineEvict(w) {  // past FINE_CACHE_BYTES: the oldest tiles, but not the view's at its step
  if (fineState.bytes <= FINE_CACHE_BYTES) return;
  const keep = new Set(w.view ? w.view.tiles.map(t => fineKey(w.view.step, t)) : []);
  for (const [k, e] of fineState.cache) {
    if (fineState.bytes <= FINE_CACHE_BYTES) break;
    if (keep.has(k)) continue;
    fineState.cache.delete(k);
    fineState.bytes -= entryBytes(e);
  }
}
function fineClear() {
  if (live.fine) live.fine.shown = false;
  if (smooth.layers["live-tt"]) smooth.layers["live-tt"].hole = [1, 1, 0, 0];
  map.triggerRepaint();
}
function fineDraw(w) {  // the view's tiles held (at its step, or another's), with the 200 m map's cut-off and colours
  w = w || fineWanted();
  const lay = smooth.layers.fine, coarse = smooth.layers["live-tt"];
  if (!w || !w.view || w.base !== fineState.base || !lay || !lay.gl || !coarse || !coarse.rgba) { fineClear(); return; }
  const v = w.view, S = 2000 / v.step, src = new Map();
  let tx0 = Infinity, tx1 = -Infinity, ty0 = Infinity, ty1 = -Infinity;
  for (let ty = v.box.ty0; ty <= v.box.ty1; ty++) for (let tx = v.box.tx0; tx <= v.box.tx1; tx++) {
    const e = fineEntry(`${tx}.${ty}`, v.step);
    if (!e) continue;
    src.set(`${tx}.${ty}`, e);
    tx0 = Math.min(tx0, tx); tx1 = Math.max(tx1, tx); ty0 = Math.min(ty0, ty); ty1 = Math.max(ty1, ty);
  }
  if (!src.size) { fineClear(); return; }
  const W = (tx1 - tx0 + 1) * S, H = (ty1 - ty0 + 1) * S;
  const px = new Uint32Array(W * H), flags = new Uint8Array(W * H);
  const crgba = new Uint32Array(coarse.rgba.buffer, coarse.rgba.byteOffset, coarse.rgba.byteLength >> 2), cflags = coarse.flags;
  const LW = LIVE.lattice.width, lut = live.lut, cut = live.cut, lines = lineMode(), per = S / FINE_TILE;
  const gain = gainMode(), glut = gain ? liveGainLut() : null, lost = liveMode() === "lost";
  // straight-line speed: each point's own distance from the click (lattice units, cell centres at integers)
  const speed = !lines && !gain && speedMode(), speedRGBA = speed ? SPEED_KEYS.map(k => rgba(k.color, 210)) : null;
  const colours = new Map();
  for (let ty = ty0; ty <= ty1; ty++) for (let tx = tx0; tx <= tx1; tx++) {
    const e = src.get(`${tx}.${ty}`), es = e ? e.size : 0;  // none: a tile not routed, the 200 m map
    const g = gain && !!e && !!e.ref, tl = lines && !!e && !!e.tags;
    for (let row = 0; row < S; row++) for (let col = 0; col < S; col++) {
      // the tile's point at the view's step, or the one of another step's lattice holding its centre
      const i = !e ? -1 : es === S ? row * S + col : Math.floor((row + 0.5) * es / S) * es + Math.floor((col + 0.5) * es / S);
      const m = e ? e.mins[i] : 255, b = g ? e.ref[i] : 255;
      const q = ((ty - ty0) * S + row) * W + (tx - tx0) * S + col;
      if (g && (m < 255 || b < 255)) px[q] = glut[gainClass(m, b, cut, lost)];
      else if (m === 255) {  // not reached by the search: the 200 m cell's colour
        const cq = Math.floor((ty * S + row) / per) * LW + Math.floor((tx * S + col) / per);
        px[q] = crgba[cq]; flags[q] = cflags ? cflags[cq] : 0;
      } else if (m < cut) {
        if (tl) {
          const t = e.tags[i];
          if (!colours.has(t)) colours.set(t, tagRGBA(t));
          px[q] = colours.get(t);
          flags[q] = t > 1 && (t & 1) ? 255 : 0;
        } else if (speed) {
          const s = speedOf(kmFromOrigin(tx * FINE_TILE - 0.5 + (col + 0.5) / per, ty * FINE_TILE - 0.5 + (row + 0.5) / per), m);
          if (s !== null) px[q] = speedRGBA[speedClass(s)];
        } else px[q] = lut[m];
      }
    }
  }
  lay.upload(new Uint8Array(px.buffer), flags, W, H);
  lay.scale = per; lay.origin = [tx0 * S, ty0 * S]; lay.clamp = 1;
  const rect = [tx0 * FINE_TILE - 0.5, ty0 * FINE_TILE - 0.5, (tx1 + 1) * FINE_TILE - 0.5, (ty1 + 1) * FINE_TILE - 0.5];
  lay.rect = rect; coarse.hole = rect;
  live.fine = { shown: true, src };
  map.triggerRepaint();
  if (typeof hoverRefresh === "function") hoverRefresh();  // the point under a still pointer now has a finer time
}
