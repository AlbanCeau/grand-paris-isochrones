"""Grand Paris Express scenarios: phases, SGP inputs, merged feeds."""

import zipfile
from functools import cache

import pandas as pd
import pytest

from idf_transit import scenarios as sc
from idf_transit.config import SOURCES

BUILD_FEED = sc.build_feed  # the real one: conftest.py replaces it in the fast tests
needs_data = pytest.mark.needs("gtfs")
needs_feeds = pytest.mark.needs("gtfs", "feeds")  # the merged feeds are read, never built here


@cache
def gpe_stop_times(name: str) -> pd.DataFrame:
    """The GPE rows of a merged feed's stop_times.txt (read once per run: 3 M-row chunks)."""
    cols = ["trip_id", "stop_id", "stop_sequence", "departure_time"]
    with zipfile.ZipFile(sc.feed_path(name)) as z:
        return pd.concat(c[c.trip_id.str.startswith("GPE:")] for c in
                         pd.read_csv(z.open("stop_times.txt"), dtype=str, usecols=cols, chunksize=3_000_000))


def test_phases_follow_the_calendar():
    routes = {y: {(s.route, s.stations[0], s.stations[-1]) for s in sc.sections(y)} for y in (2027, 2029, 2031)}
    assert routes[2027] == {("15S", "GA23", "GA08"), ("18", "GA46", "GA52")}
    assert routes[2029] == routes[2027] | {("16", "GA33", "GA08"), ("17", "GA33", "GA37")}
    assert ("17", "GA33", "GA40") in routes[2031] and ("18", "GA46", "GA56") in routes[2031]
    assert "15R" in {r for r, _, _ in routes[2031]}  # L15 West and East run as one ring with the South
    for y in (2027, 2029, 2031):  # every section has one run time per segment
        for s in sc.sections(y):
            assert len(s.times) == len(s.stations) - 1


def test_dropped_stations_are_not_served():
    served = {c for s in sc.sections(2031) for c in s.stations}
    assert "GA54" not in served and "GA39" not in served  # Saint-Quentin Université, CDG T4


@pytest.mark.parametrize("text,seconds", [("4 min 30", 270), ("5 min", 300), ("3 min à 4 min", 210), ("- 15 secondes (quai à quai)\n- 1min30 par le niveau mezzanine ", 90),
                                          ("n.d.", None), ("-", None),
                                          ("Temps d'accès aux quais : 2 min 30 à 3 min", 150)])
def test_sgp_time_parsing(text, seconds):
    assert sc._seconds(text) == seconds


def test_connection_names():
    assert sc._connection_key("Métro 9") == (1, "9")
    assert sc._connection_key("RER C") == (2, "C")
    assert sc._connection_key("Tramway T4 (Projet)") == (0, "T4")
    assert sc._connection_key("Lignes GPE entre elles") is None
    assert sc._connection_key("Ligne 14 < > Ligne 15") is None and sc._connection_key("Ligne 11 < > Lignes 15-16") == (1, "11")
    assert sc._connection_key("Tram Express Nord (Projet)") == (0, "T11")  # today's names
    assert sc._names("L/U") == ["L", "U"] and sc._names("E / Transilien P") == ["E", "P"]


def test_a_published_change_without_its_line_is_told():
    sgp = pd.DataFrame([["GA1", "RER E (Projet)", 270.0], ["GA1", "Métro 7", 150.0], ["GA1", "Lignes GPE entre elles", 120.0], ["GA2", "RER B", 60.0],
                        ["GA1", "Navette", 60.0], ["GA1", "Métro 12", float("nan")]], columns=["code", "connection", "seconds"])
    near = pd.DataFrame([["GA1", "1", "7"]], columns=["code", "route_type", "route_short_name"])
    assert sc.left_out(sgp, near, {"GA1"}) == [("GA1", "RER E (Projet): E"), ("GA1", "Navette")]


def test_a_change_without_a_published_time_takes_the_rule_without_half_a_platform(monkeypatch):
    from idf_transit import depth, station_platforms
    from idf_transit.config import board_wait_s

    gen = {"line": [(2.35, 48.86), (2.35, 48.861)], "length": 100.0}
    monkeypatch.setattr(sc, "_platforms_feed", lambda: None)
    monkeypatch.setattr(station_platforms, "generated", lambda feed: {"P": gen})
    monkeypatch.setattr(depth, "gpe_depth", lambda station, route: (25.0, ""))
    row = pd.DataFrame([["P", 90.0, 2.351, 48.8605]], columns=["stop_id", "m", "lon", "lat"])
    ratio, speed = sc._idfm_rule()
    walk = round(ratio * station_platforms.nearest_m(2.351, 48.8605, gen["line"]) / speed)
    s = lambda d: sc._rule_change_s("X", "15S", next(row.itertuples()), d)  # noqa: E731
    assert s(5.0) == walk + depth.vertical_s(20) + board_wait_s()
    assert s(22.0) == s(28.0) == walk + depth.vertical_s(8) + board_wait_s()  # one flight up, one down at least


def test_headways_and_service_hours():
    deps = sc._departures("15", 0)
    assert deps[0] == sc.FIRST and deps[-1] <= sc.LAST
    peak = [b - a for a, b in zip(deps, deps[1:]) if 8 * 3600 <= a < 9 * 3600]
    assert set(peak) == {sc.HEADWAYS["15"]}


def test_published_times_are_marked_and_the_project_s_are_not():
    sgp = pd.DataFrame({"code": ["GA1", "GA1", "GA2"], "connection": "x", "seconds": [210.0, float("nan"), 60.0]})
    row = lambda a, b, s: dict(from_stop_id=a, to_stop_id=b, transfer_type="2", min_transfer_time=s)  # noqa: E731
    rows = [row("GPE:GA1:15S", "IDFM:1", "210"), row("IDFM:1", "GPE:GA1:15S", "210"), row("GPE:GA1:16", "GPE:GA1:17", "30"),
            row("GPE:GA2:15S", "GPE:GA2:16", "60"), row("GPE:GA1:15S", "IDFM:2", "60"),  # 60 s is another station's
            row("GPE:GA1:15S", "IDFM:3", "210") | {"in_station": "rule", "station_s": "210"},  # the rule's, by chance as long as a published one
            row("GPE:GA1:16", "IDFM:1", "210") | {"in_station": "", "station_s": ""}]  # out of a table with marked rows
    out = sc.published_marks(rows, sgp)
    assert [t.get("in_station", "") for t in out] == ["published", "published", "", "published", "", "rule", "published"]
    assert [t.get("station_s") for t in out] == ["210", "210", None, "60", None, "210", "210"]
    assert all("exit_id" not in t for t in out) and [t["min_transfer_time"] for t in out] == [t["min_transfer_time"] for t in rows]


def test_a_corrected_feed_without_marks_gives_a_scenario_without(tmp_path):
    for name, head in (("v9", "from_stop_id,to_stop_id,min_transfer_time"), ("v10", "from_stop_id,to_stop_id,min_transfer_time,in_station")):
        with zipfile.ZipFile(tmp_path / name, "w") as z:
            z.writestr("transfers.txt", head + "\n")
    assert not sc._marked_feed(tmp_path / "v9") and sc._marked_feed(tmp_path / "v10")


@needs_feeds
def test_merged_feed_is_consistent():
    st = sc.stations()
    assert sc._fit_speed(st)[1] > 20  # m/s: GPE commercial speeds plus dwell, not walking
    with zipfile.ZipFile(sc.feed_path("gpe2031")) as z, zipfile.ZipFile(SOURCES["gtfs"].path) as base:
        assert set(z.namelist()) == set(base.namelist())
        rd = lambda n: pd.read_csv(z.open(n), dtype=str)
        stops, trips, pw, tr = rd("stops.txt"), rd("trips.txt"), rd("pathways.txt"), rd("transfers.txt")
    times = gpe_stop_times("gpe2031")
    ids = set(stops.stop_id)
    gpe_trips = trips[trips.trip_id.str.startswith("GPE:")]
    assert set(times.trip_id) == set(gpe_trips.trip_id)
    assert set(times.stop_id) <= ids
    assert set(gpe_trips.direction_id) == {"0", "1"}
    assert set(tr.from_stop_id) | set(tr.to_stop_id) <= ids
    platforms = stops[stops.stop_id.str.startswith("GPE:") & (stops.location_type == "0")]
    entrances = set(stops.stop_id[stops.location_type == "2"])  # not by name: split platforms end in ":SP:<line>" (SP1)
    entered = set(pw[pw.from_stop_id.isin(entrances) & pw.to_stop_id.isin(set(platforms.stop_id))].to_stop_id)
    assert set(platforms.stop_id) == entered  # every GPE platform has its entrance
    # La Défense: the SGP hub time applies to RER A too
    lad = tr[tr.from_stop_id.str.startswith("GPE:GA28:") & ~tr.to_stop_id.str.startswith("GPE:")]
    assert len(lad) >= 3 and (lad.min_transfer_time == "150").all()


@needs_data
def test_run_times_match_the_sgp_file():
    """The run times in scenarios.py are those of intergares.csv (in the file's
    order), except where a dropped station's two segments are merged."""
    raw = (sc.RAW / "intergares.csv").read_bytes().decode("cp850").splitlines()
    rows = [r.split(";") for r in raw if r.split(";")[0].strip()[6:].isdigit()]  # "Ligne 15" etc., not the header
    by_line = {}
    for r in rows:
        by_line.setdefault(r[0].split()[1], []).append(int(r[3]))
    assert by_line["15"] == list(reversed(sc.L15S.times)) + list(sc.L15W.times)
    assert by_line["16"] == list(sc.L16[1])
    f17, f18 = by_line["17"], by_line["18"]
    assert list(sc.L17[1]) == f17[:6] + [f17[6] + f17[7] - sc.DWELL_S]  # CDG T4 dropped
    assert list(sc.L18[1]) == f18[:7] + [f18[7] + f18[8] - sc.DWELL_S, f18[9]]  # Saint-Quentin Université dropped


@needs_feeds
def test_extensions_keep_the_times_at_existing_stations():
    """L18 and L17 grow between phases: every trip time at a station of the
    shorter section is also a trip time at that station on the longer one."""
    def times(name):
        t = gpe_stop_times(name)
        t = t[t.trip_id.str.match(r"GPE:1[78]:")].copy()
        t["dir"] = t.trip_id.str.split(":").str[2]
        return t.groupby(["stop_id", "dir"]).departure_time.apply(set)
    short, long_ = times("gpe2029"), times("gpe2031")
    for key, deps in short.items():
        assert deps <= long_[key], key


def test_l15_ring_is_closed_and_complete():
    r = sc.L15R
    assert r.loop and r.stations[0] == r.stations[-1] == "GA23" and len(r.times) == len(r.stations) - 1
    served = set(r.stations)
    assert set(sc.L15W.stations) | set(sc.L15E.stations) | set(sc.L15S.stations[:14]) == served
    assert "GA09" not in served and "GA08" not in served  # Bry and Noisy-Champs: the South service only


@needs_feeds
def test_ring_trips_run_through_the_junctions():
    """One train from La Défense through Pont de Sèvres to Villejuif (the trip that
    needed a transfer with three sections), and through Pleyel and Champigny."""
    t = gpe_stop_times("gpe2031")
    t = t[t.trip_id.str.startswith("GPE:15R:")].copy()
    t["code"] = t.stop_id.str.split(":").str[1]
    seqs = t.sort_values(["trip_id", "stop_sequence"], key=lambda c: c.astype(int) if c.name == "stop_sequence" else c)
    ok = {"GA28-GA17": False, "GA32-GA64": False, "GA11-GA74": False}
    for _, g in seqs.groupby("trip_id"):
        codes = list(g.code)
        for pair in ok:
            a_, b_ = pair.split("-")
            if a_ in codes and b_ in codes[codes.index(a_):]:
                ok[pair] = True
    assert all(ok.values()), ok


def test_a_feed_is_built_again_when_what_it_is_made_from_changes(tmp_path, monkeypatch):
    """A changed table or file reaches the scenario and step-free feeds without a new version number, and the feed before stays."""
    from idf_transit import corrections, step_free, versions

    corrected, built, made = tmp_path / "corrected-gtfs.zip", [], {"corrections/entrances.csv": "1"}
    corrected.write_text("feed")
    monkeypatch.setattr(versions, "corrected", lambda: dict(made))
    monkeypatch.setattr(sc, "OUT", tmp_path)
    monkeypatch.setattr(corrections, "corrected_feed", lambda: corrected)

    def filter_feed(src, out):
        built.append(src)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("step-free")

    monkeypatch.setattr(step_free, "filter_feed", filter_feed)
    first = BUILD_FEED("current-stepfree")
    assert BUILD_FEED("current-stepfree") == first and built == [corrected]  # once
    made["corrections/entrances.csv"] = "2"
    versions._SEEN.clear()  # another process
    out = BUILD_FEED("current-stepfree")
    assert built == [corrected] * 2 and out != first and out.exists() and first.exists()
    assert versions.changes(*(versions.recorded(f)["made_from"] for f in (first, out))) == ["corrections/entrances.csv changed"]


def test_an_existing_platform_left_by_a_gpe_entrance_counts_half_of_it(monkeypatch):
    from idf_transit import station_platforms
    from idf_transit.corrections import half_platform_s

    gen = {"line": [(2.35, 48.86), (2.35, 48.861)], "length": 100.0}
    monkeypatch.setattr(sc, "_platforms_feed", lambda: None)
    monkeypatch.setattr(station_platforms, "generated", lambda feed: {"P": gen})
    near = pd.DataFrame([["X", "P", 90.0, 2.351, 48.8605], ["X", "C1", 90.0, 2.351, 48.8605]], columns=["code", "stop_id", "m", "lon", "lat"])
    t = {s: [int(x["traversal_time"]) for x in sc._entrance_link("X", s, near, pd.Series({"P": 5.0, "C1": 5.0}))] for s in ("P", "C1")}
    assert t["P"][1] - t["P"][0] == round(half_platform_s(gen, *sc._idfm_rule()))
    assert t["C1"][0] == t["C1"][1]  # no generated platform
