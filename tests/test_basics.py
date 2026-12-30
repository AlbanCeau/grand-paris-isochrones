import datetime as dt
import zipfile

import numpy as np
import pandas as pd
import pyproj
import pytest

from idf_transit.census import cell_id, snap
from idf_transit.layers import _classify
from idf_transit.network import representative_weekday, trips_per_day
from idf_transit.webmap import E0, N0, SCALE, _fit_projection, _poly_terms


def test_cell_id_matches_insee_convention():
    # INSEE id: lower-left corner of the 200 m LAEA cell
    x, y = snap([4259123.0]), snap([2029599.9])
    assert cell_id(x, y)[0] == "CRS3035RES200mN2029400E4259000"


def test_projection_fit_is_submetre():
    bounds = (3_697_000, 2_805_400, 3_846_800, 2_937_200)
    p = _fit_projection(bounds)
    rng = np.random.default_rng(0)
    E = rng.uniform(bounds[0], bounds[2], 500)
    N = rng.uniform(bounds[1], bounds[3], 500)
    lon, lat = pyproj.Transformer.from_crs(3035, 4326, always_xy=True).transform(E, N)
    A = _poly_terms((E - E0) / SCALE, (N - N0) / SCALE)
    err_m = np.hypot((A @ p["lon"] - lon) * 73_000, (A @ p["lat"] - lat) * 111_000)
    assert err_m.max() < 1.0


def test_route_classification():
    row = lambda rt, ag, name: pd.Series({"route_type": rt, "agency_name": ag, "route_short_name": name})  # noqa: E731
    assert _classify(row("1", "RATP", "14")) == "metro"
    assert _classify(row("0", "RATP", "ORLYVAL")) == "metro"
    assert _classify(row("2", "RER", "B")) == "rer"
    assert _classify(row("2", "Transilien", "J")) == "transilien"
    assert _classify(row("2", "TER", "TER")) is None
    assert _classify(row("0", "RATP", "T3a")) == "tram"
    assert _classify(row("3", "RATP", "38")) is None


def test_representative_weekday_skips_holiday(tmp_path):
    gtfs = tmp_path / "gtfs.zip"
    with zipfile.ZipFile(gtfs, "w") as z:
        z.writestr(
            "calendar.txt",
            "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n"
            "WK,1,1,1,1,1,0,0,20261201,20261231\n",
        )
        # Tuesday 22 Dec: holiday timetable removes the weekday service
        z.writestr("calendar_dates.txt", "service_id,date,exception_type\nWK,20261222,2\n")
        z.writestr("trips.txt", "route_id,service_id,trip_id\n" + "".join(f"R,WK,t{i}\n" for i in range(10)))
    tpd = trips_per_day(gtfs)
    assert tpd[pd.Timestamp("2026-12-22")] == 0
    assert tpd[pd.Timestamp("2026-12-08")] == 10
    day = representative_weekday(gtfs)
    assert day.weekday() == 1 and day != dt.date(2026, 12, 22)


def test_isochrone_bands_partition_and_counts():
    import geopandas as gpd
    from shapely.geometry import box

    from idf_transit.isochrones import isochrone_polygons

    # 20 x 20 grid of 200 m cells, travel time = distance from the centre
    cells, tts = [], []
    for i in range(20):
        for j in range(20):
            cells.append(box(j * 200, i * 200, (j + 1) * 200, (i + 1) * 200))
            tts.append(abs(i - 9.5) * 3 + abs(j - 9.5) * 3)
    grid = gpd.GeoDataFrame({"travel_time": tts, "pop": 1.0, "jobs": 2.0}, geometry=cells, crs=3035)
    iso = isochrone_polygons(grid, [10, 20, 30])
    assert list(iso["pop_cum"]) == [sum(t <= m for t in tts) for m in (10, 20, 30)]
    assert (iso["jobs_cum"] == 2 * iso["pop_cum"]).all()
    assert iso.is_valid.all()
    g = list(iso.geometry)
    for a in range(len(g)):
        for b in range(a + 1, len(g)):
            assert g[a].intersection(g[b]).area < 1.0  # bands don't overlap
    # nested version covers the bands
    nested = isochrone_polygons(grid, [10, 20, 30], bands=False)
    assert abs(nested.geometry.iloc[-1].area - sum(x.area for x in g)) < 1.0


@pytest.mark.needs("grid")
def test_grid_index_matches_the_inline_formula():
    from idf_transit.census import grid_index, load_grid

    b = load_grid().geometry.bounds
    gi = grid_index()
    assert (gi.ix == ((b.minx - b.minx.min()) // 200).astype(int).to_numpy()).all()
    assert (gi.iy == ((b.miny - b.miny.min()) // 200).astype(int).to_numpy()).all()
    assert (gi.x0, gi.y0) == (b.minx.min(), b.miny.min())
    assert len(set(zip(gi.ix.tolist(), gi.iy.tolist()))) == len(gi.ix)  # one cell per lattice square


def test_banded_ratio_and_spearman():
    import numpy as np

    from idf_transit.venues import banded_ratio, spearman

    size = np.repeat(np.arange(10.0), 20)
    inside = np.tile([True, False], 100)
    value = np.where(inside, 2.0, 1.0) * (1 + size)  # twice as much inside, at every size
    raw, banded, vin, vout = banded_ratio(value, inside, size)
    assert np.isclose(raw, 2.0) and np.isclose(banded, 2.0) and np.isclose(vin / vout, 2.0)
    assert spearman([1, 2, 3, 4], [10, 20, 30, 45]) == 1.0
    assert spearman([1, 2, 3, 4], [4, 3, 2, 1]) == -1.0


@pytest.mark.needs("grid")
def test_cell_of_maps_centres_to_their_cell():
    from idf_transit.census import load_grid
    from idf_transit.venues import cell_of

    g = load_grid()
    pick = np.array([0, 1234, 99_999, len(g) - 1])
    c = g.geometry.centroid.iloc[pick]
    x, y = np.r_[c.x.to_numpy(), 0.0], np.r_[c.y.to_numpy(), 0.0]  # and a point far outside
    assert cell_of(g, x, y).tolist() == [*pick.tolist(), -1]
    with pytest.raises(ValueError):
        cell_of(g.iloc[:10], x, y)


def test_reach_curve_sums():
    import geopandas as gpd
    from shapely.geometry import box

    from idf_transit.polygons import reach_curve

    tts = [3.0, 7.0, 7.0, 12.0, np.nan]
    grid = gpd.GeoDataFrame({"travel_time": tts, "pop": [1.0, 2.0, 4.0, 8.0, 16.0], "jobs": 1.0},
                            geometry=[box(i, 0, i + 1, 1) for i in range(5)], crs=3035)
    rc = reach_curve(grid, step=5)
    assert rc.minutes.tolist() == [5, 10, 15] and rc["pop"].tolist() == [1, 7, 15] and rc.jobs.tolist() == [1, 3, 4]
