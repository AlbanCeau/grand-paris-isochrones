// Phone-sized exploration of the page: a list of views (actions then a screenshot), for review by eye.
//   node scripts/phone_explore.mjs OUTDIR [URL] [DPR] [VIEW-REGEX]   (not a test: screenshots to review by eye)
//   uv run --no-project --with pillow python scripts/phone_sheets.py OUTDIR   (three shots per sheet)
import { spawn } from "node:child_process"; import { mkdtempSync, writeFileSync, mkdirSync } from "node:fs";
const OUT = process.argv[2], URL = process.argv[3] || "http://127.0.0.1:8778/", DPR = +(process.argv[4] || 3);
mkdirSync(OUT, { recursive: true });
const dir = mkdtempSync(OUT + "/prof-"), port = 9500 + Math.floor(Math.random() * 90);
const ch = spawn("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", ["--headless=new", `--remote-debugging-port=${port}`, `--user-data-dir=${dir}`, "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "about:blank"], { stdio: "ignore" });
const sleep = ms => new Promise(r => setTimeout(r, ms));
let send, ev;
const idle = async (extra = 1500) => {
  for (let i = 0; i < 1200; i++) { await sleep(200); if (await ev("!live.busy && !live.pending && map.loaded() && !map.isMoving()") === true) break; }
  await sleep(extra);
};
const shot = async name => {
  const r = await send("Page.captureScreenshot", { format: "png" });
  writeFileSync(`${OUT}/${name}.png`, Buffer.from(r.result.data, "base64"));
  const st = await ev(`JSON.stringify({ z: +map.getZoom().toFixed(2), tab: stat.tab, scen: document.getElementById("scenario").value,
    color: document.getElementById("live-color").value, mode: document.getElementById("live-mode").value,
    legend: ["live-legend", "live-keys", "live-lines", "legend", "reach-section"].map(id => { const e = document.getElementById(id); if (!e) return id + ":-"; const r = e.getBoundingClientRect(); return id + ":" + (r.height > 0 && r.top < innerHeight - parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--sheet-h") || 150) ? "seen" : r.height > 0 ? "under-sheet" : "hidden"); }).join(" "),
    ratio: map.getPixelRatio(), tt: !!live.tt, ready: smooth.layers['live-tt']?.ready, lost: map.painter.context.gl.isContextLost(), glerr: map.painter.context.gl.getError(), vis: map.getLayoutProperty('live-tt','visibility'), err: window.__errs || [] })`);
  console.log(name, st);
};
const go = (lng, lat, z) => ev(`map.jumpTo({center:[${lng},${lat}], zoom:${z}}), 1`);
const sel = (id, v) => ev(`(() => { const s = document.getElementById("${id}"); s.value = "${v}"; s.dispatchEvent(new Event("change")); return s.value })()`);
const tab = t => ev(`document.querySelector('[data-tab="${t}"]').click(), 1`);
const sheet = open => ev(`sheetOpen(${open}), 1`);
const click = async (lng, lat) => console.log('click', await ev(`liveQuery({lng:${lng}, lat:${lat}}).then(() => 'ok ' + !!live.tt, e => 'ERR ' + e)`), await ev(`JSON.stringify({hint: document.getElementById('live-hint').textContent.slice(0,150), timing: document.getElementById('live-timing').textContent.slice(0,100), busy: live.busy})`));

const VIEWS = [
  ["00-start", async () => {}],
  // linework spots
  ["10-rosny-z12", async () => go(2.483, 48.876, 12)],
  ["11-rosny-z13.5", async () => go(2.483, 48.876, 13.5)],
  ["12-rosny-z15", async () => go(2.483, 48.876, 15)],
  ["13-noisy-sec-z13", async () => go(2.455, 48.890, 13)],
  ["14-montgeron-z13", async () => go(2.455, 48.705, 13)],
  ["15-paris-z12", async () => go(2.35, 48.86, 12)],
  ["16-paris-z14", async () => go(2.345, 48.858, 14)],
  ["17-defense-z13", async () => go(2.24, 48.892, 13)],
  ["18-stdenis-z13", async () => go(2.35, 48.92, 13)],
  ["19-juvisy-z13", async () => go(2.385, 48.69, 13)],
  ["20-gare-nord-z14", async () => go(2.357, 48.882, 14)],
  ["21-massy-z13", async () => go(2.27, 48.728, 13)],
  ["22-region-z9", async () => go(2.4, 48.8, 9)],
  ["23-inner-z10.5", async () => go(2.40, 48.86, 10.5)],
  ["24-north-z11.5", async () => go(2.40, 48.91, 11.5)],
  // views and legends
  ["30-iso-paris", async () => { await go(2.35, 48.84, 10.5); await click(2.346, 48.862); }],
  ["31-iso-paris-z14", async () => go(2.346, 48.862, 14)],
  ["32-color-line", async () => { await go(2.35, 48.84, 10.5); await sel("live-color", "line"); }],
  ["33-color-speed", async () => sel("live-color", "speed")],
  ["34-gpe-time", async () => { await sel("live-color", "time"); await sel("scenario", "gpe2031"); await sleep(2000); await click(2.395, 48.735); }],
  ["35-gpe-gain", async () => { await sel("live-mode", "gain"); await sleep(1500); }],
  ["36-gpe-gain-sheet-open", async () => sheet(true)],
  ["37-city", async () => { await sheet(false); await tab("city"); }],
  ["38-pop", async () => tab("pop")],
  ["39-jobs", async () => tab("jobs")],
  ["40-jobs-gain", async () => sel("reach-mode", "gain")],
  ["41-iso-back", async () => { await tab("iso"); await sel("scenario", "current"); }],
  ["42-density", async () => { await ev(`(() => { const r = document.querySelector('input[name=density][value=pop]'); r.checked = true; r.dispatchEvent(new Event("change", {bubbles:true})); return 1 })()`); }],
  ["43-tap-card", async () => { await ev(`(() => { const r = document.querySelector('input[name=density][value=none]'); r.checked = true; r.dispatchEvent(new Event("change", {bubbles:true})); return 1 })()`);
    const p = await ev(`JSON.stringify(map.project([2.40, 48.80]))`); const { x, y } = JSON.parse(p);
    for (const type of ["touchStart", "touchEnd"]) await send("Input.dispatchTouchEvent", { type, touchPoints: type === "touchEnd" ? [] : [{ x, y }] }); }],
  ["44-stepfree", async () => { await ev(`(() => { const c = [...document.querySelectorAll("input[type=checkbox]")].find(c => /stepfree|step/i.test(c.id + c.name)); if (c) { c.click(); } return !!c })()`); }],
  // zooming: a shot right after the zoom ends (tiles paused while zooming on phones)
  ["50-zoom-in-quick", async () => { await go(2.35, 48.86, 11); await idle(); await ev(`map.easeTo({zoom:14, duration:600}), 1`); await sleep(900); }],
  ["51-wait", async () => { await sleep(5000); }],
];

try {
  let t; for (let i = 0; i < 50; i++) { await sleep(200); try { t = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find(x => x.type === "page"); if (t) break; } catch {} }
  const ws = new WebSocket(t.webSocketDebuggerUrl); await new Promise(r => ws.onopen = r);
  let id = 0; const pend = new Map(); ws.onmessage = e => { const m = JSON.parse(e.data); if (pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); } };
  send = (method, params = {}) => new Promise(r => { const i = ++id; pend.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
  ev = async x => { const r = await send("Runtime.evaluate", { expression: x, returnByValue: true, awaitPromise: true }); return r.result?.result?.value ?? JSON.stringify(r.result?.exceptionDetails?.exception?.description || r); };
  await send("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: DPR, mobile: true });
  await send("Emulation.setTouchEmulationEnabled", { enabled: true });
  await send("Page.addScriptToEvaluateOnNewDocument", { source: "window.__errs=[]; addEventListener('error', e => __errs.push(String(e.message).slice(0,120))); addEventListener('unhandledrejection', e => __errs.push(String(e.reason).slice(0,120)));" });
  await send("Page.navigate", { url: URL });
  for (let i = 0; i < 240; i++) { await sleep(500); if (await ev("typeof live !== 'undefined' && !!live.idx && !staticApi.downloading") === true) break; }
  await ev(`(() => { const s = staticApi.calls.set.bind(staticApi.calls); staticApi.calls.set = (id, c) => s(id, { resolve: c.resolve, reject: e => { __errs.push('W:' + e.message.slice(0, 200)); c.reject(e); } }); return 1 })()`);
  const only = process.argv[5] ? new RegExp(process.argv[5]) : null;
  for (const [name, act] of VIEWS) {
    if (only && !only.test(name)) continue;
    await act(); await idle(name.startsWith("50") ? 0 : 1500); await shot(name);
  }
} finally { ch.kill(); }
process.exit(0);
