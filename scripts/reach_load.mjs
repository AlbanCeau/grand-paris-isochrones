// How long the Residents tab takes to show (ticket #86), on a freshly opened page: the first picture, every time budget
// of the network shown, everything (the other networks), and the slider moved right after the first picture.
//   node scripts/reach_load.mjs URL [--net gpe2031] [--cut 45] [--to 90] [--runs 3] [--tablet]
// URL: an export served as by `idf-transit web --serve [--slow]`, or the live server. An export from before the pieces
// works too (its first picture has everything): serve both and alternate. --net: the network chosen before the tab is
// opened. --tablet: the Android tablet over USB instead of headless Chrome (ticket #41's setup; Chromium is closed and
// opened again for each run, so nothing of the page is left in memory).
// One JSON line per run: seconds from the click on the tab (first, whole, all) or from the slider's move (slider), the
// page's memory in MB (its data outside the JavaScript heap, before the tab, once everything is there; the tablet: the
// lowest memory available too), what the panel says.
import { spawn, execFileSync } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";

const args = process.argv.slice(2), opt = (k, d) => { const i = args.indexOf(`--${k}`); return i < 0 ? d : args[i + 1]; };
const url = args[0], TABLET = args.includes("--tablet"), net = opt("net", "current"), cut = +opt("cut", 45), to = +opt("to", 90);
const sleep = ms => new Promise(r => setTimeout(r, ms));
const adb = (...a) => execFileSync("adb", a, { encoding: "utf8", timeout: 20000 });

// in the page: hears each drawing of the tabs' map (statDraw), and says whether pieces are still loading
const WATCH = `(() => {
  window.bench = { draws: [] };
  const draw = statDraw;
  statDraw = () => { draw(); const t = performance.now(), cut = stat.cut; requestAnimationFrame(() => bench.draws.push({ t: performance.now(), cut })); };
  bench.pieces = typeof reachWanted === "function";
  bench.whole = () => !bench.pieces || [scenario(), refOf(reachMode())].filter(Boolean).every(n => { const r = reachOf(n);
    for (let k = 0; k < 48; k++) if (!r.in[k]) return false; return true; });
  bench.all = () => !bench.pieces || !reachQ.going && !reachWanted().some(([n, s, kind]) => !reachOf(n)[kind][s]);
  bench.wait = async f => { while (!f()) await new Promise(r => setTimeout(r, 10)); return performance.now(); };
})()`;
const SET = (id, v, event) => `(() => { const e = document.getElementById("${id}"); e.value = "${v}"; e.dispatchEvent(new Event("${event}")); })()`;

async function run() {
  let ch = null, cdp, dir = null;
  if (TABLET) {
    adb("shell", "input keyevent KEYCODE_WAKEUP"); adb("shell", "input swipe 600 1700 600 500 250");
    adb("shell", "am force-stop org.chromium.chrome"); adb("shell", "am kill-all");
    const port = new URL(url).port || "80";
    adb("reverse", `tcp:${port}`, `tcp:${port}`); adb("forward", "tcp:9230", "localabstract:chrome_devtools_remote");
    adb("shell", "am start -a android.intent.action.VIEW -n org.chromium.chrome/com.google.android.apps.chrome.Main -d about:blank");
    cdp = "http://127.0.0.1:9230";
  } else {
    dir = mkdtempSync(tmpdir() + "/reach-");
    const port = 9700 + Math.floor(Math.random() * 90);
    ch = spawn("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", ["--headless=new", `--remote-debugging-port=${port}`,
      `--user-data-dir=${dir}`, "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--lang=fr-FR",
      "--disable-renderer-backgrounding", "--disable-backgrounding-occluded-windows", "--disable-background-timer-throttling",
      "about:blank"], { stdio: "ignore" });
    cdp = `http://127.0.0.1:${port}`;
  }
  try {
    let pages = [];
    for (let i = 0; i < 100 && !pages.length; i++) { await sleep(200); try { pages = (await (await fetch(`${cdp}/json`)).json()).filter(x => x.type === "page"); } catch {} }
    for (const p of pages.slice(1)) await fetch(`${cdp}/json/close/${p.id}`).catch(() => {});  // one copy of the site at a time
    const ws = new WebSocket(pages[0].webSocketDebuggerUrl); await new Promise(r => ws.onopen = r);
    let id = 0; const pend = new Map();
    ws.onmessage = e => { const m = JSON.parse(e.data); if (pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); } };
    const send = (method, params = {}) => new Promise(r => { const i = ++id; pend.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
    const ev = async x => { const r = await send("Runtime.evaluate", { expression: x, returnByValue: true, awaitPromise: true });
      if (r.result?.exceptionDetails) throw new Error(r.result.exceptionDetails.exception?.description);
      return r.result?.result?.value; };
    if (!TABLET) await send("Emulation.setDeviceMetricsOverride", { width: 1200, height: 800, deviceScaleFactor: 1, mobile: false });
    const buffers = async () => { await send("HeapProfiler.collectGarbage"); return Math.round((await send("Runtime.getHeapUsage")).result.backingStorageSize / 1e6); };
    const available = () => Math.round(+/MemAvailable:\s+(\d+)/.exec(adb("shell", "cat /proc/meminfo"))[1] / 1024);
    await send("Page.navigate", { url });
    // the page at rest first: its network, its lists of cells and pixels, so that only the tab's own data loads
    for (let i = 0; i < 600; i++) { await sleep(300);
      if (await ev("typeof stat === 'object' && !!live.idx && !!fill.lattice && !!stat.scenarios && !staticApi.calls.size").catch(() => false) === true) break; }
    await ev(WATCH);
    if (net !== "current") { await ev(SET("scenario", net, "change")); await sleep(1000); await ev("bench.wait(() => !staticApi.calls.size)"); }
    await ev(SET("reach-cut", cut, "input").replace(/e\.dispatchEvent.*?;/, `stat.cut = ${cut};`));
    const mb0 = await buffers();
    let low = Infinity;
    const watch = TABLET ? setInterval(() => { try { low = Math.min(low, available()); } catch {} }, 1000) : null;
    const t0 = await ev("(() => { const t = performance.now(); setTab('pop'); return t; })()");
    const first = await ev("bench.wait(() => bench.draws.length).then(() => bench.draws[0].t)");
    const said = await ev("document.getElementById('reach-big').innerText");
    // the slider moved at once, then back: the pieces of that budget go first
    const t1 = await ev(`(() => { const t = performance.now(); ${SET("reach-cut", to, "input")}; return t; })()`);
    const slider = await ev(`bench.wait(() => bench.draws.some(d => d.cut === ${to})).then(() => bench.draws.find(d => d.cut === ${to}).t)`);
    const whole = await ev("bench.wait(bench.whole)"), all = await ev("bench.wait(bench.all)");
    const s = t => +((t - t0) / 1000).toFixed(2);
    if (watch) { await sleep(1000); clearInterval(watch); }
    return { net, cut, first: s(first), slider: +((slider - t1) / 1000).toFixed(2), whole: s(whole), all: s(all),
             mb: [mb0, await buffers()], ...(TABLET ? { available: low } : {}), said: said.replace(/\s+/g, " ") };
  } finally {
    if (ch) {
      const ended = new Promise(r => ch.once("exit", r)); ch.kill(); await ended; await sleep(500);
      try { rmSync(dir, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 }); } catch { /* Chrome still writing: the system's temporary folder */ }
    }
  }
}
for (let i = 0; i < +opt("runs", 1); i++) console.log(JSON.stringify(await run()));
process.exit(0);
