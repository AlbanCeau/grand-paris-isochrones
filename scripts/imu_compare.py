"""Our jobs-within-X-minutes against Salat & Bourdic, "L'économie spatiale du Grand Paris"
(Institut des Morphologies Urbaines, 2015; bibliography/Rapport-GP-VOLUME-1/2.pdf).

    uv run python scripts/imu_compare.py [--time 08:00] [--record imu]

Their figures: the text (Opéra, Pont Cardinet, Saint-Denis Pleyel, Sevran-Beaudottes) and the bar
chart of jobs within 30 min per Grand Paris station, 2015 and 2030 (vol. 2 p. 94, read off the PDF's
vector bars: ±0.5% of the axis). Ours: door-to-door minutes from the station (the GPE station's
point, else the current station's), median over the departure window, on "current" (their 2015
plus line 14 south, 4, 11, 12 extensions, tram lines since) and "gpe2031" (their 2030 had 14, 15
south/east/west and 16, plus 1 and 10 extensions; ours adds 17 and 18, not 1 and 10).
"""

from __future__ import annotations

import argparse
import zipfile
import csv
import io

import numpy as np

from idf_transit import results
from idf_transit.config import PROCESSED
from idf_transit.layers import load_stations
from idf_transit.live import LiveEngine

# station: (their 2015, their 2030), jobs within 30 min (vol. 2 p. 94 bar chart)
CHART = {
    "Saint-Denis Pleyel": (636993, 1784372), "Mairie de Saint-Ouen": (985163, 1657765),
    "Saint Ouen RER": (981207, 1717112), "Porte de Clichy": (1368942, 1768546),
    "Pont Cardinet": (1558852, 1887240), "Maison Blanche - Paris XIIIe": (906034, 1091988),
    "Kremlin-Bicetre Hopital": (296736, 961424), "Villejuif Institut G Roussy": (98912, 1076162),
    "Chevilly Trois Communes": (83086, 577646), "M.I.N - Porte de Thiais": (94955, 363996),
    "Pont de Rungis": (90999, 292779), "Pont de Sevres": (387735, 1107814), "Issy RER": (387735, 771513),
    "Fort d Issy Vanves Clamart": (636993, 1012858), "Chatillon Montrouge": (795252, 1044510),
    "Bagneux-M4": (237389, 795252), "Arcueil-Cachan": (838773, 1044510),
    "Villejuif Louis Aragon": (324431, 830861), "Vitry Centre": (146390, 712166),
    "Les Ardoines": (280910, 755687), "Le Vert de Maisons": (122651, 1234421),
    "Creteil l Echat": (249258, 597428), "Saint-Maur Creteil": (272997, 549950),
    "Champigny centre": (39565, 443126), "Bry Villiers Champigny": (23739, 217606),
    "Noisy Champs": (94955, 170129), "Le Perreux-Nogent": (154303, 510386),
    "Val de Fontenay": (1111770, 1254204), "Rosny-Bois Perrier": (621167, 941642),
    "Bondy": (257171, 447082), "Pont de Bondy": (154303, 731949), "Bobigny P Picasso": (332344, 771513),
    "Drancy-Bobigny": (146390, 775470), "Fort d'Aubervilliers": (522255, 1016815),
    "Mairie d'Aubervilliers": (229476, 1273986), "Stade De France": (909990, 1673591),
    "Les Gresillons": (704253, 1440158), "Les Agnettes": (656775, 1297725),
    "Bois-Colombes": (739861, 1341246), "Becon-les-Bruyeres": (1266073, 1503462),
    "La Defense": (1475767, 1713155), "Nanterre": (193867, 1277943),
    "Nanterre La Boule": (356083, 1163205), "Rueil Suresnes Mont-Valerien": (233432, 1012858),
    "Saint-Cloud Transilien": (787339, 1064293), "Chelles": (43521, 94955),
    "Clichy-Montfermeil": (11869, 39565), "Sevran-Livry": (35608, 59347),
    "Sevran-Beaudottes": (75173, 166172), "Aulnay": (11869, 201780), "Le Blanc-Mesnil": (19782, 360040),
    "Le Bourget RER B": (522255, 862512), "La Courneuve - Six routes": (193867, 894164),
}
LINE = {**{k: "14" for k in list(CHART)[:11]}, **{k: "16" for k in list(CHART)[-8:-1]},
        "La Courneuve - Six routes": "16"}
for k in CHART:
    LINE.setdefault(k, "15")

# their name -> GPE station name (gpe2031 stops.txt), else the current station's name
GPE_NAME = {
    "Saint-Denis Pleyel": "Saint-Denis Pleyel", "Pont de Sevres": "Pont de Sèvres", "Issy RER": "Issy RER",
    "Fort d Issy Vanves Clamart": "Fort d'Issy - Vanves - Clamart", "Chatillon Montrouge": "Châtillon - Montrouge",
    "Bagneux-M4": "Bagneux", "Arcueil-Cachan": "Arcueil - Cachan",
    "Villejuif Institut G Roussy": "Villejuif Institut Gustave Roussy", "Villejuif Louis Aragon": "Villejuif Louis Aragon",
    "Vitry Centre": "Vitry Centre", "Les Ardoines": "Les Ardoines", "Le Vert de Maisons": "Le Vert de Maisons",
    "Creteil l Echat": "Créteil L'Echat", "Saint-Maur Creteil": "Saint-Maur - Créteil",
    "Champigny centre": "Champigny Centre", "Bry Villiers Champigny": "Bry - Villiers - Champigny",
    "Noisy Champs": "Noisy - Champs", "Le Perreux-Nogent": "Nogent - Le Perreux", "Val de Fontenay": "Val de Fontenay",
    "Rosny-Bois Perrier": "Rosny Bois-Perrier", "Bondy": "Bondy", "Pont de Bondy": "Pont de Bondy",
    "Bobigny P Picasso": "Bobigny Pablo Picasso", "Drancy-Bobigny": "Drancy - Bobigny",
    "Fort d'Aubervilliers": "Fort d'Aubervilliers", "Mairie d'Aubervilliers": "Mairie d'Aubervilliers",
    "Stade De France": "Stade de France", "Les Gresillons": "Les Grésillons", "Les Agnettes": "Les Agnettes",
    "Bois-Colombes": "Bois-Colombes", "Becon-les-Bruyeres": "Bécon-les-Bruyères", "La Defense": "La Défense",
    "Nanterre": "Nanterre La Folie", "Nanterre La Boule": "Nanterre La Boule",
    "Rueil Suresnes Mont-Valerien": "Rueil - Suresnes Mont-Valérien", "Saint-Cloud Transilien": "Saint-Cloud",
    "Chelles": "Chelles", "Clichy-Montfermeil": "Clichy - Montfermeil", "Sevran-Livry": "Sevran - Livry",
    "Sevran-Beaudottes": "Sevran - Beaudottes", "Aulnay": "Aulnay", "Le Blanc-Mesnil": "Le Blanc-Mesnil",
    "Le Bourget RER B": "Le Bourget RER", "La Courneuve - Six routes": "La Courneuve Six Routes",
}
CURRENT_NAME = {
    "Mairie de Saint-Ouen": "Mairie de Saint-Ouen", "Saint Ouen RER": "Saint-Ouen", "Porte de Clichy": "Porte de Clichy",
    "Pont Cardinet": "Pont Cardinet", "Maison Blanche - Paris XIIIe": "Maison Blanche",
    "Kremlin-Bicetre Hopital": "Hôpital Bicêtre", "Chevilly Trois Communes": "L'Haÿ-les-Roses",
    "M.I.N - Porte de Thiais": "Chevilly-Larue (Marché International)", "Pont de Rungis": "Thiais - Orly (Pont de Rungis)",
}

# the text's figures: (place, lat, lon, minutes, their jobs, year)
OPERA = (48.8710, 2.3320)  # Auber-Opéra
TEXT = [
    ("Opéra", *OPERA, 20, 1_000_000, 2015), ("Opéra", *OPERA, 30, 2_150_000, 2015),
    ("Opéra", *OPERA, 45, 3_220_000, 2015),
]


def gpe_stations() -> dict[str, tuple[float, float]]:
    z = PROCESSED / "scenarios" / "gpe2031-v4" / "gpe2031-v4-gtfs.zip"
    with zipfile.ZipFile(z) as f:
        rows = csv.DictReader(io.TextIOWrapper(f.open("stops.txt"), "utf-8-sig"))
        return {r["stop_name"]: (float(r["stop_lat"]), float(r["stop_lon"])) for r in rows
                if r["stop_id"].startswith("GPE:") and r["location_type"] == "1"}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--time", default="08:00")
    ap.add_argument("--record", help="results/access/<NAME>.json")
    a = ap.parse_args(argv)

    gpe = gpe_stations()
    cur = {r.name: (r.geometry.y, r.geometry.x) for r in load_stations().to_crs("EPSG:4326").itertuples()}
    where = {k: gpe[v] for k, v in GPE_NAME.items()} | {k: cur[v] for k, v in CURRENT_NAME.items()}
    eng = LiveEngine()

    def reach(scen, lat, lon):
        m, _, _ = eng.minutes(scen, lat, lon, a.time)
        ok = m <= 120
        return np.bincount(m[ok], weights=eng.jobs[ok], minlength=121).cumsum()

    out = {"time": a.time, "jobs_total": float(eng.jobs.sum()), "text": [], "stations": []}
    print(f"our jobs in the grid: {eng.jobs.sum() / 1e6:.2f} M")
    print("\n-- the text's figures (their 2015 vs our current)")
    for name, lat, lon, mins, theirs, _ in TEXT:
        ours = reach("current", lat, lon)[mins]
        out["text"].append({"place": name, "minutes": mins, "theirs": theirs, "ours": float(ours)})
        print(f"{name:20s} {mins:2d} min  theirs {theirs / 1e6:5.2f} M  ours {ours / 1e6:5.2f} M  ({ours / theirs - 1:+.0%})")
    for name in ("Pont Cardinet", "Saint-Denis Pleyel", "Sevran-Beaudottes"):
        r = reach("current", *where[name])
        print(f"{name:20s} 30/45 min: ours {r[30] / 1e6:.2f} / {r[45] / 1e6:.2f} M")

    print("\n-- jobs within 30 min per station (their 2015 / 2030 vs our current / gpe2031)")
    print(f"{'station':30s} {'line':>4s} {'IMU15':>7s} {'cur':>7s} {'IMU30':>7s} {'gpe31':>7s}  {'gain them':>9s} {'gain us':>8s}")
    for name, (t15, t30) in CHART.items():
        c, g = reach("current", *where[name])[30], reach("gpe2031", *where[name])[30]
        out["stations"].append({"station": name, "line": LINE[name], "imu2015": t15, "imu2030": t30,
                                "current": float(c), "gpe2031": float(g), "lat": where[name][0], "lon": where[name][1]})
        print(f"{name:30s} {LINE[name]:>4s} {t15 / 1e3:7.0f} {c / 1e3:7.0f} {t30 / 1e3:7.0f} {g / 1e3:7.0f}"
              f"  {(t30 - t15) / 1e3:+9.0f} {(g - c) / 1e3:+8.0f}")
    s = out["stations"]
    for key_t, key_o in (("imu2015", "current"), ("imu2030", "gpe2031")):
        t = np.array([x[key_t] for x in s]); o = np.array([x[key_o] for x in s])
        r = np.corrcoef(np.log(t), np.log(o))[0, 1]
        print(f"{key_t} vs {key_o}: median ratio ours/theirs {np.median(o / t):.2f}, sum {o.sum() / t.sum():.2f}, "
              f"log correlation {r:.2f}")
    t = np.array([x["imu2030"] - x["imu2015"] for x in s]); o = np.array([x["gpe2031"] - x["current"] for x in s])
    print(f"gain 2015→2030 vs current→gpe2031: sum theirs {t.sum() / 1e6:.1f} M, ours {o.sum() / 1e6:.1f} M, "
          f"correlation {np.corrcoef(t, o)[0, 1]:.2f}")
    if a.record:
        print(f"✓ {results.record(f'access/{a.record}', out)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
