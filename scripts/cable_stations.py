"""The Câble C1's stations: above ground, from OpenStreetMap (results/depth/README.md).

    uv run python scripts/cable_stations.py

The aerial lift's stations (aerialway=station, network "Téléphérique d'Île-de-France") with their OSM tags that
bear on height: building height and its source (planning permits), layer. The boarding floor is inside the station
building, so the building's height is an upper bound on the boarding height, not the boarding height. Writes
results/depth/cable_c1.csv. Heights above ground are negative depths in the other tables; here they stay as tagged.
"""

from __future__ import annotations

import pandas as pd

from idf_transit.config import RAW, ROOT

PBF = RAW / "osm" / "ile-de-france-latest.osm.pbf"


def main():
    import osmium

    rows = []
    for o in osmium.FileProcessor(str(PBF), osmium.osm.NODE | osmium.osm.WAY):
        t = o.tags
        if t.get("aerialway") == "station" and t.get("network") == "Téléphérique d'Île-de-France":
            rows.append(dict(station=t.get("name", ""), osm=f"{'node' if o.is_node() else 'way'}/{o.id}",
                             building_height_m=t.get("height", ""), height_source=t.get("source:height", ""),
                             layer=t.get("layer", ""), level=t.get("level", ""), wheelchair=t.get("wheelchair", "")))
    c = pd.DataFrame(rows).sort_values("station")
    c.to_csv(ROOT / "results" / "depth" / "cable_c1.csv", index=False)
    print(c.to_string(index=False))


if __name__ == "__main__":
    main()
