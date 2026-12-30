"""Record PRIM's whole-network real-time feed (SIRI Lite EstimatedTimetable), one raw answer every few minutes.

    uv run python scripts/record_realtime.py --once                                  # one request, now
    uv run python scripts/record_realtime.py --date 2026-12-22 --start 07:00 --end 11:00 [--every 120]
    uv run python scripts/record_realtime.py --date 2027-01-04 2027-01-05 --start 04:30 --end 02:30 --budget 700

An --end before --start is on the next day. With several dates, it records today's if it is one of them, and else stops:
one command for a daily job. Started late or again, it goes on from the next slot. A day is a service day, until 04:00:
its files and log stay in its folder, hours counted past 24 (253000.json.gz is 01:30 the next morning).

Ticket #61: IDFM publishes the feed but no history of it was found, so real times have to be recorded. The answers
are kept as received (gzip), one file per request in data/realtime/<date>/HHMMSS.json.gz, out of git. log.csv, beside
them, has a line per request, failures included: a gap in the recording must not be read as missing vehicles.

The times are PRIM's predictions, not observations: the last one before a vehicle passes stands for its real time.

The quota is shared: --budget caps the requests of a service day, those already in its log included, a failed request is not retried before the next slot, and
the run stops on a 401, 403 or 429. The key is sent as a header and never logged.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import gzip
import sys
import time
from zoneinfo import ZoneInfo

import requests

from idf_transit import prim
from idf_transit.config import ROOT

URL = "https://prim.iledefrance-mobilites.fr/marketplace/estimated-timetable"
OUT = ROOT / "data/realtime"
PARIS = ZoneInfo("Europe/Paris")
FIELDS = ["asked_at", "status", "seconds", "bytes", "file", "quota_headers", "error"]
STOP = {401, 403, 429}


def service_day(now: dt.datetime) -> dt.date:
    return (now.replace(tzinfo=None) - dt.timedelta(hours=4)).date()


def sent_already(day: dt.date) -> int:
    log = OUT / f"{day}/log.csv"
    if not log.exists():
        return 0
    with log.open(newline="") as f:
        return sum(1 for _ in csv.DictReader(f))


def fetch(key: str) -> int | None:
    """One request, saved and logged. Its HTTP status, None if it got no answer."""
    asked = dt.datetime.now(PARIS)
    day = service_day(asked)
    hour = asked.hour + 24 * (asked.date() - day).days
    folder = OUT / f"{day}"
    folder.mkdir(parents=True, exist_ok=True)
    row = dict.fromkeys(FIELDS, "") | {"asked_at": asked.isoformat(timespec="seconds")}
    status, t0 = None, time.monotonic()
    try:
        r = requests.get(URL, params={"LineRef": "ALL"}, headers={"apiKey": key, "Accept": "application/json"},
                         timeout=(10, 60))
        status = r.status_code
        row |= {"status": status, "bytes": len(r.content),
                "quota_headers": "; ".join(f"{k}={v}" for k, v in r.headers.items()
                                           if "quota" in k.lower() or "ratelimit" in k.lower().replace("-", ""))}
        if r.ok:
            path = folder / f"{hour:02d}{asked:%M%S}.json.gz"
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(gzip.compress(r.content, 6))
            tmp.replace(path)  # a file under its final name is always whole
            row["file"] = path.name
        else:
            row["error"] = r.text[:200].replace("\n", " ")
    except (requests.RequestException, OSError) as e:
        row["error"] = f"{type(e).__name__}: {e}"[:200]
    row["seconds"] = round(time.monotonic() - t0, 1)
    log = folder / "log.csv"
    new = not log.exists()
    with log.open("a", newline="") as f:
        w = csv.DictWriter(f, FIELDS)
        if new:
            w.writeheader()
        w.writerow(row)
    print(*(f"{k}={v}" for k, v in row.items() if v != ""), flush=True)
    return status


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--once", action="store_true")
    p.add_argument("--date", type=dt.date.fromisoformat, nargs="+")
    p.add_argument("--start", type=dt.time.fromisoformat, default=dt.time(7))
    p.add_argument("--end", type=dt.time.fromisoformat, default=dt.time(11))
    p.add_argument("--every", type=int, default=120, help="seconds between requests")
    p.add_argument("--budget", type=int, default=130, help="most requests for the service day")
    a = p.parse_args()
    key = prim.api_key()
    if not key:
        sys.exit("PRIM_API_KEY not set")
    if a.once:
        sys.exit(0 if fetch(key) == 200 else 1)
    if not a.date:
        p.error("--date is needed, or --once")
    if a.every < 60:
        p.error("--every: 60 s at least")
    day = a.date[0]
    if len(a.date) > 1 and (day := service_day(dt.datetime.now(PARIS))) not in a.date:
        print(f"{day}: not a day to record", flush=True)
        return
    start = dt.datetime.combine(day, a.start, PARIS).timestamp()
    end = dt.datetime.combine(day + dt.timedelta(days=a.end <= a.start), a.end, PARIS).timestamp()
    sent = sent_already(day)
    print(f"recording {day} {a.start}-{a.end}, every {a.every} s, {a.budget} requests at most, {sent} sent", flush=True)
    while sent < a.budget:
        now = time.time()
        slot = start if now <= start else start + a.every * -(-(now - start) // a.every)
        if slot > end:
            break
        while (left := slot - time.time()) > 0:  # short sleeps: the wall clock stays right after a system sleep
            time.sleep(min(left, 20))
        if time.time() - slot > a.every:  # the machine slept through the slot
            continue
        sent += 1
        if (status := fetch(key)) in STOP:
            sys.exit(f"stopped on HTTP {status}")
    print(f"done: {sent} requests", flush=True)


if __name__ == "__main__":
    main()
