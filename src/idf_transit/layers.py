"""Reference map layers: rail/tram lines and stations, major roads, admin units."""

from __future__ import annotations

import json
import logging
import os
import zipfile
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pacsv
import pyarrow.parquet as pq
import pyogrio
import shapely
import shapely.ops

from .census import load_communes
from . import full_timetable, linecolours, versions
from .config import CRS_GRID, CRS_WGS84, PROCESSED, SOURCES

log = logging.getLogger(__name__)

VERSION = 1  # raise it when a rule below that makes the lines, the stations or the bus routes changes, or a colour of linecolours
LINES = PROCESSED / "transit_lines.parquet"
LINE_SHAPES = PROCESSED / "transit_line_shapes.parquet"  # each route's distinct shapes (the map's drawing: linework)
STATIONS = PROCESSED / "transit_stations.parquet"
ROADS = PROCESSED / "roads_major.parquet"
DEPARTEMENTS = PROCESSED / "departements_idf.parquet"

DEPARTEMENT_NAMES = {
    "75": "Paris", "77": "Seine-et-Marne", "78": "Yvelines", "91": "Essonne",
    "92": "Hauts-de-Seine", "93": "Seine-Saint-Denis", "94": "Val-de-Marne", "95": "Val-d'Oise",
}  # fmt: skip

# Display order: heavier modes drawn on top.
MODES = ("tram", "transilien", "rer", "metro")
VAL_NAMES = {"ORLYVAL", "CDG VAL"}  # automated light metros, tagged as trams in the feed

ROAD_CLASSES = ("motorway", "trunk", "primary")


def _classify(route: pd.Series) -> str | None:
    rt, agency, name = route["route_type"], route["agency_name"], route["route_short_name"]
    if rt == "1" or name in VAL_NAMES:
        return "metro"
    if rt == "2":
        return {"RER": "rer", "Transilien": "transilien"}.get(agency)  # TER excluded
    if rt in ("0", "5", "6", "7"):  # tram, cable tram, aerial lift (Câble C1), funicular
        return "tram"
    return None


def _read(zf: zipfile.ZipFile, name: str, columns: list[str] | None = None) -> pa.Table:
    with zf.open(name) as f:
        return pacsv.read_csv(
            f,
            convert_options=pacsv.ConvertOptions(
                include_columns=columns,
                column_types={c: pa.string() for c in (columns or [])} or None,
            ),
        )


def build_transit() -> tuple[gpd.GeoDataFrame, gpd.GeoDataFrame]:
    """Metro / RER / Transilien / tram line geometries and their stations."""
    made, gtfs = versions.map_layers(), full_timetable.feed()
    with zipfile.ZipFile(gtfs) as zf:
        routes = _read(zf, "routes.txt").to_pandas().astype(str)
        agency = _read(zf, "agency.txt", ["agency_id", "agency_name"]).to_pandas()
        routes = routes.merge(agency, on="agency_id", how="left")
        routes["mode"] = routes.apply(_classify, axis=1)
        routes = routes.dropna(subset=["mode"])

        trips = _read(zf, "trips.txt", ["route_id", "trip_id", "shape_id"]).to_pandas()
        trips = trips[trips.route_id.isin(routes.route_id)]

        shapes = _read(
            zf, "shapes.txt", ["shape_id", "shape_pt_lat", "shape_pt_lon", "shape_pt_sequence"]
        ).to_pandas()
        shapes = shapes[shapes.shape_id.isin(trips.shape_id.dropna().unique())]

        st = _read(zf, "stop_times.txt", ["trip_id", "stop_id"])
        st = st.filter(pc.is_in(st["trip_id"], value_set=pa.array(trips.trip_id.unique())))
        st = st.to_pandas().drop_duplicates()

        stops = _read(
            zf, "stops.txt", ["stop_id", "stop_name", "stop_lat", "stop_lon", "parent_station"]
        ).to_pandas()

    # ---- line geometries: union of all distinct shapes of a route
    shapes = shapes.astype({"shape_pt_lat": float, "shape_pt_lon": float, "shape_pt_sequence": int})
    shapes = shapes.sort_values(["shape_id", "shape_pt_sequence"])
    shape_geoms = shapes.groupby("shape_id").apply(
        lambda d: shapely.LineString(d[["shape_pt_lon", "shape_pt_lat"]].values), include_groups=False
    )
    route_shapes = trips.dropna(subset=["shape_id"]).drop_duplicates(["route_id", "shape_id"])
    route_shapes = route_shapes.assign(geometry=route_shapes.shape_id.map(shape_geoms)).dropna(subset=["geometry"])
    lines = gpd.GeoDataFrame(route_shapes, geometry="geometry", crs=CRS_WGS84).to_crs(CRS_GRID)
    shapes_by_route = lines
    lines = lines.dissolve("route_id")[["geometry"]]
    lines["geometry"] = lines.geometry.simplify(5).apply(shapely.line_merge)
    missing = set(routes.route_id) - set(lines.index)
    if missing:
        log.warning("No shapes for routes: %s", routes.set_index("route_id").loc[list(missing), "route_short_name"].tolist())
    lines = lines.join(
        routes.set_index("route_id")[["route_short_name", "route_long_name", "mode", "route_color", "route_text_color"]]
    ).reset_index()
    lines = lines.rename(columns={"route_short_name": "name", "route_long_name": "long_name"})
    lines["color"] = "#" + lines["route_color"].fillna("888888")
    lines["text_color"] = "#" + lines["route_text_color"].replace("nan", "FFFFFF").fillna("FFFFFF")
    lines["color"] = [linecolours.colour(n, c) for n, c in zip(lines["name"], lines["color"])]
    lines["text_color"] = [linecolours.text_colour(n, c) for n, c in zip(lines["name"], lines["text_color"])]
    lines = lines.drop(columns=["route_color", "route_text_color"]).to_crs(CRS_WGS84)

    # ---- stations: parent stop area of every stop served, with its lines
    stops["station_id"] = stops.parent_station.where(stops.parent_station.notna(), stops.stop_id)
    served = st.merge(trips[["trip_id", "route_id"]], on="trip_id").drop_duplicates(["stop_id", "route_id"])
    served = served.merge(stops[["stop_id", "station_id"]], on="stop_id")
    served = served.merge(routes[["route_id", "route_short_name", "mode"]], on="route_id")
    order = {m: i for i, m in enumerate(reversed(MODES))}  # metro first
    served["o"] = served["mode"].map(order)
    agg = (
        served.sort_values(["o", "route_short_name"])
        .groupby("station_id")
        .agg(
            lines=("route_short_name", lambda s: list(dict.fromkeys(s))),
            modes=("mode", lambda s: list(dict.fromkeys(s))),
        )
    )
    st_info = stops.set_index("stop_id").loc[agg.index, ["stop_name", "stop_lat", "stop_lon"]]
    stations = gpd.GeoDataFrame(
        agg.join(st_info).reset_index().rename(columns={"stop_name": "name"}),
        geometry=gpd.points_from_xy(st_info.stop_lon.astype(float), st_info.stop_lat.astype(float)),
        crs=CRS_WGS84,
    ).drop(columns=["stop_lat", "stop_lon"])
    stations["main_mode"] = stations["modes"].str[0]

    _put(lines, LINES, made)
    _put(stations, STATIONS, made)
    _save_shapes(shapes_by_route, routes, made)
    log.info("✓ %d lines, %d stations", len(lines), len(stations))
    return lines, stations


def _save_shapes(shapes: gpd.GeoDataFrame, routes: pd.DataFrame, made: dict[str, str]) -> None:
    """LINE_SHAPES: each route's distinct shapes (metric CRS in), whole: the map draws a line from its
    longest shapes (linework.corridor_offsets), not from the union of all of them, whose pieces switch
    between parallel tracks. Shapes within 10 m of a longer shape of the same route (short runs) are left out."""
    g = shapes[["route_id", "geometry"]].copy()
    g["geometry"] = g.geometry.simplify(5)
    g = g[g.geometry.length > 0].drop_duplicates("geometry")
    g = g.assign(length=g.geometry.length).sort_values(["route_id", "length"], ascending=[True, False])
    keep = []
    for _, grp in g.groupby("route_id", sort=False):
        kept: list = []
        for r in grp.itertuples():
            if not any(k.covers(r.geometry) for k in kept):
                kept.append(r.geometry.buffer(10))
                keep.append(r.Index)
    g = g.loc[keep].drop(columns="length").merge(
        routes[["route_id", "route_short_name", "mode", "route_color", "route_text_color"]], on="route_id")
    g = g.rename(columns={"route_short_name": "name"})
    g["color"] = "#" + g["route_color"].fillna("888888")
    g["text_color"] = "#" + g["route_text_color"].replace("nan", "FFFFFF").fillna("FFFFFF")
    g["color"] = [linecolours.colour(n, c) for n, c in zip(g["name"], g["color"])]
    g["text_color"] = [linecolours.text_colour(n, c) for n, c in zip(g["name"], g["text_color"])]
    g = gpd.GeoDataFrame(g.drop(columns=["route_color", "route_text_color"]), geometry="geometry", crs=shapes.crs)
    _put(g.to_crs(CRS_WGS84), LINE_SHAPES, made)
    log.info("✓ %d line shapes (of %d)", len(g), len(shapes))


def load_line_shapes() -> gpd.GeoDataFrame:
    return load_dated(LINE_SHAPES, build_transit)


def build_roads() -> gpd.GeoDataFrame:
    classes = ROAD_CLASSES + tuple(f"{c}_link" for c in ROAD_CLASSES[:2])
    where = "highway IN ({})".format(", ".join(f"'{c}'" for c in classes))
    roads = pyogrio.read_dataframe(
        SOURCES["osm"].path, layer="lines", columns=["highway", "name", "other_tags"], where=where
    )
    roads["ref"] = roads["other_tags"].str.extract(r'"ref"=>"([^"]*)"', expand=False)
    roads["class"] = roads["highway"].str.replace("_link", "", regex=False)
    roads = roads.to_crs(CRS_GRID)
    # Merge segments per (class, ref/name) to shrink feature count, then simplify.
    roads["key"] = roads["ref"].fillna(roads["name"]).fillna("")
    roads = roads.dissolve(["class", "key"], as_index=False)[["class", "key", "geometry"]]
    roads["geometry"] = roads.geometry.simplify(10).apply(shapely.line_merge)
    roads = roads.rename(columns={"key": "name"}).to_crs(CRS_WGS84)
    roads.to_parquet(ROADS)
    log.info("✓ %d road features", len(roads))
    return roads


def build_departements() -> gpd.GeoDataFrame:
    com = load_communes()
    dep = com.dissolve("departement", as_index=False)[["departement", "geometry"]]
    dep["nom"] = dep["departement"].map(DEPARTEMENT_NAMES)
    dep.to_parquet(DEPARTEMENTS)
    return dep


BUS_LINES = PROCESSED / "bus_lines.parquet"
BUS_LINK_M = 200  # a bus route connects to the rail lines of the stations this close to its stops
BUS_SAME_M = 25  # a route's shape this close to one already drawn is the same road (the other direction, a variant)
BUS_PIECE_M = 50  # shorter pieces of a shape off the drawn ones are left out


def _route_shapes(shapes: list) -> shapely.Geometry:
    """A bus route's shapes (metres) drawn once: the longest first, then of each other shape only the pieces
    away from those already drawn. Not a union (dissolve): that cuts the route at every crossing of its
    shapes, ~75 pieces a route, and the map's GeoJSON tiling (MapLibre's worker) pays per piece and point:
    2 GB devices ran out of memory (ticket #41)."""
    shapes = sorted(shapes, key=lambda g: -g.length)
    kept = [shapes[0]]
    for g in shapes[1:]:
        drawn = shapely.union_all(kept)
        rest = shapely.line_merge(g.difference(drawn.buffer(BUS_SAME_M)))
        for p in shapely.get_parts(rest):
            if p.geom_type != "LineString" or p.length < BUS_PIECE_M:
                continue
            xy = list(p.coords)  # a piece that leaves a drawn shape starts on it (no gap at the junction)
            for i in (0, -1):
                end = shapely.Point(xy[i])
                if end.distance(drawn) <= 1.5 * BUS_SAME_M:
                    on = shapely.ops.nearest_points(drawn, end)[0].coords[0]
                    xy = [on, *xy] if i == 0 else [*xy, on]
            kept.append(shapely.LineString(xy))
    return kept[0] if len(kept) == 1 else shapely.MultiLineString([list(k.coords) for k in kept])


def _circular_mean_hue(colors: list[str]) -> float | None:
    """Mean hue (0-1) of hex colours, on the colour wheel; None if none."""
    import colorsys

    import numpy as np

    hues = [colorsys.rgb_to_hsv(*(int(c.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4)))[0]
            for c in colors if len(c.lstrip("#")) == 6]
    if not hues:
        return None
    a = 2 * np.pi * np.array(hues)
    return float((np.arctan2(np.sin(a).mean(), np.cos(a).mean()) / (2 * np.pi)) % 1)


def build_bus_lines() -> gpd.GeoDataFrame:
    """Bus route geometries for the map, each coloured by the mean hue of the rail
    and tram lines it connects to (stations within BUS_LINK_M of its stops); grey
    when it connects to none."""
    import colorsys

    made, gtfs = versions.map_layers(), full_timetable.feed()
    with zipfile.ZipFile(gtfs) as zf:
        routes = _read(zf, "routes.txt").to_pandas().astype(str)
        routes = routes[routes.route_type == "3"]
        trips = _read(zf, "trips.txt", ["route_id", "trip_id", "shape_id"]).to_pandas()
        trips = trips[trips.route_id.isin(routes.route_id)]
        shapes = _read(zf, "shapes.txt", ["shape_id", "shape_pt_lat", "shape_pt_lon", "shape_pt_sequence"]).to_pandas()
        shapes = shapes[shapes.shape_id.isin(trips.shape_id.dropna().unique())]
        one_trip = trips.drop_duplicates(["route_id", "shape_id"])  # a trip per shape gives the stops
        st = _read(zf, "stop_times.txt", ["trip_id", "stop_id"])
        st = st.filter(pc.is_in(st["trip_id"], value_set=pa.array(one_trip.trip_id.unique()))).to_pandas()
        stops = _read(zf, "stops.txt", ["stop_id", "stop_lat", "stop_lon"]).to_pandas()
    shapes = shapes.astype({"shape_pt_lat": float, "shape_pt_lon": float, "shape_pt_sequence": int})
    shapes = shapes.sort_values(["shape_id", "shape_pt_sequence"])
    geoms = shapes.groupby("shape_id").apply(
        lambda d: shapely.LineString(d[["shape_pt_lon", "shape_pt_lat"]].values), include_groups=False)
    rs = one_trip.dropna(subset=["shape_id"]).assign(geometry=lambda d: d.shape_id.map(geoms)).dropna(subset=["geometry"])
    rs = gpd.GeoDataFrame(rs, geometry="geometry", crs=CRS_WGS84).to_crs(CRS_GRID)
    lines = gpd.GeoDataFrame(rs.groupby("route_id").geometry.apply(lambda g: _route_shapes(list(g))).rename("geometry"),
                             geometry="geometry", crs=CRS_GRID)
    lines["geometry"] = lines.geometry.simplify(15)
    # rail and tram lines at stations near the route's stops
    rail = load_lines()
    color_of = dict(zip(rail["name"] + "|" + rail["mode"], rail["color"]))
    stations = load_stations().to_crs(CRS_GRID)
    stations["colors"] = [[color_of.get(f"{n}|{m}") for n, m in zip(ls, ms) if f"{n}|{m}" in color_of]
                          for ls, ms in zip(stations["lines"], stations["modes"])]
    pts = st.merge(stops, on="stop_id").merge(one_trip[["trip_id", "route_id"]], on="trip_id")
    pts = gpd.GeoDataFrame(pts, geometry=gpd.points_from_xy(pts.stop_lon.astype(float), pts.stop_lat.astype(float)),
                           crs=CRS_WGS84).to_crs(CRS_GRID)
    near = gpd.sjoin_nearest(pts, stations[["colors", "geometry"]], max_distance=BUS_LINK_M, how="inner")
    linked = near.groupby("route_id").colors.apply(lambda c: sorted({x for cs in c for x in cs}))
    hue = linked.map(_circular_mean_hue)
    lines = lines.join(routes.set_index("route_id")[["route_short_name"]]).rename(columns={"route_short_name": "name"})
    lines["rail"] = linked.reindex(lines.index).apply(lambda c: len(c) if isinstance(c, list) else 0)
    lines["color"] = ["#" + "".join(f"{round(255 * v):02x}" for v in colorsys.hls_to_rgb(h, 0.55, 0.55))
                      if h is not None and not pd.isna(h) else "#a8a8a8" for h in hue.reindex(lines.index)]
    lines = lines.reset_index().to_crs(CRS_WGS84)
    _put(lines, BUS_LINES, made)
    log.info("✓ %d bus lines (%d connected to rail)", len(lines), int((lines.rail > 0).sum()))
    return lines


def build_all() -> None:
    build_departements()
    build_roads()
    build_transit()


def load(path, builder) -> gpd.GeoDataFrame:
    if not path.exists():
        builder()
    return gpd.read_parquet(path)


_READ: set[Path] = set()  # the layers of the timetable this process has read: it keeps them, whatever changes while it runs


def _put(g: gpd.GeoDataFrame, path: Path, made: dict[str, str]) -> None:
    """A layer of the timetable, and beside it what it was made from (``.source``), written last. Another process may be reading:
    it sees the one before or this one, whole."""
    part = path.with_suffix(f".{os.getpid()}.part")
    g.to_parquet(part)
    part.replace(path)
    path.with_suffix(".source").write_text(json.dumps(made, indent=1) + "\n")
    _READ.add(path)


def _of_today(path: Path) -> bool:
    """Whether a layer of the timetable is there and made from today's files and rules (versions.map_layers). One that is there
    stays without IDFM's file to compare it with, and while the live map goes on with earlier networks (bundle.keep_built)."""
    from . import network

    if not path.exists():
        return False
    if path in _READ or network.SERVED:
        return True
    now, source = versions.map_layers(), path.with_suffix(".source")
    return versions.MISSING in now.values() or (source.exists() and json.loads(source.read_text()) == now)


def load_dated(path: Path, builder) -> gpd.GeoDataFrame:
    """``load`` for a layer of the timetable: made again when the timetable changed (the maintainer, 2026-12-29: "make it so this is
    automatic")."""
    if not _of_today(path):
        builder()
    _READ.add(path)
    return gpd.read_parquet(path)


def load_lines():
    return load_dated(LINES, build_transit)


def load_stations():
    return load_dated(STATIONS, build_transit)


def refresh() -> None:
    """Every layer of the timetable, of today's."""
    load_lines(), load_stations(), load_line_shapes(), load_bus_lines()


# the map's line widths in px at zoom 8 and 13, per mode (map.html LINE_WIDTH; the GPE as the RER)
MAP_LINE_WIDTHS = {"rer": (2, 5), "transilien": (1.4, 3.6), "metro": (1, 3.6), "tram": (0.8, 2.6), "gpe": (2, 5)}
LINES_DRAWN = PROCESSED / "transit_lines_drawn.parquet"
STATIONS_DRAWN = PROCESSED / "transit_stations_drawn.parquet"


def build_drawn() -> None:
    """The lines as the map draws them (linework: pieces with side-by-side offsets in corridors)
    and the stations put on their lines; rebuilt when the lines are."""
    from . import linework

    shapes = load_line_shapes()[["name", "mode", "color", "text_color", "geometry"]].to_crs(CRS_GRID)
    stations = load_stations().to_crs(CRS_GRID)
    shapes = linework.trim_to_stations(shapes, stations, lambda r: list(r.lines))  # no line past its terminus
    drawn = linework.corridor_offsets(shapes, MAP_LINE_WIDTHS)
    drawn["geometry"] = drawn.geometry.simplify(2)
    drawn = drawn.to_crs(CRS_WGS84)
    drawn["geometry"] = drawn.geometry.set_precision(1e-5)  # as the page has them: the dots go on these
    drawn.to_parquet(LINES_DRAWN)
    stations_on(drawn.to_crs(CRS_GRID)).to_parquet(STATIONS_DRAWN)
    log.info("✓ %d line pieces drawn, stations on their lines", len(drawn))


def stations_on(drawn: gpd.GeoDataFrame, more: dict[str, list[str]] | None = None) -> gpd.GeoDataFrame:
    """The network's stations (WGS84) with their dots on the lines ``drawn`` (metric CRS): put on their lines, then on
    those as drawn (a line may be drawn on the trace of another on its track), with their shift in pixels
    (linework.station_dots). ``more``: lines that also stop at the stations of a name (a scenario's)."""
    from . import linework

    lines = load_lines()[["name", "geometry"]].to_crs(CRS_GRID)
    st = linework.snap_stations(load_stations().to_crs(CRS_GRID), lines, lambda r: list(r.lines))
    own = lambda r: [*r.lines, *(more or {}).get(r.name, [])]  # noqa: E731
    return linework.station_dots(st, drawn, own, MAP_LINE_WIDTHS).to_crs(CRS_WGS84)


def stations_geojson(stations: gpd.GeoDataFrame) -> dict:
    """The stations as the page reads them (load_stations_drawn, or stations_on): name, lines, modes, and their dot's
    shift in pixels, [right, down] at zoom 8 and 13 (20-map.js). Places to 0.1 m: at zoom 18 a line is 1 m wide."""
    st = stations.assign(
        lines=stations["lines"].apply(lambda v: " · ".join(v)), modes=stations["modes"].apply(lambda v: ",".join(v)),
        o8=stations["o8"].apply(list), o13=stations["o13"].apply(list),
        geometry=stations.geometry.set_precision(1e-6))
    return json.loads(st[["name", "lines", "modes", "main_mode", "o8", "o13", "geometry"]].to_json(drop_id=True))


def _fresh(path, source) -> bool:
    return path.exists() and source.exists() and path.stat().st_mtime >= source.stat().st_mtime


def load_lines_drawn():
    from . import linework

    load_lines(), load_stations()  # of today's, before their drawing is compared with them
    # rebuilt when the lines change, or the drawing code (linework.py)
    if not _fresh(LINES_DRAWN, LINES) or not _fresh(LINES_DRAWN, Path(linework.__file__)):
        build_drawn()
    return gpd.read_parquet(LINES_DRAWN)


def load_stations_drawn():
    load_lines_drawn()  # built together
    if not _fresh(STATIONS_DRAWN, STATIONS) or "o13" not in pq.read_schema(STATIONS_DRAWN).names:  # one from before the shifts
        build_drawn()
    return gpd.read_parquet(STATIONS_DRAWN)


def load_roads():
    return load(ROADS, build_roads)


def load_bus_lines():
    return load_dated(BUS_LINES, build_bus_lines)


def load_departements():
    return load(DEPARTEMENTS, build_departements)
