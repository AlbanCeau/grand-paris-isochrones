"""PRIM's traffic messages, and the works on rail lines the day the model runs on (corrections/works/<day>.csv).

    uv run python scripts/prim_messages.py --fetch   # one PRIM request (shared quota: ask first), saved in data/prim_messages/
    uv run python scripts/prim_messages.py           # the map's day's works from the last answer saved by then, no request
    uv run python scripts/prim_messages.py --day 2027-01-05

Source: IDFM, PRIM, "Messages Info Trafic - Requête globale" (disruptions_bulk). A row is one message on one line with
its hours on the service day, 4:00 to 4:00.
"""

import argparse
import csv
import datetime as dt
import json

import requests

from idf_transit import prim
from idf_transit.config import DATA
from idf_transit import full_timetable as ft

URL = "https://prim.iledefrance-mobilites.fr/marketplace/disruptions_bulk/disruptions/v2"
OUT = DATA / "prim_messages"
RAIL = {"LocalTrain", "RapidTransit", "Metro", "Tramway"}


def works(messages: dict, day: dt.date) -> list[dict]:
    """The works on rail lines during the service day ``day``."""
    start = f"{day:%Y%m%d}T040000"
    end = f"{day + dt.timedelta(1):%Y%m%d}T040000"
    by_id = {d["id"]: d for d in messages["disruptions"]}
    rows = []
    for line in messages["lines"]:
        if line["mode"] not in RAIL:
            continue
        for i in sorted({i for o in line["impactedObjects"] for i in o["disruptionIds"]}):
            d = by_id.get(i)
            if not d or d["cause"] != "TRAVAUX":
                continue
            for p in d["applicationPeriods"]:
                if p["begin"] < end and p["end"] > start:
                    rows.append({"route_id": line["id"].removeprefix("line:"), "line": line["shortName"], "mode": line["mode"],
                                 "begin": p["begin"], "end": p["end"], "title": " ".join(d["title"].split()),
                                 "message_id": i, "updated": d["lastUpdate"]})
    return sorted(rows, key=lambda r: (r["mode"], r["line"], r["begin"], r["message_id"]))


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--fetch", action="store_true", help="ask PRIM (one request)")
    p.add_argument("--day", type=dt.date.fromisoformat, default=ft.DAY, help="default: the map's day (network.map_day)")
    a = p.parse_args()
    if a.fetch:
        r = requests.get(URL, headers={"apiKey": prim.api_key(), "Accept": "application/json"}, timeout=60)
        r.raise_for_status()
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / f"{dt.datetime.now():%Y-%m-%d_%H%M}.json").write_bytes(r.content)
    # the last answer saved on or before the day: it announces that day's works (a later one may have dropped them)
    saved = [f for f in sorted(OUT.glob("*.json")) if f.name[:10] <= f"{a.day}"]
    if not saved:
        raise SystemExit(f"No PRIM answer saved on or before {a.day} in {OUT}: --fetch asks PRIM (one request, ask first)")
    last, out = saved[-1], ft.days(a.day)["WORKS"]
    rows = works(json.loads(last.read_text()), a.day)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="") as f:
        w = csv.DictWriter(f, ["route_id", "line", "mode", "begin", "end", "title", "message_id", "updated"], lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    print(f"{len(rows)} works on {a.day} from {last.name}: {out}")


if __name__ == "__main__":
    main()
