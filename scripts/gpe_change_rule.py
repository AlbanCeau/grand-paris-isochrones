"""The change rule at the Grand Paris Express's stations beside the published change times (NOTES.md 2026-12-30, VB2).

    uv run python scripts/gpe_change_rule.py    # no network needed, a minute. Headline in results/gpe_change_rule.json

At the stations of the 2031 network where the Société du Grand Paris gives a time for an existing line, the time the rule would give without one
(scenarios._rule_change_s, the boarding wait taken off), to the nearest platform of that line: without half a platform, as the model takes
it where nothing is published, and with half the existing line's platform. La Défense is left out: its times are from the hall.
"""

import pandas as pd

from idf_transit import results
from idf_transit import scenarios as sc
from idf_transit.corrections import board_wait_s, half_platform_s
from idf_transit.depth import access_depths
from idf_transit.station_platforms import generated


def main() -> None:
    st = sc.stations()
    routes = {c: s.route for s in reversed(sc.sections_for("gpe2031")) for c in s.stations}
    near = sc._idfm_platforms(st.loc[list(routes)])
    feed = sc._platforms_feed()
    gen, down = generated(feed), access_depths(feed).set_index("stop_id").depth_m
    rows = []
    for r in sc.sgp_transfers().dropna().itertuples():
        key = sc._connection_key(r.connection)
        if r.code not in routes or key is None or r.code == "GA28":
            continue
        for line in sc._names(key[1]):
            at = near[(near.code == r.code) & (near.route_type == str(key[0])) & (near.route_short_name == line)]
            if at.empty:
                continue
            p = next(at.sort_values("m").itertuples())
            rule = sc._rule_change_s(st.loc[r.code, "name"], routes[r.code], p, down.get(p.stop_id, 0.0)) - board_wait_s()
            half = half_platform_s(gen[p.stop_id], *sc._idfm_rule()) if p.stop_id in gen else 0.0
            rows.append(dict(station=st.loc[r.code, "name"], line=line, m=round(p.m), published=int(r.seconds), rule=rule, with_half=round(rule + half)))
    d = pd.DataFrame(rows)
    d["gap"], d["gap_half"] = d.rule - d.published, d.with_half - d.published
    print(d.sort_values("gap").to_string(index=False))
    out = {"changes": len(d), "published, median s": float(d.published.median()), "rule, median s": float(d.rule.median()),
           "rule less published, median s": float(d.gap.median()), "rule less published, mean abs s": round(float(d.gap.abs().mean())),
           "with half a platform less published, median s": float(d.gap_half.median()),
           "with half a platform less published, mean abs s": round(float(d.gap_half.abs().mean()))}
    print(out)
    results.record("gpe_change_rule", out)


if __name__ == "__main__":
    main()
