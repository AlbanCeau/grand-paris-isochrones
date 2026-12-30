// The published site's own worker (templates/web/worker.js) in Node, for scripts/detail_identity.py: node
// scripts/detail_identity.mjs <site> <pairs.json> <out.json>. Each pair [{scenario, dep, lat, lon, off, cell}] is asked as
// the page asks it: the click's map, the trip detail's panel, then the walks of each different journey. Writes the answers,
// each one's milliseconds, and the bytes read from the site before and after the panel first opens on a network.
import { readFileSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const [site, pairsPath, outPath] = process.argv.slice(2);
const root = resolve(site), calls = new Map(), read = [];
let next = 0;
globalThis.self = globalThis;
globalThis.onmessage = null;
globalThis.postMessage = d => {
  if (d.progress) return;
  const c = calls.get(d.id);
  calls.delete(d.id);
  d.error ? c.reject(new Error(d.error)) : c.resolve(d);
};
globalThis.fetch = async url => {  // the site's files, as any host serves them
  let b;
  try { b = readFileSync(fileURLToPath(new URL(String(url).split("?")[0]))); } catch (e) { return new Response("", { status: 404 }); }
  read.push([fileURLToPath(String(url).split("?")[0]).slice(root.length + 1), b.length]);
  return new Response(b);
};
const low = process.env.LOW ? "?low=1" : "", timetable = !!process.env.TIMED;  // TIMED: departures timed to the timetable
await import(pathToFileURL(join(root, "engine", "worker.js")).href + low);
const call = (op, args) => new Promise((resolve, reject) => {
  const id = ++next;
  calls.set(id, { resolve, reject });
  globalThis.onmessage({ data: { id, op, args } });
});
const timed = async (op, args) => {
  const t = performance.now(), from = read.length, r = await call(op, args), ms = performance.now() - t;
  return { result: r.result, ms, mem: r.mem, files: read.slice(from) };
};
const out = [];
for (const p of JSON.parse(readFileSync(pairsPath, "utf8"))) {
  const click = { lat: p.lat, lon: p.lon, dep: p.dep, scenario: p.scenario, ref: "current", baseline: false, off: p.off, step: 60, timed: timetable };
  const tt = await timed("tt", click);
  const walked = tt.result.meta.walks ? (await call("walks", click)).result : null;  // as the page asks after the first drawing
  const minute = (walked?.body || tt.result.body)[p.cell];
  const detail = await timed("detail", { lat: p.lat, lon: p.lon, dep: p.dep, scenario: p.scenario, cell: p.cell, off: p.off, timed: timetable });
  const walks = {};
  for (const r of detail.result) {
    if (r.minutes === null) continue;
    const stops = r.legs.map(l => [l.from_stop, l.to_stop]), key = JSON.stringify([stops[0]?.[0], stops.at(-1)?.[1], stops.length]);
    walks[key] ??= { stops, ...(await timed("journey", { lat: p.lat, lon: p.lon, scenario: p.scenario, cell: p.cell, stops })) };
  }
  const kb = files => files.reduce((a, f) => a + f[1], 0) / 1e3;
  const again = await timed("detail", { lat: p.lat, lon: p.lon, dep: p.dep, scenario: p.scenario, cell: p.cell, off: p.off, timed: timetable });
  out.push({ minute, routes: detail.result, walks: Object.values(walks).map(w => ({ stops: w.stops, answer: w.result, ms: w.ms, kb: kb(w.files), mem: w.mem })),
             click_ms: tt.ms, detail_ms: detail.ms, again_ms: again.ms, detail_kb: kb(detail.files), mem_click: tt.mem, mem_detail: detail.mem });
}
writeFileSync(outPath, JSON.stringify(out));
process.exit(0);
