"""The reach maps' data in pieces (ticket #86: tab_layers.reach_piece, templates/map/55-reach.js): the page puts back
together every value the whole layers gave, and asks for what it shows first. The page's own code runs in Node
(tests/js/reach_pieces.mjs)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

DRIVER = Path(__file__).parent / "js" / "reach_pieces.mjs"
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="needs Node")


def _node(*args) -> dict[str, dict]:
    r = subprocess.run(["node", str(DRIVER), *map(str, args)], capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr[-2000:]
    return {c.pop("case"): c for c in map(json.loads, r.stdout.splitlines())}


def _whole_layer(sets, log_ratio: float | None) -> tuple[bytes, dict]:
    """Every value of a network in one body, from its curves (tab_layers._reach_done's sets), as the page read them before
    the pieces: uint32 grid cell, then uint16 thousands (or log codes) [pop|jobs][step][cell]."""
    from idf_transit import tab_layers

    steps = np.array(tab_layers.REACH_STEPS) - 1
    v = np.round(np.concatenate([np.asarray(r[:, :, steps])[ok] for _, r, ok in sets]) / 1000).astype(np.uint16)
    if log_ratio:
        v = np.where(v > 0, np.round(np.log(np.maximum(v, 1)) / np.log(log_ratio)) + 1, 0).astype(np.uint16)
    c = np.concatenate([c[ok] for c, _, ok in sets]).astype(np.uint32)
    return c.tobytes() + np.ascontiguousarray(v.transpose(1, 2, 0)).tobytes(), \
        {"n": len(c), "steps": tab_layers.REACH_STEPS, **({"log": log_ratio} if log_ratio else {})}


def _compared(folder: Path, nets: list[str], log_ratio: float | None) -> dict[str, dict]:
    """The networks' pieces and whole layers written to ``folder``, and every value of the two compared by the page's code."""
    from idf_transit import tab_layers

    (folder / "whole").mkdir()
    fill, meta = tab_layers.fill_layer()
    (folder / "fill.bin").write_bytes(fill)
    (folder / "fill.json").write_text(json.dumps(meta))
    for n in nets:
        body, m = _whole_layer(tab_layers._reach_done(n)[0], log_ratio)
        (folder / "whole" / f"{n}.bin").write_bytes(body)
        (folder / "whole" / f"{n}.json").write_text(json.dumps(m))
        (folder / n).mkdir()
        for part in tab_layers.REACH_PARTS:
            piece, m = tab_layers.reach_piece(n, part, log_ratio)
            (folder / n / f"{part}.bin").write_bytes(piece)
        (folder / f"{n}.json").write_text(json.dumps(m))
    got = _node("values", folder)
    assert set(got) == set(nets)
    for n, c in got.items():
        assert c["wrong"] == 0 and c["values"] == 2 * 48 * meta["n_cells"], (n, c)
    return got


@pytest.mark.needs("grid", "matrices")
@pytest.mark.parametrize("log_ratio", [1.02, None], ids=["published", "exact"])
def test_the_pieces_give_every_value_of_the_whole_layers(tmp_path, log_ratio):
    """Today's network and 2031's, for everyone and step-free: each budget, each cell, the cells outside the network
    from their own piece, then from the shorter budgets (the live server's figures are the exact ones)."""
    from idf_transit import tab_layers
    from idf_transit.census import load_grid

    nets = [n for n in ("current", "gpe2031", "current-stepfree", "gpe2031-stepfree") if tab_layers.available(n)["reach"]]
    assert "current" in nets
    assert all(c["cells"] == len(load_grid()) for c in _compared(tmp_path, nets, log_ratio).values())


@pytest.mark.needs("grid", "matrices")
def test_a_network_computed_in_part_shows_the_cells_it_has(tmp_path, monkeypatch):
    """The live server's, while idf-transit allpairs runs: some of the matrix's rows, none beyond it. The other cells
    have no value, nor the outside ones whose nearest cell has none."""
    from idf_transit import tab_layers

    ((cells, reach, done), *_), _ = tab_layers._reach_done("current")
    some = np.arange(len(done)) % 3 > 0
    monkeypatch.setattr(tab_layers, "_reach_done", lambda n: ([(cells, reach, some)], False))
    tab_layers._reach_table.cache_clear()
    try:
        c = _compared(tmp_path, ["current"], None)["current"]
        assert some.sum() < c["cells"] < len(cells) + tab_layers.fill_layer()[1]["n_out"]
    finally:
        tab_layers._reach_table.cache_clear()


@pytest.fixture(scope="module")
def queue():
    return _node("queue")


def test_what_is_shown_comes_first_then_the_other_budgets_then_the_other_networks(queue):
    """2031 against today at 45 min, residents: both networks at 45 min, with the cells outside the network, drawn
    once they are there; the jobs at 45 min (the hover box); the other budgets, the nearest first; the third network."""
    c = queue["order"]
    asked, both = c["asked"], ["gpe", "current"]
    assert set(c["first"]) == {f"{n} pop-45{o}" for n in both for o in ("", "-outside")}
    assert c["drawn"] == ["gpe pop 45 true"]
    assert set(asked[4:8]) == {f"{n} jobs-45{o}" for n in both for o in ("", "-outside")}
    assert set(asked[8:12]) == {f"{n} pop-{t}" for n in both for t in (40, 50)}
    third = [a for a in asked if a.startswith("later")]
    assert asked[-len(third):] == third and third[0] == "later pop-45" and len(set(asked)) == len(asked)
    assert {a for a in asked if "outside" not in a} == {f"{n} {w}-{t}" for n in (*both, "later") for w in ("pop", "jobs")
                                                       for t in range(5, 121, 5)}


def test_a_choice_made_while_loading_goes_first(queue):
    c = queue["slider"]
    assert set(c["moved"][:4]) == {f"{n} pop-90{o}" for n in ("gpe", "current") for o in ("", "-outside")}
    assert c["drawn"] == ["gpe pop 45 true", "gpe pop 100 true"]  # 90, left before it came, isn't drawn
    assert c["twice"] == 0


def test_a_piece_that_fails_holds_nothing_back_and_is_asked_for_again(queue):
    c = queue["failed ahead"]
    assert c["others"] >= 3 * 48 and c["lost"] in c["again"] and c["drawn"][-1] == "current jobs 45 true"
    assert queue["failed first"] == {"shown": ["error lost"], "drawn": ["error lost", "current pop 45 true"]}


def test_a_small_device_loads_the_networks_shown_only(queue):
    assert set(queue["small device"]["networks"]) == {"gpe", "current"}


def test_nothing_more_is_asked_for_once_the_tab_is_left(queue):
    assert queue["left"]["more"] == 0
