// The web version on an Android device over USB (ticket #41: the 2 GB tablet): opens the page in Chromium
// (org.chromium.chrome, remote debugging), samples memory (Android RSS per Chromium process, MemAvailable, JS heap
// of the page and of each worker; the engine's WebAssembly memory when the worker sets self.engineMem), times
// exact isochrones, runs scripted actions with a screenshot each, and lists Android's low-memory kills.
//   node scripts/tablet_probe.mjs [url] [outdir] [clicks JSON [[lat, lon], ...]] [scenario]
//   env ACTIONS: JSON [[label, JS expression in the page, wait ms], ...] after the clicks
//   env SETUP: a JS expression in the page before the clicks (after the scenario), e.g. a comparison or timed departures
// The Mac's export without deploying: `idf-transit web --serve` (8778); the port is reversed over adb.
// Setup and pitfalls (no Network domain, one tab only): tickets/0041-low-memory-devices.md.
import { execFileSync } from "node:child_process";
import { writeFileSync, mkdirSync, appendFileSync } from "node:fs";
const [url = "http://127.0.0.1:8778/", out = "run", clicksArg, scen] = process.argv.slice(2);
mkdirSync(out, { recursive: true });
const log = (...a) => { const s = `[${((Date.now() - T0) / 1000).toFixed(1)}s] ` + a.join(" "); console.log(s); appendFileSync(`${out}/log.txt`, s + "\n"); };
const adb = (...a) => { try { return execFileSync("adb", a, { encoding: "utf8", timeout: 20000 }); } catch (e) { return String(e.stdout || "") + String(e.message); } };
const sleep = ms => new Promise(r => setTimeout(r, ms));
const T0 = Date.now();

// prepare
adb("shell", "input keyevent KEYCODE_WAKEUP"); await sleep(500);
adb("shell", "input swipe 600 1700 600 500 250"); await sleep(500);
adb("shell", "am force-stop org.chromium.chrome"); adb("shell", "am kill-all");
adb("logcat", "-c");
const port = new URL(url).port || "80";
adb("reverse", `tcp:${port}`, `tcp:${port}`);
adb("forward", "tcp:9230", "localabstract:chrome_devtools_remote");
await sleep(1500);
const memAvail = () => +(/MemAvailable:\s+(\d+)/.exec(adb("shell", "cat /proc/meminfo")) || [])[1] / 1024 | 0;
log("MemAvailable before:", memAvail(), "MB");
adb("shell", `am start -a android.intent.action.VIEW -n org.chromium.chrome/com.google.android.apps.chrome.Main -d about:blank`);
let targets = null;
for (let i = 0; i < 40 && !targets; i++) { await sleep(500); try { targets = await (await fetch("http://127.0.0.1:9230/json")).json(); } catch { } }
if (!targets) { log("no devtools"); process.exit(2); }
// close every tab but one (restored tabs)
const pages = targets.filter(t => t.type === "page");
for (const t of pages.slice(1)) await fetch(`http://127.0.0.1:9230/json/close/${t.id}`).catch(() => {});
const page = pages[0];
const ws = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((r, j) => { ws.onopen = r; ws.onerror = j; });
const workers = new Map(); let nid = 0; const pend = new Map(); let closed = false;
ws.onmessage = ev => { const m = JSON.parse(ev.data); if (m.id && pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); }
  else if (m.method === "Runtime.consoleAPICalled") log("console:", m.params.args.map(a => a.value ?? a.description).join(" ").slice(0, 300));
  else if (m.method === "Runtime.exceptionThrown") log("exception:", JSON.stringify(m.params.exceptionDetails).slice(0, 400));
  else if (m.method === "Target.attachedToTarget") { workers.set(m.params.sessionId, m.params.targetInfo); log("attached", m.params.targetInfo.type, m.params.targetInfo.url.slice(-60)); }
  else if (m.method === "Target.detachedFromTarget") workers.delete(m.params.sessionId);
  else if (m.method === "Inspector.targetCrashed") { log("TARGET CRASHED"); closed = true; } };
ws.onclose = () => { closed = true; log("websocket closed"); };
const send = (method, params = {}, sessionId) => new Promise(r => { if (closed) return r({ error: "closed" }); const id = ++nid; pend.set(id, r); ws.send(JSON.stringify(sessionId ? { id, method, params, sessionId } : { id, method, params })); setTimeout(() => { if (pend.has(id)) { pend.delete(id); r({ error: "timeout" }); } }, 60000); });
const ev = async expr => { const r = await send("Runtime.evaluate", { expression: expr, returnByValue: true, awaitPromise: true }); return r.result?.result?.value ?? r.error ?? r.result?.exceptionDetails?.exception?.description; };
await send("Runtime.enable"); await send("Inspector.enable");
await send("Target.setAutoAttach", { autoAttach: true, waitForDebuggerOnStart: false, flatten: true });

const samples = [];
const sample = async tag => {
  const ps = adb("shell", "ps -A -o RSS,NAME | grep -E 'chrom'");
  const rss = ps.trim().split("\n").map(l => l.trim().split(/\s+/)).filter(x => x.length === 2).map(([r, n]) => [n.replace("org.chromium.chrome", "c"), (+r / 1024) | 0]);
  const heap = closed ? null : await send("Runtime.getHeapUsage");
  const w = [];
  for (const [sid, info] of workers) {
    const h = await Promise.race([send("Runtime.getHeapUsage", {}, sid), sleep(3000).then(() => ({}))]);
    const em = info.url.includes("worker.js") ? await Promise.race([send("Runtime.evaluate", { expression: "self.engineMem ? self.engineMem() : -2", returnByValue: true }, sid), sleep(3000).then(() => ({}))]) : null;
    // heap used, then (after "+") the ArrayBuffers' backing stores (Runtime.getHeapUsage backingStorageSize, MB)
    const ab = h.result?.backingStorageSize != null ? "+" + Math.round(h.result.backingStorageSize / 1e6) : "";
    w.push(`${info.url.split("/").pop().slice(0, 12)}:${h.result ? Math.round(h.result.usedSize / 1e6) : "?"}${ab}${em ? "/wasm" + em.result?.result?.value : ""}`);
  }
  const s = { t: (Date.now() - T0) / 1000, tag, avail: memAvail(), rss, w, jsHeap: heap?.result ? Math.round(heap.result.usedSize / 1e6) : null,
              jsBuffers: heap?.result?.backingStorageSize != null ? Math.round(heap.result.backingStorageSize / 1e6) : null };
  samples.push(s); writeFileSync(`${out}/samples.json`, JSON.stringify(samples, null, 1));
  log("sample", tag, "avail", s.avail, "MB; js", s.jsHeap, "+" + s.jsBuffers, "MB; workers", s.w.join(" "), ";", rss.map(([n, r]) => `${n}=${r}`).join(" "));
  return s;
};
await sample("blank");
const tNav = Date.now();
await send("Page.navigate", { url });
// wait for the network to be loaded (worker): poll the hint / staticApi
let ready = false;
for (let i = 0; i < 240 && !closed; i++) {
  await sleep(2000);
  const st = await ev(`(() => { try { return JSON.stringify({ idx: !!(live && live.idx), dl: !!staticApi.downloading, hint: document.getElementById("live-hint")?.textContent.slice(0,80), prog: document.querySelector("#live-progress, .progress")?.textContent?.slice(0,80) }); } catch (e) { return "err " + e.message; } })()`);
  await sample("load");
  if (typeof st === "string" && st.startsWith("{")) { const o = JSON.parse(st); if (o.idx && !o.dl && i > 2) { ready = true; log("ready after", (Date.now() - tNav) / 1000, "s", st); break; } if (i % 5 === 0) log("state", st); }
  else log("state", st);
}
await sample("ready");
const clicks = clicksArg ? JSON.parse(clicksArg) : [[48.862041, 2.346202], [48.8443, 2.3744], [48.8167, 2.5146], [48.75, 2.30]];
if (scen) await ev(`(() => { const s = document.querySelector('[name="scenario"][value="${scen}"], #scenario'); if (s.tagName === "SELECT") { s.value = "${scen}"; s.dispatchEvent(new Event("change")); } else s.click(); return "ok"; })()`);
if (process.env.SETUP) { log("setup", String(await ev(process.env.SETUP)).slice(0, 100)); await sleep(3000); }
const results = [];
for (const [lat, lng] of clicks) {
  if (closed) break;
  const t = Date.now();
  await ev(`liveQuery({lat:${lat}, lng:${lng}}, 60)`);
  // wait until not busy (preview → exact chains handled: step 60 forced)
  for (let i = 0; i < 120 && !closed; i++) { const b = await ev(`live.busy || !!live.pending`); if (b === false) break; await sleep(250); }
  const ms = Date.now() - t;
  const meta = await ev(`JSON.stringify({ms: live.meta?.engine_ms, phases: live.meta?.phases, timing: document.getElementById("live-timing").textContent.slice(0,120), hint: document.getElementById("live-hint").textContent.slice(0,120)})`);
  log("click", lat, lng, ms, "ms", meta);
  results.push({ lat, lng, wall_ms: ms, meta });
  await sample("click");
}
if (process.env.ACTIONS) for (const [i, [label, expr, wait]] of JSON.parse(process.env.ACTIONS).entries()) {
  if (closed) break;
  const t = Date.now(); const r = await ev(expr); await sleep(wait || 3000);
  writeFileSync(`${out}/a${i}.txt`, String(r));  // the whole result (the log keeps 100 characters)
  for (let k = 0; k < 80 && !closed; k++) { const b = await ev(`(live.busy || !!live.pending) ? 1 : 0`); if (b === 0) break; await sleep(250); }
  log("action", label, "->", String(r).slice(0, 100), Date.now() - t, "ms;", String(await ev(`document.getElementById("live-timing")?.textContent.slice(0,100)`)));
  await sample("action " + label);
  const sh = await send("Page.captureScreenshot", { format: "jpeg", quality: 60 }); if (sh.result) writeFileSync(`${out}/a${i}.jpg`, Buffer.from(sh.result.data, "base64"));
}
await sleep(3000); await sample("end");
const lmk = adb("logcat", "-d").split("\n").filter(l => /lowmemorykiller|lmkd|Killing|crash/i.test(l)).slice(-30);
writeFileSync(`${out}/result.json`, JSON.stringify({ url, ready, closed, results, lmk }, null, 1));
log("ready", ready, "closed", closed, "lmk lines:", lmk.length); lmk.forEach(l => log("  ", l.slice(0, 200)));
const shot = await send("Page.captureScreenshot", { format: "png" });
if (shot.result) writeFileSync(`${out}/shot.png`, Buffer.from(shot.result.data, "base64"));
process.exit(0);
