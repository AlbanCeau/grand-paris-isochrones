// ---------- the trip detail (ticket #75): every departure of the hour to a place ----------
// A right click on the isochrone (a long press on a touch screen, 21-press.js, or a phone's place card) offers "Afficher le détail": a panel listing, for
// each departure minute of the window, the journey the engine finds (query.rs routes_all, /api/detail): the walk to
// the first stop, each vehicle with its wait, each change, the walk at the end. The map's own (the hover's, the
// median) is marked by the engine. Each vehicle links to its timetable at that hour (horaires.py ?h=). Observability: the map's
// minutes, taken apart. On the published site the browser's engine answers instead (40-live.js apiFetch, worker.js detail, journey).
const DETAIL_OFFERED = !!LIVE;
const detail = { box: null, menu: null, req: 0, to: null, asked: null, timed: false, minis: [] };
// to: the place shown; asked: its last request; timed: the map's departures then; minis: the open departure's minimaps
const hm = s => `${Math.floor(s / 3600) % 24}:${String(Math.floor(s / 60) % 60).padStart(2, "0")}`;
// a step's time as the engine counts it, to the second (the user): only the schematic strip rounds to the minute
const dur = s => s < 60 ? `${Math.max(0, s)} s` : `${Math.floor(s / 60)} min ${String(s % 60).padStart(2, "0")} s`;
const hms = s => `${String(Math.floor(s / 3600) % 24).padStart(2, "0")}:${String(Math.floor(s / 60) % 60).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
function detailBox() {
  if (detail.box) return detail.box;
  const b = detail.box = document.createElement("div");
  b.id = "detail"; b.className = "detail"; b.hidden = true;
  b.innerHTML = `<h2 class="params-head"><span class="detail-title">${tr("Fastest trip")}</span><span><button type="button" class="detail-link">${tr("Copy the link")}</button>` +
    `<button type="button" class="detail-x" aria-label="${tr("Close")}">×</button></span></h2><div class="detail-body"></div>`;
  b.querySelector(".detail-x").addEventListener("click", detailClose);
  b.querySelector(".detail-link").addEventListener("click", async e => {
    try { await navigator.clipboard.writeText(location.href); e.target.textContent = tr("Link copied"); } catch (err) { /* the address bar has it */ }
    setTimeout(() => { e.target.textContent = tr("Copy the link"); }, 2000);
  });
  document.body.appendChild(b);
  addEventListener("keydown", e => { if (e.key === "Escape" && !b.hidden) detailClose(); });
  return b;
}
// The open departure's breakdown away, its minimaps released first: each is a MapLibre map with its WebGL context, and a
// browser keeps 16 of those a page, then takes the oldest, the main map's.
function detailClear() {
  for (const m of detail.minis.splice(0)) m.remove();
  detail.box.querySelectorAll(".dep-row .db").forEach(d => d.remove());
  detail.box.querySelectorAll(".dep-row.open").forEach(d => d.classList.remove("open"));
}
function detailClose() {
  if (!detail.box) return;
  detail.box.hidden = true;
  detail.req++;  // an answer still on its way: not drawn
  detailClear();
  detail.marker?.remove(); detail.marker = null;
  // the place out of the address too: a reload would open the panel again
  history.replaceState(null, "", location.href.replace(/&d=[^&]*/, ""));
  mapRoom(() => document.documentElement.classList.remove("detail-open"));
}
// The arrival, marked by a small flag in Paris' colours, on the map only while its panel is open (the user): placed by
// detailOpen, removed by detailClose, nowhere else.
const FLAG = `<svg width="22" height="28" viewBox="0 0 22 28" aria-hidden="true"><path d="M3 27V2" stroke="#1f1f1f" stroke-width="2.2" ` +
  `stroke-linecap="round"/><rect x="4" y="2.5" width="6" height="12" fill="#1a3a8f"/><rect x="10" y="2.5" width="6" height="12" ` +
  `fill="#d8232a"/></svg>`;  // Paris' flag: square, blue and red
function detailFlag(lngLat) {
  detail.marker?.remove();
  const el = document.createElement("div"); el.className = "arrival-flag"; el.innerHTML = FLAG;
  // its foot on the point: the pole's base, at the SVG's bottom left (x 3 of 22)
  detail.marker = new maplibregl.Marker({ element: el, anchor: "bottom-left", offset: [-3, 0] })
    .setLngLat([lngLat.lng, lngLat.lat]).addTo(map);
}
function detailMenuClose() { detail.menu?.remove(); detail.menu = null; }
function detailMenu(e) {
  detailMenuClose();
  if (stat.tab !== "iso" || !live.origin || nearUi(e.point)) return;
  e.originalEvent?.preventDefault();
  const m = detail.menu = document.createElement("div");
  m.className = "ctx-menu";
  m.innerHTML = `<button type="button">${tr("Show the detail")}</button>`;
  const r = map.getContainer().getBoundingClientRect();
  m.querySelector("button").addEventListener("click", () => { detailMenuClose(); detailOpen(e.lngLat); });
  document.body.appendChild(m);
  // beside the point, inside the window (a phone is hardly wider than the menu)
  m.style.left = `${Math.max(4, Math.min(r.left + e.point.x + 4, innerWidth - m.offsetWidth - 4))}px`;
  m.style.top = `${Math.max(4, Math.min(r.top + e.point.y + 4, innerHeight - m.offsetHeight - 4))}px`;
}
// the map's minutes for a departure (null: doesn't arrive): the engine says so when the journey shown takes another time
const mapMinutes = r => r.map_minutes ?? r.minutes, mapSeconds = r => r.counted_s ?? null;  // (the same, to the second)
// The hour in a few words: the map's time for the place, which is the departure the engine marks (query.rs routes_all:
// its median over every departure, the ones that don't arrive counted as longest), how many arrive and in what time.
function detailSummary(rs, k) {
  const max = LIVE.max_minutes, all = rs.map(mapMinutes).filter(m => m !== null), n = all.length;
  if (!n) return L`No departure arrives within ${max} min.`;
  const shown = rs.find(r => r.map), med = mapMinutes(shown), a = Math.min(...all), b = Math.max(...all);
  if (detail.timed && med !== null) {  // the timed rider's trips, each counted once
    const own = rs.filter(r => !r.at_random && !r.walk_only).map(r => mapMinutes(r) ?? Infinity).sort((a, b) => a - b), trips = own.length;
    if (rs.length === 1 && trips) return `${med} min. ` + tr("One departure in the hour.");
    // the map's time is their median, but against a network with fewer trips, or when something is quicker than it
    return (own[Math.ceil(trips / 2) - 1] === med ? L`Median ${med} min, from ${a} to ${b} min` : L`${med} min on the map, from ${a} to ${b} min`) + ". " +
      (trips > 1 ? L`${trips} departures in the hour.` : trips ? tr("One departure in the hour.") : "");
  }
  if (med !== null) return L`Median ${med} min, from ${a} to ${b} min` + "." +
    (n < rs.length ? " " + L`${n} of ${rs.length} departures arrive, the others count as the longest.` : "");
  return L`Median: not reachable within ${max} min.` + " " + L`${n} of ${rs.length} departures arrive, in ${a} to ${b} min.` +
    (live.filled?.[k] && !detail.timed ? " " + L`The ${live.tt[k]} min on the map are a guess: from a reached cell around it, then on foot.` : "");
}
// The hour's spread around its median (the user, 2026-12-25): a bar a departure, from the median's black line up when it takes longer, down
// when shorter. A train every 10 minutes gives teeth of 10: a minute less for each minute waited out, then the next train's. The scale
// is the same everywhere, 5 minutes each way, so that two places compare at a glance. A greater swing widens it to 10, then 15 and 30
// (60 and 120 for the rare rest). Drawn to the second (the user): in whole
// minutes half of an hour's departures could sit on the median. One too close to it for a bar is a black mark on its line, one that
// doesn't arrive a grey ground.
const SWINGS = [5, 10, 15, 30, 60, 120];
const CHART = { w: 328, h: 98, left: 40, right: 8, top: 8, bottom: 20 };  // the panel's width inside its margins
const BAR = 3.2, BAR_ON = 4.4;  // of the 4.7 a departure has: at rest, highlighted
const chartX = (i, n) => CHART.left + (CHART.w - CHART.left - CHART.right) * i / Math.max(1, n - 1);
// Where the departures sit on the axis (`at`), a slot a minute: one each, or, timed to the timetable (`start`, the hour's first minute,
// "HH:MM"), only where there is one to take, some a little before the hour (rider.rs' early margin). On foot all the way: nowhere.
const minuteOf = t => +t.slice(0, 2) * 60 + +t.slice(3, 5);
function chartAxis(rs, start) {
  if (!start) return { n: rs.length, at: rs.map((r, i) => i), time: i => rs[i].departure };
  const from = minuteOf(start), at = rs.map(r => r.walk_only ? null : (minuteOf(r.departure) - from + 1500) % 1440 - 60);
  const low = Math.min(0, ...at.filter(x => x !== null));
  return { n: 60 - low, at: at.map(x => x === null ? null : x - low), time: i => hms(((from + low + i + 1440) % 1440) * 60).slice(0, 5) };
}
function detailChart(rs, axis = chartAxis(rs)) {
  const ms = rs.map(r => mapSeconds(r) === null ? null : mapSeconds(r) / 60), all = ms.filter(m => m !== null).sort((a, b) => a - b);
  if (!all.length || axis.at.every(x => x === null)) return "";
  const med = ms[rs.findIndex(r => r.map)] ?? all[all.length >> 1];  // (the median doesn't arrive: that of those that do)
  const low = all[0], high = all[all.length - 1], swing = Math.max(med - low, high - med), s = SWINGS.find(x => x >= swing) ?? swing;
  const { w, h, left, right, top, bottom } = CHART, mid = (top + h - bottom) / 2, k = (h - bottom - top) / 2 / s;
  const x = i => +chartX(i, axis.n).toFixed(1), y = m => +(mid - (m - med) * k).toFixed(1);
  const step = (w - left - right) / Math.max(1, axis.n - 1);
  const rule = (m, cls) => `<line class="${cls}" x1="${left - 2}" x2="${w - right + 2}" y1="${y(m)}" y2="${y(m)}"/>`;
  // a highlighted departure's minute, behind the bars (the user: a light grey segment the width of a minute)
  const band = cls => `<rect class="${cls}" visibility="hidden" x="${(-step / 2).toFixed(2)}" y="${top}" width="${step.toFixed(2)}" height="${h - bottom - top}"/>`;
  const label = (m, t) => `<text x="${left - 6}" y="${y(m) + 3.5}" text-anchor="end">${t}</text>`;
  const hours = Array.from({ length: axis.n }, (_, i) => [axis.time(i), i]).filter(([t]) => /:(00|15|30|45)$/.test(t));
  const even = m => Math.abs(y(m) - y(med)) < 2, bar = m => even(m) ? [y(med) - 2, 4] : [Math.min(y(m), y(med)), Math.abs(y(m) - y(med))];
  return `<div class="dep-chart"><svg viewBox="0 0 ${w} ${h}" role="img" aria-label="${L`Travel time by departure, from ${Math.floor(low)} to ${Math.floor(high)} min`}">` +
    ms.map((m, i) => m === null && axis.at[i] !== null ? `<rect class="none" x="${(x(axis.at[i]) - step / 2).toFixed(1)}" y="${top}" width="${step.toFixed(2)}" height="${h - bottom - top}"/>` : "").join("") +
    band("at") + band("opened") + rule(med + s, "grid") + rule(med - s, "grid") +
    ms.map((m, i) => {
      const b = m === null || axis.at[i] === null ? null : bar(m);
      return b ? `<rect class="dep${even(m) ? " even" : ""}" data-i="${i}" x="${(x(axis.at[i]) - BAR / 2).toFixed(1)}" y="${+b[0].toFixed(1)}" width="${BAR}" height="${b[1].toFixed(1)}"/>` : "";
    }).join("") + rule(med, "mid") +
    label(med + s, `+${s}`) + label(med, `${Math.floor(med)} min`) + label(med - s, `−${s}`) +
    hours.map(([t, i]) => `<text x="${x(i)}" y="${h - 4}" text-anchor="${i ? "middle" : "start"}">${t}</text>`).join("") +
    `</svg><span class="dep-tip" hidden></span></div>`;
}
// Under the pointer: the departure and its time. A click goes to it in the list and opens it. Back from the list (the user): its row
// under the pointer (point, -1: none), and the one open (opened). Each has its minute's band and a bar a little darker and wider.
function detailChartLive(box, rs, axis, go) {
  const svg = box.querySelector("svg"), at = box.querySelector(".at"), tip = box.querySelector(".dep-tip"), flag = box.querySelector(".opened");
  const bars = new Map([...box.querySelectorAll(".dep")].map(b => [+b.dataset.i, b])), { n } = axis;
  let over = -1, open = -1;
  const paint = () => bars.forEach((b, k) => {
    const on = k === over || k === open, w = on ? BAR_ON : BAR;
    b.classList.toggle("on", on);
    b.setAttribute("width", w);
    b.setAttribute("x", (chartX(axis.at[k], n) - w / 2).toFixed(1));
  });
  const place = (g, i) => {
    const on = i >= 0 && axis.at[i] !== null;
    g.setAttribute("visibility", on ? "visible" : "hidden");
    if (on) g.setAttribute("transform", `translate(${chartX(axis.at[i], n).toFixed(1)} 0)`);
    paint();
  };
  const point = i => { over = i; place(at, i); };
  const opened = i => { open = i; place(flag, i); };
  const near = e => {
    const r = svg.getBoundingClientRect(), x = (e.clientX - r.left) * CHART.w / r.width;
    const to = (x - CHART.left) / (CHART.w - CHART.left - CHART.right) * (n - 1), far = i => axis.at[i] === null ? Infinity : Math.abs(axis.at[i] - to);
    return rs.reduce((k, _, i) => far(i) < far(k) ? i : k, 0);  // the nearest departure
  };
  const show = e => {
    const i = near(e), m = mapMinutes(rs[i]);
    point(i);
    tip.innerHTML = `<b>${rs[i].departure}</b> ${m === null ? tr("not reachable") : `${m} min`}`;
    tip.hidden = false;
    const wide = box.clientWidth, px = chartX(axis.at[i], n) * wide / CHART.w;
    tip.style.left = `${Math.max(0, Math.min(wide - tip.offsetWidth, px - tip.offsetWidth / 2))}px`;
  };
  svg.addEventListener("pointermove", show);
  svg.addEventListener("pointerdown", show);
  box.addEventListener("pointerleave", () => { point(-1); tip.hidden = true; });
  svg.addEventListener("click", e => go(near(e)));
  return { point, opened };
}
// what the engine can't vouch for in a journey (query.rs breakdown's issues, `exact` false): said under the step
const detailOdd = r => r.exact === false || (r.legs || []).some(l => l.walk_issue);
const detailNote = text => `<div class="meta db-note odd">${text}</div>`;
const walkNote = l => l.walk_issue === "not_found"
  ? detailNote(tr("The engine's tables give no walk here: counted as 0, its time is in the wait."))
  : l.walk_issue === "cut"
    ? detailNote(L`The engine's tables give ${dur(l.walk_full_s)} for this walk, more than there was before the vehicle: shortened to fit.`)
    : "";
// one step of a journey, as a line of the breakdown
const detailStep = (icon, text, m) => `<div class="db-step"><span class="db-ic">${icon}</span><span class="db-t">${text}</span>` +
  `<span class="db-m">${m}</span></div>`;
// a vehicle's own departure in its line's timetable, marked there (horaires.py HOUR_JS), found by its stops and times
const timetableHref = l => `horaires/${l.timetable}?h=${l.board}&de=${encodeURIComponent(l.from)}&d=${l.board_s}` +
  `&vers=${encodeURIComponent(l.to)}&a=${l.alight_s}`;
const timetableLink = (l, text) => l.timetable
  ? `<a href="${timetableHref(l)}" target="_blank" rel="noopener" title="${tr("This departure in the timetable")}">${text}</a>` : text;
// a station's name: linked to its page once the walks are known (detailStations)
const stationName = (l, i, end) => `<span class="db-st" data-leg="${i}" data-end="${end}">${end === "board" ? l.from : l.to}</span>`;
function detailBreak(r) {
  if (r.minutes === null) return `<div class="db">${tr("not reachable")}</div>`;
  const out = [];
  if (r.exact === false) out.push(detailNote(
    L`Not exact: the search of the whole hour counts ${mapMinutes(r)} min for this departure. The journey shown comes from a search of this minute alone.`));
  const wheels = onWheels(), icon = walkIcon();
  if (r.walk_only) return `<div class="db">${out.join("")}${detailStep(icon, wheels ? tr("without transit all the way") : tr("walk all the way"), `${r.minutes} min`)}` +
    `<div class="mini" data-w="direct"></div></div>`;
  r.legs.forEach((l, i) => {
    // the access walk is walked (its streets on a minimap); a change is the transfer table's time between two stops,
    // looked up, not walked: no path drawn for it (the user)
    if (i === 0) out.push(detailStep(icon, wheels ? L`To ${stationName(l, i, "board")}` : L`Walk to ${stationName(l, i, "board")}`, dur(l.walk_s)) + walkNote(l) +
                          `<div class="db-access" data-w="access"></div><div class="mini" data-w="access"></div>`);
    else out.push(detailStep("", L`Change at ${stationName(l, i, "board")} (transfer table)`, dur(l.walk_s)) + walkNote(l));
    if (l.wait_s > 0) out.push(detailStep("", tr("Wait"), dur(l.wait_s)));
    out.push(detailStep(timetableLink(l, roundel(l)), `${stationName(l, i, "board")} ${timetableLink(l, hms(l.board_s))} → ` +
                        `${stationName(l, i, "alight")} ${timetableLink(l, hms(l.alight_s))}`, dur(l.ride_s)));
  });
  if (r.egress_s !== undefined) {
    // the walk at the end is the egress table's time, looked up (the median over the cell's points): drawn as the
    // table's own search walked it, to the point at the median
    out.push(detailStep(icon, wheels ? tr("To the place (egress table)") : tr("Walk to the place (egress table)"), dur(r.egress_s)) +
             `<div class="meta db-note">${tr("The table's time is the median walk from the stop to the 25 m points of the place's cell. The walk drawn goes to the point at the median, not exactly to the flag.")}</div>` +
             `<div class="db-access" data-w="egress"></div><div class="mini" data-w="egress"></div>`);
  }
  if (r.egress_s !== undefined) out.push(`<div class="db-total">${detailStep("", tr("Total"),
    dur(r.legs.reduce((t, l) => t + l.walk_s + l.wait_s + l.ride_s, r.egress_s)))}</div>`);
  return `<div class="db">${out.join("")}</div>`;
}
// Each station's name in the breakdown, linked to its page with what the journey uses there (station_access.py MAP_JS):
// from the entrance to the platform, from a platform to the next one's, from the platform to the exit. A change leads to
// the other stop itself (a bus stop, another station) when it isn't on the page. No page (a bus stop): no link.
function detailStations(db, r, w) {
  const last = r.legs.length - 1, at = p => `${p[0].toFixed(6)},${p[1].toFixed(6)}`;
  const door = (walk, k) => walk?.entrance >= 0 ? `acces:${at(walk.coords[k < 0 ? walk.coords.length - 1 : 0])}` : null;
  db.querySelectorAll(".db-st").forEach(el => {
    const i = +el.dataset.leg, board = el.dataset.end === "board", s = w.stops[i];
    const page = s && (board ? s.board_page : s.alight_page);
    if (!page) return;
    const stop = (j, end, name) => {
      const x = w.stops[j];
      if (x[`${end}_page`] === page) return `quai:${x[`${end}_id`]}`;
      return x[end] ? `arret:${at(x[end])},${name}` : null;
    };
    let de, a, t;
    if (board && i === 0) { de = door(w.access, -1); a = stop(0, "board"); t = de && w.access.station_s; }
    else if (!board && i === last) { de = stop(i, "alight"); a = door(w.egress, 0); t = a && w.egress.station_s; }
    else {
      const k = board ? i - 1 : i;  // the change from vehicle k to the next
      de = stop(k, "alight", r.legs[k].to); a = stop(k + 1, "board", r.legs[k + 1].from); t = r.legs[k + 1].walk_s;
    }
    const q = [["de", de], ["a", a], ["t", t]].filter(x => x[1] !== null && x[1] !== undefined).map(x => `${x[0]}=${encodeURIComponent(x[1])}`);
    el.innerHTML = `<a href="stations/${page}?${q.join("&")}" target="_blank" rel="noopener" title="${tr("The platforms and entrances used, on the station's page")}">${el.textContent}</a>`;
  });
}
// what the journeys depend on: the origin, the network, the departure, the lines left out, timed to the timetable or not (then the network
// compared too: 40-live.js routeRow), the place's cell
const detailQuery = k => `lat=${live.origin.lat.toFixed(6)}&lon=${live.origin.lng.toFixed(6)}&dep=${document.getElementById("live-dep").value}` +
  `&scenario=${encodeURIComponent(live.meta.scenario)}&cell=${k}&off=${(live.meta.off || []).join(",")}` +
  (live.meta.timed ? "&timed=1" + (live.meta.ref ? `&ref=${encodeURIComponent(live.meta.ref)}` : "") : "");
async function detailOpen(lngLat) {
  const k = gridAt(lngLat), box = detailBox(), body = box.querySelector(".detail-body");
  if (k === null) return;
  detailClear();
  detail.to = lngLat; detail.asked = detailQuery(k); detail.timed = !!live.meta.timed;
  // the panel's link (98-link.js): the origin, the network, the departure and this place
  const f = x => x.toFixed(5);
  history.replaceState(null, "", `#o=${f(live.origin.lng)},${f(live.origin.lat)}&n=${encodeURIComponent(live.meta.scenario)}` +
    `&dep=${document.getElementById("live-dep").value}${detail.timed ? "&timed=1" : ""}&d=${f(lngLat.lng)},${f(lngLat.lat)}`);
  box.hidden = false;
  const covered = -mapRoom(() => document.documentElement.classList.add("detail-open"));
  detailFlag(lngLat);
  // the place under the panel that just opened: the map moved by what shows it, and no more
  const past = map.project([lngLat.lng, lngLat.lat]).x - (map.getContainer().clientWidth - 40);
  if (covered > 0 && past > 0 && past < covered + 40) map.panBy([past, 0]);
  body.innerHTML = `<p class="meta">${tr("Loading…")}</p>`;
  const req = ++detail.req;
  let rs;
  try {
    const r = await apiFetch(`/api/detail?${detail.asked}`);
    if (!r.ok) throw new Error(`server: ${r.status}`);
    rs = await r.json();
  } catch (err) { if (req === detail.req) body.innerHTML = `<p class="meta">Error: ${err.message}</p>`; return; }
  if (req !== detail.req) return;
  rs = rs.slice().reverse();  // earliest departure first
  const first = document.getElementById("live-dep").value, last = hms((minuteOf(first) + 59) * 60).slice(0, 5);
  const day = new Date(LIVE.day + "T12:00").toLocaleDateString(LOCALE, { weekday: "long", day: "numeric", month: "long", year: "numeric" });
  box.querySelector(".detail-title").textContent = detail.timed ? L`Departures timed to the timetable, from ${first} to ${last}`
    : L`Fastest trip, minute by minute from ${first} to ${last}`;  // (the user's title)
  const axis = chartAxis(rs, detail.timed ? first : null), any = r => detail.timed && r.walk_only;  // on foot: when one likes
  const ll = p => `${p.lat.toFixed(5)}, ${p.lng.toFixed(5)}`;
  body.innerHTML = `<dl class="detail-pts"><dt>${tr("From")}</dt><dd><span data-addr="o">${ll(live.origin)}</span><br><small>${ll(live.origin)}</small></dd>` +
    `<dt>${tr("To")}</dt><dd><span data-addr="d">${ll(lngLat)}</span><br><small>${ll(lngLat)}</small></dd>` +
    `<dt>${tr("Day")}</dt><dd>${day}</dd></dl>` +
    `<p class="meta">${detailSummary(rs, k)}</p>` +
    detailChart(rs, axis) +
    rs.map((r, i) => `<div class="dep-row${r.map ? " map" : ""}" data-i="${i}">` +
      `<div class="dep-head"><b>${any(r) ? tr("any time") : r.departure}</b><span>${r.minutes === null ? "—" : `${r.minutes} min`}</span>` +
      (detailOdd(r) ? `<i class="odd">${tr("to check")}</i>` : "") + (r.map ? `<em>${r.at_random ? tr("the map's, leaving at random") : tr("the map's")}</em>` : "") + `</div>` +
      (r.legs?.length && r.egress_s !== undefined ? tripHtml(r, true) : "") + `</div>`).join("");
  body.querySelectorAll(".dep-row").forEach(row => row.addEventListener("click", e => {
    if (e.target.closest("a")) return;
    const open = row.querySelector(".db");
    detailClear();
    graph?.opened(open ? -1 : +row.dataset.i);
    if (open) return;
    row.classList.add("open");
    row.insertAdjacentHTML("beforeend", detailBreak(rs[+row.dataset.i]));
    detailWalks(row.querySelector(".db"), rs[+row.dataset.i], k);
  }));
  const chart = body.querySelector(".dep-chart");
  let graph = null;  // (no departure arrives: none)
  if (chart) {  // it stays in sight under the head, and a departure opened from it lands under it
    const head = box.querySelector(".params-head").offsetHeight;
    box.style.setProperty("--head", `${head}px`); box.style.setProperty("--under", `${head + chart.offsetHeight}px`);
  }
  if (chart) graph = detailChartLive(chart, rs, axis, i => {
    const row = body.querySelector(`.dep-row[data-i="${i}"]`);
    if (!row.classList.contains("open")) row.click();
    row.scrollIntoView({ block: "start" });  // under the chart (its scroll-margin-top)
  });
  if (graph) body.querySelectorAll(".dep-row").forEach(row => {  // a mouse's: a finger has no hover to end
    row.addEventListener("pointerenter", e => { if (e.pointerType === "mouse") graph.point(+row.dataset.i); });
    row.addEventListener("pointerleave", e => { if (e.pointerType === "mouse") graph.point(-1); });
  });
  body.querySelectorAll(".strip").forEach(s => {
    centreChevrons(s);
    if (s.scrollWidth > s.clientWidth) s.style.zoom = s.clientWidth / s.scrollWidth;  // five vehicles: smaller, not cut
  });
  for (const [key, p] of [["o", live.origin], ["d", lngLat]]) nearestAddress(p).then(a => {
    const s = body.querySelector(`[data-addr="${key}"]`);
    if (a && s && req === detail.req) s.textContent = a;
  });
  box.scrollTop = 0;  // from the top at each place (the user)
}
// An exact isochrone drawn (40-live.js): the open panel's journeys again when they depend on what changed (the origin
// moved, another network or departure, not the colours), to the same place. Not while the origin is dragged: once dropped.
function detailRefresh() {
  if (!detail.box || detail.box.hidden || live.dragging) return;
  if (detailQuery(gridAt(detail.to)) === detail.asked && detail.timed === !!live.meta.timed) return;
  detailOpen(detail.to);
}
// The nearest address to a point (IGN's Géoplateforme, reverse: the address search's service, 45-address.js).
const addrCache = new Map();
async function nearestAddress(p) {
  const key = `${p.lng.toFixed(5)},${p.lat.toFixed(5)}`;
  if (addrCache.has(key)) return addrCache.get(key);
  try {
    const r = await fetch(`${GEOCODER.replace("/search", "/reverse")}?lon=${p.lng.toFixed(6)}&lat=${p.lat.toFixed(6)}&limit=1&index=address`);
    const f = (await r.json()).features?.[0]?.properties, d = f && Math.round(f.distance ?? 0);
    const a = f ? `${f.label}${d ? ` (${L`${d} m away`})` : ""}` : null;
    addrCache.set(key, a);
    return a;
  } catch (err) { return null; }
}
// the same two points on openstreetmap.org, walking: its own router's way, a check on the model's (the user)
function osmLink(a, b) {
  const f = x => x.toFixed(5);
  return `<a class="osm-link" target="_blank" rel="noopener" href="https://www.openstreetmap.org/directions` +
    `?engine=fossgis_osrm_foot&route=${f(a[1])},${f(a[0])};${f(b[1])},${f(b[0])}">${tr("Check against OpenStreetMap's walking directions")}</a>`;
}
// The walks of one journey (/api/walks: read from the engine, query.rs access_leg, direct_leg, doors.rs
// stop_median_walk), each on a minimap under its line of the breakdown: its streets, where it starts and ends; the first
// and the last split into their street part and, through a station's entrance or exit, the way to or from the platform.
async function detailWalks(db, r, k) {
  if (!r.legs?.length && !r.walk_only) return;
  let w;
  try {
    const q = `/api/walks?lat=${live.origin.lat.toFixed(6)}&lon=${live.origin.lng.toFixed(6)}&cell=${k}` +
      `&scenario=${encodeURIComponent(live.meta.scenario)}&stops=${(r.legs || []).map(l => `${l.from_stop}-${l.to_stop}`).join(",")}`;
    const res = await apiFetch(q);
    if (!res.ok) throw new Error(res.status);
    w = await res.json();
  } catch (err) { return; }
  if (!db.isConnected) return;  // its departure closed since (detailClear): no minimap for it
  const acc = w.access, end = w.egress, last = w.stops[w.stops.length - 1]?.alight;
  if (r.legs?.length) detailStations(db, r, w);
  else if (w.direct) db.querySelector(".db-m").textContent = dur(w.direct.total_s);  // on foot: the engine's seconds
  // through a station: the street's part and the way inside, in walking order
  const split = (key, walk, inside) => {
    const el = db.querySelector(`.db-access[data-w="${key}"]`);
    if (!el || !(walk?.entrance >= 0)) return;
    // (the way inside is approximate: its platform's depth and a straight line, never a measured path)
    const parts = [[tr("of which in the street"), dur(walk.street_s)], [inside, `≈ ${dur(walk.station_s)}`]];
    el.innerHTML = (key === "egress" ? parts.reverse() : parts).map(([t, s]) => detailStep("", t, s)).join("");
  };
  split("access", acc, tr("of which entrance to platform"));
  split("egress", end, tr("of which platform to exit"));
  const draw = (key, coords, ends, inside, outOf = null) => {
    const el = db.querySelector(`.mini[data-w="${key}"]`);
    if (!el || !coords?.length) { el?.remove(); return; }
    detailMini(el, coords, ends, inside, outOf);
    el.insertAdjacentHTML("afterend", osmLink(ends[0] || coords[0], ends[1] || coords[coords.length - 1]));
  };
  // through an entrance: the walk ends at the one the engine took, its arrow and OpenStreetMap's link too (the user);
  // from there to the platform, dashed (inside the station: no geometry, its time apart)
  const door = acc?.entrance >= 0 ? acc.coords[acc.coords.length - 1] : null, board = w.stops[0]?.board;
  draw("access", acc?.coords, [acc?.coords?.[0], door || board], door && board ? [door, board] : null);
  draw("direct", w.direct?.coords, [w.direct?.coords?.[0], w.direct?.coords?.[w.direct.coords.length - 1]]);
  // the last walk the same way: from the stop, or from the exit the table took, the way to it from the platform dashed
  draw("egress", end?.coords, [end?.coords?.[0], end?.coords?.[end.coords.length - 1]], null,
       end?.entrance >= 0 && last ? [last, end.coords[0]] : null);
}
function detailMini(el, coords, ends, inside = null, outOf = null) {
  const lons = coords.map(c => c[0]), lats = coords.map(c => c[1]);
  for (const e of [...ends, ...(inside || []), ...(outOf || [])]) if (e) { lons.push(e[0]); lats.push(e[1]); }
  const m = new maplibregl.Map({ container: el, style: BASEMAP_STYLE, interactive: false, attributionControl: false,
                                 bounds: [[Math.min(...lons), Math.min(...lats)], [Math.max(...lons), Math.max(...lats)]],
                                 fitBoundsOptions: { padding: 18, maxZoom: 17 } });
  detail.minis.push(m);  // released by detailClear
  m.on("load", () => {
    m.addSource("walk", { type: "geojson", data: { type: "LineString", coordinates: coords } });
    m.addLayer({ id: "walk", type: "line", source: "walk", paint: { "line-color": "#2370cd", "line-width": 3.5 },
                 layout: { "line-cap": "round", "line-join": "round" } });
    if (outOf) {  // inside the station, from the platform to the exit
      m.addSource("out", { type: "geojson", data: { type: "LineString", coordinates: outOf } });
      m.addLayer({ id: "out", type: "line", source: "out", paint: { "line-color": "#2370cd", "line-width": 2.5,
                   "line-dasharray": [1.5, 1.5] } });
    }
    if (inside) {
      m.addSource("inside", { type: "geojson", data: { type: "LineString", coordinates: inside } });
      m.addLayer({ id: "inside", type: "line", source: "inside", paint: { "line-color": "#2370cd", "line-width": 2.5,
                   "line-dasharray": [1.5, 1.5] } });
    }
    // where it starts: a dark circle; where it arrives: an arrow along its last stretch, to show the way (the user)
    const tip = ends[1] || coords[coords.length - 1];
    let k = coords.length - 1;
    while (k > 0 && coords[k][0] === tip[0] && coords[k][1] === tip[1]) k--;
    const from = coords[k], cos = Math.cos(tip[1] * Math.PI / 180);
    const bearing = Math.atan2((tip[0] - from[0]) * cos, tip[1] - from[1]) * 180 / Math.PI;
    if (!m.hasImage("walk-arrow")) {  // not "arrow": the basemap's sprite has one, grey
      const c = document.createElement("canvas"); c.width = c.height = 48;
      const g = c.getContext("2d");
      g.fillStyle = "#2370cd"; g.strokeStyle = "#fff"; g.lineWidth = 5; g.lineJoin = "round";
      g.beginPath(); g.moveTo(24, 4); g.lineTo(43, 42); g.lineTo(24, 32); g.lineTo(5, 42); g.closePath(); g.stroke(); g.fill();
      m.addImage("walk-arrow", g.getImageData(0, 0, 48, 48), { pixelRatio: 2 });
    }
    m.addSource("ends", { type: "geojson", data: { type: "FeatureCollection", features: [
      ...(ends[0] ? [{ type: "Feature", properties: {}, geometry: { type: "Point", coordinates: ends[0] } }] : []) ] } });
    m.addLayer({ id: "ends", type: "circle", source: "ends", paint: { "circle-radius": 5, "circle-color": "#fff",
                 "circle-stroke-width": 2.5, "circle-stroke-color": "#222" } });
    m.addSource("tip", { type: "geojson", data: { type: "Point", coordinates: tip } });
    m.addLayer({ id: "tip", type: "symbol", source: "tip", layout: { "icon-image": "walk-arrow", "icon-size": 1, "icon-rotate": bearing,
                 "icon-rotation-alignment": "map", "icon-allow-overlap": true, "icon-ignore-placement": true } });
  });
}
if (DETAIL_OFFERED) map.on("contextmenu", detailMenu);
map.on("movestart", () => detailMenuClose());
document.addEventListener("click", e => { if (detail.menu && !detail.menu.contains(e.target)) detailMenuClose(); });
