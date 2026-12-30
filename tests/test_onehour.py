"""One-hour city search on small synthetic matrices, against an exact solver."""

import networkx as nx
import numpy as np
import pytest

from idf_transit import onehour


def instance(n, seed):
    rng = np.random.default_rng(seed)
    xy = rng.uniform(0, 100, (n, 2))
    t = np.hypot(*(xy[:, None] - xy[None]).transpose(2, 0, 1))
    t = (t * rng.uniform(0.9, 1.3, (n, n))).astype(np.uint8)  # asymmetric, like timetables
    np.fill_diagonal(t, 0)
    pop = rng.integers(1, 100, n).astype(float)
    return t, pop


def exact(m, pop, t):
    g = nx.Graph()
    g.add_nodes_from((i, {"w": int(pop[i])}) for i in range(len(pop)))
    ok = (m < t) & (m.T < t)
    g.add_edges_from((i, j) for i, j in zip(*np.nonzero(np.triu(ok, 1))))
    return nx.max_weight_clique(g, weight="w")[1]


@pytest.mark.parametrize("seed", range(20))
def test_search_finds_the_optimum(seed):
    m, pop = instance(60, seed)
    t = 45
    reach = onehour.mutual_reach(m, pop, t)
    best = 0
    for s in np.argsort(-reach)[:5]:
        p = onehour.Problem.around(m, pop, int(s), t)
        for start in (onehour.peel(p), onehour.peel(p, p.ball)):
            assert p.feasible(start)
            sel = onehour.improve(p, start, seconds=60, stall=500)
            assert p.feasible(sel)
            best = max(best, p.population(sel))
    assert best == exact(m, pop, t)


def test_near_misses_inside_is_zero():
    m, pop = instance(40, 1)
    p = onehour.Problem.around(m, pop, 0, 45)
    sel = onehour.improve(p, onehour.peel(p), seconds=1)
    nm = onehour.near_misses(m, p, sel, pop)
    assert (nm["minutes_short"][p.cells[sel]] == 0).all()
    out = np.setdiff1d(np.arange(40), p.cells[sel])
    assert (nm["minutes_short"][out] >= 1).all()


def test_seeds_share_one_reading_of_the_matrix():
    """Problem.of_seeds: each seed's candidates, ball and conflicts from the definition, asymmetric times included, and
    the same search as alone. Every row is read once, and only those the seeds reach."""
    rng = np.random.default_rng(5)
    n, t = 300, 60
    m = rng.integers(20, 90, (n, n)).astype(np.uint8)
    np.fill_diagonal(m, 0)
    m[:, 0] = np.minimum(m[:, 0], 40)  # every cell reaches the first seed back
    m[7, 150:] = 255
    pop, seeds, asked, read = rng.integers(0, 60, n) / 2, [0, 7, 131], [], []

    class Rows:
        def __getitem__(self, key):
            read.extend(np.atleast_1d(key))
            return m[key]

    problems = onehour.Problem.of_seeds(Rows(), pop, seeds, t, ensure=asked.append)
    cells = np.flatnonzero((m[seeds] < t).any(0))
    assert asked[0] == seeds and np.array_equal(asked[1], cells) and sorted(read) == sorted([*seeds, *cells])
    late = (m >= t) | (m.T >= t)
    np.fill_diagonal(late, False)
    for s, p in zip(seeds, problems):
        assert np.array_equal(p.cells, cells) and np.array_equal(p.pop, pop[cells])
        worst = np.maximum(m[s], m[:, s])[cells]
        assert np.array_equal(p.cand, worst < t) and np.array_equal(p.ball, worst < 30) and p.cand.any()
        assert all(np.array_equal(p.conflicts(j), late[c, cells]) for j, c in enumerate(cells))
        sel = p.cand & (rng.random(len(cells)) < 0.1)
        s0 = onehour.State(p, sel)
        for f in (lambda: None, lambda: s0.add(int(np.flatnonzero(s0.out)[3])), lambda: s0.remove(int(np.flatnonzero(s0.sel)[0]))):
            f()
            here = late[np.ix_(cells, cells[s0.sel])]
            assert np.array_equal(s0.out, p.cand & ~s0.sel) and np.array_equal(s0.cnt[p.cand], here.sum(1)[p.cand])
            assert np.array_equal(s0.idsum[p.cand], (here @ np.flatnonzero(s0.sel))[p.cand])
            assert p.feasible(s0.sel) == (not late[np.ix_(cells[s0.sel], cells[s0.sel])].any())
        alone = onehour.Problem.around(m, pop, s, t)
        for a, b in ((None, None), (p.ball, alone.ball)):
            one, other = onehour.peel(p, a), onehour.peel(alone, b)
            assert np.array_equal(p.cells[one], alone.cells[other]) and one.any() and p.feasible(one)
            one, other = onehour.improve(p, one, seconds=60, stall=50), onehour.improve(alone, other, seconds=60, stall=50)
            assert np.array_equal(p.cells[one], alone.cells[other]) and p.feasible(one)


def test_near_misses_from_the_definition():
    m, pop = instance(200, 3)
    m[5, 100:] = 255
    p = onehour.Problem.around(m, pop, 0, 45)
    sel = onehour.peel(p)
    mem, among = p.cells[sel], np.flatnonzero(m[0] < 70)
    nm = onehour.near_misses(m, p, sel, pop, among)
    worst = np.maximum(m[np.ix_(among, mem)], m[np.ix_(mem, among)].T).astype(int)
    outside = ~np.isin(among, mem)
    assert outside.sum() > 20 and len(mem) > 5
    assert np.array_equal(nm["minutes_short"][among[outside]], worst.max(1)[outside] - 44)
    assert np.array_equal(nm["conflicting_residents"][among[outside]], ((worst >= 45) @ pop[mem])[outside])
    rest = np.setdiff1d(np.arange(200), among)
    assert (nm["minutes_short"][rest] == -1).all() and np.isnan(nm["conflicting_residents"][rest]).all()
