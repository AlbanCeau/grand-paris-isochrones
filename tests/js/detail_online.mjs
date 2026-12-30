// The trip detail's panel on the published site, in headless Chrome (tests/test_detail_online.py): opened by the ways a
// visitor has, its departures opened, and followed when the settings change. One JSON line per case.
//   node tests/js/detail_online.mjs URL [case ...]
import { execFileSync, spawn } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";

const URL = process.argv[2];
const A = { lng: 2.31389, lat: 48.83874 }, B = { lng: 2.38190, lat: 48.87945 };  // rue du Cotentin, rue Botzaris
const sleep = ms => new Promise(r => setTimeout(r, ms));
const CASES = {
  right_click: ["click", "right click", "read", "open", "walks", "departure", "read", "network", "read", "close", "closed"],
  link: ["read", "open", "walks"],
  timed: ["read"],
  timed_stepfree: ["read"],
  phone_card: ["click", "tap", "read", "open", "walks", "close", "closed"],
  phone_long_press: ["click", "press", "read"],
};
const HASH = { link: "n=gpe2031", timed: "n=gpe2031&m=gain&timed=1", timed_stepfree: "n=current-stepfree&timed=1" };
const phone = name => name.startsWith("phone");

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
    const pend = new Map(), errors = [];
    ws.onmessage = e => {
      const m = JSON.parse(e.data);
      if (m.method === "Runtime.exceptionThrown") errors.push(m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text);
      if (pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); }
    };
    const send = (method, params = {}) => new Promise(r => { const i = ++id; pend.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
    const ev = async x => {
      const r = (await send("Runtime.evaluate", { expression: x, returnByValue: true, awaitPromise: true })).result;
      if (r?.exceptionDetails) throw new Error(`${name}: ${r.exceptionDetails.exception?.description || r.exceptionDetails.text}`);
      return r?.result?.value;
    };
    const until = async (x, ms = 60000) => {
      for (const end = Date.now() + ms; Date.now() < end; await sleep(20)) if (await ev(x)) return true;
      return false;
    };
    await send("Runtime.enable");
    await send("Page.enable");
    if (phone(name)) await send("Page.addScriptToEvaluateOnNewDocument", {
      source: `Object.defineProperty(Navigator.prototype, "deviceMemory", { get: () => 4 })` });
    // what the page asks its worker, and how large the engine is at each answer
    await send("Page.addScriptToEvaluateOnNewDocument", { source: `window.asked = []; { const post = Worker.prototype.postMessage;
      Worker.prototype.postMessage = function (m, ...r) { if (!this.heard) { this.heard = true;
        this.addEventListener("message", e => { if (e.data.mem) window.mem = e.data.mem; }); }
        if (m && m.op) asked.push(m.op); return post.call(this, m, ...r); }; }` });
    await send("Emulation.setDeviceMetricsOverride", phone(name) ? { width: 400, height: 860, deviceScaleFactor: 2, mobile: true }
                                                                 : { width: 1280, height: 860, deviceScaleFactor: 1, mobile: false });
    if (phone(name)) await send("Emulation.setTouchEmulationEnabled", { enabled: true });
    await send("Page.navigate", { url: URL + (HASH[name] ? `#o=${A.lng},${A.lat}&dep=08:00&${HASH[name]}&d=${B.lng},${B.lat}` : "") });
    await until("typeof live !== 'undefined' && !!live.idx && typeof stat !== 'undefined' && !!stat.scenarios", 120000);
    const settle = async () => { await sleep(500); await until(`!live.busy && !live.pending && !!live.meta && live.meta.walks !== "later"`, 200000); };
    // MB: the engine's memory, and the page's whole process (its worker's in it)
    const memory = async () => {
      await sleep(1000);
      const ps = execFileSync("ps", ["-axo", "ppid=,rss=,command="], { encoding: "utf8", maxBuffer: 1 << 26 }).split("\n");
      const rss = ps.filter(l => l.includes("--type=renderer") && l.includes(dir)).map(l => +l.trim().split(/\s+/)[1]);
      return { engine: Math.round(await ev("window.mem") / 1e6), page: Math.round(Math.max(0, ...rss) * 1024 / 1e6) };
    };
    const at = p => ev(`(() => { const r = map.getCanvas().getBoundingClientRect(), p = map.project([${p.lng}, ${p.lat}]); return { x: r.x + p.x, y: r.y + p.y }; })()`);
    const opened = `!!document.querySelector("#detail:not([hidden]) .dep-row")`;
    const out = { name, reads: [] };
    for (const s of steps) {
      if (s === "click") {
        await ev(`map.jumpTo({ center: [2.348, 48.859], zoom: ${phone(name) ? 10.8 : 12} }), 1`);
        await ev(`liveQuery({ lng: ${A.lng}, lat: ${A.lat} }), 1`);
        await settle();
        out.before = { asked: await ev("asked.slice()"), memory: await memory() };
      }
      if (s === "right click") {
        const p = { ...(await at(B)), button: "right", clickCount: 1 };
        for (const type of ["mousePressed", "mouseReleased"]) await send("Input.dispatchMouseEvent", { type, ...p });
        if (!await until(`!!document.querySelector(".ctx-menu button")`, 3000)) return { ...out, menu: false };
        out.menu = await ev(`document.querySelector(".ctx-menu button").textContent`);
        out.panel_ms = await ev(`(async () => { const t = performance.now(); document.querySelector(".ctx-menu button").click();
          while (!${opened}) await new Promise(r => setTimeout(r, 5)); return Math.round(performance.now() - t); })()`);
      }
      if (s === "tap") {
        const p = await at(B);
        await send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [p] });
        await send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
        if (!await until(`!!document.getElementById("card-detail")`, 5000)) return { ...out, card: false };
        out.card = await ev(`document.getElementById("card-detail").textContent`);
        await ev(`document.getElementById("card-detail").click(), 1`);
      }
      if (s === "press") {
        await send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [await at(B)] });
        const menu = await until(`!!document.querySelector(".ctx-menu button")`, 3000);
        await send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
        if (!menu) return { ...out, menu };
        await sleep(600);
        out.menu = await ev(`document.querySelector(".ctx-menu button")?.textContent`);
        await ev(`document.querySelector(".ctx-menu button").click(), 1`);
      }
      if (s === "read") {
        if (!await until(opened, 200000)) return { ...out, text: await ev(`document.getElementById("detail")?.innerText || ""`) };
        await sleep(300);
        out.reads.push(await ev(`(() => { const k = gridAt(detail.to), rows = [...document.querySelectorAll("#detail .dep-row")],
          minute = r => { const m = r.querySelector(".dep-head span").textContent; return m === "—" ? 255 : parseInt(m); };
          return { scenario: live.meta.scenario, departure: live.meta.departure, map: live.tt[k], n: rows.length,
                   shown: rows.filter(r => r.matches(".map")).map(minute), first: rows[0].querySelector("b").textContent,
                   vehicles: rows.filter(r => r.querySelector(".strip")).length, ways: new Set(rows.map(r => r.querySelector(".strip")?.innerText)).size,
                   timed: detail.timed, hash: location.hash, says: document.querySelector("#detail .detail-body > p.meta").textContent,
                   wheels: document.querySelectorAll('#detail .strip svg[viewBox="0 0 16 18"]').length }; })()`));
      }
      if (s === "open") {
        out.panel_memory = await memory();
        out.walks_ms = await ev(`(async () => { const t = performance.now();
          document.querySelector("#detail .dep-row.map").click();
          const d = document.querySelector("#detail .db");
          while (!d.querySelector(".osm-link") && performance.now() - t < 60000) await new Promise(r => setTimeout(r, 5));
          return Math.round(performance.now() - t); })()`);
      }
      if (s === "walks") {
        out.drawn = await until(`detail.minis.length === 2 && detail.minis.every(m => m.isStyleLoaded() && !!m.getSource("walk"))`, 20000);
        out.walks = await ev(`Promise.all(detail.minis.map(async m => { const d = await m.getSource("walk").getData(); return d.coordinates.length; }))`);
        // each link of the open departure leads to a page the site has: the vehicle's timetable, the stations'
        out.links = await ev(`Promise.all([...document.querySelectorAll("#detail .db a[href]")].map(a => a.getAttribute("href"))
          .filter(h => !h.startsWith("http")).map(async h => { const r = await fetch(h), t = await r.text();
            return { to: h.split("?")[0], query: h.split("?")[1], ok: r.ok && t.includes("<main>") }; }))`);
        // the graph of the hour marks the open departure, and the row under the mouse
        out.graph = await ev(`(() => { const box = document.querySelector("#detail"), rows = [...box.querySelectorAll(".dep-row")], open = rows.findIndex(r => r.matches(".open")),
          other = (open + 20) % rows.length, flag = box.querySelector(".opened"), band = box.querySelector(".at"), shown = e => e.getAttribute("visibility") === "visible";
          const at = (g, i) => shown(g) && g.getAttribute("transform") === "translate(" + chartX(i, rows.length).toFixed(1) + " 0)", over = type => rows[other].dispatchEvent(new PointerEvent(type, { pointerType: "mouse" }));
          const marked = at(flag, open);
          over("pointerenter"); const pointed = at(band, other), still = at(flag, open);
          over("pointerleave"); return { marked, pointed, still, left: !shown(band) }; })()`);
        out.memory = await memory();
      }
      if (s === "departure") {
        await ev(`(() => { const s = document.getElementById("live-dep"); s.value = "18:00"; s.dispatchEvent(new Event("change")); return 1; })()`);
        await settle();
        await until(`document.querySelector("#detail .dep-row b")?.textContent.startsWith("18")`, 30000);
      }
      if (s === "network") {
        await ev(`(() => { const s = document.getElementById("scenario"); s.value = "gpe2031"; s.dispatchEvent(new Event("change")); return 1; })()`);
        await settle();
        await until(`live.meta.scenario === "gpe2031" && detail.asked.includes("scenario=gpe2031") && ${opened}`, 60000);
      }
      if (s === "close") await ev(`document.querySelector("#detail .detail-x").click(), 1`);
      if (s === "closed") {
        const n = await ev("asked.length"), closed = await memory();
        await ev(`liveQuery({ lng: 2.4, lat: 48.863 }), 1`);
        await settle();
        out.closed = await ev(`({ hidden: document.getElementById("detail").hidden, minis: detail.minis.length, hash: location.hash,
          asked: asked.slice(${n}) })`);
        Object.assign(out.closed, { memory: closed, memory_after_a_click: await memory() });
      }
    }
    return { ...out, errors };
  } finally {
    ch.kill();
    await sleep(300);
    rmSync(dir, { recursive: true, force: true });
  }
}

const only = process.argv.slice(3);
for (const [name, steps] of Object.entries(CASES)) if (!only.length || only.includes(name)) console.log(JSON.stringify(await run(name, steps)));
process.exit(0);
