// The trip detail's graph (templates/map/41-detail.js detailChart) in Node, for tests/test_detail_chart.py: departures' minutes in, what is
// drawn out (12.5: 12 min 30 s). One JSON line per case of argv[2]. `start` and `at`: departures timed to the timetable, at their own minutes.
import { readFileSync } from "node:fs";
import vm from "node:vm";

const src = readFileSync(new URL("../../src/idf_transit/templates/map/41-detail.js", import.meta.url), "utf8");
const part = (from, to) => src.slice(src.indexOf(from), src.indexOf(to));  // the graph and what it reads, without the page
const ctx = vm.createContext({ L: (s, ...v) => String.raw(s, ...v), tr: s => s });
vm.runInContext(part("const hms", "function detailBox") + part("const mapMinutes", "// The hour in a few words") + part("const SWINGS", "// Under the pointer") +
  "Object.assign(globalThis, { detailChart, chartAxis });", ctx);
for (const { minutes, map, start, at } of JSON.parse(process.argv[2])) {
  const rs = minutes.map((m, i) => ({ departure: at ? at[i] || "08:00" : `08:${String(i).padStart(2, "0")}`, minutes: m === null ? null : Math.floor(m), counted_s: m === null ? undefined : Math.round(m * 60), map: i === map, walk_only: !!at && !at[i] }));
  const axis = ctx.chartAxis(rs, start), h = ctx.detailChart(rs, axis), text = [...h.matchAll(/<text[^>]*>([^<]*)</g)].map(m => m[1]);
  const bars = [...h.matchAll(/<rect class="dep(?: even)?" data-i="(\d+)" x="[^"]*" y="([^"]*)" width="[^"]*" height="([^"]*)"/g)].map(m => [+m[1], +m[2], +(+m[2] + +m[3]).toFixed(1)]);
  const median = +h.match(/<line class="mid"[^>]*y1="([^"]*)"/)?.[1];
  console.log(JSON.stringify({ empty: h === "", text, bars, median, none: (h.match(/class="none"/g) || []).length, label: h.match(/aria-label="([^"]*)"/)?.[1], slots: axis.n, at: axis.at }));
}
