// ---------- opening a link: the map from the address's #part (ticket #24) ----------
// FROZEN (the user, 2026-12-26: "pin the link format so no linkrot occurs on the image download"): a saved picture carries its link as
// a QR code, printed or on a slide, so a link made once must open the same view for good. Its keys keep their meaning, and what
// a key can say stays readable. A new key may be added, for something a link without it leaves as it was. A value the map no longer
// offers gets its successor in LINK_NOW below. A format that can't be read this way takes a key of its own (v=2), and links
// without v= stay read as here. tests/test_link_format.py holds the format and links already made.
// #o=lng,lat: an isochrone from there (as if clicked); n=: the network, sf=1: step-free; t=: the tab (city, pop, jobs, else the
// isochrone); m=: its Show menu (time, gain, lost...); cut=: the cut-off (minutes, or the level of "time to reach"); dep=: the departure;
// timed=1: timed to the timetable; col=: Colour by; den=: the density; min=: the city's minutes; kind=: the reach tabs' kind;
// off=: the lines and layers unchecked, hide=1: only hidden; sq=1: squares; c=lng,lat and
// z=: the view (else centred on o). Unknown or out-of-range values are left out, silently (96-export.js mapLink writes them). The station pages
// (static_site, station_pages.py) open the map this way.
const LINK_BOUNDS = [1.2, 48.0, 3.7, 49.3];  // Île-de-France, with a margin: anything else is a bad value
// What a link says that the map no longer offers -> what it opens now, by key and value: ["n=gpe2027", "current"] the day those lines run.
const LINK_NOW = new Map([]);
async function openLink() {
  const h = new URLSearchParams(location.hash.slice(1)), now = (k, v) => LINK_NOW.get(`${k}=${v}`) ?? v;
  if (LINK_NOW.size) for (const [k, v] of [...h]) h.set(k, k === "off" ? v.split(",").map(g => now(k, g)).join(",") : now(k, v));
  const pt = k => {
    const v = (h.get(k) || "").split(",").map(Number);
    return v.length === 2 && v[0] >= LINK_BOUNDS[0] && v[0] <= LINK_BOUNDS[2] && v[1] >= LINK_BOUNDS[1] && v[1] <= LINK_BOUNDS[3]
      ? v : null;
  };
  const o = pt("o"), c = pt("c"), z = +h.get("z");
  if (!o && !c && !z) return;
  map.jumpTo({ center: c || o || map.getCenter(), zoom: z >= 7 && z <= 17 ? z : map.getZoom() });
  await stat.scenariosReady;
  const set = (id, v) => {  // a menu's value when it offers it; true when it changed
    const sel = document.getElementById(id);
    if (!v || sel.value === v || ![...sel.options].some(x => x.value === v)) return false;
    sel.value = v;
    return true;
  };
  const changed = (id, v) => { if (set(id, v)) document.getElementById(id).dispatchEvent(new Event("change")); };
  const tick = (id, on) => { const b = document.getElementById(id); if (b && !b.disabled && b.checked !== on) b.click(); };
  turnsHinted = !["time", "reach", "city", null].includes(h.get("m"));  // opened on a comparison: no hint of how to show it
  const n = h.get("n"), walker = (stat.scenarios || []).find(s => s.stepfree?.id === n);  // a step-free network by its own id
  changed("scenario", walker ? walker.id : n);
  if (walker || h.get("sf") === "1") tick("stepfree", true);
  if (h.get("hide") === "1") tick("modes-off", false);  // before the lines: they stay in the isochrone
  for (const g of (h.get("off") || "").split(",")) {
    const b = [...document.querySelectorAll("input[data-group]")].find(x => x.dataset.group === g);
    if (b?.checked) b.click();
  }
  if (h.get("sq") === "1") tick("smooth", false);
  const tab = ["city", "pop", "jobs"].find(t => t === h.get("t")), cut = +h.get("cut");
  if (tab) {  // its settings first, then the tab: drawn once
    if (tab === "city") { set("city-minutes", h.get("min")); set("city-mode", h.get("m")); }
    else {
      set("reach-kind", h.get("kind")); set("reach-mode", h.get("m"));
      if (h.has("cut") && Number.isInteger(cut)) {
        if (reachKind() === "needed") stat.level = Math.max(0, Math.min(cut, 50));  // (showNeeded keeps it within its levels)
        else if (cut >= 5 && cut <= 120 && cut % 5 === 0) stat.cut = cut;
      }
    }
    setTab(tab);
    return;
  }
  changed("live-color", h.get("col"));
  if (h.get("timed") === "1") tick("live-timed", true);
  if (["pop", "jobs"].includes(h.get("den"))) {
    live.first = false;  // the first isochrone unticks the density, but not one the link asks for (40-live.js)
    document.querySelector(`input[name="density"][value="${h.get("den")}"]`)?.click();
  }
  set("live-mode", h.get("m"));  // offered once the network is set (syncModes)
  const slider = document.getElementById("live-cut");  // the cut-off, minutes (15-120, by 5)
  if (cut >= +slider.min && cut <= +slider.max && cut % 5 === 0) { slider.value = cut; slider.dispatchEvent(new Event("input")); }
  const dep = h.get("dep"), sel = document.getElementById("live-dep");  // the departure, HH:MM
  if (dep && [...sel.options].some(x => x.value === dep)) { sel.value = dep; sel.dispatchEvent(new Event("change")); }
  if (o) {
    await liveQuery({ lng: o[0], lat: o[1] });
    const d = pt("d");  // d=lng,lat: the trip detail to that place (41-detail.js)
    if (d && DETAIL_OFFERED) {
      for (let i = 0; i < 200 && (live.busy || live.pending || !live.meta); i++) await new Promise(r => setTimeout(r, 100));
      detailOpen({ lng: d[0], lat: d[1] });
    }
  }
}
