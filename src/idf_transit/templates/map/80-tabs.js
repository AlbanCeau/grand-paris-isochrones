// ---------- tabs: one-hour city, residents / jobs reachable (static layers on a second canvas) ----------
const stat = { tab: "iso", canvas: null, ctx: null, img: null, px: null, col: null, cls: null, lut: new Uint32Array(256),
               city: null, reach: null, cut: 45, level: 6, reachSeq: 0 };
const rgba = (hex, a = 215) => { const [r, g, b] = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16));
                                  return ((a << 24) | (b << 16) | (g << 8) | r) >>> 0; };
const CITY_KEYS = [  // class values from /api/onehour → colour, label
  { v: [1], color: "#0b6e4f", label: tr("In the one-hour city") },
  { v: [2], color: "#d94801", label: tr("1 min short") },
  { v: [3, 4, 5, 6], color: "#fd8d3c", label: tr("2–5 min short") },
  { v: Array.from({ length: 10 }, (_, k) => 7 + k), color: "#fdd0a2", label: tr("6–15 min short") },
  { v: [17], color: "#d9d9d9", label: tr("Further out"), a: 150 },
];
const REACH = {
  pop:  { title: tr("Residents reachable"), colors: RAMPS.pop.colors, breaks: [250e3, 500e3, 1e6, 2e6, 4e6, 7e6], noun: "residents" },
  jobs: { title: tr("Jobs reachable"), colors: RAMPS.jobs.colors, breaks: [100e3, 250e3, 500e3, 1e6, 2e6, 3.5e6], noun: "jobs" },
};
function statDraw() {  // cell by cell (stat.col); the squares' pixels only when they show (rasterUpload)
  if (!live.idx || !stat.cls) return;
  const cls = stat.cls, lut = stat.lut, col = stat.col || (stat.col = new Uint32Array(LIVE.n_cells + 1));
  for (let k = 0; k < col.length; k++) col[k] = lut[cls[k]];
  smoothUpload("stat", col);
  map.setLayoutProperty("stat", "visibility", "visible");
  rasterUpload("stat");
}
async function fetchLayer(path) {
  let r;
  try { r = await apiFetch(path); } catch (err) { throw new Error(tr("the server did not answer (retry in a moment)")); }
  if (!r.ok) throw Object.assign(new Error(r.status === 404 ? tr("not computed yet") : L`server error ${r.status}`),
                                 { missing: r.status === 404 });
  return { buf: await r.arrayBuffer(), meta: JSON.parse(r.headers.get("X-Meta")) };
}
function setTab(tab) {
  // a small device: the engine's memory given back while a tab that needs no isochrone shows (workerStop),
  // the network built again in the background on the way back
  if (LOW_MEMORY && LIVE?.static && (tab === "iso") !== (stat.tab === "iso")) {
    if (tab === "iso") workerCall("warm", scenario()).catch(() => {}); else workerStop();
  }
  // and the reach layers (~15 MB a network) dropped on leaving the Residents / Jobs tabs: fetched again when shown
  // (55-reach.js; the address panel fetches the budget it shows for its ranks)
  const reachTab = t => t === "pop" || t === "jobs";
  if (LOW_MEMORY && reachTab(stat.tab) && !reachTab(tab)) { stat.reaches = null; stat.reach = null; fill.cells = null; }
  stat.tab = tab;
  if (typeof fineSync === "function") setTimeout(fineSync);
  if (typeof modesNoteSync === "function") modesNoteSync();
  document.querySelectorAll("#tabs button").forEach(b => b.classList.toggle("on", b.dataset.tab === tab));
  document.getElementById("live-section").style.display = tab === "iso" ? "" : "none";
  document.getElementById("city-section").style.display = tab === "city" ? "" : "none";
  document.getElementById("reach-section").style.display = tab === "pop" || tab === "jobs" ? "" : "none";
  setVisible("live", tab === "iso" && document.querySelector('input[data-group="live"]').checked);
  map.setLayoutProperty("stat", "visibility", "none");  // shown again once this tab's layer is drawn
  if (tab !== "iso") document.querySelector('input[name="density"][value="none"]').click();
  clearHover();
  if (tab === "city") showCity(); else if (tab !== "iso") showReach(tab);
  else if (live.meta && live.meta.scenario !== scenario()) liveRequery();  // the network changed on another tab
}
function initTabs() {
  document.getElementById("tabs").style.display = "flex";
  stat.scenariosReady = initScenarios();  // awaited by a link (98-link.js)
  document.querySelectorAll("#tabs button").forEach(b => b.addEventListener("click", () => setTab(b.dataset.tab)));
  document.getElementById("reach-cut").addEventListener("input", e => {
    if (reachKind() === "needed") stat.level = +e.target.value; else stat.cut = +e.target.value;
    showReach(stat.tab);
  });
  document.getElementById("reach-kind").addEventListener("change", () => showReach(stat.tab));
  document.getElementById("reach-mode").addEventListener("change", () => showReach(stat.tab));
  document.getElementById("city-minutes").addEventListener("change", () => { if (stat.tab === "city") showCity(); });
  document.getElementById("city-mode").addEventListener("change", () => { if (stat.tab === "city") showCity(); });
}
// The network shown: the selected one, or its step-free version (toggle).
const baseScenario = () => document.getElementById("scenario").value;
const sfInfo = () => (stat.scenarios || []).find(s => s.id === baseScenario())?.stepfree || null;
const stepFree = () => document.getElementById("stepfree").checked && !!sfInfo();
const scenario = () => stepFree() ? sfInfo().id : baseScenario();
// Comparisons live in the Show menus (syncModes). Values: "time"/"reach" (no comparison);
// "lost"/"lostpct": a step-free network against the same network for an able-bodied walker; "gain"/"pct":
// against the current network, or for a step-free network against the current step-free one.
const curSf = () => (stat.scenarios || []).find(s => s.id === "current")?.stepfree || null;
const lostRef = () => stepFree() ? baseScenario() : null;
const gainRef = () => baseScenario() === "current" ? null : stepFree() ? (curSf() ? curSf().id : null) : "current";
const refOf = mode => (mode || "").startsWith("lost") ? lostRef() : mode === "gain" || mode === "pct" ? gainRef() : null;
const defaultRef = () => lostRef() || gainRef();  // what tables, medians and hovers compare with when no mode is chosen
const nameOf = id => id && id === lostRef() ? tr("walker") : id === "current-stepfree" ? tr("current step-free") : tr("current");
// nameOf: the short name (menus, hover box, "vs ..." labels); textOf: the full one (descriptions)
const textOf = id => id && id === lostRef() ? tr("the same network for an able-bodied walker (stairs, 4.8 km/h)")
  : id === "current-stepfree" ? tr("the current network, step-free") : tr("the current network");
const liveMode = () => document.getElementById("live-mode").value || "time";
const reachMode = () => document.getElementById("reach-mode").value || "reach";
const reachKind = () => document.getElementById("reach-kind").value;
const cityMode = () => document.getElementById("city-mode").value || "city";
const liveRef = () => refOf(liveMode()) || defaultRef();
// Every network opens on the same view, without comparison (the user, 2026-12-25): a comparison only when chosen in the menu.
function syncModes() {  // the Show menus' options for the network shown, keeping the choice when still offered
  const fill = (id, opts) => {
    const sel = document.getElementById(id), has = v => opts.some(([x]) => x === v);
    const want = sel.value;
    sel.innerHTML = "";
    for (const [v, label] of opts) sel.add(new Option(label, v, false, v === want));
    if (!has(want)) sel.value = opts[0][0];
  };
  const lost = lostRef(), gain = gainRef(), gn = nameOf(gain);
  fill("live-mode", [["time", tr("Travel time")], ...(lost ? [["lost", tr("Time lost vs walker")]] : []),
                     ...(gain ? [["gain", L`Time gained vs ${gn}`]] : [])]);
  fill("reach-mode", [["reach", tr("Reachable")],
                      ...(lost ? [["lost", tr("Change vs walker")], ["lostpct", tr("Change vs walker (%)")]] : []),
                      ...(gain ? [["gain", L`Gain vs ${gn}`], ["pct", L`Gain vs ${gn} (%)`]] : [])]);
  fill("city-mode", [["city", tr("The city")], ...(lost ? [["lost", tr("Changes vs walker")]] : []),
                     ...(gain ? [["gain", L`Changes vs ${gn}`]] : [])]);
}
const scenarioLabel = () => { const o = document.getElementById("scenario").selectedOptions[0];
  return o ? o.dataset.label + (stepFree() ? tr(", step-free") : "") : ""; };
function syncStepFree() {  // the toggle: only where the step-free network is built
  const sf = sfInfo();
  document.getElementById("sf-row").style.display = (stat.scenarios || []).some(s => s.stepfree) ? "" : "none";
  document.getElementById("stepfree").disabled = !sf;
  document.getElementById("sf-row").title = sf ? "" : tr("No step-free version of this network built");
  syncModes();
}
async function initScenarios() {  // network scenarios with a built network (current first), for every tab
  const sel = document.getElementById("scenario");
  try {
    stat.scenarios = (await (await apiFetch("/api/scenarios")).json()).map(s => ({ ...s, label: tr(s.label) }));
    sel.innerHTML = "";
    for (const s of stat.scenarios) {
      const o = new Option(s.label, s.id, false, s.id === "current");
      o.dataset.label = s.label;
      sel.add(o);
    }
  } catch (err) { /* keep "Current network" */ }
  document.getElementById("net-row").style.display = sel.options.length > 1 ? "" : "none";
  if (stat.scenarios?.some(s => s.lines)) netPicker(sel);
  syncStepFree();
  const onNetwork = () => {
    syncStepFree();
    syncTabs();
    stat.city = null; stat.reach = null;
    showScenarioLines();
    showScenarioMarkers();
    // a small device about to route the isochrone anyway: no warm-up first (it holds one network at a time, and a
    // comparison routes the one already loaded first: worker.js tt)
    if (!(LOW_MEMORY && LIVE?.static && stat.tab === "iso" && live.origin)) warmScenario();
    if (stat.tab === "city") showCity();
    else if (stat.tab === "pop" || stat.tab === "jobs") showReach(stat.tab);
    else { liveRequery(); if (!live.tt) liveDraw(); }  // no isochrone yet: the scale of what one would show
  };
  sel.addEventListener("change", onNetwork);
  document.getElementById("stepfree").addEventListener("change", onNetwork);
  showScenarioMarkers();  // the network's own markers (the page's are the routing check's, current network)
  syncTabs();
}
// The command that computes a network's access maps and one-hour cities (the tabs other than Isochrone)
const accessCmd = sc => `uv run idf-transit${sc === "current" ? "" : ` --scenario ${sc}`} access-maps`;
// The live server greys out the tabs whose data isn't computed for the network yet (/api/available); they still
// open, to say how to compute it. The static site has them all.
async function syncTabs() {
  if (LIVE?.static) return;
  const sc = scenario();
  let a;
  try { a = await (await apiFetch(`/api/available?scenario=${encodeURIComponent(sc)}`)).json(); } catch (err) { return; }
  if (sc !== scenario()) return;  // another network chosen meanwhile
  for (const b of document.querySelectorAll("#tabs button")) {
    if (b.dataset.tab === "iso") continue;
    if (b.dataset.title === undefined) b.dataset.title = b.title;
    const ok = b.dataset.tab === "city" ? a.city.length > 0 : a.reach;
    b.classList.toggle("na", !ok);
    b.title = ok ? b.dataset.title : L`Not computed for this network yet: ${accessCmd(sc)} (about 30 min with a GPU)`;
  }
}
// The networks as buttons, always shown (the user): each network's new lines' pictograms and its date ("[15] South
// [18] End 2027"), which a <select> can't show. The hidden select keeps the choice: the rest of the page reads it and
// hears its change.
function netPicker(sel) {
  const row = document.getElementById("net-row"), btn = document.createElement("button"), list = document.createElement("div");
  btn.type = "button"; btn.className = "net-pick"; btn.setAttribute("aria-haspopup", "listbox");
  list.className = "net-list"; list.setAttribute("role", "listbox");
  // a word or two (the user): "Present" for today's network, "End 2027", and the others by the year in their name
  const FACES = { current: tr("Present"), gpe2027: tr("End 2027") };
  const face = s => `<span class="nw">${FACES[s.id] || (s.label.match(/\d{4}/) || [s.label])[0]}</span>`;
  const draw = () => {
    const cur = stat.scenarios.find(s => s.id === sel.value) || stat.scenarios[0];
    btn.innerHTML = face(cur) + `<span class="chev">▾</span>`;
    btn.setAttribute("aria-label", cur.label);
    list.innerHTML = stat.scenarios.map(s => `<div role="option" class="opt${s.id === sel.value ? " on" : ""}" ` +
      `aria-selected="${s.id === sel.value}" data-id="${s.id}" title="${s.label}` +
      `${s.built === false ? tr(" (not built yet: built when first chosen, in under a minute)") : ""}">${face(s)}</div>`).join("");
  };
  sel.style.display = "none";
  // a computer: large, on the map's top left corner (the user), the panel's row gone; a phone: in the sheet
  const holder = document.createElement("div");
  holder.className = "maplibregl-ctrl";
  map.addControl({ onAdd() { return holder; }, onRemove() {} }, "top-left");
  holder.parentElement.prepend(holder);  // above the card (99-params.js), added before the networks were known
  const place = () => {
    const phone = PHONE_MQ.matches;
    list.classList.toggle("on-map", !phone);
    if (phone) { row.after(list); row.style.visibility = ""; row.style.position = ""; holder.style.display = "none"; }
    else { holder.appendChild(list); holder.style.display = ""; row.style.visibility = "hidden"; row.style.position = "absolute"; }
  };
  PHONE_MQ.addEventListener("change", place);
  place();
  list.addEventListener("click", e => {
    const o = e.target.closest(".opt");
    if (o && sel.value !== o.dataset.id) { sel.value = o.dataset.id; sel.dispatchEvent(new Event("change")); }
  });
  sel.addEventListener("change", draw);
  draw();
}
// The chevrons beside each view's scale (the user): from its values to the comparison and back, the choices of its Show
// menu in turn (hidden: it keeps the choice), when there is a network to compare with.
const TURNS = { "live-scale": "live-mode", "reach-scale": "reach-mode", "city-scale": "city-mode" };
// The first time they are offered, a line under the scale says what they do (the user: "the first display of another network deserves a
// hint"), until the comparison is shown. The browser remembers it was said (localStorage), so once per reader.
let turnsHinted = false;
function turnsHint(box, compared) {
  if (compared) { box.querySelector(".turn-hint")?.remove(); return; }
  if (turnsHinted || !box.getClientRects().length) return;
  turnsHinted = true;
  try { if (localStorage.getItem("idf-turns")) return; localStorage.setItem("idf-turns", "1"); } catch (err) { /* not kept: once a page */ }
  const d = document.createElement("div");
  d.className = "turn-hint"; d.textContent = tr("Use the arrows to show the comparison");
  box.appendChild(d);
}
function turnsSync(id, on = true) {
  const box = document.getElementById(id), sel = document.getElementById(TURNS[id]), n = sel.options.length;
  on = on && n > 1;
  box.classList.toggle("turns", on);
  if (on) for (const b of box.querySelectorAll(".turn")) {
    b.title = sel.options[(sel.selectedIndex + +b.dataset.turn + n) % n].text;
    b.setAttribute("aria-label", b.title);
  }
  if (on) turnsHint(box, sel.selectedIndex > 0);
  return on;
}
for (const [id, menu] of Object.entries(TURNS)) document.getElementById(id).addEventListener("click", e => {
  const b = e.target.closest(".turn"), sel = document.getElementById(menu), n = sel.options.length;
  if (!b) return;
  document.querySelectorAll(".turn-hint").forEach(h => h.remove());  // understood, on every tab
  sel.selectedIndex = (sel.selectedIndex + +b.dataset.turn + n) % n;
  sel.dispatchEvent(new Event("change"));
});
async function showScenarioLines() {  // the scenario's new lines, with the network's own, on every tab
  const sc = scenario();
  stat.lines = stat.lines || {};
  if (!stat.lines[sc]) stat.lines[sc] = await (await apiFetch(`/api/scenario_lines?scenario=${encodeURIComponent(sc)}`)).json();
  if (scenario() !== sc) return;
  // in the Metro and Stations layers (their checkboxes and hover), the lines as thick as the RER (gpe: lineWidth)
  // the scenario's lines are all its lines, side by side with the new ones (scenarios.map_lines): they replace the page's
  const fs = stat.lines[sc].features, kind = k => fs.filter(f => f.properties.kind === k), lines = kind("line");
  const stations = kind("station").map(f => ({ ...f, properties: { ...f.properties, modes: "metro", main_mode: "metro" } }));
  for (const f of lines) if (f.properties.gpe) lineColor[f.properties.name] = f.properties;
  map.getSource("lines").setData(lines.length ? { type: "FeatureCollection", features: lines } : DATA.lines);
  // and its stations all its stations, their dots on these lines (the current network's: the page's)
  const own = kind("stop");
  map.getSource("stations").setData({ type: "FeatureCollection", features: stationDots((own.length ? own : DATA.stations.features).concat(stations)) });
}
async function warmScenario() {  // load the network's isochrone worker as soon as it is chosen
  const sc = scenario(), hint = document.getElementById("live-hint");
  if (sc === "current") { hint.innerHTML = live.hintHtml || ""; return; }
  // a network not built yet (a fresh clone: only the current one is) is built by the live server now, once
  const info = stat.scenarios?.flatMap(s => [s, s.stepfree]).find(s => s?.id === sc);
  hint.textContent = info?.built === false ? L`Building the “${scenarioLabel()}” network: once, under a minute…`
    : L`Loading the “${scenarioLabel()}” network…`;
  try {
    const r = await apiFetch(`/api/warm?scenario=${encodeURIComponent(sc)}`);
    if (!r.ok) throw new Error(`server: ${r.status}`);
    if (info) info.built = true;
    if (scenario() === sc && !live.busy) hint.innerHTML = `<b>${scenarioLabel()}</b> ${tr("ready.")} ` + (live.hintHtml || "");
  } catch (err) { hint.textContent = L`Could not load the “${scenarioLabel()}” network: ${err.message}`; }
}
// The city tab's time budget (45, 60, 75 or 90 min: scripts/one_hour_city.py --minutes); cities cached per network and budget.
const cityMinutes = () => +document.getElementById("city-minutes").value;
const cityKey = (sc, t = cityMinutes()) => `${sc}|${t}`;
const cityName = t => t === 60 ? tr("One-hour city") : L`${t}-minute city`;
async function loadCity(sc, t = cityMinutes()) {
  stat.cities = stat.cities || {};
  if (stat.cities[cityKey(sc, t)]) return;
  const { buf, meta: m } = await fetchLayer(`/api/onehour?scenario=${encodeURIComponent(sc)}&minutes=${t}`);
  const n = LIVE.n_cells, cls = new Uint8Array(n + 1);
  cls.set(new Uint8Array(buf, 0, n));
  stat.cities[cityKey(sc, t)] = { cls, conflicting: new Float32Array(buf.slice(n)), meta: m };
}
// The city tab's "Changes vs ..." mode: cells in both cities, added (blue), dropped (red).
const CITY_CHANGES = [
  { c: 1, color: "#0b6e4f", a: 70, label: tr("In both") },
  { c: 2, color: "#2166ac", label: tr("Added") },
  { c: 3, color: "#d6604d", label: tr("Dropped out") },
];
function cityChanges(sc, refId, t) {
  const now = stat.cities[cityKey(sc, t)], before = stat.cities[cityKey(refId, t)], n = LIVE.n_cells;
  const cls = stat.cityCls || (stat.cityCls = new Uint8Array(n + 1)), pop = popOfGrid(), jobs = jobsOfGrid();
  const tot = { 1: [0, 0, 0], 2: [0, 0, 0], 3: [0, 0, 0] };  // residents, jobs, cells
  cls.fill(0);
  for (let k = 0; k < n; k++) {
    const a = now.cls[k] === 1, b = before.cls[k] === 1;
    const c = a && b ? 1 : a ? 2 : b ? 3 : 0;
    if (!c) continue;
    cls[k] = c; tot[c][0] += pop[k]; tot[c][1] += jobs[k]; tot[c][2]++;
  }
  stat.city = now; stat.cityRef = { cls, refId };
  stat.cls = cls;
  stat.lut.fill(0);
  for (const k of CITY_CHANGES) stat.lut[k.c] = rgba(k.color, k.a);
  statDraw();
  const m = now.meta, mb = before.meta;
  document.getElementById("city-meta").innerHTML = L`<b>${scenarioLabel()}</b> against ${textOf(refId)}: ` +
    L`the ${cityName(t).toLowerCase()} of each, cell by cell (largest set of cells all within ${t} min of each other, both ways).`;
  const d = (x, y) => `${x >= y ? "+" : "−"}${Math.abs((x - y) / 1e6).toFixed(2)}M`;
  document.getElementById("city-big").innerHTML =
    L`<div><b>${d(m.residents, mb.residents)}</b><span>residents, net (${(mb.residents / 1e6).toFixed(2)}M → ${(m.residents / 1e6).toFixed(2)}M)</span></div>` +
    L`<div><b>${d(m.jobs, mb.jobs)}</b><span>jobs, net</span></div>`;
  document.getElementById("city-list").innerHTML = CITY_CHANGES.map(k =>
    `<div class="key"><i style="background:${k.color}${k.a ? ";opacity:.45" : ""}"></i>${k.label}` +
    L`<span class="v">${short1(tot[k.c][0])} res. · ${short1(tot[k.c][1])} jobs</span></div>`).join("");
  document.getElementById("city-note").innerHTML = L`Added: in the city on this network, not on ${nameOf(refId)}'s. ` +
    L`Dropped out: the reverse. Each city is a best-found set (greedy search), so a few cells at the edge can swap ` +
    L`between near-equal sets without any change in travel times there.`;
}
async function showCity() {
  turnsSync("city-scale");
  const meta = document.getElementById("city-meta");
  const sc = scenario(), t = cityMinutes();
  document.getElementById("city-title").textContent = cityName(t);
  stat.cities = stat.cities || {};
  try {
    await loadCity(sc, t);
  } catch (err) {
    meta.innerHTML = `${cityName(t)}: ${err.message} for “${scenarioLabel()}” ` +
      `(<code>${accessCmd(sc)}</code>).`;
    map.setLayoutProperty("stat", "visibility", "none");
    document.getElementById("city-big").innerHTML = ""; document.getElementById("city-list").innerHTML = "";
    return;
  }
  if (stat.tab !== "city" || scenario() !== sc || cityMinutes() !== t) return;
  const refId = refOf(cityMode());
  if (refId) {
    try { await loadCity(refId, t); } catch (err) { /* drawn without changes below */ }
    if (stat.tab !== "city" || scenario() !== sc || cityMinutes() !== t || refOf(cityMode()) !== refId) return;
    if (stat.cities[cityKey(refId, t)]) return cityChanges(sc, refId, t);
  }
  stat.cityRef = null;
  stat.city = stat.cities[cityKey(sc, t)];
  const c = stat.city, m = c.meta;
  stat.cls = c.cls;
  stat.lut.fill(0);
  for (const k of CITY_KEYS) for (const v of k.v) stat.lut[v] = rgba(k.color, k.a);
  statDraw();
  const dep = new Date(m.settings.departure);
  meta.innerHTML = L`Largest population whose every pair of 200 m cells is less than ${m.minutes} min apart by transit, ` +
    L`both ways. Median over ${dep.toTimeString().slice(0, 5)} + ${m.settings.window_min} min, ` +
    `${dep.toLocaleDateString(LOCALE, { weekday: "short", day: "numeric", month: "short" }).replace(/\.$/, "")}.` + delaysSaid();
  const refs = [lostRef(), gainRef()].filter(r => r && r !== sc);
  const delta = (k, d) => refs.map(r => stat.cities[cityKey(r, t)]?.meta).map((cur, i) => cur
    ? L`<span class="v">${m[k] >= cur[k] ? "+" : "−"}${dec(Math.abs((m[k] - cur[k]) / 1e6).toFixed(d))}M vs ${nameOf(refs[i])}</span>` : "").join("");
  if (m.scenario_label && m.scenario !== "current") meta.innerHTML = `<b>${tr(m.scenario_label)}.</b> ` + meta.innerHTML;
  const missing = refs.filter(r => !stat.cities[cityKey(r, t)]);
  if (missing.length) Promise.allSettled(missing.map(r => loadCity(r, t)))
    .then(() => { if (stat.tab === "city" && scenario() === sc && cityMinutes() === t) showCity(); });
  document.getElementById("city-big").innerHTML =
    L`<div><b>${(m.residents / 1e6).toFixed(2)}M</b><span>residents (${Math.round(100 * m.share)}%)</span>${delta("residents", 2)}</div>` +
    L`<div><b>${(m.jobs / 1e6).toFixed(2)}M</b><span>jobs</span>${delta("jobs", 2)}</div>` +
    `<div><b>${Math.round(m.cells * 0.04)}</b><span>km²</span></div>`;
  const nm = m.near_miss_residents, nmv = [null, nm["1-1 min"], nm["2-5 min"], nm["6-15 min"], null];
  document.getElementById("city-list").innerHTML = CITY_KEYS.map((k, i) =>
    `<div class="key"><i style="background:${k.color}"></i>${k.label}<span class="v">${nmv[i] != null ? short1(nmv[i]) + tr(" res.") : ""}</span></div>`).join("");
  document.getElementById("city-note").innerHTML = "";
}
function reachSlider(min, max, step, value) {  // the reach tabs' slider: minutes ("within") or a level index ("needed")
  const el = document.getElementById("reach-cut");
  if (+el.min !== min || +el.max !== max || +el.step !== step) Object.assign(el, { min, max, step });
  if (+el.value !== value) el.value = value;
}
// The picture at the budget set, once its pieces are there: until then the one before stays, with its own figures.
// arrived: called again by a piece (reachArrived), not by a choice.
function showReach(tab, arrived = false) {
  turnsSync("reach-scale");
  const seq = ++stat.reachSeq;  // only the latest call draws (the "time to reach" layers load asynchronously)
  if (reachKind() === "needed") { reachQ.due = 0; stat.reachTab = null; reachWaiting(false); return showNeeded(tab, seq); }
  reachSlider(5, 120, 5, stat.cut);
  document.getElementById("reach-cut-k").textContent = tr("Within");
  const R = REACH[tab], meta = document.getElementById("reach-meta"), sc = scenario();
  document.getElementById("reach-title").textContent = R.title;
  const blank = () => {
    for (const id of ["big", "ramp", "ticks", "unit", "meta"]) document.getElementById(`reach-${id}`).innerHTML = "";
    turnsSync("reach-scale", false);  // no scale to turn
  };
  if (stat.reachTab !== tab) blank();  // another view's figures don't stay under this one's title
  stat.reachTab = tab;
  if (!arrived) reachRetry();
  const { error, inside, outside } = reachState();
  reachQ.due = error || outside ? 0 : inside ? 1 : 2;
  reachWaiting(reachQ.due === 2);
  reachPump();
  if (error) {
    blank();
    document.getElementById("reach-cut-v").textContent = `${stat.cut} min`;
    // in the figures' place: the notes are in a roll-down, closed at first
    document.getElementById("reach-big").innerHTML = "<div><span>" + L`Reach maps: ${error.message} for “${scenarioLabel()}”` +
      (!error.missing ? "." : ` (<code>${accessCmd(sc)}</code>).`) + "</span></div>";
    map.setLayoutProperty("stat", "visibility", "none");
    stat.reach = null;
    return;
  }
  if (!inside) return;
  turnsSync("reach-scale");
  const w = tab === "pop" ? 0 : 1, view = name => reachView(name, w, stat.cut), rc = view(sc), { meta: m, n, vals } = rc;
  stat.reach = { sc, cut: stat.cut };  // what is drawn (statHover)
  // the reach maps' own buffer: reusing the one on screen could overwrite a cached one-hour city's
  // classes (stat.city is cleared on a network change, its array stays in stat.cities)
  const cls = stat.reachCls || (stat.reachCls = new Uint8Array(LIVE.n_cells + 1));
  cls.fill(255);
  const mode = reachMode();
  if (mode !== "reach" && refOf(mode)) return reachChange(tab, mode, rc, cls, view(refOf(mode)), refOf(mode));
  const popOf = stat.popByGrid || (stat.popByGrid = (() => { const a = new Float64Array(LIVE.n_cells + 1);
    DATA.grid.cell.forEach((g, f) => a[g] = DATA.grid.pop[f]); return a; })());
  // colour breaks from the current network (complete), for every network
  const cur = view("current"), breaks = autoBreaks(cur.vals, Float64Array.from(cur.idx, g => popOf[g]), cur.meta.unit, R.colors.length);
  const br = breaks.map(b => b / m.unit);
  for (let k = 0; k < n; k++) {
    let c = 0;
    while (c < br.length && vals[k] >= br[c]) c++;
    cls[rc.idx[k]] = c;
  }
  stat.cls = cls;
  stat.lut.fill(0);
  R.colors.forEach((col, i) => stat.lut[i] = rgba(col));
  statDraw();
  document.getElementById("reach-cut-v").textContent = `${stat.cut} min`;
  scaleInto("reach-", R.colors, ["0", ...breaks.map(short)]);
  document.getElementById("reach-unit").textContent = L`${R.noun} reachable from each cell`;
  const cov = m.coverage ?? 1;
  meta.innerHTML = (sc !== "current" ? `<b>${scenarioLabel()}.</b> ` : "") +
    L`By transit and walking, leaving 08:00–09:00 (median), from each 200 m cell with residents ` +
    L`or jobs and the cells next to them. Hover a cell for its value.` + delaysSaid() +
    (sc !== "current" ? L` Colours: the current network's scale, so the same colour is the same value on every network.` : "") +
    (cov < 1 ? L`<br><b>Partial:</b> computed for ${Math.round(100 * cov)}% of the cells with residents or jobs ` +
      L`(those other computations needed, mostly the centre); <code>${accessCmd(sc)}</code> ` +
      L`computes the rest (~25 min). No median until it is complete.` : "");
  // resident-weighted median and the best cell
  const order = Array.from({ length: n }, (_, k) => k).sort((a, b) => vals[a] - vals[b]);
  const total = order.reduce((t, k) => t + popOf[rc.idx[k]], 0);
  let acc = 0, med = 0;
  for (const k of order) { acc += popOf[rc.idx[k]]; if (acc >= total / 2) { med = vals[k]; break; } }
  const tot = tab === "pop" ? LIVE.totals.pop : LIVE.totals.jobs;
  const refR = defaultRef() && view(defaultRef());
  const curMed = refR && refR !== rc && (refR.meta.coverage ?? 1) >= 1 ? reachMedian(refR, popOf) : null;
  const medHtml = cov < 1 ? L`<div><b>—</b><span>median: once complete</span></div>`
    : L`<div><b>${short1(med * m.unit)}</b><span>for the median resident (${Math.round(100 * med * m.unit / tot)}%)` +
      (curMed ? `, ${change(med * m.unit, curMed)} vs ${nameOf(defaultRef())}` : "") + `</span></div>`;
  document.getElementById("reach-big").innerHTML = medHtml +
    L`<div><b>${short1(vals[order[n - 1]] * m.unit)}</b><span>best cell</span></div>`;
}
// "Time to reach" (the reach tabs' second map, the reverse of an isochrone): minutes from each cell
// until N residents or jobs are reachable (/api/needed, live.needed_layer), N on a slider of fixed levels.
const NONE = 255;  // not within the routing limit
const NEEDED_BANDS = [15, 30, 45, 60, 75, 90, 120];  // upper bound of each ISO_COLORS band, minutes
const NEEDED_SAVE = [1, 3, 5, 10, 15, 20];  // minutes saved (or lost), lower bound of each colour
const minText = v => v === NONE ? tr("over 2 h") : `${v} min`;
const neededAt = (nd, w, k) => nd.mins[(w * nd.meta.n_levels + stat.level) * nd.meta.n + k];
function neededMedian(nd, w, popOf) {  // minutes for the median resident (NONE counted as the longest)
  const m = nd.meta, n = m.n, base = (w * m.n_levels + stat.level) * n, hist = new Float64Array(256);
  let total = 0;
  for (let k = 0; k < n; k++) { const p = popOf[nd.idx[k]]; hist[nd.mins[base + k]] += p; total += p; }
  let acc = 0;
  for (let v = 0; v < 256; v++) { acc += hist[v]; if (acc >= total / 2) return v; }
  return NONE;
}
async function showNeeded(tab, seq) {
  const R = REACH[tab], meta = document.getElementById("reach-meta"), w = tab === "pop" ? 0 : 1;
  const sc = scenario(), mode = reachMode(), refId = refOf(mode);
  document.getElementById("reach-title").textContent = L`Time to reach ${R.noun}`;
  document.getElementById("reach-cut-k").textContent = tr("To reach");
  stat.neededs = stat.neededs || {};
  const load = async name => {
    if (stat.neededs[name]) return;
    const { buf, meta: m } = await fetchLayer(`/api/needed?scenario=${encodeURIComponent(name)}`);
    const inv = new Int32Array(LIVE.n_cells + 1).fill(-1), idx = new Uint32Array(buf, 0, m.n);
    idx.forEach((g, k) => inv[g] = k);
    stat.neededs[name] = { idx, inv, mins: new Uint8Array(buf, 4 * m.n), meta: m };
    try { await loadFill(); stat.neededs[name] = extendNeeded(stat.neededs[name]); } catch (err) { /* inside cells only */ }
  };
  try {
    await load(sc);
    for (const r of new Set([refId, defaultRef()])) if (r && r !== sc) await load(r);
  } catch (err) {
    if (seq !== stat.reachSeq) return;  // a later choice won
    meta.innerHTML = L`Time to reach: ${err.message} for “${scenarioLabel()}”` + (err.missing ? tr(" (needs the complete reach curves: ") +
      `<code>${accessCmd(sc)}</code>).` : ".");
    map.setLayoutProperty("stat", "visibility", "none");
    document.getElementById("reach-big").innerHTML = "";
    stat.needed = null;
    return;
  }
  if (seq !== stat.reachSeq || stat.tab !== tab) return;  // a later choice won
  const nd = stat.needed = stat.neededs[sc], m = nd.meta, n = m.n, levels = m.levels[w];
  stat.level = Math.min(stat.level, levels.length - 1);
  reachSlider(0, levels.length - 1, 1, stat.level);
  const lv = levels[stat.level], base = (w * m.n_levels + stat.level) * n;
  document.getElementById("reach-cut-v").textContent = `${short(lv)} ${tr(R.noun)}`;
  const cls = stat.reachCls || (stat.reachCls = new Uint8Array(LIVE.n_cells + 1));
  cls.fill(255);
  stat.lut.fill(0);
  const popOf = popOfGrid(), ref = refId && stat.neededs[refId];
  if (!ref) {  // minutes, in isochrone colours
    const GREY = NEEDED_BANDS.length;
    for (let k = 0; k < n; k++) {
      const v = nd.mins[base + k];
      let c = 0;
      while (c < GREY && v > NEEDED_BANDS[c]) c++;
      cls[nd.idx[k]] = c;
    }
    ISO_COLORS.forEach((col, i) => stat.lut[i] = rgba(col, 190));
    stat.lut[GREY] = rgba("#9e9e9e", 70);
    scaleInto("reach-", ISO_COLORS, ["0", ...NEEDED_BANDS]);
    document.getElementById("reach-unit").textContent =
      L`Minutes from each cell until ${short(lv)} ${R.noun} are reachable. Grey: not within 2 h.`;
  } else {  // minutes saved (gain modes) or lost (step-free vs walker)
    const lossMode = mode.startsWith("lost"), pctMode = mode.endsWith("pct"), COLORS = lossMode ? LOSS_COLORS : CHANGE_COLORS;
    const steps = pctMode ? PCT_STEPS : NEEDED_SAVE, rb = (w * ref.meta.n_levels + stat.level) * ref.meta.n;
    const cap = m.max_minutes + 1;
    for (let k = 0; k < n; k++) {
      const kr = ref.inv[nd.idx[k]];
      if (kr < 0) continue;
      const v = nd.mins[base + k], b = ref.mins[rb + kr];
      if (v === NONE && b === NONE) { cls[nd.idx[k]] = 0; continue; }
      // beyond the routing limit counts as just past it (a lower bound on the change): a cell at 119 min
      // that was over 2 h has gained at least 2 min, not the most
      const vv = v === NONE ? cap : v, bb = b === NONE ? cap : b, d = lossMode ? vv - bb : bb - vv;
      const x = pctMode ? 100 * d / bb : d;
      let c;
      if (x < steps[0]) c = 0;  // a slower cell too: not shown (reachChange)
      else { c = 1; while (c < steps.length && x >= steps[c]) c++; }
      cls[nd.idx[k]] = c;
    }
    stat.lut[0] = rgba("#9e9e9e", 60);
    COLORS.forEach((col, i) => stat.lut[1 + i] = rgba(col));
    const sg = lossMode ? "+" : "−", label = v => pctMode ? `${sg}${v}%` : `${sg}${v}`;
    scaleInto("reach-", COLORS.slice(0, steps.length), steps.map(label));  // the colours used: one per step
    document.getElementById("reach-unit").textContent =
      L`Minutes ${lossMode ? "lost" : "saved"} until ${short(lv)} ${R.noun} are reachable, vs ${textOf(refId)}` +
      (pctMode ? tr(" (% of its time)") : "") + L`. Grey: under ${label(steps[0])}${lossMode ? "" : ", or slower"}.`;
  }
  stat.cls = cls;
  statDraw();
  meta.innerHTML = (sc !== "current" ? `<b>${scenarioLabel()}.</b> ` : "") +
    L`The reverse of an isochrone: for each 200 m cell, the time by transit and walking (leaving 08:00–09:00, median) ` +
    L`until ${short(lv)} ${R.noun} are within reach. Hover a cell for its value.` + delaysSaid();
  const med = neededMedian(nd, w, popOf), dr = defaultRef() && defaultRef() !== sc && stat.neededs[defaultRef()];
  const bmed = dr ? neededMedian(dr, w, popOf) : null;
  document.getElementById("reach-big").innerHTML =
    L`<div><b>${minText(med)}</b><span>for the median resident to reach ${short(lv)} ${R.noun}` +
    (bmed !== null && med !== NONE && bmed !== NONE ? L`, ${med <= bmed ? "−" : "+"}${Math.abs(med - bmed)} min vs ${nameOf(defaultRef())}` : "") +
    `</span></div>`;
}
function reachMedian(r, popOf) {  // reach of the median resident at the current cut-off (r: a reachView)
  const order = Array.from({ length: r.n }, (_, k) => k).sort((a, b) => r.vals[a] - r.vals[b]);
  const total = order.reduce((t, k) => t + popOf[r.idx[k]], 0);
  let acc = 0;
  for (const k of order) { acc += popOf[r.idx[k]]; if (acc >= total / 2) return r.vals[k] * r.meta.unit; }
  return 0;
}
// Comparison modes of the reach tabs: change against the current network per
// cell (both networks computed), absolute ("gain") or relative ("pct").
const CHANGE_COLORS = ["#d9f0d3", "#b5e0ad", "#8ccc85", "#5fb661", "#379a45", "#1a7a34", "#00501f"];
const PCT_STEPS = [1, 5, 10, 20, 50, 100, 200];  // lower bound of each colour, %: gains reach +300% (GPE, 60 min)
// step-free vs an able-bodied walker ("lost" modes): losses only, graded like the isochrone's "slower" bands
const LOSS_COLORS = ["#fee6ce", "#fdd0a2", "#fdae6b", "#fd8d3c", "#f16913", "#d94801", "#8c2d04"];
function reachChange(tab, mode, rc, cls, cur, refId) {  // rc, cur: the two networks' values (reachView)
  const R = REACH[tab], { meta: m, n, vals } = rc, pop = popOfGrid(), jobs = jobsOfGrid();
  const d = new Float64Array(n).fill(NaN), b = new Float64Array(n);
  // loss modes: d is the loss (positive); a step-free cell is never better off (the engine's
  // 1-min residue on a few cells is validated by tests/test_stepfree_routing.py, shown as no change)
  const lossMode = mode.startsWith("lost"), COLORS = lossMode ? LOSS_COLORS : CHANGE_COLORS;
  mode = mode === "lostpct" ? "pct" : mode === "lost" ? "gain" : mode;
  for (let k = 0; k < n; k++) {
    const kc = cur.inv[rc.idx[k]];
    if (kc < 0) continue;
    b[k] = cur.vals[kc] * cur.meta.unit;
    d[k] = vals[k] * m.unit - b[k];
    if (lossMode) d[k] = Math.max(0, -d[k]);
  }
  const x = k => mode === "pct" ? (b[k] > 0 ? 100 * d[k] / b[k] : d[k] > 0 ? Infinity : 0) : d[k];
  let steps;
  if (mode === "pct") steps = PCT_STEPS;
  else {  // absolute: 1k (the data's unit), then resident-weighted quantiles of the gains
    const ks = [...d.keys()].filter(k => d[k] >= 1000);
    const q = autoBreaks(Float64Array.from(ks, k => d[k]), Float64Array.from(ks, k => pop[rc.idx[k]] || 1), 1,
                         COLORS.length).filter(v => v > 1000);
    steps = [1000, ...q].slice(0, COLORS.length);
  }
  let wSum = 0, dSum = 0, bSum = 0, big = 0, bigRes = 0, best = -Infinity;
  const bigStep = mode === "pct" ? 10 : steps[Math.min(2, steps.length - 1)];
  for (let k = 0; k < n; k++) {
    if (Number.isNaN(d[k])) continue;
    const v = x(k), g = rc.idx[k], r = pop[g];
    let c;
    // the decreases stay grey, as on the isochrones (gainClass): they come from the RER E to Mantes taking line J's trains,
    // on a timetable not published yet (the user, 2026-12-30: not shown, said on the About page). The hover box gives them.
    if (v < steps[0]) c = 0;
    else { c = 1; while (c < steps.length && v >= steps[c]) c++; }
    cls[g] = c;
    wSum += r; dSum += r * d[k]; bSum += r * b[k];
    if (v >= bigStep) bigRes += r;
    // several cells may share the largest change: the first one with residents or jobs is the one quoted
    if (d[k] > best || d[k] === best && (r || jobs[g]) && !(pop[rc.idx[big]] || jobs[rc.idx[big]])) { best = d[k]; big = k; }
  }
  stat.cls = cls;
  stat.lut.fill(0);
  stat.lut[0] = rgba("#9e9e9e", 60);
  COLORS.slice(0, steps.length).forEach((col, i) => stat.lut[1 + i] = rgba(col));
  statDraw();
  const sg = lossMode ? "−" : "+", label = v => mode === "pct" ? `${sg}${v}%` : sg + short(v);
  document.getElementById("reach-cut-v").textContent = `${stat.cut} min`;
  scaleInto("reach-", COLORS.slice(0, steps.length), steps.map(label));
  document.getElementById("reach-unit").textContent =
    L`Change in ${R.noun} reachable within ${stat.cut} min vs ${textOf(refId)}. ` +
    (lossMode ? L`Grey: less than ${mode === "pct" ? steps[0] + "%" : short(steps[0])} fewer.` : L`Grey: under ${label(steps[0])}, or fewer.`);
  const cov = m.coverage ?? 1;
  document.getElementById("reach-meta").innerHTML = L`<b>${scenarioLabel()}</b> against ${textOf(refId)}. ` +
    L`Same departures (08:00–09:00, median), cell by cell: ` +
    (refId === lostRef() ? tr("what the stairs cost.") : tr("the impact of the new lines.")) +
    (cov < 1 ? L`<br><b>Partial:</b> ${Math.round(100 * cov)}% of the cells are computed for this network; ` +
      L`the others are left blank.` : "");
  const avg = (wSum ? dSum / wSum : 0) * (lossMode ? -1 : 1), avgB = wSum ? bSum / wSum : 0;
  const most = lossMode ? -best : best;
  document.getElementById("reach-big").innerHTML =
    L`<div><b>${signed(avg)}</b><span>${R.noun} for the average resident (${pct(avgB + avg, avgB)})</span></div>` +
    (lossMode ? L`<div><b>${short1(bigRes)}</b><span>residents losing ${label(bigStep).slice(1)} or more ` +
                L`(${Math.round(100 * bigRes / LIVE.totals.pop)}%)</span></div>`
              : L`<div><b>${short1(bigRes)}</b><span>residents gaining ${label(bigStep).slice(1)} or more ` +
                L`(${Math.round(100 * bigRes / LIVE.totals.pop)}%)</span></div>`) +
    (best <= 0 ? "" : lossMode ? L`<div><b>${signed(most)}</b><span>largest loss (${pct(b[big] + most, b[big])})</span></div>`
                               : L`<div><b>${signed(most)}</b><span>largest gain (${pct(b[big] + most, b[big])})</span></div>`);
}
// Colour breaks rescaled for each travel time (the range spans 3 orders of
// magnitude across the slider, and saturates near the totals at long times):
// quantiles weighted by residents, so each colour holds the same number of
// residents, rounded to 2 significant digits.
function autoBreaks(vals, wts, unit, nColors) {
  const order = Array.from(vals.keys()).sort((a, b) => vals[a] - vals[b]);
  const total = order.reduce((t, k) => t + wts[k], 0);
  const nice = x => { if (x <= 0) return 0; const p = 10 ** (Math.floor(Math.log10(x)) - 1); return Math.round(x / p) * p; };
  const out = [];
  let acc = 0, i = 1;
  for (const k of order) {
    acc += wts[k];
    while (i < nColors && acc >= total * i / nColors) {
      const b = nice(vals[k] * unit);
      if (b > 0 && (!out.length || b > out[out.length - 1])) out.push(b);
      i++;
    }
  }
  return out;
}
function outsideRow(gridIdx) {  // a cell outside the network: how it is filled
  if (!(fill.outWalk?.[gridIdx] >= 0)) return "";
  return L`<tr><td class="k">Outside</td><td colspan="2">the network: as from the nearest routed cell, ` +
    L`${Math.round(fill.outWalk[gridIdx])} min away on foot at ${fill.meta.kmh} km/h</td></tr>`;
}
function statHover(gridIdx) {  // extra hover rows for the static tabs
  if (stat.tab === "city" && stat.city && stat.cityRef) {
    const c = stat.cityRef.cls[gridIdx], name = nameOf(stat.cityRef.refId);
    const txt = c === 1 ? tr("in both cities") : c === 2 ? L`added (not in ${name}'s)` : c === 3 ? L`dropped out (in ${name}'s)` : tr("in neither");
    return L`<tr><td class="k">${stat.city.meta.minutes}-min city</td><td colspan="2">${txt}</td></tr>`;
  }
  if (stat.tab === "city" && stat.city) {
    const v = stat.city.cls[gridIdx], conf = stat.city.conflicting[gridIdx];
    const k = CITY_KEYS.find(k => k.v.includes(v));
    if (!k) return "";
    const short_ = v >= 2 && v <= 16 ? L`${v - 1} min short` : k.label;
    return L`<tr><td class="k">${stat.city.meta.minutes}-min city</td><td colspan="2">${v === 1 ? tr("inside") : short_}</td></tr>` +
      (v >= 2 && v <= 16 && conf >= 0 ? L`<tr><td class="k">Conflicts with</td><td colspan="2">${short1(conf)} residents</td></tr>` : "");
  }
  if ((stat.tab === "pop" || stat.tab === "jobs") && reachKind() === "needed" && stat.needed) {
    const nd = stat.needed, k = nd.inv[gridIdx], w = stat.tab === "pop" ? 0 : 1, lv = nd.meta.levels[w][stat.level];
    if (k < 0) return "";
    const v = neededAt(nd, w, k);
    let row = L`<tr><td class="k">To reach ${short(lv)}</td><td colspan="2">${minText(v)}</td></tr>` + outsideRow(gridIdx);
    const hr = refOf(reachMode()) || defaultRef(), ref = hr && stat.neededs?.[hr], kr = ref && ref !== nd ? ref.inv[gridIdx] : -1;
    if (kr >= 0) {
      const b = neededAt(ref, w, kr);
      const cap = nd.meta.max_minutes + 1, vv = Math.min(v, cap), bb = Math.min(b, cap);  // NONE: past the limit
      const atLeast = (v === NONE) !== (b === NONE) ? "at least " : "";
      row += `<tr><td class="k">${tr("vs")} ${nameOf(hr)}</td><td colspan="2">${minText(b)}${vv !== bb
        ? ` (${atLeast}${vv < bb ? "−" : "+"}${Math.abs(vv - bb)} min)` : ""}</td></tr>`;
    }
    return row;
  }
  if ((stat.tab === "pop" || stat.tab === "jobs") && stat.reach) {  // the picture drawn; a figure still loading is left out
    const { sc, cut } = stat.reach, views = name => [0, 1].map(w => reachView(name, w, cut)), vs = views(sc), rc = vs[0] || vs[1];
    if (!rc) return "";
    const at = v => { const k = v ? v.inv[gridIdx] : -1; return k < 0 ? null : v.vals[k] * v.meta.unit; };
    const [p, j] = vs.map(at);
    if (p === null && j === null) return (rc.meta.coverage ?? 1) < 1 ? L`<tr><td class="k">Reach</td><td colspan="2">not computed yet for this network</td></tr>` : "";
    const both = (a, b, sep) => [a && a + tr(" res."), b && b + tr(" jobs")].filter(Boolean).join(sep);
    let row = L`<tr><td class="k">Within ${cut} min</td><td colspan="2">${both(p !== null && short1(p), j !== null && short1(j), " · ")}</td></tr>` +
      outsideRow(gridIdx);
    const hr = refOf(reachMode()) || defaultRef(), [p0, j0] = hr && hr !== sc ? views(hr).map(at) : [null, null];
    const dp = p !== null && p0 !== null && change(p, p0), dj = j !== null && j0 !== null && change(j, j0);
    if (dp || dj)  // the same cell on the compared network
      row += `<tr><td class="k">${tr("vs")} ${nameOf(hr)}</td><td colspan="2">${both(dp, dj, "<br>")}</td></tr>`;
    return row;
  }
  return "";
}

// The most / least accessible points and the routing check's suspect cells are no longer drawn
// (the user's choice, 2026-12-14); MARKER_LAYERS stays empty for the hover and click lookups.
function addMarkers() {}
const MARKER_LAYERS = [];
function showScenarioMarkers() {}

function addIsochrones(iso) {
  const feats = iso.bands.features, n = feats.length;
  feats.forEach((f, k) => f.properties.color = isoColor(k, n));
  map.addSource("iso", { type: "geojson", data: iso.bands });
  map.addLayer({ id: "iso-fill", type: "fill", source: "iso",
    paint: { "fill-color": ["get", "color"], "fill-opacity": 0.65, "fill-antialias": false } });
  map.addLayer({ id: "iso-line", type: "line", source: "iso",
    paint: { "line-color": "#2d1660", "line-width": 0.6, "line-opacity": 0.6 } });
  if (iso.origin) {
    map.addSource("origin", { type: "geojson", data: { type: "Feature", geometry: { type: "Point", coordinates: iso.origin } } });
    map.addLayer({ id: "iso-origin", type: "circle", source: "origin",
      paint: { "circle-radius": 6, "circle-color": "#111", "circle-stroke-color": "#fff", "circle-stroke-width": 2.5 } });
  }
  const m = iso.meta || {};
  document.getElementById("iso-section").style.display = "";
  document.getElementById("iso-title").textContent = iso.title;
  const dep = m.departure ? new Date(m.departure) : null;
  document.getElementById("iso-meta").innerHTML = [
    dep && L`Departure ${dep.toLocaleDateString(LOCALE, { weekday: "short", day: "numeric", month: "short", year: "numeric" })}, ` +
           `${dep.toTimeString().slice(0, 5)}${m.window_min ? ` + ${m.window_min} min window` : ""}`,
    m.modes && `${m.modes.join(" + ").toLowerCase()}${m.percentile ? `, median (p${m.percentile})` : ""}`,
  ].filter(Boolean).join("<br>");
  document.getElementById("iso-table").innerHTML =
    L`<tr><th></th><th>Within</th><th>Residents</th><th>Jobs</th></tr>` +
    feats.map(f => { const p = f.properties;
      return `<tr><td style="text-align:left;width:18px"><i style="background:${p.color}"></i></td><td>${p.minutes} min</td>` +
             `<td>${short1(p.pop_cum)}</td><td>${short1(p.jobs_cum)}</td></tr>`; }).join("");
}
const short1 = n => n >= 1e6 ? dec((n / 1e6).toFixed(2)) + "M" : n >= 1e3 ? Math.round(n / 1e3) + "k" : fmt(n);
// change of a scenario's value v against the current network's b: "+45k (+3.8%)", coloured
const signed = d => (d >= 0 ? "+" : "−") + short1(Math.abs(d));
function pct(v, b) {
  if (!(b > 0)) return v > 0 ? tr("new") : "±0%";
  const r = 100 * (v - b) / b, a = Math.abs(r);
  return (r >= 0 ? "+" : "−") + (a < 10 ? dec(a.toFixed(1)) : Math.round(a)) + "%";
}
const change = (v, b) => `<span class="${v > b ? "up" : v < b ? "down" : ""}">${signed(v - b)} (${pct(v, b)})</span>`;
const minutesText = m => m === 1 ? "1 minute" : `${m} minutes`;  // (the same in French)

