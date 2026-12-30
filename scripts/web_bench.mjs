// The web engine (WebAssembly, Node) on a list of clicks: phase timings, and the minutes for
// comparisons (scripts/web_speed.py). node scripts/web_bench.mjs <site> <wasm|""> <out.bin> [network] [dep]
// env: POINTS (JSON [[lat, lon], ...]), STEP (seconds between departures searched, default 60), TIMED=1 (a departure
// timed to the timetable), MAX_TRIP (the trip limit in minutes instead of the network's: a search cut at the map's
// cut-off), ALL=1 (also written: the minutes with their line tags, timed departures, and at 6 cells a click the hover's
// route and the trip detail, for `cmp` between two engines; the detail's time and the memory after it are given too).
import { readFileSync, writeFileSync, openSync, readSync, closeSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
const [site, wasm, outPath, id = "current", dep = "08:00"] = process.argv.slice(2);
const { Engine, streetBlocks } = await import(pathToFileURL(join(site, "engine", "engine.js")).href);
const t00 = performance.now();
const e = await Engine.create(readFileSync(wasm || join(site, "engine", "idf_raptor.simd.wasm")));
const root = join(site, "net"), m = JSON.parse(readFileSync(join(root, id, "manifest.json")));
if (process.env.MAX_TRIP) m.settings.max_trip_min = +process.env.MAX_TRIP;
const ab = b => b.buffer.slice(b.byteOffset, b.byteOffset + b.length);
const read = async (n, size) => e.unbrotli(readFileSync(join(root, n)), size);
let t = performance.now();
const net = await e.network(m, read); const tNet = performance.now() - t;
const day = Object.keys(m.transit).sort()[0];
if (process.env.STEP && !e.x.net_set_step(net, +process.env.STEP)) throw new Error("step");
const timed = process.env.TIMED === "1";
if (timed) e.setTimed(net, true);
t = performance.now(); const tr = await e.transit(m, day, read); const tTr = performance.now() - t;
const bl = streetBlocks(m, new Uint32Array(await read(m.net.index)), async b => ab(readFileSync(join(root, `${m.net.blocks}${b}.brotli`))), async x => e.unbrotli(x));
const P = process.env.POINTS ? JSON.parse(readFileSync(process.env.POINTS, "utf8")) : [[48.862041, 2.346202], [48.8443, 2.3744], [48.8738, 2.2950], [48.8167, 2.5146], [48.9362, 2.3574], [48.7905, 2.4495],
           [48.75, 2.30], [48.95, 2.55], [48.65, 2.35], [48.80, 2.10], [48.6, 1.75], [49.05, 2.07], [48.9, 2.25], [48.7, 2.45]];
e.setPlaces(new Uint16Array(await read("../data/places.bin.brotli")), m.net.lattice_origin);  // the walks all the way
const all = process.env.ALL === "1";
let lines, tags = false;
if (all) {
  const mode = new Uint8Array(await read(m.files.pattern_mode.path));
  lines = e.lines(JSON.parse(new TextDecoder().decode(await read(m.lines))), mode);
  e.setTags(tr, e.patternTags(lines));
}
const [h, mi] = dep.split(":").map(Number), secs = h * 3600 + mi * 60;
const rows = [], outs = [];
for (const [la, lo] of P) {
  await e.streets(net, la, lo, bl);
  const w0 = performance.now(); let mm = e.travelTimes(net, tr, la, lo, secs, timed); if (timed) mm = mm.m; const w = performance.now() - w0;
  const phases = e.timings();
  const r0 = performance.now(); const hover = await e.route(net, tr, la, lo, secs, 1000, bl); const rt = performance.now() - r0;
  outs.push(mm);
  let detail = 0;
  if (all) {
    const cells = [...mm.keys()].filter(c => mm[c] < 255), at = [0.05, 0.2, 0.4, 0.6, 0.8, 0.95].map(q => cells[Math.floor(q * cells.length)]);
    const text = x => outs.push(new TextEncoder().encode(JSON.stringify(x)));
    text(hover);
    if (cells.length) for (const c of at) text(await e.route(net, tr, la, lo, secs, c, bl));
    const d0 = performance.now();
    if (cells.length) for (const c of at) text(await e.detail(net, tr, la, lo, secs, c, lines, bl));
    detail = (performance.now() - d0) / 6;
    const g = e.travelTimesTagged(net, tr, la, lo, secs);
    outs.push(g.m, new Uint8Array(g.tags.buffer));
    e.setTimed(net, true);
    const x = e.travelTimes(net, tr, la, lo, secs, true);
    outs.push(x.m, x.counts, ...x.ranks);
    e.setTimed(net, false);
  }
  rows.push({ ...phases, total: w, route: rt, detail });
}
writeFileSync(outPath, Buffer.concat(outs.map(x => Buffer.from(x))));
const med = k => { const v = rows.map(r => r[k]).sort((a, b) => a - b); return v[v.length >> 1]; };
console.log(JSON.stringify({ network_build_ms: Math.round(tNet), timetable_build_ms: Math.round(tTr),
  median_ms: Object.fromEntries(["access", "search", "propagation", "total", "route", ...(all ? ["detail"] : [])].map(k => [k, Math.round(med(k))])),
  first_ms: Object.fromEntries(["search", "propagation", "total"].map(k => [k, Math.round(rows[0][k])])),
  max_total_ms: Math.round(Math.max(...rows.map(r => r.total))), memory_mb: Math.round(e.memoryBytes() / 1e6) }));
