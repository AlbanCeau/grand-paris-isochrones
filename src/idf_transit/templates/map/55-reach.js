// ---------- the reach maps' data, in pieces (/api/reach, tab_layers.reach_piece): what is shown first, the rest after (ticket #86) ----------
// A piece: a network, residents or jobs, one time budget of the slider, for the routed cells ("in") or for the cells
// outside the network ("out"). In this order: what the map shows, what the hover box adds, the other budgets, the other
// networks. The order is worked out again from what is on screen each time a piece ends (reachWanted), so a choice made
// meanwhile goes first, and what it leaves aside waits.
const REACH_CUTS = Array.from({ length: 24 }, (_, s) => 5 * (s + 1));  // the slider's budgets, minutes (tab_layers.REACH_STEPS)
const REACH_ABSENT = 65535;  // a cell without a value (a network computed in part: the live server's only)
const REACH_AHEAD = 4, REACH_MOST = 8;  // pieces loading at once: ahead of need, and with those of what is shown
const reachQ = { going: 0, due: 0, note: 0 };  // due: the picture asked for is still to draw (2), or its outside cells are (1)
// Budgets are numbered with residents and jobs together (slot): residents' 24, then jobs'
const reachSlot = (w, T) => w * REACH_CUTS.length + REACH_CUTS.indexOf(T);
// A network's pieces as received: a log code or thousands per cell, minus the same piece of meta.base when there is one
// (today's network for a future one). 15 MB a network with every budget, expanded one at a time (reachView).
const reachOf = name => (stat.reaches ??= {})[name] ??= { meta: null, in: [], out: [], going: new Set(), failed: new Map(), views: [] };
const reachBase = r => r.meta?.base ? reachOf(r.meta.base) : null;
const hasInside = (r, slot) => !!r.in[slot] && (!r.meta.base || hasInside(reachBase(r), slot));
// The outside cells' values come from the shorter budgets (reachOutside) once they are all there, else from their own piece
const hasShorter = (r, slot) => { for (let k = slot - slot % REACH_CUTS.length; k <= slot; k++) if (!hasInside(r, k)) return false; return true; };
const hasOutside = (r, slot) => hasShorter(r, slot) || !!r.out[slot] && (!r.meta.base || hasOutside(reachBase(r), slot));

async function reachFetch(name, slot, kind) {
  const r = reachOf(name), what = slot < REACH_CUTS.length ? "pop" : "jobs", T = REACH_CUTS[slot % REACH_CUTS.length];
  r.going.add(kind + slot); reachQ.going++;
  try {
    const { buf, meta } = await fetchLayer(`/api/reach?scenario=${encodeURIComponent(name)}&part=${what}-${T}${kind === "out" ? "-outside" : ""}`);
    const n = buf.byteLength / 2, b = new Uint8Array(buf), v = new Uint16Array(n);  // the low bytes, then the high ones
    for (let k = 0; k < n; k++) v[k] = b[k] | b[n + k] << 8;
    // the live server's matrices finished meanwhile: the pieces before are of another state
    if (r.meta && (r.meta.base !== meta.base || r.meta.coverage !== meta.coverage)) Object.assign(r, { in: [], out: [], views: [] });
    r.meta = meta;
    r[kind][slot] = v;
  } catch (err) {
    r.failed.set(kind + slot, err);  // asked for again at the next choice (reachRetry)
  }
  r.going.delete(kind + slot); reachQ.going--;
}
function reachRetry() {
  if (!fill.lattice) loadFill().catch(() => {}).then(() => reachArrived());
  for (const [name, r] of Object.entries(stat.reaches || {})) {
    r.failed.clear();
    if (r.meta && r.meta.coverage < 1) delete stat.reaches[name];  // partial: it may have grown
  }
}
// What the map shows of the Residents or Jobs tab: the network and the one it is compared with cell by cell, with their
// outside cells, and those the figures and the colours need (the colour breaks are today's network's).
function reachShown() {
  const sc = scenario(), ref = refOf(reachMode()), base = gainRef();
  return { sc, ref, drawn: [sc, ref, base].filter(Boolean), nets: [...new Set([sc, ref, base, defaultRef(), "current"].filter(Boolean))] };
}
const reachOn = () => (stat.tab === "pop" || stat.tab === "jobs") && reachKind() !== "needed";
function reachWanted() {  // the pieces still useful, the first ones first: [network, slot, kind, shown]
  const list = [], put = (name, slot, outside, shown = false) => {
    const r = reachOf(name), base = r.meta?.base;
    if (base) put(base, slot, outside, shown);
    list.push([name, slot, "in", shown]);
    if (outside && !hasShorter(r, slot)) list.push([name, slot, "out", shown]);
  };
  if (dash.origin && dash.rows.length && stat.tab === "iso")  // the address panel's ranks
    for (const w of [0, 1]) put(dash.rows[0].id, reachSlot(w, live.cut), false, true);
  if (!reachOn()) return list;
  const { sc, ref, drawn, nets } = reachShown(), w = stat.tab === "pop" ? 0 : 1, T = stat.cut;
  for (const n of nets) put(n, reachSlot(w, T), drawn.includes(n), true);
  for (const n of [sc, ref || defaultRef()]) if (n) for (const x of [w, 1 - w]) put(n, reachSlot(x, T), true);  // the hover box
  const others = [...REACH_CUTS].sort((a, b) => Math.abs(a - T) - Math.abs(b - T));  // the nearest budgets first
  const whole = n => (reachOf(n).meta?.coverage ?? 1) >= 1;
  for (const x of [w, 1 - w]) for (const t of others) for (const n of nets.filter(whole)) put(n, reachSlot(x, t), false);
  if (LOW_MEMORY) return list;  // a small device: only the networks shown
  const more = dashNetworks().filter(s => s.reach >= 1 && !nets.includes(s.id)).map(s => s.id);
  for (const n of more) for (const x of [w, 1 - w]) put(n, reachSlot(x, T), true);
  for (const n of more) for (const x of [w, 1 - w]) for (const t of others) put(n, reachSlot(x, t), false);
  return list;
}
function reachPump() {
  for (const [name, slot, kind, shown] of reachWanted()) {
    if (reachQ.going >= (shown ? REACH_MOST : REACH_AHEAD)) break;
    const r = reachOf(name), key = kind + slot;
    if (r[kind][slot] || r.going.has(key) || r.failed.has(key)) continue;
    reachFetch(name, slot, kind).then(() => reachArrived(name, slot));
  }
}
function reachArrived(name, slot) {  // a piece (or fill's list of cells) came, or failed
  if (reachQ.due && reachOn()) {
    const s = reachState();
    if (reachQ.due === 2 ? s.error || s.inside : s.outside) showReach(stat.tab, true);
  }
  if (dash.origin && name && name === dash.rows[0]?.id && REACH_CUTS[slot % REACH_CUTS.length] === live.cut) dashRender();
  reachPump();
}
// Is the picture asked for there? inside: the routed cells of every network it needs; outside: the other cells too, or
// their piece failed (drawn without them, as when their list is missing); error: a piece it can't do without failed.
function reachState() {
  const { drawn, nets } = reachShown(), slot = reachSlot(stat.tab === "pop" ? 0 : 1, stat.cut), rs = nets.map(reachOf);
  const error = rs.map(r => r.failed.get("in" + slot)).find(Boolean) || fill.error;
  const inside = !!fill.lattice && rs.every(r => hasInside(r, slot));
  const lost = drawn.map(reachOf).some(r => r.failed.has("out" + slot));
  const outside = inside && drawn.every(n => hasOutside(reachOf(n), slot));
  return { error, inside: inside && (outside || lost), outside };
}
function reachWaiting(on) {  // a word beside the slider when the picture asked for takes a moment, the figures before it dimmed
  clearTimeout(reachQ.note);
  const show = () => {
    document.getElementById("reach-section").classList.toggle("waiting", on);
    if (on) document.getElementById("reach-cut-v").textContent = L`${stat.cut} min, loading…`;
  };
  if (on) reachQ.note = setTimeout(show, 150); else show();
}
// The layers' cells, the same for every network: the routed ones in grid order, then the outside ones (fill.out's order)
function reachCells() {
  if (fill.cells) return fill.cells;
  const N = LIVE.n_cells, idx = new Uint32Array(N), inv = new Int32Array(N + 1).fill(-1);
  let n = 0;
  for (let k = 0; k < N; k++) if (fill.outWalk[k] < 0) idx[n++] = k;
  idx.set(fill.out, n);
  idx.forEach((g, k) => inv[g] = k);
  return fill.cells = { idx, inv, n, near: Int32Array.from(fill.near, g => inv[g]) };
}
const reachLuts = {};
function reachLut(m) {  // a piece's code -> thousands: the static site's rounded values are log codes (tab_layers.reach_layer)
  return reachLuts[m.log || 0] ??= Uint16Array.from({ length: 65536 }, (_, q) =>
    q === REACH_ABSENT || !m.log ? q : q ? Math.min(Math.round(m.log ** (q - 1)), REACH_ABSENT) : 0);
}
function reachInside(r, slot, out = new Uint16Array(r.in[slot].length)) {  // thousands per routed cell
  const lut = reachLut(r.meta), a = r.in[slot], b = reachBase(r)?.in[slot];
  for (let k = 0; k < a.length; k++) out[k] = lut[b ? a[k] + b[k] & 65535 : a[k]];
  return out;
}
// Each outside cell takes its nearest routed cell's value, a walk across country away: reach within T - walk, linear
// between the slider's budgets (the same figures as tab_layers._reach_outside, which makes the "out" pieces)
function reachOutside(r, slot, out) {
  const S = REACH_CUTS, s = slot % S.length, first = slot - s, { near } = reachCells(), lut = reachLut(r.meta), b = reachBase(r);
  if (!hasShorter(r, slot)) {
    const a = r.out[slot];
    if (b) reachOutside(b, slot, out);
    for (let i = 0; i < a.length; i++) out[i] = (b ? out[i] : 0) + a[i];
    return;
  }
  const code = r.in.slice(first, slot + 1), under = b?.in.slice(first, slot + 1);
  const at = (j, k) => lut[under ? code[j][k] + under[j][k] & 65535 : code[j][k]];
  for (let i = 0; i < near.length; i++) {
    const t = S[s] - fill.walk[i] / 10, k = near[i];
    let v;
    if (at(0, k) === REACH_ABSENT) v = REACH_ABSENT;
    else if (t <= 0) v = 0;
    else if (t <= S[0]) v = at(0, k) * t / S[0];
    else { let j = 0; while (S[j + 1] < t) j++;
           v = at(j, k) + (t - S[j]) / (S[j + 1] - S[j]) * (at(j + 1, k) - at(j, k)); }
    out[i] = Math.round(v);
  }
}
// A network's residents (w = 0) or jobs within T minutes, null while they load: {meta, idx, inv, vals, n}, vals in
// thousands (meta.unit) for the cells idx (inv: a cell's place among them, -1 without a value).
function reachView(name, w, T) {
  const r = stat.reaches?.[name], slot = reachSlot(w, T);
  if (!r || !fill.lattice || !hasInside(r, slot)) return null;
  const outside = hasOutside(r, slot), kept = r.views[w];
  if (kept && kept.slot === slot && kept.outside === outside) return kept;
  const c = reachCells(), all = new Uint16Array(c.idx.length).fill(REACH_ABSENT);
  reachInside(r, slot, all);
  if (outside) reachOutside(r, slot, all.subarray(c.n));
  let v = { idx: c.idx, inv: c.inv, vals: all, n: all.length };
  if (!outside || r.meta.coverage < 1) {
    const ks = Uint32Array.from(all.keys()).filter(k => all[k] !== REACH_ABSENT), inv = new Int32Array(c.inv.length).fill(-1);
    ks.forEach((k, i) => inv[c.idx[k]] = i);
    v = { idx: ks.map(k => c.idx[k]), inv, vals: Uint16Array.from(ks, k => all[k]), n: ks.length };
  }
  return r.views[w] = { ...v, meta: r.meta, slot, outside };
}

