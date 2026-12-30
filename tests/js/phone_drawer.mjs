// The map on a phone, in headless Chrome, for tests/test_phone_drawer.py: the opening view, the drawer (97-mobile.js), its second page, the
// Parameters (99-params.js), under a finger's gestures, the isochrone greyed while the next one computes (40-live.js), and the numbers of
// every colour scale (00-palettes.js). One JSON line per case.
//   node tests/js/phone_drawer.mjs URL [case ...]
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";

const [URL_, ...pick] = process.argv.slice(2), sleep = ms => new Promise(r => setTimeout(r, ms));
const CHROME = process.env.IDF_CHROME || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
// the drawer, its page beside it and the handle: left, top, width, height
const STATE = `(() => { const box = e => { const b = document.querySelector(e).getBoundingClientRect(); return [b.left, b.top, b.width, b.height].map(Math.round); };
  const p = document.querySelector(".panel"), q = document.getElementById("params"), seen = e => getComputedStyle(e).visibility === "visible" && e.getBoundingClientRect().height > 0;
  return { open: sheet.open, drawer: box(".panel"), handle: box("#sheet-handle"), drawerSeen: seen(p), params: q.hidden ? null : box("#params"),
    scaleSeen: seen(document.getElementById("live-legend")), hiddenPx: p.scrollHeight - p.clientHeight, screen: [innerWidth, innerHeight], cut: document.getElementById("live-cut").value }; })()`;
// each number's middle against the middle of the gap between the colours it separates, px; the room between two numbers
const SCALE = `(id => { const c = [...document.getElementById(id + "ramp").children].map(e => e.getBoundingClientRect()), t = [...document.getElementById(id + "ticks").children];
  const text = t.map(e => { const g = document.createRange(); g.selectNodeContents(e); return g.getBoundingClientRect(); }), said = t.map((e, k) => k).filter(k => t[k].textContent);
  return { colors: c.length, places: t.length, labels: t.map(e => e.textContent),
    off: Math.max(...said.filter(k => k > 0 && k < c.length).map(k => Math.abs((text[k].left + text[k].right) / 2 - (c[k - 1].right + c[k].left) / 2))),
    room: Math.min(...said.slice(1).map((k, i) => text[k].left - text[said[i]].right)) }; })`;
const OPEN = [["tap", 187, 792]], label = [300, 532];  // the handle, closed; an empty place of the open drawer
const SHARE = `(() => { const b = document.getElementById("share-phone").getBoundingClientRect(); return [b.left + b.width / 2, b.top + b.height / 2]; })()`;
const SAID = `(() => { const b = document.getElementById("share-phone"), r = b.getBoundingClientRect(); return { says: b.textContent, given, link: mapLink(), bar: location.href, box: [r.left, r.top, r.width, r.height],
  others: [...document.querySelectorAll(".tools > :not(#share-phone)")].filter(e => e.getBoundingClientRect().height > 0).length }; })()`;
const CASES = {
  opening: [["state"], ["js", `(() => { const p = map.project([2.3488, 48.8534]), b = map.getBounds(); return { paris: [Math.round(p.x), Math.round(p.y)], across: b.getEast() - b.getWest() }; })()`]],
  tapped: [...OPEN, ["state"], ["tap", 187, 452], ["state"]],
  pulled: [["swipe", 187, 792, 187, 740], ["state"], ["swipe", 187, 452, 187, 520], ["state"], ...OPEN, ["swipe", 187, 452, 187, 462], ["state"]],
  swiped: [...OPEN, ["swipe", ...label, 60, 536], ["state"], ["swipe", 80, 562, 330, 560], ["state"], ["swipe", ...label, 240, 533, 600], ["state"]],
  button: [...OPEN, ["js", `(() => { const b = document.getElementById("params-btn").getBoundingClientRect(); return [b.left + 40, b.top + 12]; })()`, "tap"], ["state"],
           ["js", `(() => { const b = document.getElementById("params-close").getBoundingClientRect(); return [b.left + 5, b.top + 8]; })()`, "tap"], ["state"]],
  slider: [...OPEN, ["js", `(() => { const b = document.getElementById("live-cut").getBoundingClientRect(); return [b.left + b.width * 0.45, b.top + b.height / 2]; })()`, "slide"], ["state"]],
  map_touched: [...OPEN, ["tap", 187, 250], ["state"]],
  widened: [...OPEN, ["swipe", ...label, 60, 536], ["size", 1100, 800], ["js", `({ params: !document.getElementById("params").hidden, right: Math.round(innerWidth - document.getElementById("params").getBoundingClientRect().right),
      panel: getComputedStyle(document.querySelector(".panel")).visibility, handle: getComputedStyle(document.getElementById("sheet-handle")).display })`], ["size", 375, 812], ["state"]],
  // Share (96-export.js), with the phone's own menu, the menu closed without a choice, and where there is none
  shared: [["js", `(async () => { const wait = ms => new Promise(r => setTimeout(r, ms)); liveQuery({ lng: 2.3744, lat: 48.8443 }, 60); do await wait(50); while (live.busy || live.pending || live.meta?.walks === "later" || !live.origin);
      window.given = []; window.menu = f => Object.defineProperty(navigator, "share", { value: f, configurable: true }); menu(async d => { given.push(d); }); return 1; })()`],
    ["js", SHARE, "tap"], ["js", SAID], ["js", `(menu(async () => { throw new DOMException("closed", "AbortError"); }), 1)`], ["js", SHARE, "tap"], ["js", SAID],
    ["js", "(menu(undefined), 1)"], ["js", SHARE, "tap"], ["js", SAID], ...OPEN, ["js", `getComputedStyle(document.getElementById("share-phone").parentElement).display`]],
  // answers held back: whether the isochrone is greyed, and how colourful the screen is, before, during and after
  stale: [["js", `(async () => { const wait = ms => new Promise(r => setTimeout(r, ms)), real = apiFetch, out = {}; let hold = null, let_go = () => {};
    apiFetch = async (p, ...a) => { if (hold && p.startsWith("/api/tt") && !p.includes("&walks=1")) await hold; return real(p, ...a); };
    const held = () => { let free; const mine = hold = new Promise(r => { free = r; }); let_go = () => { if (hold === mine) hold = null; free(); }; };
    const idle = async () => { for (let i = 0; i < 400 && (live.busy || live.pending || live.meta?.walks === "later"); i++) await wait(50); };
    const look = name => new Promise(r => { map.once("render", () => { const gl = map.painter.context.gl, w = gl.drawingBufferWidth, h = gl.drawingBufferHeight, d = new Uint8Array(w * h * 4);
      gl.readPixels(0, 0, w, h, gl.RGBA, gl.UNSIGNED_BYTE, d); let s = 0; for (let i = 0; i < d.length; i += 4) s += Math.max(d[i], d[i + 1], d[i + 2]) - Math.min(d[i], d[i + 1], d[i + 2]);
      out[name] = { grey: !!live.stale, chroma: s / (w * h) }; r(); }); map.triggerRepaint(); });
    held(); liveQuery({ lng: 2.3744, lat: 48.8443 }, 60); await wait(600); await look("the first click"); let_go(); await idle(); await look("its map");
    held(); liveQuery({ lng: 2.3275, lat: 48.8420 }, 60); await look("just after another"); await wait(600); await look("while it computes");
    liveQuery({ lng: 2.30, lat: 48.85 }, 60); const go = let_go; held(); go(); while (live.origin.lng !== 2.3275) await wait(20); await look("its map, a third asked for");
    let_go(); await idle(); await look("the third's map");
    held(); document.getElementById("live-dep").value = [...document.getElementById("live-dep").options].find(o => o.value !== document.getElementById("live-dep").value).value; document.getElementById("live-dep").dispatchEvent(new Event("change"));
    await wait(600); await look("another hour"); let_go(); await idle(); await look("that hour's map");
    held(); liveQuery({ lng: 2.36, lat: 48.86 }, 300); const go2 = let_go; held(); go2(); while (live.origin.lng !== 2.36) await wait(20); await wait(600); await look("a preview, its exact map computing"); let_go(); await idle();
    return out; })()`]],
  scales: [["js", `(async () => { const out = {}, wait = ms => new Promise(r => setTimeout(r, ms)), chosen = (id, v, type = "change") => { const e = document.getElementById(id); e.value = v; e.dispatchEvent(new Event(type)); };
    const at = (name, id) => { out[name] = ${SCALE}(id); };
    for (const c of [15, 45, 60, 120]) { chosen("live-cut", c, "input"); at("time " + c, "live-"); }
    for (const d of ["pop", "jobs"]) { document.querySelector('input[name="density"][value="' + d + '"]').click(); at("density " + d, ""); }
    document.querySelector('input[name="density"][value="none"]').click(); chosen("scenario", "gpe2031");
    for (const t of ["pop", "jobs"]) { document.querySelector('#tabs button[data-tab="' + t + '"]').click();
      for (const kind of ["within", "needed"]) { chosen("reach-kind", kind);
        for (const o of ["reach", "gain", "pct"]) { chosen("reach-mode", o); const before = document.getElementById("reach-ticks").textContent; for (let i = 0; i < 25 && document.getElementById("reach-ticks").textContent === before; i++) await wait(100);
          at([t, kind, o].join(" "), "reach-"); } } }
    return out; })()`]],
};

let PORT = 11000 + Math.floor(Math.random() * 890);  // one each: three phones at once, and two on the same port hang
async function run(name) {
  const dir = mkdtempSync(tmpdir() + "/phone-test-"), port = PORT++;
  const ch = spawn(CHROME, ["--headless=new", `--remote-debugging-port=${port}`, `--user-data-dir=${dir}`, "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--lang=fr-FR", "about:blank"], { stdio: "ignore" });
  try {
    let t;
    for (let i = 0; i < 100 && !t; i++) { await sleep(200); try { t = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find(x => x.type === "page"); } catch {} }
    const ws = new WebSocket(t.webSocketDebuggerUrl);
    await new Promise(r => ws.onopen = r);
    let id = 0;
    const pend = new Map(), errors = [], out = [];
    ws.onmessage = e => { const m = JSON.parse(e.data); if (m.id) { pend.get(m.id)?.(m); pend.delete(m.id); } else if (m.method === "Runtime.exceptionThrown") errors.push(m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text); };
    const send = (method, params = {}) => new Promise(r => { const i = ++id; pend.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
    const ev = async x => {
      const r = (await send("Runtime.evaluate", { expression: x, returnByValue: true, awaitPromise: true })).result;
      if (r?.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text);
      return r?.result?.value;
    };
    const size = (width, height) => send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: true });
    const touch = (type, at) => send("Input.dispatchTouchEvent", { type, touchPoints: at ? [{ x: at[0], y: at[1] }] : [] });
    const tap = async (x, y) => { await touch("touchStart", [x, y]); await sleep(50); await touch("touchEnd"); };
    const swipe = async (x0, y0, x1, y1, ms = 200) => {
      await touch("touchStart", [x0, y0]);
      for (let i = 1; i <= 10; i++) { await sleep(ms / 10); await touch("touchMove", [x0 + (x1 - x0) * i / 10, y0 + (y1 - y0) * i / 10]); }
      await touch("touchEnd");
    };
    const settled = async () => {  // nothing sliding, and the same twice: a busy machine takes its time
      for (let i = 0, last = null; i < 40; i++) {
        const now = await ev(`document.getAnimations().some(a => a.playState === "running") ? null : JSON.stringify(${STATE})`);
        if (now && now === last) return JSON.parse(now);
        last = now; await sleep(300);
      }
      throw new Error("the drawer never settles");
    };
    await send("Browser.setDownloadBehavior", { behavior: "deny" });
    await send("Runtime.enable");
    await size(375, 812);
    await send("Emulation.setTouchEmulationEnabled", { enabled: true });
    await send("Page.navigate", { url: URL_ });
    let ready = false;
    for (let i = 0; i < 240 && !ready; i++) { await sleep(250); ready = await ev("typeof live !== 'undefined' && !!live.idx && !!stat.scenarios && map.loaded()").catch(() => false); }
    if (!ready) throw new Error("the page never opened");
    for (const [k, ...a] of CASES[name]) {
      if (k === "tap") { await tap(...a); await settled(); }
      if (k === "swipe") { await swipe(...a); await settled(); }
      if (k === "size") { await size(...a); await sleep(500); await settled(); }
      if (k === "state") out.push(await settled());
      if (k === "js") { const v = await ev(a[0]); if (a[1] === "tap") { await tap(...v); await settled(); } else if (a[1] === "slide") await swipe(...v, v[0] - 100, v[1]); else out.push(v); }
    }
    console.log(JSON.stringify({ name, out, errors }));
  } finally { ch.kill(); await sleep(300); try { rmSync(dir, { recursive: true, force: true }); } catch {} }
}
const names = pick.length ? pick : Object.keys(CASES);
for (let i = 0; i < names.length; i += 3) await Promise.all(names.slice(i, i + 3).map(n => run(n).catch(e => console.log(JSON.stringify({ name: n, error: String(e.message || e) })))));
