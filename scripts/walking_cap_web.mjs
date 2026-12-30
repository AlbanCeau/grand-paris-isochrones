// The browser's engine under Node with another walking cap (scripts/walking_cap.py web): node scripts/walking_cap_web.mjs
// <a copy of the exported site> <minutes>. env POINTS: a JSON file of [lat, lon], the first one Châtelet. Each click starts with
// no street in memory, so what it reads is what it needs: files, bytes (as downloaded), street pairs held.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
const [site, cap] = process.argv.slice(2);
const { Engine, streetBlocks } = await import(pathToFileURL(join(site, "engine", "engine.js")).href);
const e = await Engine.create(readFileSync(join(site, "engine", "idf_raptor.simd.wasm")));
const root = join(site, "net"), m = JSON.parse(readFileSync(join(root, "current", "manifest.json")));
m.settings.max_walk_min = +cap;
const ab = b => b.buffer.slice(b.byteOffset, b.byteOffset + b.length);
const read = async (n, size) => e.unbrotli(readFileSync(join(root, n)), size);
const net = await e.network(m, read), tr = await e.transit(m, Object.keys(m.transit).sort()[0], read);
let files = 0, bytes = 0;
const index = new Uint32Array(await read(m.net.index));
const loader = () => streetBlocks(m, index, async b => {
  const f = readFileSync(join(root, `${m.net.blocks}${b}.brotli`));
  files++; bytes += f.length;
  return ab(f);
}, async x => e.unbrotli(x));
const before = e.memoryBytes(), rows = [];
for (const [la, lo] of JSON.parse(readFileSync(process.env.POINTS, "utf8"))) {
  e.resetStreets(net);
  files = 0; bytes = 0;
  const s0 = performance.now();  // the files read and decoded, and the click's walk (kept for travelTimes)
  await e.streets(net, la, lo, loader());
  const s = performance.now() - s0;
  const ms = [];
  for (let k = 0; k < 3; k++) { const t = performance.now(); e.travelTimes(net, tr, la, lo, 8 * 3600, false); ms.push(performance.now() - t); }
  rows.push({ files, mb: bytes / 1e6, pairs: e.streetPairs(net), load_ms: s, click_ms: ms.sort((a, b) => a - b)[1], memory_mb: e.memoryBytes() / 1e6 });
}
const q = (k, p) => { const v = rows.map(r => r[k]).sort((a, b) => a - b); return +v[Math.min(v.length - 1, Math.floor(p * v.length))].toFixed(2); };
console.log(JSON.stringify({ streets_mb_median: q("mb", 0.5), streets_mb_p90: q("mb", 0.9), files_median: q("files", 0.5),
  pairs_median: q("pairs", 0.5), pairs_p90: q("pairs", 0.9), over_250k_pairs_pct: +(100 * rows.filter(r => r.pairs > 250000).length / rows.length).toFixed(1),
  streets_load_ms_median: q("load_ms", 0.5), click_ms_median: q("click_ms", 0.5), click_ms_p90: q("click_ms", 0.9),
  memory_before_mb: +(before / 1e6).toFixed(0), memory_after_chatelet_mb: +rows[0].memory_mb.toFixed(0), memory_max_mb: +q("memory_mb", 1).toFixed(0),
  chatelet: rows[0] }));
