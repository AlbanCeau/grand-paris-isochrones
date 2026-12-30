// ---------- palettes (single-hue sequential, light → dark) ----------
const RAMPS = {
  pop:  { colors: ["#cce3fd","#9dc8f7","#6aabf1","#338ced","#2370cd","#1757ac","#0e3d7e"],
          breaks: [300, 600, 1250, 2500, 5000, 10000], unit: tr("residents per km²") },  // darkest from 10k (the user)
  jobs: { colors: ["#fde3d1","#fbc4a2","#f8a273","#f47f45","#e0611f","#b44a14","#82340d"],
          breaks: [250, 1000, 2500, 7500, 20000, 60000], unit: tr("jobs per km²") },
};
// matplotlib's RdPu, reversed (short = dark), sampled at 1.0 .. 0.2: its lightest fifth is too close to the base map
const ISO_COLORS = ["#49006a","#7d0177","#b40881","#e23e99","#f877a6","#fbacb9","#fcd0cc"];
const isoColor = (k, n) => ISO_COLORS[Math.round(k * (ISO_COLORS.length - 1) / Math.max(n - 1, 1))];
const fmt = n => Math.round(n).toLocaleString(LOCALE);
// A colour scale: its colours, and under each edge between two of them the number that separates them. The last colour has a number at its
// end only when it is bounded: "3.2M" is under the last edge when the darkest colour is 3.2M and over. `id`: "live-", "reach-" or "".
const edgeLabels = (colors, labels) => Array.from({ length: colors.length + 1 }, (_, k) => labels[k] ?? "");
function scaleInto(id, colors, labels) {
  document.getElementById(`${id}ramp`).innerHTML = colors.map(c => `<i style="background:${c}"></i>`).join("");
  document.getElementById(`${id}ticks`).innerHTML = edgeLabels(colors, labels).map(t => `<span>${t}</span>`).join("");
}
const short = n => n >= 1e6 ? dec(+(n/1e6).toFixed(n >= 1e7 ? 0 : 1)) + "M" : n >= 1e3 ? dec(+(n/1e3).toFixed(n >= 1e4 ? 0 : 1)) + "k" : String(n);

