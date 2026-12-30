"""The RER E and line P stop at Villiers - Champigny - Bry in the 2031 network (new_stops module, NOTES.md 2026-12-30)."""

import zipfile

import numpy as np
import pandas as pd
import pytest

from idf_transit import new_stops as ns
from idf_transit import scenarios as sc
from idf_transit.rer_e import seconds

needs_feeds = pytest.mark.needs("gtfs", "feeds")


def test_the_networks_with_the_new_station():
    assert [(s.code, s.lines, s.extra_s) for s in ns.table()] == [("GA09", ("E", "P"), 100)]
    assert {n for n in ("current", *sc.SCENARIOS, *sc.STEP_FREE) if sc.stops_opened(n)} == {"gpe2031", "gpe2031-stepfree"}


def test_each_value_is_read_from_its_quote():
    t = pd.read_csv(ns.TABLE, dtype=str).set_index("fact")
    assert "fin 2030" in t.quote["opens"] and "1 mn 40 s" in t.quote["extra_s"]
    assert t.document.notna().all() and t.url.str.startswith("https://").all() and t.page.str.isdigit().all()


TRAIN = pd.DataFrame({"stop_id": ["A", "B", "C"], "a": [0, 300, 700], "d": [0, 340, 700]})


def test_from_paris_the_stations_after_the_stop_wait():
    got = ns.with_stop(TRAIN, [0.0, 3000.0, 6000.0], 4500.0, "NEW", 100, 40, inbound=False)
    # it would pass at 340 + 180 = 520: it slows down 30 s before, stops 40 s, 30 s more to start again
    assert got == [("A", 0, 0), ("B", 300, 340), ("NEW", 550, 590), ("C", 800, 800)]


def test_to_paris_the_stations_before_the_stop_leave_earlier():
    got = ns.with_stop(TRAIN, [0.0, 3000.0, 6000.0], 4500.0, "NEW", 100, 40, inbound=True)
    assert got == [("A", -100, -100), ("B", 200, 240), ("NEW", 450, 490), ("C", 700, 700)]


def test_a_place_along_a_bent_track():
    shape = np.array([[48.80, 2.50], [48.80, 2.51], [48.81, 2.51]])
    m, off = ns._along(shape, 48.805, 2.51)
    east = 0.01 * 111_195 * np.cos(np.radians(48.805))
    assert m == pytest.approx(east + 0.005 * 111_195, rel=1e-3) and off < 1


@pytest.mark.needs("gtfs", "osm")
def test_the_map_s_station_has_the_lines_that_open_there():
    """The dot at Villiers - Champigny - Bry carries the RER E and line P once they stop there, not before."""
    from idf_transit import scenarios as sc

    dot = lambda net: [f["properties"]["lines"] for f in sc._new_lines(net)["features"] if f["properties"]["name"] == sc.stations().loc["GA09", "name"]]  # noqa: E731
    assert dot("gpe2029") == ["15"] and dot("gpe2031") == ["15 · E · P"]


@needs_feeds
def test_the_trains_of_the_branch_stop_there():
    with zipfile.ZipFile(sc.feed_path("gpe2031")) as z:
        trips, transfers = (pd.read_csv(z.open(f"{n}.txt"), dtype=str) for n in ("trips", "transfers"))
        stops = pd.read_csv(z.open("stops.txt"), dtype=str).drop_duplicates("stop_id").set_index("stop_id")
        pathways = pd.read_csv(z.open("pathways.txt"), dtype=str)
        st = pd.concat(c[c.trip_id.str.startswith(ns.PREFIX)] for c in pd.read_csv(
            z.open("stop_times.txt"), dtype=str, usecols=["trip_id", "stop_id", "stop_sequence", "arrival_time", "departure_time"], chunksize=3_000_000))
    line = trips[trips.trip_id.str.startswith(ns.PREFIX)].set_index("trip_id").route_id
    assert not set(line.index.str.removeprefix(ns.PREFIX)) & set(trips.trip_id)  # each in place of its own
    assert line.value_counts()["IDFM:C01729"] > 200 and line.value_counts()["IDFM:C01730"] > 70
    st = st.assign(n=st.stop_sequence.astype(int), a=seconds(st.arrival_time), d=seconds(st.departure_time)).sort_values(["trip_id", "n"])
    sid = "NEW:GA09"
    assert set(st.trip_id[st.stop_id == sid]) == set(line.index)
    assert (st.d >= st.a).all() and (st.groupby("trip_id").a.shift(-1) - st.d).dropna().gt(0).all()  # none leaves before it arrives
    names = st.stop_id.map(stops.stop_name)
    beside = {x for d in (-1, 1) for x in names.groupby(st.trip_id).shift(d)[st.stop_id == sid].dropna()}
    assert {"Les Boullereaux Champigny", "Villiers-sur-Marne - Le Plessis-Trévise"} <= beside
    t = transfers[(transfers.from_stop_id == "GPE:GA09:15S") & (transfers.to_stop_id == sid)]
    assert t[["min_transfer_time", "in_station"]].to_numpy().tolist() == [["270", "published"]]
    ways = pathways[pathways.pathway_id.str.startswith(f"GPE:GA09:{sid}:")].set_index("from_stop_id").traversal_time.astype(int)
    assert 30 < ways["GPE:GA09:E"] < ways[sid] < 400  # the way out counts half the platform


@needs_feeds
def test_every_change_at_a_new_station_has_a_time():
    """No metro, train or tram platform within RULE_M of a GPE station is left to the walk through the streets."""
    codes = {c for s in sc.sections_for("gpe2031") for c in s.stations}
    near = sc._idfm_platforms(sc.stations().loc[sorted(codes)])
    with zipfile.ZipFile(sc.feed_path("gpe2031")) as z:
        t = pd.read_csv(z.open("transfers.txt"), dtype=str)
    t = t[t.from_stop_id.str.startswith("GPE:")]
    have = {(g.split(":")[1], s) for g, s in zip(t.from_stop_id, t.to_stop_id)}
    beside = near[(near.m <= sc.RULE_M) & near.route_type.isin(["0", "1", "2"])]
    assert set(zip(beside.code, beside.stop_id)) <= have
    ruled = t[t.in_station == "rule"]
    assert {sc.stations().loc[c, "name"] for c in ruled.from_stop_id.str.split(":").str[1]} == {
        "Aéroport Charles de Gaulle T2", "Aéroport d'Orly", "Bobigny Pablo Picasso", "Bondy", "Drancy - Bobigny", "Fort d'Aubervilliers",
        "Mairie d'Aubervilliers", "Nogent - Le Perreux", "Pont de Bondy", "Rosny Bois-Perrier", "Stade de France", "Val de Fontenay", "Versailles Chantiers"}
    assert (t.in_station == "published").sum() > 70  # these keep their mark beside the rule's
    assert ruled.min_transfer_time.astype(int).between(42, 400).all()  # 8 m of height and the boarding wait at least


@needs_feeds
def test_the_published_changes_left_out_are_known():
    """A published change whose line isn't found goes unmade: each is known, so that the next one is seen."""
    codes = {c for s in sc.sections_for("gpe2031") for c in s.stations}
    left = sc.left_out(sc.sgp_transfers(), sc._idfm_platforms(sc.stations().loc[sorted(codes)]), codes)
    assert {c + ", " + x for c, x in left} == {
        "GA09, RER E (Projet): E",  # in today's timetable: new_stops brings it in 2031
        "GA08, Ligne 11 < > Lignes 15-16: 11",  # not funded
        "GA33, RER D / Transilien H (Projet): H",  # no stop of line H at Stade de France - Saint-Denis planned by 2031
        "GA36, RER D (Projet): D", "GA37, RER D (Projet): D",  # the RER D's branch to the 17, dropped
        "GA26, Tramway T1 (Projet): T1",  # the T1 to Nanterre
        "GA56, Tram Express Sud (Projet): T12"}  # the T12 to Versailles
