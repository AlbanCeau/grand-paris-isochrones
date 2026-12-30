"""Histograms of scripts/gpe_pairs.py as one self-contained page.

    uv run python scripts/gpe_pairs_html.py   # -> outputs/gpe_pairs/histograms.html

For each weighting (residents x residents, residents x jobs): travel times on
the current network and with the complete Grand Paris Express (5-minute bins),
and the time gained per pair; a menu switches between Paris + petite couronne
and the petite couronne without Paris. A table view lists every number.
"""

from __future__ import annotations

import json

import numpy as np

from idf_transit.config import OUTPUTS

BIN = 5
SCENARIO = "gpe2031"


def area_data(d: dict) -> dict:
    out = {"cells": d["cells"], "residents": d["residents"], "jobs": d["jobs"], "weights": {}}
    for w, v in d["weights"].items():
        h = {n: np.array(v["hist"][n]) for n in ("current", SCENARIO)}
        bins = {n: [round(float(x[i:i + BIN].sum()) * 100, 3) for i in range(0, 120, BIN)] for n, x in h.items()}
        over = {n: round(float(x[120:].sum()) * 100, 3) for n, x in h.items()}  # 120 min and beyond, unreached
        g = v["gain"][SCENARIO]
        share = np.array(g["share"]) * 100
        gain = {"lt0": round(float(share[:60].sum()), 3), "0": round(float(share[60]), 3)}
        edges = [(1, 4), (5, 9), (10, 14), (15, 19), (20, 29), (30, 120)]  # the live map's classes
        gain["bins"] = [[f"{a}–{b}" if b < 120 else f"{a}+", round(float(share[60 + a:60 + b + 1].sum()), 3)]
                        for a, b in edges]
        out["weights"][w] = {"bins": bins, "over": over, "gain": gain,
                             "summary": {n: v["summary"][n] for n in ("current", SCENARIO)}}
    return out


PAGE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Grand Paris Express: travel times between places</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
.viz-root { color-scheme: light; --surface-1: #ffffff; --surface-2: #f6f6f4; --text-primary: #191919;
  --text-secondary: #666666; --grid: #e6e6e6; --series-1: #257de0; --series-2: #f47230; }
@media (prefers-color-scheme: dark) { :root:where(:not([data-theme="light"])) .viz-root { color-scheme: dark;
  --surface-1: #191919; --surface-2: #222220; --text-primary: #efefef; --text-secondary: #9c9c9c; --grid: #333333;
  --series-1: #338ced; --series-2: #e76624; } }
:root[data-theme="dark"] .viz-root { color-scheme: dark; --surface-1: #191919; --surface-2: #222220;
  --text-primary: #efefef; --text-secondary: #9c9c9c; --grid: #333333; --series-1: #338ced; --series-2: #e76624; }
body { margin: 0; }
.viz-root { background: var(--surface-1); color: var(--text-primary); min-height: 100vh;
  font: 14px/1.45 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; padding: 24px 28px 40px; box-sizing: border-box; }
h1 { font-size: 20px; margin: 0 0 4px; } h2 { font-size: 15px; margin: 0 0 2px; }
.sub { color: var(--text-secondary); max-width: 920px; margin: 0 0 14px; }
.controls { display: flex; gap: 16px; align-items: center; margin: 0 0 18px; flex-wrap: wrap; }
select, button { font: inherit; color: var(--text-primary); background: var(--surface-2); border: 1px solid var(--grid);
  border-radius: 6px; padding: 4px 8px; }
.grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(460px, 1fr)); gap: 28px 36px; }
.card { min-width: 0; }
.tiles { display: flex; gap: 22px; margin: 6px 0 4px; flex-wrap: wrap; }
.tile b { display: block; font-size: 22px; font-variant-numeric: tabular-nums; }
.tile span { color: var(--text-secondary); font-size: 12px; }
.legend { display: flex; gap: 16px; font-size: 12px; color: var(--text-secondary); margin: 6px 0 0; }
.legend i { display: inline-block; width: 12px; height: 12px; border-radius: 3px; vertical-align: -2px; margin-right: 5px; }
svg { display: block; width: 100%; height: auto; overflow: visible; }
svg text { fill: var(--text-secondary); font-size: 11px; font-variant-numeric: tabular-nums; }
.note { color: var(--text-secondary); font-size: 12px; margin-top: 4px; }
#tip { position: fixed; pointer-events: none; background: var(--surface-1); color: var(--text-primary);
  border: 1px solid var(--grid); border-radius: 6px; padding: 6px 9px; font-size: 12px; box-shadow: 0 2px 8px rgba(0,0,0,.15);
  display: none; font-variant-numeric: tabular-nums; white-space: nowrap; }
table { border-collapse: collapse; font-variant-numeric: tabular-nums; font-size: 12px; margin-top: 8px; }
th, td { padding: 3px 10px; text-align: right; border-bottom: 1px solid var(--grid); }
th:first-child, td:first-child { text-align: left; }
th { color: var(--text-secondary); font-weight: 500; }
</style></head>
<body><div class="viz-root">
<h1>What the Grand Paris Express does for travel between places</h1>
<p class="sub">Every ordered pair of 200 m cells with residents or jobs, weighted by the product of residents at both ends
(people ↔ people) or by residents at the origin × jobs at the destination (home → work). Door-to-door transit and walking,
median over departures 08:00–09:00 on a Tuesday; current network vs the complete Grand Paris Express (2031, L15 as a ring).
Bars: share of weighted pairs in each 5-minute travel-time bin.</p>
<div class="controls"><label>Area <select id="area"></select></label>
<button id="toggle">Table view</button></div>
<div id="charts" class="grid"></div>
<div id="tables" style="display:none"></div>
<div id="tip"></div>
</div>
<script>
const DATA = __DATA__;
const NAMES = { current: "Current network", gpe2031: "Grand Paris Express (2031)" };
const WEIGHTS = { pop_pop: "Residents × residents", pop_jobs: "Residents × jobs (home → work)" };
const AREAS = { paris_pc: "Paris + petite couronne (75, 92, 93, 94)", pc_without_paris: "Petite couronne without Paris (92, 93, 94)" };
const sel = document.getElementById("area"), tip = document.getElementById("tip");
for (const a of Object.keys(DATA)) sel.add(new Option(AREAS[a], a));
const fmtM = n => (n / 1e6).toFixed(2) + " M";
const pct = v => v.toFixed(1) + "%";
function showTip(e, html) { tip.innerHTML = html; tip.style.display = "block";
  tip.style.left = Math.min(e.clientX + 14, innerWidth - tip.offsetWidth - 8) + "px"; tip.style.top = (e.clientY + 14) + "px"; }
const hideTip = () => tip.style.display = "none";
const NS = "http://www.w3.org/2000/svg";
function el(tag, attrs, parent) { const x = document.createElementNS(NS, tag); for (const k in attrs) x.setAttribute(k, attrs[k]);
  parent && parent.appendChild(x); return x; }
// a rounded-top bar anchored to the baseline (4 px data end)
function bar(g, x, y, w, h, fill) {
  const r = Math.min(4, w / 2, h);
  el("path", { d: `M${x},${y + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h}Z`, fill }, g);
}
function axisY(svg, P, W, H, max, step) {
  for (let v = 0; v <= max + 1e-9; v += step) {
    const y = P.t + H - v / max * H;
    el("line", { x1: P.l, x2: P.l + W, y1: y, y2: y, stroke: "var(--grid)", "stroke-width": 1 }, svg);
    el("text", { x: P.l - 6, y: y + 4, "text-anchor": "end" }, svg).textContent = v + "%";
  }
}
function niceMax(m) { const s = m > 12 ? 5 : m > 6 ? 2 : 1; return { max: Math.ceil(m / s) * s, step: s }; }
function histogram(card, w) {
  const vw = 560, vh = 250, P = { l: 40, r: 8, t: 10, b: 34 }, W = vw - P.l - P.r, H = vh - P.t - P.b;
  const svg = el("svg", { viewBox: `0 0 ${vw} ${vh}`, role: "img", "aria-label": `${WEIGHTS[w.key]} travel-time histogram` }, card);
  const cur = w.bins.current, gpe = w.bins.gpe2031, n = cur.length;
  const { max, step } = niceMax(Math.max(...cur, ...gpe));
  axisY(svg, P, W, H, max, step);
  const slot = W / n, bw = (slot - 2 - 4) / 2;  // two bars per bin, 2 px gap between them, 4 px between bins
  for (let i = 0; i < n; i++) {
    const x0 = P.l + i * slot + 2;
    const g = el("g", {}, svg);
    [[cur[i], "var(--series-1)"], [gpe[i], "var(--series-2)"]].forEach(([v, c], k) =>
      bar(g, x0 + k * (bw + 2), P.t + H - v / max * H, bw, v / max * H, c));
    const hit = el("rect", { x: P.l + i * slot, y: P.t, width: slot, height: H, fill: "transparent" }, svg);
    const lo = i * 5, d = gpe[i] - cur[i];
    hit.addEventListener("mousemove", e => showTip(e, `<b>${lo}–${lo + 5} min</b><br>` +
      `<span style="color:var(--series-1)">■</span> Current ${pct(cur[i])}<br>` +
      `<span style="color:var(--series-2)">■</span> GPE 2031 ${pct(gpe[i])} (${d >= 0 ? "+" : "−"}${Math.abs(d).toFixed(1)} pts)`));
    hit.addEventListener("mouseleave", hideTip);
    if (i % 2 === 0) el("text", { x: P.l + i * slot, y: P.t + H + 14, "text-anchor": "middle" }, svg).textContent = lo;
  }
  el("text", { x: P.l + W, y: P.t + H + 14, "text-anchor": "middle" }, svg).textContent = 120;
  el("line", { x1: P.l, x2: P.l + W, y1: P.t + H, y2: P.t + H, stroke: "var(--text-secondary)", "stroke-width": 1 }, svg);
  el("text", { x: P.l + W / 2, y: vh - 4, "text-anchor": "middle" }, svg).textContent = "door-to-door travel time (minutes)";
}
function gainChart(card, w) {
  const vw = 560, vh = 160, P = { l: 40, r: 8, t: 20, b: 32 }, W = vw - P.l - P.r, H = vh - P.t - P.b;
  const svg = el("svg", { viewBox: `0 0 ${vw} ${vh}`, role: "img", "aria-label": "time gained histogram" }, card);
  const items = [["no gain", w.gain["0"]], ...w.gain.bins];
  const { max, step } = niceMax(Math.max(...items.map(x => x[1])));
  axisY(svg, P, W, H, max, step * (max > 20 ? 2 : 1));
  const slot = W / items.length, bw = slot - 6;
  items.forEach(([label, v], i) => {
    const x = P.l + i * slot + 3;
    bar(svg, x, P.t + H - v / max * H, bw, v / max * H, i === 0 ? "var(--grid)" : "var(--series-2)");
    el("text", { x: x + bw / 2, y: P.t + H - v / max * H - 4, "text-anchor": "middle" }, svg).textContent = pct(v);
    el("text", { x: x + bw / 2, y: P.t + H + 14, "text-anchor": "middle" }, svg).textContent = label;
    const hit = el("rect", { x: P.l + i * slot, y: P.t, width: slot, height: H, fill: "transparent" }, svg);
    hit.addEventListener("mousemove", e => showTip(e, `<b>${i ? label + " min faster" : "Same time"}</b><br>${pct(v)} of weighted pairs`));
    hit.addEventListener("mouseleave", hideTip);
  });
  el("line", { x1: P.l, x2: P.l + W, y1: P.t + H, y2: P.t + H, stroke: "var(--text-secondary)", "stroke-width": 1 }, svg);
  el("text", { x: P.l + W / 2, y: vh - 2, "text-anchor": "middle" }, svg).textContent = "minutes gained with the GPE, per pair";
}
function render() {
  const A = DATA[sel.value], charts = document.getElementById("charts"), tables = document.getElementById("tables");
  charts.innerHTML = ""; tables.innerHTML = "";
  for (const key of ["pop_pop", "pop_jobs"]) {
    const w = { key, ...A.weights[key] }, s = w.summary, c = s.current, g = s.gpe2031;
    const card = document.createElement("div"); card.className = "card"; charts.appendChild(card);
    card.innerHTML = `<h2>${WEIGHTS[key]}</h2>
      <div class="tiles">
        <div class="tile"><b>${c.mean_min_reached.toFixed(1)} → ${g.mean_min_reached.toFixed(1)} min</b><span>weighted mean travel time (${(g.mean_min_reached - c.mean_min_reached).toFixed(1)} min)</span></div>
        <div class="tile"><b>${Math.round(100 * c.share_within_60)}% → ${Math.round(100 * g.share_within_60)}%</b><span>of pairs within 60 min</span></div>
        <div class="tile"><b>${Math.round(100 * g.share_faster)}%</b><span>of pairs faster · ${Math.round(100 * g.share_gain_10min_plus)}% by 10 min or more</span></div>
      </div>
      <div class="legend"><span><i style="background:var(--series-1)"></i>${NAMES.current}</span>
        <span><i style="background:var(--series-2)"></i>${NAMES.gpe2031}</span></div>`;
    histogram(card, w);
    const note = document.createElement("div"); note.className = "note";
    note.textContent = `Beyond 120 min or not reachable: ${pct(w.over.current)} now, ${pct(w.over.gpe2031)} with the GPE. Slower with the GPE: ${pct(w.gain.lt0)}.`;
    card.appendChild(note);
    gainChart(card, w);
    // table view
    const rows = w.bins.current.map((v, i) => `<tr><td>${i * 5}–${i * 5 + 5} min</td><td>${pct(v)}</td><td>${pct(w.bins.gpe2031[i])}</td></tr>`).join("");
    const sum = k => `<tr><td>${k.replace(/_/g, " ")}</td><td>${c[k]}</td><td>${g[k]}</td></tr>`;
    tables.innerHTML += `<h2 style="margin-top:16px">${WEIGHTS[key]}</h2><table><tr><th>Travel time</th><th>${NAMES.current}</th><th>${NAMES.gpe2031}</th></tr>${rows}
      <tr><td>120+ / not reachable</td><td>${pct(w.over.current)}</td><td>${pct(w.over.gpe2031)}</td></tr>
      ${["mean_min_reached", "median_min", "share_within_30", "share_within_45", "share_within_60", "share_within_90", "share_unreached"].map(sum).join("")}</table>
      <table><tr><th>Minutes gained</th><th>Share of pairs</th></tr><tr><td>slower</td><td>${pct(w.gain.lt0)}</td></tr><tr><td>0</td><td>${pct(w.gain["0"])}</td></tr>
      ${w.gain.bins.map(([l, v]) => `<tr><td>${l}</td><td>${pct(v)}</td></tr>`).join("")}</table>`;
  }
  const sub = document.createElement("p"); sub.className = "note"; sub.style.gridColumn = "1 / -1";
  sub.textContent = `${A.cells.toLocaleString("en")} cells, ${fmtM(A.residents)} residents, ${fmtM(A.jobs)} jobs; pairs of a cell with itself left out.`;
  charts.appendChild(sub);
}
sel.addEventListener("change", render);
document.getElementById("toggle").addEventListener("click", e => {
  const t = document.getElementById("tables"), c = document.getElementById("charts"), show = t.style.display === "none";
  t.style.display = show ? "" : "none"; c.style.display = show ? "none" : ""; e.target.textContent = show ? "Chart view" : "Table view";
});
render();
</script></body></html>
"""


def main() -> None:
    d = OUTPUTS / "gpe_pairs"
    data = {a: area_data(json.loads((d / f"{a}.json").read_text())) for a in ("paris_pc", "pc_without_paris")
            if (d / f"{a}.json").exists()}
    out = d / "histograms.html"
    out.write_text(PAGE.replace("__DATA__", json.dumps(data)))
    print(out)


if __name__ == "__main__":
    main()
