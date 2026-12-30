// What using the map makes it do, in headless Chrome, for tests/test_page_use.py: the pointer moved over it (95-hover.js) and the finer map
// (70-fine.js). One JSON line per case.
//   node tests/js/page_use.mjs URL [case ...]
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";

const [URL_, ...pick] = process.argv.slice(2), sleep = ms => new Promise(r => setTimeout(r, ms));
const CHROME = process.env.IDF_CHROME || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const CLICK = `(async () => { const wait = ms => new Promise(r => setTimeout(r, ms)); liveQuery({ lng: 2.3462, lat: 48.8620 }, 60);
  do await wait(50); while (live.busy || live.pending || live.meta?.walks === "later" || !live.origin); return 1; })()`;
const QUIET = `(async () => { for (let i = 0, still = 0; i < 200 && still < 5; i++) { await new Promise(r => setTimeout(r, 100)); still = map.loaded() && !map.isMoving() ? still + 1 : 0; } return 1; })()`;
// the hovered cell's mark on the screen, where the map shows that cell, the pointer's cell, and the panel
const MARK = `(() => { const e = document.querySelector("svg.hover-cell"), shown = !!e && e.style.display !== "none", b = shown && e.firstElementChild.getBoundingClientRect(), o = map.getContainer().getBoundingClientRect();
  const q = hovered === null ? [] : cellRing(DATA.grid, hovered).map(c => map.project(c)), x = q.map(p => p.x + o.left), y = q.map(p => p.y + o.top);
  return { shown, hovered, mark: shown ? [b.left, b.top, b.right, b.bottom] : null, cell: q.length ? [Math.min(...x), Math.min(...y), Math.max(...x), Math.max(...y)] : null,
    dark: shown ? +e.style.opacity : null, panel: info.style.display !== "none", text: info.innerText, minutes: hovered === null || !live.tt ? null : live.tt[DATA.grid.cell[hovered]] }; })()`;
const FINE = `(async () => { for (let i = 0; i < 600 && (fineState.busy || fineState.timer || i < 10); i++) await new Promise(r => setTimeout(r, 100));
  return { shown: !!live.fine?.shown, asked: window.asked, level: document.getElementById("fine-detail").value }; })()`;
const level = v => `(() => { const e = document.getElementById("fine-detail"); e.value = "${v}"; e.dispatchEvent(new Event("change")); return 1; })()`;
const WATCH = `(() => { window.asked = 0; const f = apiFetch; apiFetch = (p, ...a) => { if (p.startsWith("/api/fine")) window.asked++; return f(p, ...a); }; return 1; })()`;
const CASES = {
  async hover({ ev, mouse }) {
    const out = {};
    for (const [name, before] of [["no isochrone", "1"], ["isochrone", CLICK]]) {
      await ev(before); await mouse(700, 400); await ev(QUIET);
      await ev("window.frames_ = 0; window.cells = new Set(); window.count ||= map.on('render', () => { window.frames_++; }); 1");
      for (let i = 0; i < 40; i++) { await mouse(700 + 6 * i, 400 + 3 * i); await ev("window.cells.add(hovered); 1"); await sleep(16); }
      const [x, y] = await ev(`(() => { const p = map.project([2.3790, 48.8545]), o = map.getContainer().getBoundingClientRect(); return [Math.round(p.x + o.left), Math.round(p.y + o.top)]; })()`);
      await mouse(x, y);  // a place where people live, just after another
      await sleep(200);  // the last move, read HOVER_MS later at most
      out[name] = { frames: await ev("window.frames_"), cells: await ev("window.cells.size"), at: await ev(MARK),
                    under: await ev(`(() => { const o = map.getContainer().getBoundingClientRect(); return cellAt(map.unproject([${x} - o.left, ${y} - o.top]))?.id ?? null; })()`) };
    }
    await ev("map.jumpTo({ center: [2.36, 48.85], zoom: 12.7 }); 1"); out.moved = await ev(MARK);  // the map under a still pointer
    await mouse(800, 500); await mouse(810, 506);  // one read, one waiting, and the pointer gone before its time
    await mouse(120, 200); await sleep(200); out.left = await ev(MARK);
    await mouse(800, 500); await sleep(200); out.back = await ev(MARK);  // the same words again: shown again
    return out;
  },
  // the map at rest after two zooms, and the same once drawn again: the former zoom's dots must be gone already (20-map.js)
  async zoomed({ ev, picture }) {
    await ev(QUIET);
    for (const z of [14, 12.9]) { await ev(`map.jumpTo({ center: [2.37, 48.853], zoom: ${z} }); 1`); await ev(QUIET); await sleep(1000); }
    const rest = await picture(), dots = await ev("map.queryRenderedFeatures({ layers: ['stations'] }).length");
    await ev("map.triggerRepaint(); 1"); await sleep(500);
    return { dots, same: rest === await picture() };
  },
  async finer({ ev }) {
    const out = {};
    await ev(WATCH); await ev(CLICK); await ev("map.jumpTo({ center: [2.3462, 48.8620], zoom: 15 }); 1"); await ev(QUIET);
    out.standard = await ev(FINE);
    await ev(level(1)); out.detailed = await ev(FINE);
    await ev(level(0)); out.again = await ev(FINE);
    return out;
  },
};

let PORT = 12000 + Math.floor(Math.random() * 890);
async function run(name) {
  const dir = mkdtempSync(tmpdir() + "/page-use-"), port = PORT++;
  const ch = spawn(CHROME, ["--headless=new", `--remote-debugging-port=${port}`, `--user-data-dir=${dir}`, "--window-size=1300,900", "--use-angle=swiftshader",
    "--enable-unsafe-swiftshader", "--lang=fr-FR", "about:blank"], { stdio: "ignore" });
  try {
    let t;
    for (let i = 0; i < 100 && !t; i++) { await sleep(200); try { t = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find(x => x.type === "page"); } catch {} }
    const ws = new WebSocket(t.webSocketDebuggerUrl);
    await new Promise(r => ws.onopen = r);
    let id = 0;
    const pend = new Map(), errors = [];
    ws.onmessage = e => { const m = JSON.parse(e.data); if (m.id) { pend.get(m.id)?.(m); pend.delete(m.id); }
      else if (m.method === "Runtime.exceptionThrown") errors.push(m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text); };
    const send = (method, params = {}) => new Promise(r => { const i = ++id; pend.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
    const ev = async x => { const r = (await send("Runtime.evaluate", { expression: x, returnByValue: true, awaitPromise: true })).result;
      if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text); return r.result.value; };
    const mouse = (x, y) => send("Input.dispatchMouseEvent", { type: "mouseMoved", x, y });
    const picture = async () => (await send("Page.captureScreenshot", { format: "png", clip: { x: 500, y: 250, width: 500, height: 400, scale: 1 } })).result.data;
    await send("Runtime.enable"); await send("Page.enable"); await send("Browser.setDownloadBehavior", { behavior: "deny" });
    await send("Page.navigate", { url: URL_ });
    for (let i = 0; i < 240; i++) { await sleep(250); if (await ev("(() => { try { return !!live.idx && !staticApi.downloading && map.loaded(); } catch { return false; } })()")) break; }
    return { name, out: await CASES[name]({ ev, mouse, picture }), errors };
  } catch (e) { return { name, error: String(e), errors: [] }; }
  finally { ch.kill(); await sleep(300); rmSync(dir, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 }); }
}
await Promise.all((pick.length ? pick : Object.keys(CASES)).map(async n => console.log(JSON.stringify(await run(n)))));
