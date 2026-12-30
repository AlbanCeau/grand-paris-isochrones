// The reach maps' piece loader (templates/map/50-fill.js, 55-reach.js) in Node, for tests/test_reach_pieces.py.
//   node tests/js/reach_pieces.mjs values DIR   every value of the networks in DIR, from their pieces against whole layers
//   node tests/js/reach_pieces.mjs queue        the order the pieces are asked for, on a small made-up network
// One JSON line per case.
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import vm from "node:vm";

const MAP = new URL("../../src/idf_transit/templates/map/", import.meta.url);
const CODE = ["50-fill.js", "55-reach.js"].map(f => readFileSync(new URL(f, MAP), "utf8")).join("\n");
const tick = () => new Promise(r => setTimeout(r));

// The page around the loader: only what it reads. `ask(name, part)` answers a piece: {buf, meta}, or throws.
function page({ n_cells, fill, ask, set = {} }) {
  const el = () => ({ classList: { toggle() {} }, innerHTML: "", textContent: "" });
  const ctx = vm.createContext({
    console, setTimeout, clearTimeout, URLSearchParams,
    LIVE: { n_cells }, LOW_MEMORY: false, stat: { tab: "pop", cut: 45 }, live: { cut: 60 }, dash: { rows: [], origin: null },
    document: { getElementById: el }, L: (s, ...v) => String.raw(s, ...v), tr: s => s,
    at: { sc: "current", ref: null, gain: null, def: null, kind: "within", networks: [] }, drawn: [],
    apiFetch: async () => ({ ok: true, headers: { get: () => JSON.stringify(fill.meta) }, arrayBuffer: async () => fill.buf }),
    fetchLayer: path => { const q = new URL(path, "http://x/").searchParams; return ask(q.get("scenario"), q.get("part")); },
  });
  vm.runInContext(`const scenario = () => at.sc, refOf = () => at.ref, gainRef = () => at.gain, defaultRef = () => at.def,
    reachKind = () => at.kind, reachMode = () => at.ref ? "gain" : "reach", dashNetworks = () => at.networks, dashRender = () => {};
    function showReach(tab, arrived) {  // 80-tabs.js showReach without the drawing
      if (!arrived) reachRetry();
      const s = reachState();
      reachQ.due = s.error || s.outside ? 0 : s.inside ? 1 : 2;
      reachPump();
      if (s.inside && !s.error) drawn.push([at.sc, tab, stat.cut, s.outside].join(" ")); else if (s.error) drawn.push("error " + s.error.message);
    }\n${CODE}\nObject.assign(globalThis, { showReach, reachOf, reachView, reachFetch, reachSlot, reachQ, REACH_CUTS, loadFill, fill });`, ctx);
  for (const [k, v] of Object.entries(set)) ctx[k] = v;
  return ctx;
}

// A network's whole layer as the page read it before the pieces: the cells, then every value ([pop|jobs][step][cell]),
// extended to the cells outside the network
function whole(dir, name, fill, n_cells) {
  const m = JSON.parse(readFileSync(join(dir, "whole", `${name}.json`))), b = readFileSync(join(dir, "whole", `${name}.bin`));
  const buf = b.buffer.slice(b.byteOffset, b.byteOffset + b.length), idx = new Uint32Array(buf, 0, m.n), n = m.n;
  const inv = new Int32Array(n_cells + 1).fill(-1), S = m.steps.length;
  idx.forEach((g, k) => inv[g] = k);
  let vals = new Uint16Array(buf, 4 * n);
  if (m.log) vals = vals.map(q => q ? Math.round(m.log ** (q - 1)) : 0);
  return (w, s) => {  // the values of a budget by grid cell
    const out = new Int32Array(n_cells).fill(-1), at = (j, k) => vals[(w * S + j) * n + k];
    for (let k = 0; k < n; k++) out[idx[k]] = at(s, k);
    for (let b = 0; b < fill.out.length; b++) {
      const t = m.steps[s] - fill.walk[b] / 10, k = inv[fill.near[b]];
      if (k < 0) continue;
      let v;
      if (t <= 0) v = 0;
      else if (t <= m.steps[0]) v = at(0, k) * t / m.steps[0];
      else { let j = 0; while (j + 1 < S && m.steps[j + 1] < t) j++;
             const f = (t - m.steps[j]) / (m.steps[j + 1] - m.steps[j]); v = at(j, k) + f * (at(j + 1, k) - at(j, k)); }
      out[fill.out[b]] = Math.round(v);
    }
    return out;
  };
}

async function values(dir) {
  const read = p => { const b = readFileSync(join(dir, p)); return b.buffer.slice(b.byteOffset, b.byteOffset + b.length); };
  const fill = { meta: JSON.parse(readFileSync(join(dir, "fill.json"))), buf: read("fill.bin") }, n_cells = fill.meta.n_cells;
  const ask = async (name, part) => ({ buf: read(`${name}/${part}.bin`), meta: JSON.parse(readFileSync(join(dir, `${name}.json`))) });
  for (const name of readdirSync(join(dir, "whole")).filter(f => f.endsWith(".json")).map(f => f.slice(0, -5))) {
    const c = page({ n_cells, fill, ask });
    await c.loadFill();
    const ref = whole(dir, name, c.fill, n_cells), S = c.REACH_CUTS;
    let wrong = 0, values = 0, cells = 0;
    const check = (w, s) => {
      const v = c.reachView(name, w, S[s]), r = ref(w, s);
      if (!v?.outside) { wrong += n_cells; return; }
      cells = v.n;
      for (let g = 0; g < n_cells; g++) { values++; const k = v.inv[g]; if ((k < 0 ? -1 : v.vals[k]) !== r[g] || (k >= 0 && v.idx[k] !== g)) wrong++; }
    };
    const nets = [name, JSON.parse(readFileSync(join(dir, `${name}.json`))).base].filter(Boolean);
    for (const w of [0, 1]) for (let s = S.length - 1; s >= 0; s--) {  // the longest first: the outside cells from their own piece
      for (const n of nets) for (const kind of ["in", "out"]) await c.reachFetch(n, c.reachSlot(w, S[s]), kind);
      check(w, s);
    }
    for (const n of nets) c.reachOf(n).out.length = 0;  // then from the shorter budgets
    for (const w of [0, 1]) for (let s = 0; s < S.length; s++) check(w, s);
    console.log(JSON.stringify({ case: name, wrong, values, cells }));
  }
}

async function queue() {
  // 6 grid cells: 0-3 routed, 4 and 5 outside (nearest 3, 4 and 8 min away)
  const N = 6, buf = new ArrayBuffer(4 * N + 2 * 10);
  new Uint16Array(buf, 0, N).set([0, 1, 2, 3, 4, 5]);
  const d = new DataView(buf); [4, 5].forEach((g, i) => { d.setUint32(24 + 4 * i, g, true); d.setUint32(32 + 4 * i, 3, true); d.setUint16(40 + 2 * i, 40 + 40 * i, true); });
  const fill = { meta: { n_cells: N, n_out: 2, width: 6, height: 1, kmh: 3 }, buf };
  const base = { gpe: "current", later: "current", current: null };
  const start = (at, set = {}) => {  // pieces answered by hand, in the order asked for
    const asked = [], open = [];
    const ask = (name, part) => { asked.push(`${name} ${part}`); return new Promise((ok, no) => open.push({ piece: `${name} ${part}`, no,
      ok: () => ok({ buf: new Uint8Array(part.endsWith("outside") ? 4 : 8).buffer, meta: { n: 4, steps: [], unit: 1000, coverage: 1, base: base[name] } }) })); };
    const c = page({ n_cells: N, fill, ask, set });
    Object.assign(c.at, at);
    return { c, asked, open, next: async (how = "ok") => { const p = open.shift(); p[how](new Error("lost")); await tick(); return p.piece; },
             drain: async () => { while (open.length) { open.shift().ok(); await tick(); } } };
  };
  const say = (name, x) => console.log(JSON.stringify({ case: name, ...x }));
  const nets = ["current", "gpe", "later"].map(id => ({ id, reach: 1 }));
  const gain = { sc: "gpe", ref: "current", gain: "current", def: "current", networks: nets };
  {
    const { c, asked, next, drain } = start(gain);
    c.showReach("pop"); await tick(); await tick();
    const first = [...asked];
    while (!c.drawn.length) await next();
    const atDraw = asked.length;
    await drain();
    say("order", { first, drawn: c.drawn, atDraw, asked });
  }
  {
    const { c, asked, next, drain } = start(gain);
    c.showReach("pop"); await tick(); await tick();
    while (!c.drawn.length) await next();
    const before = asked.length;
    c.stat.cut = 90; c.showReach("pop"); c.stat.cut = 100; c.showReach("pop"); await tick();  // the slider moved while loading
    const moved = asked.slice(before);
    await drain();
    say("slider", { moved, drawn: c.drawn, twice: asked.length - new Set(asked).size });
  }
  {
    const { c, asked, next, open, drain } = start({ sc: "current", networks: nets });
    c.showReach("pop"); await tick(); await tick();
    while (!c.drawn.length) await next();
    const lost = open[0].piece;
    await next("no");
    await drain();
    const after = [...asked];
    const [, what, T] = /^\S+ (pop|jobs)-(\d+)/.exec(lost);
    c.stat.tab = what; c.stat.cut = +T; c.showReach(what); await tick();
    const again = asked.slice(after.length);
    await drain();
    say("failed ahead", { lost, others: after.length, again, drawn: c.drawn });
  }
  {
    const { c, asked, next, drain } = start({ sc: "current", networks: nets });
    c.showReach("pop"); await tick(); await tick();
    while (!c.drawn.length) await next("no");
    const shown = [...c.drawn];
    await drain();
    c.showReach("pop"); await tick(); await drain();
    say("failed first", { shown, drawn: c.drawn });
  }
  {
    const { c, asked, drain } = start(gain, { LOW_MEMORY: true });
    c.showReach("pop"); await tick(); await tick(); await drain();
    say("small device", { networks: [...new Set(asked.map(a => a.split(" ")[0]))], asked: asked.length });
  }
  {
    const { c, asked, next, drain } = start({ sc: "current", networks: nets });
    c.showReach("pop"); await tick(); await tick();
    while (!c.drawn.length) await next();
    c.stat.tab = "iso";  // left while loading: nothing more is asked for
    const before = asked.length;
    await drain();
    say("left", { more: asked.length - before });
  }
}
const [what, dir] = process.argv.slice(2);
await (what === "values" ? values(dir) : queue());
