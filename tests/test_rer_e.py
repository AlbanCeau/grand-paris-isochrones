"""The RER E to Mantes-la-Jolie in the networks from 2027 (rer_e module, ticket #73)."""

import io
import zipfile

import pandas as pd
import pytest

from idf_transit import rer_e
from idf_transit import scenarios as sc
from idf_transit.config import SOURCES

needs_data = pytest.mark.skipif(not SOURCES["gtfs"].path.exists(), reason="missing data: IDFM's timetable (idf-transit download)")


def test_the_trains_nearest_to_an_even_interval():
    quarter = pd.Series({f"t{i}": 900.0 * i for i in range(16)})  # four an hour, for four hours
    got = rer_e.choose(quarter, 0, 4 * 3600, 1200)
    assert len(got) == 12 and len({t for t, _ in got}) == 12  # three an hour, each train once
    assert all(quarter[t] == at for t, at in got)  # none moved, none added


def test_a_missing_train_is_added_in_the_middle_of_its_gap():
    half = pd.Series({f"t{i}": 1200.0 + 1800 * i for i in range(8)})  # two an hour
    got = rer_e.choose(half, 0, 4 * 3600, 1200)
    hours = pd.Series([int(at // 3600) for _, at in got]).value_counts()
    assert set(hours) == {3}
    added = [at for t, at in got if half[t] != at]
    assert len(added) == 4 and all((at - 1200) % 1800 in (0, 900) or at < 1200 for at in added)


def test_the_plan_is_idfms():
    p = rer_e.plan().set_index(["train", "direction"])
    assert p.n.to_dict() == {("peak", "to Paris"): 3, ("peak", "from Paris"): 3, ("counter-peak", "from Paris"): 2,
                             ("counter-peak", "to Paris"): 2, ("off-peak", "to Paris"): 3, ("off-peak", "from Paris"): 3}
    skipped = set(p.stops["off-peak", "to Paris"]) - set(p.stops["peak", "to Paris"])
    assert skipped == {"Poissy", "Villennes-sur-Seine", "Les Clairières de Verneuil"}
    assert p.stops["peak", "to Paris"][0] == rer_e.MANTES and p.stops["peak", "from Paris"][0] == rer_e.HOUILLES


def test_the_networks_that_run_it():
    assert {n for n in ("current", *sc.SCENARIOS, *sc.STEP_FREE) if sc.has_rer_e(n)} == {
        "gpe2027", "gpe2029", "gpe2031", "gpe2027-stepfree", "gpe2029-stepfree", "gpe2031-stepfree"}
    assert [sc.rer_e_timetable(n) for n in ("gpe2027", "gpe2029", "gpe2031", "gpe2031-stepfree")] == [2027, 2027, 2030, 2030]


def test_a_file_is_copied_without_the_dropped_trips():
    src = io.BytesIO(b"\xef\xbb\xbftrip_id,stop_id,note\na,1,\"x, y\"\nb,2,\na,3,")
    dst = io.BytesIO()
    sc._copy(src, dst, {"a"}, [{"trip_id": "c", "stop_id": "4"}], "stop_times.txt")
    assert dst.getvalue() == b"trip_id,stop_id,note\nb,2,\n\nc,4,\n" or dst.getvalue() == b"trip_id,stop_id,note\nb,2,\nc,4,\n"
    with pytest.raises(ValueError, match="none of the trips"):
        sc._copy(io.BytesIO(b"trip_id\nb\n"), io.BytesIO(), {"a"}, [], "trips.txt")


def _made(timetable: int):
    from idf_transit import corrections

    with zipfile.ZipFile(corrections.corrected_feed()) as z:
        trips, st = rer_e.trains(z)
        change = rer_e.build(z, timetable)
    names = st.drop_duplicates("stop_id").set_index("stop_id").name
    new = pd.DataFrame(change.stop_times)
    assert set(new.stop_id) <= set(names.index)
    new = new.assign(name=new.stop_id.map(names), a=rer_e.seconds(new.arrival_time), d=rer_e.seconds(new.departure_time),
                     route=new.trip_id.map(pd.DataFrame(change.trips).set_index("trip_id").route_id))
    day = st[st.trip_id.isin(set(trips.trip_id[trips.day]))]
    return change, new, day.assign(route=day.trip_id.map(trips.set_index("trip_id").route_id))


@pytest.fixture(scope="module")
def made():
    return _made(2027)


@needs_data
def test_six_trains_an_hour_from_the_2030_timetable():
    change, new, day = _made(2030)
    e = new[new.route == rer_e.E]
    ends = e.groupby("trip_id").name.agg(["first", "last"])
    own = ends[(ends["first"] == rer_e.ROSA_PARKS) | (ends["last"] == rer_e.ROSA_PARKS)]
    assert len(own) == 36 and all(t.startswith(rer_e.PREFIX + "W") for t in own.index)  # six an hour, three hours, twice a day
    # one every ten minutes where both kinds stop, and every station of the branch has its three all-stops trains
    west = e[e.trip_id.isin(own.index)]
    at = west[west.name == rer_e.VERNOUILLET].sort_values("d")
    assert set(at.d.diff().dropna().round(-1)) - {600.0} == {at.d.diff().max().round(-1)}  # the hours between the two peaks
    assert west[west.name == rer_e.POISSY].trip_id.nunique() == 18
    for _, g in west.groupby("trip_id"):
        assert (g.d >= g.a).all() and (g.a.to_numpy()[1:] > g.d.to_numpy()[:-1]).all()
    assert {t["shape_id"] for t in change.trips if t["trip_id"] in own.index} <= {s["shape_id"] for s in change.shapes}
    # the plan's 22 trains an hour in the tunnel: today's 16 and six more, no eastern train lengthened in the peak direction
    seven = lambda x: ((x.name == rer_e.NANTERRE) & x.d.between(7 * 3600, 8 * 3600 - 1)).sum()
    today = day[day.route == rer_e.E]
    assert seven(pd.concat([today[~today.trip_id.isin(change.drop)], e])) == seven(today) + 6
    # line J no longer runs to Les Mureaux
    assert not any(t["trip_id"].startswith(rer_e.PREFIX + "J:") for t in change.trips)


@needs_data
def test_three_trains_an_hour_as_announced(made):
    _, new, _ = made
    at = new[(new.route == rer_e.E) & (new.name == rer_e.HOUILLES)]
    first = new.groupby("trip_id").name.first()
    for inbound, peak, counter in ((True, (6, 7, 8), (17, 18, 19)), (False, (17, 18, 19), (6, 7, 8))):
        here = at[at.trip_id.map(first == rer_e.MANTES) == inbound]
        n = (here.a // 3600).value_counts()
        assert all(n[h] == 3 for h in (*peak, *range(10, 16)))
        assert all(n[h] == 2 for h in counter)


@needs_data
def test_the_trains_are_sound(made):
    change, new, day = made
    for _, g in new.groupby("trip_id"):
        assert (g.d >= g.a).all() and (g.a.to_numpy()[1:] > g.d.to_numpy()[:-1]).all()
        assert g.stop_sequence.astype(int).tolist() == list(range(len(g)))
    e = new[new.route == rer_e.E].groupby("trip_id").name.agg(["first", "last"])
    assert set(map(tuple, e.to_numpy())) == {(rer_e.MANTES, rer_e.CHELLES), (rer_e.CHELLES, rer_e.MANTES)}
    assert {t["shape_id"] for t in change.trips if t["route_id"] == rer_e.E} <= {s["shape_id"] for s in change.shapes}
    # Paris sees today's trains at today's times: only copies are new
    old = day.set_index(["trip_id", "stop_id"]).d
    for t, g in new[new.route == rer_e.E].groupby("trip_id"):
        was = t.removeprefix(rer_e.PREFIX)
        if was in change.drop:
            inner = g[~g.name.isin([rer_e.NANTERRE]) & g.stop_id.isin(set(day.stop_id[day.trip_id == was]))]
            assert (inner.d.to_numpy() == old[was].reindex(inner.stop_id).to_numpy()).all()


@needs_data
def test_line_j_keeps_les_mureaux_and_vernon_only(made):
    change, new, day = made
    j = day[day.route == rer_e.J].groupby("trip_id").name.agg(list)
    left = j.drop([t for t in change.drop if t in j.index])
    assert not any(rer_e.VERNOUILLET in s and rer_e.MANTES in s for s in left)
    added = new[new.route == rer_e.J].groupby("trip_id").name.agg(list)
    mureaux = added[added.map(rer_e._mureaux)]
    if any(map(rer_e._mureaux, j)):  # the day's own stay, none is added
        assert sum(map(rer_e._mureaux, left)) == sum(map(rer_e._mureaux, j)) and mureaux.empty
    else:  # another weekday's: three an hour towards Paris in the morning, from Paris in the evening
        at = new[new.trip_id.isin(mureaux.index) & (new.name == rer_e.POISSY)]
        n = (at.a // 3600).value_counts()
        assert n[7] == n[18] == 3 and all(rer_e.POISSY in s and rer_e.HOUILLES not in s for s in mureaux)
        assert {t["service_id"] for t in change.trips} <= {t["service_id"] for t in change.trips if t["route_id"] == rer_e.E}
    vernon = added.drop(mureaux.index)
    assert len(vernon) and all(rer_e.VERNON in s and rer_e.POISSY not in s for s in vernon)
