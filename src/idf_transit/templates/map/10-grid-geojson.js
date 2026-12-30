// ---------- grid cells → GeoJSON (LAEA → lon/lat via fitted cubic) ----------
function makeProjector(p) {
  return (E, N) => {
    const e = (E - p.e0) / p.scale, n = (N - p.n0) / p.scale;
    let lon = 0, lat = 0, k = 0;
    for (let i = 0; i <= p.deg; i++) for (let j = 0; j <= p.deg - i; j++) {
      const t = e ** i * n ** j; lon += p.lon[k] * t; lat += p.lat[k] * t; k++;
    }
    return [+lon.toFixed(6), +lat.toFixed(6)];
  };
}
let gridFilled = false;  // the grid source holds the cells (always on the plain map; the live page: gridEnsure)
function gridEnsure() {  // the live page: the cells as polygons, for the square density map (no smooth drawing)
  if (gridFilled || !map.getSource("grid")) return;
  map.getSource("grid").setData(gridGeoJSON(DATA.grid));
  hoverCell(null);  // the hover moves to the grid's (95-hover.js)
  gridFilled = true;
}
function cellRing(g, k) {  // cell k's square (lon, lat), closed
  const proj = g.projector || (g.projector = makeProjector(g.proj)), s = g.size;
  const E = g.x0 + g.i[k] * s, N = g.y0 + g.j[k] * s;
  const ring = [proj(E, N), proj(E + s, N), proj(E + s, N + s), proj(E, N + s)];
  ring.push(ring[0]);
  return ring;
}
function gridGeoJSON(g) {
  const proj = makeProjector(g.proj), s = g.size, cellKm2 = (s / 1000) ** 2;
  const features = new Array(g.i.length);
  for (let k = 0; k < g.i.length; k++) {
    const E = g.x0 + g.i[k] * s, N = g.y0 + g.j[k] * s;
    const ring = [proj(E, N), proj(E + s, N), proj(E + s, N + s), proj(E, N + s)];
    ring.push(ring[0]);
    features[k] = { type: "Feature", id: k,
      properties: { p: g.pop[k], j: g.jobs[k], pd: g.pop[k] / cellKm2, jd: g.jobs[k] / cellKm2, c: g.com[k] },
      geometry: { type: "Polygon", coordinates: [ring] } };
  }
  return { type: "FeatureCollection", features };
}

const stepColor = (prop, r) => ["step", ["get", prop], r.colors[0], ...r.breaks.flatMap((b, i) => [b, r.colors[i + 1]])];
const z = (a, b) => ["interpolate", ["linear"], ["zoom"], 8, a, 13, b];

