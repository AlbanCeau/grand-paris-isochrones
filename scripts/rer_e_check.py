"""The generated RER E to Mantes-la-Jolie (rer_e module, ticket #73) against what is published: trains an hour at Houilles, run
times beside the announced ones, and the run time taken between Nanterre-La-Folie and Houilles beside today's trains'.

    uv run python scripts/rer_e_check.py
"""

import zipfile

import numpy as np
import pandas as pd

from idf_transit import corrections, rer_e, results

# rer-eole.fr, "contact-faq", read on 2026-12-24: "Mantes-la-Jolie – La Défense : 40 minutes", "Mantes-la-Jolie –
# Hausmann-Saint-Lazare : 48 minutes", "Haussmann-Saint-Lazare – Poissy : 22 minutes", "Haussmann-Saint-Lazare – Les Mureaux 34 minutes".
# The 40 min are for semi-direct trains (IDFM's project page). The stops they skip are not given.
ANNOUNCED = {("Mantes-la-Jolie", "La Défense"): 40, ("Mantes-la-Jolie", "Haussmann Saint-Lazare"): 48,
             ("Poissy", "Haussmann Saint-Lazare"): 22, ("Les Mureaux", "Haussmann Saint-Lazare"): 34}


def main() -> None:
    z = zipfile.ZipFile(corrections.corrected_feed())
    trips, st = rer_e.trains(z)
    c = rer_e.build(z)
    new = pd.DataFrame(c.stop_times)
    new = new.assign(name=new.stop_id.map(st.drop_duplicates("stop_id").set_index("stop_id").name),
                     a=rer_e.seconds(new.arrival_time), d=rer_e.seconds(new.departure_time),
                     route=new.trip_id.map(pd.DataFrame(c.trips).set_index("trip_id").route_id))
    e = new[new.route == rer_e.E]
    first = e.groupby("trip_id").name.first()
    at = e[e.name == rer_e.HOUILLES].set_index("trip_id")
    kind = e.groupby("trip_id").name.agg(lambda n: "all stops" if rer_e.POISSY in set(n) else "semi-direct")
    way = first.map(lambda n: "to Paris" if n == rer_e.MANTES else "from Paris")
    hours = pd.crosstab(at.a // 3600, [way, kind])
    print("trains an hour at Houilles\n", hours.to_string())
    # poissy: trains an hour in the busier direction, today and in 2027, which the peak RER E does not serve
    today = st[st.trip_id.isin(set(trips.trip_id[trips.day])) & (st.name == rer_e.POISSY) & st.trip_id.isin(set(trips.trip_id[trips.route_id == rer_e.J]))]
    kept = today[~today.trip_id.isin(c.drop)]
    then = pd.concat([kept, new[new.name == rer_e.POISSY]])
    per_hour = lambda x: {int(h): int(n) for h, n in (x.a // 3600).value_counts().sort_index().items() if h in (7, 8, 12, 17, 18)}
    own = [t["trip_id"].removeprefix(rer_e.PREFIX) for t in c.trips]
    rec = {"trains": {w: int((way == w).sum()) for w in way.unique()},
           "copies": sum(t.split(":")[0].isdigit() for t in own), "les_mureaux_trains_added": sum(t.startswith("J:") for t in own),
           "line_j_trains_taken_out": len(set(c.drop) - set(own)),
           "poissy_trains_per_hour_both_ways": {"today, line J": per_hour(today), "2027": per_hour(then)}, "minutes": {}}
    print({k: v for k, v in rec.items() if k != "minutes"})
    for (a, b), says in ANNOUNCED.items():
        for w in ("to Paris", "from Paris"):
            for k in ("semi-direct", "all stops"):
                runs = []
                for t in way.index[(way == w) & (kind == k)]:
                    g = e[e.trip_id == t].set_index("name")
                    if a in g.index and b in g.index:
                        runs.append((g.a[b] - g.d[a] if w == "to Paris" else g.a[a] - g.d[b]) / 60)
                if runs:
                    rec["minutes"][f"{a} - {b}, {w}, {k}"] = [round(float(np.median(runs)), 1), says]
    for k, (m, says) in rec["minutes"].items():
        print(f"{k}: {m} min, announced {says}")
    # the tunnel: RER E trains an hour at Nanterre-La-Folie from 7:00 to 8:00, both ways, in each timetable (IDFM: 16 at the
    # peak today and in 2027, 22 from the 2030 timetable, each way)
    e_day = st[st.trip_id.isin(set(trips.trip_id[trips.day & (trips.route_id == rer_e.E)]))]
    names = st.drop_duplicates("stop_id").set_index("stop_id").name
    ways = trips.set_index("trip_id").direction_id
    at_seven = lambda x, way: int(((x.name == rer_e.NANTERRE) & x.a.between(7 * 3600, 8 * 3600 - 1) & (x.trip_id.map(way) == "1")).sum())
    rec["to_paris_at_nanterre_7h"] = {"today": at_seven(e_day, ways)}
    for timetable, change in ((2027, c), (2030, rer_e.build(z, 2030))):
        t = pd.DataFrame(change.trips).set_index("trip_id")
        x = pd.DataFrame(change.stop_times)
        x = x.assign(name=x.stop_id.map(names), a=rer_e.seconds(x.arrival_time))
        x = x[x.trip_id.map(t.route_id) == rer_e.E]
        rec["to_paris_at_nanterre_7h"][str(timetable)] = at_seven(
            pd.concat([e_day[~e_day.trip_id.isin(change.drop)], x]), pd.concat([ways, t.direction_id]))
    print(rec["to_paris_at_nanterre_7h"])
    # today's legs of 1.5 to 9 km: seconds = fixed + distance / speed
    pos = pd.read_csv(z.open("stops.txt"), dtype=str).set_index("stop_id")[["stop_lat", "stop_lon"]].astype(float)
    km = lambda x, y: 111.32 * np.hypot(pos.loc[y].iloc[0] - pos.loc[x].iloc[0], (pos.loc[y].iloc[1] - pos.loc[x].iloc[1]) * np.cos(np.radians(pos.loc[x].iloc[0])))
    st["route"] = st.trip_id.map(trips.set_index("trip_id").route_id)
    then = st.groupby("trip_id", sort=False)[["stop_id", "a"]].shift(-1)
    legs = st.assign(to=then.stop_id, s=then.a - st.d).dropna(subset=["to"]).groupby(["route", "stop_id", "to"]).s.agg(["median", "size"]).reset_index()
    legs = legs[legs["size"] >= 20]
    legs["km"] = [km(a, b) for a, b in zip(legs.stop_id, legs.to)]
    ids = st.drop_duplicates("name").set_index("name").stop_id
    gap = km(ids[rer_e.NANTERRE], ids[rer_e.HOUILLES])
    rec["link"] = {"km": round(gap, 2), "minutes_taken": rer_e.LINK_S / 60}
    for name, q in (("RER E", legs[legs.route == rer_e.E]), ("line J", legs[legs.route == rer_e.J]), ("both", legs)):
        q = q[q.km.between(1.5, 9)]
        slope, fixed = np.polyfit(q.km, q["median"], 1)
        rec["link"][f"by the legs of {name}"] = round((fixed + slope * gap) / 60, 1)
    print("Nanterre-La-Folie - Houilles:", rec["link"])
    rec["link"] = {k: float(v) for k, v in rec["link"].items()}
    results.record("rer_e_mantes", rec)


if __name__ == "__main__":
    main()
