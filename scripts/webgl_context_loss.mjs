// The map after a lost WebGL context (ticket #64): a phone's browser drops the page's GPU context under memory
// pressure or in the background, and gives it back later. Forces a loss and a restore (WEBGL_lose_context) with an
// isochrone shown, in each drawing the map has (smooth at 200 m, squares, the line colouring with its hatch, the finer
// map zoomed in), and compares the map's pixels before the loss and after the restore.
//   node scripts/webgl_context_loss.mjs [URL] [OUTDIR] [--phone] [--tablet] [--never]
// URL: the local export (idf-transit web --serve, 8778 by default). --phone: a phone's screen (headless; no finer map
// there). --tablet: the Android tablet over USB instead of headless Chrome (ticket #41's setup: adb reverse, Chromium's
// remote debugging on 9230, Chromium open: its other tabs are closed). --never: lose the context and never
// restore it: the page must say so, and its reload give back the view and the isochrone.
// Prints a JSON line per case, once restored and again after the same click: diff (share of pixels that changed by
// more than 48 in a channel since before the loss), dark (share of dark pixels, before and after: labels drawn as
// black bars), our custom layers back in the style.
// Exits 1 when a case did not come back: diff over 0.4% (0 headless, 0.15% on the tablet after the fix), or dark
// pixels up by more than 0.05% (the black bars over the squares on the tablet before the fix: diff 0.54%, dark +0.14%).
import { spawn, execFileSync } from "node:child_process";
import { mkdtempSync, writeFileSync, mkdirSync } from "node:fs";
import { tmpdir } from "node:os";

const args = process.argv.slice(2), flags = new Set(args.filter(a => a.startsWith("--")));
const [URL = "http://127.0.0.1:8778/", OUT = ""] = args.filter(a => !a.startsWith("--"));
const PHONE = flags.has("--phone"), TABLET = flags.has("--tablet"), NEVER = flags.has("--never");
const sleep = ms => new Promise(r => setTimeout(r, ms));
if (OUT) mkdirSync(OUT, { recursive: true });

let ch = null, cdp;
if (TABLET) {
  const adb = (...a) => execFileSync("adb", a, { encoding: "utf8", timeout: 20000 });
  adb("shell", "input keyevent KEYCODE_WAKEUP");
  const port = new globalThis.URL(URL).port || "80";
  adb("reverse", `tcp:${port}`, `tcp:${port}`);
  adb("forward", "tcp:9230", "localabstract:chrome_devtools_remote");
  cdp = "http://127.0.0.1:9230";
} else {
  const dir = mkdtempSync(tmpdir() + "/ctx-"), port = 9600 + Math.floor(Math.random() * 90);
  ch = spawn("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", ["--headless=new", `--remote-debugging-port=${port}`,
    `--user-data-dir=${dir}`, "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--lang=fr-FR",
    // the page stays visible (a run once stalled with the page "hidden": no frames, no render event)
    "--disable-renderer-backgrounding", "--disable-backgrounding-occluded-windows", "--disable-background-timer-throttling",
    "about:blank"], { stdio: "ignore" });
  cdp = `http://127.0.0.1:${port}`;
}
let failed = false;
try {
  let t;
  let pages = [];
  for (let i = 0; i < 50 && !pages.length; i++) { await sleep(200); try { pages = (await (await fetch(`${cdp}/json`)).json()).filter(x => x.type === "page"); } catch {} }
  t = pages[0];
  for (const p of pages.slice(1)) await fetch(`${cdp}/json/close/${p.id}`).catch(() => {});  // one copy of the site at a time
  const ws = new WebSocket(t.webSocketDebuggerUrl); await new Promise(r => ws.onopen = r);
  let id = 0; const pend = new Map(), logs = [];
  ws.onmessage = e => { const m = JSON.parse(e.data);
    if (pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); }
    else if (m.method === "Runtime.consoleAPICalled") logs.push(m.params.args.map(a => a.value ?? a.description).join(" ").slice(0, 200));
    else if (m.method === "Runtime.exceptionThrown") logs.push("exception: " + JSON.stringify(m.params.exceptionDetails).slice(0, 300)); };
  const send = (method, params = {}) => new Promise(r => { const i = ++id; pend.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
  const ev = async x => { const r = await send("Runtime.evaluate", { expression: x, returnByValue: true, awaitPromise: true });
    return r.result?.exceptionDetails ? "error: " + r.result.exceptionDetails.exception?.description : r.result?.result?.value; };
  await send("Runtime.enable");
  if (!TABLET) await send("Emulation.setDeviceMetricsOverride", PHONE ? { width: 390, height: 844, deviceScaleFactor: 3, mobile: true }
                                                                       : { width: 1200, height: 800, deviceScaleFactor: 1, mobile: false });
  const settle = async (ms = 1500) => {
    for (let i = 0; i < 300; i++) {
      await sleep(200);
      if (await ev("!live.busy && !live.pending && map.loaded() && map.areTilesLoaded() && !map.isMoving() && !(typeof fineState !== 'undefined' && fineState.busy)") === true) break;
    }
    await sleep(ms);
  };
  // each case on a fresh page: the page, an isochrone from Châtelet, then the case's drawing
  const open = async () => {
    if (!TABLET) await send("Page.bringToFront");
    await send("Page.navigate", { url: URL });
    for (let i = 0; i < 240; i++) { await sleep(500); if (await ev("typeof live !== 'undefined' && !!live.idx && !staticApi.downloading") === true) break; }
    await ev("map.jumpTo({ center: [2.35, 48.857], zoom: 11.3 }), 1");
    await ev("liveQuery({ lng: 2.3470, lat: 48.8584 }, 60).then(() => 1)");
    await settle(3000);
    await ev("window.__lose = map.painter.context.gl.getExtension('WEBGL_lose_context'), !!__lose");
    await snapFn();
  };
  // the map's picture, read in its "render" event (no preserveDrawingBuffer), kept in the page
  const snapFn = () => ev(`window.__snap = key => new Promise(res => { map.once("render", () => { const c = map.getCanvas(), k = document.createElement("canvas");
    k.width = c.width; k.height = c.height; const x = k.getContext("2d"); x.drawImage(c, 0, 0);
    (window.__px = window.__px || {})[key] = x.getImageData(0, 0, k.width, k.height).data; clearTimeout(late); res(1); }); map.triggerRepaint();
    const late = setTimeout(() => { delete (window.__px || {})[key]; res(0); }, 15000); }), 1`);  // no frame: no picture (the case fails)
  // the place names placed afresh: MapLibre keeps a name where the views before had put it, and a restored map starts
  // from none, so names moved between the two pictures with nothing lost
  const freshNames = async () => {
    const names = "map.getStyle().layers.filter(l => l.type === 'symbol' && l.layout?.visibility !== 'none').map(l => l.id)";
    await ev(`window.__names = ${names}, __names.forEach(id => map.setLayoutProperty(id, "visibility", "none")), 1`);
    await settle(1000);
    await ev(`__names.forEach(id => map.setLayoutProperty(id, "visibility", "visible")), 1`);
    await settle(1500);
  };
  const compare = () => ev(`(() => { const a = __px.before, b = __px.after; if (!a || !b || a.length !== b.length) return null;
    let diff = 0, da = 0, db = 0; const n = a.length / 4;
    for (let p = 0; p < a.length; p += 4) {
      if (Math.max(Math.abs(a[p] - b[p]), Math.abs(a[p + 1] - b[p + 1]), Math.abs(a[p + 2] - b[p + 2])) > 48) diff++;
      if (a[p] < 80 && a[p + 1] < 80 && a[p + 2] < 80 && a[p + 3] > 200) da++;
      if (b[p] < 80 && b[p + 1] < 80 && b[p + 2] < 80 && b[p + 3] > 200) db++;
    }
    return { diff: +(diff / n).toFixed(4), dark: [+(da / n).toFixed(4), +(db / n).toFixed(4)] }; })()`);
  const shot = async name => { if (!OUT) return; const s = await send("Page.captureScreenshot", { format: "png" });
    if (s.result) writeFileSync(`${OUT}/${name}.png`, Buffer.from(s.result.data, "base64")); };
  const cases = [
    ["smooth", "document.getElementById('smooth').checked || document.getElementById('smooth').click(), 1"],
    ["squares", "document.getElementById('smooth').checked && document.getElementById('smooth').click(), 1"],
    ["lines", "document.getElementById('smooth').checked || document.getElementById('smooth').click(), (() => { const s = document.getElementById('live-color'); s.value = 'line'; s.dispatchEvent(new Event('change')); return 1 })()"],
    // a click while the context is lost (a tap on the blank map): drawn once it is back, and the page still answers
    // (before, the click threw on MapLibre's missing style and left the page busy for good). Its reference picture:
    // the same click made first, before another one (B, Montparnasse) is shown
    ["click-during-loss", "1"],
    ...(PHONE || TABLET ? [] : [["fine", "(() => { const s = document.getElementById('live-color'); s.value = 'time'; s.dispatchEvent(new Event('change')); map.jumpTo({ center: [2.3470, 48.8584], zoom: 14.2 }); return 1 })()"]]),
  ];
  for (const [name, setup] of NEVER ? cases.slice(0, 1) : cases) {
    await open();
    await ev(setup);
    await settle(name === "fine" ? 6000 : 2500);
    await freshNames();
    await ev("__snap('before')"); await shot(`${name}-before`);
    const during = name === "click-during-loss";
    if (during) { await ev("liveQuery({ lng: 2.3200, lat: 48.8400 }, 60).then(() => 1)"); await settle(2000); }
    await ev("__lose.loseContext(), 1");
    await sleep(1500); await shot(`${name}-lost`);
    if (during) { await ev("liveQuery({ lng: 2.3470, lat: 48.8584 }, 60).then(() => 1)"); await sleep(3000); }
    if (NEVER) {
      await sleep(8000); await shot(`${name}-never`);
      const msg = await ev("(() => { const e = document.getElementById('gl-lost'); return e && getComputedStyle(e).display !== 'none' ? e.textContent : null })()");
      // its button: the page again, with the view, the settings and the click (i18nSave)
      await ev("document.querySelector('#gl-lost button').click(), 1");
      await sleep(2000);
      for (let i = 0; i < 240; i++) { await sleep(500); if (await ev("typeof live !== 'undefined' && !!live.idx && !staticApi.downloading") === true) break; }
      await settle(3000); await shot(`${name}-reloaded`);
      const back = await ev("JSON.stringify({ origin: live.origin, zoom: +map.getZoom().toFixed(2), drawn: !!smooth.layers['live-tt']?.ready })");
      console.log(JSON.stringify({ case: name, never: true, message: msg, reloaded: JSON.parse(back) }));
      const b = JSON.parse(back);
      if (!msg || !b.origin || Math.abs(b.origin.lng - 2.347) > 1e-6 || Math.abs(b.zoom - 11.3) > 0.01 || !b.drawn) failed = true;
      break;
    }
    await ev("__lose.restoreContext(), 1");
    // "restored": the map as the restore leaves it (the last colours given back); "reclick": the same click again,
    // its colours uploaded once more into the restored context (before the fix, into whichever of MapLibre's
    // textures was bound: the labels' glyphs turned to black bars)
    const r = {};
    for (const step of ["restored", "reclick"]) {
      if (step === "reclick") await ev("liveQuery({ lng: 2.3470, lat: 48.8584 }, 60).then(() => 1)");
      await settle(name === "fine" ? 6000 : 3000);
      await ev("__snap('after')"); await shot(`${name}-${step}`);
      r[step] = await compare();
    }
    const layers = await ev("['live-smooth', 'stat-smooth', 'density-smooth', 'live-fine'].filter(id => map.getLayer(id)).length");
    const msg = await ev("(() => { const e = document.getElementById('gl-lost'); return e && getComputedStyle(e).display !== 'none' })()");
    const ok = Object.values(r).every(x => x && x.diff <= 0.004 && x.dark[1] <= x.dark[0] + 0.0005) && !msg;
    if (!ok) failed = true;
    console.log(JSON.stringify({ case: name, ...r, smoothLayers: layers, messageShown: msg, ok }));
  }
  const warn = logs.filter(l => /context|exception|error/i.test(l) && !/^Custom layer/.test(l));  // (MapLibre warns of ours at each loss)
  if (warn.length) console.log(JSON.stringify({ console: warn.slice(0, 12) }));
} finally { if (ch) ch.kill(); }
process.exit(failed ? 1 : 0);
