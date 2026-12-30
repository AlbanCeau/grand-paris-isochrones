// The link preview image (og:image, 1200x630): an isochrone from Châtelet over the region, the panel hidden.
//   node scripts/preview_image.mjs OUT.png [URL]   (the local export: uv run idf-transit web --serve)
import { spawn } from "node:child_process"; import { mkdtempSync, writeFileSync } from "node:fs"; import { tmpdir } from "node:os";
const OUT = process.argv[2], URL = process.argv[3] || "http://127.0.0.1:8778/";
const dir = mkdtempSync(tmpdir() + "/prev-"), port = 9700 + Math.floor(Math.random() * 90);
const ch = spawn("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", ["--headless=new", `--remote-debugging-port=${port}`, `--user-data-dir=${dir}`, "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--lang=fr-FR", "about:blank"], { stdio: "ignore" });
const sleep = ms => new Promise(r => setTimeout(r, ms));
try {
  let t; for (let i = 0; i < 50; i++) { await sleep(200); try { t = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find(x => x.type === "page"); if (t) break; } catch {} }
  const ws = new WebSocket(t.webSocketDebuggerUrl); await new Promise(r => ws.onopen = r);
  let id = 0; const pend = new Map(); ws.onmessage = e => { const m = JSON.parse(e.data); if (pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); } };
  const send = (method, params = {}) => new Promise(r => { const i = ++id; pend.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
  const ev = async x => (await send("Runtime.evaluate", { expression: x, returnByValue: true, awaitPromise: true })).result?.result?.value;
  await send("Emulation.setDeviceMetricsOverride", { width: 1200, height: 630, deviceScaleFactor: 2, mobile: false });
  await send("Page.navigate", { url: URL });
  for (let i = 0; i < 240; i++) { await sleep(500); if (await ev("typeof live !== 'undefined' && !!live.idx && !staticApi.downloading") === true) break; }
  await ev(`(() => { const s = document.createElement("style"); s.textContent = ".panel, .maplibregl-ctrl-top-right, .maplibregl-ctrl-bottom-right, .maplibregl-ctrl-bottom-left { display: none !important }"; document.head.append(s); map.resize(); return 1 })()`);
  await ev("map.jumpTo({center: [2.37, 48.855], zoom: 9.9}), 1");
  await ev("liveQuery({lng: 2.3470, lat: 48.8584}).then(() => 1)");
  for (let i = 0; i < 300; i++) { await sleep(200); if (await ev("!live.busy && !live.pending && map.loaded() && !map.isMoving()") === true) break; }
  await sleep(4000);
  writeFileSync(OUT, Buffer.from((await send("Page.captureScreenshot", { format: "png" })).result.data, "base64"));
} finally { ch.kill(); }
process.exit(0);
