// The web engine (outputs/web, WebAssembly) on a list of queries, for
// scripts/web_identity.py: node scripts/web_identity.mjs <site> <queries.json> <out.bin> <routes.json> [<tagged.bin>]
// queries: [{scenario, lat, lon, secs, day, off: [modes], cells: [route cells]}]. Writes each
// query's minutes (one byte per cell) to out.bin, in order, and the routes as JSON; with tagged.bin,
// the tagged query's minutes and line tags (engine.travelTimesTagged: n bytes, then n uint16); with answers.json, each
// query's tagged answer's meta (engine.answer: reach curves, the lines named) and its named routes (engine.routeNamed),
// the query layer the page's worker answers with. Every answer has the walks all the way (ticket #88, engine.walks), unless
// the query says `walks: false`. With fine.bin, the finer map of the queries with `fine` ({tiles,
// step}: engine.fineStreets, fineMinutes; the timed rider's with its trip counts and ranks), one after the other.
import { readFileSync, writeFileSync, openSync, writeSync, closeSync, readSync, existsSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const [site, queriesPath, outPath, routesPath, taggedPath, answersPath, finePath] = process.argv.slice(2);
const { Engine, streetBlocks, sooner, fineSooner } = await import(pathToFileURL(join(site, "engine", "engine.js")).href);
const engine = await Engine.create(readFileSync(join(site, "engine", process.env.PLAIN ? "idf_raptor.wasm" : "idf_raptor.simd.wasm")));
const queries = JSON.parse(readFileSync(queriesPath, "utf8"));
engine.setWeights(new Float64Array(engine.unbrotli(readFileSync(join(site, "data", "weights.bin.brotli")))));
let placed = false;
function place(origin) {  // where the cells are (worker.js loadPlaces), or a small network's points (parity_web.py)
  if (placed) return;
  placed = true;
  const read = f => engine.unbrotli(readFileSync(join(site, "data", f))), points = "places-lat-lon.bin.brotli";
  if (!existsSync(join(site, "data", points))) return engine.setPlaces(new Uint16Array(read("places.bin.brotli")), origin);
  const at = new Float64Array(read(points));
  engine.setPlacesAt(at.subarray(0, at.length / 2), at.subarray(at.length / 2));
}
const nets = {}, blockCache = new Map();  // blocks shared by the networks of the master network
async function net(id) {
  if (!nets[id]) {
    const root = join(site, "net"), manifest = JSON.parse(readFileSync(join(root, id, "manifest.json"), "utf8"));
    const ab = b => b.buffer.slice(b.byteOffset, b.byteOffset + b.length);
    const read = async (name, size) => engine.unbrotli(readFileSync(join(root, name)), size);  // the engine's decoder, as in the browser
    const readBlock = async b => { const x = readFileSync(join(root, `${manifest.net.blocks}${b}.brotli`)); streetBytes += x.length; return ab(x); };
    const blocks = streetBlocks(manifest, new Uint32Array(await read(manifest.net.index)), readBlock, async x => engine.unbrotli(x), blockCache);
    place(manifest.net.lattice_origin);
    const t = performance.now();
    nets[id] = { manifest, read, blocks, net: await engine.network(manifest, read), transits: {}, masked: {},
                 mode: new Uint8Array(await read(manifest.files.pattern_mode.path)),
                 lines: JSON.parse(new TextDecoder().decode(await read(manifest.lines))) };
    nets[id].modes = nets[id].lines.modes;
    nets[id].lh = engine.lines(nets[id].lines, nets[id].mode);  // the query layer's lines, as worker.js
    nets[id].ptags = engine.patternTags(nets[id].lh);
    nets[id].tagged = new Set();
    if (process.env.TIMED) engine.setTimed(nets[id].net, true);  // timed departures (web_identity.py --timed)
    console.error(`network ${id}: ${Math.round(performance.now() - t)} ms`);
  }
  return nets[id];
}
// the timed rider (RIDER, web_identity.py --rider): the network's planner (worker.js withRider), on each timetable used
async function planned(n, t) {
  if (!process.env.RIDER) return;
  if (!n.planner) {
    const f = n.manifest.planner, names = ["offsets", "targets", "secs", "rules"];
    const bytes = await Promise.all(names.map(x => n.read(f[x].path)));
    const day = Object.keys(n.manifest.transit)[0];
    n.planner = engine.planner(n.manifest.transit[day].n_stops, names.map((x, i) => [x, f[x].dtype, bytes[i]]));
    n.planned = new Set();
  }
  if (!n.planned.has(t)) { engine.setPlanner(t, n.planner); n.planned.add(t); }
}
const fd = openSync(outPath, "w"), routes = [], ms = [], fetched = [], rounds = [], tms = [], answers = [];
const fdT = taggedPath ? openSync(taggedPath, "w") : null;
const fdF = finePath ? openSync(finePath, "w") : null, fms = [], fmem = [];
let streetBytes = 0;
const walkBytes = [], sooned = [];  // street bytes read for the walks all the way, after the click's; cells they change
const last = {};  // free each network after its last query (the wasm heap stays under 4 GB)
queries.forEach((q, i) => { last[q.scenario] = i; });
for (const [i, q] of queries.entries()) {
  const n = await net(q.scenario);
  if (!n.transits[q.day]) n.transits[q.day] = await engine.transit(n.manifest, q.day, n.read, undefined, !!process.env.REAL);
  let t = n.transits[q.day];
  if (q.off.length) {
    const k = `${q.day}|${q.off.join(",")}`, idx = new Set(q.off.map(m => n.modes.indexOf(m)));
    if (!n.masked[k]) n.masked[k] = engine.without(t, n.mode.map(v => idx.has(v) ? 1 : 0));
    t = n.masked[k];
  }
  await planned(n, t);
  const b0 = streetBytes;
  rounds.push(await engine.streets(n.net, q.lat, q.lon, n.blocks));
  fetched.push(streetBytes - b0);
  const t0 = performance.now(), m = engine.travelTimes(n.net, t, q.lat, q.lon, q.secs), walks = q.walks !== false;
  ms.push(performance.now() - t0);
  const b1 = streetBytes;
  if (walks) {
    const found = await engine.walks(n.net, q.lat, q.lon, m, n.blocks);
    sooner(found, m);
    if (found.length) sooned.push(found.length / 2);
  }
  walkBytes.push(streetBytes - b1);
  writeSync(fd, m);
  const mine = [];
  for (const c of q.cells) mine.push(await engine.route(n.net, t, q.lat, q.lon, q.secs, c, n.blocks, walks));
  routes.push(mine);
  if (fdF && q.fine) {  // the finer map (the worker's fineMinutes, in one go)
    const origin = n.manifest.net.lattice_origin, { tiles, step } = q.fine;
    await engine.fineStreets(n.net, tiles, step, origin, n.blocks);
    const m0 = engine.memoryBytes(), t2 = performance.now();
    const m = engine.fineMinutes(n.net, t, q.lat, q.lon, q.secs, tiles, step, origin);
    fms.push([step, (performance.now() - t2) / tiles.length]);
    fmem.push(engine.memoryBytes() - m0);
    if (walks) {
      const points = tiles.length * (2000 / step) ** 2;
      fineSooner(await engine.fineOnFoot(n.net, q.lat, q.lon, tiles, step, origin, m.subarray(0, points), n.blocks), m, points);
    }
    writeSync(fdF, m);
  }
  if (fdT) {
    if (!n.tagged.has(t)) { engine.setTags(t, n.ptags); n.tagged.add(t); }
    const t1 = performance.now(), r = engine.travelTimesTagged(n.net, t, q.lat, q.lon, q.secs);
    tms.push(performance.now() - t1);
    if (walks) sooner(await engine.walks(n.net, q.lat, q.lon, r.m, n.blocks), r.m, r.tags);
    writeSync(fdT, r.m);
    writeSync(fdT, new Uint8Array(r.tags.buffer, r.tags.byteOffset, r.tags.byteLength));
    if (answersPath) {
      const a = engine.answer(n.lh, { m: r.m, tags: r.tags }, null,
                              { scenario: q.scenario, off: q.off, date: Number(q.day), secs: q.secs, timed: !!process.env.TIMED });
      const named = [];
      for (const c of q.cells) named.push(await engine.routeNamed(n.net, t, q.lat, q.lon, q.secs, c, n.lh, n.blocks, walks));
      answers.push({ meta: a.meta, routes: named });
    }
  }
  if (last[q.scenario] === i) {
    for (const h of [...Object.values(n.transits), ...Object.values(n.masked)]) engine.freeTransit(h);
    engine.freeLines(n.lh);
    if (n.planner) engine.freePlanner(n.planner);
    engine.freeNetwork(n.net);
    console.error(`network ${q.scenario} freed; wasm memory ${Math.round(engine.memoryBytes() / 1e6)} MB`);
    delete nets[q.scenario];
  }
}
closeSync(fd);
if (fdT) closeSync(fdT);
if (fdF) closeSync(fdF);
writeFileSync(routesPath, JSON.stringify(routes));
if (answersPath) writeFileSync(answersPath, JSON.stringify(answers));
ms.sort((a, b) => a - b);
fetched.sort((a, b) => a - b);
console.error(`streets per click (blocks cached per network): median ${(fetched[fetched.length >> 1] / 1e6).toFixed(2)} MB, max ${(fetched[fetched.length - 1] / 1e6).toFixed(2)} MB; extra rounds: ${rounds.filter(r => r > 0).length} of ${rounds.length} clicks, max ${Math.max(...rounds)}`);
walkBytes.sort((a, b) => a - b);
console.error(`walks all the way: ${sooned.length} of ${ms.length} clicks have cells sooner on foot, ${sooned.reduce((a, b) => a + b, 0)} cells; streets read for them: median ${(walkBytes[walkBytes.length >> 1] / 1e6).toFixed(2)} MB, max ${(walkBytes[walkBytes.length - 1] / 1e6).toFixed(2)} MB`);
console.error(`isochrones: median ${Math.round(ms[ms.length >> 1])} ms, max ${Math.round(ms[ms.length - 1])} ms (${ms.length})`);
for (const step of [100, 50, 25]) {
  const x = fms.filter(f => f[0] === step).map(f => f[1]).sort((a, b) => a - b);
  if (x.length) console.error(`finer map, ${step} m: median ${Math.round(x[x.length >> 1])} ms a tile, max ${Math.round(x[x.length - 1])} ms (${x.length} requests of 2 tiles)`);
}
if (fmem.length) console.error(`finer map: wasm memory grew by ${(fmem.reduce((a, b) => a + b, 0) / 1e6).toFixed(1)} MB over its requests, at most ${(Math.max(...fmem) / 1e6).toFixed(1)} MB at one`);
if (tms.length) { tms.sort((a, b) => a - b); console.error(`tagged isochrones (search again): median ${Math.round(tms[tms.length >> 1])} ms, max ${Math.round(tms[tms.length - 1])} ms`); }
