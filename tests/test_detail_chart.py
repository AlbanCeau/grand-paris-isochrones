"""The graph of the hour's travel times in the trip detail (templates/map/41-detail.js detailChart): one scale for every place, widened only
when the swing asks for it (the maintainer, 2026-12-25)."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

DRIVER = Path(__file__).parent / "js" / "detail_chart.mjs"


def _draw(*cases, **timed):
    if not shutil.which("node"):
        pytest.skip("needs Node")
    out = subprocess.run(["node", str(DRIVER), json.dumps([{"minutes": m, "map": k, **timed} for m, k in cases])],
                         capture_output=True, text=True, check=True).stdout
    return [json.loads(x) for x in out.splitlines()]


def test_the_scale_is_five_minutes_then_ten_fifteen_and_thirty():
    swings = {1: 5, 5: 5, 6: 10, 10: 10, 11: 15, 15: 15, 16: 30, 30: 30, 31: 60, 75: 120, -5: 5, -6: 10}
    for (swing, scale), d in zip(swings.items(), _draw(*(([40, 40 + s, 40], 0) for s in swings)), strict=True):
        assert d["text"][:3] == [f"+{scale}", "40 min", f"−{scale}"], swing
        (_, *at), (i, top, bottom), (_, *end) = d["bars"]
        assert at == end == [d["median"] - 2, d["median"] + 2], swing  # the two at the median: a mark on the line
        assert i == 1 and 8 <= top < bottom <= 78, swing  # inside the frame
        assert (bottom if swing > 0 else top) == d["median"] == 43, swing  # from the median, up when longer
        assert abs(bottom - top - 35 * abs(swing) / scale) < 0.11, swing


def test_the_bars_are_to_the_second_and_the_labels_in_whole_minutes():
    """12:05 and 12:55 are not one height. Too close to the median for a bar: a mark on its line."""
    [d] = _draw(([12 + 5 / 60, 12 + 55 / 60, 13 + 5 / 60, 13 + 10 / 60, 14 + 5 / 60], 2))
    a, *at, e = [b[1:] for b in d["bars"]]
    assert d["text"][:3] == ["+5", "13 min", "−5"] and d["label"].endswith("from 12 to 14 min")
    assert a == [43, 50] and e == [36, 43] and at == [[41, 45]] * 3  # 12:55, 13:05 and 13:10


def test_a_departure_that_does_not_arrive_has_a_ground_and_no_bar():
    d, none, late = _draw(([50, 49, None, None, 60, 59, 58], 1), ([None, None], 0), ([None, 50, None, 52, 51], 0))
    assert [b[0] for b in d["bars"]] == [0, 1, 4, 5, 6] and d["none"] == 2
    assert none["empty"]
    assert late["text"][1] == "51 min" and [b[0] for b in late["bars"]] == [1, 3, 4] and late["none"] == 2  # the median of those that arrive


def test_departures_timed_to_the_timetable_sit_at_their_own_minutes():
    """Only where there is one to take. Left early for the first vehicle, one can
    leave a little before the hour. On foot, one leaves when one likes: not on the graph."""
    [d] = _draw(([40, 38, 45, 60], 0), start="08:00", at=["08:10", "08:25", "08:59", None])
    assert d["slots"] == 60 and d["at"] == [10, 25, 59, None]
    assert [b[0] for b in d["bars"]] == [0, 1, 2] and d["none"] == 0
    assert d["bars"][0][1:] == [d["median"] - 2, d["median"] + 2]
    [early] = _draw(([40, 38], 0), start="00:00", at=["23:57", "00:30"])
    assert early["slots"] == 63 and early["at"] == [0, 33] and early["text"][3:] == ["00:00", "00:15", "00:30", "00:45"]
    [foot] = _draw(([40], 0), start="08:00", at=[None])
    assert foot["empty"]
