// ---------- map ----------
// MapLibre draws with WebGL. Some browsers turn it off (IronFox, LibreWolf, Tor Browser and other hardened Firefoxes,
// for privacy): the map would stay blank, so the page says why and how to turn it back on.
(function webglCheck() {
  const c = document.createElement("canvas");
  let ok = false;
  try { ok = !!(c.getContext("webgl2") || c.getContext("webgl")); } catch (err) { ok = false; }
  if (ok) return;
  const m = document.getElementById("map");
  m.innerHTML = `<div class="no-webgl"><b>${tr("This browser has WebGL turned off, and the map needs it.")}</b><br>` +
    tr("Turn it back on, or open the page in another browser. In IronFox or LibreWolf: about:config, set webgl.disabled to false.") +
    `</div>`;
})();
// A phone (narrow screen): the panel is a sheet over the bottom of the map and a tap opens a place's card (97-mobile.js)
const MOBILE = matchMedia("(max-width: 700px)").matches;
// the phone layout's width, watched: the controls placed on the map (networks, view, Parameters) go back into the
// sheet when the window narrows past it, and out again when it widens (a window resized, a browser's phone view)
const PHONE_MQ = matchMedia("(max-width: 700px)");
// A device with 2 GB of memory or less, or a phone that doesn't report more than 4 (navigator.deviceMemory: Chrome
// only, 0.25-8 GB; an iPhone reports nothing): the web version keeps one network in memory at a time (worker.js
// ?low=1) and has no finer map when zoomed in (70-fine.js), which would grow the engine's memory past what the browser
// is given (ticket #41: a 2 GB tablet's Chromium was killed). A phone reporting 8 GB keeps both networks of a
// comparison: no rebuild a click (~3.5-4.5 s on the tablet, user's choice 2026-12-19).
const TINY_MEMORY = (navigator.deviceMemory || 8) <= 2;  // 2 GB or less (Chrome reports it; Safari doesn't: 8 assumed)
const LOW_MEMORY = TINY_MEMORY || (MOBILE && !(navigator.deviceMemory > 4));
// A phone or a small device: a lighter map to draw (pixel ratio, tiles, buildings), whatever its memory
const PHONE_LIGHT = MOBILE || TINY_MEMORY;
// phones draw at most at 2x (labels on a 3x screen look a little soft): at 3x a headless phone's first isochrone
// after zooming around often never came back (2x: always did); ?dpr=3 tries it on a real one (the smooth layer's
// texture stays at 2x then: smoothTexScale)
const PHONE_MAX_DPR = +new URLSearchParams(location.search).get("dpr") || 2;
// its lines and outlines tiled to zoom 12 only (overzoomed beyond: the same look; geojson-vt cuts and MapLibre holds
// far fewer tiles zoomed in) with a narrower margin round each tile
const GEO_LOW = PHONE_LIGHT ? { maxzoom: 12, buffer: 32 } : {};
// The layers that never change (bus routes, communes, départements, major roads): on the live map, vector tiles built
// beforehand (vector_tiles.py, DATA.tiles: the same cut as MapLibre's for GeoJSON), fetched and read only where and when
// they show. As GeoJSON, MapLibre's worker cut them into tiles at every zoom and kept them all (~50 MB after map motions
// on a 2 GB tablet, ticket #41). The static map (a file opened without a server) keeps them as GeoJSON: on small
// devices simplified more when tiled (geojson-vt's tolerance in pixels, MapLibre's default 0.375: no visible change on
// the tablet, 2026-12-21; not the rail lines, which break apart at 1), the major roads tiled once shown.
const TILES = DATA.tiles;
const geoLow = tolerance => PHONE_LIGHT ? { ...GEO_LOW, tolerance } : GEO_LOW;
const NO_FEATURES = () => ({ type: "FeatureCollection", features: [] });
// a static layer's source: its tile set's (and its layer in the tiles), or its own GeoJSON source
const staticSource = (layer, set) => TILES ? { source: `tiles-${set}`, "source-layer": layer } : { source: layer };
function addStaticSources() {
  if (!TILES) return;
  const root = new URL(".", location.href).href;  // the tiles' address from the page's (MapLibre's worker needs it whole)
  for (const [set, { bounds }] of Object.entries(TILES.sets))
    map.addSource(`tiles-${set}`, { type: "vector", tiles: [`${root}${TILES.url}/${set}/{z}/{x}/{y}.pbf`],
                                    minzoom: TILES.minzoom, maxzoom: TILES.maxzoom, bounds });
}
let roadsFilled = false;
function roadsEnsure() {  // the static map's major roads, once shown (the basemap's streets replace them: addBasemap)
  if (roadsFilled || !map.getSource("roads") || TILES) return;
  roadsFilled = true;
  map.getSource("roads").setData(DATA.roads);
}
// and no tiles loaded while a zoom animates (a pinch, a fly to a place): each zoom level crossed was loaded and laid out
// in turn (~1,000 tiles in the stress run's zoom motion, ~190 MB of MapLibre worker memory awaiting the garbage
// collector, the 2 GB tablet's last killer). Its sources' tile managers are paused from the zoom's start to the move's
// end (MapLibre 5's TileManager.pause/resume: tiles already loaded are drawn scaled meanwhile), then load the final
// zoom's tiles only.
function pauseTilesWhileZooming() {
  const managers = () => Object.values(map.style?.tileManagers || {}).filter(m => typeof m.pause === "function" && typeof m.resume === "function");
  let paused = [];
  map.on("zoomstart", () => { if (!paused.length) { paused = managers(); paused.forEach(m => m.pause()); } });
  map.on("moveend", () => { const p = paused; paused = []; p.forEach(m => m.resume()); });
}
const SHEET_CLOSED = 40;  // the phone's drawer closed, px: its handle alone (97-mobile.js)
const map = new maplibregl.Map({
  container: "map",
  // the opening view (the user): Paris and the inner suburbs. A phone: 27 km across, Paris in the middle, whatever its size
  ...(MOBILE ? { bounds: [[2.1536, 48.7295], [2.5264, 48.9745]], fitBoundsOptions: { padding: { top: 0, bottom: SHEET_CLOSED, left: 0, right: 0 } } }
             : { center: [2.3488, 48.8566], zoom: 11.6 }),
  attributionControl: { compact: true },
  // zoom limits: the whole region (scale bar ~10 km) to a street's buildings (~50 m; 10 m isochrones: 70-fine.js)
  minZoom: 7.9, maxZoom: 18,
  // a small device keeps fewer tiles out of view (MapLibre: 5 zoom levels' worth; zooming out from a street on a
  // 2 GB tablet held the street's tiles while loading the region's, and Chromium was killed). A 2 GB one also draws
  // one pixel per CSS pixel (a 1.5x tablet: 2.25 times fewer pixels to shade and to hold); a phone with more memory
  // draws at its screen's resolution up to 2x (at 1, a 3x phone's map looked pixelated)
  ...(PHONE_LIGHT ? { pixelRatio: TINY_MEMORY ? 1 : Math.min(window.devicePixelRatio || 1, PHONE_MAX_DPR), maxTileCacheZoomLevels: 1,
                     maxTileCacheSize: 24 } : {}),
  // north up, flat: no rotation or tilt by mouse, touch or keyboard (pan and zoom only)
  bearing: 0, pitch: 0, maxPitch: 0, dragRotate: false, pitchWithRotate: false, touchPitch: false,
  style: {
    version: 8,
    sources: {},
    layers: [
      { id: "background", type: "background", paint: { "background-color": "#f3f2ee" } },
    ],
  },
});
map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
map.touchZoomRotate.disableRotation();
map.keyboard.disableRotation();
map.addControl(new maplibregl.ScaleControl({ unit: "metric" }), "bottom-right");
// The "i" in the corner (MapLibre's credits): opened by the reader, it also names the map's own sources, the timetables' day first (the
// user: "little info panel lacking some info here", "and the date of the timetables used there"). On loading it shows the base map's
// credits alone, as before: they hide the least. Its first click then adds ours instead of closing it. In full under the Parameters (#sources).
function cornerCredits() {
  const box = document.querySelector("#map .maplibregl-ctrl-attrib"), button = box?.querySelector(".maplibregl-ctrl-attrib-button");
  if (!button) return;
  const link = (who, url) => `<a href="${url}" target="_blank" rel="noopener">${who}</a>`;
  const idfm = link("Île-de-France Mobilités", "https://data.iledefrance-mobilites.fr/explore/dataset/offre-horaires-tc-gtfs-idfm/");
  const day = DATA.live?.day
    ? new Date(DATA.live.day + "T12:00").toLocaleDateString(LOCALE, { day: "numeric", month: "long", year: "numeric" }) : "";
  const ours = document.createElement("div"), timetables = () => {  // in the user's words, with the generated lines of the network shown
    const now = (stat.scenarios || []).find(s => s.id === baseScenario()), made = (now?.lines || []).map(l => l.line);
    return (day ? L`Timetables of today's lines based on those published for ${day} (${idfm})` : L`Timetables: ${idfm}`) +
      (made.length ? L`, synthetic timetables for lines ${made.join(", ")} and the RER E to Mantes-la-Jolie` : "");
  };
  ours.className = "ours";
  ours.innerHTML = [L`Timetables: ${idfm}`, L`Residents and jobs: ${link("INSEE", "https://www.insee.fr/")}`,
    L`Addresses: ${link("IGN", "https://geoservices.ign.fr/")}`,
    L`Grand Paris Express: ${link("Société des grands projets", "https://www.grandparisexpress.fr/")}`,
    L`Engine: ${link("Conveyal R5", "https://github.com/conveyal/r5")}`].map(s => `<div>${s}</div>`).join("");
  button.after(ours);
  button.addEventListener("click", () => { ours.firstChild.innerHTML = timetables(); }, true);
  document.getElementById("scenario").addEventListener("change", () => { ours.firstChild.innerHTML = timetables(); });
  button.addEventListener("click", e => {
    if (box.classList.contains("asked")) return;
    box.classList.add("asked");
    if (box.classList.contains("maplibregl-compact-show")) { e.preventDefault(); e.stopImmediatePropagation(); }
  }, true);
}
cornerCredits();
// the export button in the same corner, above the scale and the credits: MapLibre stacks a corner's controls
const exportTools = document.querySelector(".tools");
if (exportTools) map.addControl({ onAdd() { const d = document.createElement("div"); d.className = "maplibregl-ctrl";
  d.appendChild(exportTools); return d; }, onRemove() {} }, "bottom-right");

const GROUPS = {
  pop: ["grid-pop"], jobs: ["grid-jobs"],
  bus: ["lines-bus"], metro: ["lines-metro-casing", "lines-metro"], rer: ["lines-rer-casing", "lines-rer"],
  transilien: ["lines-transilien-casing", "lines-transilien"], tram: ["lines-tram-casing", "lines-tram"],
  stations: ["stations"], departements: ["departements"], communes: ["communes"],
  roads: ["roads-primary", "roads-trunk", "roads-motorway"], basemap: [],  // basemap: filled by addBasemap
  isochrones: ["iso-fill", "iso-line", "iso-origin"],
  live: ["live-tt", "live-origin"],
  "acc-best": ["acc-best"], "acc-worst": ["acc-worst"], "acc-suspect": ["acc-suspect"],
};
const MARKER_STYLE = {  // kind: [fill, stroke, radius]
  best: ["#1a9850", "#ffffff", 8], worst: ["#d73027", "#ffffff", 8], suspect: ["#ffffff", "#e08214", 6],
};
const LINE_WIDTH = { rer: [2, 5], transilien: [1.4, 3.6], metro: [1, 3.6], tram: [0.8, 2.6] };  // at zoom 8 → 13
// a mode's line width (+ extra px: the casing); the GPE's lines (80-tabs.js, property gpe) are in the metro
// layer but as thick as the RER
const lineWidth = (mode, extra = 0) => {
  const at = i => LINE_WIDTH[mode][i] + extra;
  if (mode !== "metro") return z(at(0), at(1));
  const gpe = i => ["case", ["to-boolean", ["get", "gpe"]], LINE_WIDTH.rer[i] + extra, at(i)];
  return z(gpe(0), gpe(1));
};
// lines sharing a corridor side by side: each piece's offset in px at zoom 8 and 13 (linework.py, the same widths)
const LINE_OFFSET = ["interpolate", ["linear"], ["zoom"], 8, ["coalesce", ["get", "o8"], 0], 13, ["coalesce", ["get", "o13"], 0]];

// The stations' dots: white discs with a dark outline, their radius and outline in px by zoom. A line's offset is in
// pixels, so its stations' dots are shifted by as much (o8, o13: [right, down] px at zoom 8 and 13, linework.station_dots):
// a place on the ground is on the line at one zoom only, and on the line beside it at others. MapLibre's circles can't be
// shifted one by one, icons can: the dots are icons, one picture per zoom level (the outline grows less than the radius).
// An icon's shift is read once per zoom level, then scaled as its size: "at" holds each level's, right in the middle of
// the level (elsewhere at most 0.7 px off the line's own, where four lines run together).
const DOT_RADIUS = [8, 1.5, 11, 3, 14, 5.5], DOT_OUTLINE = [8, 0.6, 13, 1.4], DOT_FULL = 5.5;
const DOT_LEVELS = [7, 8, 9, 10, 11, 12, 13, 14];  // tiles' zooms, the last one's for all beyond
const byLevel = f => ["step", ["zoom"], f(0), ...DOT_LEVELS.slice(1).flatMap((z, i) => [z, f(i + 1)])];
const levelMiddle = z => z === 7 ? 8 : z === 14 ? 14 : z + 0.5;  // (the map starts at 7.9)
function valueAt(stops, z) {  // zoom, value, zoom, value...: as MapLibre's linear interpolation
  let i = 0;
  while (i < stops.length - 4 && z > stops[i + 2]) i += 2;
  const t = Math.min(1, Math.max(0, (z - stops[i]) / (stops[i + 2] - stops[i])));
  return stops[i + 1] + t * (stops[i + 3] - stops[i + 1]);
}
function stationDots(features) {
  for (const { properties: p } of features) p.at ??= DOT_LEVELS.map(level => {
    const z = levelMiddle(level), size = valueAt(DOT_RADIUS, z) / DOT_FULL;
    return [0, 1].map(k => p.o13 ? valueAt([8, p.o8[k], 13, p.o13[k]], z) / size : 0);
  });
  return features;
}
function addDotImages() {
  for (const level of DOT_LEVELS) {
    // two of its pixels for one of the screen's, at the largest size the level shows (sharper than one for one)
    const z = levelMiddle(level), scale = 2 * map.getPixelRatio() * valueAt(DOT_RADIUS, level + 1) / DOT_FULL;
    const outline = DOT_FULL * valueAt(DOT_OUTLINE, z) / valueAt(DOT_RADIUS, z), side = 2 * Math.ceil((DOT_FULL + outline) * scale + 1);
    const c = document.createElement("canvas");
    c.width = c.height = side;
    const g = c.getContext("2d");
    const disc = (r, color) => {  // half a screen pixel less, as MapLibre's circles, which fade within their radius
      g.fillStyle = color; g.beginPath(); g.arc(side / 2, side / 2, r * scale - 1, 0, 2 * Math.PI); g.fill(); };
    disc(DOT_FULL + outline, "#2b2b2b"); disc(DOT_FULL, "#ffffff");
    map.addImage(`dot-${level}`, g.getImageData(0, 0, side, side), { pixelRatio: scale });
  }
}

// After a zoom, MapLibre can leave the former zoom's station dots over the new ones until it next draws (it lets go of the
// symbols it kept to fade out after a drawing): one more once at rest. The pointer's moves used to do it (95-hover.js).
map.on("zoomend", () => map.once("idle", () => map.triggerRepaint()));

map.on("load", () => {
  if (PHONE_LIGHT) pauseTilesWhileZooming();
  const g = DATA.grid;

  // The cells as polygons: 78,579 of them, which MapLibre's worker cuts into tiles and keeps (~260-420 MB, the most of
  // the page's memory: a 2 GB tablet killed it). The live page doesn't need them: the hover finds the cell on the
  // lattice (cellAt, 95-hover.js) and the density is drawn smooth (60-smooth.js). It keeps the source and its layers
  // empty (anchors for the order of the layers) and fills them only for the square density map (gridEnsure).
  map.addSource("grid", { type: "geojson", data: DATA.live ? { type: "FeatureCollection", features: [] } : gridGeoJSON(g), ...GEO_LOW });
  gridFilled = !DATA.live;
  for (const k of ["pop", "jobs"]) {
    map.addLayer({ id: `grid-${k}`, type: "fill", source: "grid",
      filter: [">", ["get", k === "pop" ? "p" : "j"], 0],
      layout: { visibility: k === "pop" ? "visible" : "none" },
      paint: { "fill-color": stepColor(k === "pop" ? "pd" : "jd", RAMPS[k]), "fill-antialias": false,
               "fill-opacity": 0.82 } });
  }
  // Transparent layer for hovering cells in every mode, darkens the hovered cell.
  map.addLayer({ id: "grid-hit", type: "fill", source: "grid",
    paint: { "fill-color": "#000", "fill-antialias": false,
             "fill-opacity": ["case", ["boolean", ["feature-state", "hover"], false], 0.25, 0] } });

  addStaticSources();
  if (!TILES) map.addSource("communes", { type: "geojson", data: DATA.communes, ...geoLow(1) });
  map.addLayer({ id: "communes", type: "line", ...staticSource("communes", "base"), minzoom: 8.5,
    paint: { "line-color": "#8a8a8a", "line-width": z(0.3, 0.9), "line-opacity": 0.7 } });
  if (!TILES) map.addSource("departements", { type: "geojson", data: DATA.departements, ...geoLow(1) });
  map.addLayer({ id: "departements", type: "line", ...staticSource("departements", "base"),
    paint: { "line-color": "#4a4a4a", "line-width": z(1.1, 2.2) } });

  if (DATA.isochrones) addIsochrones(DATA.isochrones);

  if (!TILES) map.addSource("roads", { type: "geojson", data: NO_FEATURES(), ...GEO_LOW });  // filled when shown: roadsEnsure
  const roadStyle = { primary: ["#bdbdbd", z(0.5, 1.6), 9], trunk: ["#9e9e9e", z(0.9, 2.4), 0], motorway: ["#858585", z(1.1, 3), 0] };
  for (const [cls, [color, width, minzoom]] of Object.entries(roadStyle)) {
    map.addLayer({ id: `roads-${cls}`, type: "line", ...staticSource("roads", "roads"), minzoom, filter: ["==", ["get", "class"], cls],
      layout: { "line-cap": "round", "line-join": "round" }, paint: { "line-color": color, "line-width": width } });
  }

  if (!TILES) map.addSource("bus", { type: "geojson", data: NO_FEATURES(), ...geoLow(1.5) });  // (none on the static map)
  map.addLayer({ id: "lines-bus", type: "line", ...staticSource("bus", "base"), layout: { "line-cap": "round", "line-join": "round" },
    paint: { "line-color": ["get", "color"], "line-width": z(0.3, 1.2), "line-opacity": 0.75 } });
  map.addSource("lines", { type: "geojson", data: DATA.lines, ...GEO_LOW });
  for (const mode of ["tram", "transilien", "rer", "metro"]) {  // heavier modes on top
    const f = ["==", ["get", "mode"], mode], lay = { "line-cap": "round", "line-join": "round" };
    map.addLayer({ id: `lines-${mode}-casing`, type: "line", source: "lines", filter: f, layout: lay,
      paint: { "line-color": "#ffffff", "line-width": lineWidth(mode, 2), "line-offset": LINE_OFFSET } });
    map.addLayer({ id: `lines-${mode}`, type: "line", source: "lines", filter: f, layout: lay,
      paint: { "line-color": ["get", "color"], "line-width": lineWidth(mode), "line-offset": LINE_OFFSET } });
  }

  addDotImages();
  map.addSource("stations", { type: "geojson", data: { type: "FeatureCollection", features: stationDots(DATA.stations.features) }, ...GEO_LOW });
  map.addLayer({ id: "stations", type: "symbol", source: "stations",
    filter: ["any", ["in", ["get", "main_mode"], ["literal", ["rer", "transilien"]]], [">=", ["zoom"], 11]],
    layout: { "icon-image": byLevel(i => `dot-${DOT_LEVELS[i]}`), "icon-size": zs(...DOT_RADIUS.map((v, i) => i % 2 ? v / DOT_FULL : v)),
              // (the hover's query reads the layer again on properties turned to text: no shift to look for there)
              "icon-offset": byLevel(i => ["case", ["==", ["typeof", ["get", "at"]], "string"], ["literal", [0, 0]],
                                           ["array", "number", 2, ["at", i, ["array", ["get", "at"]]]]]),
              // all drawn, in the data's order, and no name kept off by them (label-block-stations does that: 30-basemap.js)
              "icon-overlap": "always", "icon-ignore-placement": true, "icon-padding": 0, "symbol-z-order": "source" } });

  addMarkers();
  addBasemap();
  if (DATA.isochrones) map.moveLayer("iso-origin");  // put the origin on top of everything
  // no density map at first (the drawer's default): hide the layers the page draws, set the legend
  document.querySelector('input[name="density"][value="none"]').dispatchEvent(new Event("change"));
  if (DATA.live) initLive();
});
// A column opened or closed on the map's right (the trip detail, the parameters): the map gets narrower or wider and
// what it shows stays where it was on the screen (the user). MapLibre keeps the centre instead: everything slid by half
// the column's width. Returns the width gained, in pixels.
function mapRoom(change) {
  const box = map.getContainer(), before = box.clientWidth;
  change();
  const gained = box.clientWidth - before;
  map.resize();
  if (gained) map.panBy([gained / 2, 0], { animate: false });
  return gained;
}

