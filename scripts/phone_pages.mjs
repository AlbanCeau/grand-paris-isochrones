// Phone-sized full-page screenshots of the station pages (for review by eye, not a test).
//   node scripts/phone_pages.mjs OUTDIR WIDTH URL...   (WIDTH over 800: a desktop window; WAIT=ms after load, NAME=prefix)
import { spawn } from "node:child_process"; import { mkdtempSync, writeFileSync, mkdirSync } from "node:fs";
const [OUT, W, ...URLS] = process.argv.slice(2);
mkdirSync(OUT, { recursive: true });
const dir = mkdtempSync(OUT + "/prof-"), port = 9500 + Math.floor(Math.random() * 90);
const ch = spawn("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", ["--headless=new", `--remote-debugging-port=${port}`, `--user-data-dir=${dir}`, "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "about:blank"], { stdio: "ignore" });
const sleep = ms => new Promise(r => setTimeout(r, ms));
try {
  let t; for (let i = 0; i < 50; i++) { await sleep(200); try { t = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find(x => x.type === "page"); if (t) break; } catch {} }
  const ws = new WebSocket(t.webSocketDebuggerUrl); await new Promise(r => ws.onopen = r);
  let id = 0; const pend = new Map(); ws.onmessage = e => { const m = JSON.parse(e.data); if (pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); } };
  const send = (method, params = {}) => new Promise(r => { const i = ++id; pend.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
  const ev = async x => (await send("Runtime.evaluate", { expression: x, returnByValue: true })).result?.result?.value;
  const desk = +W > 800, H = desk ? 860 : 800, WAIT = +(process.env.WAIT || 1500);
  await send("Emulation.setDeviceMetricsOverride", { width: +W, height: H, deviceScaleFactor: desk ? 1 : 2, mobile: !desk });
  for (const url of URLS) {
    await send("Page.navigate", { url }); await sleep(WAIT);
    const h = await ev("document.documentElement.scrollHeight"), sw = await ev("document.documentElement.scrollWidth");
    console.log(url, "page width", sw, "of", W, "height", h);
    const r = await send("Page.captureScreenshot", { format: "png", captureBeyondViewport: true, clip: { x: 0, y: 0, width: +W, height: Math.min(h, 2400), scale: 1 } });
    writeFileSync(`${OUT}/${process.env.NAME || ""}${url.split("#")[0].split("/").filter(Boolean).pop()}-${W}.png`, Buffer.from(r.result.data, "base64"));
  }
} finally { ch.kill(); }
process.exit(0);
