// ---------- hover ----------
const info = document.getElementById("info");
let hovered = null, hoverLast = null;  // hoverLast: the pointer's last place over the map
// The live page's cell under a point, from the lattice (the grid source holds no polygons there: 20-map.js): as a
// feature of the grid source would be (id: its place in DATA.grid, properties p, j, pd, jd, c), or undefined.
let gridOf = null;  // live cell -> its place in DATA.grid (-1: neither residents nor jobs)
function cellAt(lngLat) {
  const k = typeof gridAt === "function" ? gridAt(lngLat) : null;
  if (k === null) return undefined;
  const g = DATA.grid;
  if (!gridOf) { gridOf = new Int32Array(LIVE.n_cells + 1).fill(-1); g.cell.forEach((c, f) => gridOf[c] = f); }
  const f = gridOf[k];
  if (f < 0) return undefined;
  const km2 = (g.size / 1000) ** 2;
  return { id: f, properties: { p: g.pop[f], j: g.jobs[f], pd: g.pop[f] / km2, jd: g.jobs[f] / km2, c: g.com[f] } };
}
// The hovered cell darkened. The live page: an element over the map's canvas. As a source of the map's, each cell the
// pointer entered had MapLibre draw the whole map again, ~55 times a second while it moved: half a core, as much as a pan
// (2026-12-30). Else the grid's feature state.
let hoverMark = null;
function hoverCell(f) {
  if (!DATA.live || gridFilled) {
    if (hovered !== null && hovered !== f) map.setFeatureState({ source: "grid", id: hovered }, { hover: false });
    if (f !== null) map.setFeatureState({ source: "grid", id: f }, { hover: true });
    hovered = f;
    return;
  }
  hovered = f;
  if (!hoverMark) {
    if (f === null) return;
    map.getCanvas().insertAdjacentHTML("afterend", `<svg class="hover-cell" width="1" height="1"><polygon/></svg>`);
    hoverMark = map.getCanvas().nextElementSibling;
    map.on("move", hoverPlace);
  }
  hoverMark.style.display = f === null ? "none" : "";
  if (f !== null) hoverMark.style.opacity = hoverShade(DATA.grid.cell[f]);
  hoverPlace();
}
function hoverPlace() {  // where the map shows the cell now
  if (hovered === null || gridFilled) return;
  const ring = cellRing(DATA.grid, hovered).slice(0, 4).map(c => map.project(c)), o = ring[0];
  hoverMark.style.transform = `translate(${o.x}px,${o.y}px)`;
  hoverMark.firstElementChild.setAttribute("points", ring.map(p => `${p.x - o.x},${p.y - o.y}`).join(" "));
}
// How dark: a quarter, less what the map's colours (60-smooth.js) would hide of it if it were under them, as a layer is.
function hoverShade(k) {
  let seen = 1;
  for (const [id, m] of [["live-tt", live], ["stat", stat]])
    if (m.col && visibleLayers([id]).length)
      seen *= 1 - (m.col[k] >>> 24) / 255 * (smooth.layers[id]?.opacity ?? 0.85) * zoomFade(map.getZoom());
  return 0.25 * seen;
}
function clearHover() {
  clearTimeout(hoverTimer); hoverTimer = null;  // the pointer left: not drawn again for where it was
  hoverCell(null);
  hoverLast = null; infoHtml = null; info.style.display = "none";
}
// After the map's data changes under a still pointer (a new isochrone, finer tiles, another network or
// colouring), the panel is rebuilt there: without it, it kept the old map's figures until the pointer moved.
function hoverRefresh() {
  if (hoverLast && !live.dragging) map.fire("mousemove", { point: hoverLast.point, lngLat: map.unproject(hoverLast.point) });
}
const badge = (name, color, text) => `<span class="badge" style="background:${color};color:${text}">${name}</span>`;
const lineColor = Object.fromEntries(DATA.line_colors.map(l => [l.name, l]));
const visibleLayers = ids => ids.filter(id => map.getLayer(id) && map.getLayoutProperty(id, "visibility") !== "none");

// The pointer's moves read HOVER_MS apart at most, the last one always. An event of the page's own (a tap's card,
// hoverRefresh: no originalEvent) at once: what it shows is read just after.
const HOVER_MS = 50;
let hoverTimer = null, hoverAt = 0, hoverNext = null;
map.on("mousemove", e => {
  const wait = e.originalEvent ? hoverAt + HOVER_MS - performance.now() : 0;
  hoverNext = e;
  if (wait <= 0) hoverShow(e);
  else hoverTimer ??= setTimeout(() => hoverShow(hoverNext), wait);
});
let infoHtml = null;  // what the panel holds: written, and its size measured, only when it changes
function hoverShow(e) {
  clearTimeout(hoverTimer); hoverTimer = null;
  hoverAt = performance.now();
  if (live.dragging) return;  // dragging the origin (40-live.js)
  live.hoverLngLat = e.lngLat;  // the finer map's point under the pointer (liveTimeText)
  hoverLast = { point: e.point };
  const hitbox = [[e.point.x - 4, e.point.y - 4], [e.point.x + 4, e.point.y + 4]];
  const mk = map.queryRenderedFeatures(hitbox, { layers: visibleLayers(MARKER_LAYERS) })[0];
  const st = map.queryRenderedFeatures(hitbox, { layers: visibleLayers(["stations"]) })[0];
  const ln = st ? null : map.queryRenderedFeatures(hitbox, { layers: visibleLayers(["lines-metro", "lines-rer", "lines-transilien", "lines-tram"]) });
  const cell = DATA.live && !gridFilled ? cellAt(e.lngLat) : map.queryRenderedFeatures(e.point, { layers: ["grid-hit"] })[0];
  hoverCell(cell ? cell.id : null);

  let html = "";
  if (mk) {
    const p = mk.properties;
    html += `<div class="title">${p.name}</div>${p.lines.split(" | ").map(l => `<div>${l}</div>`).join("")}` +
            (DATA.live ? L`<div class="k" style="margin-top:4px">Click for its isochrone</div>` : "");
  } else if (st) {
    const p = st.properties;
    html += `<div class="title">${p.name}</div><div>${p.lines.split(" · ").map(n => {
      const l = lineColor[n] || { color: "#777", text_color: "#fff" }; return badge(n, l.color, l.text_color); }).join("")}</div>`;
  } else if (ln && ln.length) {
    const names = [...new Map(ln.map(f => [f.properties.name, f.properties])).values()];
    html += `<div class="title">${names.map(p => badge(p.name, p.color, p.text_color)).join("")}</div>`;
  }
  if (cell) {
    const p = cell.properties;  // no commune name: the map's labels give it (the user)
    let tt = DATA.grid.tt ? DATA.grid.tt[cell.id] : null, ttText = null;
    if (DATA.live && live.tt && stat.tab === "iso") ttText = liveTimeText(DATA.grid.cell[cell.id]);
    const extra = DATA.live ? statHover(DATA.grid.cell[cell.id]) : "";
    const rows = `${stat.tab === "pop" ? `<tr><td class="k">${tr("Residents")}</td><td>${fmt(p.p)}</td><td style="width:90px">${fmt(p.pd)} /km²</td></tr>` : ""}
      ${stat.tab === "jobs" ? `<tr><td class="k">${tr("Jobs")}</td><td>${fmt(p.j)}</td><td style="width:90px">${fmt(p.jd)} /km²</td></tr>` : ""}
      ${ttText !== null ? (DATA.live && speedMode() ? L`<tr><td class="k">Speed</td><td colspan="2">${ttText}</td></tr>`
                                                    : `<tr><td colspan="3" class="tt">${ttText}</td></tr>`) + routeRow(DATA.grid.cell[cell.id])
        : tt !== null ? `<tr><td colspan="3" class="tt">${tt >= 0 ? tt + " min" : tr("not reachable")}</td></tr>` : ""}${extra}`;
    if (rows.trim()) html += `${html ? '<div style="height:8px"></div>' : ""}<table>${rows}</table>`;  // nothing to say: no box
  } else if (!html) {
    const band = map.queryRenderedFeatures(e.point, { layers: visibleLayers(["iso-fill"]) })[0];
    if (band) html = `<div class="title">${band.properties.label}</div>`;
    const k = DATA.live && stat.tab === "iso" && live.tt ? gridAt(e.lngLat) : null;
    if (!html && k !== null) html = `<div class="title">${liveTimeText(k)}</div><table>${routeRow(k)}</table>`;
    if (!html && DATA.live && stat.tab !== "iso") {  // cells with neither residents nor jobs
      const k = gridAt(e.lngLat), extra = k === null ? "" : statHover(k);
      if (extra) html = L`<div class="title">No residents or jobs</div><table>${extra}</table>`;
    }
  }
  info.style.display = html ? "block" : "none";
  if (html !== infoHtml) { info.innerHTML = infoHtml = html; fitInfo(); }
  if (PHONE_MQ.matches) { cardActions(e.lngLat); infoHtml = null; }  // the card's buttons (97-mobile.js): at phone width now, not at load
  const onOrigin = stat.tab === "iso" && live.origin && map.getLayer("live-origin") &&
    map.queryRenderedFeatures(hitbox, { layers: ["live-origin"] }).length;
  map.getCanvas().style.cursor = onOrigin ? "grab" : mk || st || (ln && ln.length) ? "pointer" : "";
}
// a phone imitates the mouse after a tap: a tap on the card "leaves" the map, which mustn't close the card under the finger
map.on("mouseout", () => { if (!PHONE_MQ.matches) clearHover(); });
