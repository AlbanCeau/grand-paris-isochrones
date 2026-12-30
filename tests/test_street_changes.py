"""Changes between stations through the streets (the maintainer's rule, NOTES.md 2026-12-22, feed v9)."""

import zipfile

import pandas as pd
import pytest

from idf_transit import street_changes as sc
from idf_transit.config import PROCESSED, WALK_SPEED_M_S


def _feed():
    # station 1: stop A (area P) and stop A2 (area P2) joined by entrance E1. Station 2: stop B with entrances F1, F2.
    # A bus stop X, no pathways.
    stops = pd.DataFrame({
        "stop_id": ["A", "A2", "E1", "E3", "B", "F1", "F2", "X"],
        "stop_lat": ["48.850", "48.8502", "48.8505", "48.849", "48.855", "48.8545", "48.856", "48.852"],
        "stop_lon": ["2.34"] * 8,
        "location_type": ["0", "0", "2", "2", "0", "2", "2", "0"],
        "parent_station": ["P", "P2", "", "", "Q", "", "", "R"]})
    pathways = pd.DataFrame({
        "pathway_id": ["1", "2", "3", "4", "5"], "from_stop_id": ["E1", "E1", "E3", "F1", "F2"],
        "to_stop_id": ["A", "A2", "A", "B", "B"], "is_bidirectional": ["1"] * 5,
        "traversal_time": ["30", "40", "90", "50", "20"]})
    transfers = pd.DataFrame({"from_stop_id": ["A", "A", "B", "X"], "to_stop_id": ["A2", "B", "X", "A"],
                              "transfer_type": ["2"] * 4, "min_transfer_time": ["100", "600", "300", "300"]})
    return stops, pathways, transfers


class FakeWalker:
    """Walks: 1 m per 0.0001 degree of latitude x 1000 (a straight street), mm."""

    def walks(self, o_lat, o_lon, p_lat, p_lon, want):
        return {(o, p): int(abs(o_lat[o] - p_lat[p]) * 1e7) for o, ps in want.items() for p in ps}


def test_stations_join_stop_areas_by_a_shared_entrance():
    s = sc.stations(*_feed()[:2])
    assert s["A"] == s["A2"] and s["A"] != s["B"] and s["X"] not in (s["A"], s["B"])


def test_changes_between_stations_go_out_and_back_in():
    stops, pathways, transfers = _feed()
    t, d = sc.street_transfers(stops, pathways, transfers, FakeWalker(), board_wait=10)
    got = dict(zip(zip(t.from_stop_id, t.to_stop_id), t.min_transfer_time))
    assert got[("A", "A2")] == "100"  # inside one station: unchanged
    # A -> B: exits E1 (30 s) or E3 (90 s), entrances F1 (50 s) or F2 (20 s): the best total
    best = min(tx + abs(ly - lx) * 1e4 / WALK_SPEED_M_S + ty + 10
               for lx, tx in ((48.8505, 30), (48.849, 90)) for ly, ty in ((48.8545, 50), (48.856, 20)))
    assert int(got[("A", "B")]) == round(best)
    # a bus stop is its own exit and entrance
    assert int(got[("B", "X")]) == round(20 + abs(48.856 - 48.852) * 1e4 / WALK_SPEED_M_S + 10) or \
        int(got[("B", "X")]) == round(50 + abs(48.8545 - 48.852) * 1e4 / WALK_SPEED_M_S + 10)
    assert len(d) == 3 and d.street_s.notna().all()


def test_the_streets_only_shorten_a_change():
    stops, pathways, transfers = _feed()
    free, _ = sc.street_transfers(stops, pathways, transfers, FakeWalker(), board_wait=10)
    walked = dict(zip(zip(free.from_stop_id, free.to_stop_id), free.min_transfer_time.astype(int)))
    cap = {("A", "B"): walked[("A", "B")] - 30, ("B", "X"): walked[("B", "X")] + 30}
    t, d = sc.street_transfers(stops, pathways, transfers, FakeWalker(), board_wait=10, cap=cap)
    got = dict(zip(zip(t.from_stop_id, t.to_stop_id), t.min_transfer_time.astype(int)))
    assert got[("A", "B")] == cap[("A", "B")]  # held by the cap
    assert got[("B", "X")] == walked[("B", "X")]  # under it: the streets
    assert got[("A", "A2")] == 100


def _inside(own_a_a2="100", own_a2_a="60", walker=None, half=None):
    """The feed above with, in A's station, a bus stop Y and a second platform A3 of A's line: every kind of change."""
    stops, pathways, _ = _feed()
    more = pd.DataFrame({"stop_id": ["Y", "A3"], "stop_lat": ["48.8503", "48.8501"], "stop_lon": ["2.34"] * 2,
                         "location_type": ["0"] * 2, "parent_station": ["P"] * 2})
    stops = pd.concat([stops, more], ignore_index=True)
    t = pd.DataFrame([("A", "A2", own_a_a2), ("A2", "A", own_a2_a), ("A", "B", "600"), ("A", "Y", "900"), ("Y", "A2", "900"),
                      ("A", "A3", "900"), ("X", "A", "900")], columns=["from_stop_id", "to_stop_id", "min_transfer_time"])
    t = t.assign(transfer_type="2")
    lines = {"A": frozenset({"1"}), "A3": frozenset({"1"}), "A2": frozenset({"2"}), "B": frozenset({"3"})}  # X and Y: buses
    new = sc.in_station_transfers(stops, pathways, t, lines, {("A2", "A"): "declared"}, half or {}, walker or FakeWalker(), board_wait=10)
    return t, new.set_index(["from_stop_id", "to_stop_id"])


def test_a_change_inside_a_station_takes_the_shorter_of_the_rule_and_out_and_back_in():
    t, new = _inside()
    out = new.loc[("A", "A2")]  # out by E1 (30 s) and in again by it (40 s), plus the wait: 80 s, under the rule's 100
    assert (out.min_transfer_time, out.in_station, out.station_s, out.exit_id, out.entrance_id) == ("80", "rule", "100", "E1", "E1")
    own = new.loc[("A2", "A")]  # 80 s the other way too, over the station's own 60
    assert (own.min_transfer_time, own.in_station, own.station_s, own.exit_id, own.entrance_id) == ("60", "declared", "60", "", "")


def test_the_way_out_counts_half_the_arriving_platform():
    _, new = _inside(half={"A": 12.4, "A2": 500.0})  # the platform one gets off at, not the one one goes to
    assert new.loc[("A", "A2"), "min_transfer_time"] == "92"  # 80 s and the 12.4
    _, new = _inside(half={"A": 20.0})
    assert new.loc[("A", "A2"), ["min_transfer_time", "exit_id"]].tolist() == ["100", ""]  # not shorter any more: the rule


def test_the_half_platform_is_the_change_rule_s():
    from idf_transit import corrections as c
    from idf_transit.depth import station_rule

    a, b = ({"line": [(2.35, 48.85), (2.35, 48.852)], "length": m} for m in (224.0, 0.0))
    rule = station_rule()
    assert c.rule_transfer_s(a, b, 0, 0, *rule) - c.rule_transfer_s(b, b, 0, 0, *rule) == round(c.half_platform_s(a, *rule))


def test_two_platforms_of_one_line_keep_the_rule_and_are_marked():
    _, new = _inside()  # out and back in would be 60 s + the wait, under the 900: not for these
    assert new.loc[("A", "A3"), ["min_transfer_time", *sc.IN_STATION]].tolist() == ["900", "rule", "900", "", ""]


def test_only_changes_between_two_rail_stops_inside_a_station_are_marked():
    t, new = _inside()
    rest = new.drop([("A", "A2"), ("A2", "A"), ("A", "A3")])  # to another station, with a bus stop
    assert (rest[list(sc.IN_STATION)] == "").all().all()
    before = t.set_index(["from_stop_id", "to_stop_id"]).min_transfer_time
    assert rest.min_transfer_time.equals(before[rest.index])


def test_a_station_not_linked_to_the_streets_keeps_the_rule():
    class Nowhere:
        def walks(self, *a):
            return {}
    _, new = _inside(walker=Nowhere())
    assert new.loc[("A", "A2"), "min_transfer_time"] == "100" and new.loc[("A", "A2"), "exit_id"] == ""


def test_without_out_and_in_gives_the_rule_back():
    t, new = _inside()
    back = sc.without_out_and_in(new.reset_index())
    assert back.min_transfer_time.tolist() == t.min_transfer_time.tolist()
    assert (back.exit_id == "").all() and back.in_station.tolist() == new.in_station.tolist()
    assert sc.without_out_and_in(t) is t  # v9 and before: no marks


@pytest.mark.parametrize("marked", [True, False])
def test_the_build_takes_marked_changes_as_they_are(monkeypatch, marked):
    """engine.with_idfm_transfers: inside a station (marked) the feed's time, the others the longer of it and the
    street walk. Without the marks (v9), every change is the longer of the two."""
    import numpy as np

    from idf_transit import engine, network
    from idf_transit.config import WALK_MM_PER_S, board_wait_s

    w = board_wait_s()
    # stop 0 to 1: 60 s in the feed, 200 s in the streets. 0 to 2: the same. 1 to 0: 60 s, no street walk. 2 to 1: streets only
    feed = pd.DataFrame({"from_stop_id": ["a", "a", "b"], "to_stop_id": ["b", "c", "a"], "transfer_type": "2",
                         "min_transfer_time": [str(60 + w)] * 3})
    if marked:
        feed["in_station"] = ["rule", None, "rule"]  # read_gtfs reads an empty cell as missing
    monkeypatch.setattr(network, "read_gtfs", lambda name: feed)
    monkeypatch.setattr(network, "stop_index", lambda: {"a": 0, "b": 1, "c": 2})
    walk = 200 * WALK_MM_PER_S
    out = engine.with_idfm_transfers({"street_transfer_offsets": np.array([0, 4, 4, 6]),
                                      "street_transfers": np.array([1, walk, 2, walk, 1, walk], np.int32)})
    assert out["street_transfer_offsets"].tolist() == [0, 4, 6, 8]
    s = [[to, mm / WALK_MM_PER_S] for to, mm in out["street_transfers"].reshape(-1, 2)]
    assert s == [[1, 60 if marked else 200], [2, 200], [0, 60], [1, 200]]


def test_a_step_free_feed_keeps_the_published_marks():
    t = pd.DataFrame({"from_stop_id": ["GPE:GA1:15S"], "to_stop_id": ["S"], "min_transfer_time": ["210"],
                      "in_station": ["published"], "station_s": ["210"], "exit_id": [""], "entrance_id": [""]})
    assert sc.without_out_and_in(t).equals(t)


def test_between_stations_half_the_arriving_platform_counts_under_the_cap():
    stops, pathways, transfers = _feed()
    time = lambda t: dict(zip(zip(t.from_stop_id, t.to_stop_id), t.min_transfer_time.astype(int)))  # noqa: E731
    walk = lambda **kw: time(sc.street_transfers(stops, pathways, transfers, FakeWalker(), board_wait=10, **kw)[0])  # noqa: E731
    was, half = walk(), {"A": 50.0, "B": 40.0}
    now = walk(half=half)
    assert now[("A", "B")] == was[("A", "B")] + 50 and now[("B", "X")] == was[("B", "X")] + 40
    assert now[("X", "A")] == was[("X", "A")]  # from a bus stop: no platform, whatever the one one goes to
    assert now[("A", "A2")] == was[("A", "A2")]  # inside the station: not here
    assert walk(half=half, cap={("A", "B"): was[("A", "B")] + 20})[("A", "B")] == was[("A", "B")] + 20


def test_unpadded_is_the_declared_time_less_the_margin():
    from idf_transit import corrections as c

    w = c.board_wait_s()
    assert c.unpadded_s(900, True) == 900 - c.PLANNER_MARGIN_S + w
    assert c.unpadded_s(300, False) == 300 - c.PLANNER_MARGIN_BUS_S + w
    assert c.unpadded_s(60, False) == w  # floored at the boarding wait


PREVIEW = PROCESSED / "corrected" / "preview"
AFTER, BEFORE = (PREVIEW / f"IDFM-corrected-v9-sp1{x}-preview-gtfs.zip" for x in ("", "-nostreets"))


def _transfers(f):
    with zipfile.ZipFile(f) as z:
        t = pd.read_csv(z.open("transfers.txt"), dtype=str, keep_default_na=False)
    return dict(zip(zip(t.from_stop_id, t.to_stop_id), t.min_transfer_time.astype(int)))


@pytest.mark.skipif(not (AFTER.exists() and BEFORE.exists()), reason="missing data: the v9 preview feeds")
def test_saint_michel_to_chatelet_line_7_through_the_streets():
    after, before = _transfers(AFTER), _transfers(BEFORE)
    sm, c7 = "IDFM:monomodalStopPlace:44877", "IDFM:463060"
    assert after[(sm, c7)] in (434, 436) and before[(sm, c7)] == 484
    sm_c = sm + ":SP:C"
    assert after[(sm, sm_c)] == before[(sm, sm_c)]  # B to C, inside the station: the corridor rule
    assert after[(c7, sm)] in (434, 436)  # line 7 to B: the streets (7:14), under the cap (900 s less 2 min)
    assert after[("IDFM:29894", "IDFM:490908")] == 790  # Orly T7 and 14: 1,264 m in the streets, held by the cap
    assert after[("IDFM:479283", "IDFM:21428")] == 154  # Boulards to Avenue du Piple, buses: a 1.9 km detour, capped


def _bundle_streets():
    from idf_transit.station_foot import _bundle_dir

    return _bundle_dir() / "streets"


@pytest.mark.skipif(not (BEFORE.exists() and (_bundle_streets() / "flags.npy").exists()),
                    reason="missing data: the v9 preview feed or the current network")
def test_the_feed_s_street_graph_walks_as_the_bundle():
    """The graph the corrected feed is built on, before any bundle (street_graph: OSM and IDFM's stops), walks as
    the current network's bundle: the changes at Saint-Michel and a sample of pairs around Châtelet, mm for mm."""
    import numpy as np

    first, bundle = sc.Walker(sc.street_graph()), sc.Walker(_bundle_streets())
    with zipfile.ZipFile(BEFORE) as z:
        stops, pathways, transfers = (pd.read_csv(z.open(n), dtype=str, keep_default_na=False)
                                      for n in ("stops.txt", "pathways.txt", "transfers.txt"))
    sm, c7 = "IDFM:monomodalStopPlace:44877", "IDFM:463060"
    some = transfers[transfers.from_stop_id.isin([sm, c7]) & transfers.to_stop_id.isin([sm, c7])]
    a, da = sc.street_transfers(stops, pathways, some, first)
    b, db = sc.street_transfers(stops, pathways, some, bundle)
    assert a.equals(b) and da.equals(db)
    got = dict(zip(zip(da.from_stop_id, da.to_stop_id), da.street_s))
    assert got[(sm, c7)] in (434, 436) and got[(c7, sm)] in (434, 436)

    lat, lon = stops.stop_lat.astype(float).to_numpy(), stops.stop_lon.astype(float).to_numpy()
    near = np.flatnonzero((np.abs(lat - 48.8584) < 0.012) & (np.abs(lon - 2.3470) < 0.018))
    pts = np.random.default_rng(66).choice(near, 400, replace=False)
    o, p = pts[:200], pts[200:]
    want = {i: set(range(len(p))) for i in range(len(o))}
    wa = first.walks(lat[o], lon[o], lat[p], lon[p], want)
    wb = bundle.walks(lat[o], lon[o], lat[p], lon[p], want)
    assert len(wa) > 10_000 and wa == wb
