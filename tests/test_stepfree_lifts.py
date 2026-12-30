"""step_free.stop_lifts: a kept stop cut off by stairs gets a way out (ticket #23)."""

import numpy as np

from idf_transit.step_free import ALLOWS_PEDESTRIAN, ALLOWS_WHEELCHAIR, LINK, stop_lifts, walk_flags, wheelchair_islands

P, W = ALLOWS_PEDESTRIAN, ALLOWS_WHEELCHAIR


def graph(edges):
    """(from, to, length_mm, flag) per pair, the same flag both ways."""
    frm = np.array([e[0] for e in edges])
    to = np.array([e[1] for e in edges])
    mm = np.array([e[2] for e in edges])
    flags = np.repeat(np.array([e[3] for e in edges], np.int32), 2)
    return frm, to, mm, flags


def test_pocket_with_a_stop_gets_the_shortest_way_out():
    # main network 0-1-2-3 (step-free); pocket 4-5 reached by stairs 2-4 (20 m) or 3-5 (80 m);
    # stop vertex 6 linked to 5; pocket 7-8 by stairs 1-7, with no stop: stays an island
    frm, to, mm, flags = graph([(0, 1, 50_000, P | W), (1, 2, 50_000, P | W), (2, 3, 50_000, P | W),
                                (2, 4, 20_000, P), (3, 5, 80_000, P), (4, 5, 10_000, P | W),
                                (5, 6, 5_000, P | W | LINK), (1, 7, 15_000, P), (7, 8, 10_000, P | W)])
    lifts, out = stop_lifts(frm, to, mm, flags, np.array([6]))
    assert out["pockets"] == 1 and out["connected"] == 1
    assert lifts.tolist() == [False, False, False, True, False, False, False, False, False]  # stairs 2-4 only
    wf = walk_flags(flags, lifts)
    islands = wheelchair_islands(frm, to, wf)
    assert not islands[[4, 5]].any()  # the stop's pocket joined the main network
    assert islands[8]  # the other pocket is still an island
    assert (wf[2 * 4] & P) == 0  # the longer stairs stay closed to wheelchairs


def test_stairs_leading_only_to_stairs_are_not_linkable():
    # main network 0-1-2 (step-free); stairs 2-3 touch it (linkable, as for everyone);
    # stairs 3-4 and 4-5 lead only to more stairs: a point attached there can't leave step-free
    # (48.84135, 2.31246); pocket 6-7 off stairs 1-6: the island and its stairs 1-6 stay as before
    from idf_transit.step_free import unlinkable_pairs

    frm, to, mm, flags = graph([(0, 1, 50_000, P | W), (1, 2, 50_000, P | W), (2, 3, 10_000, P),
                                (3, 4, 10_000, P), (4, 5, 10_000, P), (1, 6, 10_000, P), (6, 7, 10_000, P | W)])
    assert unlinkable_pairs(frm, to, flags).tolist() == [False, False, False, True, True, False, True]


def test_expressways_are_not_walkable():
    from types import SimpleNamespace

    from idf_transit.network import _is_expressway

    way = lambda **t: SimpleNamespace(tags=t)  # noqa: E731
    assert _is_expressway(way(highway="trunk", motorroad="yes", ref="N 118"))
    assert not _is_expressway(way(highway="trunk", motorroad="yes", foot="yes"))  # a signed exception
    assert not _is_expressway(way(highway="trunk", ref="N 13"))  # an ordinary trunk road with pavements


def test_wheelchair_limited_is_walkable():
    # R5 flags wheelchair=limited with LIMITED_WHEELCHAIR only: it must stay walkable step-free
    from idf_transit.step_free import LIMITED_WHEELCHAIR

    flags = np.array([P | LIMITED_WHEELCHAIR, P, P | W, P | LINK], np.int32)
    assert ((walk_flags(flags, np.zeros(2, bool)) & P) != 0).tolist() == [True, False, True, True]


def test_carriageways_with_separate_pavements_are_not_walked():
    from types import SimpleNamespace

    from idf_transit.network import _pavements_separate

    way = lambda **t: SimpleNamespace(tags=t)  # noqa: E731
    assert _pavements_separate(way(highway="primary_link", **{"sidewalk:left": "no", "sidewalk:right": "separate"}))
    assert _pavements_separate(way(highway="residential", sidewalk="separate"))
    assert _pavements_separate(way(highway="secondary", **{"sidewalk:both": "separate"}))
    assert not _pavements_separate(way(highway="residential", **{"sidewalk:left": "separate", "sidewalk:right": "yes"}))
    assert not _pavements_separate(way(highway="residential", sidewalk="both"))
    assert not _pavements_separate(way(highway="residential"))  # nothing mapped: walkable
    assert not _pavements_separate(way(highway="living_street", sidewalk="separate"))
    assert not _pavements_separate(way(highway="residential", sidewalk="separate", foot="yes"))
