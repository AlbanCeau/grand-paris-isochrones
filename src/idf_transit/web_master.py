"""Networks of the web version as slices of one master network.

The networks offered online (current, the GPE stages, their step-free
versions) are built separately by R5, but they are mostly the same network:
the GPE stages only add lines and stops to current, and step-free versions drop
inaccessible stops and steps. Each bundle numbers its stops, patterns, street
vertices and edges in its own order, so their arrays share almost no bytes.

``build(ids)`` makes one master network holding the union of everything, in a
common numbering, with a bit per member network on every item that not all
members share (patterns, transfers, street edges, grid linkages, egress
entries). A member is its master filtered by its bit: exactly its own network,
renumbered. Items are matched across members by content:

- stops by name and street position (stops joined to the street network;
  others by name), the k-th of equal keys matching the k-th;
- patterns by their stops (common numbering), pick-up and drop-off flags and
  both days' timetables;
- street vertices: R5's own (OSM) vertices share their ids; vertices added
  when R5 joins a stop to the streets by that stop, their rank among its
  vertices and their position (one added before any stop's vertex, as for a
  stop R5 split an edge for but gave no vertex: by its rank and position);
- edge pairs by their vertices (common numbering), length, flags, walk flags
  and geometry.

The common order keeps every member's own order of stops, patterns and edge
pairs (checked), so ties break as in the member: the snapper prefers the
lowest edge id, hover routes the first pattern scanned and the first stop
updated. Vertex order doesn't matter (walk times don't depend on it) except
for numpy's index -1, which reads a member's last vertex: written out.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from . import linecolours, timecode

log = logging.getLogger(__name__)


def place(seqs: list[list], what: str) -> tuple[list, list[np.ndarray]]:
    """A common order of the keys of several sequences that keeps each one's
    order. Keys in every sequence form a backbone (in the same order in all,
    or the orders conflict); in each gap between two backbone keys, the
    sequences' other keys are merged by a topological sort of their orders
    (ties: the first sequence's first). Returns the common key list and, per
    sequence, the common index of each element. Raises on conflicting orders."""
    import heapq

    counts: dict = {}
    for seq in seqs:
        for k in seq:
            counts[k] = counts.get(k, 0) + 1
    if any(len(set(seq)) != len(seq) for seq in seqs):
        raise ValueError(f"{what}: duplicate keys")
    everywhere = {k for k, c in counts.items() if c == len(seqs)}
    backbone = [k for k in seqs[0] if k in everywhere]
    gaps: list[list[list]] = [[[] for _ in seqs] for _ in range(len(backbone) + 1)]
    for m, seq in enumerate(seqs):
        g = 0
        for k in seq:
            if k in everywhere:
                if g >= len(backbone) or backbone[g] != k:
                    raise ValueError(f"{what}: member {m} orders the shared keys differently (at {k!r})")
                g += 1
            else:
                gaps[g][m].append(k)
    order = []
    for g, runs in enumerate(gaps):
        if any(runs):
            prio, succ, indeg = {}, {}, {}
            for m, run in enumerate(runs):
                for j, k in enumerate(run):
                    prio.setdefault(k, (m, j))
                    indeg.setdefault(k, 0)
                    succ.setdefault(k, set())
                for a, b in zip(run, run[1:]):
                    if b not in succ[a]:
                        succ[a].add(b)
                        indeg[b] += 1
            heap = [(prio[k], k) for k, d in indeg.items() if d == 0]
            heapq.heapify(heap)
            done = []
            while heap:
                _, k = heapq.heappop(heap)
                done.append(k)
                for b in succ[k]:
                    indeg[b] -= 1
                    if indeg[b] == 0:
                        heapq.heappush(heap, (prio[b], b))
            if len(done) != len(indeg):
                raise ValueError(f"{what}: conflicting orders between backbone keys {g - 1} and {g}")
            order += done
        if g < len(backbone):
            order.append(backbone[g])
    index = {k: i for i, k in enumerate(order)}
    maps = []
    for m, seq in enumerate(seqs):
        a = np.fromiter((index[k] for k in seq), np.int64, len(seq))
        if len(a) > 1 and not (np.diff(a) > 0).all():
            raise ValueError(f"{what}: member {m}'s order not kept")
        maps.append(a)
    return order, maps


def align(seqs: list[list], what: str, window: int = 1 << 30) -> tuple[list, list[np.ndarray]]:
    """Like ``place`` for keys that repeat (stops: same name and position): each
    sequence is matched in order against the common one (the longest first),
    each element to the next equal key within ``window`` places, others added
    where they stand. Every sequence's order is kept by construction; matching
    only decides what members share."""
    import bisect

    r = max(range(len(seqs)), key=lambda i: len(seqs[i]))
    common = [[k, {r: j}] for j, k in enumerate(seqs[r])]
    for m, seq in enumerate(seqs):
        if m == r:
            continue
        where: dict = {}
        for i, (k, _) in enumerate(common):
            where.setdefault(k, []).append(i)
        out, at = [], 0
        for j, k in enumerate(seq):
            pos = where.get(k, [])
            q = bisect.bisect_left(pos, at)
            if q < len(pos) and pos[q] - at <= window:
                out += common[at:pos[q] + 1]
                out[-1][1][m] = j
                at = pos[q] + 1
            else:
                out.append([k, {m: j}])
        common = out + common[at:]
    maps = [np.full(len(seq), -1, np.int64) for seq in seqs]
    for i, (_, who) in enumerate(common):
        for m, j in who.items():
            maps[m][j] = i
    for m, a in enumerate(maps):
        if (a < 0).any() or (len(a) > 1 and not (np.diff(a) > 0).all()):
            raise ValueError(f"{what}: member {m}'s order not kept")
    shared = sum(1 for _, who in common if len(who) > 1)
    log.info("%s: %d common, %d shared by several members", what, len(common), shared)
    return [k for k, _ in common], maps


def align_ids(seqs: list[np.ndarray], what: str, window: int = 1 << 30) -> tuple[list[np.ndarray], np.ndarray, np.ndarray]:
    """``align`` for sequences of integer ids (equal keys, equal ids), in numpy: the same matches, so the same
    common order and maps (runs of items equal to the common ones are matched at once, the others one by one as
    in ``align``). Returns the maps and, per common item, its first member (the lowest index holding it) and that
    member's index of it."""
    seqs = [np.asarray(s, np.int64) for s in seqs]
    r = max(range(len(seqs)), key=lambda i: len(seqs[i]))
    cid = seqs[r]
    cols = {r: np.arange(len(cid), dtype=np.int64)}  # per member: its index of each common item, -1 if none
    for m, seq in enumerate(seqs):
        if m == r:
            continue
        n_c, n = len(cid), len(seq)
        C = n_c + 1
        where = np.sort(cid * C + np.arange(n_c))  # (key, place) of each common item, ascending
        src, mine, new = [], [], []  # per item of the new common order: its place in the old one, m's index, new key
        at = j = 0
        B = 1024
        while j < n:
            L = min(B, n - j, n_c - at)
            if L > 0:  # a run of items equal to the common ones from ``at`` on: each matches its own place
                eq = seq[j:j + L] == cid[at:at + L]
                run = L if eq.all() else int(np.argmin(eq))
                if run:
                    src.append(np.arange(at, at + run))
                    mine.append(np.arange(j, j + run))
                    new.append(np.full(run, -1))
                    at, j = at + run, j + run
                    B = min(2 * B, 1 << 20) if run == L else 1024
                    continue
            k = int(seq[j])
            i = int(np.searchsorted(where, k * C + at))
            p = int(where[i]) - k * C if i < n_c else -1
            if 0 <= p < n_c and p - at <= window:  # the next equal key within the window
                src.append(np.arange(at, p + 1))
                x = np.full(p + 1 - at, -1)
                x[-1] = j
                mine.append(x)
                new.append(np.full(p + 1 - at, -1))
                at = p + 1
            else:
                src.append(np.array([-1]))
                mine.append(np.array([j]))
                new.append(np.array([k]))
            j += 1
        src.append(np.arange(at, n_c))
        mine.append(np.full(n_c - at, -1))
        new.append(np.full(n_c - at, -1))
        src, mine, new = (np.concatenate(x).astype(np.int64) for x in (src, mine, new))
        old, s0 = src >= 0, np.maximum(src, 0)
        cid = np.where(old, cid[s0], new)
        cols = {k: np.where(old, c[s0], -1) for k, c in cols.items()}
        cols[m] = mine
    maps = []
    for m, seq in enumerate(seqs):
        a = np.full(len(seq), -1, np.int64)
        held = np.flatnonzero(cols[m] >= 0)
        a[cols[m][held]] = held
        if (a < 0).any() or (len(a) > 1 and not (np.diff(a) > 0).all()):
            raise ValueError(f"{what}: member {m}'s order not kept")
        maps.append(a)
    first = np.full(len(cid), -1, np.int64)
    local = np.full(len(cid), -1, np.int64)
    for m in reversed(range(len(seqs))):
        held = cols[m] >= 0
        first[held], local[held] = m, cols[m][held]
    shared = int((sum((c >= 0).astype(np.int64) for c in cols.values()) > 1).sum())
    log.info("%s: %d common, %d shared by several members", what, len(cid), shared)
    return maps, first, local


def ranked(keys: list) -> list:
    """Keys made unique: (key, k) for the k-th occurrence."""
    seen: dict = {}
    out = []
    for k in keys:
        n = seen.get(k, 0)
        seen[k] = n + 1
        out.append((k, n))
    return out


def unique_rows(a: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """``np.unique(a, axis=0, return_inverse=True)`` (the inverse flat): rows of non-negative ints are packed into
    one int64 when their bits fit, sorted as numpy sorts the rows (by their columns in order), ~10x faster than a
    sort of raw rows (16 s for the egress tables' 26 M rows)."""
    if len(a) and a.min() >= 0:
        bits = [max(int(x).bit_length(), 1) for x in a.max(axis=0)]
        if sum(bits) <= 63:
            key = np.zeros(len(a), np.int64)
            for c, b in enumerate(bits):
                key = (key << b) | a[:, c]
            uk, inv = np.unique(key, return_inverse=True)
            out = np.empty((len(uk), a.shape[1]), np.int64)
            for c in reversed(range(a.shape[1])):
                out[:, c] = uk & ((1 << bits[c]) - 1)
                uk = uk >> bits[c]
            return out, inv.ravel()
    uk, inv = np.unique(a, axis=0, return_inverse=True)
    return uk, inv.ravel()


@dataclass
class Member:
    id: str
    folder: Path
    s: dict
    days: list[str]
    st: dict = field(default_factory=dict)  # streets arrays
    stop_canon: np.ndarray | None = None
    pattern_canon: np.ndarray | None = None
    vertex_canon: np.ndarray | None = None
    pair_canon: np.ndarray | None = None

    def load(self, sub: str, k: str) -> np.ndarray:
        return np.load(self.folder / sub / f"{k}.npy", allow_pickle=sub == "lines")


def _members(ids: list[str]) -> list[Member]:
    import json

    from . import bundle

    out = []
    for i in ids:
        f = bundle.path_for(i)
        s = json.loads((f / "settings.json").read_text())
        from .config import board_wait_s

        s["board_wait_sec"] = board_wait_s()  # the model's, as Bundle (ticket #52): engine.js passes it to the engine
        days = sorted(p.name[8:] for p in f.glob("transit-*"))
        m = Member(i, f, s, days)
        for k in ("fixed_lats", "fixed_lons", "from", "to", "lengths_mm", "flags", "geom_offsets", "geom", "stop_vertex",
                  "stop"):
            m.st[k] = m.load("streets", k)
        w = f / "streets" / "walk_flags.npy"
        m.st["walk_flags"] = np.load(w) if w.exists() else m.st["flags"]
        out.append(m)
    days = {tuple(m.days) for m in out}
    if len(days) != 1:
        raise ValueError(f"members with different service days: {days}")
    return out


def _stops(ms: list[Member]) -> list:
    seqs = []
    for m in ms:
        names = m.load("lines", "stop_name")
        n = len(names)
        vert = np.full(n, -1, np.int64)
        ok = m.st["stop_vertex"] >= 0
        vert[m.st["stop"][ok]] = m.st["stop_vertex"][ok]
        la, lo = m.st["fixed_lats"], m.st["fixed_lons"]
        seqs.append([(str(names[i]), int(la[v]), int(lo[v])) if v >= 0 else (str(names[i]),)
                     for i, v in enumerate(vert)])
    order, maps = align(seqs, "stops")
    for m, a in zip(ms, maps):
        m.stop_canon = a
    return order


def _transit_arrays(m: Member, day: str) -> dict:
    d = m.folder / f"transit-{day}"
    return timecode.load(d, mmap=False)


def _patterns(ms: list[Member]) -> tuple[list, dict]:
    """Common patterns; per day the master timetable arrays (patterns in common
    order, transfers as (source, target, value) with member masks)."""
    days = ms[0].days
    T = {(i, d): _transit_arrays(m, d) for i, m in enumerate(ms) for d in days}
    seqs = []
    for i, m in enumerate(ms):
        t0 = T[(i, days[0])]
        po = t0["pattern_offsets"]
        keys = []
        for p in range(len(po) - 1):
            h = hashlib.blake2b(digest_size=16)
            a, b = po[p], po[p + 1]
            h.update(m.stop_canon[t0["pattern_stops"][a:b]].tobytes())
            h.update(t0["pickup"][a:b].tobytes())
            h.update(t0["dropoff"][a:b].tobytes())
            for d in days:
                t = T[(i, d)]
                if not np.array_equal(t["pattern_offsets"], po) or not np.array_equal(t["pattern_stops"],
                                                                                        t0["pattern_stops"]):
                    raise ValueError(f"{m.id}: patterns differ between days")
                n, base, L = int(t["n_trips"][p]), int(t["time_offsets"][p]), int(b - a)
                h.update(np.array([t["running"][p], t["no_overtaking"][p], n], np.int64).tobytes())
                h.update(t["arrivals"][base:base + n * L].tobytes())
                h.update(t["departures"][base:base + n * L].tobytes())
            keys.append(h.digest())
        seqs.append(ranked(keys))
    order, maps = place(seqs, "patterns")
    for m, a in zip(ms, maps):
        m.pattern_canon = a
    n_pat, n_stops = len(order), None
    owner = np.full(n_pat, -1)  # first member with each pattern
    member = np.zeros(n_pat, np.uint8)
    local = np.zeros(n_pat, np.int64)
    for i, m in enumerate(ms):
        member[m.pattern_canon] |= np.uint8(1 << i)
        new = owner[m.pattern_canon] < 0
        owner[m.pattern_canon[new]] = i
        local[m.pattern_canon[new]] = np.flatnonzero(new)
    out = {}
    for d in days:
        t = {k: [] for k in ("pattern_stops", "pickup", "dropoff", "running", "no_overtaking", "n_trips", "arrivals",
                             "departures")}
        lens = []
        for c in range(n_pat):
            src = T[(owner[c], d)]
            p = local[c]
            a, b = src["pattern_offsets"][p], src["pattern_offsets"][p + 1]
            n, base = int(src["n_trips"][p]), int(src["time_offsets"][p])
            t["pattern_stops"].append(ms[owner[c]].stop_canon[src["pattern_stops"][a:b]])
            t["pickup"].append(src["pickup"][a:b])
            t["dropoff"].append(src["dropoff"][a:b])
            t["running"].append([src["running"][p]])
            t["no_overtaking"].append([src["no_overtaking"][p]])
            t["n_trips"].append([n])
            t["arrivals"].append(src["arrivals"][base:base + n * (b - a)])
            t["departures"].append(src["departures"][base:base + n * (b - a)])
            lens.append(b - a)
        arr = {k: np.concatenate(v) for k, v in t.items()}
        lens = np.array(lens, np.int64)
        arr["pattern_offsets"] = np.concatenate([[0], np.cumsum(lens)])
        arr["time_offsets"] = np.concatenate([[0], np.cumsum(lens * arr["n_trips"])[:-1]])
        arr["pattern_member"] = member
        out[d] = arr
    n_stops = len(_STOPS)
    for d in days:
        arr = out[d]
        # stop -> patterns (all of them: a member scans only its running ones)
        ps = arr["pattern_stops"]
        pat_of = np.repeat(np.arange(n_pat), np.diff(arr["pattern_offsets"]))
        sp = np.unique(ps.astype(np.int64) * n_pat + pat_of)
        arr["stop_patterns"] = sp % n_pat
        arr["stop_pattern_offsets"] = np.searchsorted(sp // n_pat, np.arange(n_stops + 1))
        for kind, val_name in (("street", "street_transfers"), ("gtfs", "gtfs_transfers")):
            rows = []
            for i, m in enumerate(ms):
                src = T[(i, d)]
                off, tr = src[f"{kind}_transfer_offsets"], src[val_name]
                s_of = np.repeat(np.arange(len(off) - 1), np.diff(off) // 2)
                rows.append(np.stack([m.stop_canon[s_of], m.stop_canon[tr[0::2]], tr[1::2],
                                      np.full(len(s_of), 1 << i)], 1) if len(s_of) else np.empty((0, 4), np.int64))
            allr = np.concatenate(rows).astype(np.int64)
            key = allr[:, :3]
            uk, inv = unique_rows(key)  # sorted by (source, target, value)
            mask = np.zeros(len(uk), np.int64)
            np.bitwise_or.at(mask, inv.ravel(), allr[:, 3])
            arr[f"{kind}_src"], arr[f"{kind}_targets_abs"], arr[f"{kind}_values"] = uk[:, 0], uk[:, 1], uk[:, 2]
            arr[f"{kind}_member"] = mask.astype(np.uint8)
    return order, out


_STOPS: list = []


def _vertices(ms: list[Member]) -> tuple[np.ndarray, np.ndarray]:
    """Common vertices: (fixed lat, fixed lon) per common vertex."""
    n_base = min(int(m.st["stop_vertex"][m.st["stop_vertex"] >= 0].min()) for m in ms)
    for m in ms[1:]:
        for k in ("fixed_lats", "fixed_lons"):
            if not np.array_equal(m.st[k][:n_base], ms[0].st[k][:n_base]):
                raise ValueError(f"{m.id}: street vertices before {n_base} differ from {ms[0].id}'s")
    seqs = []
    for m in ms:
        sv, stop = m.st["stop_vertex"], m.st["stop"]
        ok = sv >= 0
        order = np.argsort(sv[ok], kind="stable")
        svs, sts = sv[ok][order], stop[ok][order]
        nv = len(m.st["fixed_lats"])
        v = np.arange(n_base, nv)
        g = np.searchsorted(svs, v, "right") - 1
        la, lo = m.st["fixed_lats"], m.st["fixed_lons"]
        # a vertex added before the member's first stop vertex belongs to no stop's: R5 split an edge for a stop that
        # then got no vertex of its own (feed v5's current: one stop, north of the region), keyed by its rank since
        # the OSM vertices and its position (-1: no stop)
        pre = g < 0
        cs = np.where(pre, -1, m.stop_canon[sts[np.maximum(g, 0)]])
        offset = np.where(pre, v - n_base, v - svs[np.maximum(g, 0)])
        added = [("s", int(c), int(o), int(a), int(b)) for c, o, a, b in zip(cs, offset, la[v], lo[v])]
        seqs.append(ranked(added))
    order, maps = place(seqs, "added vertices")
    lat = np.concatenate([ms[0].st["fixed_lats"][:n_base], [k[0][3] for k in order]]).astype(np.int64)
    lon = np.concatenate([ms[0].st["fixed_lons"][:n_base], [k[0][4] for k in order]]).astype(np.int64)
    for m, a in zip(ms, maps):
        m.vertex_canon = np.concatenate([np.arange(n_base), n_base + a])
    return lat, lon


def _pairs_by_tuples(ms: list[Member]) -> dict:
    """Common edge pairs: per pair from, to, length, flags (2), walk flags (2),
    geometry (CSR), member mask. Keys as Python tuples, aligned by ``align``: what
    ``_pairs`` does with arrays (35 s here, 10 s there), kept as its reference."""
    seqs = []
    for m in ms:
        st, vc = m.st, m.vertex_canon
        fr, to = vc[st["from"]], vc[st["to"]]
        go, geom = st["geom_offsets"], st["geom"]
        f, w = st["flags"], st["walk_flags"]
        keys = []
        for p in range(len(fr)):
            keys.append((int(fr[p]), int(to[p]), int(st["lengths_mm"][p]), int(f[2 * p]), int(f[2 * p + 1]),
                         int(w[2 * p]), int(w[2 * p + 1]), geom[go[p]:go[p + 1]].tobytes()))
        seqs.append(keys)
        log.info("%s: %d edge pairs keyed", m.id, len(keys))
    order, maps = align(seqs, "edge pairs", window=4096)  # OSM has duplicate ways: equal keys
    for m, a in zip(ms, maps):
        m.pair_canon = a
    n = len(order)
    out = {"from": np.empty(n, np.int64), "to": np.empty(n, np.int64), "lengths_mm": np.empty(n, np.int64),
           "flags": np.empty(2 * n, np.int64), "walk_flags": np.empty(2 * n, np.int64), "member": np.zeros(n, np.int64)}
    geoms = []
    for c, k in enumerate(order):
        out["from"][c], out["to"][c], out["lengths_mm"][c] = k[0], k[1], k[2]
        out["flags"][2 * c:2 * c + 2] = k[3], k[4]
        out["walk_flags"][2 * c:2 * c + 2] = k[5], k[6]
        geoms.append(np.frombuffer(k[7], np.int32))
    for i, m in enumerate(ms):
        out["member"][m.pair_canon] |= 1 << i
    out["geom_offsets"] = np.concatenate([[0], np.cumsum([len(g) for g in geoms])])
    out["geom"] = np.concatenate(geoms) if geoms else np.empty(0, np.int32)
    return out


_MIX = np.uint64(0x100000001B3)  # FNV's 64-bit prime


def _pair_fields(m: Member) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """A member's edge pairs' keys as ``_pairs_by_tuples`` makes them, as arrays: per pair from, to (common
    numbering), length, flags (2), walk flags (2) and geometry length; its geometry and offsets."""
    st, vc = m.st, m.vertex_canon
    go = np.asarray(st["geom_offsets"], np.int64)
    f, w = np.asarray(st["flags"], np.int64), np.asarray(st["walk_flags"], np.int64)
    F = np.stack([vc[st["from"]], vc[st["to"]], np.asarray(st["lengths_mm"], np.int64), f[0::2], f[1::2], w[0::2],
                  w[1::2], np.diff(go)], 1).astype(np.int64)
    return F, np.asarray(st["geom"]), go


def _pair_hash(F: np.ndarray, geom: np.ndarray, go: np.ndarray) -> np.ndarray:
    """64-bit hashes of edge pair keys (fields, then the geometry as a polynomial in its ints)."""
    g = geom.astype(np.int64).view(np.uint64)
    within = np.arange(len(g)) - np.repeat(go[:-1], np.diff(go))
    pw = np.cumprod(np.full(max(int(np.diff(go).max(initial=0)), 1), _MIX, np.uint64))  # _MIX ** (k + 1)
    cs = np.concatenate([np.zeros(1, np.uint64), np.cumsum(g * pw[within], dtype=np.uint64)])
    h = cs[go[1:]] - cs[go[:-1]]  # modulo 2**64, as the sums
    for c in range(F.shape[1]):
        h = (h ^ F[:, c].view(np.uint64)) * _MIX
    return h


def _pairs(ms: list[Member]) -> dict:
    """Common edge pairs: per pair from, to, length, flags (2), walk flags (2),
    geometry (CSR), member mask. Pairs are matched by their keys (from, to, length,
    flags, walk flags, geometry: ``_pairs_by_tuples``), here by ids: equal keys get
    equal ids through 64-bit hashes, each checked against one holder's key in full
    (a collision, never seen, falls back to ``_pairs_by_tuples``)."""
    fields = [_pair_fields(m) for m in ms]
    if any(geom.dtype != np.int32 for _, geom, _ in fields):  # the tuples' keys read the geometry as int32 bytes
        return _pairs_by_tuples(ms)
    h = np.concatenate([_pair_hash(*x) for x in fields])
    _, ids = np.unique(h, return_inverse=True)  # (return_index: a stable sort, 5 s more)
    ids = ids.ravel()
    rep = np.empty(int(ids.max(initial=-1)) + 1, np.int64)
    rep[ids] = np.arange(len(ids))  # one holder of each id
    F = np.concatenate([x[0] for x in fields])
    base = np.cumsum([0] + [len(x[1]) for x in fields])
    G = np.concatenate([x[1] for x in fields])
    start = np.concatenate([b + go[:-1] for b, (_, _, go) in zip(base, fields)])
    r = rep[ids]  # each pair's id's holder, in all members' pairs
    for i in range(0, len(F), 1 << 20):  # its key against the holder's, in blocks of rows (memory)
        sl = slice(i, i + (1 << 20))
        lens = F[sl, 7]
        within = np.arange(lens.sum()) - np.repeat(np.cumsum(lens) - lens, lens)
        if not (F[sl] == F[r[sl]]).all() or \
                (G[np.repeat(start[sl], lens) + within] != G[np.repeat(start[r[sl]], lens) + within]).any():
            log.warning("edge pairs: a 64-bit hash collision, matched by tuples instead")
            return _pairs_by_tuples(ms)
    cuts = np.cumsum([0] + [len(x[0]) for x in fields])
    for m, a, b in zip(ms, cuts[:-1], cuts[1:]):
        log.info("%s: %d edge pairs keyed", m.id, b - a)
    maps, first, local = align_ids([ids[a:b] for a, b in zip(cuts[:-1], cuts[1:])], "edge pairs", window=4096)
    for m, a in zip(ms, maps):
        m.pair_canon = a
    row = cuts[first] + local  # each common pair's row in F: its first member's
    K = F[row]
    n = len(K)
    out = {"from": K[:, 0].copy(), "to": K[:, 1].copy(), "lengths_mm": K[:, 2].copy(),
           "flags": np.empty(2 * n, np.int64), "walk_flags": np.empty(2 * n, np.int64), "member": np.zeros(n, np.int64)}
    out["flags"][0::2], out["flags"][1::2] = K[:, 3], K[:, 4]
    out["walk_flags"][0::2], out["walk_flags"][1::2] = K[:, 5], K[:, 6]
    for i, m in enumerate(ms):
        out["member"][m.pair_canon] |= 1 << i
    lens = K[:, 7]
    out["geom_offsets"] = np.concatenate([[0], np.cumsum(lens)]).astype(np.int64)
    within = np.arange(lens.sum()) - np.repeat(out["geom_offsets"][:-1], lens)
    out["geom"] = G[np.repeat(start[row], lens) + within].astype(np.int32)
    return out


@dataclass
class Master:
    ids: list[str]
    members: list[Member]
    stops: list
    transit: dict  # day -> arrays
    lat: np.ndarray
    lon: np.ndarray
    pairs: dict
    cells: dict  # per linkage version: cell, link0-5, member
    egress: dict  # point, stop, secs, member (sorted by point, stop, secs)
    n_points: int = 0


def _edge(m: Member, e: np.ndarray) -> np.ndarray:
    return np.where(e >= 0, 2 * m.pair_canon[np.maximum(e, 0) >> 1] + (e & 1), -1)


def member_linkage(m: Member, sub: str) -> list[np.ndarray]:
    """A member's linkage (grid or entrances) in the common numbering."""
    L = [m.load(sub, f"link{k}") for k in range(6)]
    ok = L[0] >= 0
    L[0] = _edge(m, L[0])
    for k in (1, 2):
        L[k] = np.where(ok, m.vertex_canon[np.maximum(L[k], 0)], L[k])
    return L


def _cells(ms: list[Member]) -> dict:
    rows = []
    for i, m in enumerate(ms):
        L = member_linkage(m, "grid")
        rows.append(np.stack([np.arange(len(L[0])), *L, np.full(len(L[0]), 1 << i)], 1))
    allr = np.concatenate(rows).astype(np.int64)
    allr = allr[allr[:, 1] >= 0]  # unlinked points stay unlinked
    uk, inv = unique_rows(allr[:, :7])
    mask = np.zeros(len(uk), np.int64)
    np.bitwise_or.at(mask, inv.ravel(), allr[:, 7])
    return {"cell": uk[:, 0], **{f"link{k}": uk[:, 1 + k] for k in range(6)}, "member": mask}


def _egress(ms: list[Member]) -> dict:
    from . import bundle

    from . import as_run

    rows = []
    for i, m in enumerate(ms):
        b = bundle.Bundle(bundle.path_for(m.id), prune=False)  # pruned below, against the table read here
        G = m.folder / "grid"
        offsets, stops, costs = (np.load(G / f"{k}.npy") for k in ("offsets", "stops", "costs"))
        import os

        tol = int(os.environ.get("IDF_WEB_PRUNE_TOL", "0"))  # >0: lossy experiments only (prune.rs)
        keep = b.grid.prune_mask([b.transit(d) for d in b.dates()] + as_run.transits(b), walk_mm=b.walk_mm,
                                 limit_s=b.s["max_walk_min"] * 60, tol_s=tol)
        point = np.repeat(np.arange(len(offsets) - 1), np.diff(offsets))[keep]
        rows.append(np.stack([point, m.stop_canon[stops[keep]], costs[keep] // b.walk_mm,
                              np.full(len(point), 1 << i)], 1))
        log.info("%s: egress table kept %d of %d entries (%.0f%%)", m.id, keep.sum(), len(keep), 100 * keep.mean())
        del b
    allr = np.concatenate(rows).astype(np.int64)
    uk, inv = unique_rows(allr[:, :3])
    mask = np.zeros(len(uk), np.int64)
    np.bitwise_or.at(mask, inv.ravel(), allr[:, 3])
    return {"point": uk[:, 0], "stop": uk[:, 1], "secs": uk[:, 2], "member": mask}


def build(ids: list[str]) -> Master:
    """The master network of ``ids`` (at most 8: a byte of member bits)."""
    if len(ids) > 8:
        raise ValueError("at most 8 members")
    ms = _members(ids)
    global _STOPS
    _STOPS = _stops(ms)
    log.info("stops: %d common (%s)", len(_STOPS), ", ".join(f"{m.id} {len(m.stop_canon)}" for m in ms))
    pats, transit = _patterns(ms)
    log.info("patterns: %d common (%s)", len(pats), ", ".join(f"{m.id} {len(m.pattern_canon)}" for m in ms))
    lat, lon = _vertices(ms)
    log.info("vertices: %d common", len(lat))
    pairs = _pairs(ms)
    log.info("edge pairs: %d common (%s)", len(pairs["from"]), ", ".join(f"{m.id} {len(m.pair_canon)}" for m in ms))
    cells = _cells(ms)
    egress = _egress(ms)
    n_points = len(ms[0].load("grid", "link0"))
    return Master(ids, ms, _STOPS, transit, lat, lon, pairs, cells, egress, n_points)


def master_lines(m: Master) -> tuple[dict, list[str]]:
    """Names for hover routes in the common numbering (the live server's
    lines: route per pattern, route name, type, colour, stop names) and each
    common pattern's mode."""
    from . import bundle

    n_pat = len(m.transit[next(iter(m.transit))]["n_trips"])
    routes: dict = {}
    pattern_route = np.full(n_pat, -1, np.int64)
    modes = np.full(n_pat, "other", object)
    stop_name = [None] * len(m.stops)
    for mem in m.members:
        L = {k: mem.load("lines", k) for k in ("pattern_route", "route_name", "route_type", "route_color",
                                                "route_agency", "stop_name")}
        md = bundle.pattern_modes(L)
        for p, c in enumerate(mem.pattern_canon):
            if pattern_route[c] < 0:
                r = L["pattern_route"][p]
                key = (str(L["route_name"][r]), int(L["route_type"][r]), str(L["route_color"][r]))
                pattern_route[c] = routes.setdefault(key, len(routes))
                modes[c] = md[p]
        for s_, c in enumerate(mem.stop_canon):
            if stop_name[c] is None:
                stop_name[c] = str(L["stop_name"][s_])
    if (pattern_route < 0).any() or any(x is None for x in stop_name):
        raise ValueError("a common pattern or stop has no member")
    keys = list(routes)
    lines = {"modes": None, "pattern_route": pattern_route.tolist(), "route_name": [k[0] for k in keys],
             "route_type": [k[1] for k in keys], "route_color": [linecolours.colour(k[0], k[2]) for k in keys], "stop_name": stop_name}
    lines["modes"] = list(bundle.MODES)
    return lines, modes.tolist()


def master_stretch(m: Master) -> dict[str, np.ndarray]:
    """Each common pattern's factors, gaps and ride (as_run.py: the network with its delays), for the engine to
    correct the timetable itself (stretch.rs)."""
    from . import as_run, bundle

    n = len(m.transit[next(iter(m.transit))]["n_trips"])
    out = {k: np.full(n, np.nan) for k in ("gaps", "ride")}
    for mem in m.members:
        for k, f in zip(out, as_run.factors(bundle.Bundle(bundle.path_for(mem.id), grid=False))):
            had = out[k][mem.pattern_canon]
            if ((had != f) & ~np.isnan(had)).any():
                raise ValueError("a common pattern has different factors in two networks")
            out[k][mem.pattern_canon] = f
    if any(np.isnan(a).any() for a in out.values()):
        raise ValueError("a common pattern has no member")
    return out


def member_arrays(m: Member) -> dict[str, np.ndarray]:
    """What a member doesn't share, in the common numbering: its stops' street
    vertices (a stop without a street: the last vertex, and listed, which the
    browser's engine reads as a bundle's -1), station entrances (linkage)
    and pathways, both ways."""
    sv = m.st["stop_vertex"]
    last = m.vertex_canon[len(m.st["fixed_lats"]) - 1]
    out = {"streets.stop_vertex": np.where(sv >= 0, m.vertex_canon[np.maximum(sv, 0)], last),
           "streets.stop": m.stop_canon[m.st["stop"]],
           # the stops with no street vertex (indices into the above): no walk to or from them (wasm.rs, net_load)
           "streets.no_vertex": np.flatnonzero(sv < 0).astype(np.int32)}
    if (m.folder / "entrances" / "link0.npy").exists():
        for k, a in enumerate(member_linkage(m, "entrances")):
            out[f"entrances.link{k}"] = a
        out["pathways.entrance"] = m.load("pathways", "entrance")
        out["pathways.stop"] = m.stop_canon[m.load("pathways", "stop")]
        out["pathways.mm"] = m.load("pathways", "mm")
        if (m.folder / "pathways" / "out_stop.npy").exists():  # leaving through the exits (the finer map: fine.py)
            out["pathways.out_entrance"] = m.load("pathways", "out_entrance")
            out["pathways.out_stop"] = m.stop_canon[m.load("pathways", "out_stop")]
            out["pathways.out_mm"] = m.load("pathways", "out_mm")
        ss = m.stop_canon[m.load("pathways", "station_stops")]
        if len(ss) > 1 and not (np.diff(ss) > 0).all():
            raise ValueError(f"{m.id}: station stops not ascending in the common numbering")
        out["pathways.station_stops"] = ss
    return out
