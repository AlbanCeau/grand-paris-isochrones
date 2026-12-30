"""Position S1 of the Line 15 South study: sideways (orbital) gains at 30-40 min, and whether the
big gainers are "bus-then-RER" places (NOTES.md, 2026-12-12).

Origins: those of l15_south_origins.py (results/l15_south/origins.csv: 943 populated cell centres
outside Paris on a 400 m lattice within 3.5 km of a Line 15 South station). Two stages:

collect (needs the live server, sequential; cached in outputs/l15_south_sideways/):
  stage 1 (~8 min): for each origin, the isochrones on current, l15s, gpe2031 (/api/tt, median over
  08:00-09:00) and on current without buses; residents and jobs reached within T = 0..60 min by class
  of destination (idf_transit.l15_south.direction_class) with corridors of 10, 15 and 30 degrees; the
  sideways reach at 35 and 40 min by destination commune; minutes to the Line 15 South stations; and
  the median journeys (/api/route) on current to five Paris targets (Chatelet, Gare de Lyon,
  Montparnasse, Saint-Lazare, Place d'Italie).
  stage 2 (--samples, ~10 min when the server is free, resumable): two samples of journeys, drawn
  with probability proportional to residents: (B) for every origin, 10 sideways destinations that
  come within 40 min with l15s (how is line 15 reached: on foot, by bus, by rail?); (A) for every
  8th origin, 30 destinations outside Paris within 40 min on current and on l15s (does the journey
  enter Paris?).

analyse (no server): the access type of each origin (how its journeys to Paris start), the
  sideways and Paris-ward gains by access type, distance band, station and commune, the yardsticks,
  the sensitivity to the definition of "sideways", and what the gains open.

    uv run python scripts/l15_south_sideways.py                 # stage 1 if no cache, then analyse
    uv run python scripts/l15_south_sideways.py --collect       # stage 1 again
    uv run python scripts/l15_south_sideways.py --samples all   # stage 2 (what is missing), then analyse
    uv run python scripts/l15_south_sideways.py --maps     # also the PNG maps (outputs/l15_south_sideways/)

Writes results/l15_south/sideways.json (headline figures) and sideways_origins.csv (one row per
origin), sideways_by_access.csv, sideways_by_access_band.csv, sideways_radial.csv, sideways_by_band.csv, sideways_by_station.csv,
sideways_by_commune.csv, sideways_opens.csv (destination communes entering the 35/40 min set),
sideways_top.csv (the 30 largest gainers) and sideways_examples.json (journeys of example places).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

from idf_transit.l15_south import CHATELET, CORRIDOR, PARIS, SERVER, SIDEWAYS, direction_class, grid, route, tt, xy
from idf_transit.l15_south import stations as l15s_stations
from idf_transit.stats import wmean, wquantile

warnings.simplefilter("ignore", pd.errors.PerformanceWarning)
ROOT = Path(__file__).parent.parent
RES = ROOT / "results" / "l15_south"
CACHE = ROOT / "outputs" / "l15_south_sideways"
NETWORKS = ["current", "l15s", "gpe2031"]
DEGS = [10.0, 15.0, 30.0]
TMAX = 60
T_DEST = [35, 40]
PARIS_TARGETS = {"Châtelet": CHATELET, "Gare de Lyon": (48.8443, 2.3744), "Montparnasse": (48.8409, 2.3206),
                 "Saint-Lazare": (48.8756, 2.3254), "Place d'Italie": (48.8312, 2.3556)}
N_A, N_B, T_SAMPLE = 30, 10, 40


# ---------------------------------------------------------------- collect

def cell_at(lat: float, lon: float) -> int:
    g = grid()
    x, y = xy(lat, lon)
    return int(np.argmin((g["cx"].to_numpy() - x) ** 2 + (g["cy"].to_numpy() - y) ** 2))


def tt_off(lat: float, lon: float, scenario: str, off: str) -> np.ndarray:
    """/api/tt with modes taken out (off=bus): minutes to every cell, NaN = unreached."""
    q = {"lat": lat, "lon": lon, "dep": "08:00", "scenario": scenario, "ref": scenario, "baseline": 0, "off": off}
    with urllib.request.urlopen(f"{SERVER}/api/tt?{urllib.parse.urlencode(q)}", timeout=120) as r:
        a = np.frombuffer(r.read(), np.uint8).astype(float)
    a[a == 255] = np.nan
    return a[:len(grid())]


def slim(j: dict) -> dict:
    return {"min": j.get("minutes"), "dep": j.get("departure"), "walk": bool(j.get("walk_only")),
            "legs": [[x["line"], x["type"], x["from"], x["to"], x["board"], x["alight"]] for x in j.get("legs", [])]}


def collect() -> None:
    """Stage 1, every origin: isochrones (4 /api/tt calls) and the journeys to Paris (5 /api/route)."""
    g = grid()
    o = pd.read_csv(RES / "origins.csv")
    pop, jobs = g["pop"].to_numpy(), g["jobs"].to_numpy()
    com_codes, com_idx = np.unique(g["commune"].to_numpy().astype(str), return_inverse=True)
    targets = {k: cell_at(*v) for k, v in PARIS_TARGETS.items()}
    tc = np.array(list(targets.values()))
    st = l15s_stations()
    sc = np.array([cell_at(la, lo) for la, lo in zip(st["lat"], st["lon"])])
    n = len(o)
    reach = np.zeros((n, len(DEGS), 3, 3, 2, TMAX + 1), np.float32)  # origin, corridor, network, class, pop|jobs, T
    dest = np.zeros((n, 3, len(T_DEST), 2, len(com_codes)), np.float32)  # sideways (15 deg) by destination commune
    t_par = np.full((n, 4, len(tc)), np.nan, np.float32)  # minutes to the Paris targets: 3 networks + current, no bus
    t_sta = np.full((n, 2, len(sc)), np.nan, np.float32)  # minutes to the L15S stations' cells: current, l15s
    CACHE.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    with open(CACHE / "paris.jsonl", "w") as f:
        for k, r in enumerate(o.itertuples()):
            lat, lon = float(r.lat), float(r.lon)
            m31, mcur, _ = tt(lat, lon, "gpe2031", "current")
            ms, _, _ = tt(lat, lon, "l15s")
            mnb = tt_off(lat, lon, "current", "bus")
            ms_ = (mcur, ms, m31)
            for j, m in enumerate((mcur, ms, m31, mnb)):
                t_par[k, j] = m[tc]
            t_sta[k, 0], t_sta[k, 1] = mcur[sc], ms[sc]
            for d, deg in enumerate(DEGS):
                cls = direction_class(lat, lon, deg)
                if deg == 15.0:
                    side = cls == SIDEWAYS
                for j, m in enumerate(ms_):
                    ok = m <= TMAX
                    mi = m[ok].astype(int)
                    for q in range(3):
                        sel = cls[ok] == q
                        for w, wt in enumerate((pop, jobs)):
                            reach[k, d, j, q, w] = np.bincount(mi[sel], weights=wt[ok][sel], minlength=TMAX + 1).cumsum()
            for j, m in enumerate(ms_):
                for ti, T in enumerate(T_DEST):
                    sel = side & (m <= T)
                    for w, wt in enumerate((pop, jobs)):
                        dest[k, j, ti, w] = np.bincount(com_idx[sel], weights=wt[sel], minlength=len(com_codes))
            rec = {"cell": int(r.cell), "paris": {name: slim(route(lat, lon, c, "current")) for name, c in targets.items()}}
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            if k % 50 == 0:
                f.flush()
                print(k, f"{time.time() - t0:.0f} s", file=sys.stderr, flush=True)
    np.savez_compressed(CACHE / "cache.npz", reach=reach, dest=dest, t_par=t_par, cells=o["cell"].to_numpy(),
                        communes=com_codes, degs=DEGS, networks=NETWORKS, t_dest=T_DEST,
                        targets=list(targets), target_cells=tc, t_sta=t_sta, sta_names=st["name"].to_numpy().astype(str))
    print(f"collected {n} origins in {time.time() - t0:.0f} s -> {CACHE}")


def collect_samples(which: str = "priority", n_b: int = N_B, minutes: float = 1e9) -> None:
    """Stage 2, resumable (outputs/.../samples.jsonl, one line per origin; origins already there are
    skipped): sample B (sideways destinations that come within 40 min with l15s: how is line 15
    reached?) and, for every 8th origin, sample A (destinations outside Paris within 40 min on current
    and l15s: does the journey enter Paris?). ``which``: "priority" = the bus-first origins, the top
    fifth of sideways gainers at 35 or 40 min and every 4th origin; "all" = every origin. Stops after
    ``minutes``. The /api/route cache holds one origin per network: slow when others use the server."""
    g = grid()
    pop = g["pop"].to_numpy()
    o, _ = build(samples=False)
    f = CACHE / "samples.jsonl"
    done = {json.loads(x)["cell"] for x in open(f)} if f.exists() else set()
    top = (o["pop_sideways_35_gain"] >= o["pop_sideways_35_gain"].quantile(.8)) | (o["pop_sideways_40_gain"] >= o["pop_sideways_40_gain"].quantile(.8))
    pri = o["access"].str.startswith("bus") | top | (np.arange(len(o)) % 4 == 0)
    order = [i for i in o.index if (which == "all" or pri[i]) and int(o["cell"][i]) not in done]
    order.sort(key=lambda i: (not (o["access"][i] == "bus→RER/Transilien" or top[i]), i % 4 != 0))
    print(len(order), "origins to sample", file=sys.stderr)
    t0 = time.time()
    with open(f, "a") as out:
        for n, i in enumerate(order):
            if time.time() - t0 > minutes * 60:
                break
            lat, lon, cell = float(o["lat"][i]), float(o["lon"][i]), int(o["cell"][i])
            ms, mcur, _ = tt(lat, lon, "l15s", "current")
            cls15 = direction_class(lat, lon, 15.0)
            rng = np.random.default_rng(cell)
            rec = {"cell": cell, "A": {}, "B": []}
            cand = np.flatnonzero((cls15 == SIDEWAYS) & (ms <= T_SAMPLE) & ~(mcur <= T_SAMPLE) & (pop > 0))
            pick = rng.choice(cand, size=min(n_b, len(cand)), replace=False, p=pop[cand] / pop[cand].sum()) if len(cand) else []
            rec["B"] = [{"cell": int(c), "tt": float(ms[c]), "tt_cur": None if np.isnan(mcur[c]) else float(mcur[c])}
                        | slim(route(lat, lon, c, "l15s")) for c in pick]
            if i % 8 == 0:
                for net, m in (("current", mcur), ("l15s", ms)):
                    cand = np.flatnonzero((cls15 != PARIS) & (m <= T_SAMPLE) & (pop > 0))
                    pick = rng.choice(cand, size=min(N_A, len(cand)), replace=False, p=pop[cand] / pop[cand].sum()) if len(cand) else []
                    rec["A"][net] = [{"cell": int(c), "tt": float(m[c]), "cls": int(cls15[c])} | slim(route(lat, lon, c, net))
                                     for c in pick]
            out.write(json.dumps(rec, ensure_ascii=False) + "\n")
            out.flush()
            if n % 25 == 0:
                print(n, f"{time.time() - t0:.0f} s", file=sys.stderr, flush=True)


# ---------------------------------------------------------------- analyse

BUS, RAIL, METRO, TRAM = 3, 2, 1, 0
ACCESS = ["walk→RER/Transilien", "walk→metro", "walk→tram", "bus→RER/Transilien", "bus→metro", "bus→tram",
          "bus only", "walk only", "other", "mixed"]
BANDS = [0, 500, 1000, 1500, 2000, 2500, 3000, 3501]
PARIS_EXTRA = {"montparnasse bienvenue", "saint lazare"}  # leg names that differ from transit_stations' names


def norm(x: str) -> str:
    x = unicodedata.normalize("NFKD", x).encode("ascii", "ignore").decode().lower()
    return "".join(c if c.isalnum() else " " for c in x).strip().replace("  ", " ")


def access_type(j: dict) -> str:
    """How a journey starts: on foot or by bus, and the first rail mode it boards."""
    types = [x[1] for x in j["legs"]]
    if not types:
        return "walk only" if j["walk"] or j["min"] is not None else "other"
    first = "bus" if types[0] == BUS else "walk"
    nb = [t for t in types if t != BUS]
    if not nb:
        return "bus only"
    kind = {RAIL: "RER/Transilien", METRO: "metro", TRAM: "tram"}.get(nb[0])
    return f"{first}→{kind}" if kind else "other"


def l15_access(j: dict) -> str:
    """How a journey reaches line 15: the legs before its first line 15 leg."""
    i = next((i for i, x in enumerate(j["legs"]) if x[0] == "15" and x[1] == METRO), None)
    if i is None:
        return "no L15"
    before = [x[1] for x in j["legs"][:i]]
    if not before:
        return "walk→L15"
    if all(t == BUS for t in before):
        return "bus→L15"
    return {RAIL: "RER/Transilien→L15", METRO: "metro→L15", TRAM: "tram→L15"}.get(
        next(t for t in before if t != BUS), "other→L15")


def stations_table() -> pd.DataFrame:
    """Existing stations (transit_stations.parquet: no GPE station) with x, y and whether in Paris."""
    import shapely

    s = pd.read_parquet(ROOT / "data" / "processed" / "transit_stations.parquet")
    pts = shapely.from_wkb(s["geometry"])
    lon, lat = shapely.get_x(pts), shapely.get_y(pts)
    s["x"], s["y"] = np.array([xy(a, b) for a, b in zip(lat, lon)]).T
    s["heavy"] = [bool({"rer", "transilien", "metro"} & set(m)) for m in s["modes"]]
    s["rer"] = [bool({"rer", "transilien"} & set(m)) for m in s["modes"]]
    g = grid()
    gx, gy, dep = g["cx"].to_numpy(), g["cy"].to_numpy(), g["departement"].to_numpy()
    s["paris"] = [dep[np.argmin((gx - x) ** 2 + (gy - y) ** 2)] == "75" for x, y in zip(s["x"], s["y"])]
    s["key"] = s["name"].map(norm)
    return s


def build(samples: bool = True) -> tuple[pd.DataFrame, dict]:
    """One row per origin (access type, times, reach and gains) and the raw pieces."""
    z = np.load(CACHE / "cache.npz", allow_pickle=True)
    reach, dest, t_par = z["reach"].astype(float), z["dest"], z["t_par"].astype(float)
    recs = [json.loads(x) for x in open(CACHE / "paris.jsonl")]
    smp = {}
    if samples and (CACHE / "samples.jsonl").exists():
        smp = {r["cell"]: r for r in map(json.loads, open(CACHE / "samples.jsonl"))}
    for r in recs:  # origins without a sample: sampled False, B and A empty
        r["sampled"] = r["cell"] in smp
        r["B"] = smp.get(r["cell"], {}).get("B", [])
        r["A"] = smp.get(r["cell"], {}).get("A", {})
    o = pd.read_csv(RES / "origins.csv", usecols=["cell", "lat", "lon", "commune", "pop", "jobs", "station", "station_m"])
    assert (o["cell"].to_numpy() == z["cells"]).all() and [r["cell"] for r in recs] == list(o["cell"])
    com = pd.read_parquet(ROOT / "data" / "processed" / "communes_idf.parquet", columns=["code", "nom"])
    names = dict(zip(com["code"].astype(str), com["nom"]))
    o["commune"] = o["commune"].astype(str)
    o["commune_name"] = o["commune"].map(names)
    o["band"] = pd.cut(o["station_m"], BANDS, right=False,
                       labels=[f"{a}-{b if b < 3501 else 3500} m" for a, b in zip(BANDS, BANDS[1:])]).astype(str)
    s = stations_table()
    ox, oy = np.array([xy(a, b) for a, b in zip(o["lat"], o["lon"])]).T
    for col, sel in (("rail", s["heavy"]), ("rer", s["rer"]), ("anyrail", np.ones(len(s), bool))):
        ss = s[sel.to_numpy() if hasattr(sel, "to_numpy") else sel]
        d = np.hypot(ox[:, None] - ss["x"].to_numpy(), oy[:, None] - ss["y"].to_numpy())
        o[f"{col}_m"] = d.min(1).round()
        o[f"{col}_station"] = ss["name"].to_numpy()[d.argmin(1)]
    # access type: the journeys to the five Paris targets on current
    tn = list(z["targets"])
    per = [[access_type(r["paris"][t]) for t in tn] for r in recs]
    for i, t in enumerate(tn):
        o[f"access_{t}"] = [p[i] for p in per]

    def majority(p):
        v, c = np.unique(p, return_counts=True)
        return v[c.argmax()] if c.max() >= 3 else "mixed"

    o["access"] = [majority(p) for p in per]
    o["n_bus_rer"] = [sum(x == "bus→RER/Transilien" for x in p) for p in per]
    o["n_bus_first"] = [sum(x.startswith("bus") for x in p) for p in per]
    o["bus_then_rail"] = o["n_bus_first"] >= 3  # bus first, then any rail mode (or bus only), in >= 3 of 5
    ch = [r["paris"]["Châtelet"] for r in recs]
    o["first_stop"] = [j["legs"][0][2] if j["legs"] else "" for j in ch]
    o["chatelet_journey"] = [" > ".join(f"{x[0]} {x[2]}–{x[3]}" for x in j["legs"]) or "walk" for j in ch]
    o["rail_board"] = [next((x[2] for x in j["legs"] if x[1] != BUS), "") for j in ch]
    o["rail_line"] = [next((x[0] for x in j["legs"] if x[1] != BUS), "") for j in ch]
    for j, n in enumerate(["current", "l15s", "gpe2031", "current_nobus"]):
        o[f"chatelet_{n}"] = t_par[:, j, 0]
    o["paris_min_current"] = np.nanmin(t_par[:, 0], axis=1)
    o["bus_saves_chatelet"] = (o["chatelet_current_nobus"] - o["chatelet_current"]).fillna(99)  # 99: unreached without bus
    d15 = DEGS.index(15.0)
    for T in (30, 35, 40, 45):
        for w, wn in enumerate(("pop", "jobs")):
            for q, cn in enumerate(("paris", "corridor", "sideways")):
                for n, net in enumerate(NETWORKS):
                    o[f"{wn}_{cn}_{T}_{net}"] = reach[:, d15, n, q, w, T]
                o[f"{wn}_{cn}_{T}_gain"] = o[f"{wn}_{cn}_{T}_l15s"] - o[f"{wn}_{cn}_{T}_current"]
                o[f"{wn}_{cn}_{T}_gain_gpe"] = o[f"{wn}_{cn}_{T}_gpe2031"] - o[f"{wn}_{cn}_{T}_current"]
            for n, net in enumerate(NETWORKS):
                o[f"{wn}_total_{T}_{net}"] = reach[:, d15, n, :, w, T].sum(1)
            for d, deg in enumerate(DEGS):
                if deg != 15.0:
                    o[f"{wn}_sideways{int(deg)}_{T}_gain"] = reach[:, d, 1, SIDEWAYS, w, T] - reach[:, d, 0, SIDEWAYS, w, T]
            o[f"{wn}_outside_{T}_gain"] = (reach[:, d15, 1, 1:, w, T] - reach[:, d15, 0, 1:, w, T]).sum(1)
    # how line 15 is reached, in the sample of sideways destinations that come within 40 min
    kinds = [[l15_access(j) for j in r["B"]] for r in recs]
    o["sampled"] = [r["sampled"] for r in recs]
    o["n_newly_sampled"] = [len(k) for k in kinds]
    for kind in ("walk→L15", "bus→L15", "RER/Transilien→L15", "metro→L15", "tram→L15", "no L15"):
        o[f"l15_{kind}"] = [np.mean([x == kind for x in k]) if k else np.nan for k in kinds]
    o["l15_board"] = [pd.Series([next((x[2] for x in j["legs"] if x[0] == "15"), "") for j in r["B"]]).mode().iloc[0]
                      if r["B"] else "" for r in recs]
    t = z["t_sta"].astype(float)
    o["l15_station_min_current"] = np.nanmin(t[:, 0], axis=1)
    o["l15_station_nearest_in_time"] = z["sta_names"][np.nanargmin(t[:, 0], axis=1)]
    return o, {"reach": reach, "dest": dest, "communes": z["communes"].astype(str), "names": names, "recs": recs,
               "stations": s}


def summ(d: pd.DataFrame) -> dict:
    """The figures of a group of origins (means and shares weighted by the origins' residents)."""
    w = d["pop"].to_numpy()
    out = {"origins": len(d), "residents": round(float(w.sum())), "station_m": round(wmean(d["station_m"], w)),
           "rail_m": round(wmean(d["rail_m"], w)), "chatelet_min_current": round(wquantile(d["chatelet_current"].fillna(999), w, .5)),
           "chatelet_min_l15s": round(wquantile(d["chatelet_l15s"].fillna(999), w, .5))}
    for T in (30, 35, 40):
        cur, new, gpe = (d[f"pop_sideways_{T}_{n}"].to_numpy() for n in NETWORKS)
        g = new - cur
        out |= {f"side{T}_current": round(wmean(cur, w)), f"side{T}_l15s": round(wmean(new, w)),
                f"side{T}_gpe2031": round(wmean(gpe, w)), f"side{T}_gain": round(wmean(g, w)),
                f"side{T}_gain_median": round(wquantile(g, w, .5)), f"side{T}_gain_q1": round(wquantile(g, w, .25)),
                f"side{T}_gain_q3": round(wquantile(g, w, .75)),
                f"side{T}_ratio": round(wmean(new, w) / max(wmean(cur, w), 1), 2),
                f"side{T}_gt50k": round(wmean(g > 50e3, w), 3), f"side{T}_gt100k": round(wmean(g > 100e3, w), 3),
                f"side{T}_doubles": round(wmean((new >= 2 * cur) & (g >= 10e3), w), 3),
                f"side{T}_jobs_current": round(wmean(d[f"jobs_sideways_{T}_current"], w)),
                f"side{T}_jobs_gain": round(wmean(d[f"jobs_sideways_{T}_gain"], w)),
                f"side{T}_jobs_gain_gpe": round(wmean(d[f"jobs_sideways_{T}_gain_gpe"], w)),
                f"paris{T}_current": round(wmean(d[f"pop_paris_{T}_current"], w)),
                f"paris{T}_gain": round(wmean(d[f"pop_paris_{T}_gain"], w)),
                f"paris{T}_jobs_current": round(wmean(d[f"jobs_paris_{T}_current"], w)),
                f"paris{T}_jobs_gain": round(wmean(d[f"jobs_paris_{T}_gain"], w)),
                f"corridor{T}_current": round(wmean(d[f"pop_corridor_{T}_current"], w)),
                f"corridor{T}_gain": round(wmean(d[f"pop_corridor_{T}_gain"], w)),
                f"total{T}_current": round(wmean(d[f"pop_total_{T}_current"], w)),
                f"total{T}_gain": round(wmean(d[f"pop_total_{T}_l15s"] - d[f"pop_total_{T}_current"], w)),
                f"total{T}_gain_gpe": round(wmean(d[f"pop_total_{T}_gpe2031"] - d[f"pop_total_{T}_current"], w))}
    return out


def table(o: pd.DataFrame, by: str | list) -> pd.DataFrame:
    rows = [({by: k} if isinstance(by, str) else dict(zip(by, k))) | summ(d) for k, d in o.groupby(by, sort=False)]
    return pd.DataFrame(rows)


def yardsticks() -> dict:
    """The median petite-couronne resident's reach (all directions) on current and gpe2031: access_curves.py."""
    f = ROOT / "outputs" / "access_curves" / "curves.csv"
    out = {}
    if f.exists():
        c = pd.read_csv(f)
        for area in ("petite_couronne", "gpe800"):
            for T in (30, 35, 40, 45):
                a = c[(c["area"] == area) & (c["minutes"] == T)].set_index("scenario")
                for wn in ("residents", "jobs"):
                    out[f"{area}_{wn}_{T}"] = {"current": int(a.loc["current", wn]), "gpe2031": int(a.loc["gpe2031", wn]),
                                               "gain": int(a.loc["gpe2031", wn] - a.loc["current", wn])}
    else:
        h = json.loads((ROOT / "results" / "access" / "curves.json").read_text())["headline"]
        for area in ("petite_couronne", "gpe800"):
            for T in (30, 45):
                for wn in ("residents", "jobs"):
                    a, b = h[f"current|{area}|{T}"][wn], h[f"gpe2031|{area}|{T}"][wn]
                    out[f"{area}_{wn}_{T}"] = {"current": a, "gpe2031": b, "gain": b - a}
    return out


def top_share(o: pd.DataFrame, col: str, flag: pd.Series, q: float = 0.1) -> dict:
    """Among the top ``q`` of origins by ``col`` (by count, and by residents), the share with ``flag``."""
    d = o.sort_values(col, ascending=False)
    n = int(round(len(d) * q))
    cw = d["pop"].cumsum() / d["pop"].sum()
    topw = d[cw <= q]
    return {"threshold": round(float(d[col].iloc[n - 1])), "share_origins": round(float(flag[d.index[:n]].mean()), 3),
            "share_residents": round(wmean(flag[topw.index], topw["pop"]), 3),
            "base_origins": round(float(flag.mean()), 3), "base_residents": round(wmean(flag, o["pop"]), 3)}


def via_paris(recs: list, o: pd.DataFrame, s: pd.DataFrame) -> dict:
    """Sample A: the share of the residents reached outside Paris whose median journey enters Paris
    (boards or alights a rail, metro or tram station in Paris, or a bus stop named after a gate)."""
    paris = set(s.loc[s["paris"], "key"]) | PARIS_EXTRA
    known = set(s["key"]) | PARIS_EXTRA

    def enters(j):
        for line, typ, a, b, *_ in j["legs"]:
            for nm in (a, b):
                k = norm(nm)
                if (typ != BUS and k in paris) or (typ == BUS and k.startswith("porte d")):
                    return True
        return False

    rows, unknown, tot = [], 0, 0
    for i, (r, wo) in enumerate(zip(recs, o["pop"])):
        if i % 8:  # sample A is meant for every 8th origin (an even spread); others that have one are left out
            continue
        for net in ("current", "l15s"):
            for j in r["A"].get(net, []):
                for x in j["legs"]:
                    if x[1] != BUS and x[0] != "15":
                        tot += 2
                        unknown += (norm(x[2]) not in known) + (norm(x[3]) not in known)
                rows.append((net, j["tt"], j["cls"], enters(j), wo, any(x[0] == "15" for x in j["legs"])))
    a = pd.DataFrame(rows, columns=["net", "tt", "cls", "via", "w", "l15"])
    out = {"sampled_journeys": len(a), "rail_stop_names_not_matched": round(unknown / max(tot, 1), 4)}
    for net in ("current", "l15s"):
        for T in (30, 35, 40):
            d = a[(a["net"] == net) & (a["tt"] <= T)]
            out[f"{net}_{T}_outside"] = round(wmean(d["via"], d["w"]), 4)
            for q, cn in ((CORRIDOR, "corridor"), (SIDEWAYS, "sideways")):
                e = d[d["cls"] == q]
                out[f"{net}_{T}_{cn}"] = round(wmean(e["via"], e["w"]), 4)
            if net == "l15s":
                e = d[d["l15"]]
                out[f"l15s_{T}_journeys_using_L15_that_enter_Paris"] = round(wmean(e["via"], e["w"]), 4)
    return out


def leg_text(j: dict) -> str:
    return " > ".join(f"{x[0]} ({x[2]} {x[4]} – {x[3]} {x[5]})" for x in j["legs"]) or "walk"


def analyse(maps: bool = False) -> None:
    from idf_transit import results

    o, x = build()
    reach, dest, names, recs = x["reach"], x["dest"], x["names"], x["recs"]
    g = grid()
    w = o["pop"]
    head: dict = {}
    # 0. the cached reach against l15_south_origins.py's
    ref = np.load(RES / "origins_reach.npz")["reach"]
    head["check_max_abs_diff_vs_origins_reach_npz"] = float(np.abs(reach[:, DEGS.index(15.0)] - ref).max())
    # 1. distribution over origins
    allo = summ(o)
    head["all"] = allo
    head["all_unweighted_share_gt50k_35"] = round(float((o["pop_sideways_35_gain"] > 50e3).mean()), 3)
    head["yardsticks"] = yardsticks()
    by_access = table(o, "access").sort_values("residents", ascending=False)
    by_band = table(o, "band")
    by_band = by_band.set_index("band").loc[[b for b in pd.unique(pd.cut(pd.Series(BANDS[:-1]), BANDS, right=False, labels=[f"{a}-{b if b < 3501 else 3500} m" for a, b in zip(BANDS, BANDS[1:])]).astype(str))]].reset_index()
    by_station = table(o, "station")
    by_commune = table(o, ["commune", "commune_name"]).sort_values("side35_gain", ascending=False)
    by_access_band = table(o.assign(band2=pd.cut(o["station_m"], [0, 1000, 2000, 3501], right=False,
                                                  labels=["0-1 km", "1-2 km", "2-3.5 km"]).astype(str)), ["access", "band2"])
    # 2. the S1 test
    bus_rer = o["access"] == "bus→RER/Transilien"
    strict = o["n_bus_rer"] == 5
    busdep = o["bus_then_rail"]
    s1 = {"bus_rer_origins": int(bus_rer.sum()), "bus_rer_residents": round(float(w[bus_rer].sum())),
          "bus_rer_strict_origins": int(strict.sum()), "bus_then_any_rail_origins": int(busdep.sum()),
          "bus_then_any_rail_residents": round(float(w[busdep].sum()))}
    y = head["yardsticks"]
    for T in (30, 35, 40):
        col = f"pop_sideways_{T}_gain"
        s1[f"top_decile_{T}_bus_rer"] = top_share(o, col, bus_rer)
        s1[f"top_decile_{T}_bus_then_any_rail"] = top_share(o, col, busdep)
        s1[f"top_decile_jobs_{T}_bus_rer"] = top_share(o, f"jobs_sideways_{T}_gain", bus_rer)
        s1[f"top_decile_{T}_within_1km_of_L15S"] = top_share(o, col, o["station_m"] < 1000)
        yk = y.get(f"petite_couronne_residents_{T}", {}).get("gain")
        for nm, f in (("bus_rer", bus_rer), ("bus_rer_strict", strict), ("bus_then_any_rail", busdep),
                      ("walk_rer", o["access"] == "walk→RER/Transilien"), ("walk_metro", o["access"] == "walk→metro"),
                      ("all", pd.Series(True, index=o.index))):
            d = o[f]
            s1[f"{nm}_{T}"] = {"gain_mean": round(wmean(d[col], d["pop"])), "gain_median": round(wquantile(d[col], d["pop"], .5)),
                               "gt50k": round(wmean(d[col] > 50e3, d["pop"]), 3), "gt100k": round(wmean(d[col] > 100e3, d["pop"]), 3),
                               "gt_pc_median_gpe_gain": None if yk is None else round(wmean(d[col] > yk, d["pop"]), 3),
                               "jobs_gain_mean": round(wmean(d[f"jobs_sideways_{T}_gain"], d["pop"]))}
    for T in (30, 35, 40):  # who is in the top decile, and stricter readings of "bus then RER"
        d = o.sort_values(f"pop_sideways_{T}_gain", ascending=False).head(int(round(len(o) * .1)))
        s1[f"top_decile_{T}_by_access"] = d["access"].value_counts().to_dict()
        s1[f"top_decile_{T}_median_station_m"] = float(d["station_m"].median())
    for nm, f in (("bus_rer", bus_rer), ("bus_rer_5of5", strict), ("bus_rer_and_rail_ge_1km", bus_rer & (o["rail_m"] >= 1000)),
                  ("bus_saves_ge_5min_to_chatelet", o["bus_saves_chatelet"] >= 5),
                  ("chatelet_journey_bus_then_rer", o["access_Châtelet"] == "bus→RER/Transilien"),
                  ("rail_ge_1km", o["rail_m"] >= 1000)):
        d = o[f]
        s1[f"variant_{nm}"] = {"origins": len(d), "residents": round(float(d["pop"].sum())),
                               "station_m": round(wmean(d["station_m"], d["pop"]))} | {
            f"gain{T}": round(wmean(d[f"pop_sideways_{T}_gain"], d["pop"])) for T in (30, 35, 40)} | {
            f"top_decile_{T}": top_share(o, f"pop_sideways_{T}_gain", f)["share_origins"] for T in (35, 40)}
    cut = pd.cut(o["l15_station_min_current"], [0, 8, 12, 16, 20, 25, 30, 999])
    s1["by_minutes_to_nearest_l15s_station_current"] = {
        str(k): {"origins": len(d), "bus_rer": int((d["access"] == "bus→RER/Transilien").sum()),
                 "gain35": round(wmean(d["pop_sideways_35_gain"], d["pop"])), "gain40": round(wmean(d["pop_sideways_40_gain"], d["pop"]))}
        for k, d in o.groupby(cut, observed=True)}
    head["s1"] = s1
    # 3. sensitivity to the definition of sideways
    sens = {}
    for T in (30, 35, 40):
        for nm in ("sideways10", "sideways", "sideways30", "outside"):
            col = f"pop_{nm}_{T}_gain"
            sens[f"{nm}_{T}"] = {"gain_mean": round(wmean(o[col], w)),
                                 "gain_bus_rer": round(wmean(o.loc[bus_rer, col], w[bus_rer])),
                                 "gain_walk_rer": round(wmean(o.loc[o["access"] == "walk→RER/Transilien", col], w[o["access"] == "walk→RER/Transilien"])),
                                 "spearman_with_15deg": round(float(o[col].corr(o[f"pop_sideways_{T}_gain"], method="spearman")), 3),
                                 "top_decile_bus_rer": top_share(o, col, bus_rer)["share_origins"],
                                 "gt50k": round(wmean(o[col] > 50e3, w), 3)}
    sens["share_of_reach_outside_paris_whose_journey_enters_paris"] = via_paris(recs, o, x["stations"])
    head["sensitivity"] = sens
    # 4. mechanism: how line 15 is reached
    lcols = [c for c in o.columns if c.startswith("l15_") and "→" in c or c == "l15_no L15"]
    has = o["n_newly_sampled"] > 0
    mech = {"origins_with_newly_reached_sideways_cells_at_40": int(has.sum())}
    for nm, f in (("all", has), ("bus_rer", has & bus_rer), ("walk_rer", has & (o["access"] == "walk→RER/Transilien")),
                  ("walk_metro", has & (o["access"] == "walk→metro")), ("bus_metro", has & (o["access"] == "bus→metro")),
                  ("gain35_gt50k", has & (o["pop_sideways_35_gain"] > 50e3)),
                  ("bus_rer_gain35_gt50k", has & bus_rer & (o["pop_sideways_35_gain"] > 50e3)),
                  ("beyond_1500m_gain40_gt100k", has & (o["station_m"] >= 1500) & (o["pop_sideways_40_gain"] > 100e3))):
        d = o[f]
        mech[nm] = {"origins": len(d)} | {c[4:]: round(wmean(d[c], d["pop"]), 3) for c in lcols}
    st = x["stations"]
    l15 = l15s_stations()
    lx, ly = np.array([xy(a, b) for a, b in zip(l15["lat"], l15["lon"])]).T
    dmin = np.hypot(st["x"].to_numpy()[:, None] - lx, st["y"].to_numpy()[:, None] - ly).min(1)
    inter = set(st.loc[dmin <= 400, "key"])
    o["rail_board_is_l15s_interchange"] = [norm(n) in inter for n in o["rail_board"]]
    for nm, f in (("bus_rer_gain35_gt50k", bus_rer & (o["pop_sideways_35_gain"] > 50e3)),
                  ("bus_rer_gain35_le50k", bus_rer & (o["pop_sideways_35_gain"] <= 50e3)),
                  ("bus_rer_gain40_gt100k", bus_rer & (o["pop_sideways_40_gain"] > 100e3)),
                  ("bus_rer_gain40_le100k", bus_rer & (o["pop_sideways_40_gain"] <= 100e3)),
                  ("bus_rer", bus_rer), ("walk_rer", o["access"] == "walk→RER/Transilien"), ("all", o["pop"] > 0)):
        d = o[f]
        if len(d):
            mech[f"profile_{nm}"] = {
                "origins": len(d), "residents": round(float(d["pop"].sum())),
                "station_m": round(wmean(d["station_m"], d["pop"])), "rail_m": round(wmean(d["rail_m"], d["pop"])),
                "min_to_nearest_l15s_station_current": round(wmean(d["l15_station_min_current"], d["pop"]), 1),
                "chatelet_min_current": round(wmean(d["chatelet_current"], d["pop"]), 1),
                "paris_rail_boarded_at_l15s_interchange": round(wmean(d["rail_board_is_l15s_interchange"], d["pop"]), 3),
                "side35_current": round(wmean(d["pop_sideways_35_current"], d["pop"])),
                "side35_gain": round(wmean(d["pop_sideways_35_gain"], d["pop"])),
                "side40_gain": round(wmean(d["pop_sideways_40_gain"], d["pop"]))}
    head["mechanism"] = mech
    # 5. radial lines: origins that walk to an RER, by line
    wr = o[o["access"] == "walk→RER/Transilien"]
    radial = []
    for (line, sta), d in wr.groupby(["rail_line", "rail_board"]):
        if len(d) >= 3:
            radial.append({"line": line, "boards_at": sta, "origins": len(d), "residents": round(float(d["pop"].sum())),
                           "station_m": round(wmean(d["station_m"], d["pop"])),
                           "side35_gain": round(wmean(d["pop_sideways_35_gain"], d["pop"])),
                           "side40_gain": round(wmean(d["pop_sideways_40_gain"], d["pop"])),
                           "side40_jobs_gain": round(wmean(d["jobs_sideways_40_gain"], d["pop"])),
                           "rail_to_l15": round(wmean(d["l15_RER/Transilien→L15"].fillna(0), d["pop"]), 2),
                           "walk_to_l15": round(wmean(d["l15_walk→L15"].fillna(0), d["pop"]), 2),
                           "bus_to_l15": round(wmean(d["l15_bus→L15"].fillna(0), d["pop"]), 2)})
    radial = pd.DataFrame(radial).sort_values("side40_gain", ascending=False)
    far = o[(o["station_m"] >= 1500) & ((o["pop_sideways_35_gain"] > 50e3) | (o["pop_sideways_40_gain"] > 100e3))]
    head["far_gainers"] = {"origins_beyond_1500m": int((o["station_m"] >= 1500).sum()),
                           "with_gain35_gt50k": int(((o["station_m"] >= 1500) & (o["pop_sideways_35_gain"] > 50e3)).sum()),
                           "with_gain40_gt100k": int(((o["station_m"] >= 1500) & (o["pop_sideways_40_gain"] > 100e3)).sum())}
    # 6. what sideways opens: destination communes entering the 35 / 40 min set, by commune of origin
    com = x["communes"]
    opens = []
    gain_d = dest[:, 1] - dest[:, 0]  # origin, T, pop|jobs, commune
    for (code, nm), d in o.groupby(["commune", "commune_name"]):
        if len(d) < 4:
            continue
        ww = d["pop"].to_numpy()[:, None]
        for ti, T in enumerate(T_DEST):
            for wi, wn in enumerate(("residents", "jobs")):
                m = (gain_d[d.index, ti, wi] * ww).sum(0) / ww.sum()
                for i in np.argsort(-m)[:8]:
                    if m[i] >= 500:
                        opens.append({"origin_commune": nm, "T": T, "what": wn, "destination_commune": names.get(com[i], com[i]),
                                      "newly_reached": round(float(m[i])),
                                      "already_reached_current": round(float((dest[d.index, 0, ti, wi, i] * ww[:, 0]).sum() / ww.sum()))})
    opens = pd.DataFrame(opens)
    ww = w.to_numpy()[:, None]
    for ti, T in enumerate(T_DEST):
        for wi, wn in enumerate(("residents", "jobs")):
            m = (gain_d[:, ti, wi] * ww).sum(0) / ww.sum()
            head[f"opens_{wn}_{T}_all_origins"] = {names.get(com[i], com[i]): round(float(m[i])) for i in np.argsort(-m)[:12]}
    # 7. top gainers and examples
    keep = ["cell", "lat", "lon", "commune_name", "first_stop", "pop", "station", "station_m", "rail_station", "rail_m",
            "access", "n_bus_rer", "chatelet_current", "chatelet_l15s", "chatelet_journey", "pop_sideways_35_current",
            "pop_sideways_35_l15s", "pop_sideways_35_gain", "pop_sideways_40_current", "pop_sideways_40_l15s",
            "pop_sideways_40_gain", "jobs_sideways_35_gain", "jobs_sideways_40_gain", "pop_paris_35_current",
            "l15_board", "l15_walk→L15", "l15_bus→L15", "l15_station_min_current"]
    top = o.sort_values("pop_sideways_35_gain", ascending=False).head(30)[keep]
    comcell = g["commune"].to_numpy().astype(str)

    def example(i: int) -> dict:
        r, rec = o.loc[i], recs[i]
        b = sorted(rec["B"], key=lambda j: j["tt"])
        ex = [{"to": names.get(comcell[j["cell"]], ""), "cell": j["cell"], "minutes_l15s": j["tt"], "minutes_current": j["tt_cur"],
               "legs": leg_text(j)} for j in (b[:: max(len(b) // 3, 1)][:3] if b else [])]
        return {k: (r[k].item() if hasattr(r[k], "item") else r[k]) for k in keep} | {
            "paris_journeys_current": {t: f"{j['min']} min: {leg_text(j)}" for t, j in rec["paris"].items()},
            "sideways_journeys_l15s": ex}

    br = o[bus_rer].sort_values("pop_sideways_35_gain", ascending=False)
    hi = br.groupby("commune_name", sort=False).head(2).head(10).index
    lo = br[br["pop_sideways_40_gain"] < 20e3].sort_values("pop", ascending=False).groupby("commune_name", sort=False).head(2).head(8).index
    examples = {"bus_rer_large_gain": [example(i) for i in hi], "bus_rer_small_gain": [example(i) for i in lo],
                "top_gainers": [example(i) for i in top.index[:5]],
                "far_gainers": [example(i) for i in far.sort_values("pop_sideways_40_gain", ascending=False).groupby("commune_name", sort=False).head(2).head(8).index]}
    # write
    RES.mkdir(parents=True, exist_ok=True)
    o.round(3).to_csv(RES / "sideways_origins.csv", index=False)
    by_access.to_csv(RES / "sideways_by_access.csv", index=False)
    by_access_band.to_csv(RES / "sideways_by_access_band.csv", index=False)
    by_band.to_csv(RES / "sideways_by_band.csv", index=False)
    by_station.to_csv(RES / "sideways_by_station.csv", index=False)
    by_commune.to_csv(RES / "sideways_by_commune.csv", index=False)
    radial.to_csv(RES / "sideways_radial.csv", index=False)
    opens.to_csv(RES / "sideways_opens.csv", index=False)
    top.round(2).to_csv(RES / "sideways_top.csv", index=False)
    (RES / "sideways_examples.json").write_text(json.dumps(examples, ensure_ascii=False, indent=1, default=float))
    results.record("l15_south/sideways", head, networks="current,l15s,gpe2031")
    print(json.dumps(head, ensure_ascii=False, indent=1, default=float))
    if maps:
        draw_maps(o)


def draw_maps(o: pd.DataFrame) -> None:
    """Two maps of the origins (outputs/l15_south_sideways/): by access type, by sideways gain."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D

    st = l15s_stations()
    sx, sy = np.array([xy(a, b) for a, b in zip(st["lat"], st["lon"])]).T / 1000
    ox, oy = np.array([xy(a, b) for a, b in zip(o["lat"], o["lon"])]).T / 1000
    cats = {"walk→RER/Transilien": "#257de0", "bus→RER/Transilien": "#f47230", "walk→metro": "#00b894",
            "bus→metro": "#f2a600", "walk→tram": "#ee7fac", "bus→tram": "#008a17", "mixed": "#6a4ce2"}
    ramp = ["#e7e7e7", "#cce3fd", "#84b9f3", "#338ced", "#1757ac", "#0e3d7e"]
    edges = [10e3, 25e3, 50e3, 100e3, 200e3]
    labels = ["< 10k", "10–25k", "25–50k", "50–100k", "100–200k", "> 200k"]

    def frame(ax, title):
        ax.scatter(sx, sy, s=70, facecolors="none", edgecolors="#191919", linewidths=1.4, zorder=5)
        for i, (a, b, n) in enumerate(zip(sx, sy, st["name"])):
            ax.annotate(n.replace("Villejuif Institut Gustave Roussy", "Villejuif IGR"), (a, b), xytext=(0, 9 if i % 2 else -15),
                        textcoords="offset points", ha="center", fontsize=6.5, color="#191919", zorder=6)
        ax.plot(sx, sy, color="#191919", lw=0.8, zorder=4)
        ax.set_aspect("equal")
        ax.set_xticks([]), ax.set_yticks([])
        for sp in ax.spines.values():
            sp.set_visible(False)
        ax.set_title(title, loc="left", fontsize=11, color="#191919")

    fig, axes = plt.subplots(3, 1, figsize=(15, 19), facecolor="white")
    ax = axes[0]
    for k, c in cats.items():
        f = o["access"] == k
        ax.scatter(ox[f], oy[f], s=16, color=c, marker="s", linewidths=0)
    f = ~o["access"].isin(cats)
    ax.scatter(ox[f], oy[f], s=16, color="#9c9c9c", marker="s", linewidths=0)
    ax.legend(handles=[Line2D([], [], marker="s", ls="", color=c, label=f"{k} ({(o['access'] == k).sum()})") for k, c in cats.items()]
              + [Line2D([], [], marker="s", ls="", color="#9c9c9c", label=f"other ({f.sum()})")],
              loc="upper left", fontsize=8, frameon=False, ncol=2)
    frame(ax, "How the median journeys to five Paris targets start, current network (943 origins; rings: Line 15 South stations)")
    for ax, T in zip(axes[1:], (35, 40)):
        b = np.digitize(o[f"pop_sideways_{T}_gain"], edges)
        for i in range(6):
            ax.scatter(ox[b == i], oy[b == i], s=16, color=ramp[i], marker="s", linewidths=0)
        ax.legend(handles=[Line2D([], [], marker="s", ls="", color=ramp[i], label=f"{labels[i]} ({(b == i).sum()})") for i in range(6)],
                  loc="upper left", fontsize=8, frameon=False, ncol=3, title="residents", title_fontsize=8)
        frame(ax, f"Residents newly reached sideways within {T} min, current → l15s")
    fig.tight_layout()
    fig.savefig(CACHE / "sideways_maps.png", dpi=110)
    print("wrote", CACHE / "sideways_maps.png")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--collect", action="store_true", help="collect again from the live server")
    ap.add_argument("--samples", choices=["priority", "all"], help="collect (more of) the journey samples")
    ap.add_argument("--sample-minutes", type=float, default=1e9, help="stop sampling after this many minutes")
    ap.add_argument("--maps", action="store_true")
    a = ap.parse_args()
    if a.collect or not (CACHE / "cache.npz").exists():
        collect()
    if a.samples:
        collect_samples(a.samples, minutes=a.sample_minutes)
    analyse(a.maps)


if __name__ == "__main__":
    main()
