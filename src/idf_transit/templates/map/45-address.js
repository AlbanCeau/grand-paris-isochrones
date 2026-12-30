// ---------- address search and the networks at an address ----------
// Search: the Géoplateforme's address API (IGN, the Base Adresse Nationale; free, no key), the results
// kept to Île-de-France. A chosen address becomes the live isochrone's origin, and a panel lists, for each
// network (today, then each GPE stage), the residents and jobs within the time budget from there, the gain
// over today's network, and where that puts the address among the region's residents today.
const GEOCODER = "https://data.geopf.fr/geocodage/search";
const IDF_DEPS = new Set(["75", "77", "78", "91", "92", "93", "94", "95"]);
const dash = { origin: null, label: null, key: null, seq: 0, rows: [], res: new Map(), ranks: new Map() };

async function geocode(q) {
  const r = await fetch(`${GEOCODER}?q=${encodeURIComponent(q)}&limit=15&autocomplete=1&lat=48.857&lon=2.347`);
  if (!r.ok) throw new Error(`address search: ${r.status}`);
  const fs = (await r.json()).features || [];
  return fs.filter(f => IDF_DEPS.has(f.properties.depcode || String(f.properties.citycode || "").slice(0, 2))).slice(0, 6);
}

function initAddress() {
  const input = document.getElementById("addr"), list = document.getElementById("addr-list");
  let seq = 0, timer = null, items = [], sel = -1;
  const close = () => { list.style.display = "none"; sel = -1; };
  const show = () => {
    list.innerHTML = items.length ? items.map((f, i) =>
      `<div class="${i === sel ? "on" : ""}" data-i="${i}">${f.properties.label}</div>`).join("")
      : L`<div class="none">No address in Île-de-France</div>`;
    list.style.display = "";
  };
  const pick = f => {
    close();
    input.value = f.properties.label;
    const [lon, lat] = f.geometry.coordinates;
    addressChosen(new maplibregl.LngLat(lon, lat), f.properties.label);
  };
  input.addEventListener("input", () => {
    clearTimeout(timer);
    const q = input.value.trim();
    if (q.length < 3) { close(); return; }
    timer = setTimeout(async () => {
      const mine = ++seq;
      try {
        const fs = await geocode(q);
        if (mine !== seq) return;
        items = fs; sel = -1; show();
      } catch (err) {
        if (mine === seq) { list.innerHTML = `<div class="none">${err.message}</div>`; list.style.display = ""; }
      }
    }, 250);
  });
  input.addEventListener("keydown", async e => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      if (!items.length) return;
      e.preventDefault();
      sel = (sel + (e.key === "ArrowDown" ? 1 : items.length - 1)) % items.length;
      show();
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (sel >= 0 && items[sel]) pick(items[sel]);
      else if (input.value.trim().length >= 3) {  // Enter before the list came: the best match
        try { const fs = await geocode(input.value.trim()); if (fs.length) pick(fs[0]); else { items = []; show(); } }
        catch (err) { /* the list shows the error on input */ }
      }
    } else if (e.key === "Escape") close();
  });
  list.addEventListener("mousedown", e => {  // mousedown: before the input's blur closes the list
    const d = e.target.closest("[data-i]");
    if (d) { e.preventDefault(); pick(items[+d.dataset.i]); }
  });
  input.addEventListener("blur", () => setTimeout(close, 150));
  document.getElementById("addr-dash").addEventListener("click", e => {
    if (e.target.id === "dash-here" && live.origin) { dash.origin = live.origin; dash.label = null; dash.key = null; dashSync(); }
  });
  document.getElementById("addr-drawer").addEventListener("toggle", e => {  // opening the drawer: compare here
    if (e.target.open && live.origin && !sameLngLat(dash.origin, live.origin)) {
      dash.origin = live.origin; dash.label = null; dash.key = null; dashSync();
    }
  });
}

function addressChosen(lngLat, label) {
  dash.origin = lngLat; dash.label = label; dash.key = null;
  document.getElementById("addr-sum").textContent = tr("At this address");
  if (stat.tab !== "iso") document.querySelector('#tabs button[data-tab="iso"]')?.click();
  if (MOBILE) sheetOpen(false);  // the map is behind the open drawer
  map.flyTo({ center: lngLat, zoom: Math.max(map.getZoom(), 12.5) });
  liveQuery(lngLat);
}

// The networks compared: today's, then each other one (their step-free versions when step-free is on).
const dashNetworks = () => (stat.scenarios || [{ id: "current", label: tr("Current network") }])
  .map(s => stepFree() ? s.stepfree : s).filter(Boolean);
const sameLngLat = (a, b) => a && b && a.lat === b.lat && a.lng === b.lng;

// Called when an isochrone is drawn (liveQuery): the panel follows the origin, departure and modes.
function dashSync() {
  const el = document.getElementById("addr-dash"), drawer = document.getElementById("addr-drawer");
  if (!live.origin || dashNetworks().length < 2) { el.innerHTML = ""; drawer.style.display = "none"; return; }
  drawer.style.display = "";
  if (!sameLngLat(dash.origin, live.origin)) {  // the origin moved (a click, a drag): offer the panel for it
    dash.origin = null; dash.label = null; dash.key = null; dash.seq++;
    document.getElementById("addr-sum").textContent = tr("From this point");
    if (drawer.open) { dash.origin = live.origin; dashSync(); return; }  // the drawer is open: compare at once
    el.innerHTML = L`<a href="#" id="dash-here" onclick="return false">Compare the networks from this point</a>`;
    return;
  }
  if (live.lastStep !== 60) return;  // a preview: wait for the exact map
  const dep = document.getElementById("live-dep").value, nets = dashNetworks();
  const key = [live.origin.lat, live.origin.lng, dep, offModes().join(","), nets.map(s => s.id).join(",")].join("|");
  if (key === dash.key) { dashRender(); return; }
  dash.key = key; dash.rows = nets; dash.res = new Map(); dash.dep = dep;
  dashCompute(++dash.seq, live.origin, dep, offModes(), nets);
}

async function dashCompute(seq, o, dep, off, nets) {
  dashRender();
  try { await loadFill(); } catch (err) { /* R5's cells only */ }
  reachRetry();  // the ranks' pieces (dashRank) that failed: asked for again
  for (const s of nets) {  // one after the other: the web version's engine runs one query at a time
    if (seq !== dash.seq) return;
    try {
      const r = await apiFetch(`/api/tt?lat=${o.lat.toFixed(6)}&lon=${o.lng.toFixed(6)}&dep=${dep}` +
                               `&scenario=${encodeURIComponent(s.id)}&baseline=0&off=${off.join(",")}` + (timedOn() ? "&timed=1" : "") + (realOn() ? "&real=1" : ""));
      if (!r.ok) throw new Error(`server: ${r.status}`);
      const buf = new Uint8Array(await r.arrayBuffer()), meta = JSON.parse(r.headers.get("X-Meta"));
      const tt = new Uint8Array(LIVE.n_cells + 1); tt.set(buf.subarray(0, LIVE.n_cells)); tt[LIVE.n_cells] = 255;
      const P = meta.reach_pop.slice(), J = meta.reach_jobs.slice();
      const cut = cutOff(tt);  // as the isochrone panel counts them: nothing filled in from a cut-off origin
      if (!cut) addFilledReach(P, J, tt, fillUnreached(tt, LIVE.max_minutes));
      if (seq === dash.seq) dash.res.set(s.id, cut ? { error: tr("cut off"), why: L`this point attaches to a path the walk ` +
        L`can't leave (${cut} cell${cut > 1 ? "s" : ""} reached); try a few metres away` } : { P, J });
    } catch (err) {
      if (seq === dash.seq) dash.res.set(s.id, { error: err.message });
    }
    if (seq === dash.seq) dashRender();
  }
}

// Share of the region's residents (today's network, leaving 08:00-09:00, median) whose 200 m cell reaches
// fewer residents (w = 0) or jobs (w = 1) within T minutes than v: the address's rank. Null without the layer.
function dashRank(v, w, T) {
  const r = stat.reaches?.[dash.rows[0]?.id], slot = reachSlot(w, T);
  if (!r || !fill.lattice || !hasInside(r, slot)) return null;
  const key = `${dash.rows[0].id}|${w}|${T}`;
  let d = dash.ranks.get(key);
  if (!d) {  // values sorted, with cumulative residents
    const at = reachInside(r, slot), { idx, n } = reachCells(), pop = popOfGrid();
    const order = Array.from({ length: n }, (_, k) => k).filter(k => pop[idx[k]] > 0 && at[k] !== REACH_ABSENT)
      .sort((a, b) => at[a] - at[b]);
    const vals = new Float64Array(order.length), cum = new Float64Array(order.length + 1);
    order.forEach((k, i) => { vals[i] = at[k] * r.meta.unit; cum[i + 1] = cum[i] + pop[idx[k]]; });
    d = { vals, cum };
    dash.ranks.set(key, d);
  }
  let lo = 0, hi = d.vals.length;  // first value >= v
  while (lo < hi) { const m = (lo + hi) >> 1; if (d.vals[m] < v) lo = m + 1; else hi = m; }
  return d.cum[lo] / d.cum[d.cum.length - 1];
}
const rankText = f => f === null ? "" : f >= 0.5 ? L`top ${Math.max(1, Math.round(100 * (1 - f)))}%` : L`bottom ${Math.max(1, Math.round(100 * f))}%`;

function dashRender() {
  const el = document.getElementById("addr-dash");
  if (!dash.origin || !dash.rows.length) return;
  const T = live.cut, rows = dash.rows, base = dash.res.get(rows[0].id);
  const cell = (r, w) => {
    if (!r) return `<td class="k">…</td>`;
    if (r.error) return r.why ? `<td class="k" title="${r.why}">${r.error}</td>` : L`<td class="k" title="${r.error}">error</td>`;
    const v = (w ? r.J : r.P)[T - 1], b = base && !base.error ? (w ? base.J : base.P)[T - 1] : null, rk = dashRank(v, w, T);
    const chg = r === base || b === null ? "" :
      `<span class="chg ${v > b ? "up" : v < b ? "down" : ""}" title="${signed(v - b)} ${tr("vs")} ${rows[0].label.toLowerCase()}">${pct(v, b)}</span> <br>`;
    const rank = rk === null ? "" : L`<span title="Among the region's residents today (${rows[0].label.toLowerCase()}, leaving 08:00–09:00, ` +
      L`median): ${Math.round(100 * rk)}% live where fewer ${w ? "jobs" : "residents"} are within ${T} min">${rankText(rk)}</span>`;
    return `<td>${short1(v)}<div class="rank">${chg}${rank}</div></td>`;
  };
  const last = rows.length > 1 ? dash.res.get(rows[rows.length - 1].id) : null;
  const ok = r => r && !r.error;
  const gain = ok(last) && ok(base) ?
    L`<div class="meta" style="margin-top:6px"><b>${rows[rows.length - 1].label}</b> vs ${rows[0].label.toLowerCase()}: ` +
    L`${signed(last.P[T - 1] - base.P[T - 1])} residents (${pct(last.P[T - 1], base.P[T - 1])}) and ` +
    L`${signed(last.J[T - 1] - base.J[T - 1])} jobs (${pct(last.J[T - 1], base.J[T - 1])}) within ${T} min.</div>` : "";
  document.getElementById("addr-sum").textContent = tr(dash.label ? "At this address" : "From this point");
  el.innerHTML = (dash.label ? `<div class="meta"><b>${dash.label}</b></div>` : "") +
    L`<table class="iso-table dash-table"><tr><th>Within ${T} min</th><th>Residents</th><th>Jobs</th></tr>` +
    rows.map(s => `<tr><td>${s.label}</td>${cell(dash.res.get(s.id), 0)}${cell(dash.res.get(s.id), 1)}</tr>`).join("") +
    `</table>` + gain +
    L`<div class="meta" style="margin-top:4px">Leaving ${dash.dep}, median over the next hour, same modes as the map. ` +
    L`% change vs ${rows[0].label.toLowerCase()}; rank among the region's residents today` +
    (dash.dep !== "08:00" ? tr(" (their reach leaving 08:00–09:00)") : "") + `.</div>`;
  reachPump();  // the ranks at this budget, when they aren't there yet
}
