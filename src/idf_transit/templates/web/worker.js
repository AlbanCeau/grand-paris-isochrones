// The static site's isochrone server, in a Web Worker: answers what the live
// server's /api/tt, /api/fine, /api/route and /api/warm answer (idf_transit/live.py), with
// the engine in WebAssembly. Messages: {id, op, args} -> {id, result} | {id, error}.
// The engine's version (the page's LIVE.engine, static_site._page): engine.js and the wasm are asked for with it, so
// that a cached copy of one never runs with another's (each reads the others' layouts); cached for good (HEADERS)
const V = new URL(import.meta.url).searchParams.get("v");
const versioned = path => V ? `${path}?v=${V}` : path;
// imported, not awaited here: a module worker's top-level await let the page's first messages arrive before the
// handler was set (lost: the first click never drew); awaited where used (init, load)
const engineModule = import(versioned("./engine.js"));

const BASE = new URL("../", import.meta.url);  // the site's root
let engine = null;
const nets = {};  // id -> promise of {manifest, net, blocks, transits: {day: handle}, masked: Map, lines, patternMode, lh}
// The query layer's lines (answer.rs Lines) by lines file: the networks of a master network share them, and a click's
// minutes kept in `recent` outlive their network (LOW): never freed (a few MB)
const linesOf = new Map();
const packs = {};  // street index path -> {index, blocks}: one block loader per master network

const fetched = new Map();  // url -> promise of the compressed bytes: networks share their master's files
// A file, retried: a dropped request (a phone's network, a busy server) costs a pause instead of the map (one
// street block failing among hundreds failed the whole isochrone: "Failed to fetch")
async function fetchRetry(url, tries = 3) {
  for (let i = 1; ; i++) {
    try {
      const r = await fetch(url);
      if (r.ok || r.status < 500 || i >= tries) return r;
    } catch (e) { if (i >= tries) throw e; }
    await new Promise(res => setTimeout(res, 300 * i));
  }
}
// Bytes of a file, counted into `tracker` ({loaded, onBytes}) as they arrive.
async function download(url, tracker) {
  const r = await fetchRetry(url);
  if (!r.ok) throw new Error(`${url}: ${r.status}`);
  if (!tracker || !r.body) return await r.arrayBuffer();
  const reader = r.body.getReader(), parts = [];
  let n = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    parts.push(value); n += value.length;
    tracker.add(value.length);
  }
  const out = new Uint8Array(n);
  let at = 0;
  for (const p of parts) { out.set(p, at); at += p.length; }
  return out.buffer;
}
// A .brotli file of the site, decoded (the engine decodes: not every browser's DecompressionStream reads brotli).
async function unpack(url, tracker, size = 0) {  // size: the decoded size, when known (Engine.unbrotli)
  const [eng, bytes] = await Promise.all([init(), fetchBrotli(url, tracker)]);
  return eng.unbrotli(bytes, size);
}
async function fetchBrotli(url, tracker) {  // a .brotli file's bytes as fetched (shared by the networks of a master)
  const key = String(url);
  if (!fetched.has(key)) fetched.set(key, download(url, tracker).catch(e => { fetched.delete(key); throw e; }));
  const bytes = await fetched.get(key);
  // a small device keeps no copy (the browser's cache has the file for the next network that needs it)
  if (LOW) fetched.delete(key);
  return bytes;
}
// Download progress of a network, posted to the page (a bar), at most every 100 ms.
function progressTracker(id, total) {
  let last = 0;
  const t = { loaded: 0, total, add(n) {
    t.loaded += n;
    const now = performance.now();
    if (now - last > 100 || t.loaded >= t.total) { last = now; postMessage({ progress: { id, loaded: Math.min(t.loaded, t.total), total } }); }
  } };
  return t;
}

async function readBlock(url) {  // a street block's file (raw bytes: decoded by the engine)
  const r = await fetchRetry(url);
  if (!r.ok) throw new Error(`${url}: ${r.status}`);
  return await r.arrayBuffer();
}

self.engineMem = () => engine ? Math.round(engine.memoryBytes() / 1e6) : 0;  // MB, for scripts/tablet_probe.mjs
let ready = null;  // the engine's start, once
function init() {
  return ready ??= (async () => {
    // WebAssembly SIMD where the browser has it (the smallest SIMD module: v128.const, drop)
    const simd = WebAssembly.validate(new Uint8Array([0, 97, 115, 109, 1, 0, 0, 0, 1, 4, 1, 96, 0, 0, 3, 2, 1, 0, 10, 23, 1,
      21, 0, 253, 12, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 26, 11]));
    const url = new URL(versioned(simd ? "engine/idf_raptor.simd.wasm" : "engine/idf_raptor.wasm"), BASE);
    // compiled from the response itself: the browser then keeps the code it made, optimised, with its copy of the file, and
    // a later visit or a worker started again has it at once. It keeps nothing for a module compiled from bytes. (A server
    // that doesn't say application/wasm: from the bytes.)
    const wasm = await WebAssembly.compileStreaming(fetchRetry(url)).catch(async () => (await fetchRetry(url)).arrayBuffer());
    engine = await (await engineModule).Engine.create(wasm);
    if (LOW) engine.x.set_sparse_streets?.(1);  // streets' vertex coordinates kept sparse (wasm.rs)
    // off a small device, the timed rider's searches of a comparison's two networks are both kept (+13 MB): its
    // hover routes and finer maps read either without searching again (wasm.rs set_riders_kept)
    else engine.x.set_riders_kept?.(2);
    return engine;
  })().catch(e => { ready = null; throw e; });
}
let weightsSet = null;  // residents and jobs per cell, handed to the engine once (its reach curves)
function loadWeights() {
  return weightsSet ??= (async () => {
    const w = new Float64Array(await unpack(new URL("data/weights.bin.brotli", BASE)));
    (await init()).setWeights(w);
  })().catch(e => { weightsSet = null; throw e; });
}
let placesSet = null;  // where the cells are, once too: the walks all the way (5 kB)
function loadPlaces(origin) {
  return placesSet ??= (async () => {
    const p = new Uint16Array(await unpack(new URL("data/places.bin.brotli", BASE)));
    (await init()).setPlaces(p, origin);
  })().catch(e => { placesSet = null; throw e; });
}

// The first network of a master takes ~150-200 MB of wasm memory (its streets, egress table, timetable). The
// master's other networks share its egress table and timetables (wasm.rs member_egress, TransitCore: ticket #45
// step 10) and cost their own streets and bits, ~20 MB plus the streets their clicks load. A phone or a 2 GB device
// (worker.js?low=1, the page's LOW_MEMORY) keeps two, a comparison's: it used to keep one, rebuilding the other
// network at each comparison click (seconds on a slow tablet). The minutes of the last clicks are kept (`recent`),
// and a comparison routes the network already loaded first.
const LOW = !!new URL(import.meta.url).searchParams.get("low");
const MAX_NETWORKS = LOW ? 2 : 3;
// The streets a master's networks have loaded (wasm.rs StreetStore) grow with the clicks, ~160 bytes a pair (the
// region has 2.4 M: ~380 MB): past this many pairs, the store is emptied before a click, which reads its blocks again
// (garbage collection; the same minutes). ~40 MB on a small device, ~160 MB elsewhere.
const STREET_BUDGET = LOW ? 250_000 : 1_000_000;
const used = [];  // network ids, least recently used first
const loadedNets = new Map();  // id -> the network, once loaded (lowTimetable reads the others' without awaiting)

async function evict(keep) {
  while (used.length > MAX_NETWORKS) {
    const id = used.find(x => x !== keep && nets[x]);
    if (!id) return;
    used.splice(used.indexOf(id), 1);
    const n = await nets[id];
    delete nets[id];
    loadedNets.delete(id);
    const days = await Promise.allSettled(Object.values(n.transits));
    for (const h of [...days.filter(d => d.status === "fulfilled").map(d => d.value), ...n.masked.values()]) engine.freeTransit(h);
    if (n.low) engine.freeTransit(n.low.h);
    engine.freeNetwork(n.net);
  }
}

function load(id) {
  if (used.includes(id)) used.splice(used.indexOf(id), 1);
  used.push(id);
  if (!nets[id]) nets[id] = (async () => {
    await evict(id);  // before loading: the wasm heap never shrinks
    await Promise.all([init(), loadWeights()]);
    const root = new URL("net/", BASE);  // manifest paths are relative to net/
    const manifest = await (await fetchRetry(new URL(`${encodeURIComponent(id)}/manifest.json`, root))).json();
    const places = loadPlaces(manifest.net.lattice_origin);
    places.catch(() => {});  // awaited below
    // what this network still has to download (files of its master already fetched for another don't count)
    const day = dayOf({ manifest }, "08:00").key;
    const todo = [...Object.values(manifest.files), ...Object.values(manifest.transit[day].files)]
      .map(f => f.path).concat([manifest.lines, manifest.net.index]);
    const sizes = Object.fromEntries([...Object.values(manifest.files), ...Object.values(manifest.transit[day].files)]
      .map(f => [f.path, f.size]));
    const total = [...new Set(todo)].filter(p => !fetched.has(String(new URL(p, root)))).reduce((a, p) => a + (sizes[p] || 0), 0);
    const tracker = progressTracker(id, Math.max(total, 1));
    const read = (name, size) => unpack(new URL(name, root), tracker, size);
    // the network's and timetables' arrays: their .brotli bytes, decoded by the engine into its own memory
    // (Engine.stageBrotli: no decoded copy in JavaScript)
    const raw = Object.assign(name => fetchBrotli(new URL(name, root), tracker), { raw: true });
    const t = performance.now();
    let buildMs = 0;  // the network's build alone (not its download): how fast this machine is
    const net = await engine.network(manifest, raw, ms => { buildMs = ms; });
    // one block loader per master network, and no decoded copy of the blocks: the engine reads each block once for
    // all the master's networks (wasm.rs StreetStore), and fetches it again only if its store went with its networks
    const shared = packs[manifest.net.index] ??= { index: read(manifest.net.index) };
    shared.blocks ??= (async () => (await engineModule).streetBlocks(manifest, new Uint32Array(await shared.index),
      b => readBlock(new URL(`${manifest.net.blocks}${b}.brotli`, root)), b => engine.unbrotli(b),
      { has: () => false, get() {}, set() {} }))();
    const blocks = await shared.blocks;
    const n = { manifest, net, blocks, read, transits: {}, masked: new Map(), lines: null, patternMode: null, buildMs };
    n.read = read; n.raw = raw;
    const [pm, ln] = await Promise.all([read(manifest.files.pattern_mode.path), read(manifest.lines)]);
    await places;
    n.patternMode = new Uint8Array(pm);
    n.lines = JSON.parse(new TextDecoder().decode(ln));
    const lk = `${manifest.lines}|${manifest.files.pattern_mode.path}`;  // the query layer's lines: tags, names, legs
    if (!linesOf.has(lk)) linesOf.set(lk, engine.lines(n.lines, n.patternMode));
    n.lh = linesOf.get(lk);
    console.log(`network ${id} in ${Math.round(performance.now() - t)} ms, wasm memory ${Math.round(engine.memoryBytes() / 1e6)} MB`);
    loadedNets.set(id, n);
    return n;
  })().catch(e => { delete nets[id]; used.splice(used.indexOf(id), 1); throw e; });
  return nets[id];
}

// The timetable for a departure (the engine's night rule, answer.rs departure): key and date yyyymmdd, seconds.
function dayOf(n, hhmm) {
  const [h, m] = hhmm.split(":").map(Number), secs = h * 3600 + m * 60;
  const date = engine.departureDate(Number(n.manifest.settings.day.replaceAll("-", "")), secs);
  return { key: String(date), date, secs };
}

// One timetable at a time (LOW): ~50 MB each, and a departure's day (the night is the next day's) or modes left
// out (a copy without them) each made another, kept: the engine grew past 400 MB on a 2 GB tablet. Here the one
// held is freed before the next is built (the minutes of recent clicks are kept: `recent`). Not when only the modes left out
// change: the next is then made of the day's arrays, which go with the last timetable that uses them (each mode switched
// decoded them again, and left the engine's memory larger).
async function lowTimetable(n, key, off, real) {
  const k = key + (real ? "real" : ""), mk = `${k}|${[...off].sort().join(",")}`;
  if (n.low?.mk === mk) return n.low.h;
  const same = n.low?.mk.startsWith(`${k}|`) ? n.low.h : null;
  if (n.low && !same) { engine.freeTransit(n.low.h); n.low = null; }
  // the other network's timetable for another day goes first: the networks of a master share a day's arrays (~45 MB,
  // wasm.rs TransitCore), and a comparison routes both at the same departure, so one day is held at a time
  for (const o of loadedNets.values()) {
    if (o !== n && o.low && !o.low.mk.startsWith(`${k}|`)) { engine.freeTransit(o.low.h); o.low = null; }
  }
  const base = await engine.transit(n.manifest, key, n.raw, undefined, real);
  let h = base;
  if (off.length) {
    const modes = n.lines.modes, idx = new Set(off.map(m => modes.indexOf(m)));
    h = engine.without(base, n.patternMode.map(v => idx.has(v) ? 1 : 0));
    engine.freeTransit(base);
  }
  if (same) engine.freeTransit(same);
  n.low = { mk, h };
  return h;
}
// `real`: with the delays (as_run.py), for a departure at random; the timed rider's is the published one.
async function timetable(n, key, off, real) {
  real = !!(real && n.manifest.stretch);  // an export from before it: as published
  if (LOW) return lowTimetable(n, key, off, real);
  // one build per day, shared by concurrent callers (the warm-up and a click during the download)
  const k = key + (real ? "real" : "");
  if (!n.transits[k]) n.transits[k] = engine.transit(n.manifest, key, n.raw, undefined, real).catch(e => { delete n.transits[k]; throw e; });
  const base = await n.transits[k];
  if (!off.length) return base;
  const mk = `${k}|${[...off].sort().join(",")}`;
  if (!n.masked.has(mk)) {
    const modes = n.lines.modes, idx = new Set(off.map(m => modes.indexOf(m)));
    const mask = n.patternMode.map(v => idx.has(v) ? 1 : 0);
    if (n.masked.size >= 3) {  // keep the last few, as Bundle.transit
      const [k0, h0] = n.masked.entries().next().value;
      engine.freeTransit(h0); n.masked.delete(k0);
    }
    n.masked.set(mk, engine.without(base, mask));
  }
  return n.masked.get(mk);
}

// Line tags of a network's patterns (the engine's Lines.pattern_tags), set once per timetable.
function patternTags(n) {
  if (!n.ptags) { n.ptags = engine.patternTags(n.lh); n.taggedTransits = new Set(); }
  return n.ptags;
}

// The timed rider (ticket #60): its planner, one per master network (its files are fetched at the first timed click:
// ~2 MB in the engine, nothing before), set on each timetable a timed click uses. An export without it: the timed pick.
const planners = new Map();  // planner offsets path -> promise of the engine's handle
async function withRider(n, t) {
  const f = n.manifest.planner;
  if (!f) return;
  const k = f.offsets.path;
  if (!planners.has(k)) planners.set(k, (async () => {
    const names = ["offsets", "targets", "secs", "rules"];
    const bytes = await Promise.all(names.map(x => n.read(f[x].path)));
    const day = Object.keys(n.manifest.transit)[0];
    return engine.planner(n.manifest.transit[day].n_stops, names.map((x, i) => [x, f[x].dtype, bytes[i]]));
  })().catch(e => { planners.delete(k); throw e; }));
  const p = await planners.get(k);
  n.planned ??= new Set();
  if (!n.planned.has(t)) { engine.setPlanner(t, p); n.planned.add(t); }
}

// The last clicks' minutes, by network and query (LOW: a comparison's other network is not kept to route them again).
const recent = new Map(), RECENT = 8;
async function minutes(id, lat, lon, hhmm, off, step = 60, tagged = false, timed = false, real = false) {
  const key = JSON.stringify([id, lat, lon, hhmm, [...off].sort(), step, tagged, timed, real]);
  if (LOW && recent.has(key)) {
    const r = recent.get(key); recent.delete(key); recent.set(key, r);
    return { ...r, ms: 0, fromRecent: true };
  }
  const r = await route(id, lat, lon, hhmm, off, step, tagged, timed, real);
  if (LOW) {
    recent.set(key, r);
    if (recent.size > RECENT) recent.delete(recent.keys().next().value);
  }
  return r;
}
async function route(id, lat, lon, hhmm, off, step, tagged, timed = false, real = false) {
  const n = await load(id), d = dayOf(n, hhmm), s0 = performance.now();
  if (engine.streetPairs(n.net) > STREET_BUDGET) engine.resetStreets(n.net);
  const [t] = await Promise.all([timetable(n, d.key, off, real), engine.streets(n.net, lat, lon, n.blocks)]);
  const streets = performance.now() - s0, t0 = performance.now();
  if (timed) await withRider(n, t);  // the timed rider's planner on this timetable (before the engine is set up)
  engine.setStep(n.net, step);  // 60: exact; more: a preview (departures sampled)
  engine.setTimed(n.net, timed);
  let m, tags = null, counts, ranks;
  if (tagged) {
    const pt = patternTags(n);
    if (!n.taggedTransits.has(t)) { engine.setTags(t, pt); n.taggedTransits.add(t); }
    ({ m, tags } = engine.travelTimesTagged(n.net, t, lat, lon, d.secs));
  } else if (timed) ({ m, counts, ranks } = engine.travelTimes(n.net, t, lat, lon, d.secs, true));
  else m = engine.travelTimes(n.net, t, lat, lon, d.secs);
  engine.setStep(n.net, 60);
  engine.setTimed(n.net, false);
  const ph = engine.timings(), t1 = performance.now();
  // the cells sooner on foot all the way (ticket #88), or null: they take more streets, fetched once the map is drawn (ops.walks)
  const walks = { list: engine.onFoot(n.net, lat, lon, m) }, t2 = performance.now();
  return { m, tags, ...(counts && { counts, ranks }), walks, at: [lat, lon], n, ms: t2 - t0, d,
           phases: { streets_and_timetable: streets, access: ph.access, search: ph.search, propagation: ph.propagation, on_foot: t2 - t1 } };
}

// The walks all the way of a click's minutes `r` (`route`), their streets fetched if need be. Each use of the engine in its
// `turn`, the wait for the files outside: a new click, or a hover route, goes in between. `check` throws to give up.
async function walk(id, r, turn = f => f(), check = () => {}) {
  if (r.walks.list) return;
  const n = await turn(() => { check(); return load(id); });
  r.walks.list = await engine.walks(n.net, ...r.at, r.m, n.blocks, f => turn(() => {
    check();
    if (loadedNets.get(id) !== n) throw new Error("superseded");  // let go of meanwhile (LOW)
    return f();
  }));
}
// `r` with them, its own arrays left as they are.
async function walked(r) {
  if (!r?.walks.list.length) return r;
  const w = { ...r, m: r.m.slice(), tags: r.tags && r.tags.slice(), ranks: r.ranks && r.ranks.map(x => x.slice()) };
  (await engineModule).sooner(r.walks.list, w.m, w.tags, w.ranks || []);
  return w;
}

// The finer map's minutes for a click (LiveEngine.fine): the tiles' streets, then the search (exact, every
// minute), in slices of FINE_SLICE_MS: the worker answers other messages in between (a click's map, hover
// routes), and a newer map or finer map (`fineGen`) drops this one. Timed: the timed rider's (ticket #60), its
// planner set as for the 200 m map (withRider), the minutes followed by the trip counts and ranks (engine.fineKeep).
const FINE_SLICE_MS = 50;
let fineGen = 0, fineJob = 0;  // the latest map or finer map asked for; the finer map the engine holds
async function fineMinutes(id, lat, lon, hhmm, off, tiles, step, gen, timed = false, real = false, walks = true) {
  const n = await load(id), d = dayOf(n, hhmm), origin = n.manifest.net.lattice_origin;
  if (!origin) throw new Error("this export has no finer map (re-export it)");
  const superseded = () => { if (gen !== fineGen) throw new Error("superseded"); };
  const [t] = await Promise.all([timetable(n, d.key, off, real), engine.streets(n.net, lat, lon, n.blocks)]);
  superseded();
  const t0 = performance.now();
  await engine.fineStreets(n.net, tiles, step, origin, n.blocks, superseded);
  superseded();
  const t1 = performance.now();
  if (timed) await withRider(n, t);
  superseded();
  engine.setStep(n.net, 60);
  engine.setTimed(n.net, timed);  // read when the search starts (wasm.rs fine_start)
  engine.fineStart(n.net, t, lat, lon, d.secs, tiles, step, origin);
  engine.setTimed(n.net, false);
  fineJob = gen;
  let ms = 0;
  for (;;) {
    const s = performance.now(), m = engine.fineRun(FINE_SLICE_MS);
    ms += performance.now() - s;
    if (m && !walks) return { m, streetsMs: t1 - t0, ms };
    if (m) {
      const points = tiles.length * (2000 / step) ** 2, s1 = performance.now();
      const found = await engine.fineOnFoot(n.net, lat, lon, tiles, step, origin, m.subarray(0, points), n.blocks);
      superseded();
      (await engineModule).fineSooner(found, m, points);
      return { m, streetsMs: t1 - t0, ms: ms + performance.now() - s1 };
    }
    await new Promise(r => setTimeout(r, 0));  // other messages
    if (gen !== fineGen) {
      if (fineJob === gen) engine.fineCancel();  // (a newer finer map would have replaced it)
      throw new Error("superseded");
    }
  }
}

// What the trip detail's panel shows beside the engine's answers (static_site._detail, ticket #75), fetched when it first
// opens on a network, the stops' places once for all the networks: stop(i), where it is ([lon, lat]) and its station page;
// timetable(pattern), a page or null; entrances; cell(k), a cell's column and row on the lattice.
let panelStops = null, panelCells = null, shapesSet = null;
// the shapes of the streets that come without theirs, handed to the engine once, for the first walks drawn (Engine.setShapes)
function loadShapes(n) {
  return shapesSet ??= (async () => {
    const bytes = await fetchBrotli(new URL(`net/${n.manifest.master}/detail.shapes.bin.brotli`, BASE));
    (await init()).setShapes(bytes);
  })().catch(e => { shapesSet = null; throw e; });
}
function panel(id, n) {
  return n.panel ??= (async () => {
    const root = new URL("net/", BASE), json = async p => JSON.parse(new TextDecoder().decode(await unpack(p)));
    const keep = (p, forget) => p.catch(e => { forget(); throw e; });
    panelStops ??= keep(unpack(new URL(`${n.manifest.master}/detail.stops.bin.brotli`, root)).then(b => new Int32Array(b)), () => { panelStops = null; });
    panelCells ??= keep(unpack(new URL("data/places.bin.brotli", BASE)).then(b => new Uint16Array(b)), () => { panelCells = null; });
    const [own, stops, cells] = await Promise.all([json(new URL(`${encodeURIComponent(id)}/detail.json.brotli`, root)), panelStops, panelCells]);
    const pages = new Map(Object.entries(own.timetables).flatMap(([page, ps]) => ps.map(p => [p, page])));
    return {
      stop(i) {
        const [lat, lon] = own.stops[i] || [stops[i], stops[stops.length / 2 + i]], [name = null, page = null] = own.stations[i] || [];
        return { at: [lon / 1e6, lat / 1e6], id: name, page };
      },
      timetable: p => pages.get(p) ?? null,
      entrances: own.entrances.map(x => Float64Array.from(x, v => v / 1e7)),
      cell: k => [cells[k], cells[cells.length / 2 + k]],
    };
  })().catch(e => { n.panel = null; throw e; });
}

// The last click as searched, `a` on the shown network and `b` on the compared one (or null), for its walks all the way.
let lastClick = null;
const clickId = args => JSON.stringify(Object.entries(args).filter(([k]) => k !== "walks").sort());
// LiveEngine.query's answer to a click. The body and the meta are the engine's (answer.rs, the live server's own code):
// minutes (a timed comparison: the median over as many trips as ref has), ref's after them, the line tags; reach curves,
// the lines named. The body is a fresh buffer, transferred to the page (the minutes `recent` keeps stay whole). The walks all
// the way are counted on both networks or on neither: a gain or a loss would show where one lacks them.
async function answered({ lat, lon, dep, scenario, ref, off, step, timed, real }, a, b) {
  const r0 = performance.now(), whole = a.walks.list && (!b || b.walks.list);
  const [x, y] = whole ? [await walked(a), await walked(b)] : [a, b];
  const { body, meta, kept } = engine.answer(a.n.lh, x, y, { scenario, ref, off, date: a.d.date, secs: a.d.secs, timed: !!timed });
  lastKeep = kept ? { id: JSON.stringify([scenario, ref, lat, lon, dep, [...off].sort()]), counts: b.counts } : null;
  if (LOW && timed && a.fromRecent) searchWhenIdle(scenario, lat, lon, dep, off);
  meta.phases = Object.fromEntries(Object.entries({ ...a.phases, reach: performance.now() - r0 }).map(([k, v]) => [k, Math.round(v)]));
  meta.engine_ms = Math.round((b ? a.ms + b.ms : a.ms) * 10) / 10;
  meta.step = step || 60;
  if (real && a.n.manifest.stretch) meta.real = true;  // as the live server says it
  if (!whole) meta.walks = "later";  // to ask for (ops.walks); until then the routes and the finer map go without (`walks: false`)
  return { body, meta };
}

let lastKeep = null;  // the last timed comparison's trip counts on the compared network: { id, counts } (tt, route)

// A small device answering a timed click from `recent` (its minutes kept, no search): the engine's search is then
// another click's, and the first hover route searched again (2-2.6 s on a 2 GB tablet). Once the worker has been idle
// IDLE_SEARCH_MS, the shown network's timed search is done ahead of the routes, unless another query came first
// (approved by the maintainer, ticket #60). Only on the network and timetable held: nothing loaded or built for it.
const IDLE_SEARCH_MS = 600;
let idleGen = 0, idleTimer = null;
function searchWhenIdle(id, lat, lon, hhmm, off) {
  const gen = ++idleGen;
  clearTimeout(idleTimer);
  idleTimer = setTimeout(() => serial(async () => {
    const n = loadedNets.get(id);
    if (gen !== idleGen || !n) return;
    const d = dayOf(n, hhmm);
    if (n.low?.mk !== `${d.key}|${[...off].sort().join(",")}`) return;  // its timetable let go: not built again for this
    await engine.streets(n.net, lat, lon, n.blocks);
    if (gen !== idleGen || n.low?.mk !== `${d.key}|${[...off].sort().join(",")}`) return;
    await withRider(n, n.low.h);
    engine.setTimed(n.net, true);
    try { engine.search(n.net, n.low.h, lat, lon, d.secs); } finally { engine.setTimed(n.net, false); }
  }).catch(() => {}), IDLE_SEARCH_MS);
}

// What a journey's question sets in the engine and undoes after: timed or not, and against `ref` the trip counts of the map's
// comparison (tt), for the same click.
function asTimed(n, { lat, lon, dep, scenario, ref, off, timed }) {
  const keep = timed && ref && lastKeep && lastKeep.id === JSON.stringify([scenario, ref, lat, lon, dep, [...off].sort()]) ? lastKeep : null;
  return [() => { engine.setTimed(n.net, !!timed); engine.setKeep(keep ? keep.counts : null); },
          () => { engine.setTimed(n.net, false); engine.setKeep(null); }];
}

const ops = {
  async read(url) {  // a file of the site for the page, decoded (null: not there)
    const r = await fetchRetry(url);
    return r.ok ? (await init()).unbrotli(await r.arrayBuffer()) : null;
  },
  async warm(id) {  // the network and the default departure's timetable, so the first click only routes
    const t = performance.now(), n = await load(id);
    await timetable(n, dayOf(n, "08:00").key, [], true);
    postMessage({ progress: { id, loaded: 1, total: 1 } });
    return { ready: true, s: (performance.now() - t) / 1000, build_ms: n.buildMs };
  },
  // LiveEngine.query: bytes (and ref's bytes after them for a comparison) + meta
  async tt(args) {
    const { lat, lon, dep, scenario, ref, baseline, off, step, tags, timed, real } = args;
    fineGen++;  // a new map: a finer map under way is for an older one
    lastClick = null;  // its walks too: this click may empty the street store under them (`route`)
    const compare = baseline && scenario !== ref;
    // one network after the other, the compared one first: the engine keeps the last search (one on a small device),
    // and the hover routes read the shown network's (searched again otherwise: 2-2.6 s timed on a 2 GB tablet)
    const b = compare ? await minutes(ref, lat, lon, dep, off, step, false, !!timed, !!real) : null;
    const a = await minutes(scenario, lat, lon, dep, off, step, !!tags, !!timed, !!real);
    lastClick = { id: clickId(args), a, b };
    return answered(args, a, b);
  },
  // The click's map again with the walks all the way that took more streets (`meta.walks` "later"), once they are fetched.
  // { same } when they change no cell of it. Dropped for a newer click.
  async walks(args) {
    const c = lastClick, check = () => { if (!c || lastClick !== c || c.id !== clickId(args)) throw new Error("superseded"); };
    check();
    const turn = f => LOW ? serial(f) : f();
    for (const [id, r] of [[args.ref, c.b], [args.scenario, c.a]]) if (r) await walk(id, r, turn, check);  // the shown one last (load)
    if (!c.a.walks.list.length && !c.b?.walks.list.length) return { same: true };
    return turn(() => { check(); return answered(args, c.a, c.b); });
  },
  // LiveEngine.fine: the tiles' minutes (and ref's after them for a comparison) + meta
  async fine({ lat, lon, dep, scenario, ref, off, tiles, step, timed, real, walks = true }) {
    const gen = ++fineGen;
    const a = await fineMinutes(scenario, lat, lon, dep, off, tiles, step, gen, !!timed, !!real, walks);
    const meta = { tiles, size: 2000 / step, step_m: step, egress_ms: Math.round(a.streetsMs), routing_ms: Math.round(a.ms) };
    const n = tiles.length * (2000 / step) ** 2;  // the timed rider's bytes: 9 a point (minutes, counts, ranks)
    let body = a.m.subarray(0, n);
    if (ref && ref !== scenario) {
      const b = await fineMinutes(ref, lat, lon, dep, off, tiles, step, gen, !!timed, !!real, walks);
      meta.ref = ref;
      meta.egress_ms += Math.round(b.streetsMs);
      meta.routing_ms += Math.round(b.ms);
      // a timed comparison: this network's median over as many trips as the other has (the 200 m map's answer)
      const own = a.m.length === 9 * n && b.m.length === 9 * n ? engine.fineKeep(a.m, b.m, n) : a.m.subarray(0, n);
      body = new Uint8Array(2 * n); body.set(own); body.set(b.m.subarray(0, n), n);
    } else body = body.slice();
    return { body, meta };
  },
  // the pointer rests over the map: load the streets around it now (no network loaded for it)
  async prefetch({ scenario, lat, lon }) {
    if (!nets[scenario]) return {};
    const n = await nets[scenario];
    await engine.prefetch(n.net, lat, lon, n.blocks);
    return {};
  },
  // LiveEngine.route. `walks` false: as a map still without the walks all the way (`answered`)
  async route({ lat, lon, dep, scenario, ref, cell, off, timed, real, walks = true }) {
    const n = await load(scenario), d = dayOf(n, dep);
    const [t] = await Promise.all([timetable(n, d.key, off, real), engine.streets(n.net, lat, lon, n.blocks)]);
    if (timed) await withRider(n, t);
    const set = asTimed(n, { lat, lon, dep, scenario, ref, off, timed });
    // named by the engine (answer.rs route_json), as the live server names it
    return await engine.routeNamed(n.net, t, lat, lon, d.secs, cell, n.lh, n.blocks, walks, ...set);
  },
  // LiveEngine.detail: every departure minute's journey to a cell, or the timed rider's trips, the trip detail's panel (41-detail.js)
  async detail({ lat, lon, dep, scenario, ref, cell, off, timed }) {
    const n = await load(scenario), d = dayOf(n, dep);
    const [p, t] = await Promise.all([panel(scenario, n), timetable(n, d.key, off), engine.streets(n.net, lat, lon, n.blocks)]);
    if (timed) await withRider(n, t);
    const routes = await engine.detail(n.net, t, lat, lon, d.secs, cell, n.lh, n.blocks, ...asTimed(n, { lat, lon, dep, scenario, ref, off, timed }));
    for (const r of routes) for (const l of r.legs || []) l.timetable = p.timetable(l.pattern);
    return routes;
  },
  // The live server's api_walks: one of these journeys' walks, its legs' stops as [[from, to], ...]
  async journey({ lat, lon, scenario, cell, stops }) {
    const n = await load(scenario), [p] = await Promise.all([panel(scenario, n), loadShapes(n)]);
    await engine.streets(n.net, lat, lon, n.blocks);
    const [first, last] = stops.length ? [stops[0][0], stops[stops.length - 1][1]] : [-1, -1];
    const walks = await engine.detailWalks(n.net, lat, lon, cell, first, last, p.cell(cell), n.manifest.net.lattice_origin,
                                           p.entrances, n.blocks);
    return { stops: stops.map(([from, to]) => {
      const a = p.stop(from), z = p.stop(to);
      return { board: a.at, alight: z.at, board_id: a.id, alight_id: z.id, board_page: a.page, alight_page: z.page };
    }), ...walks };
  },
};

// One network at a time (LOW): the operations that use one run one after the other, so that loading a network never
// frees one an operation still routes on.
let queue = Promise.resolve();
const serial = f => { const r = queue.then(f, f); queue = r.catch(() => {}); return r; };
const NETWORK_OPS = new Set(["warm", "tt", "fine", "prefetch", "route", "detail", "journey"]);

onmessage = async ({ data: { id, op, args } }) => {
  try {
    if (LOW && op === "tt") fineGen++;  // a finer map ahead of it in the queue stops (it waits for it otherwise)
    if (LOW && !["prefetch", "read", "walks"].includes(op)) idleGen++;  // a search ahead of hover routes waits for quiet
    const result = await (LOW && NETWORK_OPS.has(op) ? serial(() => ops[op](args)) : ops[op](args));
    // with the engine's WebAssembly memory (bytes): the page restarts a worker grown too large (40-live.js)
    postMessage({ id, result, mem: engine ? engine.memoryBytes() : 0 }, result instanceof ArrayBuffer ? [result] : result?.body ? [result.body.buffer] : []);
  } catch (e) {
    postMessage({ id, error: String(e?.message || e), mem: engine ? engine.memoryBytes() : 0 });
  }
};
