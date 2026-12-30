// ---------- basemap: OpenStreetMap vector tiles (OpenFreeMap: free, no key), its land and streets under the
// map's layers and its place names over them (readable over an isochrone), more detailed as one zooms in ----------
const BASEMAP_STYLE = "https://tiles.openfreemap.org/styles/positron";
const BASEMAP_LABELS = /^(label_(other|village|town|city|city_capital)|water_name_.*|waterway_line_label|highway-name-(major|minor))$/;
// Our own look for its names (not OpenStreetMap's default): local names, no dots, a quiet grey hierarchy (Paris in
// bold capitals, then cities, towns, villages; neighbourhoods in small italic capitals from zoom 13), a wide halo:
// over the busy parts (bundles of lines and buses) the names keep a solid white ground.
// Fonts: what OpenFreeMap serves (Noto Sans Regular, Bold, Italic).
const NAME = ["coalesce", ["get", "name"], ["get", "name_en"]];
const zs = (...stops) => ["interpolate", ["linear"], ["zoom"], ...stops];
// Names keep off the rail lines and stations: the lines and stations hold invisible symbols in the labels' collision
// index (addLabelBlockers), and a name takes the first of these positions around its place that is clear of lines,
// stations and other names, centred first. MapLibre tries every position without overlap first, then falls back on
// the layer's text-overlap: Paris and the cities ("cooperative", few and far apart) are then centred over the lines
// (whose blockers are "always"); towns, villages and neighbourhoods ("never") are left out where nothing is clear,
// the most important first (OpenMapTiles' rank: symbol-sort-key), never one name over another ("cooperative" towns
// piled up on each other zoomed out).
// the positions: centred, then around the place at 0.6 em, then further (past a bundle of lines); offsets in ems,
// y down (an anchor names the side of the text at the place: "top" puts the text below it)
const ring = d => { const k = d * Math.SQRT1_2;
  return ["top", [0, d], "bottom", [0, -d], "right", [-d, 0], "left", [d, 0],
          "top-right", [-k, k], "top-left", [k, k], "bottom-right", [-k, -k], "bottom-left", [k, -k]]; };
// the outer ring only zoomed in (0.9 em at zoom 10, 1.6 from 12): zoomed out an em is kilometres and a name moved
// that far reads as another place's (towns have no dot)
const anchors = far => ["literal", ["center", [0, 0], ...ring(0.6), ...ring(far)]];
const PLACE_ANCHORS = { "text-variable-anchor-offset": ["interpolate", ["linear"], ["zoom"], 10, anchors(0.9), 12, anchors(1.6)],
                        "text-justify": "auto" };
const KEEP = { "text-overlap": "cooperative" };
const PLACE = (font, size, color, extra = {}) => ({
  layout: { "text-field": NAME, "text-font": [font], "text-size": size, "text-max-width": 8, "text-padding": 3,
            ...PLACE_ANCHORS, "symbol-sort-key": ["coalesce", ["get", "rank"], 99], ...extra },
  paint: { "text-color": color, "text-halo-color": "rgba(255,255,255,0.95)", "text-halo-width": 2.6, "text-halo-blur": 0.3 } });
const LABEL_STYLE = {
  label_city_capital: PLACE("Noto Sans Bold", zs(8, 13, 11, 16, 14, 20), "#2f353b",
                            { "text-transform": "uppercase", "text-letter-spacing": 0.18, ...KEEP }),
  label_city: PLACE("Noto Sans Regular", zs(8, 12, 11, 14, 14, 16), "#3b4147", KEEP),
  label_town: PLACE("Noto Sans Regular", zs(8, 10.5, 11, 12.5, 14, 14), "#4a5056"),
  label_village: PLACE("Noto Sans Regular", zs(9, 9.5, 12, 11, 14, 12.5), "#666c72"),
  label_other: { minzoom: 13, ...PLACE("Noto Sans Italic", zs(13, 9.5, 16, 11), "#7c8288",
                                      { "text-transform": "uppercase", "text-letter-spacing": 0.12 }) },
};
function restyleLabel(l) {  // the style's symbol layer, with our look where we have one
  const own = LABEL_STYLE[l.id];
  if (own) return { ...l, minzoom: own.minzoom ?? l.minzoom, layout: own.layout, paint: own.paint };
  const water = /^water|^waterway/.test(l.id);
  return { ...l, layout: { ...l.layout, "text-field": NAME, "text-size": water ? 12 : zs(13, 10.5, 16, 12) },
           paint: { "text-color": water ? "#5b7fa6" : "#80868c", "text-halo-color": "rgba(255,255,255,0.92)",
                    "text-halo-width": 2, "text-halo-blur": 0.3 } };
}
// A small device loads the basemap's tiles up to zoom BASEMAP_LOW_MAXZOOM only and stretches them beyond: each zoom
// level's tiles are parsed anew while zooming, and the densest (zoom 14, Paris) left ~150 MB of buffers waiting for the
// garbage collector on a 2 GB tablet (killed). Zoomed in, some minor streets and their names are missing.
const BASEMAP_LOW_MAXZOOM = 13;
async function lowTiles(src) {
  if (!PHONE_LIGHT || !src.url) return src;
  const tj = await (await fetch(src.url)).json();  // the TileJSON's maxzoom would override one set on the source
  const { url, ...rest } = src;
  return { ...rest, tiles: tj.tiles, minzoom: tj.minzoom ?? 0, maxzoom: Math.min(tj.maxzoom ?? 14, BASEMAP_LOW_MAXZOOM),
           ...(tj.bounds ? { bounds: tj.bounds } : {}), attribution: tj.attribution ?? src.attribution };
}
// The rail lines (not the buses: everywhere; nor the trams: thin) and the stations as obstacles for the names: invisible icons along the
// lines, as wide as a corridor of lines, and on each station, placed before the names (the topmost symbol layers
// are placed first) and kept in the collision index (icon-ignore-placement false); they never hide each other.
function addLabelBlockers() {
  if (!map.hasImage("label-blocker")) map.addImage("label-blocker", { width: 8, height: 8, data: new Uint8Array(8 * 8 * 4) });
  const icon = { "icon-image": "label-blocker", "icon-overlap": "always", "icon-ignore-placement": false, "icon-padding": 0 };
  map.addLayer({ id: "label-block-lines", type: "symbol", source: "lines", filter: ["!=", ["get", "mode"], "tram"],
    layout: { ...icon, "symbol-placement": "line", "symbol-spacing": 10, "icon-rotation-alignment": "map",
              "icon-size": zs(8, 0.6, 13, 1.3, 16, 1.8) },  // 8 px icons: about a corridor's width
    paint: { "icon-opacity": 0 } });
  map.addLayer({ id: "label-block-stations", type: "symbol", source: "stations",
    filter: ["any", ["in", ["get", "main_mode"], ["literal", ["rer", "transilien"]]], [">=", ["zoom"], 11]],
    layout: { ...icon, "icon-size": zs(8, 0.5, 11, 0.9, 14, 1.5) },
    paint: { "icon-opacity": 0 } });
}
// A phone or a small device (PHONE_LIGHT) shows the basemap's details only when close enough to read them: footpaths,
// minor streets, street names, its railways (the map draws its own lines), tunnels, airports, piers and minor labels
// appear once the screen's narrower side spans PHONE_DETAIL_M or less. Hidden below that zoom (visibility: MapLibre
// doesn't parse a hidden layer's features, while a minzoom saved nothing measurable): a new area at zoom 12 drew in
// 1.08-1.25 s against 1.22-3.95 s on the 2 GB tablet (23 of 44 layers, 5 areas each, 2026-12-19).
const PHONE_DETAIL = /^bm-.*(path|minor|pier|aeroway|ice_shelf|glacier|railway|boundary_disputed|highway-name|label_other|waterway_line_label|tunnel)/;
const PHONE_DETAIL_M = 600;
const phoneDetail = new Set();  // the layers held back
let phoneDetailShown = null;  // as last set (null: not yet)
const phoneDetailOn = () => map.getZoom() >= phoneDetailZoom();
function phoneDetailZoom() {  // the zoom at which the narrower side spans PHONE_DETAIL_M (512-pixel tiles, Paris's latitude)
  const c = map.getContainer(), narrow = Math.max(1, Math.min(c.clientWidth, c.clientHeight));
  const z = Math.log2(40075016.686 * Math.cos(48.85 * Math.PI / 180) * narrow / (512 * PHONE_DETAIL_M));
  return Math.min(z, map.getMaxZoom() - 0.5);  // a wide screen still gets them, at the last zooms
}
function applyPhoneDetail(force = false) {  // on zoom and resize: only when crossing the threshold
  const on = phoneDetailOn() && !!document.querySelector('input[data-group="basemap"]')?.checked;
  if (on === phoneDetailShown && !force) return;
  phoneDetailShown = on;
  for (const id of phoneDetail) if (map.getLayer(id)) map.setLayoutProperty(id, "visibility", on ? "visible" : "none");
}
async function addBasemap() {
  const box = document.querySelector('input[data-group="basemap"]');
  try {
    const st = await (await fetch(BASEMAP_STYLE)).json();
    map.setGlyphs(st.glyphs);
    if (st.sprite) map.setSprite(st.sprite);
    for (const [id, src] of Object.entries(st.sources)) if (src.type === "vector") map.addSource(`bm-${id}`, await lowTiles(src));
    const under = map.getLayer("grid-pop") ? "grid-pop" : undefined, ids = [];
    for (const l of st.layers) {
      if (l.type === "background" || !l.source || !map.getSource(`bm-${l.source}`)) continue;
      if (l.type === "symbol" && !BASEMAP_LABELS.test(l.id)) continue;
      if (PHONE_LIGHT && l.id === "building") continue;  // a small device: no buildings (the most geometry, zoomed in)
      const lay = { ...(l.type === "symbol" ? restyleLabel(l) : l), id: `bm-${l.id}`, source: `bm-${l.source}` };
      if (lay.minzoom === undefined) delete lay.minzoom;
      if (PHONE_LIGHT && PHONE_DETAIL.test(lay.id)) {
        phoneDetail.add(lay.id);
        lay.layout = { ...lay.layout, visibility: "none" };  // until applyPhoneDetail
      }
      if (l.type === "symbol") {  // names over the map's colours and lines, under stations, markers and the click
        map.addLayer(lay, map.getLayer("stations") ? "stations" : undefined);
      } else map.addLayer(lay, under);
      ids.push(lay.id);
    }
    addLabelBlockers();
    if (phoneDetail.size) for (const ev of ["zoom", "resize"]) map.on(ev, () => applyPhoneDetail());  // resize: a turned phone
    GROUPS.basemap = ids;
    setVisible("basemap", box.checked);  // (the details: applyPhoneDetail, in setVisible)
    // its streets replace the map's own major roads (still in the menu)
    const roads = document.querySelector('input[data-group="roads"]');
    if (roads && roads.checked && box.checked) { roads.checked = false; setVisible("roads", false); }
  } catch (err) {
    console.warn("basemap unavailable:", err);
    box.checked = false; box.disabled = true;
    box.parentElement.title = tr("Could not load the online map (offline?)");
  }
  // the major roads still ticked (no basemap): drawn now (20-map.js roadsEnsure)
  if (document.querySelector('input[data-group="roads"]')?.checked) roadsEnsure();
}

