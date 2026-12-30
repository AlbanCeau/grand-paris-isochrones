// The station pages' images (station_pages.py): each station's comparison isochrone (time gained against today's
// network) on every network from the one it opens with (<slug>-<network>.jpg), 1200x630 (also the pages' link
// preview), the panel hidden. From the local export. Images already there are kept (delete one to redo it).
// Framed on every place that gains time on the last network, so that none is cut off, and the same for a station's other
// networks, to compare them. Never closer than MAX_ZOOM.
//   uv run idf-transit web --serve          (the export on 8778)
//   node scripts/station_images.mjs [only-slug-regex] [base URL]
// Shoots at twice the size to data/processed/station_images/2x/, then JPEGs in data/processed/station_images/ (uv: pillow).
// If Chrome stops answering, says so (✗) and ends with an error, the pictures already shot kept.
import { spawn, execFileSync } from "node:child_process";
import { mkdtempSync, writeFileSync, readFileSync, mkdirSync, existsSync } from "node:fs";
import { tmpdir } from "node:os";
const ROOT = new URL("..", import.meta.url).pathname;
const OUT = ROOT + "data/processed/station_images", SHOTS = OUT + "/2x";
const only = process.argv[2] ? new RegExp(process.argv[2]) : null, BASE = process.argv[3] || "http://127.0.0.1:8778/";
const stations = JSON.parse(readFileSync(ROOT + "data/processed/station_pages.json", "utf8")).stations.filter(s => !only || only.test(s.slug));
const NETS = ["gpe2027", "gpe2029", "gpe2031"];  // station_pages.TRANCHES
const MAX_ZOOM = 10.6, MARGIN = 24, ANSWER_S = 60;
const missing = (s, net) => !existsSync(`${OUT}/${s.slug}-${net}.jpg`);
// a station's last network first: it gives the frame, even where its own image is there
const jobs = stations.flatMap(s => { const nets = NETS.slice(NETS.indexOf(s.opens)); return nets.some(n => missing(s, n)) ? nets.reverse().filter((n, i) => !i || missing(s, n)).map(net => ({ s, net })) : []; });
console.log(`${jobs.filter(j => missing(j.s, j.net)).length} images to make`);
mkdirSync(SHOTS, { recursive: true });
const dir = mkdtempSync(tmpdir() + "/stations-"), port = 9700 + Math.floor(Math.random() * 90);
const ch = spawn(process.env.IDF_CHROME || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", ["--headless=new", `--remote-debugging-port=${port}`, `--user-data-dir=${dir}`, "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "about:blank"], { stdio: "ignore" });
const sleep = ms => new Promise(r => setTimeout(r, ms));
// the box of the places in green (liveGainClasses, 2 and more) and the station: [west, south, east, north]
const BOX = `(() => {
  const { cls } = liveGainClasses(), [[w, n], [e], [, s]] = LIVE.corners, W = LIVE.width, H = LIVE.height, o = live.origin;
  const merc = l => Math.log(Math.tan(Math.PI / 4 + l * Math.PI / 360)), top = merc(n), tall = top - merc(s);
  const lat = y => (Math.atan(Math.exp(top - y / H * tall)) - Math.PI / 4) * 360 / Math.PI, lon = x => w + x / W * (e - w);
  let x0 = W, x1 = -1, y0 = H, y1 = -1;
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) if (cls[live.idx[y * W + x]] >= 2) { x0 = Math.min(x0, x); x1 = Math.max(x1, x); y0 = Math.min(y0, y); y1 = y; }
  const b = x1 < 0 ? [o.lng, o.lat, o.lng, o.lat] : [lon(x0), lat(y1 + 1), lon(x1 + 1), lat(y0)];
  return [Math.min(b[0], o.lng), Math.min(b[1], o.lat), Math.max(b[2], o.lng), Math.max(b[3], o.lat)];
})()`;
const HIDE = ".panel, .net-list, .maplibregl-ctrl-top-right, .maplibregl-ctrl-bottom-right, .maplibregl-ctrl-bottom-left { display: none !important }";
let at = "start", failed = false;
try {
  let t; for (let i = 0; i < 50; i++) { await sleep(200); try { t = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find(x => x.type === "page"); if (t) break; } catch {} }
  if (!t) throw new Error("Chrome did not start");
  const ws = new WebSocket(t.webSocketDebuggerUrl);
  let why = ""; ws.onerror = e => why = e.message || "";
  const lost = new Promise((_, no) => ws.onclose = e => no(new Error(`the connection to Chrome closed (${e.code}${why && ": " + why})`)));
  lost.catch(() => {});  // also seen by each send below
  await Promise.race([new Promise(r => ws.onopen = r), lost]);
  let id = 0; const pend = new Map(); ws.onmessage = e => { const m = JSON.parse(e.data); if (pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); } };
  const send = (method, params = {}) => Promise.race([lost, new Promise((r, no) => {
    const i = ++id, late = setTimeout(() => no(new Error(`no answer to ${method} in ${ANSWER_S} s`)), ANSWER_S * 1000);
    pend.set(i, m => { clearTimeout(late); r(m); });
    ws.send(JSON.stringify({ id: i, method, params }));
  })]);
  const ev = async x => (await send("Runtime.evaluate", { expression: x, returnByValue: true })).result?.result?.value;
  await send("Emulation.setDeviceMetricsOverride", { width: 1200, height: 630, deviceScaleFactor: 2, mobile: false });
  // drawn, with the walks all the way (the export) and the finer map (the live server), which come after the first draw
  const ready = async () => {
    for (let i = 0; i < 600; i++) {
      await sleep(500);
      if (await ev("typeof live !== 'undefined' && !!live.tt && !!live.base && gainMode() && !live.busy && !live.pending && live.meta.walks !== 'later' && !fineState.busy && !fineState.timer && map.loaded() && !map.isMoving()") === true) return true;
    }
    return false;
  };
  let frame = null;
  for (const { s, net } of jobs) {
    const t0 = Date.now(); at = `${s.slug} ${net}`;
    await send("Page.navigate", { url: "about:blank" }); await sleep(200);
    const nav = await send("Page.navigate", { url: `${BASE}?lang=fr#o=${s.lon.toFixed(5)},${s.lat.toFixed(5)}&n=${net}&m=gain&cut=45&z=${MAX_ZOOM}` });  // station_pages.CUT
    if (nav.result?.errorText) throw new Error(`${BASE}: ${nav.result.errorText}`);
    let ok = await ready();
    if (frame?.slug !== s.slug) frame = { slug: s.slug, box: await ev(BOX) };
    if (!missing(s, net)) continue;
    ok = ok && !!frame.box && await ev(`(() => { const st = document.createElement("style"); st.textContent = ${JSON.stringify(HIDE)}; document.head.append(st); map.resize();
      const [w, s, e, n] = ${JSON.stringify(frame.box)}; map.jumpTo(map.cameraForBounds([[w, s], [e, n]], { padding: ${MARGIN}, maxZoom: ${MAX_ZOOM} })); return 1 })()`) === 1 && await ready();
    await sleep(3000);
    // a JPEG: Node's WebSocket takes 4 MB a message at most, and a PNG of this size can be more
    const shot = await send("Page.captureScreenshot", { format: "jpeg", quality: 95 });
    if (!shot.result) throw new Error(`no picture: ${shot.error?.message}`);
    writeFileSync(`${SHOTS}/${s.slug}-${net}.jpg`, Buffer.from(shot.result.data, "base64"));
    console.log(`${ok ? "✓" : "✗ (not ready)"} ${at} ${((Date.now() - t0) / 1000).toFixed(0)} s`);
  }
} catch (e) { failed = true; console.log(`✗ ${at}: ${e.message}`); } finally { ch.kill(failed ? "SIGKILL" : "SIGTERM"); }
const py = process.env.IDF_PYTHON ? [process.env.IDF_PYTHON] : ["uv", "run", "--no-project", "--with", "pillow", "python"];  // the mini has no uv
execFileSync(py[0], [...py.slice(1), "-c", `
import glob, os
from PIL import Image
for p in glob.glob(${JSON.stringify(SHOTS)} + "/*.jpg"):
    Image.open(p).convert("RGB").resize((1200, 630), Image.LANCZOS).save(os.path.join(${JSON.stringify(OUT)}, os.path.basename(p)), quality=84, optimize=True)
    os.remove(p)  # only the 1200x630 ones are kept
`], { stdio: "inherit" });
process.exit(failed ? 1 : 0);
