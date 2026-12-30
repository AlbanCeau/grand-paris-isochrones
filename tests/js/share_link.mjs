// The Share link (templates/map/96-export.js mapLink, 98-link.js openLink) in headless Chrome, for tests/test_share_link.py: a map set by hand,
// its link opened in a fresh page, what each shows. One JSON line per case.
//   node tests/js/share_link.mjs URL [--pictures DIR] [case ...]     --pictures: each map saved as an image there too
// The links already made (tests/data/saved_links.json), each opened: the link the map then gives says what it shows.
import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";

const [URL_, ...rest] = process.argv.slice(2), sleep = ms => new Promise(r => setTimeout(r, ms));
const DIR = rest[0] === "--pictures" ? rest.splice(0, 2)[1] : null;
const pick = (id, v) => `{ const e = document.getElementById("${id}"); if (![...e.options].some(o => o.value === "${v}")) throw new Error("${id}: no ${v}");
  e.value = "${v}"; e.dispatchEvent(new Event("change")); }`;
const slide = (id, v) => `{ const e = document.getElementById("${id}"); e.value = ${v}; e.dispatchEvent(new Event("input")); }`;
const click = sel => `document.querySelector(${JSON.stringify(sel)}).click();`;
const from = (lng, lat) => `liveQuery({ lng: ${lng}, lat: ${lat} });`;
const CASES = {
  gain_2031: pick("scenario", "gpe2031") + pick("live-mode", "gain") + slide("live-cut", 45) + pick("live-dep", "08:30") + from(2.3462, 48.86204),
  stepfree_timed_lines: click("#stepfree") + pick("live-color", "line") + click("#live-timed") + click('input[data-group="bus"]') +
    click('input[data-group="tram"]') + from(2.3744, 48.8443),
  hidden_lines_squares: click("#modes-off") + click('input[data-group="rer"]') + click("#smooth") + click('input[name="density"][value="pop"]') + from(2.238, 48.8918),
  city: pick("scenario", "gpe2029") + click('#tabs button[data-tab="city"]') + pick("city-minutes", "75") + pick("city-mode", "gain"),
  residents: pick("scenario", "gpe2031") + click('#tabs button[data-tab="pop"]') + pick("reach-mode", "gain") + slide("reach-cut", 60),
  jobs_needed: click('#tabs button[data-tab="jobs"]') + pick("reach-kind", "needed") + "await new Promise(r => setTimeout(r, 2500));" + slide("reach-cut", 3),
};
const SAVED = JSON.parse(readFileSync(new URL("../data/saved_links.json", import.meta.url))).links;
const BAD = "#o=80,10&n=nowhere&sf=no&t=moon&dep=99:99&m=__proto__&cut=1e9&col=%3Cb%3E&timed=x&den=cows&min=-1&kind=%00&off=,none,&hide=2&sq=x&c=NaN,1&z=999";
// what the map shows, as the picture's own words say it, and the boxes
const SHOWN = `(() => { const f = exportFacts(); return { tab: stat.tab, network: scenario(), title: f.title, lines: f.lines,
  boxes: [...document.querySelectorAll('input[data-group], input[name="density"], #modes-off, #smooth, #stepfree, #live-timed')].map(b => (b.dataset.group || b.id || b.value) + (b.checked ? "" : " off")),
  color: document.getElementById("live-color").value, zoom: map.getZoom().toFixed(1), centre: [map.getCenter().lng.toFixed(3), map.getCenter().lat.toFixed(3)] }; })()`;
const SETTLED = `!live.busy && !live.pending && (stat.tab !== "iso" || !live.asked || !!live.meta) && !map.isMoving() && !exportFacts().lines.includes(tr("Loading…"))`;

async function run(name) {
  const dir = mkdtempSync(tmpdir() + "/link-test-"), port = 10100 + Math.floor(Math.random() * 800);
  const ch = spawn("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", ["--headless=new", `--remote-debugging-port=${port}`,
    `--user-data-dir=${dir}`, "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--lang=fr-FR", "about:blank"], { stdio: "ignore" });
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
    const ev = async x => {
      const r = (await send("Runtime.evaluate", { expression: x, returnByValue: true, awaitPromise: true })).result;
      if (r?.exceptionDetails) throw new Error(`${name}: ${r.exceptionDetails.exception?.description || r.exceptionDetails.text}`);
      return r?.result?.value;
    };
    // a saved picture is read from the page: nothing goes to the Downloads folder
    const denied = await send("Browser.setDownloadBehavior", { behavior: "deny" });
    if (denied.error) throw new Error(`${name}: downloads not refused: ${denied.error.message}`);
    await send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 800, deviceScaleFactor: 2, mobile: false });
    const open = async url => {
      await send("Page.navigate", { url: "about:blank" });
      await send("Page.navigate", { url });
      for (let i = 0; i < 240; i++) {
        await sleep(250);
        if (await ev("typeof live !== 'undefined' && !!live.idx && typeof stat !== 'undefined' && !!stat.scenarios && map.loaded()").catch(() => false)) return;
      }
      throw new Error(`${name}: the page never opened`);
    };
    const shown = async () => {  // once settled, twice the same
      let last = "";
      for (let i = 0; i < 120; i++) {
        await sleep(500);
        if (!await ev(SETTLED)) continue;
        const now = JSON.stringify(await ev(SHOWN));
        if (now === last) return JSON.parse(now);
        last = now;
      }
      throw new Error(`${name}: never settled`);
    };
    if (SAVED[name]) {
      await open(URL_ + SAVED[name].link);
      await shown();
      console.log(JSON.stringify({ name, link: SAVED[name].link, opened: await ev("mapLink('')") }));
      return;
    }
    if (name === "bad_values") {  // each key with a value the page doesn't offer: the map as it opens
      await open(URL_);
      const plain = await shown();
      await open(URL_ + BAD);
      console.log(JSON.stringify({ name, link: BAD, set: plain, opened: await shown() }));
      return;
    }
    await open(URL_);
    await ev(`(async () => { map.jumpTo({ center: [2.36, 48.85], zoom: 10.7 }); ${CASES[name]} })()`);
    const set = await shown(), link = await ev("mapLink()"), site = await ev("mapLink('https://' + EXPORT_SITE + '/')");
    if (DIR) {
      const size = await ev(`(async () => { const real = URL.createObjectURL; let blob; URL.createObjectURL = b => { if (b.type === "image/png") blob = b; return real.call(URL, b); };
        await exportMap(); URL.createObjectURL = real; if (!blob) throw new Error("nothing saved: " + document.getElementById("export-png").title);
        window.saved = await new Promise(r => { const f = new FileReader(); f.onload = () => r(f.result.split(",")[1]); f.readAsDataURL(blob); }); return window.saved.length; })()`);
      let b64 = "";  // in pieces: Node's WebSocket never gives a reply of several MB
      while (b64.length < size) b64 += await ev(`window.saved.slice(${b64.length}, ${b64.length + 5e5})`);
      writeFileSync(`${DIR}/${name}.png`, Buffer.from(b64, "base64"));
    }
    await open(link);
    console.log(JSON.stringify({ name, link: site, set, opened: await shown() }));
  } finally { ch.kill(); await sleep(300); try { rmSync(dir, { recursive: true, force: true }); } catch {} }
}
const names = rest.length ? rest : [...Object.keys(CASES), "bad_values", ...Object.keys(SAVED)];
for (let i = 0; i < names.length; i += 3) await Promise.all(names.slice(i, i + 3).map(n => run(n).catch(e => console.log(JSON.stringify({ name: n, error: String(e.message || e) })))));
