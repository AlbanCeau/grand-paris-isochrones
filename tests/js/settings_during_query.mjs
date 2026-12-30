// The map page in headless Chrome (tests/test_page_queries.py): settings changed while an isochrone computes must
// end in the isochrone of the new settings, from the latest point asked for. One JSON line per case.
//   node tests/js/settings_during_query.mjs URL [case ...]
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";

const URL = process.argv[2];
const A = { lng: 2.4000, lat: 48.8630 }, B = { lng: 2.3200, lat: 48.8400 };  // Gambetta; Montparnasse
const sleep = ms => new Promise(r => setTimeout(r, ms));

// each case: steps, then what the page must show. "tick" etc. happen while a query computes (checked: busy)
const CASES = {
  stepfree_ticked_during_first_click: ["line", "clickA", "tick"],
  network_changed_during_first_click: ["clickA", "gpe"],
  line_colours_chosen_during_first_click: ["clickA", "line"],
  setting_changed_during_a_new_click: ["line", "clickA", "settle", "clickB", "tick"],
  timed_gpe_against_current: ["gpe", "gain", "settle", "clickL", "settle", "check", "timed", "settle", "check"],
  // a phone's width: the low-memory path (one network at a time, worker.js tt's order)
  timed_gpe_against_current_mobile: ["gpe", "gain", "settle", "clickL", "settle", "check", "timed", "settle", "check"],
  // timed from the first click, the 2031 network loaded (the tablet's sequence): the worker routes it first
  timed_first_click_mobile: ["gpe", "gain", "timed", "settle", "clickL", "settle", "check"],
  // a phone reporting 8 GB: not low-memory (20-map.js), both networks kept
  timed_first_click_phone8: ["gpe", "gain", "timed", "settle", "clickL", "settle", "check"],
  // the three tabs' Show menus, on each network opened: a comparison only once chosen, and forgotten on today's network
  networks_open_on_the_same_view: ["menus", "gpe", "menus", "gain", "menus", "today", "menus", "gpe", "menus"],
  // the walks all the way that take more streets, after the first drawing (40-live.js liveWalks): on one network, on two,
  // and on a phone; none to add from the middle of Paris by day
  walks_after_the_first_drawing: ["watch", "clickP", "settle", "walked"],
  walks_after_the_first_drawing_mobile: ["gpe", "gain", "settle", "watch", "clickP", "settle", "walked"],
  no_walks_from_the_middle: ["watch", "clickA", "settle", "walked"],
  a_click_during_the_walks: ["watch", "clickP", "drawn", "clickA", "settle", "walked"],
  // the line colours' legend, on a wide view then a close one: the lines it lists, those the map shows off the panel
  legend_lists_the_lines_in_view: ["line", "clickA", "settle", "wide", "legend", "close", "legend"],
  // 2031 against today from Poissy, slower to some places since the RER E takes line J's trains: minutes gained only
  no_loss_against_today: ["gpe", "gain", "settle", "clickPoissy", "settle", "losses"],
  // the same on the access maps, both ways round: jobs within 45 min, minutes to reach them
  no_loss_on_the_access_maps: ["gpe", "access"],
  // the columns on the map's right, opened and closed: where Gambetta is on the screen after each
  panels_leave_the_map_still: ["clickA", "settle", "where", "detail", "where", "params", "where", "detail-x", "where", "params-x", "where"],
  // the corner's "i": on loading, clicked, clicked again
  the_corner_names_the_sources: ["credits", "i", "credits", "i", "credits"],
  the_corner_names_the_generated_lines: ["i", "credits", "gpe", "settle", "credits"],
  // what the chevrons do, said once: on today's network, on another, back and forth, once used
  the_arrows_are_explained_once: ["clickA", "settle", "hint", "gpe", "settle", "hint", "turn", "settle", "hint", "turn", "settle", "hint"],
  the_arrows_are_explained_without_an_isochrone: ["gpe", "settle", "hint"],
  // a tablet held upright: the networks beside the trip panel, the Parameters over it
  a_tablet_keeps_its_networks_in_reach: ["tablet", "clickA", "settle", "detail", "bar", "params", "bar"],
};
// a phone's width ("_mobile": reporting 4 GB, the low-memory path; "_phone8": 8 GB)
const PHONE_GB = { _mobile: 4, _phone8: 8 };
const P = { lng: 3.2994, lat: 48.5589 };  // Provins
const POISSY = { lng: 2.0410, lat: 48.9330 };
const L = { lng: 2.3104, lat: 48.8836 };  // 42 rue de Lévis (the user's report: cells timed slower on the 2031 network)

async function run(name, steps) {
  const dir = mkdtempSync(tmpdir() + "/page-test-"), port = 9300 + Math.floor(Math.random() * 600);
  const ch = spawn("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    ["--headless=new", `--remote-debugging-port=${port}`, `--user-data-dir=${dir}`, "--use-angle=swiftshader",
     "--enable-unsafe-swiftshader", "about:blank"], { stdio: "ignore" });
  try {
    let t;
    for (let i = 0; i < 100 && !t; i++) {
      await sleep(200);
      try { t = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find(x => x.type === "page"); } catch {}
    }
    const ws = new WebSocket(t.webSocketDebuggerUrl);
    await new Promise(r => ws.onopen = r);
    let id = 0;
    const pend = new Map();
    ws.onmessage = e => { const m = JSON.parse(e.data); if (pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); } };
    const send = (method, params = {}) => new Promise(r => { const i = ++id; pend.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
    const ev = async x => (await send("Runtime.evaluate", { expression: x, returnByValue: true, awaitPromise: x.startsWith("(async") })).result?.result?.value;
    const gb = Object.entries(PHONE_GB).find(([k]) => name.endsWith(k))?.[1], phone = !!gb;
    if (phone) await send("Page.enable");
    if (phone) await send("Page.addScriptToEvaluateOnNewDocument", {
      source: `Object.defineProperty(Navigator.prototype, "deviceMemory", { get: () => ${gb} })` });
    await send("Emulation.setDeviceMetricsOverride", phone ? { width: 400, height: 860, deviceScaleFactor: 2, mobile: true }
                                                           : { width: 1280, height: 860, deviceScaleFactor: 1, mobile: false });
    await send("Page.navigate", { url: URL });
    for (let i = 0; i < 240; i++) {
      await sleep(500);
      if (await ev("typeof live !== 'undefined' && !!live.idx && typeof stat !== 'undefined' && !!stat.scenarios") === true) break;
    }
    const settle = async () => {
      await sleep(500);
      for (let i = 0; i < 400; i++) { await sleep(500); if (await ev(`!live.busy && !live.pending && live.meta?.walks !== "later"`) === true) break; }
    };
    const set = (sel, v) => ev(`(() => { const s = document.getElementById("${sel}"); s.value = "${v}"; s.dispatchEvent(new Event("change")); return 1 })()`);
    const busy = () => ev("live.busy");
    const during = [];  // was a query computing when the setting changed? (else the case tests nothing)
    for (const s of steps) {
      if (s === "clickA") await ev(`liveQuery({lng: ${A.lng}, lat: ${A.lat}}), 1`);
      if (s === "clickL") await ev(`liveQuery({lng: ${L.lng}, lat: ${L.lat}}), 1`);
      if (s === "clickP") await ev(`liveQuery({lng: ${P.lng}, lat: ${P.lat}}), 1`);
      if (s === "clickPoissy") await ev(`liveQuery({lng: ${POISSY.lng}, lat: ${POISSY.lat}}), 1`);
      // every drawing noted: its bytes, whether the walks are in, and what the hover box would ask at that moment
      if (s === "watch") await set("fine-detail", 1);  // the finer map, off by default
      if (s === "watch") await ev(`(() => { window.drawings = []; const draw = liveShow;
        liveShow = async (buf, meta, at, again) => { await draw(buf, meta, at, again);
          drawings.push({ buf: buf.slice(0, LIVE.n_cells), walks: meta.walks ?? null, again: !!again, hover: walksOff(), lng: at.lng, step: meta.step,
                          fine: fineWanted() !== null }); }; return 1 })()`);
      if (s === "drawn") for (let i = 0; i < 2000 && !(await ev("drawings.length > 0 && !live.busy")); i++) await sleep(2);
      if (s === "walked") during.push(JSON.parse(await ev(`(async () => {
        const D = drawings.filter(d => d.step === 60), first = D[0], last = D[D.length - 1], n = LIVE.n_cells, changed = [];
        if (first.lng === last.lng) for (let k = 0; k < n; k++) if (first.buf[k] !== last.buf[k]) changed.push(k);
        const ask = async (k, off) => { const r = await (await apiFetch("/api/route?lat=" + live.origin.lat.toFixed(6) + "&lon=" + live.origin.lng.toFixed(6) +
          "&dep=" + document.getElementById("live-dep").value + "&scenario=" + live.meta.scenario + "&cell=" + k + off)).json(); return [r.minutes, !!r.walk_only]; };
        const k = changed[Math.floor(changed.length / 2)] ?? first.buf.findIndex(v => v > 40 && v < 255);
        return JSON.stringify({ low: LOW_MEMORY, drawings: D.map(({ buf, ...d }) => d), changed: changed.length,
          slower: changed.filter(k => last.buf[k] > first.buf[k]).length, cell: [first.buf[k], last.buf[k]],
          without: await ask(k, "&walks=0"), now: await ask(k, walksOff()), state: live.meta.walks ?? null }); })()`)));
      if (s === "wide") await ev(`map.jumpTo({ center: [${A.lng}, ${A.lat}], zoom: 10 }), 1`);
      if (s === "close") await ev(`map.jumpTo({ center: [${A.lng}, ${A.lat}], zoom: 14.5 }), 1`);
      if (s === "legend") { await sleep(1000); during.push(JSON.parse(await ev(`JSON.stringify((() => {
        const box = map.getContainer().getBoundingClientRect(), p = document.querySelector(".panel").getBoundingClientRect(), shown = new Set();
        for (let y = box.top; y < box.bottom; y += 3) for (let x = box.left; x < box.right; x += 3) {
          if (x >= p.left && x < p.right && y >= p.top && y < p.bottom) continue;
          const k = gridAt(map.unproject([x - box.left, y - box.top]));
          if (k !== null && live.tt[k] < live.cut && live.tags[k] > 1) shown.add(tagInfo(live.tags[k]).name);
        }
        const rows = [...document.querySelectorAll("#live-lines > .key")].map(e => [...e.childNodes].filter(n => n.nodeType === 3).map(n => n.textContent).join("").trim());
        return { shown: [...shown], rows, all: live.byLine ? live.byLine.rows.map(r => r[0]) : rows }; })())`))); }
      if (s === "losses") during.push(JSON.parse(await ev(`JSON.stringify((() => {
        const out = { ref: live.meta.ref, slower: 0, lossColours: 0, text: null };
        for (let k = 0; k < LIVE.n_cells; k++) {
          if (live.gcls[k] >= SLOWER_CLS) out.lossColours++;
          if (live.tt[k] < live.cut && live.tt[k] > live.base[k]) { out.slower++; live.hoverLngLat = null; out.text = out.text || liveTimeText(k); }
        }
        return { ...out, keys: document.getElementById("live-keys").textContent }; })())`)));
      if (s === "access") for (const kind of ["reach", "needed"]) {
        await set("reach-kind", kind); await set("reach-mode", "gain"); await ev(`setTab("jobs"), 1`);
        const text = `document.getElementById("reach-unit").textContent`, now = `(${kind === "reach" ? "stat.reach" : "stat.needed"}) && /[+−]/.test(document.getElementById("reach-ticks").textContent)`;
        for (let i = 0; i < 120 && !(await ev(`!!(${now})`)); i++) await sleep(250);
        during.push(JSON.parse(await ev(`JSON.stringify((() => { try {
          const out = { kind: "${kind}", ref: gainRef(), fewer: 0, coloured: 0, more: 0, text: ${text} };
          const see = (g, x, least) => { const c = stat.cls[g] !== 255 && stat.cls[g] > 0;
            if (x <= -least) { out.fewer++; if (c) out.coloured++; } else if (x >= least && c) out.more++; };
          if ("${kind}" === "reach") {
            const a = reachView(scenario(), 1, stat.cut), b = reachView(out.ref, 1, stat.cut);
            for (let k = 0; k < a.n; k++) { const j = b.inv[a.idx[k]]; if (j >= 0) see(a.idx[k], a.vals[k] * a.meta.unit - b.vals[j] * b.meta.unit, 1000); }
          } else {
            const a = stat.needed, b = stat.neededs[out.ref];
            for (let k = 0; k < a.meta.n; k++) { const j = b.inv[a.idx[k]]; if (j >= 0) see(a.idx[k], neededAt(b, 1, j) - neededAt(a, 1, k), 1); }
          }
          return out; } catch (e) { return { error: String(e) }; } })())`)));
      }
      if (s === "timed") await ev(`(() => { const c = document.getElementById("live-timed"); if (!c.checked) c.click(); return 1 })()`);
      if (s === "gain") await set("live-mode", "gain");
      if (s === "today") await set("scenario", "current");
      if (s === "menus") during.push(JSON.parse(await ev(`JSON.stringify(["live-mode", "reach-mode", "city-mode"].map(id => {
        const m = document.getElementById(id); return { shown: m.value, offered: [...m.options].map(o => o.value) }; }))`)));
      if (s === "check") during.push(JSON.parse(await ev(`JSON.stringify((() => { try {
        // cells slower than on the compared network, and the panel's reach at 60 min against the minutes drawn
        let slower = 0, pop = 0, jobs = 0;
        const P = popOfGrid(), J = jobsOfGrid();
        for (let k = 0; k < LIVE.n_cells; k++) {
          if (live.tt[k] < 255 && live.base[k] < 255 && live.tt[k] > live.base[k]) slower++;
          if (live.tt[k] <= 60) { pop += P[k]; jobs += J[k]; }
        }
        return { low: LOW_MEMORY, timed: live.meta.timed, ref: live.meta.ref, slower, clamped: live.clamped ? live.clamped.reduce((a, b) => a + b, 0) : 0,
                 pop60: Math.round(pop), panel_pop60: live.meta.reach_pop[60], jobs60: Math.round(jobs), panel_jobs60: live.meta.reach_jobs[60] };
      } catch (e) { return { error: String(e), hint: document.getElementById("live-hint")?.textContent.slice(0, 200),
                             timing: document.getElementById("live-timing")?.textContent.slice(0, 200) }; } })())`)));
      if (s === "detail") await ev(`detailOpen({ lng: ${B.lng}, lat: ${B.lat} }), 1`);  // the panel itself: detail_online.mjs
      if (s === "detail-x") await ev(`document.querySelector("#detail .detail-x").click(), 1`);
      if (s === "params") await ev(`document.getElementById("params-btn").click(), 1`);
      if (s === "params-x") await ev(`document.getElementById("params-close").click(), 1`);
      if (s === "i") { await ev(`document.querySelector(".maplibregl-ctrl-attrib-button").click(), 1`); await sleep(300); }
      if (s === "credits") during.push(JSON.parse(await ev(`JSON.stringify([".maplibregl-ctrl-attrib-inner", ".ours"].map(c => {
        const e = document.querySelector(".maplibregl-ctrl-attrib " + c); return e?.getClientRects().length ? e.textContent : ""; }).concat(LIVE.day))`)));
      if (s === "turn") await ev(`document.querySelector("#live-scale .turn").click(), 1`);
      if (s === "hint") during.push(JSON.parse(await ev(`JSON.stringify((() => { const h = [...document.querySelectorAll(".turn-hint")].filter(e => e.getClientRects().length);
        return { hint: h.map(e => e.textContent), seen: localStorage.getItem("idf-turns"), mode: document.getElementById("live-mode").value }; })())`)));
      if (s === "tablet") await send("Emulation.setDeviceMetricsOverride", { width: 800, height: 1200, deviceScaleFactor: 1, mobile: false });
      if (s === "bar") { await sleep(600); during.push(JSON.parse(await ev(`JSON.stringify((() => {
        const last = [...document.querySelectorAll(".net-list.on-map .opt")].pop().getBoundingClientRect(), view = document.getElementById("view-select").getBoundingClientRect();
        const params = document.getElementById("params"), r = params.getBoundingClientRect();
        return { gap: view.left - last.right, map: map.getContainer().clientWidth, open: document.documentElement.classList.contains("detail-open"),
                 params: !params.hidden && params.contains(document.elementFromPoint(r.left + r.width / 2, r.top + 30)) }; })())`))); }
      if (s === "where") { await sleep(800); during.push(JSON.parse(await ev(`JSON.stringify((() => { const r = map.getCanvas().getBoundingClientRect(),
        p = map.project([${A.lng}, ${A.lat}]); return { x: r.x + p.x, y: r.y + p.y, width: r.width }; })())`))); }
      if (s === "clickB") await ev(`liveQuery({lng: ${B.lng}, lat: ${B.lat}}), 1`);
      if (s === "settle") await settle();
      if (s === "line") { if (await busy()) during.push(s); await set("live-color", "line"); }
      if (s === "gpe") { during.push(await busy()); await set("scenario", "gpe2031"); }
      if (s === "tick") {
        during.push(await busy());
        await ev(`(() => { const c = document.getElementById("stepfree"); c.checked = true; c.dispatchEvent(new Event("change")); return 1 })()`);
      }
    }
    await settle();
    const shown = JSON.parse(await ev(`JSON.stringify({ wanted: scenario(), drawn: live.meta?.scenario,
      tags: !!live.tags, line_mode: lineMode(), origin: live.origin,
      lines: [...(live.lineById || new Map()).values()].filter(l => l.mode === "metro").map(l => l.name) })`));
    return { name, during, ...shown };
  } finally {
    ch.kill();
    await sleep(300);
    rmSync(dir, { recursive: true, force: true });
  }
}

const only = process.argv.slice(3);
for (const [name, steps] of Object.entries(CASES)) if (!only.length || only.includes(name)) console.log(JSON.stringify(await run(name, steps)));
process.exit(0);
