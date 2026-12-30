// What the walks all the way (ticket #88) add to a click in the browser's engine, under Node (scripts/on_foot.py web):
// node scripts/on_foot_web.mjs <exported site> <network> <queries.json>. queries: [{name, lat, lon, hour}]. Each click starts
// with no street in memory: what it reads is what it needs. One JSON line a click: street files, bytes as downloaded and rounds
// of loading for the click as before and for the walks, milliseconds, cells changed.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
const [site, id, queries] = process.argv.slice(2);
const { Engine, streetBlocks } = await import(pathToFileURL(join(site, "engine", "engine.js")).href);
const e = await Engine.create(readFileSync(join(site, "engine", "idf_raptor.simd.wasm")));
if (process.env.LOW) e.x.set_sparse_streets(1);  // as a small device
const root = join(site, "net"), m = JSON.parse(readFileSync(join(root, id, "manifest.json")));
const read = async (n, size) => e.unbrotli(readFileSync(join(root, n)), size);
const net = await e.network(m, read), days = {};
e.setPlaces(new Uint16Array(e.unbrotli(readFileSync(join(site, "data", "places.bin.brotli")))), m.net.lattice_origin);
const index = new Uint32Array(await read(m.net.index));
let files = 0, bytes = 0, rounds = 0, disk = 0;
const loader = () => {
  const b = streetBlocks(m, index, async b => {
    const t = performance.now(), f = readFileSync(join(root, `${m.net.blocks}${b}.brotli`));
    files++; bytes += f.length; disk += performance.now() - t;
    return f.buffer.slice(f.byteOffset, f.byteOffset + f.length);
  }, async x => e.unbrotli(x));
  const fetch = b.fetch;
  b.fetch = ids => { if (ids.length) rounds++; return fetch(ids); };
  return b;
};
const count = async f => { files = bytes = rounds = disk = 0; const t = performance.now(), r = await f(); return [r, { files, mb: +(bytes / 1e6).toFixed(3), rounds, ms: +(performance.now() - t - disk).toFixed(1) }]; };
for (const q of JSON.parse(readFileSync(queries, "utf8"))) {
  const [h, min] = q.hour.split(":").map(Number), secs = h * 3600 + min * 60;
  const day = String(e.departureDate(Number(m.settings.day.replaceAll("-", "")), secs));
  days[day] ??= await e.transit(m, day, read);
  e.resetStreets(net);
  const blocks = loader();
  const [, streets] = await count(() => e.streets(net, q.lat, q.lon, blocks));
  const [tt, click] = await count(() => e.travelTimes(net, days[day], q.lat, q.lon, secs));
  const [held, ask] = await count(() => e.onFoot(net, q.lat, q.lon, tt));  // before the map is drawn
  const before = e.memoryBytes();
  const [walked, first] = await count(() => e.walks(net, q.lat, q.lon, tt, blocks));  // after
  const again = [];
  for (let k = 0; k < 5; k++) again.push((await count(() => e.onFoot(net, q.lat, q.lon, tt)))[1].ms);
  const cell = walked.length ? walked[walked.length - 2] : 1000;
  const [, route] = await count(() => e.route(net, days[day], q.lat, q.lon, secs, cell, blocks));
  console.log(JSON.stringify({ name: q.name, hour: q.hour, cells: walked.length / 2, new: walked.filter((x, i) => i % 2 === 0 && tt[x] === 255).length,
    streets, click_ms: click.ms, ask_ms: ask.ms, asked_enough: !!held, walks: first, walks_loaded_ms: again.sort((a, b) => a - b)[2], route_ms: route.ms, pairs: e.streetPairs(net),
    memory_before_mb: Math.round(before / 1e6), memory_mb: Math.round(e.memoryBytes() / 1e6), ...(process.env.CELLS && { walked: Array.from(walked) }) }));
}
