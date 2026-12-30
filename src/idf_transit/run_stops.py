"""The stops and change times of every run kept, once for all runs: data/runs/stops.zip (scripts/matrix_runs.py).

The maintainer (2026-12-29): "What about a master database of stop locations, that's common to all runs and gets mutated between
runs as needed? The mutation should be tiny, and the master file shared across all runs."

A network's files name its stops by number. When IDFM adds or removes a few stops the numbers shift, and files that say the same
thing are other files. Here a stop goes by its id, and a row is written once, with the runs and networks it is in:

- ``stops.csv``: a stop's id, name, position, station, accessibility (GTFS wheelchair_boarding) and the modes that serve it, ours
  included (the Grand Paris Express, the platforms split by line);
- ``changes/``: the time from a stop to another (from, to: a stop's rank among the ids of stops.csv, in order of appearance;
  mm: the walk in millimetres, as the networks have it);
- ``stations.csv``: the stations the empty cells near one are found from (allpairs.rail_near), those of 2031 with the mode "gpe";
- ``sets.json``: what the column ``in`` means: per network, the first and last run a row is in, several times if it came back;
- ``versions.json``: every run's networks in order, with the SHA-256 of the files this one makes of them.

Nothing is ever changed or taken out: a stop that moves gets a new row, and the runs of the old one end. The networks' own order
isn't written: it is the order of the ids. ``files`` makes a network's files again, byte for byte: ``write`` checks them all
against their SHA-256 before the new file takes the place of the old one.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import zipfile
from pathlib import Path

import numpy as np

STOP = ("stop", "name", "lat", "lon", "station", "wheelchair", "modes")
STATION = ("name", "lat", "lon", "modes")
STATIONS = "stations"  # where a run's stations are written, beside its networks
BITS = 20, 24  # of a stop's number and of a time, in a change's code
COLUMNS = ("from", "to", "mm", "in")


def npy(a: np.ndarray) -> bytes:
    f = io.BytesIO()
    np.save(f, a, allow_pickle=a.dtype == object)
    return f.getvalue()


def sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


class Rows:
    """What says which versions each row of a table is in: rows of the same versions share a set."""

    def __init__(self, sets: list[frozenset[int]] | None = None, of: np.ndarray | None = None):
        self.sets, self.of = sets or [], np.empty(0, np.int32) if of is None else of

    def add(self, version: int, here: np.ndarray, new: int) -> None:
        """A version, in the rows ``here`` (one bool per row) and ``new`` more after them."""
        keys, of = np.unique(self.of.astype(np.int64) * 2 + here, return_inverse=True)
        self.sets = [self.sets[k // 2] | ({version} if k % 2 else set()) for k in keys.tolist()] + [frozenset([version])] * (new > 0)
        self.of = np.r_[of, np.full(new, len(keys))].astype(np.int32)

    def of_version(self, version: int) -> np.ndarray:
        return np.flatnonzero(np.array([version in s for s in self.sets], bool)[self.of]) if len(self.of) else np.empty(0, np.int64)


class Stops:
    def __init__(self):
        self.versions: list[dict] = []  # {"run", "network", "makes": {file: its SHA-256}}
        self.stops: dict[tuple, int] = {}  # a row of STOP -> its place
        self.stations: dict[tuple, int] = {}
        self.number: dict[str, int] = {}  # a stop's id -> its rank
        self.changes = np.empty(0, np.uint64)  # coded: from, to, mm. Ascending
        self.rows = {k: Rows() for k in ("stops", "changes", "stations")}

    # ---- a run's networks ---------------------------------------------------
    def version(self, run: str, network: str) -> int | None:
        return next((i for i, v in enumerate(self.versions) if (v["run"], v["network"]) == (run, network)), None)

    def makes(self, run: str) -> set[str]:
        """The SHA-256 of the files of a run that needn't be stored."""
        return {s for v in self.versions if v["run"] == run for s in v["makes"].values()}

    def _table(self, name: str, version: int, rows: list[tuple]) -> None:
        table = getattr(self, name)
        before = len(table)
        at = np.array([table.setdefault(r, len(table)) for r in rows], np.int64)
        here = np.zeros(before, bool)
        here[at[at < before]] = True
        self.rows[name].add(version, here, len(table) - before)

    def add(self, run: str, network: str, stops: list[tuple], offsets: np.ndarray, transfers: np.ndarray) -> dict[str, bytes]:
        """A network of a run: its stops in its own order (rows of STOP), and its changes as it has them (each stop's: another
        stop's number, millimetres). The files made of it, as ``files``: the caller compares them with the network's."""
        if self.version(run, network) is not None:
            raise ValueError(f"{run}, {network}: already there")
        v = len(self.versions)
        self._table("stops", v, stops)
        numbers = np.array([self.number.setdefault(s[0], len(self.number)) for s in stops], np.uint64)
        to, mm = transfers.reshape(-1, 2).T
        if len(self.number) >= 1 << BITS[0] or (len(mm) and not 0 <= mm.min() <= mm.max() < 1 << BITS[1]):
            raise ValueError(f"{run}, {network}: too many stops, or a change too long, for this file")
        a, b, c = np.repeat(numbers, np.diff(offsets) // 2), numbers[to], mm.astype(np.uint64)
        codes = np.unique(a << np.uint64(sum(BITS)) | b << np.uint64(BITS[1]) | c)
        here, new = np.isin(self.changes, codes, assume_unique=True), np.setdiff1d(codes, self.changes, assume_unique=True)
        self.rows["changes"].add(v, here, len(new))
        self.changes = np.r_[self.changes, new]
        order = np.argsort(self.changes)
        self.changes, self.rows["changes"].of = self.changes[order], self.rows["changes"].of[order]
        self.rows["stations"].add(v, np.zeros(len(self.stations), bool), 0)
        self.versions.append({"run": run, "network": network, "makes": {}})
        made = self.files(run, network)
        self.versions[v]["makes"] = {k: sha(raw) for k, raw in made.items()}
        return made

    def add_stations(self, run: str, stations: list[tuple]) -> None:
        """The stations of a run (rows of STATION)."""
        v = len(self.versions)
        self._table("stations", v, stations)
        for k in ("stops", "changes"):
            self.rows[k].add(v, np.zeros(len(self.rows[k].of), bool), 0)
        self.versions.append({"run": run, "network": STATIONS, "makes": {}})

    def stations_of(self, run: str) -> list[tuple] | None:
        v = self.version(run, STATIONS)
        return None if v is None else [list(self.stations)[i] for i in self.rows["stations"].of_version(v)]

    def stops_of(self, run: str, network: str) -> list[tuple]:
        """Rows of STOP, in the network's order: R5's, by id."""
        rows = list(self.stops)
        return sorted((rows[i] for i in self.rows["stops"].of_version(self.version(run, network))), key=lambda r: r[0])

    def files(self, run: str, network: str) -> dict[str, bytes]:
        """The files of a network of a run that hold its stops and changes, byte for byte."""
        stops = self.stops_of(run, network)
        place = np.full(len(self.number), -1, np.int64)
        place[[self.number[s[0]] for s in stops]] = np.arange(len(stops))
        codes = self.changes[self.rows["changes"].of_version(self.version(run, network))]
        a = place[(codes >> np.uint64(sum(BITS))).astype(np.int64)]
        b = place[(codes >> np.uint64(BITS[1])).astype(np.int64) & ((1 << BITS[0]) - 1)]
        mm = codes.astype(np.int64) & ((1 << BITS[1]) - 1)
        order = np.lexsort((b, a))
        names = np.empty(len(stops), object)
        names[:] = [_own(s[1]) for s in stops]
        return {"stops.npy": npy(np.array([[s[k] for s in stops] for k in (2, 3)], np.float64)), "stop_name.npy": npy(names),
                "street_transfer_offsets.npy": npy(np.r_[0, np.cumsum(np.bincount(a, minlength=len(stops)) * 2)].astype(np.int64)),
                "street_transfers.npy": npy(np.c_[b, mm][order].astype(np.int32).ravel())}

    def only(self, runs: set[str]) -> Stops:
        """Without the runs that aren't kept: one stopped before its end."""
        if all(v["run"] in runs for v in self.versions):
            return self
        out = Stops()
        for v in self.versions:
            if v["run"] not in runs:
                continue
            if v["network"] == STATIONS:
                out.add_stations(v["run"], self.stations_of(v["run"]))
            else:
                f = {k: np.load(io.BytesIO(raw)) for k, raw in self.files(v["run"], v["network"]).items() if k.startswith("street")}
                out.add(v["run"], v["network"], self.stops_of(v["run"], v["network"]), f["street_transfer_offsets.npy"], f["street_transfers.npy"])
        return out

    # ---- the file -----------------------------------------------------------
    def check(self) -> None:
        """Every network's files made again, against their SHA-256. Networks with the same rows, once."""
        seen = {}
        for i, v in enumerate(self.versions):
            if v["network"] == STATIONS:
                continue
            same = tuple(sha(self.rows[k].of_version(i).tobytes()) for k in ("stops", "changes"))
            if same not in seen:
                seen[same] = {k: sha(raw) for k, raw in self.files(v["run"], v["network"]).items()}
            if seen[same] != v["makes"]:
                raise RuntimeError(f"{v['run']}, {v['network']}: its stops or changes don't come back from the stop file")

    def write(self, path: Path) -> None:
        """The file, read again and checked before it takes the place of the one there."""
        part = path.with_name(path.name + ".part")
        with zipfile.ZipFile(part, "w", zipfile.ZIP_LZMA) as z:
            put = lambda name, raw: z.writestr(zipfile.ZipInfo(name), raw, zipfile.ZIP_LZMA)  # noqa: E731 (no date: same rows, same bytes)
            put("versions.json", json.dumps(self.versions, indent=1))
            put("sets.json", json.dumps({k: [self._spans(s) for s in r.sets] for k, r in self.rows.items()}, indent=1))
            for name, columns in (("stops", STOP), ("stations", STATION)):
                text = io.StringIO()
                w = csv.writer(text, lineterminator="\n")
                w.writerow([*columns, "in"])
                w.writerows([*r, i] for r, i in zip(getattr(self, name), self.rows[name].of.tolist()))
                put(f"{name}.csv", text.getvalue())
            a = (self.changes >> np.uint64(sum(BITS))).astype(np.int32)
            b = ((self.changes >> np.uint64(BITS[1])) & np.uint64((1 << BITS[0]) - 1)).astype(np.int32)
            mm = (self.changes & np.uint64((1 << BITS[1]) - 1)).astype(np.int32)
            for name, x in zip(COLUMNS, (a, b, mm, self.rows["changes"].of)):
                put(f"changes/{name}.npy", npy(x))
        with part.open("rb") as f:
            os.fsync(f.fileno())
        Stops.read(part).check()
        part.replace(path)

    @classmethod
    def read(cls, path: Path) -> Stops:
        """The stop file, empty if there is none yet."""
        out = cls()
        if not Path(path).exists():
            return out
        with zipfile.ZipFile(path) as z:
            out.versions = json.loads(z.read("versions.json"))
            sets = json.loads(z.read("sets.json"))
            for name, columns in (("stops", STOP), ("stations", STATION)):
                rows = list(csv.reader(io.StringIO(z.read(f"{name}.csv").decode(), newline="")))[1:]
                floats = [columns.index(k) for k in ("lat", "lon")]
                table = getattr(out, name)
                for r in rows:
                    table[tuple(float(x) if k in floats else x for k, x in enumerate(r[:-1]))] = len(table)
                out.rows[name] = Rows(out._sets(sets[name]), np.array([int(r[-1]) for r in rows], np.int32))
            a, b, mm, of = (np.load(io.BytesIO(z.read(f"changes/{k}.npy"))) for k in COLUMNS)
        for s in out.stops:
            out.number.setdefault(s[0], len(out.number))
        out.changes = a.astype(np.uint64) << np.uint64(sum(BITS)) | b.astype(np.uint64) << np.uint64(BITS[1]) | mm.astype(np.uint64)
        out.rows["changes"] = Rows(out._sets(sets["changes"]), of)
        return out

    def _spans(self, versions: frozenset[int]) -> dict[str, list[list[str]]]:
        """Per network, the first and last run of each stretch without a break."""
        out: dict[str, list[list[str]]] = {}
        last: dict[str, bool] = {}
        for i, v in enumerate(self.versions):
            n = v["network"]
            if i in versions:
                if last.get(n):
                    out[n][-1][1] = v["run"]
                else:
                    out.setdefault(n, []).append([v["run"], v["run"]])
            last[n] = i in versions
        return out

    def _sets(self, spans: list[dict]) -> list[frozenset[int]]:
        of = {}
        for i, v in enumerate(self.versions):
            of.setdefault(v["network"], []).append((v["run"], i))
        out = []
        for s in spans:
            found = set()
            for n, stretches in s.items():
                runs = [r for r, _ in of[n]]
                for first, last in stretches:
                    found |= {i for _, i in of[n][runs.index(first):runs.index(last) + 1]}
            out.append(frozenset(found))
        return out


def _own(name: str) -> str:
    """A string of its own: a file of names repeats a name shared by several stops only when each has its own."""
    return name.encode().decode()
