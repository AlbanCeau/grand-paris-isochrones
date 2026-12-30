# Line 15 South: sideways mobility, local connectivity and the gaps in its isochrones (2026-12-12)

Tests of the positions S1–S3 preregistered in NOTES.md ("2026-12-12 — Line 15 South"). Networks: `current`,
`l15s` (current + Line 15 South, Pont de Sèvres – Noisy-Champs), `gpe2031` (whole Grand Paris Express).
Door-to-door transit + walking, median over departures 08:00–09:00, Tue 2026-12-08, 200 m grid. The bus
network is today's on every network. All isochrones come from the live server (`/api/tt`, `/api/route`).

## Definitions

- **Origins** (`origins.csv`, `origins_reach.npz`): 943 centres of populated cells (≥ 50 residents) outside
  Paris, on a 400 m lattice, within 3.5 km crow-fly of a Line 15 South station. The band holds 1.61 M residents.
- **Destination classes**, seen from an origin (`src/idf_transit/l15_south.py`): *paris* (in Paris);
  *corridor* (outside Paris, within 15° of the origin's bearing as seen from Châtelet: its own radial corridor,
  its neighbourhood included); *sideways* (outside Paris, more than 15° away around Châtelet).
- **Bus-then-RER place**: an origin whose median journeys on `current` to at least 3 of 5 Paris targets
  (Châtelet, Gare de Lyon, Montparnasse, Saint-Lazare, Place d'Italie) start with a bus and then an RER or
  Transilien train.
- **Minutes to a platform**: the model's median time on today's network between a cell and the nearest
  Line 15 South station point, plus 2 min from street to platform (the model's value).

## S1 — sideways gains at 30–40 min for bus-then-RER places: mostly wrong by its criteria; the broader form holds

Resident-weighted means over the 943 origins (`sideways.json`, `sideways_by_access.csv`):

| Residents reached | current | l15s | gpe2031 |
|---|---|---|---|
| Sideways, within 30 min | 18k | 32k | 37k |
| Sideways, within 35 min | 53k | 103k | 122k |
| Sideways, within 40 min | 123k | 239k | 293k |
| In Paris, within 35 min | 166k | 173k | 174k |
| Own corridor, within 35 min | 226k | 232k | 235k |

- **The gain is sideways.** Line 15 South about doubles sideways reach (×1.8 to ×1.9 at 30–40 min) and adds
  5% towards Paris. Sideways jobs within 35 min: 37k → 66k.
- **It is concentrated.** Median origin: +12k sideways residents within 35 min; upper quartile +64k; 29% of
  residents gain over 50k. Of the top decile of gainers, 90% are within 1 km of a station (24% of origins are).
- **Bus-then-RER places exist but are not the big gainers.**

| How Paris is reached today | Origins | Residents (origin cells) | Min to Châtelet | Sideways gain within 35 min, l15s − current (mean / median) | Within 40 min (mean) |
|---|---|---|---|---|---|
| Walk, then RER or Transilien | 506 | 194k | 39 | +38k / +8k | +93k |
| Walk, then metro | 188 | 114k | 37 | +81k / +50k | +177k |
| **Bus, then RER or Transilien** | 126 | 49k (12%) | 47 | **+19k / 0** | +51k |
| Walk, then tram | 43 | 21k | 44 | +106k / +54k | +229k |
| Bus, then metro | 45 | 20k | 49 | +22k / +1k | +74k |
| Mixed | 35 | 19k | 44 | +23k / +5k | +73k |

  - They are 13% of origins but 1–4% of the top decile of sideways gainers at 30, 35 and 40 min.
  - Against the GPE's average gain (the median petite-couronne resident: +54k residents within 35 min with
    gpe2031, from results/access/curves.json): 9% of bus-then-RER residents gain more than that sideways with
    l15s, against 27% of all origins and 49% of walk-then-metro origins.
  - Why: they are far from rail by construction, and so also from line 15: 2.0 km crow-fly and 25 min from the
    nearest Line 15 South station on average. The 8 that gain over 50k at 35 min are 0.7 km and 11 min away.
  - Where they are: Créteil (south and east, on the TVM), Champigny, Choisy, Noisy-le-Grand, Chennevières,
    Clamart, Saint-Maur, Gournay, Le Plessis-Trévise. Chennevières, Le Plessis, Villiers, Le Perreux: gain 0.
  - The example that fits S1: central Champigny, 160 m from Champigny Centre. Today bus 108 then RER A, 49 min
    to Châtelet, 1k sideways residents within 35 min; with l15s 410k.
- **Sensitivity** (`sideways.json`, "sensitivity"): with a 10° corridor, or counting every destination outside
  Paris, the mean gain at 35 min moves by 8–11% and the ranking of origins stays (Spearman 0.98–0.99). With 30° the gain
  at 35 min halves (+23k) and bus-then-RER places fall further behind.
- What opens (`sideways_opens.csv`): residents of Vitry, Villejuif, Bagneux, Issy, Montrouge, Boulogne,
  Créteil; jobs in Créteil, Boulogne, Issy, Villejuif, Montrouge.

## S2 — local connectivity beyond walking distance: mostly wrong

`local.json` and `local_*.csv`; origins weighted to the band's 1.61 M residents; l15s − current.

| Minutes to a platform today (any means) | Residents | Sideways residents gained within 35 min | Within 40 min |
|---|---|---|---|
| ≤ 6 | 25k | +348k | +539k |
| 8–10 | 42k | +199k | +378k |
| 12–14 | 129k | +101k | +241k |
| 16–18 | 177k | +38k | +125k |
| 20–22 | 155k | +11k | +54k |
| > 24 | 494k | ≤ +1.4k | ≤ +13k |

- **Beyond 10 min from a platform the gain halves with every 3 min more** (sideways, 35 min: log-linear fits give
  2.6–3.0 min depending on the range fitted; about 4 min for all destinations at 40 min). Closer in it falls
  more slowly: from +348k under 6 min to +199k at 8–10 min.
- **Half the band is out of range**: 50% of its residents are over 20 min from a platform by any means; they
  get 4% of the sideways gain at 35 min. The 24% within 15 min get 77%; the 7% within 10 min get 39%.
- **Today's buses barely extend the stations**: 122k residents (7.6%) reach a platform faster by bus or tram
  than on foot. Residents within 20 min of a platform: 525k on foot, 630k with bus and tram, 799k with metro and
  RER too. Bus and tram add over 35% to the 20-min walk-shed at five stations (Saint-Maur – Créteil, Vitry
  Centre, Châtillon – Montrouge, Villejuif Louis Aragon, Bagneux) nothing at Les Ardoines, Arcueil –
  Cachan and Le Vert de Maisons, and 0.2k and 0.4k residents (+2%) at Bry – Villiers – Champigny and Noisy –
  Champs (`local_stations.csv`).
- **A bus feeder trip today goes at walking pace**: median 22 min from door to platform, 7 of them riding
  (13.8 km/h crow-fly between stops), 8 before boarding, 6 from the bus to the platform.
- **The test** (yardstick: the median gain within a 10-min walk, +258k sideways residents within 35 min): of the
  1.31 M residents beyond a 15-min walk, 1.4k gain as much, 32k (2.4%) half as much. In a weaker sense, 158k
  (12%) see their sideways reach double (and +25k): on the T9 in Vitry, the T7 south of Villejuif, the T6 in
  Châtillon and Clamart, and one metro or RER stop away (L'Haÿ and Chevilly on the M14, Gentilly, Malakoff,
  Montrouge, Cachan). Trams and rail carry them, ordinary buses hardly.
- **Short trips**: residents within 20 min +0.6%, 25 min +2.9%, 30 min +7.4%; 95%, 73% and 53% of that gain is
  within a 10-min walk of a platform.
- **Elsewhere** (176 origins 3.5–12 km from the line): with l15s the mean gain is +1.2k residents within
  40 min; 5 origins gain over 20k (Charenton, Orly Les Saules, Fontenay-sous-Bois).

## S3 — the gaps in the isochrone from Créteil L'Échat: partly right

`gaps.json`, `gaps_cells.csv`, `gaps_holes.csv`, `gaps_stations.csv`. Origin 48.7965, 2.4495 (at the M8
entrance), gpe2031. Envelope: the disc holding 90% of the residents reached within T, without Paris.

| | 30 min | 35 min | 40 min |
|---|---|---|---|
| Residents reached, gpe2031 (current) | 0.67 M (0.48 M) | 1.24 M (0.76 M) | 2.03 M (1.17 M) |
| Envelope: radius, residents | 7.7 km, 1.20 M | 9.2 km, 1.50 M | 10.9 km, 1.99 M |
| Residents of the envelope reached | 39% | 51% | 60% |
| Unreached area | 111 km² | 140 km² | 178 km² |
| of which nobody there (no resident, no job) | 14% | 22% | 29% |
| Residents missed | 729k | 733k | 799k |
| of which within 5 min of the cut-off | 39% | 41% | 47% |
| of which within T at the best departure minute | 27% | 31% | 39% |

- **Not empty land**: the empty part at 35 min (31 km²) is woods and parks 13, Orly airport 4, sports grounds 3,
  farmland 2, rail 2, industry 2, cemeteries 1, water 1.
- **Causes, residents missed at 35 min** (first rule that applies): on a bus or tram and still over T, 52% (a gap
  of 11 min before a 10-min ride of 2.0 km, 11.6 km/h crow-fly); a walk of over 10 min from a rail stop, 27%
  (16 min on average); the rail ride alone over T − 15, 11%; other (lost in access and one transfer), 10%.
- **Reached places are mostly reached on foot**: 61% of the envelope's reached residents by rail then a walk,
  37% with a bus or tram.
- **The named holes** (residents missed on gpe2031, current in brackets):

| Place (residents) | 30 min | 35 min | 40 min | Mechanism at 35 min |
|---|---|---|---|---|
| Vitry, centre and plateau (84k) | 28k (84k) | 3k (80k) | 0.1k (63k) | closed by line 15 + walk, T9, bus 185 |
| Vitry, east of the RER C (6k) | 4.5k (6k) | 0.3k (5k) | 0 | mostly industry and rail |
| Alfortville (44k) | 0 (8k) | 0 (2k) | 0 (0) | not a hole: M8, Le Vert de Maisons |
| Champigny (79k) | 57k (79k) | 39k (79k) | 25k (79k) | line 15, then 12 min for bus 437 or 208 |
| Saint-Maur (73k) | 37k (60k) | 13k (45k) | 0.7k (27k) | bus 111, 317 at 10–12 km/h, or RER A + long walk |
| Choisy-le-Roi (44k) | 26k (33k) | 7k (17k) | 0.4k (5k) | line 15 + T9 south, or RER C + walk |
| Thiais (31k) | 29k (30k) | 20k (25k) | 7k (16k) | TVM or bus 185 only |
| Chennevières (20k) | 20k | 20k | 16k | two buses after Champigny Centre |
| Sucy-en-Brie (25k) | 25k | 23k | 19k | M8 then buses 308, 393 |

  The user's picture (holes at Vitry and Alfortville) is the 30-min one, or the current network's.
- **Station access weighs as much as feeders here.** The click is 1 min from the M8 platform and 8 min from
  line 15's. From line 15's own station point, 122 m away: 1.57 M residents within 35 min instead of 1.24 M
  (0.87 M instead of 0.67 M at 30 min). A line 15 ride of 3–9 min carries ~13 min of access at its two ends.
- **Feeder counterfactual** (not a model run: platform time + wait + crow-fly × 1.3 at the given speed + 2 min
  walk + 1.9 min margin, from the best rail station within 3 km; `gaps_feeder_range.json`): share of missed
  residents brought within T:

| | 35 min | 40 min |
|---|---|---|
| 20 km/h, every 5 min (position P2) | 42% | 50% |
| 15 km/h, every 5 min | 24% | 34% |
| 20 km/h, every 10 min | 26% | 33% |
| 15 km/h, every 10 min | 14% | 17% |
| 12 km/h, every 10 min (about today's) | 8% | 6% |
| Bike, 15 km/h, 2 min to park | 44% | 51% |

## What would unlock the line (inferred; see tickets #33–#35)

Transfer of a "virtual feeder" time to the platform through the measured decay of the gain
(`local_decay_curve.csv`, `local_virtual_feeder_sensitivity.csv`); all destinations within 40 min, per band
resident; the line itself gives +138k.

| Access to the platform | Mean min | Residents within 15 min | Estimated extra residents within 40 min |
|---|---|---|---|
| Today | 21.1 | 376k | — |
| Feeder 20 km/h, every 5 min | 13.9 | 1,012k | +152k |
| Feeder 15 km/h, every 5 min | 15.9 | 758k | +93k |
| Feeder 20 km/h, every 10 min | 16.1 | 671k | +77k |
| Feeder 15 km/h, every 10 min | 17.8 | 467k | +39k |
| Feeder 12 km/h, every 10 min | 19.2 | 396k | +18k |
| Bike 15 km/h, 2 min to park | 12.7 | 1,100k | +218k |

Corridors with the most residents who would save 5 min or more (`local_virtual_feeder.csv`): Pont de Sèvres
north (50k; doubtful, Boulogne has the M9 and M10), Les Ardoines south (44k), Vitry Centre north (41k), Bry –
Villiers – Champigny east-south-east (41k) and north (31k), Champigny Centre north (36k), Pont de Sèvres
west-south-west (32k), Noisy – Champs north (32k), Fort d'Issy south (29k), Arcueil – Cachan south (26k).

## Literature (web review, 2026-12-12)

"Read" = the source's text was read; "extract" = seen only as a search-engine extract, unverified.

- No source read names places that reach Paris only by a bus and then an RER. Nearest: INSEE-APUR 2015 (read):
  Villejuif-IGR, Champigny Centre and Bry-Villiers-Champigny had no heavy transit and below-average transit
  commuting. https://www.insee.fr/fr/statistiques/1285645
- Same source: of 139,200 employed residents within 800 m of the 16 stations (census 2011), a third work in
  Paris (75% by transit) and 10% (14,300) in a commune of another Line 15 South station district (46% by transit).
- Cour des comptes 2024 (read): "L'intermodalité est déterminante pour obtenir une fréquentation satisfaisante
  du GPE"; station-area works delivered two to four years after the sections; three Line 15 South hub studies
  blocked in 2023 (Châtillon-Montrouge, Bry-Villiers-Champigny, Fort d'Issy); 1.41 M inhabitants within 800 m of
  a GPE station, 4.36 M within 3 km.
  https://mobilites.newstank.fr/file/public/1de36dbb371000eeef5c39c59f29e52b/rapport-cour-comptes-exercices-2017-suivants-societe-grand-paris-avril-2024.pdf
- RATP suburban buses: 18.3 km/h in 2000, 14.9 km/h in 2019 (FNAUT 2024, read).
  https://www.fnaut.fr/uploads/2024/02/CONFERENCE-DE-PRESSE-FNAUT-02.pdf
- Access to Châtillon-Montrouge, morning peak 2015: walking 26%, bus 25%, bike 1–2% (Hauts-de-Seine, read).
- SGP brochure 2024 (read): 300,000 trips a day, Pont de Sèvres – Noisy-Champs in 37 min. Opening now set for
  autumn 2027 (SGP press release, 25 June 2026, read).
- Feeders: T9 (open 2021, ~20 km/h, every 4 min, meets line 15 at Vitry Centre; Wikipedia); T10 short of
  Clamart station until ~2038 (Wikipedia); Altival cut to 3.7 km, ~2034 (Wikipedia); Est-TVM apparently
  abandoned (Wikipedia); Tzen 5 through Les Ardoines, end 2027 or early 2028 (extract); Câble C1 open since
  Dec 2025 (extract). No line-by-line bus plan for the opening was found.
- Not found or not readable (ticket #37): the socio-economic file of Line 15 South (pièce H), forecast riders by
  access mode, time savings by pair, the Val-de-Marne EGT sheet, the DRIEA accessibility note (its Vitry Centre
  figures are unverified extracts and are not used here).

Full review with all links: `literature.md` in this folder.

## How it was produced

```
uv run idf-transit live                             # the server, already running
uv run python scripts/l15_south_origins.py          # origins.csv, origins_reach.npz (943 origins, ~3 min)
uv run python scripts/l15_south_sideways.py         # sideways*.json/csv (cache in outputs/l15_south_sideways/)
uv run python scripts/l15_south_local.py all        # local*.json/csv (feeders stage ~19 min)
cd scripts && uv run python l15_south_gaps.py --best-minute [--landuse FILE]   # gaps*.json/csv
```

`gaps_feeder_range.json` is the PI's range-limited feeder and bike, from `gaps_cells.csv` (cell ids, exact
centres from the grid) and `gaps_stations.csv` (inline script; the formula is in the file). Checks made: residents reached equal the server's
`reach_pop` at every T; `/api/route` minutes equal `/api/tt` on 10,959 cells; the sideways cache equals
`origins_reach.npz`; station-to-cell times against cell-to-station on all 943 origins (median difference 0,
90th percentile of the absolute difference 5 min).

## Caveats

- Today's buses on every network: no restructuring around the new stations, no Tzen 5, no Altival.
- The median over the hour penalises infrequent buses (4–5 min over the best minute); see ticket #36.
- GPE stations have one entrance at the station point, on today's streets: walks around Bry – Villiers –
  Champigny, Arcueil – Cachan, Villejuif IGR and Créteil L'Échat run 2.5–4 min over crow-fly × 1.3 (ticket #34).
- One origin for the gaps; reach at 35 min ranges from 0.54 M to 1.57 M within 400 m of it. The cause shares
  are stable (bus or tram 52–58%, long final walk 22–28%), the list of holes shifts by about one 5-min step.
- Feeder and bike figures are transfers and upper bounds, not model runs; bus speeds are crow-fly between stops
  matched by name; the 15° corridor is a convention; whole-minute times.
