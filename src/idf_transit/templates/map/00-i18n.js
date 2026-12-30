// ---------- the page in English or French (a toggle) ----------
// Text is written in English in the code: plain strings through tr("…"), built ones through the tag L`… ${x} …`,
// both looked up in FR (00-i18n-fr.js: keys with "{}" for each ${…}, runs of white space as one space; a
// translation may take the values in another order, "{0}", "{1}"). Values put into an L string are translated
// too when FR has them (a word such as "jobs"), and decimals get a comma. The page's own HTML is translated once,
// on load (i18nDom). The language: ?lang=fr|en, else the last chosen, else the browser's. Changing it reloads the
// page, keeping the view, the settings and the click (i18nSave, i18nRestore).
// The published site is in French only for now (the English version comes later): no toggle, no ?lang=en there.
// The local server keeps both, for the work on the English.
const FR_ONLY = !!DATA?.live?.static;
const LANG = (() => {
  if (FR_ONLY) return "fr";
  try {
    const q = new URLSearchParams(location.search).get("lang");
    if (q === "fr" || q === "en") return q;
    const s = localStorage.getItem("idf-lang");
    if (s === "fr" || s === "en") return s;
    return (navigator.language || "").toLowerCase().startsWith("fr") ? "fr" : "en";
  } catch (err) { return "en"; }
})();
const LOCALE = LANG === "fr" ? "fr-FR" : "en-GB";
// For search engines: the canonical address of the page shown (the published site, in French only: its root,
// whatever ?lang says; the local server: its language's, ?lang=fr or ?lang=en)
(() => {
  const q = new URLSearchParams(location.search).get("lang"), link = document.createElement("link");
  link.rel = "canonical";
  link.href = "https://transports.albanceau.com/" + (!FR_ONLY && (q === "fr" || q === "en") ? `?lang=${q}` : "");
  document.head.append(link);
})();
const i18nNorm = s => s.replace(/\s+/g, " ");
const i18nMissing = new Set();
function i18nMiss(key) {  // on localhost: what isn't translated yet, once each
  if (i18nMissing.has(key)) return;
  i18nMissing.add(key);
  if (["127.0.0.1", "localhost"].includes(location.hostname)) console.warn("i18n: no French for", JSON.stringify(key));
}
const dec = s => LANG === "fr" ? String(s).replace(/(\d)\.(\d)/, "$1,$2") : String(s);  // a decimal comma
function tr(s) {
  if (LANG !== "fr" || typeof s !== "string") return s;
  const t = FR[i18nNorm(s)];
  if (t === undefined) { i18nMiss(i18nNorm(s)); return s; }
  return t;
}
function L(strings, ...vals) {
  if (LANG !== "fr") return strings.reduce((a, s, i) => a + vals[i - 1] + s);
  const v = vals.map(x => typeof x === "number" ? dec(x)
    : typeof x !== "string" ? x
    : FR_VALUES[x] !== undefined ? FR_VALUES[x]
    : /^[−+-]?\d+\.\d+[Mk%]?$/.test(x) ? dec(x) : x);
  const key = i18nNorm(strings.join("{}")), t = FR[key];
  if (t === undefined) { i18nMiss(key); return strings.reduce((a, s, i) => a + v[i - 1] + s); }
  let i = 0;
  return t.replace(/\{(\d*)\}/g, (_, n) => String(v[n === "" ? i++ : +n]));
}
function i18nDom() {  // the page's own HTML: text, titles and placeholders, and the toggle
  const panel = document.querySelector(".panel h1");
  if (panel && !FR_ONLY) {
    const b = document.createElement("button");
    b.id = "lang"; b.textContent = LANG === "fr" ? "English" : "Français";
    b.title = LANG === "fr" ? "Show the page in English" : "Afficher la page en français";
    b.style.cssText = "float:right;font:inherit;font-size:11px;font-weight:400;padding:1px 7px;border:1px solid #cfcfcf;" +
      "border-radius:5px;background:#fff;cursor:pointer;color:#444";
    b.addEventListener("click", () => {
      try { localStorage.setItem("idf-lang", LANG === "fr" ? "en" : "fr"); } catch (err) { /* private mode: the URL says it */ }
      i18nSave();
      const u = new URL(location.href);
      u.searchParams.set("lang", LANG === "fr" ? "en" : "fr");
      location.replace(u);
    });
    panel.appendChild(b);
  }
  if (panel) {
    const a = document.createElement("a");  // the about page (methodology.md, in French)
    a.id = "about"; a.href = "about.html"; a.textContent = LANG === "fr" ? "À propos" : "About";
    a.style.cssText = "float:right;font-size:11px;font-weight:400;margin:2px 8px 0 0;color:#555";
    panel.appendChild(a);
    if (DATA.live) {  // the station pages (station_pages.py; in French): the web version and the local server
      const g = a.cloneNode();
      g.id = "stations"; g.href = "gares/"; g.textContent = LANG === "fr" ? "Gares" : "Stations";
      panel.appendChild(g);
      const x = a.cloneNode();  // every station's access and changes (station_access.py; in French)
      x.id = "access"; x.href = "stations/"; x.textContent = LANG === "fr" ? "Accès aux gares" : "Station access";
      panel.appendChild(x);
      const t = a.cloneNode();  // the modelled timetables (horaires.py; in French), at the map's departure hour (99-params.js)
      t.id = "timetables"; t.href = "horaires/?h=08:00"; t.textContent = LANG === "fr" ? "Horaires" : "Timetables";
      panel.appendChild(t);
      if (DATA.live.delays !== false) {  // the delays page (delays_page.py; in French), when the map counts them
        const d = a.cloneNode();
        d.id = "delays"; d.href = "retards.html"; d.textContent = LANG === "fr" ? "Retards" : "Delays";
        panel.appendChild(d);
      }
    }
  }
  if (LANG !== "fr") { document.documentElement.lang = "en"; return; }
  document.documentElement.lang = "fr";
  document.title = tr(document.title);
  const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let n; (n = walk.nextNode());) {
    const t = n.nodeValue.trim();
    if (t && FR[i18nNorm(t)] !== undefined) n.nodeValue = n.nodeValue.replace(t, FR[i18nNorm(t)]);
  }
  for (const e of document.querySelectorAll("[title], [placeholder]"))
    for (const a of ["title", "placeholder"]) {
      const v = e.getAttribute(a);
      if (v && FR[i18nNorm(v.trim())] !== undefined) e.setAttribute(a, FR[i18nNorm(v.trim())]);
    }
}
const I18N_KEEP = ["scenario", "live-dep", "live-color", "live-mode", "live-cut", "fine-detail", "city-minutes", "reach-kind", "reach-cut"];
function i18nSave() {  // what the page shows, for the reload in the other language
  try {
    const c = map.getCenter(), s = { center: [c.lng, c.lat], zoom: map.getZoom(), tab: stat.tab,
      stepfree: document.getElementById("stepfree")?.checked || false,
      timed: document.getElementById("live-timed")?.checked || false,
      origin: live.origin ? [live.origin.lng, live.origin.lat] : null, values: {} };
    for (const id of I18N_KEEP) { const e = document.getElementById(id); if (e) s.values[id] = e.value; }
    sessionStorage.setItem("idf-state", JSON.stringify(s));
  } catch (err) { /* nothing kept */ }
}
async function i18nRestore() {  // after the reload: the view, the controls, the tab and the click
  let s;
  try { s = JSON.parse(sessionStorage.getItem("idf-state") || "null"); sessionStorage.removeItem("idf-state"); } catch (err) { return; }
  if (!s) return;
  map.jumpTo({ center: s.center, zoom: s.zoom });
  const set = (id, v, ev) => { const e = document.getElementById(id); if (!e || e.value === v) return false;
    if (e.tagName === "SELECT" && ![...e.options].some(o => o.value === v)) return false;
    e.value = v; e.dispatchEvent(new Event(ev)); return true; };
  // the networks come from the server: wait for the list (a few seconds at most)
  for (let i = 0; i < 50 && document.getElementById("scenario").options.length < 2 && s.values.scenario !== "current"; i++)
    await new Promise(r => setTimeout(r, 100));
  set("scenario", s.values.scenario, "change");
  const sf = document.getElementById("stepfree");
  if (sf && sf.checked !== s.stepfree && !sf.disabled) sf.click();
  for (const id of ["live-dep", "live-color", "live-mode", "fine-detail"]) set(id, s.values[id], "change");
  const tm = document.getElementById("live-timed");
  if (tm && !!s.timed !== tm.checked) tm.click();
  set("live-cut", s.values["live-cut"], "input");
  // the other tabs' controls redraw their tab: set them on it
  if (s.tab && s.tab !== "iso") {
    setTab(s.tab);
    if (s.tab === "city") set("city-minutes", s.values["city-minutes"], "change");
    else { set("reach-kind", s.values["reach-kind"], "change"); set("reach-cut", s.values["reach-cut"], "input"); }
  }
  if (s.origin) liveQuery({ lng: s.origin[0], lat: s.origin[1] }, 60);
}
i18nDom();
