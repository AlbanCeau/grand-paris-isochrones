"""The timetable pages (horaires.py, ticket #70): the trains put back in place of works, greyed, and the buses filed by
the département of their origin."""

import re
import zipfile

import pytest

pytestmark = pytest.mark.needs("bundle")


@pytest.fixture(scope="module")
def d():
    from idf_transit import horaires

    return horaires.data()


def test_restored_trains_are_the_feeds(d):
    """Every train full_timetable.py added is a column of the tables, and nothing else is: not the trips it took out
    (their service carries its mark too), nor the generated lines."""
    import pandas as pd

    from idf_transit.network import feed_file

    with zipfile.ZipFile(feed_file()) as z:
        t = pd.read_csv(z.open("trips.txt"), dtype=str, usecols=["route_id", "service_id"])
    added = t[t.service_id.isin(["full-timetable", "full-timetable-night"])].groupby("route_id").size().to_dict()
    got = {d.route_id[r]: n for r, ps in d.patterns.items() if (n := sum(len(d.restored.get(p, ())) for p in ps))}
    assert got == added


def test_the_page_greys_them(d):
    from idf_transit import horaires

    if not d.restored:
        pytest.skip("no works that day")
    r = max(d.patterns, key=lambda r: sum(len(d.restored.get(p, ())) for p in d.patterns[r]))
    page = horaires.line_html(d.slug[r])
    tables = re.findall(r"<table>(.*?)</table>", page.split("</dl>")[1], re.S)
    assert len(tables) == len(d.tables(r))
    for p, table in zip(d.tables(r), tables):
        for row in re.findall(r"<tr>(.*?)</tr>", table):
            cells = re.findall(r"<td([^>]*)>", row)[1:]
            assert {i for i, c in enumerate(cells) if 'class="back"' in c} == d.restored.get(p, set())


def test_buses_by_departement_then_number(d):
    from idf_transit import horaires

    page = horaires.index_html()
    groups = re.findall(r"<summary><b>([^<]*)</b>[^<]*</summary><div class=\"buses\">(.*?)</div>", page)
    codes = [m.group(1) if (m := re.search(r"\((\d\d)\)$", t)) else "" for t, _ in groups]
    assert [c for c in codes if c] == sorted(c for c in codes if c) and "" not in codes[:-1]
    seen = []
    for code, (_, body) in zip(codes, groups):
        rs = [d.by_slug[s] for s in re.findall(r"href=\"/horaires/([^\"]+)\"", body)]
        assert {d.departement[r] for r in rs} == {code}
        names = [horaires._natural(str(d.names[r])) for r in rs]
        assert names == sorted(names)
        seen += rs
    assert sorted(seen) == sorted(d.departement)  # every bus line with a departure, once
    by = {str(d.names[r]): d.departement[r] for r in d.departement}
    assert by["38"] == "75"  # from the Porte d'Orléans
    assert by["3454"] == "77"  # from Malesherbes, outside the region: its terminus's


def changed_lines(scenario):
    """The lines of today a future network runs otherwise."""
    from idf_transit import scenarios

    return {"E", "J"} | {line for s in scenarios.stops_opened(scenario) for line in s.lines}


def test_new_lines_have_their_pages(d):
    """The Grand Paris Express at each stage of the map: every new line in the index, its page's cells the times its network
    routes on, and the rest of that network the current one's trains (so their pages stand for it), the RER E and line J apart."""
    import numpy as np

    from idf_transit import bundle, horaires, scenarios

    if not horaires.stages():
        pytest.skip("missing data: no future network built (idf-transit --scenario gpe2031 bundle)")
    index = horaires.index_html()
    for s in horaires.stages():
        g = horaires.new_lines(s)
        assert {x.route for x in g.section.values()} == {x.route for x in scenarios.sections_for(s)}
        for r, slug in g.slug.items():
            assert f'href="/horaires/{slug}"' in index
            page = horaires.line_html(slug)
            assert ";" not in re.sub(r"<style>.*?</style>|<script>.*?</script>|&[#\w]+;|<[^>]*>", "", page, flags=re.S)
            tables = re.findall(r"<table>(.*?)</table>", page.split("</dl>")[1], re.S)
            assert len(tables) == len(g.tables(r)) == 2
            for p, table in zip(g.tables(r), tables):
                got = [[int(x) for x in re.findall(r'data-s="(-?\d+)"', row)] for row in re.findall(r"<tr>(.*?)</tr>", table)]
                want = g.times(p).T.copy()
                want[-1] = g.times(p, "arrivals")[:, -1]
                assert np.array_equal(got, want)
        lines = bundle.Bundle(bundle.path_for(s), grid=False)._lines()
        pages = horaires.pages_of(s, lines)
        assert len(pages) == len(lines["route_name"]) and set(d.by_slug) < set(pages.values())
        # the other lines run today's trains, but for the RER E to Mantes and the line J it replaces (ticket #73), and
        # line P once it stops at Villiers - Champigny - Bry (new_stops)
        b, today = bundle.Bundle(bundle.path_for(s), grid=False), bundle.Bundle(bundle.path_for("current"), grid=False)
        gone = [p for p, page in enumerate(horaires.pattern_pages(b, today)) if page is None]
        assert {str(lines["route_name"][lines["pattern_route"][p]]) for p in gone} == changed_lines(s)


def test_a_vehicle_links_to_the_page_that_has_it(d):
    """The trip detail's links (horaires.pattern_pages): a train of the map's day, today's or a future network's, is on the page
    its pattern links to. Those a future network runs otherwise than today (the RER E and line J around the branch to Mantes)
    opened today's page, where they aren't: no link."""
    import numpy as np

    from idf_transit import bundle, horaires

    today = bundle.Bundle(bundle.path_for("current"), grid=False)
    assert horaires.pattern_pages(today, today) == [d.slug[int(r)] for r in d.pattern_route]
    for s in horaires.stages():
        b = bundle.Bundle(bundle.path_for(s), grid=False)
        t, lines, own = b.timetable(d.day), b._lines(), horaires.new_lines(s)
        pages = horaires.pattern_pages(b, today)

        def there(p, page):  # whether each of the pattern's trains is a column of the page's tables, by its stops and times
            a, z, o, n = (int(t[k][i]) for k, i in (("pattern_offsets", p), ("pattern_offsets", p + 1), ("time_offsets", p), ("n_trips", p)))
            times = [t[k][o:o + n * (z - a)].reshape(n, z - a) for k in ("departures", "arrivals")]
            names = [str(lines["stop_name"][x]) for x in t["pattern_stops"][a:z]]
            at = own if page in own.by_slug else d
            pub, columns = at.published, []
            for q in at.patterns[at.by_slug[page]]:
                if [str(at.stop_name[x]) for x in pub["pattern_stops"][pub["pattern_offsets"][q]:pub["pattern_offsets"][q + 1]]] == names:
                    columns.append(np.concatenate([at.times(q), at.times(q, "arrivals")], 1))
            has = {x.tobytes() for c in columns for x in c}
            return [x.tobytes() in has for x in np.concatenate(times, 1)]

        gone = [p for p, page in enumerate(pages) if page is None]
        lost = {str(lines["route_name"][lines["pattern_route"][p]]) for p in gone}
        assert lost <= changed_lines(s), (s, lost)
        by_line = horaires.pages_of(s, lines)
        assert not any(all(there(p, by_line[int(lines["pattern_route"][p])])) for p in gone)
        rng = np.random.default_rng(90)
        new = [p for p, page in enumerate(pages) if page in own.by_slug]
        assert new
        for p in [*new, *rng.choice([p for p, page in enumerate(pages) if page], 300, replace=False)]:
            assert all(there(int(p), pages[int(p)])), (s, p, pages[int(p)])
