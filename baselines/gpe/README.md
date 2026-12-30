# Grand Paris Express baselines (2026-12-06)

Reference results for the GPE scenarios, and the baseline against which tram and bus upgrades
and fantasy scenarios (ticket #11) are evaluated: rerun the same scripts on a new network and
compare.
Settings: median over 08:00–09:00 on Tue 2026-12-08, IDFM transfer times, station entrances;
networks `current` and `gpe2031` (L15 as a ring), all-pairs matrices of that day.

- `histograms.html` / `histograms.png`: travel times over every ordered pair of 200 m cells,
  weighted residents × residents and residents × jobs, current vs GPE 2031, plus time gained
  per pair; Paris + petite couronne, and petite couronne without Paris (menu).
- `paris_pc.json`, `pc_without_paris.json`: the histograms by minute and summaries for every
  phase (l15s, gpe2027, gpe2029, gpe2031). From `scripts/gpe_pairs.py [--no-paris]`, page from
  `scripts/gpe_pairs_html.py`.
- `catchment_summary.json`, `catchment_stations.csv`: residents and jobs within 20 min walk
  of GPE stations, new coverage vs metro/RER/Transilien, walking access to rapid transit by
  area (`scripts/station_catchment.py`).
- `mediocre_access_45min_500k.json`: residents with fewer than 500k residents / jobs reachable
  within 45 min, by area, now and with the GPE, and those the GPE lifts above the line
  (`scripts/mediocre_access.py [--minutes] [--threshold]`).
- `onehour/`: one-hour and 90-minute city summaries (current, gpe2031) and `extent.json`:
  residents inside by area and L15 stations reached (`scripts/one_hour_city.py --minutes 90`,
  `scripts/city_extent.py`).
- Single commutes (Créteil -> Issy / the 8th): `scripts/commute_times.py`.

Findings: see `NOTES.md`.
