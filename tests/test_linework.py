"""linework.corridor_offsets: lines side by side in the order they run, each line drawn once. station_dots: the stations' dots
on the lines that stop there, as drawn."""

import importlib.util
import json
import math
from pathlib import Path

import geopandas as gpd
import pytest
import shapely

from idf_transit import layers, linework

W = {"rer": (2, 5), "metro": (1, 3.6)}


def _lines(rows):
    return gpd.GeoDataFrame([{"name": n, "mode": m} for n, m, _ in rows],
                            geometry=[g for _, _, g in rows], crs=3035)


def _offset_at(drawn, name, x):
    """o13 of the line's piece over x (metres along the test lines)."""
    p = drawn[drawn["name"] == name]
    hit = p[p.geometry.intersects(shapely.LineString([(x, -500), (x, 500)]))]
    return float(hit["o13"].iloc[0])


def test_parallel_lines_keep_their_side():
    """B runs 40 m north of A (beyond a single track): side by side, B north of A, whatever the order of
    their names or the direction B is drawn in. line-offset > 0 is right of the drawing direction."""
    a = shapely.LineString([(0, 0), (2000, 0)])
    for b in (shapely.LineString([(0, 40), (2000, 40)]), shapely.LineString([(2000, 40), (0, 40)])):
        d = linework.corridor_offsets(_lines([("B", "rer", a), ("A", "rer", b)]), W)  # names swapped on purpose
        o_south, o_north = _offset_at(d, "B", 1000), _offset_at(d, "A", 1000)
        assert o_south > 0  # drawn eastwards: right is south
        north_is_reversed = b.coords[0][0] > b.coords[-1][0]
        assert (o_north > 0) if north_is_reversed else (o_north < 0)  # drawn westwards: right is north


def test_far_lines_are_not_offset():
    a = shapely.LineString([(0, 0), (2000, 0)])
    b = shapely.LineString([(0, 300), (2000, 300)])
    d = linework.corridor_offsets(_lines([("A", "rer", a), ("B", "rer", b)]), W)
    assert (d["o13"] == 0).all()


def test_a_lines_parallel_tracks_are_drawn_once():
    """A line given as two shapes 20 m apart (each direction's track): one stroke, and no offset against itself."""
    t1 = shapely.LineString([(0, 0), (3000, 0)])
    t2 = shapely.LineString([(3000, 20), (0, 20)])
    d = linework.corridor_offsets(_lines([("A", "rer", t1), ("A", "rer", t2)]), W)
    assert abs(d.geometry.length.sum() - 3000) < 100
    assert (d["o13"] == 0).all()


def test_a_lines_tracks_parting_before_its_terminus_are_drawn_once():
    """Each direction's track as a shape, together for 3 km, then 200 m apart for the last km to the terminus
    (RER C into Massy - Palaiseau, either side of RER B): one stroke, not two lines around the gap."""
    out = shapely.LineString([(0, 0), (3000, 0), (4000, -100)])
    back = shapely.LineString([(4000, 100), (3000, 20), (0, 20)])
    d = linework.corridor_offsets(_lines([("A", "rer", out), ("A", "rer", back)]), W)
    assert d.geometry.length.sum() < 4000 + 300
    drawn = shapely.union_all(d.geometry.values)
    assert drawn.buffer(5).covers(shapely.Point(4000, -100))  # the first part's own end stays


def test_a_branch_to_its_own_terminus_stays():
    """A branch's last 1 km, 600 m from the trunk (beyond STRAY_M): drawn."""
    trunk = shapely.LineString([(0, 0), (5000, 0)])
    branch = shapely.LineString([(0, 20), (3000, 20), (4000, 600)])
    d = linework.corridor_offsets(_lines([("A", "rer", trunk), ("A", "rer", branch)]), W)
    drawn = shapely.union_all(d.geometry.values)
    assert drawn.buffer(5).covers(shapely.Point(4000, 600))


def test_a_stretch_only_one_shape_covers_stays():
    """A branch leaving the trunk: its own stretch is drawn, with a short join to the trunk."""
    trunk = shapely.LineString([(0, 0), (3000, 0)])
    branch = shapely.LineString([(0, 10), (1500, 10), (1500, 1500)])
    d = linework.corridor_offsets(_lines([("A", "rer", trunk), ("A", "rer", branch)]), W)
    drawn = shapely.union_all(d.geometry.values)
    assert drawn.buffer(1).covers(shapely.LineString([(1500, 100), (1500, 1500)]))
    assert d.geometry.length.sum() < 3000 + 1500 + 200  # the branch's 1.5 km along the trunk: dropped


def test_offsets_change_gradually():
    """B joins A for 1 km in the middle of A's 3 km: A's offset slides to its side and back, with no step
    between consecutive pieces larger than a fraction of a pixel, and the line stays whole."""
    a = shapely.LineString([(0, 0), (3000, 0)])
    b = shapely.LineString([(1000, 40), (2000, 40)])
    d = linework.corridor_offsets(_lines([("A", "rer", a), ("B", "rer", b)]), W)
    pa = d[d["name"] == "A"].copy()
    pa["x0"] = [g.coords[0][0] for g in pa.geometry]
    pa = pa.sort_values("x0")
    assert abs(pa.geometry.length.sum() - 3000) < 1
    o = pa["o13"].to_numpy()
    assert o[0] == 0 and abs(o.max() - o.min()) > 2  # offset in the middle
    assert max(abs(x - y) for x, y in zip(o[1:], o[:-1])) <= 0.8


def test_lines_on_one_track_share_a_trace():
    """B (ranked after A) runs on A's track, its trace wandering 8 m either side of A's: in the middle of
    the shared stretch B is drawn on A's trace (its offsets alone put it beside A, at every zoom)."""
    a = shapely.LineString([(0, 0), (4000, 0)])
    b = shapely.LineString([(x, 8 if (x // 500) % 2 else -8) for x in range(0, 4001, 250)])
    d = linework.corridor_offsets(_lines([("A", "rer", a), ("B", "transilien", b)]), {**W, "transilien": (1.4, 3.6)})
    mid = d[(d["name"] == "B") & d.geometry.intersects(shapely.box(1000, -50, 3000, 50))]
    assert len(mid) and max(abs(y) for g in mid.geometry for _, y in g.coords) < 0.5
    assert abs(_offset_at(d, "A", 2000)) > 1 and abs(_offset_at(d, "B", 2000)) > 1  # still side by side


def test_lines_on_one_track_keep_their_sides_through_north():
    """A and B on one track turning from north-north-east to north-north-west (the east-or-north canonical
    direction flips where they run due north): A stays on the same side of B all along (RER E and line P
    swapped sides at Rosny-sous-Bois), whichever way B is drawn."""
    a = shapely.LineString([(0, 0), (300, 3000), (0, 6000)])
    for b in (shapely.LineString([(3, 0), (303, 3000), (3, 6000)]), shapely.LineString([(3, 6000), (303, 3000), (3, 0)])):
        d = linework.corridor_offsets(_lines([("A", "rer", a), ("B", "rer", b)]), W)

        def east(name, y):  # the line's offset eastwards, px at zoom 13 (right of a northward drawing is east)
            p = d[(d["name"] == name) & d.geometry.intersects(shapely.LineString([(-500, y), (800, y)]))].iloc[0]
            (_, y0), (_, y1) = p.geometry.coords[0], p.geometry.coords[-1]
            return p["o13"] if y1 > y0 else -p["o13"]

        sides = [east("A", y) - east("B", y) for y in (1000, 2500, 3500, 5000)]
        assert all(abs(v) > 1 for v in sides) and len({v > 0 for v in sides}) == 1, sides


def _swaps(d, a, b, xs, zoom):
    """How many times b changes side of a over xs, as drawn at a zoom: each line's trace plus its offset (test lines
    run roughly eastwards, whichever way they are drawn)."""
    m_per_px = 40075016.7 * math.cos(math.radians(48.86)) / (512 * 2**zoom)

    def north(name, x):
        up = shapely.LineString([(x, -2000), (x, 2000)])
        p = d[(d["name"] == name) & d.geometry.intersects(up)].iloc[0]
        f = min(max((zoom - 8) / 5, 0), 1)
        o = (p["o8"] + f * (p["o13"] - p["o8"])) * m_per_px
        (x0, _), (x1, _) = p.geometry.coords[0], p.geometry.coords[-1]
        return p.geometry.intersection(up).centroid.y - (o if x1 > x0 else -o)  # right of an eastward drawing is south

    gaps = [north(b, x) - north(a, x) for x in xs]
    sides = [g > 0 for g in gaps if abs(g) > 0.5 * m_per_px]  # not where they pass each other
    assert len(sides) > len(gaps) / 2
    return sum(p != q for p, q in zip(sides, sides[1:]))


@pytest.mark.parametrize("side", [1, -1])
@pytest.mark.parametrize("back", [False, True])
def test_lines_on_weaving_tracks_cross_only_as_their_ends_need(side, back):
    """RER B and D between Gare du Nord and La Plaine: 14 m apart, then 8 m, one's track crossing the other's and back.
    They swap sides as often as where they come from and go to requires: not at all if B leaves on the side it came
    from, once if on the other, at every zoom (decided piece by piece, they swapped up to three times)."""
    a = shapely.LineString([(0, 0), (10000, 0)])
    weave = [(1000, 300), (1500, 14), (4000, 14), (4500, 8), (6000, 8), (6300, -20), (6900, -20), (7200, 14), (8000, 14)]
    for end, needed in ((300, 0), (-300, 1)):
        b = shapely.LineString([(x, side * y) for x, y in weave + [(8500, end)]])
        d = linework.corridor_offsets(_lines([("D", "rer", a), ("B", "rer", b.reverse() if back else b)]), W)
        for zoom in (10, 11.6, 13, 14.5):
            assert _swaps(d, "D", "B", range(1100, 8450, 50), zoom) == needed, (zoom, end)


def test_a_line_crossing_another_as_it_joins_it_goes_straight_to_its_side():
    """Line 15 joining RER E at Villiers-sur-Marne from the south, to run north of it: not first beside it on the south
    for the few hundred metres before it crosses, then on the north (its offset swung from one side to the other)."""
    a = shapely.LineString([(0, 0), (6000, 0)])
    b = shapely.LineString([(650, -600), (1150, -60), (1400, -40), (1600, 40), (5000, 40), (5500, 600)])
    d = linework.corridor_offsets(_lines([("A", "rer", a), ("B", "rer", b)]), W)
    assert _offset_at(d, "B", 3000) < -1  # north: left of an eastward drawing
    assert d.loc[d["name"] == "B", "o13"].max() <= 0  # never pushed south


def test_lines_end_at_their_terminus():
    """A shape running 300 m past its last station is cut there; one whose last station lies 1.5 km short of
    its end (beyond TRIM_MAX_M) is left whole."""
    shape = shapely.LineString([(0, 0), (3000, 0)])
    st = gpd.GeoDataFrame({"lines": [["A"], ["A"], ["B"], ["B"]]},
                          geometry=[shapely.Point(0, 20), shapely.Point(2700, -30), shapely.Point(0, 0),
                                    shapely.Point(1500, 0)], crs=3035)
    shapes = _lines([("A", "rer", shape), ("B", "rer", shape)])
    t = linework.trim_to_stations(shapes, st, lambda r: list(r.lines))
    assert abs(t.geometry.iloc[0].length - 2700) < 1
    assert abs(t.geometry.iloc[1].length - 3000) < 1


def _check():  # scripts/station_dots.py: how far the dots are from the lines, in pixels, as the page draws them
    spec = importlib.util.spec_from_file_location("station_dots", Path(__file__).parents[1] / "scripts" / "station_dots.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _in_paris(g):  # the test lines at a real place: the metric CRS's north is 6 degrees off the map's there
    return shapely.affinity.translate(g, 3_760_000, 2_890_000)


def _dot(lines, at, own):
    """A station of the lines ``own`` at a point beside ``lines``: zoom -> each line's distance to its dot, in px, as
    (to its middle, to its edge)."""
    drawn = linework.corridor_offsets(_lines([(n, m, _in_paris(g)) for n, m, g in lines]), layers.MAP_LINE_WIDTHS)
    st = gpd.GeoDataFrame({"lines": [own]}, geometry=[_in_paris(shapely.Point(at))], crs=3035)
    st = linework.station_dots(st, drawn, lambda r: r.lines, layers.MAP_LINE_WIDTHS)
    page = [json.loads(g.to_crs(4326).to_json())["features"] for g in (drawn, st)]
    d = _check().Drawn(page[0])
    return {z: d.around(page[1][0], z) for z in (8, 9.5, 11.6, 13, 16, 18)}


@pytest.mark.parametrize("back", [False, True])
@pytest.mark.parametrize("end", [(3000, 0), (2000, 2500), (0, 3000), (-2500, -1500)])
def test_a_dot_is_on_its_own_line_at_every_zoom(end, back):
    """Les Sablons: only metro 1 stops there, RER A runs on the same trace. The dot was between the two, on A's side."""
    a = shapely.LineString([(0, 0), end])
    b = a.reverse() if back else a
    middle = (end[0] / 2 + 15, end[1] / 2 + 10)  # beside the track
    for own, other in (("1", "A"), ("A", "1")):
        for zoom, px in _dot([("A", "rer", a), ("1", "metro", b)], middle, [own]).items():
            assert px[own][0] < 0.1 and px[other][0] > 2, (zoom, own, px)


def test_a_dot_is_in_the_middle_of_its_lines():
    """Two lines side by side that both stop: as far from the outer edge of one as of the other. A third beside them, that
    doesn't stop, doesn't pull it."""
    t = shapely.LineString([(0, 0), (3000, 0)])
    for more in ([], [("9", "metro", t)]):
        for zoom, px in _dot([("A", "rer", t), ("H", "transilien", t), *more], (1500, 5), ["A", "H"]).items():
            a, h = (px[n][0] + _check().at_zoom(*layers.MAP_LINE_WIDTHS[m], zoom) / 2 for n, m in (("A", "rer"), ("H", "transilien")))
            assert abs(a - h) < 0.1 and max(px["A"][1], px["H"][1]) < 1.3, (zoom, px)


def test_a_dot_is_not_on_a_line_running_between_its_own():
    """Of three lines side by side, the outer two stop: on the first of them, not in the middle, on the third."""
    t = shapely.LineString([(0, 0), (3000, 0)])
    for zoom, px in _dot([("A", "rer", t), ("B", "rer", t), ("C", "rer", t)], (1500, 0), ["A", "C"]).items():
        assert px["A"][0] < 0.1 and px["B"][0] > 2.5, (zoom, px)


def test_a_dot_of_a_line_alone_is_not_shifted():
    drawn = linework.corridor_offsets(_lines([("A", "rer", shapely.LineString([(0, 0), (3000, 0)]))]), W)
    st = gpd.GeoDataFrame({"lines": [["A"], ["A"], ["Z"]]}, crs=3035,
                          geometry=[shapely.Point(1000, 40), shapely.Point(1000, 900), shapely.Point(5, 5)])
    d = linework.station_dots(st, drawn, lambda r: r.lines, W)
    assert d["o8"].tolist() == d["o13"].tolist() == [[0, 0]] * 3
    assert d.geometry.iloc[0].distance(shapely.Point(1000, 0)) < 0.01
    assert d.geometry.iloc[1:].tolist() == st.geometry.iloc[1:].tolist()  # too far from its line, and without one


@pytest.mark.needs("grid", "gtfs")
def test_the_maps_dots_are_on_lines_that_stop_there():
    """The whole network, today's and 2031's, as the page draws them. Nearer to a line that doesn't stop there than to one
    that does, before the dots followed their lines: 12 to 16 of 955 by zoom, 15 to 29 of 1,014. The few left are in
    the middle of two of their lines, where a third crosses them."""
    from idf_transit import webmap

    m, page = _check(), webmap.build_payload(live=True)
    for sc in ("current", "gpe2031"):
        lines, stations, more = m.page_data(sc, page)
        assert len(stations) > 900
        for zoom, r in m.measure(lines, stations, more=more).items():
            assert len(r["nearer"]) <= 3, (sc, zoom, r["nearer"])
            assert all(" · " in own and px < 3 for _, own, px, _ in r["nearer"]), (sc, zoom, r["nearer"])
            assert not [x for x in r["off"] if x[2] > 1.5], (sc, zoom, r["off"])  # px from the edge of its nearest line
