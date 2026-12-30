"""Line drawing for the maps: lines that share a corridor drawn side by side, and stations put on
their lines.

- ``corridor_offsets``: each line is cut into short pieces; where other lines run alongside (within ``NEAR_M`` and
  within ``ANGLE_DEG`` of the same direction), the lines of that corridor are given offsets in screen pixels (MapLibre
  ``line-offset``), side by side, whatever direction each line was drawn in. Which side of another a line goes is
  decided once for the whole stretch the two share (``_corridors``): the side it comes from and leaves on, on the
  ground, with one change where those differ. Lines on one track, or whose tracks weave, share one trace
  (``_share_tracks``), so that the order is the same at every zoom. Where a line's offset changes, it slides from one
  value to the other over ``RAMP_M`` (``_slid``), with no sideways step; pieces with the same offsets are merged back.
- ``snap_stations``: each station moved to the nearest point of its own lines, when that is within ``SNAP_MAX_M``.
- ``station_dots``: where its dot is drawn: on its lines' trace, pushed sideways by the pixels those lines are.
"""

from __future__ import annotations

import re

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

PIECE_M = 40.0
NEAR_M = 70.0  # an RER line is 5 px wide at zoom 13, ~60 m on the ground: closer tracks would overlap
SAME_TRACK_M = 12.0
DUP_M = 100.0  # a line's own parts closer than this, side by side, are drawn once (RER A's two directions are 72 m apart at Châtelet)
STRAY_PIECES = 20  # 800 m
STRAY_M = 250.0
END_STRAY_PIECES = 50  # 2 km: a part's last stretch, split off from the line's other track before its terminus
ANGLE_DEG = 20.0
PARTING_DEG = 40.0  # lines already side by side stay so where they part, up to this angle (and NEAR_M)
MIN_RUN = 12  # pieces (480 m): side by side for less, or apart for less, doesn't count
SHARE_GAP = 60  # pieces (2.4 km): two lines on one trace either side of a gap up to this stay on it
FOLLOW_PIECES = 25  # 1 km: how far beyond a shared stretch the lines are followed until they are apart
# _corridors, in metres on the wrong side of the ground's order, per piece (beyond SAME_TRACK_M: squared, so that a
# line is rather a little off for long than far off for a moment)
SWAP_COST = 1e6  # a change of side: more than any stretch on the wrong side
APART_COST = 1e9  # the side where the lines come from or go to: never given up
CROWD_COST = 300.0  # a change of side, per line within NEAR_M where it is drawn
TIE_COST = 1e-3  # nothing to choose by
RAMP_M = 200.0  # where a line's offset changes, it slides from one to the other over this length
RAMP_STEP_PX = 0.75  # the offset's step between the ramp's pieces (at zoom 13)
GAP_PX = 1.0
SNAP_MAX_M = 300.0
ONE_TRACE_M = 5.0  # lines this close where a station is are on one trace (apart by their simplification only)
MODE_ORDER = {"rer": 0, "transilien": 1, "metro": 2, "gpe": 3, "tram": 4}


def _natural(name: str):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", str(name))]


def _runs(on: np.ndarray, gap: int = 1) -> list[np.ndarray]:
    """Increasing positions, split where two are more than ``gap`` apart."""
    return np.split(on, np.flatnonzero(np.diff(on) > gap) + 1) if len(on) else []


def _near_parts(pieces, mid, keep, part_of, line_of, run, parts: set) -> bool:
    """Every piece of ``run`` within STRAY_M of a kept piece of one of ``parts`` (same line)."""
    on = np.flatnonzero(keep & np.isin(part_of, list(parts)) & (line_of == line_of[run[0]]))
    if not len(on):
        return False
    tree = shapely.STRtree(pieces[on])
    return all(len(tree.query(mid[k], predicate="dwithin", distance=STRAY_M)) for k in run)


def _one_stroke(pieces: np.ndarray, line_of: np.ndarray, part_of: np.ndarray) -> np.ndarray:
    """Pieces to draw: a line's parts often run side by side (branches sharing a trunk, each direction's
    track; RER E's three parts 20-30 m apart at Pantin), and drawn each, they make the line look doubled
    and the corridor's offsets jump from one to the other. Where a part runs within DUP_M of an earlier
    part of the same line, in the same direction, its pieces are dropped (parts come longest first), all
    but the one next to the part's kept pieces, which joins a branch to its trunk: its far end moved onto
    the trunk. Returns the pieces kept (mask) and the pieces (the joins moved)."""
    mid = shapely.line_interpolate_point(pieces, 0.5, normalized=True)
    a = shapely.get_coordinates(shapely.get_point(pieces, 0))
    b = shapely.get_coordinates(shapely.get_point(pieces, -1))
    axis = np.mod(np.degrees(np.arctan2(b[:, 1] - a[:, 1], b[:, 0] - a[:, 0])), 180.0)
    qi, qj = shapely.STRtree(pieces).query(mid, predicate="dwithin", distance=DUP_M)
    same = (line_of[qi] == line_of[qj]) & (part_of[qi] != part_of[qj]) & (qj < qi)
    dax = np.abs(axis[qi] - axis[qj])
    same &= np.minimum(dax, 180 - dax) < ANGLE_DEG
    keep = np.ones(len(pieces), bool)
    earlier: dict[int, list[int]] = {}
    for i, j in zip(qi[same], qj[same]):
        earlier.setdefault(int(i), []).append(int(j))
    cause: dict[int, set] = {}  # a dropped piece: the parts whose kept pieces it duplicates
    for i in range(len(pieces)):  # in order: an earlier piece's fate is known
        by = {int(part_of[j]) for j in earlier.get(i, ()) if keep[j]}
        if by:
            keep[i] = False
            cause[i] = by
    nxt = np.r_[part_of[1:] == part_of[:-1], False]  # piece i + 1 is in the same part
    # strays: kept runs cut off on both sides by pieces duplicating the same part, shorter than STRAY_PIECES and
    # never farther than STRAY_M from it: another drawing of the same stretch (feeds' shapes disagree by up to
    # ~150 m, RER A at Châtelet), not a run joining two parts (the only stroke there) or a loop of the line
    i = 0
    while i < len(pieces):
        if not keep[i]:
            i += 1
            continue
        j = i
        while nxt[j] and keep[j + 1]:
            j += 1
        cut_before = i > 0 and nxt[i - 1] and not keep[i - 1]
        cut_after = nxt[j] and not keep[j + 1]
        same = cause.get(i - 1, set()) & cause.get(j + 1, set()) if cut_before and cut_after else set()
        if same and j - i + 1 < STRAY_PIECES and _near_parts(pieces, mid, keep, part_of, line_of, range(i, j + 1), same):
            keep[i:j + 1] = False
        # a part's end: the run reaches its first or last piece, cut off on the other side only. Each direction's
        # track often parts before a terminus (RER C's two tracks run 200 m apart either side of RER B for the
        # last km into Massy - Palaiseau): drawn, the line splits in two around the other line
        first, last = i == 0 or not nxt[i - 1], not nxt[j]
        end = cause.get(i - 1, set()) if cut_before and last else cause.get(j + 1, set()) if cut_after and first else set()
        if end and j - i + 1 < END_STRAY_PIECES and _near_parts(pieces, mid, keep, part_of, line_of, range(i, j + 1), end):
            keep[i:j + 1] = False
        i = j + 1
    # the pieces next to a kept run of the same part stay, their far end moved onto the stroke they join
    # (the part they duplicate there): the line goes on from one part to the other without a jump
    before = np.zeros(len(pieces), bool)  # dropped, the next piece kept
    after = np.zeros(len(pieces), bool)  # dropped, the previous piece kept
    before[:-1] = ~keep[:-1] & keep[1:] & nxt[:-1]
    after[1:] = ~keep[1:] & keep[:-1] & nxt[:-1]
    out = pieces.copy()
    for i in np.flatnonzero(before | after):
        on = [pieces[j] for j in earlier.get(int(i), ()) if keep[j]]
        if not on:
            continue
        c = shapely.get_coordinates(pieces[i]).copy()
        end = 0 if before[i] else -1  # the end away from the kept run
        q = shapely.ops.nearest_points(shapely.union_all(on), shapely.Point(c[end]))[0]
        c[end] = (q.x, q.y)
        out[i] = shapely.LineString(c)
    return keep | before | after, out


def _slid(line: int, pieces: np.ndarray, values: np.ndarray) -> list:
    """One chain of a line's consecutive pieces, with each piece's offsets (``values``: px at zoom 8 and 13), as rows
    (line, o8, o13, geometry). A step from one value to the next would jog the line sideways (and the casings of the
    two ends cut into each other): each change is spread over RAMP_M around it, eased in and out, so the line slides
    across; changes closer than that add up. Cut where the offset has moved by RAMP_STEP_PX."""
    chain = shapely.LineString(np.concatenate([shapely.get_coordinates(pieces[0])] +
                                              [shapely.get_coordinates(p)[1:] for p in pieces[1:]]))
    ends = np.cumsum([p.length for p in pieces])
    steps = np.diff(values, axis=0)
    at = np.flatnonzero(np.abs(steps).max(axis=1) > 1e-9)

    def offset(x):
        t = np.clip((np.asarray(x)[:, None] - ends[at]) / RAMP_M + 0.5, 0, 1)
        return values[0] + (t * t * (3 - 2 * t)) @ steps[at]  # smoothstep

    # a fine grid of the ramps, and how far the offset has moved along it
    grid = np.unique(np.r_[0.0, ends[-1], (ends[at][:, None] + np.linspace(-0.5, 0.5, 41) * RAMP_M).ravel()])
    grid = grid[(grid >= 0) & (grid <= ends[-1])]
    o = offset(grid)
    gone = np.r_[0.0, np.cumsum(np.abs(np.diff(o, axis=0)).max(axis=1))]
    cuts = [0.0, ends[-1]]
    ramps = np.flatnonzero(np.diff(gone) > 1e-9)
    for r in _runs(ramps):
        g0, g1 = gone[r[0]], gone[r[-1] + 1]
        n = max(1, int(np.ceil((g1 - g0) / RAMP_STEP_PX)))
        cuts += np.interp(g0 + (g1 - g0) * np.linspace(0, 1, n + 1), gone[r[0]:r[-1] + 2], grid[r[0]:r[-1] + 2]).tolist()
    cuts = np.unique(np.round(cuts, 3))
    rows = []
    o = offset(cuts)
    for a, b, (o8, o13) in zip(cuts[:-1], cuts[1:], (o[:-1] + o[1:]) / 2):  # the middle of the slide, not of the length
        if b - a > 0.01:
            rows.append((line, round(float(o8), 2), round(float(o13), 2), shapely.ops.substring(chain, a, b)))
    return rows


def _chains(pieces: np.ndarray, line_of: np.ndarray) -> list[range]:
    """Consecutive pieces of one line that join end to start (the cut order): one drawn stroke each."""
    out, start = [], 0
    while start < len(pieces):
        end = start
        while end + 1 < len(pieces) and line_of[end + 1] == line_of[start] and \
                shapely.equals_exact(shapely.get_point(pieces[end], -1), shapely.get_point(pieces[end + 1], 0), 1e-6):
            end += 1
        out.append(range(start, end + 1))
        start = end + 1
    return out


def _steady(side: np.ndarray) -> None:
    """A line beside another along a chain of pieces (+1, -1, 0 where it isn't): away for less than MIN_RUN pieces, it
    stays; there for less, between two absences, it isn't. In place."""
    runs = _runs(np.flatnonzero(side))
    for r, t in zip(runs[:-1], runs[1:]):
        if t[0] - r[-1] <= MIN_RUN:
            half = (r[-1] + t[0] + 1) // 2
            side[r[-1]:half], side[half:t[0]] = side[r[-1]], side[t[0]]
    for r in _runs(np.flatnonzero(side)):
        if len(r) < MIN_RUN and r[0] > 0 and r[-1] < len(side) - 1:
            side[r] = 0


def _own_ends(pieces: np.ndarray, on: np.ndarray, chains: list) -> tuple[np.ndarray, list]:
    """Where a line (its pieces ``on``, its strokes ``chains``) ends, as points: a stroke's end that touches another
    stroke of the line is a junction, not an end. Also the junctions: (the stroke's end piece, the piece it touches)."""
    tree = shapely.STRtree(pieces[on])
    ends, joins = [], []
    for ch in chains:
        own = {ch[0], ch[-1]} | {ch[min(1, len(ch) - 1)], ch[max(-2, -len(ch))]}
        for p, e in ((ch[0], 0), (ch[-1], -1)):
            pt = shapely.get_point(pieces[p], e)
            other = [int(q) for q in on[tree.query(pt, predicate="dwithin", distance=1.0)] if q not in own]
            if other:
                joins.append((p, other[0]))
            else:
                ends.append(shapely.get_coordinates(pt)[0])
    return np.array(ends).reshape(-1, 2), joins


def _fewest_swaps(cost: dict, links: dict) -> dict:
    """Each node's side (0 or 1) on a tree (or several): ``links`` node -> [(node, same, cost)], ``same`` False
    where one side of the first is the other side of the second (strokes joining head to head), ``cost`` that of a
    change of side between them. Least total of those and of each node's ``cost`` (one per side)."""
    side: dict = {}
    seen: set = set()
    for root in cost:
        if root in seen:
            continue
        order, up = [root], {root: None}  # a tree of it: a link back to a node already reached (a loop) is left out
        seen.add(root)
        for n in order:
            for m, same, c in links.get(n, ()):
                if m not in seen:
                    seen.add(m)
                    up[m] = (n, same, c)
                    order.append(m)
        total = {n: list(cost[n]) for n in order}
        choice = {}
        for n in reversed(order):  # leaves first
            if up[n] is None:
                continue
            q, same, c = up[n]
            choice[n] = [0, 0]
            for s in (0, 1):  # the parent's side
                keep = s if same else 1 - s
                stay, swap = total[n][keep], total[n][1 - keep] + c
                choice[n][s] = keep if stay <= swap else 1 - keep
                total[q][s] += min(stay, swap)
        for n in order:
            side[n] = int(total[n][1] < total[n][0]) if up[n] is None else choice[n][side[up[n][0]]]
    return side


def _corridors(pieces: np.ndarray, line_of: np.ndarray, rank: np.ndarray, u: np.ndarray) -> list[dict]:
    """The lines that run beside each piece: line -> (its piece there, side), side +1 where it is drawn right of the
    piece's drawing direction, -1 left. Decided once per pair of lines and per stretch they share, on the pieces of the
    line ranked first, and read from both.

    A stretch: the pieces with the other line within NEAR_M in the same direction (gaps under MIN_RUN pieces bridged,
    MIN_RUN pieces at least), followed on both ways until the lines are NEAR_M apart.

    Side: from where the lines come from and where they go. Where they are NEAR_M apart, the side is the ground's; where
    one of them ends, it is free. In between, as few changes of side as those ends allow: none, or one on a stretch
    without branches. Where one is needed, it goes where the order contradicts the ground the least, few other lines run
    alongside (CROWD_COST) and the line is straight (degrees of turn). Decided piece by piece instead, the order
    followed the tracks as they weave: RER B and D swapped three times between Gare du Nord and La Plaine, where their
    ends need one."""
    mid = shapely.line_interpolate_point(pieces, 0.5, normalized=True)
    xy = shapely.get_coordinates(mid)
    on = {int(l): np.flatnonzero(line_of == l) for l in np.unique(line_of)}
    trees = {l: shapely.STRtree(pieces[idx]) for l, idx in on.items()}
    chains: dict = {}
    for ch in _chains(pieces, line_of):
        chains.setdefault(int(line_of[ch[0]]), []).append(ch)
    ends = {l: _own_ends(pieces, idx, chains[l]) for l, idx in on.items()}
    parallel, parting = np.cos(np.radians([ANGLE_DEG, PARTING_DEG]))
    qi, qj = shapely.STRtree(pieces).query(mid, predicate="dwithin", distance=NEAR_M)
    ok = (line_of[qi] != line_of[qj]) & (np.abs((u[qi] * u[qj]).sum(1)) > parallel)
    pairs = np.unique(np.c_[line_of[qi], line_of[qj]][ok], axis=0)
    crowd = np.bincount(np.unique(np.c_[qi, line_of[qj]], axis=0)[:, 0], minlength=len(pieces))  # lines around a piece

    def beside(idx, b):  # line b from the pieces idx: its nearest piece, point, metres to the right, distance
        q = on[b][trees[b].nearest(mid[idx])]
        v = shapely.get_coordinates(shapely.line_interpolate_point(pieces[q], shapely.line_locate_point(pieces[q], mid[idx])))
        w = v - xy[idx]
        return q, v, w[:, 0] * u[idx, 1] - w[:, 1] * u[idx, 0], np.hypot(w[:, 0], w[:, 1])

    out: list[dict] = [{} for _ in range(len(pieces))]
    for a, b in ((int(a), int(b)) for a, b in pairs if rank[a] < rank[b]):
        idx = on[a]
        q, v, r, dist = beside(idx, b)
        along = np.abs((u[q] * u[idx]).sum(1))
        near = (dist <= NEAR_M) & (along > parallel)
        e = ends[b][0]
        ended = np.hypot(*(v[:, None] - e[None]).transpose(2, 0, 1)).min(axis=1) < 1.0 if len(e) else np.zeros(len(idx), bool)
        at = {int(p): k for k, p in enumerate(idx)}  # piece -> its place in idx
        inside = np.zeros(len(idx), bool)  # the stretches
        joint = {p for p, _ in ends[a][1]}
        cost, links = {}, {}
        for ch in chains[a]:
            k0, n = at[ch[0]], len(ch)
            followed = np.zeros(n, bool)
            for run in _runs(np.flatnonzero(near[k0:k0 + n]), MIN_RUN):
                if run[-1] - run[0] + 1 < MIN_RUN and not (run[0] == 0 and ch[0] in joint or run[-1] == n - 1 and ch[-1] in joint):
                    continue
                for k, step in ((run[0], -1), (run[-1], 1)):
                    for _ in range(FOLLOW_PIECES):
                        if dist[k0 + k] > NEAR_M or ended[k0 + k] or not 0 <= k + step < n:
                            break
                        k += step
                    followed[min(k, run[0]):max(k, run[-1]) + 1] = True
            inside[k0:k0 + n] = followed & (dist[k0:k0 + n] <= NEAR_M) & (along[k0:k0 + n] > parting)
            for k in np.flatnonzero(followed):
                p, m, far = ch[k], r[k0 + k], dist[k0 + k]
                wrong = APART_COST if far > NEAR_M and not ended[k0 + k] else 0.0 if far < SAME_TRACK_M else m * m / SAME_TRACK_M
                cost[p] = [TIE_COST, wrong] if m > 0 else [TIE_COST + wrong, 0.0]  # nothing to choose by: b left of a
                if k and followed[k - 1]:
                    turn = np.degrees(np.arccos(np.clip(u[ch[max(k - 3, 0)]] @ u[ch[min(k + 2, n - 1)]], -1, 1)))
                    c = SWAP_COST + CROWD_COST * crowd[ch[max(k - 5, 0)]:ch[min(k + 5, n - 1)]].max(initial=crowd[p]) + turn
                    links.setdefault(p, []).append((p - 1, True, c))
                    links.setdefault(p - 1, []).append((p, True, c))
        for p, j in ends[a][1]:  # a's strokes joining
            if p in cost and j in cost:
                same = bool(u[p] @ u[j] > 0)
                links.setdefault(p, []).append((j, same, SWAP_COST))
                links.setdefault(j, []).append((p, same, SWAP_COST))
        side = np.zeros(len(idx))
        for p, k in _fewest_swaps(cost, links).items():
            side[at[p]] = 1 if k == 0 else -1
        # a line that crosses the other as it joins or leaves it is not beside it on that far side (its offset would
        # swing from one side to the other and back to none within a few hundred metres)
        for ch in chains[a]:
            k0 = at[ch[0]]
            for run in _runs(k0 + np.flatnonzero(inside[k0:k0 + len(ch)])):
                parts = np.split(run, np.flatnonzero(np.diff(side[run]) != 0) + 1)
                while len(parts) > 1 and (len(parts[0]) < MIN_RUN or len(parts[-1]) < MIN_RUN):
                    inside[parts.pop(0 if len(parts[0]) < MIN_RUN else -1)] = False
        for k in np.flatnonzero(inside):
            out[idx[k]][b] = (int(q[k]), int(side[k]))
        # the same, from b
        back, _, _, dist = beside(on[b], a)
        for p, j, far in zip(on[b], back, dist):
            k = at[int(j)]
            if inside[k] and far <= 2 * NEAR_M:
                same = 1 if u[p] @ u[j] > 0 else -1
                out[p][a] = (int(j), int(-side[k] * same))
    return out


def _around(near: list[dict], u: np.ndarray, at: np.ndarray, p: int, me: int) -> dict:
    """The corridor's lines at the piece p, line ``me``'s: those beside it, those beside them, and so on, the same from
    each of its lines: line -> (its piece there, side of me). The side of a line not itself beside: that of a line
    between them, else where it runs (``at``: the pieces' middles)."""
    if not near[p]:
        return {}
    seen = {me: (p, 1)}  # line -> its piece, +1 drawn the same way as p
    todo = [me]
    for l in todo:
        q, h = seen[l]
        for m, (j, _) in near[q].items():
            if m not in seen:
                seen[m] = (j, h if u[q] @ u[j] > 0 else -h)
                todo.append(m)
    out = {}
    for l, (q, _) in seen.items():
        if l in near[p]:
            out[l] = near[p][l]
        elif l != me:
            via = {side for m, (_, side) in near[p].items() if l in near[seen[m][0]] and near[seen[m][0]][l][1] * seen[m][1] == side}
            out[l] = (q, via.pop() if len(via) == 1 else 1 if (at[q] - at[p]) @ (u[p, 1], -u[p, 0]) > 0 else -1)
    return out


SHARE_MIN_PIECES = 3  # a stretch on another line's track shorter than this (120 m) keeps its own trace


def _share_tracks(pieces: np.ndarray, line_of: np.ndarray, rank: np.ndarray, around: list[dict], u: np.ndarray) -> np.ndarray:
    """Lines on one track drawn on one trace. The lines are taken in rank order: where one runs within SAME_TRACK_M of a
    line already placed, or on the other side of it than it is drawn on (``around``), its pieces are moved onto that
    line's, sliding over RAMP_M where the shared stretch starts and ends (stretches up to SHARE_GAP pieces apart: one).
    Their traced shapes wander metres either side of each other (RER D and line R up to ~20 m around Montgeron), and the
    offsets that put them side by side are in pixels: zoomed out the offsets won, zoomed in the traces did, and between
    the two the lines crossed. On one trace the offsets alone order them, at every zoom. Returns the pieces (moved ones
    replaced)."""
    out = pieces.copy()
    at = shapely.get_coordinates(shapely.line_interpolate_point(pieces, 0.5, normalized=True))
    trees: dict = {}

    def onto(l, pt):  # the nearest point of line l, as placed
        if l not in trees:
            on = np.flatnonzero(line_of == l)
            trees[l] = (shapely.STRtree(out[on]), on)
        t, on = trees[l]
        g = out[on[t.nearest(pt)]]
        return shapely.get_coordinates(g.interpolate(g.project(pt)))[0]

    for ch in sorted(_chains(pieces, line_of), key=lambda ch: (rank[line_of[ch[0]]], ch[0])):
        idx = np.array(ch)
        me = line_of[idx[0]]
        room: dict = {}  # a line placed before -> metres on its right side of me, along the chain
        for k, p in enumerate(idx):
            for l, (_, side) in around[p].items():
                if rank[l] < rank[me]:
                    w = onto(l, shapely.Point(at[p])) - at[p]
                    room.setdefault(l, np.full(len(idx), np.nan))[k] = side * (w[0] * u[p, 1] - w[1] * u[p, 0])
        target, least = np.full(len(idx), -1), np.full(len(idx), np.inf)
        for l in sorted(room, key=lambda l: rank[l]):
            for run in _runs(np.flatnonzero(room[l] < SAME_TRACK_M), SHARE_GAP):
                if len(run) < SHARE_MIN_PIECES:
                    continue
                k = np.arange(run[0], run[-1] + 1)
                k = k[room[l][k] < least[k]]  # of several, the one it is the farthest beyond
                target[k], least[k] = l, room[l][k]
        if (target < 0).all():
            continue
        # the chain's vertices, with their distance along it
        lens = np.array([pieces[p].length for p in idx])
        starts = np.r_[0.0, np.cumsum(lens)]
        shares = {l: np.r_[0.0, np.cumsum((target == l) * lens)] for l in np.unique(target)}

        def weights(x):
            """The traces the line follows at x: each one's share of a RAMP_M window around it, eased."""
            w = {l: np.interp(min(starts[-1], x + RAMP_M / 2), starts, c) - np.interp(max(0.0, x - RAMP_M / 2), starts, c)
                 for l, c in shares.items()}
            w = {l: v / sum(w.values()) for l, v in w.items() if v > 0}
            w = {l: v * v * (3 - 2 * v) for l, v in w.items()}
            return {l: v / sum(w.values()) for l, v in w.items()}

        for k, p in enumerate(idx):
            c = shapely.get_coordinates(pieces[p]).copy()
            seg = np.r_[0.0, np.cumsum(np.hypot(*np.diff(c, axis=0).T))]
            for v in range(len(c)):
                w = weights(starts[k] + seg[v])
                if set(w) != {-1}:
                    pt = shapely.Point(c[v])
                    c[v] = sum(f * (c[v] if l < 0 else onto(l, pt)) for l, f in w.items())
            out[p] = shapely.LineString(c)
    # ends that met before (one chain's end, the next one's start: a line's parts join there) meet again, at
    # their moved positions' mean: each chain was weighted on its own
    ends: dict = {}
    for k, p in enumerate(pieces):
        for e in (0, -1):
            key = tuple(np.round(shapely.get_coordinates(p)[e], 3))
            ends.setdefault(key, []).append((k, e))
    for group in ends.values():
        if len(group) < 2 or all(out[k] is pieces[k] for k, _ in group):
            continue
        at = np.mean([shapely.get_coordinates(out[k])[e] for k, e in group], axis=0)
        for k, e in group:
            c = shapely.get_coordinates(out[k]).copy()
            c[e] = at
            out[k] = shapely.LineString(c)
    return out


def corridor_offsets(lines: gpd.GeoDataFrame, widths: dict[str, tuple[float, float]],
                     key: str = "name") -> gpd.GeoDataFrame:
    """``lines``: one row per line (``key``, ``mode``, any other columns kept), in a metric CRS.
    ``widths``: mode -> (px at zoom 8, px at zoom 13). Returns the pieces, with ``o8``/``o13``:
    the line-offset in px at zoom 8 and 13 (0 where the line runs alone). Rows with the same
    ``key`` and mode are one line (a line's shapes or sections, routes sharing a name), each row's
    geometry one of its parts: whole route shapes are best (layers.LINE_SHAPES), _one_stroke keeps the
    longest and the stretches others add."""
    lines = lines.reset_index(drop=True)
    line_no = lines.groupby([key, "mode"], sort=False).ngroup().to_numpy()
    by_line: dict[int, list] = {}
    for n, g in zip(line_no, lines.geometry):
        by_line.setdefault(int(n), []).extend(getattr(g, "geoms", [g]))
    first = pd.Series(range(len(lines))).groupby(line_no).first().to_numpy()
    lines = lines.iloc[first].reset_index(drop=True)  # one row per line (line_no order)
    rows, geoms = [], []
    for i in range(len(lines)):
        for part in sorted(by_line[i], key=lambda q: -q.length):  # the longest first: kept by _one_stroke
            if part.length < 1:
                continue
            n = max(1, int(np.ceil(part.length / PIECE_M)))
            cuts = np.linspace(0, part.length, n + 1)
            for k in range(n):
                seg = shapely.ops.substring(part, cuts[k], cuts[k + 1])
                if seg.geom_type != "LineString" or seg.length == 0:
                    continue
                rows.append((i, len(geoms), part))
                geoms.append(seg)
    keep, geoms = _one_stroke(np.array(geoms, dtype=object), np.array([r[0] for r in rows]),
                              np.array([id(r[2]) for r in rows]))
    line_of = np.array([r[0] for r in rows])[keep]
    pieces = geoms[keep]
    d = shapely.get_coordinates(shapely.get_point(pieces, -1)) - shapely.get_coordinates(shapely.get_point(pieces, 0))
    u = d / np.maximum(np.hypot(d[:, 0], d[:, 1]), 1e-9)[:, None]
    names = lines[key].astype(str).to_numpy()
    modes = lines["mode"].astype(str).to_numpy()
    order = sorted(range(len(lines)), key=lambda i: (MODE_ORDER.get(modes[i], 9), _natural(names[i]), i))
    rank = np.empty(len(lines), int)
    rank[order] = np.arange(len(lines))
    near = _corridors(pieces, line_of, rank, u)
    at = shapely.get_coordinates(shapely.line_interpolate_point(pieces, 0.5, normalized=True))
    around = [_around(near, u, at, p, line_of[p]) for p in range(len(pieces))]
    pieces = _share_tracks(pieces, line_of, rank, around, u)
    w8 = np.array([widths.get(m, (1, 3))[0] for m in modes])
    w13 = np.array([widths.get(m, (1, 3))[1] for m in modes])
    out_rows = []
    for ch in _chains(pieces, line_of):
        me = line_of[ch[0]]
        by_line: dict = {}  # line -> its side along the chain, 0 where it isn't there
        for k, p in enumerate(ch):
            for l, (_, side) in around[p].items():
                by_line.setdefault(l, np.zeros(len(ch)))[k] = side
        # lines side by side and centred: each one is pushed by half the width of every other. Pair by pair, so that
        # the two lines of a pair always agree, whatever others come and go
        values = np.zeros((len(ch), 2))
        for l, side in by_line.items():
            _steady(side)
            values -= side[:, None] * (np.array([w8[l], w13[l]]) + GAP_PX) / 2
        out_rows += _slid(me, pieces[ch[0]:ch[-1] + 1], values)
    base = lines.drop(columns="geometry").reset_index(drop=True)
    res = base.iloc[[r[0] for r in out_rows]].reset_index(drop=True)
    res["o8"] = [r[1] for r in out_rows]
    res["o13"] = [r[2] for r in out_rows]
    return gpd.GeoDataFrame(res, geometry=[r[3] for r in out_rows], crs=lines.crs)


TRIM_MAX_M = 1000.0  # a shape's end beyond its last station is cut when shorter than this


def trim_to_stations(shapes: gpd.GeoDataFrame, stations: gpd.GeoDataFrame, station_lines, line_key: str = "name"
                     ) -> gpd.GeoDataFrame:
    """Each shape cut at its first and last station of its line (stations of ``station_lines(row)`` within
    SNAP_MAX_M, where `snap_stations` puts them): route shapes run on past the terminus (to the buffer stops,
    round a turn-back loop: half of the lines' ends were 40 m or more beyond their last station, line N 430 m at
    Montparnasse), and the map drew the line past its last stop. Ends beyond TRIM_MAX_M are left (a station
    near the shape that it doesn't reach). Same CRS (metric) for both."""
    by_line: dict = {}
    for r in stations.itertuples():
        for l in station_lines(r):
            by_line.setdefault(str(l), []).append(r.geometry)
    geoms = []
    for name, g in zip(shapes[line_key].astype(str), shapes.geometry):
        pts = by_line.get(name, [])
        parts = []
        for part in getattr(g, "geoms", [g]):
            near = [q for q in pts if part.distance(q) <= SNAP_MAX_M]
            if len(near) >= 2:
                at = sorted(part.project(q) for q in near)
                a = at[0] if at[0] <= TRIM_MAX_M else 0.0
                b = at[-1] if part.length - at[-1] <= TRIM_MAX_M else part.length
                if b - a > 1:
                    part = shapely.ops.substring(part, a, b)
            parts.append(part)
        geoms.append(parts[0] if len(parts) == 1 else shapely.MultiLineString(parts))
    out = shapes.copy()
    out["geometry"] = geoms
    return out


def snap_stations(stations: gpd.GeoDataFrame, lines: gpd.GeoDataFrame, station_lines, line_key: str = "name"
                  ) -> gpd.GeoDataFrame:
    """Stations (metric CRS, like ``lines``) moved onto their lines: ``station_lines(row)`` gives the
    names of a station's lines; the nearest point of their geometries, if within SNAP_MAX_M."""
    by_name: dict[str, list] = {}
    for r in lines.itertuples(index=False):
        by_name.setdefault(str(getattr(r, line_key)), []).append(r.geometry)
    merged = {k: shapely.union_all(v) for k, v in by_name.items()}
    out = []
    for r in stations.itertuples(index=False):
        p = r.geometry
        gs = [merged[n] for n in station_lines(r) if n in merged]
        if gs:
            target = shapely.union_all(gs)
            q = shapely.ops.nearest_points(target, p)[0]
            if q.distance(p) <= SNAP_MAX_M:
                p = q
        out.append(p)
    return stations.set_geometry(gpd.GeoSeries(out, crs=stations.crs, index=stations.index))


def station_dots(stations: gpd.GeoDataFrame, drawn: gpd.GeoDataFrame, station_lines, widths: dict[str, tuple[float, float]],
                 key: str = "name") -> gpd.GeoDataFrame:
    """Where the stations' dots are drawn, on the lines as ``corridor_offsets`` draws them (same metric CRS; a line's
    offset is in pixels, so no point on the ground is on it at every zoom). Each station gets the nearest point of its
    lines' traces, and ``o8``/``o13``: the dot's shift from there in px at zoom 8 and 13, [right, down], the map north up.

    The shift is that of the line there. Where several of the station's lines run on that trace, side by side: the middle
    of them all. Where a line that doesn't stop runs between them, the middle of the larger group on one side of it (of
    equal ones, the group of the line ranked first), never the line between. Farther than SNAP_MAX_M from its lines, a
    station stays where it is."""
    geoms = drawn.geometry.values
    names, modes = drawn[key].astype(str).to_numpy(), drawn["mode"].astype(str).to_numpy()
    o = drawn[["o8", "o13"]].to_numpy(float)
    w = np.array([widths.get(m, (1, 3)) for m in modes], float)
    rank = {n: (MODE_ORDER.get(m, 9), _natural(n)) for n, m in zip(names[::-1], modes[::-1])}
    on = {n: np.flatnonzero(names == n) for n in rank}
    trees = {n: shapely.STRtree(geoms[idx]) for n, idx in on.items()}
    whole = shapely.STRtree(geoms)
    parallel = np.cos(np.radians(ANGLE_DEG))

    def along(k, pt):  # the direction of the piece k where pt is: of its segment there, the longest where two meet
        c = shapely.get_coordinates(geoms[k])
        far, d = shapely.distance(shapely.linestrings(np.stack([c[:-1], c[1:]], 1)), pt), np.diff(c, axis=0)
        long = np.hypot(*d.T)
        i = np.argmax(np.where(far <= far.min() + 0.01, long, 0))
        return d[i] / long[i]

    spots, ways, shifts = [], [], []
    for r in stations.itertuples(index=False):
        p, u, shift = r.geometry, np.array([1.0, 0.0]), np.zeros(2)
        own = {str(n) for n in station_lines(r)} & set(on)
        near = [(round(geoms[k].distance(p), 2), rank[n], k) for n in own for k in [on[n][trees[n].nearest(p)]]]
        if near and min(near)[0] <= SNAP_MAX_M:
            first = min(near)[2]
            p = geoms[first].interpolate(geoms[first].project(p))
            u = along(first, p)
            beside = {}  # line -> (distance, px right of the trace at zoom 13, at zoom 8, its piece), those running this way
            for k in whole.query(p, predicate="dwithin", distance=NEAR_M):
                cos = float(along(k, p) @ u)
                if abs(cos) > parallel:
                    beside[names[k]] = min(beside.get(names[k], (np.inf,)), (geoms[k].distance(p), *(np.sign(cos) * o[k, ::-1]), k))
            others = [v[1] for n, v in beside.items() if n not in own]
            groups: list = []
            for n, v in sorted(((n, v) for n, v in beside.items() if n in own and v[0] <= ONE_TRACE_M), key=lambda x: x[1][1]):
                if groups:
                    q = groups[-1][-1][1]
                    if v[1] - q[1] - (w[v[3], 1] + w[q[3], 1]) / 2 < 2 * GAP_PX and not any(q[1] < x < v[1] for x in others):
                        groups[-1].append((n, v))
                        continue
                groups.append([(n, v)])
            best = min(groups, key=lambda g: (-len(g), min(rank[n] for n, _ in g)))
            for z, at in ((0, 2), (1, 1)):  # from the outer edge of the first to that of the last
                shift[z] = (min(v[at] - w[v[3], z] / 2 for _, v in best) + max(v[at] + w[v[3], z] / 2 for _, v in best)) / 2
        spots.append(p)
        ways.append(u)
        shifts.append(shift)
    # right of the line's direction, on the screen: the map's north is not the metric CRS's
    ends = [shapely.Point(p.x + 10 * u[0], p.y + 10 * u[1]) for p, u in zip(spots, ways)]
    a, b = (shapely.get_coordinates(gpd.GeoSeries(g, crs=drawn.crs).to_crs(3857).values) for g in (spots, ends))
    d = (b - a) / np.hypot(*(b - a).T)[:, None]
    right = np.c_[d[:, 1], d[:, 0]]  # y down
    out = stations.set_geometry(gpd.GeoSeries(spots, crs=stations.crs, index=stations.index))
    for z, col in enumerate(("o8", "o13")):
        out[col] = (np.round(right * np.array(shifts)[:, [z]], 2) + 0.0).tolist()
    return out
