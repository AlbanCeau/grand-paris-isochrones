// ---------- the map as an image (computers; ticket #59) ----------
// "Export the map (PNG)" saves the map as shown with a band below it: what the map shows in words (the tab, the
// origin, the network, the day and departure, the rider), the colour scale or keys in force, the lines drawn, the
// sources as the panel credits them, the basemap's attribution, the site, its version, the date, and a QR code of the link
// to that same map (mapLink). All of it is read from the
// page at the time of the click (the panel's own texts and scales, already in the page's language), drawn on a 2D
// canvas and given back once saved: nothing is held, and nothing runs, until the button is pressed (ticket #41).
// The map itself: MapLibre's WebGL canvas read in its "render" event (its picture is still there then, without
// preserveDrawingBuffer), with the hatch's overlay (40-live.js) when it shows.
const EXPORT_SITE = "transports.albanceau.com", EXPORT_CONTACT = "contact@albanceau.com";
const exportShown = el => {  // displayed (a hidden panel still counts: its scales are pinned over the map)
  if (!el) return false;
  for (let e = el; e && e !== document.body; e = e.parentElement) {
    if (getComputedStyle(e).display === "none") return false;
    if (e !== el && e.tagName === "DETAILS" && !e.open) return false;  // in a closed drawer
  }
  return true;
};
// an element's text (textContent: innerText leaves out a hidden panel's), its <br> as new lines when asked
const exportText = (el, lines = false) => {
  if (!el) return "";
  if (!lines) return (el.textContent || "").replace(/\s+/g, " ").trim();
  const c = el.cloneNode(true);
  c.querySelectorAll("br").forEach(b => b.replaceWith("\u2028"));  // (the source's own line breaks are spaces)
  return (c.textContent || "").split("\u2028").map(l => l.replace(/\s+/g, " ").trim()).filter(Boolean);
};
const exportPick = id => exportText(document.getElementById(id)?.selectedOptions?.[0]);
const exportCoords = o => `${dec(o.lat.toFixed(5))}° N, ${dec(o.lng.toFixed(5))}° E`;
function exportPlace(o) {  // the origin in words: the address chosen, else the nearest station within 1 km, else its coordinates
  if (dash.label && sameLngLat(dash.origin, o)) return dash.label;
  const k = Math.cos(o.lat * Math.PI / 180);
  let best = null, bd = 1000;
  for (const f of (stat.lines || {})[scenario()]?.features || []) {
    if (f.properties.kind !== "station" || f.geometry?.type !== "Point") continue;
    const [lng, lat] = f.geometry.coordinates;
    const d = 111320 * Math.hypot((lng - o.lng) * k, lat - o.lat);
    if (d < bd) { bd = d; best = f.properties.name; }
  }
  return best ? L`near ${best}` : exportCoords(o);
}
function exportNetwork() {
  const o = document.getElementById("scenario").selectedOptions[0];
  return o?.dataset?.label ? scenarioLabel() : exportText(o) || tr("Current network");
}
// what the map shows, in words: a title and a few lines
function exportFacts() {
  const tab = stat.tab, lines = [];
  let title, coords = "";  // coords: the origin's, in small type under a title that names it
  if (tab === "iso") {
    title = live.origin ? L`Isochrone from ${exportPlace(live.origin)}` : tr("Isochrone (no origin chosen)");
    if (live.origin && !title.includes(exportCoords(live.origin))) coords = exportCoords(live.origin);
    // the colouring in force: a comparison (Show) when it applies (gainMode), else the "Colour by" menu's
    const how = [gainMode() ? exportPick("live-mode") : L`Colour by ${exportPick("live-color").toLowerCase()}`];
    how.push(L`up to ${live.cut} min`);
    lines.push(how.join(", "));
  } else if (tab === "city") {
    title = exportText(document.getElementById("city-title"));
    lines.push(L`Every pair within ${cityMinutes()} min` + (document.getElementById("city-mode").options.length > 1 ? `, ${exportPick("city-mode")}` : ""));
  } else {
    title = exportText(document.getElementById("reach-title"));
    lines.push([exportPick("reach-kind"), `${exportText(document.getElementById("reach-cut-k"))} ${exportText(document.getElementById("reach-cut-v"))}`,
                ...(document.getElementById("reach-mode").options.length > 1 ? [exportPick("reach-mode")] : [])].join(", "));
  }
  lines.push(L`Network: ${exportNetwork()}`);
  if (tab === "iso" && live.meta) {
    const day = new Date(LIVE.day + "T12:00").toLocaleDateString(LOCALE, { weekday: "long", day: "numeric", month: "long", year: "numeric" });
    const rider = exportText(document.getElementById(timedOn() ? "live-timed" : "live-untimed").parentElement);
    lines.push(L`Departure: ${day}, ${exportPick("live-dep")}, median over a 60-min window. Rider: ${rider.toLowerCase()}`);
    if (live.meta.real) lines.push(tr("Delays counted, on average."));
    if (live.meta.off && live.meta.off.length) lines.push(L`Without ${live.meta.off.join(", ")}`);
    const P = live.meta.reach_pop, J = live.meta.reach_jobs, T = LIVE.totals, c = live.cut - 1;
    const BP = live.meta.base_reach_pop, BJ = live.meta.base_reach_jobs;
    if (P && J) lines.push(L`Within ${live.cut} min: ${short1(P[c])} residents (${Math.round(100 * P[c] / T.pop)}%) and ${short1(J[c])} jobs (${Math.round(100 * J[c] / T.jobs)}%)` +
      (BP && BJ ? L`, against ${short1(BP[c])} and ${short1(BJ[c])} (${nameOf(live.meta.ref)})` : ""));
  }
  const meta = tab === "city" ? "city-meta" : tab === "pop" || tab === "jobs" ? "reach-meta" : null;
  if (meta && exportText(document.getElementById(meta))) lines.push(exportText(document.getElementById(meta)));
  const big = tab === "city" ? "city-big" : tab === "pop" || tab === "jobs" ? "reach-big" : null;
  if (big) {
    const figs = [...document.getElementById(big).children].map(d => [...d.children].map(exportText).join(" ")).filter(Boolean);
    if (figs.length) lines.push(figs.join(" · "));
  }
  const density = document.querySelector('input[name="density"]:checked');
  if (density && density.value !== "none") lines.push(L`Density: ${exportText(density.parentElement)} (200 m grid)`);
  return { title, coords, lines };
}
// the scales and keys shown (the panel's own elements: their colours as the browser computed them)
function exportSwatch(i) {
  const cs = getComputedStyle(i), img = cs.backgroundImage || "none";
  const colors = img === "none" ? [] : (img.match(/rgba?\([^)]*\)/g) || []);
  return { color: cs.backgroundColor, opacity: +cs.opacity || 1, hatched: img.startsWith("repeating-linear-gradient"),
           gradient: img.startsWith("linear-gradient") ? colors : null, round: cs.borderRadius === "50%",
           line: i.classList.contains("swatch") };
}
function exportScales() {
  const blocks = [];
  const ramp = (box, title) => {
    if (!exportShown(box)) return;
    const r = box.querySelector(".ramp"), t = box.querySelector(".ticks"), u = [...box.querySelectorAll(".unit")].find(exportShown);
    if (!r || !r.children.length) return;
    blocks.push({ kind: "ramp", title, colors: [...r.children].map(i => getComputedStyle(i).backgroundColor),
                  ticks: t ? [...t.children].map(exportText) : [], unit: u ? exportText(u) : "" });
  };
  const keys = (box, title) => {
    if (!exportShown(box)) return;
    const rows = [...box.querySelectorAll(".key")].filter(exportShown).map(k => {
      const v = k.querySelector(".v"), clone = k.cloneNode(true);
      clone.querySelectorAll(".v, input").forEach(e => e.remove());
      return { sw: [...k.querySelectorAll(":scope > i")].map(exportSwatch), label: exportText(clone), value: v ? exportText(v) : "" };
    });
    const notes = [...box.querySelectorAll(":scope > .unit")].map(u => {  // a picture can't be hovered: those hints out
      const c = u.cloneNode(true);
      c.querySelectorAll(".live-only").forEach(e => e.remove());
      return exportText(c);
    }).filter(Boolean);
    if (rows.length) blocks.push({ kind: "keys", title, rows, notes });
  };
  if (stat.tab === "iso") {
    const time = !speedMode() && !lineMode() && !gainMode();
    ramp(document.getElementById("live-legend"), time ? tr("Travel time, minutes") : exportPick(gainMode() ? "live-mode" : "live-color"));
    if (time && blocks.length) blocks[blocks.length - 1].unit = "";  // its title says it
    if (gainMode() && live.showNew && liveMode() !== "lost" && blocks.length) blocks[blocks.length - 1].unit += " " + L`In blue: newly within ${live.cut} min.`;
    keys(document.getElementById("live-lines"), exportPick("live-color"));
  } else if (stat.tab === "city") keys(document.getElementById("city-keys"), exportText(document.getElementById("city-title")));
  else for (const box of document.querySelectorAll("#reach-section .legend")) ramp(box, exportText(document.getElementById("reach-title")));
  const density = document.querySelector('input[name="density"]:checked')?.value;
  if (density && density !== "none" && RAMPS[density]) {  // its own scale (its drawer may be closed)
    const r = RAMPS[density];
    blocks.push({ kind: "ramp", title: exportText(document.querySelector(`input[name="density"][value="${density}"]`).parentElement),
                  colors: r.colors, ticks: edgeLabels(r.colors, ["0", ...r.breaks.map(short)]), unit: r.unit });
  }
  // the lines drawn: the modes ticked, and a scenario's new lines with their colours
  const drawn = [...document.querySelectorAll("input[data-group]")]
    .filter(b => ["metro", "rer", "transilien", "tram", "bus", "stations"].includes(b.dataset.group) && b.checked)
    .map(b => ({ sw: [...b.parentElement.querySelectorAll(".swatch, .dot")].map(exportSwatch), label: exportText(b.parentElement), value: "" }));
  const seen = new Set(), gpe = ((stat.lines || {})[scenario()]?.features || [])
    .filter(f => f.properties.kind === "line" && f.properties.gpe && !seen.has(f.properties.name) && seen.add(f.properties.name))
    .map(f => ({ sw: [{ color: f.properties.color, opacity: 1 }], label: f.properties.name, value: "" }));
  const metroOn = document.querySelector('input[data-group="metro"]')?.checked;
  if (drawn.length) blocks.push({ kind: "keys", title: tr("Lines drawn"), rows: drawn, notes: [] });
  if (gpe.length && metroOn) blocks.push({ kind: "keys", title: tr("New lines"), rows: gpe, notes: [] });
  return blocks;
}
function exportSources() {
  const note = document.getElementById("sources");
  if (!note) throw new Error("no sources in the panel");  // no picture without its credits
  const out = exportText(note, true);
  out.push(tr("Station entrances: IDFM GTFS and Accès datasets. Boundaries: Etalab, from the IGN's Admin Express."));
  out.push(tr("Method and full sources: the site's About page."));
  const basemap = document.querySelector('input[data-group="basemap"]')?.checked;
  const attrib = exportText(document.querySelector(".maplibregl-ctrl-attrib-inner"));
  if (basemap && attrib) out.push(L`Basemap: ${attrib}`);
  return out;
}
// ---- drawing: each part is laid out twice, once to measure (g.draw false), once to draw ----
function exportWrap(ctx, text, w) {
  const words = text.split(" "), out = [];
  let cur = "";
  for (const wd of words) {
    const t = cur ? `${cur} ${wd}` : wd;
    if (cur && ctx.measureText(t).width > w) { out.push(cur); cur = wd; } else cur = t;
  }
  if (cur) out.push(cur);
  return out;
}
const EXPORT_FONT = getComputedStyle(document.documentElement).fontFamily || "sans-serif";
function exportFont(g, px, weight = 400) { g.ctx.font = `${weight} ${px * g.s}px ${EXPORT_FONT}`; }
function exportPara(g, x, y, w, text, px, color, weight = 400, lh = 1.35) {
  exportFont(g, px, weight);
  const ls = exportWrap(g.ctx, text, w * g.s);
  for (const l of ls) {
    if (g.draw) { g.ctx.fillStyle = color; g.ctx.textBaseline = "top"; g.ctx.textAlign = "left"; g.ctx.fillText(l, x * g.s, y * g.s); }
    y += px * lh;
  }
  return y;
}
function exportSwatchDraw(g, x, y, w, h, sw) {
  if (!g.draw) return;
  const c = g.ctx, X = x * g.s, Y = y * g.s, W = w * g.s, H = h * g.s;
  c.save();
  c.globalAlpha = sw.opacity ?? 1;
  if (sw.round) { c.beginPath(); c.arc(X + W / 2, Y + H / 2, Math.min(W, H) / 2, 0, 2 * Math.PI); c.fillStyle = "#fff"; c.fill();
    c.lineWidth = 1.5 * g.s; c.strokeStyle = "#333"; c.stroke(); c.restore(); return; }
  if (sw.gradient && sw.gradient.length) {
    const gr = c.createLinearGradient(X, 0, X + W, 0);
    sw.gradient.forEach((col, k) => gr.addColorStop(sw.gradient.length > 1 ? k / (sw.gradient.length - 1) : 0, col));
    c.fillStyle = gr;
  } else c.fillStyle = sw.color;
  c.fillRect(X, Y, W, H);
  if (sw.hatched) {  // white "/" stripes, as the map's
    c.beginPath(); c.rect(X, Y, W, H); c.clip();
    c.strokeStyle = "rgba(255,255,255,0.8)"; c.lineWidth = 2 * g.s;
    for (let o = -H; o < W + H; o += 5 * g.s) { c.moveTo(X + o, Y + H); c.lineTo(X + o + H, Y); }
    c.stroke();
  }
  c.restore();
}
function exportBlock(g, x, y, w, b) {
  y = exportPara(g, x, y, w, b.title, 11.5, "#1f1f1f", 600);
  y += 2;
  if (b.kind === "ramp") {
    const rw = Math.min(w, 380), n = b.colors.length, gap = 2, cw = (rw - gap * (n - 1)) / n;
    b.colors.forEach((col, k) => exportSwatchDraw(g, x + k * (cw + gap), y, cw, 10, { color: col }));
    y += 13;
    if (b.ticks.length) {
      exportFont(g, 10.5);
      if (g.draw) {
        g.ctx.fillStyle = "#6b6b6b"; g.ctx.textBaseline = "top";
        b.ticks.forEach((t, k) => {  // as the panel's: under the edges between the colours, the first at the left end, the last at the right
          const m = b.ticks.length > 1 ? k / (b.ticks.length - 1) : 0;
          g.ctx.textAlign = k === 0 ? "left" : k === b.ticks.length - 1 ? "right" : "center";
          g.ctx.fillText(t, (x + m * rw) * g.s, y * g.s);
        });
      }
      y += 14;
    }
    if (b.unit) y = exportPara(g, x, y, w, b.unit, 10.5, "#6b6b6b");
  } else {
    const colW = 185, per = Math.max(1, Math.floor(w / colW)), rowsN = Math.ceil(b.rows.length / per);
    for (let r = 0; r < rowsN; r++) {
      let h = 15;
      for (let c = 0; c < per; c++) {
        const k = r + c * rowsN, row = b.rows[k];  // by columns, top to bottom (the panel's order)
        if (!row) continue;
        const cx = x + c * colW;
        let sx = cx;
        for (const sw of row.sw.length ? row.sw : [{ color: "transparent" }]) {
          const [w0, h0] = sw.round ? [9, 9] : sw.line ? [18, 4] : [12, 12];  // a dot, a line, a square
          exportSwatchDraw(g, sx, y + 1 + (12 - h0) / 2, w0, h0, sw); sx += w0 + 3;
        }
        const label = row.value ? `${row.label}  ${row.value}` : row.label;
        const yy = exportPara(g, sx + 2, y, colW - (sx - cx) - 8, label, 11, "#1f1f1f");
        h = Math.max(h, yy - y);
      }
      y += h + 1;
    }
    for (const n of b.notes) y = exportPara(g, x, y + 2, w, n, 10.5, "#6b6b6b");
  }
  return y + 10;
}
// The link's QR code (94-qr.js), drawn on whole pixels: its modules 3 px wide, its white margin the band's own. Its side
const QR_PX = 3;
function exportQr(g, x, y, qr) {
  const m = Math.round(QR_PX * g.s), side = qr.length * m;
  if (g.draw) {
    g.ctx.fillStyle = "#000000";
    qr.forEach((row, j) => row.forEach((on, i) => { if (on) g.ctx.fillRect(Math.round(x * g.s) + i * m, Math.round(y * g.s) + j * m, m, m); }));
  }
  exportFont(g, 10.5);
  if (g.draw) {
    g.ctx.fillStyle = "#6b6b6b"; g.ctx.textBaseline = "top"; g.ctx.textAlign = "center";
    g.ctx.fillText(tr("Open this map"), Math.round(x * g.s) + side / 2, Math.round(y * g.s) + side + 6 * g.s);
  }
  return side / g.s;
}
function exportBand(g, W, qr) {  // the band under the map, W wide (CSS px); its height
  const pad = 16, two = W >= 760, lw = two ? Math.round((W - 3 * pad) * 0.58) : W - 2 * pad;
  const rx = two ? 2 * pad + lw : pad, rw = two ? W - rx - pad : W - 2 * pad;
  const f = exportFacts();
  let y = pad;
  y = exportPara(g, pad, y, lw, f.title, 16, "#1f1f1f", 700, 1.3) + 2;
  if (f.coords) y = exportPara(g, pad, y, lw, f.coords, 10.5, "#6b6b6b") + 2;
  for (const l of f.lines) y = exportPara(g, pad, y, lw, l, 12, "#333") + 1;
  y += 8;
  for (const b of exportScales()) y = exportBlock(g, pad, y, lw, b);
  let ry = two ? pad : y + 4;
  // the QR code at the top right, the sources beside it, then under it
  const side = qr ? qr.length * Math.round(QR_PX * g.s) / g.s : 0, under = qr ? ry + side + 26 : 0;
  if (qr) exportQr(g, W - pad - side, ry, qr);
  const beside = () => ry < under ? rw - side - pad : rw;
  ry = exportPara(g, rx, ry, beside(), tr("Sources"), 11.5, "#1f1f1f", 600) + 2;
  for (const s of exportSources()) ry = exportPara(g, rx, ry, beside(), s, 10.5, "#555") + 2;
  const when = new Date().toLocaleString(LOCALE, { day: "numeric", month: "long", year: "numeric", hour: "2-digit", minute: "2-digit" });
  // the version (webmap.site_version): the day and the commit of the code the page was made from
  const from = LIVE?.version ? `${EXPORT_CONTACT} · version ${LIVE.version}` : EXPORT_CONTACT;
  ry = exportPara(g, rx, ry + 6, beside(), L`Isochrones Grand Paris Express, a map by Alban Ceau · ${EXPORT_SITE} · ${from} · exported ${when}`, 10.5, "#1f1f1f", 600);
  return Math.max(y, ry, under) + pad - 6;
}
function exportName() {
  const d = new Date(), p = n => String(n).padStart(2, "0");
  const fr = LANG === "fr", tab = stat.tab;
  const parts = [`${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`,
    tab === "iso" ? "isochrone" : tab === "city" ? `${fr ? "ville" : "city"}-${cityMinutes()}min` : tab === "pop" ? (fr ? "habitants" : "residents") : (fr ? "emplois" : "jobs"),
    scenario()];
  if (tab === "iso" && live.origin) parts.push(document.getElementById("live-dep").value.replace(":", "h"), `${live.cut}min`);
  return parts.join("-").toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "").replace(/[^a-z0-9-]+/g, "-") + ".png";
}
// the scale bar, as the live map's (MapLibre's ScaleControl: its width and text), at the picture's bottom left
function exportScaleBar(ctx, s) {
  const el = document.querySelector(".maplibregl-ctrl-scale");
  const w = el ? parseFloat(el.style.width) : 0, text = el ? exportText(el) : "";
  if (!w || !text) return;
  const x = 10 * s, y = ctx.canvas.height - 12 * s, h = 6 * s;
  ctx.save();
  ctx.fillStyle = "rgba(255,255,255,0.8)";
  ctx.fillRect(x - 4 * s, y - 18 * s, w * s + 8 * s, 24 * s);
  ctx.strokeStyle = "#333"; ctx.lineWidth = 1.5 * s;
  ctx.beginPath(); ctx.moveTo(x, y - h); ctx.lineTo(x, y); ctx.lineTo(x + w * s, y); ctx.lineTo(x + w * s, y - h); ctx.stroke();
  ctx.fillStyle = "#333"; ctx.font = `400 ${11 * s}px ${EXPORT_FONT}`; ctx.textBaseline = "bottom"; ctx.textAlign = "left";
  ctx.fillText(text, x + 3 * s, y - 2 * s);
  ctx.restore();
}
function exportMapPicture() {  // a copy of the map as drawn, once its tiles are in (4 s at most)
  return new Promise(resolve => {
    const grab = () => {
      map.once("render", () => {
        const gl = map.getCanvas(), c = document.createElement("canvas");
        c.width = gl.width; c.height = gl.height;
        const ctx = c.getContext("2d");
        ctx.drawImage(gl, 0, 0);
        const over = live.hatch?.over;
        if (over && over.width) ctx.drawImage(over, 0, 0, c.width, c.height);
        exportScaleBar(ctx, c.width / gl.clientWidth);
        resolve(c);
      });
      map.triggerRepaint();
    };
    if (map.loaded() && map.areTilesLoaded()) { grab(); return; }
    const t = setTimeout(grab, 4000);
    map.once("idle", () => { clearTimeout(t); grab(); });
  });
}
// The site counts the pictures saved (the user), as it counts its visits: one view of an empty page (static_site.SAVED), in a
// frame no one sees. The host's counter is on every page, without cookies. Nothing is said of what the picture shows.
function exportCounted() {
  if (!LIVE?.static) return;
  const f = document.createElement("iframe");
  f.style.cssText = "position:fixed;width:1px;height:1px;border:0;opacity:0;pointer-events:none";
  f.tabIndex = -1; f.ariaHidden = "true"; f.src = "/image-enregistree";
  document.body.appendChild(f);
  setTimeout(() => f.remove(), 20000);
}
async function exportMap() {
  const btn = document.getElementById("export-png"), label = btn.textContent;
  btn.disabled = true; btn.textContent = tr("Exporting…");
  let pic = null, out = null;
  try {
    pic = await exportMapPicture();
    const W = map.getCanvas().clientWidth, s = pic.width / W;
    out = document.createElement("canvas");
    out.width = pic.width;
    const g = { ctx: out.getContext("2d"), s, draw: false };
    const qr = qrCode(mapLink(`https://${EXPORT_SITE}/`));  // to the published site, from the local map too
    const bandH = exportBand(g, W, qr);
    out.height = pic.height + Math.ceil(bandH * s);  // (resizing clears the canvas and its state)
    g.ctx = out.getContext("2d"); g.draw = true;
    g.ctx.fillStyle = "#ffffff"; g.ctx.fillRect(0, 0, out.width, out.height);
    g.ctx.drawImage(pic, 0, 0);
    g.ctx.fillStyle = "#e2e1dc"; g.ctx.fillRect(0, pic.height, out.width, Math.max(1, s));
    g.ctx.translate(0, pic.height);
    exportBand(g, W, qr);
    const blob = await new Promise(r => out.toBlob(r, "image/png"));
    if (!blob) throw new Error("toBlob");
    const a = document.createElement("a"), url = URL.createObjectURL(blob);
    a.href = url; a.download = exportName();
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
    exportCounted();
  } catch (err) {
    console.warn("export failed:", err);
    btn.title = tr("The export failed: try again once the map has finished drawing");
  } finally {
    for (const c of [pic, out]) if (c) c.width = c.height = 0;  // their memory given back now
    btn.disabled = false; btn.textContent = label;
  }
}
document.getElementById("export-png")?.addEventListener("click", exportMap);
// Share (the user): a direct link to the map as shown (98-link.js reads it: the network, the tab and its settings, the lines left out,
// the origin, the view), copied. Or the picture (exportMap), which carries the same link as a QR code. What is as the page opens is left
// out, but the network, the departure, the comparison and the cut-off (a link keeps its map if a default changes).
function mapLink(site = location.origin + location.pathname + location.search) {
  const f = x => x.toFixed(5), c = map.getCenter(), parts = [], el = id => document.getElementById(id), tab = stat.tab;
  const add = (k, v) => parts.push(`${k}=${v}`);
  if (tab === "iso" && live.origin) add("o", `${f(live.origin.lng)},${f(live.origin.lat)}`);
  if (tab !== "iso") add("t", tab);
  add("n", encodeURIComponent(baseScenario()));
  if (stepFree()) add("sf", 1);
  if (tab === "iso") {
    add("dep", el("live-dep").value); add("m", el("live-mode").value || "time"); add("cut", el("live-cut").value);
    if (el("live-color").value !== "time") add("col", el("live-color").value);
    if (timedOn()) add("timed", 1);
    const density = document.querySelector('input[name="density"]:checked')?.value;
    if (density && density !== "none") add("den", density);
  } else if (tab === "city") { add("min", el("city-minutes").value); add("m", cityMode()); }
  else { add("kind", reachKind()); add("m", reachMode()); add("cut", el("reach-cut").value); }
  // the lines and layers unchecked, but the major roads under the basemap: it unticks them itself (30-basemap.js)
  const base = document.querySelector('input[data-group="basemap"]');
  const off = [...document.querySelectorAll("input[data-group]")].filter(b => b.defaultChecked && !b.checked && !b.disabled)
    .map(b => b.dataset.group).filter(g => g !== "roads" || !base?.checked);
  if (off.length) add("off", off.join(","));
  if (off.length && !el("modes-off").checked) add("hide", 1);  // the lines off the map only, not out of the isochrone
  if (!el("smooth").checked) add("sq", 1);
  add("c", `${f(c.lng)},${f(c.lat)}`); add("z", map.getZoom().toFixed(1));
  return `${site}#${parts.join("&")}`;
}
// On a phone (the user), one button: its own share menu with the link, or the link copied where there is none.
async function shareLink(b) {  // b: where it is said
  const url = mapLink();
  history.replaceState(null, "", url);
  if (PHONE_MQ.matches && navigator.share) {
    try { await navigator.share({ title: document.title, url }); return; } catch (err) { if (err.name === "AbortError") return; }  // closed without a choice
  }
  try { await navigator.clipboard.writeText(url); b.textContent = tr("Link copied"); } catch (err) { b.textContent = tr("Link in the address bar"); }
  setTimeout(() => { b.textContent = tr("Share"); }, 2000);
}
document.getElementById("share-link")?.addEventListener("click", () => shareLink(document.querySelector(".tools > span")));  // the line above the buttons
document.getElementById("share-phone")?.addEventListener("click", e => shareLink(e.currentTarget));
