# Research notes

Observations, hypotheses and what the model says about them. Model settings unless stated:
door-to-door transit + walking, median over departures 08:00–09:00 on the representative
Tuesday (2026-12-08), IDFM transfer times, station entrances; GPE = SGP calendar, run
times and transfer times, L15 as a through-running ring (best case).

## 2026-12-06 — What the Grand Paris Express does (and doesn't)

Baselines saved in `baselines/gpe/`: the reference for evaluating further upgrades (tram,
bus, fantasy scenarios). Every number below comes from a script listed there.

### Observations

1. **The one-hour city barely moves.** Current 2.743 M residents → GPE 2031 2.818 M
   (+75k, +2.7%); L15 South, GPE 2027 and 2029 add almost nothing. The set is limited by
   its farthest pairs, and the GPE runs outside them.
2. **Residents and jobs reachable grow only modestly in the petite couronne.** Over all
   resident-weighted pairs of cells in 92/93/94: mean travel time 65.7 → 59.3 min (−6.5),
   pairs within 60 min 33% → 49%, 62% of pairs faster (29% by 10+ min). Residents × jobs:
   62.7 → 57.1 min, within 60 min 41% → 55%. Paris + petite couronne together: 57.0 → 53.4
   min. The whole distribution shifts by ~5 min rather than the long tail being cut.

### Original hypothesis: disproven

> The GPE would expand the one-hour city out to line 15.

**Disproven by these simulations**, at least under this model: the one-hour city grows by
2.7% and stays centred on Paris, nowhere near the L15 ring.

### Why are the gains modest? Two hypotheses, two tests

**H1 — access to rapid transit stays bad for many residents.** Walking time from each
cell to the nearest metro / RER / Transilien station (`scripts/station_catchment.py`):

| Petite couronne residents | Now | With GPE |
|---|---|---|
| Median walk to a station | 11.6 min (~0.9 km) | 11.0 min |
| Within 10 min | 41% | 44% |
| Within 20 min | 80% | 84% |
| Beyond 20 min | ~900k | ~730k |

The GPE improves access only at the margin; ~16% of petite-couronne residents stay more than
20 min walk from rapid transit (Paris: median 4 min, 99% within 10 min). Still to measure:
the same by **bike** (walking distance stands in for now: 4 min per km at ~15 km/h) and by
**bus** to the station (tickets #6, #8).

**H2 — the GPE doesn't go where people are.** Residents and jobs within 20 min walk of a
GPE station:

- 1.67 M residents, 1.06 M jobs in the catchment — but only **192k residents (11%)** and 84k
  jobs were not already within 20 min of a metro / RER / Transilien station (117k if tram
  stops count).
- L15: 1.33 M residents in its catchment, 90k new. L16: 300k, 72k new.
- 28 of the 59 GPE stations add no resident who wasn't already near rapid transit. Most new
  coverage: Clichy-Montfermeil (32k), Rueil-Suresnes (23k), Aulnay (21k), Vitry Centre (17k).

So H2 is refined rather than confirmed: the GPE does go where people are, but mostly where
they are **already served**. Its effect is faster orbital trips between served places, not
bringing new residents to rapid transit, and the gain per pair (~5 min) is small next to a
~60-min trip.

### The 90-minute city

`scripts/one_hour_city.py --minutes 90 --seeds 1` (Châtelet seed; GPE run warm-started from
the current set), results in `outputs/onehour[/gpe2031]/90min/`; table from
`scripts/city_extent.py`. "L15 stations in the set": a member cell within 400 m of the station.

| | Residents | Paris | 92/93/94 | Grande couronne | Share of 92/93/94 residents | L15 stations in the set |
|---|---|---|---|---|---|---|
| 60 min, current | 2.74 M | 1.89 M | 0.84 M | 0.02 M | 19% | 15 / 36 |
| 60 min, GPE 2031 | 2.82 M | 1.85 M | 0.95 M | 0.02 M | 21% | 23 / 36 |
| 90 min, current | 5.79 M | 1.97 M | 3.33 M | 0.49 M | 75% | 35 / 36 |
| 90 min, GPE 2031 | 6.12 M | 1.97 M | 3.67 M | 0.48 M | 82% | 36 / 36 |

- The 90-minute city moves more (+331k, +5.7%, vs +2.7% at 60 min), but it already spans
  the L15 ring **on today's network** (35 of 36 stations); the GPE completes it and adds
  ~340k petite-couronne residents.
- At 60 min the GPE does shift the city outwards (8 more L15 stations, +110k in 92/93/94,
  −40k in Paris), but the city stays far from enclosing the ring.
- Refined statement: the ring-sized city exists at ~90 min with or without the GPE; the GPE
  doesn't bring it down to 60 min.

### Two populations: car-dependent and transit-dependent (idea, ticket #12)

Petite-couronne commuters may split by where they work. From central Créteil at 08:00
(`scripts/commute_times.py`):

| | Now | GPE 2031 |
|---|---|---|
| to Issy (orbital) | 73 min: people drive | 47 min |
| to the 8th (radial) | 45 min: line 8 / RER | 45 min |

The GPE cuts exactly the orbital trips that push people into cars and leaves the radial ones
alone. If commuters past a transit-time threshold drive, the averages above (all pairs,
weighted by residents x jobs) understate what the GPE changes for the commutes that matter:
the right measure is commuters crossing the threshold. To test with INSEE MOBPRO (observed
mode per commune pair) against our transit times.

### Critique: mediocre transit access is common, and the GPE fixes a third of it in the petite couronne

"Mediocre access": fewer than 500k residents (or jobs) reachable within 45 min by transit
(reach curves of the all-pairs matrices, residents counted where they live;
`scripts/mediocre_access.py`).

| Residents with mediocre access | Now | GPE 2031 | Lifted above by the GPE |
|---|---|---|---|
| Paris, < 500k residents | 0 | 0 | — |
| Petite couronne, < 500k residents | 1.00 M (22%) | 0.67 M (15%) | 332k |
| Petite couronne, < 500k jobs | 1.72 M (38%) | 1.37 M (31%) | 342k |
| Petite couronne, < 500k residents + jobs | 0.54 M (12%) | 0.36 M (8%) | 178k |
| Grande couronne, < 500k residents | 4.93 M (91%) | 4.87 M (90%) | 63k |
| Grande couronne, < 500k jobs | 5.13 M (95%) | 5.11 M (95%) | 19k |

- Mediocre access is not rare: a fifth of petite-couronne residents (over a third for jobs),
  and almost all of the grande couronne.
- The GPE lifts about a third of the petite-couronne cases above the line (~330k residents),
  but ~670k stay below it (1.37 M for jobs), and it does nearly nothing for the grande
  couronne. Consistent with H1/H2: most GPE stations are where rapid transit already is.
- For the median petite-couronne resident: 1.02 → 1.33 M residents and 0.79 → 1.02 M jobs
  within 45 min (+30%): a real gain for those already served.

### 45-minute cities anchored on southern GPE stations

`scripts/onehour_seeds.py --minutes 45 [--exclude-paris]`, seeds Villejuif IGR, Créteil
L'Échat, Bagneux (outputs/onehour[/gpe2031]/seeds_45min[_no_paris]/).

**Paris allowed: gobbled up.** The best 45-min set containing each station also contains
Châtelet and is mostly Paris residents, on both networks:

| Seed | Now: residents, Paris share, shared with the Châtelet set | GPE 2031 |
|---|---|---|
| Villejuif IGR | 1.25 M, 95%, 90% | 1.24 M, 95%, 97% |
| Créteil L'Échat | 0.77 M, 86%, 75% | 0.80 M, 90%, 72% |
| Bagneux | 1.01 M, 97%, 72% | 1.04 M, 98%, 79% |

The GPE makes the pull of Paris stronger, not weaker (Villejuif's set becomes 97% the
Châtelet set).

**Paris excluded: the GPE knits the south together.** Now, three separate small cities of
~0.2 M each that share almost no one (Villejuif 0.20 M, Créteil 0.21 M, Bagneux 0.21 M). With
GPE 2031, the three seeds give the same ~0.39 M city (92–100% shared): one band along L15
South just outside the périphérique, from Issy / Vanves to Créteil. Twice the size of any
local city today. A real L15 effect, but invisible as long as Paris is in reach: a southern
45-min city exists only if Paris is left out.

**Compared with the Paris 45-min city.** Seeds at Châtelet, Montparnasse, Gare de Lyon and
Gare du Nord all give the same set, on both networks: 1.25 M residents (about 57% of
Parisians, 95% of the set in Paris), 55 km².

| 45-min city | Residents | Area | Density | Mean distance to its centre |
|---|---|---|---|---|
| Paris (any Paris seed) | 1.25 M | 55 km² | 22.6k / km² | 3.1 km |
| South without Paris, GPE 2031 | 0.39 M | 30 km² | 12.9k / km² | 3.2 km |
| South without Paris, now (each) | ~0.20 M | 16–22 km² | 9–12k / km² | 1.9–3.0 km |

With the GPE the southern city reaches the same spread as the Paris one (~3 km from its
centre) but has 55% of its area and half its density: a third of its residents.

### Study: going-out venues and the one-hour city (2026-12-06)

**Motivation.** After the 45-min seed maps (inconclusive), the reading was that the "Paris
access premium" (everywhere to everywhere, within the places that count) is essentially the
one-hour city. Test: do the places that count, approximated by going-out venues (bars,
clubs, theatres, concert and performance venues, cinemas, arts centres, museums), sit inside
it? And are inner suburbs inside it better equipped than those outside it?

**Methods.**
- Venues: OpenStreetMap (amenity bar, pub, nightclub, theatre, cinema, arts_centre,
  music_venue; tourism museum; 5.5k) and Sirene establishments (NAF 56.30Z drinking places,
  90.04Z performance venues, 59.14Z cinemas, 91.02Z museums; 8.4k; restaurants 56.10A counted
  apart), each placed in its 200 m tile.
- Areas: the current one-hour city (members + empty neighbours), the 60-min transit
  isochrone from Châtelet (08:00 and 20:00, median over the window), Paris.
- Equal-density comparisons: cells in vs out compared within deciles of residents + jobs.
- Communes: petite-couronne communes with 5k+ residents (115), rank correlations with the
  share of residents inside the city, residents + jobs reachable within 45 min, time to Châtelet.
- East / west: rings around Châtelet x four sectors (residents, median time to Châtelet,
  reach); arrondissements from their outlines; one-hour city searches seeded at Boulogne
  (Marcel Sembat) and Montreuil (Mairie).
- Scripts: `venues.py`, `venue_premium.py`, `east_west.py`, `venue_map.py` (map:
  `outputs/venues/venue_map.html`, venues per 1,000 residents per tile, the city outline and
  the 5 / 10-min-out lines).

**Results.**

| Share inside | One-hour city | Châtelet 60 min (08:00) | Châtelet 60 min (20:00) | Paris |
|---|---|---|---|---|
| Residents | 23% | 67% | 64% | 17% |
| Area | 1.2% (144 km²) | 8% (991 km²) | 7.5% | 0.9% |
| Bars (OSM, 3.6k) | 66% | 87% | 86% | 58% |
| Nightclubs (OSM, 104) | 78% | 85% | 87% | 77% |
| Theatres (OSM, 661) | 46% | 80% | 78% | 44% |
| Cinemas (OSM, 289) | 37% | 76% | 73% | 29% |
| Drinking places (Sirene, 6.8k) | 55% | 83% | 81% | 46% |
| Performance venues (Sirene, 655) | 52% | 82% | 80% | 47% |
| Restaurants (Sirene, 30k) | 62% | 86% | 85% | 54% |

- A tile in the city is x16 more likely to hold a venue than one outside (OSM; Sirene x13),
  **x3–4 at equal residents + jobs**: most of the raw gap is density.
- Petite couronne: tiles inside the city have **x2 the venues per resident** (x2.1 at equal
  density; x1.4–1.5 per resident + job, x1.8 at equal density).
- Communes: rank correlation +0.41 / +0.45 (Sirene / OSM) with the share of residents in
  the city; +0.40 / +0.53 with residents + jobs within 45 min (a little better); communes
  mostly in the city have x1.4–1.5 the venues per resident.

| Commune | In the city | Min to Châtelet | Reach 45 min | Venues per 10k residents (OSM / Sirene) |
|---|---|---|---|---|
| Pantin | 65% | 31 | 3.6 M | 9.0 / 13.3 |
| Montrouge | 56% | 30 | 3.6 M | 4.3 / 5.2 |
| Aubervilliers | 34% | 32 | 2.9 M | 5.7 / 12.4 |
| Montreuil | 33% | 34 | 2.6 M | 5.9 / 9.9 |
| Le Pré-Saint-Gervais | 28% | 32 | 3.1 M | 4.3 / 6.2 |
| Malakoff | 2% | 39 | 3.2 M | 10.9 / 8.8 |
| Vanves | 0% | 40 | 3.0 M | 3.9 / 7.0 |
| Boulogne-Billancourt | 0% | 42 | 2.8 M | 2.5 / 5.1 |
| Petite couronne average | 19% | | | 2.9 / 5.1 |

- East / west: residents within 12 km of Châtelet E 1.43 M, N 1.32 M, W 1.29 M, S 1.20 M.
  15th: 4.5 km, 29 min to Châtelet; 16th: 5.4 km, 30 min; 12th: 4.3 km, 21 min; 17th: 4.1 km,
  23 min. 3–6 km ring: west slowest (28 min vs 25 east); further out the west recovers (best
  reach at 9–15 km). The best city containing Boulogne: 2.70 M (−1.6%), 96% shared, trading the
  eastern edge for the western one (15th 81 → 92%, 16th 80 → 89%, Montreuil 33 → 18%, Pantin
  65 → 52%) but holding only 1% of Boulogne. Seeded at Montreuil: the Châtelet city exactly.

**What you got right.**
- The one-hour city concentrates going-out venues far beyond its share of residents (~60%
  of venues, two thirds of bars, four fifths of nightclubs, for 23% of residents).
- Petite-couronne places outside the city are proportionately less equipped: about half the
  venues per resident, and still x2 at equal density.
- Being in the city does predict more venues relative to population, at tile level clearly,
  at commune level moderately.
- The city leans east because the population leans east and because the west of Paris is
  badly connected: both hold (+11% residents east vs west within 12 km; the 15th and 16th are
  5–9 min slower to Châtelet than arrondissements at similar distance: 12th, 13th, 14th, 17th).
- The 45-min seed maps were inconclusive (your call): not used as evidence.

**What didn't hold, or needed refining.**
- The eight example communes don't split into two clean groups by membership: Pantin and
  Montrouge are mostly in, Montreuil, Aubervilliers and Le Pré-Saint-Gervais partly, Boulogne,
  Vanves and Malakoff out; and membership doesn't order them by equipment (Malakoff, out, is
  among the best equipped; Montrouge, mostly in, below average for Sirene).
- The raw x16 tile gap is mostly density: x3–4 is the fair figure.
- The east lean is real but thin: a west-leaning city is only 1.6% smaller, so in / out of the
  city is a fragile predictor for individual communes; reach within 45 min does slightly better.
- Culture (theatres, cinemas, arts centres, museums: 37–46% in the city) is far less
  concentrated than night life (bars 66%, clubs 78%): suburban municipal venues.

**Refinement: inner Paris vs the rest, and a better model.** On the map (1 km smoothing),
venues concentrate in inner Paris and fade well inside the périphérique; the one-hour city's
edge doesn't follow them. Your proposal, the intersection of the whole region's isochrones,
is the better model once weighted: for each tile, the time within which half of
Île-de-France's residents can reach it by transit (`scripts/common_reach.py`, one pass over
the matrix, 22 s; the strict intersection is empty, as remote villages are beyond 120 min of
everything).

| Predictor of venues (tiles with residents or jobs) | Île-de-France: AUC / ρ | Petite couronne | Paris |
|---|---|---|---|
| In the one-hour city | 0.67 / +0.46 | 0.59 / +0.39 | 0.60 / +0.45 |
| Time for half the region's residents to reach it | 0.78 / +0.73 | 0.71 / +0.68 | 0.73 / +0.69 |
| Time for 90% of them to reach it | 0.73 / +0.59 | 0.67 / +0.57 | 0.73 / +0.69 |
| Residents who reach it within 45 min | 0.79 / +0.76 | 0.72 / +0.74 | 0.74 / +0.71 |
| Residents + jobs it reaches within 45 min | 0.79 / +0.75 | 0.72 / +0.74 | 0.73 / +0.68 |

(AUC: does the measure rank tiles holding a venue above those without one; ρ: rank
correlation with venues within 1 km.)

| Half the region reaches it within | Area | Residents | Share of all venues |
|---|---|---|---|
| 50 min | 2 km² | 0.02 M | 3% |
| 55 min | 15 km² | 0.25 M | 16% |
| 60 min | 57 km² | 1.18 M | 41% |
| 65 min | 120 km² | 2.37 M | 53% |
| 70 min | 213 km² | 3.59 M | 63% |

- The best-placed tile is reached by half the region within 45 min. The 60-min contour is
  inner Paris (57 km², all inside the one-hour city) with 41% of venues; the one-hour city
  (144 km²) holds 58% but with the fingered suburban parts that carry few venues.
- Venues follow **centrality for the whole region** (how many people can get to a place),
  not the one-hour city's everywhere-to-everywhere constraint. Inbound and outbound reach
  are nearly interchangeable here.
- Map: `outputs/venues/venue_map.html`, Lines → Common reach (55 / 60 / 65 min contours);
  hover shows each tile's time.

You were right on both counts: the pattern is mostly inner Paris vs the rest, and the
population-weighted intersection of isochrones predicts venues much better than city
membership (AUC 0.78 vs 0.67; ρ +0.73 vs +0.46).

**More places or fewer people?** (`scripts/venue_density.py`; venues per resident = venues
per km² / residents per km², tiles with residents or jobs; zones from the common reach)

| Zone | km² | Residents / km² | Jobs / km² | Venues / km² | Per 10k residents | Per 10k residents + jobs |
|---|---|---|---|---|---|---|
| Core (half the region within 55 min) | 15 | 16,900 | 41,400 | 150 | 89 | 26 |
| 55–60 min | 42 | 22,100 | 22,300 | 81 | 37 | 18 |
| 60–65 min | 63 | 18,800 | 12,600 | 27 | 14 | 9 |
| Rest of Paris (beyond 65 min) | 15 | 16,400 | 8,200 | 20 | 13 | 8 |
| Petite couronne (beyond 65 min) | 479 | 8,000 | 3,300 | 5.6 | 7.0 | 5.0 |
| Grande couronne | 2,576 | 2,100 | 760 | 1.3 | 6.4 | 4.7 |

- **More places, despite more people.** Against the petite couronne, inner Paris has 2.1–2.8x
  the residents per km², but 14–27x the venues per km²: per resident x5 (55–60 min ring) to
  x13 (core). Resident density works *against* it; the whole advantage comes from venues.
- **Inside inner Paris, partly fewer people:** the core has fewer residents per km² than the
  next ring (x0.76) and 1.85x its venues: per resident x2.4, about 70% from more venues and
  30% from fewer residents (log split).
- **Jobs and visitors:** per resident + job the gaps shrink (core x5 vs the petite couronne,
  instead of x13): venues serve the 41k jobs per km² of the core and its visitors, not only
  residents. The grande couronne is about as equipped per resident as the petite couronne
  (6.4 vs 7.0 per 10k), at a quarter of the density.

**In relative terms:** inner Paris has about **7x the venues per resident** of the rest of the
region with the tight boundary (half the region within 60 min: 57 km², 1.2 M residents, 48
venues per 10k residents: x6.8 vs the petite couronne, x7.5 vs the grande couronne), about
**4.5x** with the wider one (within 65 min: 120 km², 2.4 M residents, 31 per 10k: x4.4 / x4.9).
Per resident + job: x4.1 and x3.1 vs the petite couronne. The core alone: x13.

**Caveats.** City membership is a knife-edge (one optimum among near-equal sets, ~150k
residents 1 min short). Sirene counts legal establishments (some are offices); OpenStreetMap
misses venues (12 music venues tagged in the whole region). Per-tile ratios are noisy (the map
leaves tiles under 100 residents without a ratio and offers 1 km smoothing). The map's in / out
rates count every tile (petite couronne 8.4 vs 4.3 per 10k residents, Sirene), `venue_premium.py`
only tiles with residents or jobs (8.2 vs 4.2). The grid's `commune` is 75056 ("Paris") for most
Paris cells; arrondissements come from their outlines in `east_west.py`.

### Does the GPE give any place outside Paris a Paris-like centrality? (2026-12-06)

Hypothesis (yours, "cynical"): no, not that much; no place gets an access that matches Paris
on its own. Measure: common reach (`scripts/common_reach.py --scenario gpe2031`,
`scripts/gpe_centrality.py`): residents of the region reaching a tile within 45 min.

| | Now | GPE 2031 |
|---|---|---|
| Best tile in the region (central Paris) | 5.73 M | 5.86 M |
| Inner Paris, median tile (half the region within 60 min) | 3.52 M | 3.61 M |
| Paris, median tile (residents-weighted) | 3.03 M | 3.12 M |
| Best tile outside Paris | 4.09 M, Puteaux (La Défense) = 71% of the best | 4.66 M, Saint-Denis (Pleyel) = 80% |
| Outside Paris at inner Paris's median level (3.52 M) | 24 tiles (1 km²), 8k residents, 48k jobs | 107 tiles (4.3 km²), 40k residents, 119k jobs |
| Outside Paris at Paris's median level (3.03 M) | 117 tiles (4.7 km²), 52k residents | 320 tiles (12.8 km²), 162k residents |
| Outside Paris at Paris's least central tenth (2.15 M) | 721 tiles, 451k residents | 1,528 tiles, 874k residents |

- **Mostly right.** No place outside Paris comes close to the core (the best reaches 80% of
  the peak, at Saint-Denis Pleyel). Places as central as a typical inner-Paris tile go from
  1 km² to 4 km² (against inner Paris's 57 km²): a few hubs (Saint-Denis Pleyel, Saint-Ouen,
  La Défense, Villejuif, Vincennes / Fontenay), with 40k residents.
- **But the GPE multiplies the near-Paris pockets by 2–4**: at the level of the median Paris
  tile, 52k → 162k residents; at Paris's least central tenth, 451k → 874k. That's the
  measurable change: the edge of "Paris-like" centrality spreads to a ring of hubs, not a
  second centre.
- **Paris gains too** (median tile +3%): the GPE also feeds Paris, so the gap with the rest
  narrows less than the suburban gains suggest.
- Biggest gains (residents-weighted mean per commune): Bondy, Aubervilliers, Bobigny
  (+0.75 M each), Gennevilliers, Bois-Colombes, Vitry, Villejuif, Bagneux, La Courneuve, Nogent.

**Against dense inner Paris rather than Paris as a whole** (your objection: the GPE hubs reach
levels that near-Paris suburbs already get, not those of a tile inside a dense Paris
neighbourhood away from the edges of the 16th or the 20th). Paris interior = tiles at least
1 km inside the city boundary (1.33 M residents); residents reaching the tile within 45 min:

| | Typical tile (residents-weighted median) | Best tile |
|---|---|---|
| Paris interior, today | 3.21 M (least central tenth 2.40 M) | 5.73 M |
| Paris edge (< 1 km from the boundary), today | 2.61 M | |
| Maisons-Alfort: today / GPE | 1.22 / 1.56 M | 3.42 / 3.95 M |
| Romainville: today / GPE | 1.37 / 1.59 M | 2.05 / 2.65 M |
| Montreuil: today / GPE | 1.34 / 1.46 M | 3.14 / 3.26 M |
| Vincennes: today / GPE | 2.53 / 2.54 M | 3.98 / 4.24 M |
| Saint-Denis: today / GPE | 1.37 / 1.63 M | 3.61 / 4.51 M |
| Saint-Ouen: today / GPE | 2.47 / 3.00 M | 3.75 / 4.53 M |
| Villejuif: today / GPE | 1.26 / 1.90 M | 2.33 / 3.33 M |
| Petite couronne, median resident: today / GPE | 1.03 / 1.34 M | |

- **Right:** the GPE hubs' best tiles (3.3–4.5 M) are what the best tiles of near-Paris
  communes already have today (Maisons-Alfort 3.4, Vincennes 4.0, La Défense 4.1). A commune's
  typical resident stays at 1.5–2.5 M with the GPE (Saint-Ouen, 3.0, the exception), against
  3.2 M for a typical interior-Paris tile. The petite couronne's median resident goes from 32%
  to 42% of that level.
- Outside Paris, residents at the level of a typical interior-Paris tile: 35k today, 94k with
  the GPE (2 → 7 km²); at the interior's least central tenth: 289k → 591k (17 → 38 km²), against
  1.33 M living in the interior itself.
- Nuance: Romainville sits well below that (best tile 2.05 → 2.65 M), so "the level
  Maisons-Alfort's best tile gets" is the better comparison.

**Why the gains are mitigated: the core vs the arcs** (`scripts/reach_split.py`; your reading:
the gains are real and sometimes spectacular in relative terms, but suburban residents mostly
already reach the core, which has a much larger population than any arc the GPE adds).
Residents reachable by the average petite-couronne resident (4.47 M), split by destination:

| | Within 45 min: Paris + rest = total | Within 60 min: Paris + rest = total |
|---|---|---|
| Now | 0.53 + 0.60 = 1.13 M (47% Paris) | 1.40 + 1.77 = 3.17 M (44% Paris) |
| GPE 2031 | 0.56 + 0.84 = 1.40 M | 1.48 + 2.54 = 4.02 M |
| Gain | +0.04 Paris, +0.24 rest = +0.27 M (+24%) | +0.08 Paris, +0.77 rest = +0.85 M (+27%) |
| Relative gain per resident | median +13%, p90 +68%; 18% gain 50%+ | median +25%, p90 +85%; 21% gain 50%+ |
| Already reach half of Paris's 1.97 M | 21% of residents | 74% of residents |

- **Right:** the GPE barely changes access to the core (+0.04 / +0.08 M from Paris); within an
  hour three quarters of petite-couronne residents already reach half of Paris, and Paris is a
  fixed ~45% of their reach, so relative gains are damped (median +13% / +25%). The spectacular
  gains are a tail (a fifth of residents gain 50% or more).
- **Not quite:** the core does not dwarf the arcs in aggregate. The non-Paris part of a suburban
  resident's reach is already as large as the Paris part (0.60 vs 0.53 M at 45 min; 1.77 vs
  1.40 M at 60 min), and the GPE's gain comes 87–90% from it (+40% at 45 min, +43% at 60 min).
  For the best-placed origin, the reachable non-Paris population (5.4 M within 60 min) is far
  larger than Paris. What the arcs lack is density per area: they add reach without adding
  places that each concentrate access (the centrality results above).

**Where along the time budget the GPE gains most** (your reading from the map's Gain mode:
the average resident gains most at 70 min, +483k residents and +215k jobs). From the reach
curves (residents-weighted, every minute):

| Average resident of | Gain peaks at | Peak gain | Densest travel time today | Relative gain peaks at | Gain at 45 / 60 / 90 min |
|---|---|---|---|---|---|
| Île-de-France, residents | 72 min | +485k (+12%) | 74 min | 58 min (+16%) | +122k / +393k / +370k |
| Île-de-France, jobs | 70 min | +215k (+9%) | 67 min | 56 min (+11%) | +72k / +190k / +163k |
| Petite couronne, residents | 69 min | +999k (+21%) | 67 min | 55 min (+28%) | +275k / +854k / +570k |
| Petite couronne, jobs | 66 min | +445k (+15%) | 58 min | 52 min (+19%) | +169k / +419k / +248k |

- Why there: the gain at a budget T is the gap between two cumulative curves, roughly the time
  saved x the number of people at T minutes. It peaks where travel times are densest (~70 min
  for the region's average resident, the grande couronne lengthening trips), and the absolute
  peak matches an equivalent saving of 3–4 min region-wide, 5–6 min in the petite couronne.
- The relative gain peaks earlier (52–58 min): at shorter budgets the base is smaller.
- So "+483k at 70 min" is the GPE's effect measured where most trips are, not a sign that it
  serves long trips best.

**With travel-time decay instead of a cut-off** (your objection: the 70-min peak is a function
of the region's size, and 140 min of commuting a day is something people avoid). Each reachable
person weighted by f(t), how willing people are to make a t-minute trip
(`scripts/decay_access.py`, from the reach curves; shapes to be calibrated on observed commutes,
ticket #12). Average resident's decay-weighted access to residents, now → GPE 2031:

| Decay | Petite couronne | Paris | Grande couronne | Île-de-France |
|---|---|---|---|---|
| exp, tau 15 min | 232k → 272k (+17%) | 517k → 526k (+1.7%) | 68k → 73k (+7%) | +9% |
| exp, tau 25 min | 841k → 960k (+14%) | 1.43 M → 1.45 M (+1.6%) | +7% | +8% |
| exp, tau 40 min | 1.98 M → 2.18 M (+10%) | 2.83 M → 2.86 M (+1.2%) | +6% | +6.5% |
| logistic, half at 45 min | 1.58 M → 1.94 M (+23%) | 3.28 M → 3.37 M (+2.6%) | +9% | +13% |

Jobs: petite couronne +8% to +16%, Paris about +1%.

- Discounting long trips shrinks the absolute gains (petite couronne: +40k people at tau 15
  against +1 M at the 70-min cut-off) but not the relative ones: the steeper the decay, the
  larger the petite couronne's relative gain (+10% → +17%), since its base of short trips is small.
- Against Paris, the GPE closes **11–20% of the petite couronne's gap** (net of Paris's own
  gain): from 45% to 52% of Paris's level at tau 15, from 48% to 58% with the logistic.
- Consistent with the rest: a real gain for the petite couronne that narrows the gap with
  Paris by a sixth or so, nothing for Paris itself, little for the grande couronne.

### A critical reading of the GPE, and its limits

**What supports it:** the one-hour city grows 2.7% and never reaches the L15 ring; only 11% of
the residents near GPE stations weren't already near rapid transit (28 of 59 stations add
nobody); no place outside Paris approaches the core (the best hubs reach what the best
near-Paris tiles have today); with long trips discounted, the petite couronne closes only
11–20% of its gap with Paris, Paris gains nothing, the grande couronne little; ~670k
petite-couronne residents stay below the "mediocre access" line. Set against the project's
cost, a sceptical verdict is easy to write.

**What the model can't see (mostly in the GPE's favour):** crowding and capacity (no capacity
limits: relief of the RER A / B / D and line 13, a main justification, is invisible);
reliability (timetables, not punctuality); land use (population and jobs frozen while the
bet is development around stations); airports and Saclay trips (L17, L18) that resident and
job counts barely register; reorganised feeder buses (ticket #5). Assumptions cutting both
ways: L15 as a ring and SGP's run times are best cases, 120 s station access may be
pessimistic, off-peak service is not measured.

**A fairer test:** observed commuter flows (MOBPRO, ticket #12) x minutes saved, valued with
the official French appraisal values of time, against the cost: a cost per hour saved
comparable with standard appraisals (ticket #14; costs to be checked from official sources).
Still blind to crowding, so a lower bound on benefits.

### Pending

- Bike and bus access to stations (H1).

## 2026-12-06 — Position, preregistered: what really moves access

Stated **before** any test, to keep track of what holds and what doesn't. In the user's words,
lightly edited:

> The Grand Paris Express's middling results are not only a function of land use, but of
> assumptions of middling transit to and from the stations themselves. Some interventions
> would have a very large effect on access, both counting how many people can reach jobs and
> other people, and how many places are connected to other places:

- **P1 — Station access time.** Access times to stations matter a lot, and large halls with
  escalators are the wrong way about it. Engineering should focus on large-capacity elevators
  aiming for **under 90 seconds from street to platform**.
- **P2 — Feeder buses.** Buses at an average **20 km/h, every 5 minutes, in six directions from
  every station** matter a lot: 2 km cost only ~6 more minutes, and this transforms access to
  the service.
- **P3 — Density around stations** is the largest lever to maximise access.
- **P4 — Cycling** would offer very large benefits to riders in terms of access times.

These are "a few" among others. Tests and what would count against each (proposed design, to
amend; ticket #15):

| | Scenario | Measures | Against the position if |
|---|---|---|---|
| P1 | Every rail station's street-to-platform time set to 90 s each way (GPE stations: today's model 120 s; IDFM pathways: median 84 s, but many deep or long stations far above), current and GPE networks | one-hour city, residents / jobs within 45 / 60 min, decay-weighted access, common reach | the gain is small next to the GPE's own (e.g. under a third of it) |
| P2 | Feeders per ticket #5: 20 km/h, 5-min headway, six directions per station (or the "virtual feeder" upper bound) | same | the gain is small next to the GPE's, or confined to a few stations |
| P3 | Residents and jobs moved to within 800 m / 10 min walk of stations (same totals), current and GPE networks | same, per resident | it does not beat P1 and P2 per resident |
| P4 | Bike, and bike + transit (ticket #8) | access times, reach, one-hour city | the gain is small for typical riders |

"Large" needs a yardstick: the GPE's own effect (baselines/gpe/) is the natural one.

## 2026-12-06 — Data check: planned works on the representative day (Tue 2026-12-08)

`representative_weekday` picks the Tuesday with the most trips in total, which avoids holidays
but would not notice a single line's works. A check of the IDFM feed (rail, metro and tram
only, per line, per hour and per stop, against Tue 2026-12-15):

- **No station or section closed** in 07:30–10:30, and no rail stop in Île-de-France loses
  more than half its calls over the whole day.
- **Fewer trips in the morning peak on four lines:** J (31 vs 39 trips/h at 07–09h, Herblay,
  Cormeilles, Val d'Argenteuil, Mantes branch), 7B (23 vs 29/h, all day), E (about −5% at the
  peak, Rosny-Bois-Perrier 19 vs 32 calls) and T4 (normal peak, no service after 21h: evening
  works, outside the window).
- **This is probably not all works.** The annual timetable change most likely falls on Sunday
  2026-12-13 (not checked against an official source), so 12-08 runs the 2026 timetable and
  12-15 the 2027 one. J and E run more trips on every day after 12-13. The feed alone can't
  separate the two causes; T4's evening gap is the one clear works pattern.
- **Effect on the results: probably small.** With 2–3 min headways, slightly lower frequency on
  7B costs well under a minute of median wait; the J branches are the most affected (about
  +1 min). Not rerun. Short-notice closures are not in the static feed at all.
- Bus lines not checked. The feed has no metro or tram trips on 12-01, so Tuesday 12-08 is
  the first one with complete data.
- **Decision (the user, 2026-12-06): the current baseline is fine.** Tuesday 2026-12-08 stays
  the representative day; no rerun.

## 2026-12-07 — Step-free network: preregistered prediction and model (ticket #7)

*Terms: **the walker** is an able-bodied walker (uses stairs, 4.8 km/h), the model of every other
result here; the step-free figures compare with it. Earlier drafts said "everyone": not everyone
can walk at 4.8 km/h.*

Stated **before** any step-free result. **Prediction (the user):** the step-free one-hour city on
today's network holds **under a quarter** of the walker's residents (the walker's: 2.743 M).

**Model decisions (the user, 2026-12-07):**
- **Streets:** no `highway=steps` and no ways tagged `wheelchair=no` (steps tagged
  `wheelchair=yes` or `ramp:wheelchair=yes` kept). Elevator ways are walkable, as for the walker.
  Kerbs, slopes and surfaces are not in the data.
- **Stops:** `wheelchair_boarding` 2 (no) excluded, after inheriting the parent station's value as
  GTFS says. **Unknown (0 or empty) counts as accessible.**
- **Metro: stations decide.** Trip flags are ignored on the metro (IDFM flags every metro line
  but 14 as not accessible): a ride between two accessible stops counts, so the accessible ends
  of lines 4, 11 and 12 do.
- **Other modes:** trips flagged `wheelchair_accessible` 2 are excluded; **unknown counts as
  accessible** (19% of bus trips).
- **GPE:** every GPE station and trip is step-free (as designed).
- Transfers between accessible stops keep IDFM's declared times (no step-free penalty);
  station entrances are kept for accessible stops (IDFM's pathways carry no step information).
- Lifts are assumed to work (no out-of-order share).

**First look (the user, 2026-12-07, live step-free isochrones; before any one-hour city result):**
"sobering already, there are whole swathes of Paris with close to no rapid transit". In Paris,
step-free rapid transit is line 14, the accessible RER/Transilien stations and the trams; the
metro counts only at its accessible stations; the rest is buses.

### Results (2026-12-07)

One-hour city, same rules as the walker's (both ways within 60 min, median 08:00-09:00, Tue
2026-12-08; step-free networks keep their base network's day, the filtered feed's busiest
Tuesday being 12-15):

| | Walker | Step-free | Step-free share |
|---|---|---|---|
| Current network | 2.743 M | **1.935 M** (16.3% of the region), 2.03 M jobs | 71% |
| GPE 2031 | 2.818 M | **2.004 M** (16.9%), 2.09 M jobs | 71% |
| GPE gain | +75k | +69k | |

- **The prediction was wrong:** 71%, not under a quarter. The step-free city is still a large
  centre (RER, trams, line 14, accessible buses).
- **But the GPE doesn't close the gap:** 808k residents now, 814k with the GPE. All of its
  stations are step-free, yet the step-free city grows by the same amount as the walker's: the
  GPE runs in the suburbs, while the loss is in Paris.
- **Whole arrondissements are out of reach.** Most of north-eastern and eastern Paris (11e, 19e,
  20e, part of the 12e), served only by the metro, is outside the step-free city, which reaches
  instead along the RER A/E and tram corridors into the suburbs. Maps in
  `outputs/onehour/{current-stepfree,gpe2031-stepfree}/`.
- **From one origin (east Paris, 08:00):** a wheelchair user loses 15-29 min to most of the
  region, and 30+ min to 424k residents. Within 15 min they reach about half the residents and a
  third of the jobs (live map, Show: Time lost vs walker).

**Optimistic on the transit side.**
- Stairs inside stations are not modelled: IDFM's pathways carry no step information, and IDFM
  transfer times are kept between accessible stops.
- Unknown flags count as accessible, and lifts always work.
- Street side: only the steps mapped in OSM.

**Open issue: cells faster step-free than for the walker.** From Nation, Créteil and Saint-Denis,
600-1,100 cells (90-145k residents) come out faster step-free, usually by 1 min but up to 24-31
min, which removing options shouldn't allow.
- **Ruled out:** the median over the departure window (it holds at single minutes, up to
  37 min); station entrances (the same with them off); IDFM transfer times (they only lengthen);
  cell linking alone (only 5-6% of those cells attach to another street).
- **Left:** how stops attach to the two OSM extracts (in the walker's network, a bus stop may
  attach to a staircase), and R5's trip patterns once inaccessible stops are cut out of trips.
- To trace before quoting cell-level step-free figures; the one-hour city totals move by
  little (median 1 min on about 1% of cells). Ticket #7.

### Results, corrected model (2026-12-07)

The walker's streets, walks avoiding R5's non-wheelchair edges, the walker's transfers between kept
stops (validated against PRIM above: never faster than the walker except a 1-min residue on 4
cells; groups A/B within ~3 min of PRIM's wheelchair journeys).

| | Walker | Step-free | Share | Gap |
|---|---|---|---|---|
| Current network | 2.743 M | **1.967 M** (16.6%), 2.05 M jobs | 72% | 776k |
| GPE 2031 | 2.818 M | **2.043 M** (17.3%), 2.10 M jobs | 72% | 775k |

- **The GPE doesn't close the gap:** +76k step-free against +75k for the walker.
- **Figures:** after the holes fix below (before it: 1.963 M / 2.040 M; `scripts/compare_results.py`
  `onehour/current-stepfree@667bf88 onehour/current-stepfree`).
- **Access, median resident, step-free vs the walker (current network):** within 45 min, -13% of
  residents and -20% of jobs; within 60 min, -24% and -26%.
- **Paris's metro-only arrondissements stay outside**, as with the first model. Maps:
  `outputs/onehour/{current-stepfree,gpe2031-stepfree}/`.
- **These replace the provisional 1.935 M / 2.004 M**, which came from the first model.
- **Best case throughout**, with the step-free street optimism largest in the eastern suburbs.

**Holes fixed (2026-12-07, the user spotted them on the reach map).** 730 cells reached less
than half what their neighbours did step-free (51 new holes inside Paris and the first ring,
e.g. 48.8508, 2.3439 in the Latin Quarter).
- **Cause:** their centroid attached to a path a wheelchair can't leave once stairs are out: a
  stepped passage, a courtyard or a terrace. A 10-min step-free walk reached 2-7 street vertices
  instead of thousands.
- **Fix:** grid points no longer attach to those islands (`step_free.restrict_street_layer`:
  27k directed edges, 0.7% of the walkable network).
  - **Stairs stay linkable**, so points attach where they do for the walker. Unlinking stairs too
    sent cells to the next nearest path, often an underground corridor: the level shortcut
    again, 340-959 cells faster than the walker.
  - **Entrances keep the walker's links** (`islands_walkable`). Relinking them gave wheelchairs a
    way into stations that doesn't exist.
- **Result:** the Latin Quarter cell reaches 3.66 M residents within 45 min, 81% of the walker's.
- **Residue:** cells that relinked can be faster step-free than for the walker, because for
  the walker they reach the street by stairs: 84 cells from three origins, up to 31 min. On the 4
  PRIM pairs among them, PRIM's time is closer to step-free's (Créteil → 48.7675, 2.3157:
  PRIM 66, walker 72, step-free 64). So the walker's attachment is the pessimistic one there.
  The tests exclude relinked cells and keep the 1-min rule elsewhere.

**More holes (2026-12-11, found by the exploration agent, `autonomous-exploration/anomalies.md`).**
- **Step-free:** 16 populated cells reached under 10k residents within 45 min where the walker
  reached over 200k (5,984 residents). E.g. 48.84135, 2.31246 (15e): 1,222 residents, its own cell,
  at any time. **Cause:** the point attached to a staircase whose other end leads only to more
  stairs. Stairs stay linkable, and the island rule only saw paths a wheelchair can use, so a
  pocket made only of stairs was never an island. **Fix:** a step-free point attaches only to an
  edge with an end on the main step-free network (`step_free.unlinkable_pairs`, WALKS stepfree6):
  97 grid cells, 35 populated, 9,400 residents.
- **Walker:** 48.70978, 2.18796 near Orsay reached 308 residents in 120 min, against 217k within
  45 min 100 m away. **Cause:** attached to the N 118, which R5 lets pedestrians walk because it
  ignores `motorroad=yes`; its 1.3 km edges lead only to interchanges. **Fix:** expressways get
  `foot=no` (`network.fix_osm`, FIX_VERSION 5): 971 grid cells attached to one, 78 populated,
  3,085 residents.
- **The page** no longer fills around an origin that reaches under 20 cells (it drew rings,
  e.g. 333k residents within 45 min from the 15e cell); it says the point is cut off.
- Figures above are before the rebuild; networks, bundles and matrices still to recompute.

**Cells reached through their doors (prototype, 2026-12-11, the user's idea).** Instead of a cell's
centre attached to the nearest edge: the cell's doors (street vertices in it and at the ends of its
points' edges), each with the median walk from it to the cell's 25 m sample points (within 100 m of
a street). Arriving = min over doors (arrival + median), which folds into one egress table per cell;
leaving = one walk from all doors, each starting at its median (`doors.py`, Rust `doors.rs`).
- **Holes:** gone without special rules. 15e pocket step-free: 1,222 → 1.14 M residents within
  45 min (destinations in Paris and the inner suburbs); Orsay on the N 118: 0 → 38k (367k within 60).
- **Figures move** (walker, 20.9k destination cells, within 45 min): Châtelet −3.3%, north-west Paris
  −4.8%, Montreuil −10.5%, Créteil −1.9%, La Défense −4.3%, Saint-Denis +10.4% (leaving through all
  its doors beats its centre's attachment). Typical cell 0–1 min later, p90 2–3: the walk to a typical
  home is now counted. Step-free: same pattern, but La Défense −22% (+4 min for every cell: its
  doors' medians on the slab without stairs are long; to check).
- **La Défense checked (2026-12-11): the +4 min is the doors approximation, not the network.**
  From 16 points of the cell (48.8918, 2.2380), our own step-free walk to the La Défense stops is
  0.2-3.3 min (two points cut off), median ~1.5 min; the centre gives 1.2, the doors 4.7. The station
  is in the middle: every point is near it, but far from most other points, so the best door's median
  walk to the cell is 333 m. Fix to try: per (stop, cell), the median walk from the stop to the
  cell's points ("stop medians"), for both arriving and leaving: still one table per cell.
  - **PRIM** (80 requests, Tue 2026-12-15 08:00, 5 points x 8 destinations): its wheelchair walks
    equal its walker walks (1.9-3.5 min from every point): it filters stops and vehicles, not
    stairs. Same arrival from all 5 points (same train). Model - PRIM, median: walker centre +1.8,
    doors +2.4; step-free centre -2.9, doors -0.9 (mean absolute 3.9 vs 3.6).
  - **Valhalla** (OSM, `pedestrian` type `wheelchair` vs `foot`, to PRIM's stop coordinates): on
    the slab the wheelchair walk is 2-5x the foot walk at 6 of 16 points (e.g. 174 m vs 612 m), so
    our step-free access there (walker's station entrances, lifts assumed) is the best case.
- **Stop medians (2026-12-11), the fix:** per (stop, cell), the median over the cell's points of the
  walk from the stop (Rust `stop_medians`), for arriving and leaving. Within 45 min (walker, 20.9k
  cells): Châtelet −1.7%, north-west Paris −4.0%, Montreuil −9.2%, Créteil +0.7%, 15e −0.1%, La Défense −3.4%,
  Saint-Denis +16.7%; step-free La Défense −11.3% (doors −21.7%). Tables 4.46 M entries vs the doors'
  5.33 M (Paris + inner suburbs), built in 4.6 s.
- **Our street walks vs public pedestrian routers (300 pairs of home points, 0.3-3 km, half within
  1 km of a point in north-west Paris, half over Paris and the inner suburbs; shortest paths, on-network part):** ours /
  Valhalla foot (OSM) median 0.997, 94% within 10%; ours / IGN itinéraire pedestrian (BD TOPO, not
  OSM) 0.995, 92%; ours / OSRM foot 0.979, 96% (OSRM routes by time, 1.5% longer than the others);
  step-free / Valhalla wheelchair 0.997, 94% (random home pairs rarely meet stairs: wheelchair/foot
  1.00 for both). Worst pair (+34%): a point attached 19 m off, to an estate road that walks around;
  not a missing path. Pairs and answers: private/peds/ (not in the repo).
- **Stairs targeted (2026-12-11):** of 4,000 random home pairs (0.3-2 km, Paris and the inner
  ring), stairs lengthen the step-free walk by 10%+ for 240 (6%); 14 were impossible step-free with
  today's linking, 0 with the stair-pocket rule. On 100 of them + 20 controls:
  - **Step-free distance, ours / Valhalla wheelchair:** median 0.997, 86% within 10% (controls 95%).
    The stretch over the walk: ours 1.17, Valhalla 1.14 (median).
  - **Bug found:** R5 gives `wheelchair=limited` ways LIMITED_WHEELCHAIR, never ALLOWS_WHEELCHAIR,
    and the step-free walks kept only the latter: 774 directed edges (ramps beside steps) were closed.
    Fixed in `walk_flags` (best case: limited counts). No test pair changed.
  - **Rule difference:** steps tagged only `ramp=yes` (a generic ramp, often a bike or pram gutter):
    Valhalla's wheelchair profile seems to pass them, we don't (48.8161, 2.3249 to 48.8143, 2.3287:
    ours 707 m, Valhalla 420 m). **Settled (the user, 2026-12-11): kept as is, no further work on
    step-free.** In the user's words: checked against an external API, our rules are always more
    permissive than it, and step-free access is a best case.
  - **PRIM walking-only** (`direct_path=only`, 50 pairs x walker/wheelchair, 100 requests): the
    wheelchair walk equals the walker's on all 40 stair pairs: PRIM doesn't avoid stairs. Its walks
    are longer than everyone's (ours / PRIM 0.905 on stair pairs, 0.963 on controls; ours / Valhalla
    0.993, ours / IGN 0.983), at an implied 1.26 m/s for the 1.333 asked.
- **openrouteservice (2026-12-11, `api.heigit.org/openrouteservice`; `api.openrouteservice.org` is
  gone since 2026-11-24), same 120 pairs.** Walking, ours / ORS foot: median 1.000, 95% within 10%
  (controls 100%): a fourth reference agreeing. Wheelchair detour (wheelchair / foot, same engine) on
  the 100 stair pairs: Valhalla 1.14, ours 1.17, ORS default 1.21, ORS strict (kerbs <= 3 cm,
  incline <= 6%, good surfaces) 1.28; no route: ours 0, Valhalla 2, ORS 13, ORS strict 21 (and 6 of
  the 20 controls: kerbs and surfaces are rarely mapped, so strict mostly cuts off the unmapped).
- **Methodology (the user, 2026-12-11): step-free here is a best case, stairs the only obstacle.**
  Kerbs, slopes, surfaces, widths, works and broken lifts are obstacles too for wheelchair users, so
  external wheelchair routers should come out longer or equal; the bad outcome would be ours slower.
  Measured: ours longer than ORS default by > 5% on 3% of stair pairs (shorter on 11%), than Valhalla
  on 8% (mostly steps tagged only `ramp=yes`, which Valhalla passes and ORS doesn't); longer than both
  on 4 pairs (3744, 3736, 1406, 371: to look at). Never on the controls.
  Not modelled, and each makes the real trip longer or impossible (so the gaps reported are lower
  bounds): gates and chicanes at the entrances of voies vertes and parks (passable on foot and by
  bike, a pain or impassable in a wheelchair; OSM maps some as `barrier=cycle_barrier` /
  `kissing_gate` nodes, sometimes with `wheelchair=no`, but R5 reads no barrier nodes), kerbs
  without lowered crossings, slopes, rough surfaces, narrow pavements, works, broken lifts and
  escalators (IDFM publishes real-time lift status).
- **Pair 562 (Nogent-sur-Marne):** walking ours 757 m, IGN 818, Valhalla 3,419, ORS 3,374. Ours
  takes the pavement of a road bridge mapped in Aug 2026 (way 1546642065); IGN's independent data
  agrees: the other two miss the crossing. Not ours to fix.
- **Pair 414 (Neuilly / Puteaux), step-free:** ours 1,793 m, Valhalla 2,967, ORS none. Ours rolls
  ~200 m down `primary_link` slip roads of Boulevard du Général Kœnig tagged `sidewalk:right=separate`
  (pavement mapped as its own way, which presumably has steps): R5 walks carriageways whose pavements
  are mapped separately. 24,758 roads in the extract have separate (or no) pavements on both sides,
  3,947 on one side. A rule to consider: no walking on a carriageway whose pavements are mapped
  separately (risk: gaps where the separate pavements aren't joined up).
- **Rule (the user, 2026-12-11): no step-free path is off limits to a walker** (a vertex reached
  step-free but not by the walker, or sooner, is an error). On one street layer: no edge is walkable
  step-free but not for the walker. From 3,000 home points: 6 break it (0.2%), all because the
  step-free start attaches elsewhere (it avoids stair pockets; the walker sits on a staircase leading
  away): up to 147 vertices reached only step-free, others up to 247 s sooner (48.68797, 2.37358).
  Fix: one attachment rule for both (no attaching to stair pockets: `unlinkable_pairs`, from the base
  network), so the rule holds by construction. It moves 232 of 304k cell centres for the walker (100
  populated, 25.6k residents); their 10-min reach: median x1.02, 12 more than doubled, 3 halved.
- **Carriageways whose pavements are mapped separately (rule written, `network._pavements_separate`,
  not adopted):** tested street-only on today's extract. 148k more directed edges unwalkable; the 300
  walking pairs barely move (ours / Valhalla 0.997 -> 1.005, / IGN 0.995 -> 1.004, / OSRM 0.979 ->
  0.992; 9 pairs change by > 5%); pair 414 not fixed (another slip road without pavement tags); and
  holes: 4 of 2,000 home points lose over half their 10-min reach (48.88656, 2.33125, Place Blanche:
  1,961 -> 94 vertices) where the separate pavements aren't joined up. Needs a guard before use.
- **Decision (the user, 2026-12-11): stop medians and one attachment rule, adopted.** `settings.Model.cells`
  "stops" (default; "centre" keeps the old model); bundles keep R5's table in grid_r5/. Networks and
  bundles rebuilt the same day with the expressway rule, the stair-pocket rule on every network and
  `wheelchair=limited` walkable; matrices, reach maps and the one-hour city are stale until recomputed
  (the user: "everything outside the isochrones will be stale after this").
- **Cost:** whole region 38 s per network (8.3 GB peak); egress tables +20% entries (13.1 M vs 10.9 M),
  so the matrices' propagation about +20%.
- **"Best door + its median" overstates** against each point's own best door: 26 s median at 200 m
  (p90 70 s), 13 s at 100 m (a 2 x 2 km area of north-west Paris, walking only).
- **Tile-to-tile walking (overlay of tile boundary vertices, cliques inside tiles):** exact (0.0 s
  gap with the doors values) but not cheaper in Paris: at 200 m a quarter of vertices are boundary
  vertices and the cliques have 2.2× the street graph's edges; queries 1.3 vs 1.4 ms, 0.8 ms at 1.6 km
  tiles (13 s to build). Walking isn't where the matrices' cost is.
- **A vertex field** makes any resolution nearly free: 22k vertices searched in 1.4 ms, a 160k-point
  5 m lattice from them in 0.8 ms (browser, a 2 × 2 km area of north-west Paris).
- **Full matrices, before / after (2026-12-11, all 7 networks; 12-06 matrices, centre model and old
  street rules, against today's).** Residents reachable from a populated cell, population-weighted
  mean: walker networks −1.1% within 30 min, −0.4% within 45, −0.1% within 60 (jobs within 45 −0.3%);
  step-free −0.2%, +0.5%, +0.4%. Per cell within 45 min: p10 −8%, median −0.5%, p90 +7%; residents
  whose reach moves by over 20%: 0.3% lose, 1.0-1.4% gain. Comparisons hold: GPE 2031 vs today +11.8% →
  +11.7%, step-free vs walker −33.4% → −32.8%. Communes over 20k residents (45 min, today's network):
  Garges-lès-Gonesse −3.7%, Neuilly-sur-Marne −3.1%, La Garenne-Colombes −3.0%; Saint-Mandé +4.2%,
  Achères +2.7%, L'Haÿ-les-Roses +1.5%. The user: "pretty negligible but at least it's cleaner".
  One-hour cities not yet recomputed.

**Build and matrix optimisations (2026-12-11), each checked against R5 and the recorded baselines.**
- **Builds:** street layer saved once per OSM extract and reused (B3); no walking tables in the
  network file, built on demand (B1: 2.16 GB -> 0.36 GB a file); no R5 centre table in bundles by
  default (B2, `--r5-grid` for IDF_CELLS=centre and the identity checks); per-stop tables in 5 km bands
  (1.4 GB instead of ~8 GB) without the door step; snapper ~2x faster (candidate stamps, edge boxes),
  same answers on 3.3 M points. A network: ~1.3 min instead of ~2.75. Every array of the rebuilt
  bundles identical to before. `--jobs 2`: a network load needs ~7.2 GB of heap (8 GB cap); the
  per-stop tables already use every core, so two jobs gain little unless R5 networks are rebuilt.
- **Matrices:** exact pruning of the egress tables (prune.rs: 47% of entries kept) on the engine's
  CPU and GPU paths and in bundles; rows identical; ~8% faster, because the GPU time per batch of 64
  origins is ~55% transit search (~350 ms), ~30% propagation, ~15% transfers and CPU (IDF_GPU_TIMING).
  Matrices stored packed once complete (blocks of 64 rows, row differences, zlib): 6.36 GB -> ~0.54 GB,
  checked block by block; reads 7 ms a row, ~1 s for 2,000 rows. The 7 kept 2026-12-06 matrices packed:
  42 GB -> 4.4 GB.
- **Parity:** R5 (verify_fastraptor, IDF_CELLS=centre): 435 of 435 cases identical, GPU batches included;
  engine_regression (2,000 isochrones, both cell models, tagged): identical; JVM tests 36 passed.
- **GPU transit worklists (2026-12-11, tried):** merge, scan and transfers over lists of what changed
  (indirect dispatches) instead of every (origin, stop/pattern): exact (R5 parity 435/435, GPU 356
  origins; GPU = CPU tests incl. lists over 4.2 M entries), but transit 340 -> 319 ms per batch of 64
  and rows 9.6 -> 9.4 ms (~2%): the dense passes were cheap, the scans themselves cost. Batches of 128
  origins: 8.7 ms a row; 256: 9.5. Per batch of 64, roughly: transit ~320 ms, propagation ~150-220 ms
  on the GPU, upload/read-back ~40 ms, and ~190 ms of Python between them (converting 64 x 304k
  results, GIL with the walk threads); CPU preparation 3.3 ms an origin on one thread, in threads.
- **Matrices propagate to the cells with residents or jobs only (2026-12-11, the user):** the matrix's
  columns and the only cells its reach curves weigh (the same 79,722 cells); the other 224,517 were
  computed and dropped. `travel_time_matrix(destinations=...)`, an egress subset in the GPU's Z-order.
  Rows and reach curves identical (512 rows); CPU path identical; 9.8 -> 8.5 ms a row (13%: the empty
  cells carried few egress entries). Maps unchanged (each cell keeps its own row as an origin).
  Reverted after measuring: GPU worklists (2%), overlapping the GPU with Python (0%), batches of 128 (0%).
  Remaining: 16-bit stop times in propagation (~5%); departures every 2 min or a 90-min cap (lossy).
- **Next, by measured value (old list, before measuring):** the GPU transit scan visits every running pattern each round; only those
  touching a stop improved in the round can change anything (R5's patternsToExplore): exact, maybe
  2-3x on the transit search. 16-bit stop times (~10%) and profile propagation (~20% at most, a large
  rewrite) come after; skipping unreached stops is already done (stop_minimum pass).

**Decision (the user, 2026-12-07): best case throughout.** "I want optimistic assumptions all
around, because my point is more accessibility is needed, and the honest way to support this
position is a best case." Unknown accessibility counts as accessible, stations decide on the
metro, no stairs inside stations, lifts work, no transfer penalty. IDFM's planner is stricter: with
its rules our times match it (median -0.1 min from metro stations toward buses), so every gap
reported here is a lower bound on what wheelchair users face.

**Streets are a best case too (the user, 2026-12-07):** "all areas of Paris are very bad to
wheelchair users, because apparently street parking is more important than usable sidewalks."
- Only the stairs mapped in OSM are removed.
- These count as freely usable at the full walking speed: sidewalk width, kerbs without
  lowered crossings, slopes, surfaces, cars parked on sidewalks and street furniture.
- Real door-to-stop walks are longer and slower, and some are impossible: one more reason the
  gaps are lower bounds.
- **The bias is uneven (the user, 2026-12-07):** Paris consistently prohibits parking on
  sidewalks, many eastern suburbs don't, and sidewalk data (width, kerbs) likely exists for
  Paris only.
  - The model is more optimistic for the suburbs, especially the east, than for Paris: suburban
    step-free figures are the most flattered, and the Paris-suburbs gap is understated.
  - A sidewalk sensitivity run would need suburban data, or an assumption by area.

### PRIM check of the routing (2026-12-07): the step-free street model is wrong both ways

100 PRIM requests on 50 pathological pairs, each with and without Navitia's `wheelchair=true`,
08:00 Tue 2026-12-08, local times at that exact minute (`scripts/validate_prim_stepfree.py`,
`outputs/validation/prim_stepfree.csv`). PRIM is the reference.

| Group (pairs) | Walker: local - PRIM | Step-free: local - PRIM wheelchair | Step-free loss local / PRIM |
|---|---|---|---|
| A: step-free faster than the walker (15) | +0.3 min (mean abs 5.3) | **-8.9** (12.7) | -8.0 / 0.0 |
| B: walker faster once steps are removed (10) | -1.5 (6.1) | **-9.1** (12.5) | -7.5 / 0.0 |
| C: from step-free stations of lines 11 and 14, toward buses (18) | -0.7 (4.1) | -12.0 (**26.4**), 3 without PRIM answer | +39.5 / +48.2 |
| D: from the line 4/12 extension stations (7) | +0.4 (2.1) | -2.3 (2.7) | +32.0 / +35.0 |

- **The walker's routing holds** on these hard cases (medians within 1.5 min of PRIM).
- **The step-free model is too fast in places (A, B).** PRIM's wheelchair journeys take as long
  as the walker's; ours are about 9 min faster, which is impossible.
  - **Mechanism:** with the steps deleted, walks get shorter. Access Nation → RER A takes 161 s
    instead of 137 s, and 10,622 transfers shorten (Argenteuil entrance → platform, 679 → 50 m;
    Mont d'Est, 481 → 39 m).
  - **Why:** R5 attaches a stop or an entrance to the nearest walkable way in 2D, ignoring
    levels. Without its staircase, an underground or elevated platform attaches to a street on
    another level: a shortcut that doesn't exist.
  - **Isolated by a hybrid network:** step-free streets with the full feed reproduce it
    (453k residents faster from Nation). The step-free feed on full streets barely does.
- **And too slow in others (C).** From Maison Blanche or Olympiades to Noisy-le-Grand, PRIM
  routes wheelchair users via line 14 and the RER A in 46 min; ours takes 75.
  - **Why:** with the stairs gone, OSM's underground interchanges break, because lifts are often
    mapped as points, not as routable ways. IDFM's planner knows these transfers are step-free.
- **Lines 4 and 12:** IDFM flags all their stops as not accessible (58 and 62), including the new
  extension stations built with lifts.
  - IDFM's own planner agrees with our model: from those stations, wheelchair users lose about
    35 min (D, error 2-3 min). The station data, not the model, excludes them.
- **Consequence:** the step-free figures above (1.94 M / 2.00 M, the map) are **provisional**:
  their errors run both ways and don't cancel cell by cell. Deleting steps from the OSM file is
  the wrong model.
  - **A better one:** keep the walker's street network and its attachments, which PRIM
    validates. Then take steps out only where the walk itself crosses them (access and egress
    outside stations), and take step-free station transfers from the GTFS (between accessible
    stops, with the walker's walking distances). Ticket #7.

## 2026-12-08 — Step-free: lifts where accessible stops are cut off by stairs (ticket #23), preregistered

Stated **before** the fix is built or any result is run.

**Symptom (the user, live map, 2026-12-08):** "When I compute an isochrone from next to Vitry sur
Seine in step free mode, the routing wants wheelchair users to use bus 182 before they can board
M15. This is systematic and shows up as unflattering isochrones for the step free access, despite
the station being accessible. [...] I think this is pretty unrealistic."

**Cause (ticket #23):** the M15 Les Ardoines stops and their entrance attach to the top of a 20 m
staircase down to the RER platforms. Without stairs that is a pocket of footpath the step-free
walk can't reach, and `restrict_street_layer` removes it; the walker's transfers between kept stops
still reach it, so the only step-free way in is bus 182 then a transfer. 123 stops served by
lines in gpe2031-stepfree (120 in current-stepfree) sit in such pockets, among them
Châtelet - Les Halles, Charles de Gaulle - Étoile, Bourg-la-Reine, Choisy-le-Roi.

**Decision (the user, 2026-12-08): lifts, for all kept stops.** A kept stop (or entrance) attached to
a pocket reachable only by stairs gets a step-free way to the main walking network: the stairs on
the shortest way out (the walker's paths) count as walkable, at the walker's length. Consistent
with the transfer rule (a step-free way between accessible stops is assumed) and with "optimistic
assumptions all around".

**Prediction (the user's position):** the stations are accessible, so the detours are artefacts:
once fixed, M15 at Les Ardoines is boarded directly step-free, step-free access improves around
the affected stops, and the step-free one-hour city grows (the gap with the walker narrows). No
size stated.

### Results (2026-12-08)

`step_free.stop_lifts` at network load: 367 pockets holding kept stops in current-stepfree (369 with
the GPE), all connected, by 550 (556) stair edges, 4.6 km (4.7 km). No served stop is cut off from
the step-free walking network any more (120 / 123 before).

- **Les Ardoines:** M15 is boarded directly step-free, walking 670 s as the walker does. From the
  area, Créteil L'Échat / Villejuif / Bagneux / Champigny take 33 / 33 / 34 / 40 min step-free,
  against 37 / 38 / 39 / 43 with bus 182 before, and 33 / 32 / 34 / 39 for the walker.
- **Locally, access improves** (residents within 45 min, per populated cell, current-stepfree):
  1,508 cells gain over 1% (342k residents live there), 227 over 10%, 44 over 25%. A few cells went
  from reaching almost no one to 100-560k: they can now attach to the lifted pockets. 2 cells lose
  over 1% (at most 18%), not traced.
- **Region-wide, almost nothing moves:** median access +0.1 to +0.3% at 30, 45 and 60 min; the
  step-free 45-min reach is 74.4% of the walker's (74.2% before). One-hour city: 1.970 M (1.967 M)
  on today's network, 2.042 M (2.043 M) with the GPE: unchanged within the local search's noise.
  The gap with the walker stays ~775k.
- **Why so little:** the cut-off stops were still reachable through a transfer from another line,
  as at Les Ardoines; the lifts remove detours of a few minutes around ~370 stops.
- **Checks unchanged:** PRIM's 50 pairs (same medians in every group); the never-faster-than-the-
  walker residue is 81 cells (84 before).

## 2026-12-08 — 45, 60, 75 and 90-minute cities on every network

`scripts/one_hour_city.py --minutes 45|75|90` (6 rail-hub seeds; GPE stages warm-started from
current, gpe2031-stepfree from current-stepfree), outputs/onehour[/<network>]/<T>min/,
`results/onehour/<network>-<T>min.json`; areas from `scripts/city_extent.py` (outputs/onehour/extent.json).
Shown on the map's City tab (45 / 60 / 75 / 90 min selector).

Residents in the best city (M):

| Network | 45 min | 60 min | 75 min | 90 min |
|---|---|---|---|---|
| current | 1.25 | 2.74 | 4.24 | 5.79 |
| L15 South | 1.25 | 2.74 | 4.27 | 5.85 |
| GPE 2027 | 1.25 | 2.74 | 4.27 | 5.85 |
| GPE 2029 | 1.25 | 2.75 | 4.29 | 5.94 |
| GPE 2031 | 1.25 | 2.82 | 4.51 | 6.13 |
| current, step-free | 0.70 | 1.97 | 3.58 | 5.36 |
| GPE 2031, step-free | 0.70 | 2.04 | 3.88 | 5.90 |

- **The GPE's effect grows with the time budget:** nothing at 45 min, +75k (+2.7%) at 60, +276k
  (+6.5%) at 75, +331k (+5.7%) at 90. A 45-min city is all Paris (1.19 of 1.25 M), which the GPE
  doesn't serve.
- **75 min is where the GPE ring city appears:** the GPE 2031 75-min city contains all 36 L15
  stations (29 today); at 90 min today's already reaches 35.
- **The step-free gap narrows in relative terms with time:** 56% of the walker's city at 45 min, 72%
  at 60, 84% at 75, 92% at 90 (current network). With longer budgets, slow detours still fit.
- **The GPE helps step-free more at long budgets:** +542k at 90 min step-free against +331k for the
  walker (every GPE station is step-free); +300k vs +276k at 75; +69k vs +75k at 60.
- **The 45-min step-free city sits further east** (best seed Nation): 0.61 M in Paris and 0.09 M in
  the petite couronne, against 1.19 / 0.06 M for the walker.

## 2026-12-08 — One-hour cities seeded from line 15 stations, preregistered

Stated **before** any run. **Question (the user):** does seeding the one-hour city from the GPE's
line 15 stations change things, for the walker (gpe2031) and step-free (gpe2031-stepfree)?
**Prediction (the user):** "I would guess both will see their perimeter sucked in towards central
Paris": the best city containing each L15 station is pulled towards central Paris rather than
forming around the ring, on both networks.

Method: `scripts/onehour_seeds.py --line 15` (every L15 station of the GPE 2031 geometry as a
seed; per seed, the best set containing it, the search of `one_hour_city.py` without warm start).
Measured per seed: residents, share in Paris, overlap with the reference city (rail-hub seeds),
and where the set's population centre lies relative to the station and Châtelet.

### Results (2026-12-08): pulled in, on both networks

`scripts/onehour_seeds.py --line 15` on gpe2031 and gpe2031-stepfree, 60 min
(outputs/onehour/{gpe2031,gpe2031-stepfree}/seeds_l15/: summary.csv, seeds.png;
`results/onehour/seeds-l15-*.json`). For each of the 36 stations, the best city containing it:

| | Walker (GPE 2031) | Step-free (GPE 2031) |
|---|---|---|
| Reference city (rail hubs) | 2.82 M, 66% in Paris | 2.04 M, 65% in Paris |
| L15-seeded cities, median | 2.82 M, 66% in Paris | 2.04 M, 65% in Paris |
| Contain Châtelet | 36 / 36 | 36 / 36 |
| Share of residents in common with the reference, median | 100% | 96% |
| Station's distance from Châtelet, median | 8.8 km | 8.8 km |
| City's population centre from Châtelet, median | 0.9 km | 1.1 km |
| Centre less than half as far from Châtelet as the station | 35 / 36 | 35 / 36 |

- **Every L15 station's best one-hour city is the Paris city**, with the station hanging on at its
  edge: the centre sits ~1 km from Châtelet, 8.4 km from the station. On 34 of 36 stations the set
  is 90-100% the reference city.
- **The one exception is the east loop:** from Bry - Villiers - Champigny the best city is a
  different, smaller one (1.27 M walker, 0.98 M step-free; 28% / 19% in Paris, centre ~8 km from
  Châtelet). That end of the line is too far from central Paris to share its city.
- **Step-free, the pull is the same,** slightly weaker (96% shared) because the Paris city itself is
  smaller and patchier without stairs.

## 2026-12-09 — Access curves by place of residence: what they say, preregistered

**The user's reading** (stated after seeing `outputs/access_curves/` (compare*.png, time_needed.png), but before
any number below was computed; not blind): "break even with inner Paris is reached at long range
commutes, and the Grand Paris Express won't close the gap for petite couronne at less than 50
minutes. A critique of the project might even be made in the sense that it enables long commutes
that weren't possible before, and that most of the access gains it offers are at these one hour and
more commutes."

Data: walker networks, current vs gpe2031; the population-weighted median resident's reachable
residents and jobs within T (T = 1..120 min), for residents of Paris, the petite couronne (92, 93,
94) and cells within 800 m of a GPE station (`scripts/access_curves.py`, results/access/curves.json).
Tests, fixed before computing:

- **R1, parity only at long range:** the petite couronne's median reaches 90% of Paris's only at
  T ≥ 75 min, today and with the GPE (jobs and residents). *Right* if so on both networks.
- **R2, no gap closing under 50 min:** at every T ≤ 50 min, the GPE closes less than a quarter of
  the petite couronne's gap to Paris (gap = Paris − PC today; closed = PC GPE − PC today).
  *Right* if under 25% at every T ≤ 50, in jobs and residents.
- **R3, gains are at hour-plus commutes:** of the GPE's absolute gain for the petite couronne's
  median resident, summed over T = 1..120, more than half lies at T ≥ 60 min, and the gain peaks at
  T ≥ 60. *Right* if both, in jobs and residents. Reported alongside: the same for the 800 m
  catchment, relative gains, and minutes saved at fixed N (time_needed), which weigh short and long
  commutes differently.

### Results (2026-12-09): right on the gap, but read the gains carefully

From outputs/access_curves/curves.csv (results/access/curves-claims.json). PC = petite couronne,
"catchment" = within 800 m of a GPE station.

| | Today | GPE 2031 |
|---|---|---|
| PC reaches 90% of Paris's median, jobs | 92 min | 71 min |
| PC reaches 90% of Paris's median, residents | 100 min | 89 min |
| Catchment reaches 90% of Paris, jobs / residents | 90 / 97 min | 59 / 65 min |
| PC as a share of Paris at 30 / 45 / 60 min, jobs | 10% / 30% / 70% | 11% / 38% / 80% |

| GPE effect on the petite couronne | Jobs | Residents |
|---|---|---|
| Gap to Paris closed at 30 / 45 / 50 / 60 / 75 min | 1% / 12% / 20% / 41% / 50% | 2% / 16% / 24% / 42% / 47% |
| Share of the summed absolute gain at T ≥ 60 min (peak) | 69% (63 min) | 76% (67 min) |
| Relative gain at 30 / 45 / 60 / 90 min | +10% / +28% / +18% / +5% | +7% / +31% / +31% / +6% |
| Minutes to reach 0.1 / 1 / 3 / 5 M, saved | 1 / 2 / 5 / 6 | 0 / 2 / 4 / 6 |

- **R1, mostly right.** Today the petite couronne gets within 10% of Paris only at 90-100 min. With
  the GPE that happens at 71 min for jobs (just under the 75-min threshold) and 89 min for
  residents. In the catchment, near the stations, parity comes at about an hour.
- **R2, right.** Below 50 minutes the GPE closes at most 20% (jobs) to 24% (residents) of the
  petite couronne's gap, and 12-16% at 45 min. It closes nothing at 30 min. The catchment does
  better: 35-41% at 45 min, about half at 50.
- **R3, right for the petite couronne**: 69-76% of the absolute gain is at hour-plus budgets,
  peaking at 63-67 min. In the catchment the jobs gain peaks at 56 min, but 59% still lies beyond
  the hour.
- **Caveat to the critique: part of R3 is the S-curve's shape.** A uniform time saving of Δt shifts
  the curve left. The absolute gain is then about slope × Δt, largest where the curve is steepest,
  at 55-70 min. In relative terms the gains peak earlier, at 40-50 min: +28% jobs for the PC,
  +59% for the catchment. The robust form of the point is in minutes saved. The GPE takes 1-2 min
  off short trips, those reaching the first 100k-1M, and 5-8 min off long ones (3-5 M). That fits an
  orbital express line: short trips are dominated by walking and local buses, which it doesn't
  change.
- **"Enables long commutes that weren't possible before" is not quite what the data shows.** At
  90 min the PC median already reaches 89% of Paris's jobs today. The GPE makes long commutes
  faster (5-8 min) more than it makes new ones possible. What it does for hour-plus commutes is pull
  them under the hour: from 61-64 min down to 51-58 min to reach 75% of Paris's jobs.

### Where the time goes, from one typical station (2026-12-09, exploration)

`scripts/journey_anatomy.py`: the GPE station whose catchment curve is closest to all catchments'
(Val de Fontenay, L15; RMS 48k jobs), and the most populated cell 411 m from it. One isochrone on
gpe2031, then each destination's median journey taken apart; averages weighted by jobs per band
of travel time (outputs/journey_anatomy/gpe2031/<station>/: bands.csv, anatomy.png;
results/access/journey-anatomy-gpe2031-*.json).

| Jobs at | Jobs | Walk to station | First wait | RER / Transilien | Metro | GPE | Bus, tram | Transfers | Walk at the end | Rides |
|---|---|---|---|---|---|---|---|---|---|---|
| 0-30 min | 207k | 9 | 2 | 4 | 0 | 1 | 1 | 0.5 | 6 | 1.0 |
| 30-45 | 1.83 M | 9 | 3 | 11 | 2 | 2 | 1 | 4 | 7 | 1.6 |
| 45-60 | 1.79 M | 9 | 3 | 16 | 3 | 6 | 2 | 6 | 8 | 2.0 |
| 60-75 | 0.79 M | 9 | 3 | 21 | 2 | 9 | 5 | 10 | 9 | 2.4 |
| 75-90 | 0.61 M | 9 | 3 | 37 | 1 | 4 | 6 | 12 | 9 | 2.6 |
| 90-120 | 0.57 M | 9 | 3 | 43 | 0 | 4 | 13 | 19 | 10 | 2.9 |

- **A fixed cost of ~20 min before anything moves:** 9 min to the platforms from 411 m away (the
  street detour and the station's pathways: 8.5-11 min to its stops), 2-3 min of first wait, and
  6-10 min of walking at the end. A 30-min budget leaves ~10 min in a vehicle; 45 min leaves ~20.
- **The GPE is a minor share of every band:** 1-9 min on average, at most in the 60-75 band. The
  RER (A and E here) carries most of the ride time at every range.
- **Transfers grow with distance:** 4 → 6 → 10 → 12 → 19 min, from 1.6 to 2.9 rides. Beyond an
  hour, a trip is mostly RER plus transfers plus buses at the far end.

Compared with **Villejuif Louis Aragon** (L15 on the M7 terminus, no RER; origin 385 m away),
`--station "Villejuif Louis Aragon"`, minutes per band (jobs-weighted):

| Jobs at | Jobs (VdF / VLA) | Walk to station | RER | Metro | GPE | Transfers | Walk at the end |
|---|---|---|---|---|---|---|---|
| 0-30 | 207k / 261k | 9 / 7 | 4 / 0 | 0 / 5 | 1 / 2 | 0.5 / 1.5 | 6 / 6 |
| 30-45 | 1.83 M / 1.51 M | 9 / 8 | 11 / 0 | 2 / 12 | 2 / 5 | 4 / 4 | 7 / 6 |
| 45-60 | 1.79 M / 2.09 M | 9 / 8 | 15 / 2 | 3 / 14 | 6 / 11 | 6 / 7 | 8 / 7 |
| 60-75 | 0.79 M / 0.83 M | 9 / 9 | 19 / 8 | 2 / 5 | 9 / 17 | 10 / 11 | 9 / 9 |
| 75-90 | 0.61 M / 0.58 M | 9 / 10 | 29 / 13 | 1 / 4 | 4 / 16 | 12 / 16 | 9 / 9 |

- **Same totals, different carriers:** within 45 min, 2.04 M jobs from Val de Fontenay and
  1.77 M from Louis Aragon; within 60, 3.83 M and 3.86 M. Under 45 min the radial line to Paris
  does the work at both (RER A/E, the M7). The GPE leads only beyond 60 min at Louis Aragon (11-17
  min of ride), where it replaces the RER of Val de Fontenay.
- **The same ~18-20 min fixed cost:** walk to the platforms 7-10 min, first wait 2, walk at the
  end 6-10. The orbital line changes neither, so neither origin gets near Paris's short-range
  access.
- **The hour-long RER commute:** from both origins, the median job in the region is ~52 min away
  (jobs-weighted; quartiles 42-43 and 71-74 min). A job picked at random, from near a GPE/RER
  station in the petite couronne, is about an hour away. Three causes:
  1. the ~20 min of walking and waiting at the two ends;
  2. jobs concentrated in Paris and La Défense, a long ride from the suburbs;
  3. a transfer, often to a bus, for anything off the main line.

  A Parisian has the same structure at a smaller scale (5 min to a frequent metro, jobs nearby),
  hence curves that rise 15-20 min earlier. Caveats: real commutes are shorter than a random job's
  time (people choose where to live and work), and these are timetable times (delays and missed
  connections add to them).
- **A reading of why the one-hour city barely grows with the GPE** (2.74 → 2.82 M; interpretation,
  not tested): the city needs every pair of its cells within 60 min, both ways. A pair of suburban
  cells pays the ~20 min fixed cost of the walks and the first wait before any ride, plus a
  transfer as soon as the trip leaves one line. The GPE saves 1-2 min on short trips and 5-8 on
  long ones; it touches neither the fixed cost nor the transfers to buses at the far end. The pairs
  on the city's edge stay just over the hour. A possible test: take the near-miss cells of the
  one-hour city (1-5 min short) and break down their worst pair's journey the same way. Prediction:
  the fixed cost and transfers, more than the ride, separate them from the hour.

## 2026-12-09 — RER speeds between interchanges (exploration, user question)

Question: how fast is the RER C, and how does it compare with the other RER lines, inside
Paris and the petite couronne? Not a hypothesis test: a timetable measurement.
`scripts/rer_speeds.py` (method and caveats in its docstring), GPE 2031 feed, Tuesday
2026-12-08, all trips. Segments run between consecutive interchanges the train serves
(another RER, GPE lines 15–18 or metro 14 within 400 m); distance along the GTFS shape;
time from departure to arrival, stops included. Results in `results/rer_speeds/gpe2031/`
(and `gpe2031-nom14/` without metro 14).

Speeds weighted by distance, km/h (km of track counted):

| Line | All segments | Paris + PC | Paris (both ends in 75) | PC (incl. crossing the boundary) | Outside |
|---|---|---|---|---|---|
| A | 56.2 (42 km) | 56.2 | 64.6 | 54.7 | — |
| B | 45.0 (129 km) | 46.1 | 50.5 | 45.5 | 41.4 |
| C | 40.1 (92 km) | **33.0** | **29.9** (16 km) | 35.5 | 58.9 |
| D | 50.3 (52 km) | 52.1 | 52.0 | 52.2 | 47.2 |
| E | 50.6 (59 km) | 51.8 | 61.7 | 49.0 | 43.8 |

- The C is the slowest line inside Paris + PC (33 vs 46–56 km/h). The gap is concentrated
  in Paris: 16 km of interchange-to-interchange track there (3x any other line) at ~30 km/h,
  Porte Maillot – Saint-Michel 26 km/h with 8 stops, Saint-Michel – Issy 28 with 7. The other
  lines cross Paris in tunnels at 48–74 km/h with 0–2 stops between interchanges.
- Suburban stopping service is similar on every line (C 41–53, others 37–53 km/h); outside
  the PC the C is the fastest (non-stop BFM – Juvisy trains average 96 km/h over 17 km).
- The B's slowest stretch is also inner: Saint-Michel – Arcueil-Cachan, 30 km/h, 6 stops.
- Caveats: branches beyond the last interchange are not counted, so coverage differs by line
  (A: mostly the central tunnel, which flatters it); the 400 m radius misses Stade de
  France–Saint-Denis ↔ Saint-Denis Pleyel (~500 m); CDG 2 falls in 93 on the boundary layer,
  so the B's airport runs count as PC.

## 2026-12-09 — Which modes the fastest route needs, by time budget (exploration)

`scripts/modes_by_time.py`, current network: 400 random populated cells of each area (weighted
by residents). Of the residents and jobs reached within T, the share whose median journey rides
each mode. A journey counts for every mode it rides (metro + RER in both); "walking only" means
no ride. outputs/modes_by_time/, results/access/modes-by-time-current-*.json.
(`scripts/paris_short_trips.py` is the same at 20 min, classed by the main ride: walking 27% of
residents / 22% of jobs, metro 62 / 68%, bus 7 / 6%, RER 1 / 2%.)

Share of jobs reached within T, Paris residents vs petite couronne residents:

| T | Walking only | Metro | RER / Transilien | Bus | Tram |
|---|---|---|---|---|---|
| 10 min | 85% / 96% | 14% / 2% | 0 / 0 | 1% / 1% | 0 / 0 |
| 20 min | 22% / 49% | 68% / 19% | 2% / 6% | 6% / 19% | 2% / 7% |
| 30 min | 6% / 14% | 81% / 39% | 9% / 20% | 6% / 22% | 3% / 10% |
| 45 min | 2% / 3% | 83% / 54% | 24% / 43% | 7% / 18% | 4% / 11% |
| 60 min | 2% / 1% | 81% / 57% | 35% / 59% | 10% / 20% | 6% / 12% |

- **In Paris, walking gives way to the metro at ~15 min**; the metro is in 80%+ of the fastest
  routes from 30 min on, and the RER only grows past 30 min (35% of jobs at an hour).
- **In the petite couronne, walking holds out to ~20 min** (half of the jobs reached), and the bus
  is the main short-range mode: in a fifth of the fastest routes from 20 min on. The metro only
  catches up past 30 min, and RER and metro are each in ~57-59% of the routes at an hour.
- The same story as the journey breakdown: short-range access in the petite couronne runs on
  walking and buses. The rail network, the GPE included, only matters beyond half an hour.

## 2026-12-12 — Line 15 South: sideways mobility and the gaps in its isochrones, preregistered

Stated **before** any test (the user, 2026-12-12; the basis of the post-publication work on "Grand Paris
Express limitations": what additional transit would really unlock line 15 for the many).

- **S1 — Sideways gains on the southern arc.** On the southern arc of line 15, at **30–40 minute radii**,
  there are places whose only way to Paris is **a bus and then an RER**; they will gain a lot of mobility
  **"sideways"** (orbital, between suburbs) with line 15. Against it if: the places with the largest orbital
  gains at 30–40 min are not bus-then-RER places, or their gains are small next to the GPE's average gain.
- **S2 — Local connectivity.** Beyond the stations themselves, there are places, on the southern arc and
  elsewhere, where **local** connectivity changes a lot with line 15. Against it if: the large changes stay
  within walking distance of the stations.
- **S3 — Sparse isochrones.** Isochrones from line 15 stations are sparse: reach runs along the rail lines
  with gaps between them (the user's example: a click on the southern arc near Créteil, GPE 2031, reach
  strung along L15, M8, RER D and the RER A branches with holes at Vitry, Champigny, Alfortville). The gaps
  have to be explained where they exist; the position behind the question is that **missing local transit
  (feeders)** is what keeps line 15 from serving the many (compare P2 above). Against it if: the gaps are
  mostly land with nobody in it (parks, cemeteries, rail yards, the Seine and Marne, airports, industry),
  or are closed at 30–40 min by walking rather than by any bus.

Method: a research team (agents, a PI reviewing), using the literature (studies of the GPE's accessibility
and of orbital and suburban travel in Île-de-France) and this repo's networks (current vs gpe2031, the
live server's /api/tt, the bundles and matrices). Results below when in.

### Results (2026-12-12)

Figures, tables, method and sources: `results/l15_south/README.md` (scripts `scripts/l15_south_*.py`). 943
origins on a 400 m lattice within 3.5 km of a Line 15 South station (a band of 1.61 M residents), current vs
l15s vs gpe2031, today's buses on all three. "Sideways": destinations outside Paris and more than 15° away from
the origin's bearing as seen from Châtelet.

| Residents reached, mean over the band's origins | current | l15s | gpe2031 |
|---|---|---|---|
| Sideways, within 30 / 35 / 40 min | 18k / 53k / 123k | 32k / 103k / 239k | 37k / 122k / 293k |
| In Paris, within 35 min | 166k | 173k | 174k |

- **S1, mostly wrong by its preregistered criteria (both "against" conditions are met); the broader form holds: the gain is sideways, but bus-then-RER places are not the ones that get it.** (First graded "partly right" by the PI; regraded on the sideways researcher's report: bus-then-RER places are 13% of origins but 1–4% of the top decile, and gain about a third of the GPE yardstick, median 0 at 35 min.)
  - Line 15 South about doubles sideways reach at 30–40 min and adds 5% towards Paris.
  - Places that reach Paris by a bus and then an RER exist: 126 of 943 origins, 12% of residents, 47 min to
    Châtelet (Créteil along the TVM, Champigny, Choisy, Noisy-le-Grand, Chennevières, Clamart).
  - They gain less than the others: +19k sideways residents within 35 min on average (median 0), against +50k
    for all origins and +81k for walk-then-metro places. They are 13% of origins and 1–4% of the top decile of
    gainers. 9% of them gain more than the GPE's average (+54k within 35 min for the median petite-couronne
    resident), against 27% of all origins.
  - The cause: far from an RER, they are also far from line 15 (2.0 km, 25 min to a platform). The few that
    gain a lot are next to a station: central Champigny, bus 108 then RER A today, goes from 1k to 410k
    sideways residents within 35 min.
  - The literature names no bus-then-RER places. INSEE-APUR (2015) flags Villejuif-IGR, Champigny Centre and
    Bry-Villiers-Champigny as without heavy transit; 10% of the station districts' workers work in another
    Line 15 South district.
- **S2, mostly wrong: the large changes stay within about 15 minutes of a platform.**
  - Beyond 10 min from a platform the gain halves with every 3 min more of access time: +348k sideways residents within 35 min at under 6 min
    from a platform, +101k at 12–14 min, +11k at 20–22 min.
  - Half the band's residents are over 20 min from a platform by any means and get 4% of the gain; the 24%
    within 15 min get 77%.
  - Buses hardly extend the stations: 7.6% of residents reach a platform faster by bus or tram than on foot. A
    bus feeder trip takes 22 min door to platform, 7 of them riding. Five stations have no bus shed, or next to none
    (Les Ardoines, Arcueil – Cachan, Le Vert de Maisons, Bry – Villiers – Champigny, Noisy – Champs).
  - The weaker form holds for 158k residents beyond a 15-min walk (12%), whose sideways reach doubles: along
    the T9, T7 and T6 and one metro or RER stop from the line (L'Haÿ, Chevilly, Gentilly, Malakoff, Cachan).
  - Short trips barely change (residents within 20 min +0.6%, 30 min +7.4%), and beyond the band Line 15
    South alone changes nearly nothing (+1.2k within 40 min).
- **S3, partly right: the gaps are populated and mostly a local-transit matter, but milder than described,
  and station access weighs as much as feeders.** From Créteil L'Échat (gpe2031), in the disc holding 90% of
  the reached residents, without Paris:
  - 51% of residents are reached within 35 min (60% within 40); 733k are missed (799k). Only 22% of the
    unreached area is empty (29% at 40 min): woods, Orly, sports grounds, rail, cemeteries.
  - Of the missed, 52% are on a bus or tram that is too slow or infrequent (11 min before a 10-min ride of
    2 km), 27% walk over 10 min from a rail stop, 11% are too far by rail. But 41% are within 5 min of the
    cut-off and 31% within it at the best departure minute.
  - The reached places are reached on foot more than by bus: 61% by rail then a walk, 37% with a bus or tram.
  - Vitry and Alfortville are holes at 30 min or on today's network, not at 35–40 min: Vitry's centre misses
    80k residents today and 3k with the GPE. The lasting holes are Champigny's interior (39k missed at
    35 min, 25k at 40), Chennevières, Sucy and Thiais: all behind a bus.
  - The click, at the M8 entrance, is 8 min from line 15's platform; from the line's own station point reach
    within 35 min is 1.57 M instead of 1.24 M.

**What would unlock the line** (estimates by transfer, not model runs; tickets #33–#35):

| Access to the platforms | Missed residents of the Créteil isochrone brought within 35 / 40 min | Extra residents within 40 min, per band resident (the line itself: +138k) |
|---|---|---|
| Feeder at 20 km/h every 5 min (P2) | 42% / 50% | +152k |
| Feeder at 15 km/h every 10 min | 14% / 17% | +39k |
| Feeder at 12 km/h every 10 min (about today's) | 8% / 6% | +18k |
| Bike at 15 km/h | 44% / 51% | +218k |

- A feeder at P2's standard would be worth about as much as the line; at today's speeds (RATP suburban
  buses: 14.9 km/h in 2019) and a 10-min headway, a quarter of it. Frequency counts as much as speed, and
  the bicycle beats every bus variant.
- Where: Bry – Villiers – Champigny (136k residents would save 5 min or more; its feeder Altival is put off to
  about 2034), Les Ardoines south, Champigny Centre north, Noisy – Champs north, Pont de Sèvres, Fort d'Issy
  south (Clamart), Arcueil – Cachan south.
- Open: model runs of these corridors (#33); the stations' entrances and interchange corridors (#34);
  IDFM's restructured buses, Tzen 5 and Altival (#35); best-minute isochrones (#36); the sources that could
  not be read, among them the line's socio-economic file (#37).

## 2026-12-13 — Straight-line speed at equal distance: Paris, petite couronne, GPE (exploration, user question)

Ticket #39. Question: is transit slower in the petite couronne than in Paris, or are its trips just longer? Over
all pairs of populated 200 m cells in an area, speed = straight-line distance between cell centres / median
minutes (08:00-09:00, the all-pairs matrices), weighted by residents at both ends. Overall, the petite couronne
looks faster (11.7 km/h against 8.6 in Paris) because its pairs are longer (13.4 km against 4.8 km) and longer
pairs ride faster lines. At equal distance it is the other way round:

| Straight-line distance | Paris inside the périphérique (km/h) | Petite couronne today | Petite couronne with GPE (2031) | GPE gain | Gap to Paris closed |
|---|---|---|---|---|---|
| 1–2 km | 5.0 | 4.2 | 4.2 | 0% | 1% |
| 2–3 km | 6.5 | 5.1 | 5.1 | +2% | 6% |
| 3–4 km | 7.7 | 5.8 | 6.0 | +4% | 12% |
| 4–5 km | 8.6 | 6.4 | 6.9 | +7% | 20% |
| 5–6 km | 9.5 | 7.1 | 7.7 | +9% | 27% |
| 6–8 km | 10.6 | 7.9 | 8.9 | +13% | 37% |
| 8–10 km | 11.9 | 9.1 | 10.5 | +15% | 48% |
| 10–12 km | 12.5 | 10.4 | 11.9 | +15% | 73% |
| 12–15 km | — (4 pairs) | 12.0 | 13.6 | +13% | |
| 15–20 km | — | 14.3 | 15.8 | +10% | |

- At equal distance Paris is 20–35% faster from 1 to 12 km: suburban trips are long both because the distances
  are larger and because transit covers them more slowly.
- The GPE does little under 3 km (stations 1.5–2 km apart, deep platforms), adds 13–15% at 6–15 km and closes
  half to three quarters of the gap at 8–12 km, a fifth at 4–5 km: short suburban trips stay on buses and feet.
- Paris is the cells inside the Boulevard Périphérique (its inner carriageway polygonized, 84 km²). Département 75
  is 18 km across with the Bois de Boulogne and de Vincennes, where the census grid puts a few residents: with it,
  the 12–20 km rows were trips to the woods' edges (the user spotted it). Overall figures barely move (8.6 km/h).
- Petite couronne = 92, 93, 94. Pairs over the matrix's 120 min are left out: 0.1% at 15–20 km, 1.7% at 25–30 km
  today (0.4% with the GPE), so the long rows are slightly high, more so today's.
- Overall (mean of speeds / total distance over total time): 45-min city 8.7 / 9.2 km/h, one-hour city 10.2 / 10.8,
  75-min city 11.3 / 11.9, Paris inside the périphérique 8.6 / 9.1, petite couronne 11.7 / 12.2.

Reproduce at commit a38ff01 (`git checkout a38ff01`): `uv run python scripts/pair_speeds.py --bands current gpe2031` (the table) and
`uv run python scripts/pair_speeds.py` (overall), on the all-pairs matrices of today's model (`current`:
b92ec5340123459b, `gpe2031`: c947fdc4bdcecac2; `idf-transit --scenario NAME allpairs` builds them). Results:
`results/pair_speeds_bands.json`, `results/pair_speeds.json`.

## 2026-12-13 — Straight-line speed near GPE stations (exploration, user question)

Ticket #39, after the table above. On the full GPE (`gpe2031`), the same all-pairs speeds (straight-line distance /
median minutes, pairs weighted by residents at both ends) for petite couronne pairs whose both ends are within a
radius of one of the network's 59 GPE stations (not necessarily the same one; the trip needn't use the GPE):

| Straight-line distance | Within 400 m | Within 800 m | Within 1 km | Within 2 km | Whole petite couronne |
|---|---|---|---|---|---|
| 0.5–1 km | 3.6 | 3.6 | 3.6 | 3.6 | 3.6 |
| 1–2 km | 4.8 | 4.2 | 4.2 | 4.2 | 4.2 |
| 2–3 km | 6.7 | 5.6 | 5.4 | 5.2 | 5.1 |
| 3–4 km | 9.1 | 7.3 | 6.9 | 6.2 | 6.0 |
| 4–5 km | 10.8 | 8.7 | 8.2 | 7.2 | 6.9 |
| 5–6 km | 11.9 | 9.9 | 9.3 | 8.3 | 7.7 |
| 6–8 km | 14.0 | 11.6 | 11.0 | 9.7 | 8.9 |
| 8–10 km | 16.4 | 13.7 | 13.0 | 11.4 | 10.5 |
| 10–12 km | 18.1 | 15.4 | 14.6 | 13.0 | 11.9 |
| 12–15 km | 18.9 | 16.6 | 16.0 | 14.7 | 13.6 |
| 15–20 km | 20.8 | 18.6 | 18.1 | 16.8 | 15.8 |
| 20–25 km | 23.5 | 21.2 | 20.5 | 19.1 | 17.9 |
| 25–30 km | 26.2 | 23.5 | 22.7 | 20.8 | 19.1 |
| Residents | 0.21 M | 0.82 M | 1.18 M | 2.72 M | 4.47 M |

- The GPE's speed is concentrated next to its stations: at 4–5 km, pairs within 400 m run at 10.8 km/h, faster
  than Paris inside the périphérique today (8.6); within 800 m they match Paris (8.7), within 2 km they are close
  to the petite couronne's average (7.2 against 6.9).
- Few people get the full effect: 0.21 M residents within 400 m, 0.82 M within 800 m, of 4.47 M.
- Under 2 km the radius hardly matters: walking is as quick as going down to a deep platform.

Reproduce at commit 7ff9735: `uv run python scripts/pair_speeds.py --near-stations gpe2031` (matrix
c947fdc4bdcecac2). Results: `results/pair_speeds_near_gpe2031.json`.

## 2026-12-13 — Reach around stations against Paris, preregistered (user question)

Measure: residents and jobs reachable within 30, 45 and 60 min (all-pairs matrix, today's network and the full
GPE), from the cells within 400 m / 800 m / 1 km / 2 km of each GPE station and each RER station of the petite
couronne, placed in the distribution of Paris (inside the périphérique) residents today.

Position (user, before the run): **R1. Some suburbs are already better connected than Paris proper today: e.g.
Vincennes has better access at 30 minutes than a lot of the 20th arrondissement.** Criteria, set before the run:
right if the median Vincennes resident (commune 94080) reaches more residents and more jobs within 30 min than at
least half of the 20th's residents (75120), today; and at least one petite couronne RER station's 400 m area is at
or above the Paris median at 30 min today. Wrong if Vincennes's median is below the 20th's median on both counts.

Result (`uv run python scripts/station_reach.py`, matrices b92ec5340123459b and c947fdc4bdcecac2; 51 GPE stations
with >= 1000 residents + jobs within 400 m, 84 RER stations; results/station_reach/, results/station_reach.json).
Paris median today: 0.98 M residents / 1.04 M jobs within 30 min, 3.21 / 2.75 M within 45, 5.92 / 3.90 M within 60.

| Reach today, median resident | 30 min res. / jobs | 45 min res. / jobs | 60 min res. / jobs |
|---|---|---|---|
| Vincennes (94080) | 0.57 / 0.44 M | 2.73 / 2.32 M | 5.63 / 3.75 M |
| 20th (75120) | 0.88 / 0.67 M | 2.44 / 2.17 M | 5.14 / 3.57 M |
| Share of the 20th below Vincennes's median | 0% / 1% | 74% / 67% | 80% / 79% |

- **R1 wrong at 30 min, by its criteria; right at 45 and 60.** At 30 min no petite couronne RER area (400 m)
  reaches the Paris median (best: La Défense and Nanterre-Préfecture at 46-47% for jobs; Vincennes 33% for
  residents): half an hour is mostly walking, waiting and the neighbourhood's own density. At 45 min, 6 RER areas
  are at or above the Paris median for residents (La Plaine Stade de France 73%, Vincennes 70%, Nanterre-Préfecture
  62%, La Défense 61%, Stade de France Saint-Denis 60%, Maisons-Alfort - Alfortville 50%); 9 at 60 min.
- Only the station's 400 m: at 800 m no RER area reaches the Paris median at 45 min, and no petite couronne commune's
  median resident does at any budget (Vincennes, the best, is at 2 / 23 / 33% of Paris for residents).
- The GPE (400 m areas) adds little at 30 min (1 station at the Paris median), 6 at 45 min, 26 at 60 (3 today).

**R2 (user, preregistered after R1, before its run):** the "RER lifestyle" (suburban living, commutes over an hour)
does not go away with the GPE; and Parisians may have reason to oppose it if it moves their workplace from the 8th
to the suburbs. Test, set before the run: for Paris residents (inside the périphérique), the residents-weighted
median minutes to a workplace in the 8th (cells within 400 m of Saint-Lazare) against a workplace within 400 m of
each GPE station, with the GPE. Right if, for most stations, the Parisian's median time is longer than to the 8th
today (and the GPE closes less than half of the difference); also, per workplace, the residents of the region within
45 min (the labour pool).

Result (`uv run python scripts/workplace_moves.py`, 4 s; results/workplace_moves.csv, .json). Saint-Lazare: median
Parisian 25.7 min, 79% of Parisians within 30 min; region residents within 45 min 4.79 M today, 4.96 M with the GPE.
For all 51 GPE workplaces the median Parisian's time with the GPE is longer than to Saint-Lazare today (median +19.7
min; best Stade de France 35.1, La Défense 37.7, Saint-Denis Pleyel 38.4; at most 24% of Parisians within 30 min);
the GPE closes a median 10% of the difference (orbital lines barely help radial trips from Paris). Labour pool
within 45 min: no GPE workplace reaches Saint-Lazare's (best Stade de France 4.21 M), but the GPE raises them a lot
(Saint-Denis Pleyel 2.92 -> 3.82 M, Drancy - Bobigny 1.05 -> 2.85 M), and at 60 min the best come close (Saint-Denis
Pleyel 6.73 M, Stade de France 7.00 M against 7.53 M). Not tested: whether workplaces actually move.

### Synthesis: a souped-up RER, not a suburban metro (discussion, 2026-12-13)

Jobs reachable by petite couronne residents (4.47 M), today -> full GPE, today's feeders (`uv run python
scripts/pc_job_reach.py`; all 6.03 M jobs of the region counted):

| | 30 min | 45 min | 60 min |
|---|---|---|---|
| Median resident | 0.11 -> 0.12 M | 0.90 -> 1.14 M | 2.78 -> 3.26 M |
| Residents at or above Paris's 25th percentile | 0.10 -> 0.11 M | 0.18 -> 0.32 M | 0.27 -> 0.92 M |
| Residents at or above the Paris median | 0.02 -> 0.02 M | 0.05 -> 0.12 M | 0.10 -> 0.48 M |
| Residents reaching half of all jobs | 0 -> 0 | 0 -> 0.03 M | 1.77 -> 2.68 M |
| Paris median (share of all jobs) | 1.04 M (17%) | 2.75 M (46%) | 3.90 M (65%) |

Median spacing between consecutive stations (`uv run python scripts/gpe_spacing.py`; RER pairs include express
patterns, so slightly high):

| | Median spacing |
|---|---|
| Metro, inside Paris | 530 m |
| Metro, outside Paris | 880 m |
| Grand Paris Express | 2.07 km (mean 2.3 km) |
| RER, inside Paris | 1.6 km |
| RER, outside Paris | 2.4 km |

- **The GPE reduces the Paris premium at the hour scale, not at 30 minutes.** At 60 min, petite couronne residents
  with the median Parisian's job reach go from 0.10 to 0.48 M; at 30 min about 0.1 M have even the bottom quarter
  of Paris's reach, before and after. Inside the périphérique remains, in practice, the only place where the
  short-commute lifestyle is possible (a few pockets: La Défense/Nanterre, Vincennes, Saint-Ouen).
- **The suburban hour-long commute (the "RER lifestyle") stays; the GPE makes it go further.** Its gains are on
  trips of 45 min or more (1-2 min saved on short trips, 5-8 on long ones); a workplace in the 8th stays 20 min
  closer for Parisians than any GPE station, while suburban sites' labour pools come close to the 8th's at 60 min.
- **It runs like a metro (automatic, frequent) but is spaced like an RER**, four times the Paris metro's spacing,
  with deep stations (2 min entrance to platform each way). Its benefit is concentrated within 400 m; most homes
  are a long walk away. The Paris lifestyle comes from a dense mesh (a station 5 minutes away in any direction),
  which a 2 km-spaced line cannot give without a metro at Paris spacing or good feeders.
- Wording to defend: *"The Grand Paris Express runs like a metro but is spaced like an RER. It makes the suburban
  hour-long commute go further; it doesn't bring the Paris metro's 30-minute lifestyle to the suburbs."*
- Limits: reach, not observed commutes; today's buses as feeders; whether jobs relocate is not modelled.

Line 15 as a ring (`uv run python scripts/l15_ring_pairs.py`; door-to-door minutes between the squares at the 36
L15 stations, by the angle between them seen from the ring's centre; results/l15_ring_pairs.csv):

| Angle apart | Pairs | Straight line | Today | Full GPE | Saved (median) | Today > 60 min | GPE > 60 min |
|---|---|---|---|---|---|---|---|
| 0-30° | 178 | 3.1 km | 31 min | 18 min | 11 | 0% | 0% |
| 30-60° | 220 | 7.3 km | 47 | 23.5 | 23 | 9% | 0% |
| 60-90° | 214 | 11.2 km | 57 | 31 | 24.5 | 33% | 0% |
| 90-120° | 214 | 14.0 km | 58 | 37 | 20 | 40% | 1% |
| 120-150° | 220 | 16.4 km | 60 | 44 | 15 | 49% | 5% |
| 150-180° | 214 | 18.3 km | 61 | 49 | 9 | 50% | 7% |

- Today, from a quarter of the ring outwards, every pair costs about an hour whatever the distance (57-61 min for
  11 to 18 km): the trip goes through Paris. With L15 the time follows the distance along the ring (23 min at 30-60°,
  49 min at 150-180°): an hour buys half the ring, door to door from the station squares (best case).
- The gain peaks at a quarter of the ring (24.5 min saved) and falls to 9 min for opposite stations, but doesn't
  vanish: 69% of opposite pairs still save 5 min or more. Not checked: which routes today's trips take (the
  Châtelet transfers).

## 2026-12-13 — Worst trips within the petite couronne, preregistered (user question)

Measure: for each populated petite couronne cell, the trip time to the other populated petite couronne cells
(all-pairs matrix, 08:00-09:00 median): the worst (max) and the last decile (the time within which 90% of the
petite couronne's residents are reached), today and with the full GPE; mapped.

Position (user, before the run): **R3. The last decile of trips within the petite couronne doesn't move much with
the GPE.** Criteria, set before the run: right if the residents-weighted median of each cell's 90th-percentile trip
time falls by less than 10% (and the worst trip by less than 10%); wrong if it falls by 15% or more.

Result (`uv run python scripts/pc_worst_trips.py`, 6 s; maps results/pc_worst_trips/map_p90.png, map_p99.png;
results/pc_worst_trips.json). The strict worst trip is useless: every cell has some petite couronne destination
over 120 min (isolated cells), today and with the GPE; the 99th percentile stands in for it.

| Per cell, trip time to the petite couronne's residents | Median resident: today -> GPE | Worst-off decile of residents |
|---|---|---|
| Median trip (50th) | 67 -> 59 min (-12%) | 80 -> 71 |
| Last-decile trip (90th) | 83 -> 75 min (-9.6%) | 97 -> 86 |
| Near-worst trip (99th) | 97 -> 89 min (-8.2%) | 111 -> 100 |

- **R3 right by its criteria, narrowly** (-9.6% and -8.2%, under the 10% line): the last decile of trips moves by
  about 8 minutes, like the median trip.
- But the tail of places shrinks: residents whose last-decile trip is over 90 min go from 0.99 M to 0.22 M (99th
  over 90 min: 3.46 -> 1.87 M). The biggest gains are around Clichy-sous-Bois / Montfermeil (L16, ~25 min); the
  south-east (Villeneuve-Saint-Georges, Orly) stays the worst connected.

## 2026-12-17 — Timed departures against IDFM's planner, preregistered (user question)

A user: "my half-hourly line to Châtelet I experience as 45 minutes, not one hour". The map's median over
the hour's 60 departures counts the wait of someone who turns up at random, half the headway on average.
The user's position (stated before testing): with infrequent services people time their departure, so the
median overstates their trip. Method agreed with the user: a timed traveller catches each trip that can
be caught at its latest departure minute (each distinct arrival over the window is one trip, so the least
frequent line on the journey sets how many there are), and their time is the median over those trips,
never above the median over the minutes (`propagation.rs` `timed_pick`, the live server's "Partir : calé sur
l'horaire"). Literature checked first (ticket #36): passengers stop arriving at random above 10-12 min
headways (Ingvardson et al. 2018, Copenhagen smart cards: mean waits 7-10 min at 20-60 min headways).
The user's own practice (a TER aimed to the second, with a backup train) set the timed mode to the best
case: no margin.

Test, `scripts/validate_prim_timed.py`: 59 pairs (origins by residents, destinations by residents + jobs,
20-90 min by the model, half where timing gains the model 5 min or more), 5 requests each across
08:00-09:00 on Thursday 2026-12-17 (PRIM no longer serves 2026-12-08: the bundle got that day's timetable
from the same feed). PRIM shifts each journey's departure to the last moment that still catches it, so a
request gives both the time turning up at random (arrival - request) and the timed duration of the trip
caught (arrival - journey departure).

Expectations, written before the results:
- T1. The timed durations agree with PRIM's as well as the times turning up at random do: the mean
  |model - PRIM| per request within 1 min of each other.
- T2. The wait removed by timing (time at random - timed duration of the same trip) is about the same on
  both sides: medians within 1 min, correlation above 0.7.
- T3. On the pairs where the model gains 5 min or more, PRIM's sampled hour shows a gain of at least
  4 min too (the gain is real, not a model artefact).

### Results (2026-12-17): the gain is real, the timed durations match PRIM as well as the medians do

292 of 295 requests answered on both sides (`results/timed_prim/`, `scripts/validate_prim_timed.py`).
- **T1 right.** Per request, mean |model − PRIM|: 3.6 min turning up at random, 3.5 min for the timed trip
  (median −0.8 and −0.6, model slightly faster on both, as in the earlier pair validation).
- **T2 right on the size, narrowly wrong on the correlation.** Wait removed by timing: model median 5.0 min
  (mean 7.1), PRIM 4.9 (mean 7.1). Correlation 0.68, under the 0.7 set. The largest gaps are PRIM journeys
  that leave at once although a later departure arrives as early by another route: Navitia returns the
  earliest arrival, not the latest departure for it, so PRIM's "timed" side is sometimes not timed at all.
- **T3 right.** Pairs where the model gains 5 min or more: PRIM's sampled hour gains 8.1 min (model 7.5).
  Random pairs: 5.5 (model 4.0). Over the full hour the model's median gain is 5.0 min.
- The user's case (a half-hourly line, 15 min of mean wait) is the upper end: the median pair gains 5-6 min,
  pairs behind infrequent buses or trains 8.

### The large gaps (2026-12-17, exploration, user question)

`scripts/prim_gaps.py` (cached answers only): the model asked for the destination point PRIM was given
(an egress table for the point), in seconds. Point against cell barely matters (cell − point: mean
absolute 0.8 min); the model's median gap to PRIM moves from −0.8 to −0.4 min (most of it the cell's
whole-minute floor). Of 292 requests (`results/timed_prim/gaps_classified.csv`):
- **195 with neither cause below:** median gap 0.0 min, mean absolute 2.7, 90th percentile 5.6.
- **76 (26%) change lines inside one stop:** IDFM's file gives a station's SNCF and RER platforms one stop
  (82 rail stops shared by several lines: Châtelet A B D, Gare du Nord B D H K, Gare de Lyon A D R,
  La Défense A E L U, Neuilly - Porte Maillot C E, Val de Fontenay A E, ...) and declares no time within a
  stop, so the change costs R5's 1-min boarding margin. Model faster by 3.3 min (median), 4.2 (mean).
  L → E at La Défense: 3 min in the model, 6-19 min in PRIM's journeys.
- **21 ride a trip gone from today's file:** PRIM runs a newer timetable than ours (downloaded
  2026-12-04). On 2026-12-17 line L lost 250 of 562 trips (works), J 53, bus 7718 63, the 7B 46. Model
  faster by 9.3 min (median).
- **One unexplained:** Rambouillet (pair 29, −54 min): PRIM takes the 09:54 bus 5302 though the 09:06 and
  the 09:21 TER are in both files, with no booking rule.
- **Rebuilt from today's file** (a validation network, `IDF_DATA_DIR=data/check-20261217 IDF_DAY=2026-12-17`,
  `results/timed_prim/gaps_report_feed20261217.txt`): no request rides a vanished trip any more; point −
  PRIM mean absolute 3.65 → 3.35 min, 90th percentile 11.3 → 9.8. Left: line changes inside a shared
  stop (90 requests, model 3.3 min faster, median), and 15 of the 29 gaps over 10 min where the model is
  slower, all at the ends: a longer walk to the first stop or from the last (Joinville, Bouffémont: the
  point's walk over the 2 km egress table where PRIM walks 17 min), a bus missed by a minute or two.

## 2026-12-17 — Station depth: no open source (exploration, user question)

The model's access time to a platform is the street walk to an entrance plus IDFM's pathway time. Those pathways
are synthetic (1.2 × straight line at 0.95 m/s, `stair_count` empty), so depth is invisible: line 14 (20-25 m
down) gets a median 1 min 17 from the entrance (Maison Blanche 4 s, Gare de Lyon 13 s, Saint-Lazare 16 s), line 2
39 s. Sources checked for depth or access times:
- IDFM: Accès (position, entry/exit), Relations accès (ids), Accessibilité en gare (one level per station). No
  time, depth or level.
- OSM / OpenRailwayMap: tracks and platforms carry `level`/`layer` (an order of storeys), never `ele` or depth.
- IGN BD TOPO 3.5, Paris (2026-09-15, data/raw/bdtopo/): 3D, but the underground metro isn't mapped (1 underground
  "Métro" segment in Paris, against 152 surface or viaduct ones). The underground segments near line 14 stations
  are RER tracks with Z = 30.0 m, a placeholder (the same at Châtelet, Étoile, Nation). Viaducts are right: line 2
  at Barbès, La Chapelle, Stalingrad, Jaurès 8-11 m above the street.
- Depth figures exist only as prose (RATP: line 14 "more than 20 m") or station by station (SGP).
Left: OSM platform `level` as a storey count (not tested for coverage), or depths gathered by hand.

### Depth table from documents (2026-12-17, user request: "download the documents, build the depth table")

`results/depth/` (sources and reuse terms in `results/depth/SOURCES.md`, script `scripts/depth_docs.py <line>`):
- **Existing metro lines, in flights of stairs** (`line_<n>.csv`): no document gives metres for the old network, so
  each station gets the flights between the street and the line's platform by the best entrance, up or down, with a
  mezzanine and lift flag, read from **Albert Guillaumes' drawings** (stations.albertguillaumes.cat: 336 Paris
  stations, exploded 3D views drawn from field sketches and construction plans, built in Inkscape and Blender,
  "© Albert Guillaumes", no licence: consulted and credited, not republished), and how it is built from the **French
  Wikipedia** article (one revision each, `wikipedia_oldid`). Vertical spacing in the drawings is exaggerated: flights
  are read, never metres. Line 1: 7 stations one flight, 18 two. Line 2: 17 two flights down, 3 one, Étoile three,
  the 4 viaduct stations one flight up, 7.8-10.8 m (BD TOPO, right for viaducts).
- **Grand Paris Express, in metres** (`gpe.csv`): SGP's Line 15 South press kit (March 2017, every station: 20.5 m
  Champigny Centre to 51.6 m Saint-Maur - Créteil; Villejuif IGR 49 m for line 15, 37 m for line 14), NGE's Line 15
  West press kit (30 May 2024: Bécon-les-Bruyères 40, Bois-Colombes 32, Les Agnettes 32, Les Grésillons 27) and the
  Rueil - Suresnes Mont-Valérien leaflet (2025: 25 m, 4 levels). SGP: "the Paris metro is on average 10 m below
  the street", consistent with two flights.
- Not used yet in the model: the price per flight or per metre is still to be set.
- Lines 3-14 read by four agents (2026-12-17) under the same protocol, then checked against every station whose
  depth a document states (`results/depth/calibration.csv`). Pelleport and Saint-Fargeau (line 3bis, 8 short flights round a lift shaft:
  48 m at 6 m per flight) settled by the steps: a Commons photo of one flight shows 14 steps (the user counted),
  165 mm per step (Buttes Chaumont's article) gives 16 m for the 7 flights, about 22 m with the platform flight
  (results/depth/estimates.csv), confirmed by the line 3bis article: "les quais des stations Pelleport,
  Saint-Fargeau et Porte des Lilas sont situés entre 19 et 25 mètres sous la surface" (used, midpoint 22 m; Porte
  des Lilas line 3bis was read as 2 flights). Open: the stations each agent was
  unsure of (listed in their notes), branch stations added after the reading (line 7 Villejuif, line 10 Auteuil,
  line 7bis loop).
- Albert Guillaumes' 3D models (12 complexes, 17 stations), `results/depth/guillaumes_3d.csv`: metres, not
  exaggerated, but no reliable street level (entrances drawn rising to their labels), so line-to-line differences
  anchored on a documented depth or the shallowest line's flights. Deep RER: Étoile A 32 m, Nation A 31, Auber A
  32.5, Haussmann E 31.5. Corrects long flights: Trocadéro line 9 24 m (flights 12), République line 3 20.5 (12).

### Châtelet - Les Halles access (2026-12-17, the user's knowledge of the station)

The model reaches the RER (one stop for A, B, D) only through the 3 entrances IDFM's feed connects (Forum - Porte
Lescot and Porte Berger 78 s, Porte Marguerite de Navarre 194 s, straight-line pathways). IDFM's Accès dataset
links the Forum's 5 other entrances to Les Halles (line 4) only: added to the RER in the corrected feed
(`corrections/entrances.csv`, IDFM's own rule: 115-357 s). The user: going down from a Forum entrance to the RER is
reasonably quick (the depth term must stay small here), and line 4's platforms are far from the RER (consistent with
IDFM's declared 5.0 min Les Halles line 4 <-> RER).

### Access rule: IDFM's pathway + a vertical time (2026-12-17, chosen by the user, option 3; to preregister)

Access (and egress) time from a station entrance to a platform = IDFM's pathway time (horizontal: 1.2 x straight
line at 0.947 m/s, per entrance) + **4 s per metre of platform depth**.
- 4 s/m: an escalator at 30 degrees runs about 2 m of belt per metre of depth, at 0.5 m/s standing. Walking down
  fixed stairs is of the same order. One figure for both directions: climbing stairs is slower, but deep stations
  have up escalators.
- Depth: metres where a document gives them (results/depth/gpe.csv, rer_values.csv), else the flights of stairs of
  the depth tables (line_<n>.csv) at **6 m per flight** (calibrated: `scripts/depth_calibration.py`, the 9 old-network stations whose depth a document states, median 6.2 m per flight, 2.8 to 11. At 6 m, 6 of 9 access times within +-30%, median error 26%: the misses are atypical flights, a stairwell of short ones (Pelleport, Saint-Fargeau) or a few very long ones (Porte des Lilas line 3bis). Those use their stated depth, but the stations converted from flights have the same spread, about one in three beyond +-30%. Line 14's deep boxes run 9-10 m per flight but are documented in metres. The user accepts about +-30% on access times), consistent with SGP's "métro parisien ... entre 7 à 15
  mètres sous terre" and two flights as the usual old-metro station. Viaduct stations: their height (BD TOPO), up.
- Overlap, stated: IDFM's straight line partly covers the escalators' horizontal run, so the rule slightly
  overcounts (deducting it would give about 2 s/m). Kept at 4 s/m because IDFM's straight line also leaves out
  corridors.
- Examples: Châtelet - Les Halles RER from Forum - Porte Lescot, 78 s + 22.5 m x 4 = 168 s (2.8 min, model today
  1.3); Saint-Maur - Créteil line 15 (52 m), +208 s (the fixed 2 min GPE access replaced); a two-flight line 1
  station, +40 s.
- Rejected: escalator speed over the straight-line distance (puts flat walking at 0.5 m/s: Porte du Louvre 11 min);
  a fixed flat/escalator ratio from depth alone (2 x escalator length, 2.6 min at Châtelet: plausible, but drops
  IDFM's per-entrance distances).
- Unopened stations (no IDFM pathway): horizontal = the median IDFM pathway at the line 14 extension stations
  (Saint-Denis Pleyel to Mairie de Saint-Ouen, Maison Blanche to Aéroport d'Orly), about 25 s, to compute and state.
- Known limit, accepted (the user, 2026-12-17: layouts vary too much for a stricter rule): where an entrance sits
  right above the stop, the flat part stays IDFM's few seconds and the access is a bit short (line 14 Saint-Lazare:
  16 s + about 22 m x 4 = 1.7 min). A floor on the flat walking (4 m per metre of depth) was considered and dropped.
- Step-free network: lifts, not this rule.
Scripts: `scripts/station_access.py` (pathway access per station), `scripts/bdtopo_depth.py` (reads the archive
`data/raw/bdtopo/D075.7z`, extracts to a temporary folder). Outputs: `results/access/station_access_{14,2}.csv`,
`results/access/bdtopo_depth.csv`.

## 2026-12-17 — Station depth in access times, preregistered (user request: "add the depth tables to the access times and the isochrones")

The corrected feed (`corrections.py`, VERSION 1) now carries the access rule: every entrance pathway of a stop with a
platform depth gets 4 s per metre (depth.py: documents, estimates, Albert Guillaumes' 3D models, flights x 6 m; the
Câble C1 one flight up; a shared stop the mean of its lines). 3,582 of IDFM's 5,089 pathways change; 2 stops without
a pathway get an entrance of their own. GPE stations in the scenarios: 36.5 s (median line 14 extension pathway) + 4 s
per metre (gpe.csv, else the GPE median 25 m), against a fixed 120 s before (Saint-Maur - Créteil 244 s, Bondy 136 s,
Palaiseau 76 s). Also in the corrected feed: the Forum entrances to the Châtelet - Les Halles RER. Not in it: the
transfer rule (not confirmed for this rebuild). Every network is rebuilt (FEED_VERSION 5, step-free on "c1").

Predictions, stated before the rebuild. The user gave none: these are Claude's.
- D1: the one-hour city (current network) shrinks from 2.743 M to between 2.45 and 2.65 M residents (-3% to -11%):
  most trips enter and leave at a two-flight station, about +50 s at each end.
- D2: the GPE's gain on the one-hour city (2031 against current) falls from +2.7% to below +2.0%: its stations'
  access goes from 2 min to 2.5-4 min at each end, more than the old network's.
- D3: residents within 45 min of Châtelet - Les Halles fall by 5-15%.
- D4: against PRIM (the 17 Dec sample), the model's median difference grows by 1-2 min on trips boarding or alighting
  at a station deeper than 20 m, and moves by less than 0.5 min on the others (PRIM shares IDFM's flat pathways).
The baselines were computed before later model changes (timed departures etc.): the comparisons rerun both.

### Results (2026-12-17): D1 narrowly wrong, D2 wrong, D3 and D4 right

The stated baseline (2.743 M) predates the stop medians (2026-12-11). The one-hour cities were never recomputed on
them, so the comparison reruns the search on the cached pre-depth stop-median matrices (`scripts/access_rule_checks.py`,
`results/onehour/*-predepth.json`). The depth rule is then the only change: depth, the Forum entrances, GPE access.

| One-hour city (residents) | before (stop medians) | after (depth) | change |
|---|---|---|---|
| current | 2.740 M | 2.656 M | −3.1% |
| gpe2031 | 2.811 M | 2.726 M | −3.0% |
| GPE gain | +2.6% | +2.6% | none |
| current-stepfree | 1.993 M | 1.930 M | −3.2% |
| gpe2031-stepfree | 2.055 M | 2.001 M | −2.6% |
| GPE gain, step-free | +3.1% | +3.7% | +0.6 pt |

- **D1 narrowly wrong:** −3.1% (2.656 M), just outside the 2.45-2.65 M stated, at its mild end. The city loses
  about 85k residents at its edge, but its shape holds. The best seed is now Denfert-Rochereau, though most
  seeds land on the same set.
- **D2 wrong:** the GPE's gain is unchanged at +2.6%. Both networks lose about 3%. Not checked, a likely reading: the
  set's edge is decided by trips through deep central stations (RER, line 14) that both networks share, more
  than by the GPE's own stations. Step-free, the gain grows (+3.1% → +3.7%): GPE lifts do better than the old
  network's step-free routes once depth counts.
- **D3 right:** within 45 min of Châtelet - Les Halles, 5.50 → 5.14 M (−6.5%). The short reach takes the hit:
  −19% within 30 min from every hub tested (Nation, Étoile, La Défense the same), −2 to −4% within 60
  (`results/depth/reach_hubs.csv`).
- **D4 right:** against the cached PRIM answers of the 17 Dec sample (no new request, the 17 Dec timetable added
  to the current bundle, then moved out to `data/cache/prim-day-20261217/`: the web export needs every network on the
  same days), model − PRIM median per group:
  - 24 requests boarding or alighting deeper than 20 m: −1.5 → +0.5 min (moved +2.0, the top of the 1-2 stated);
  - 133 with a metro or RER end at most 20 m deep: +0.2;
  - 135 with no metro or RER end: 0.0.

  Over all 292 requests the median moves from −0.8 to −0.6 min, the model slightly faster than PRIM still. The
  deep group is small (24), and end stations are matched by PRIM's stop names
  (`results/depth/prim_by_end_depth.csv`, `results/timed_prim/prim_timed_20261217_depth.csv`).

### Rerun of the analyses on the depth networks, preregistered (2026-12-17, user request)

The 45, 75 and 90 min one-hour cities, the line 15 seeds, the access and pair-speed analyses, the station reach,
L15 South and the step-free dominance, all rerun on the depth networks (commands from each result's stamp). Most
were last run before the stop medians too, so a change mixes both.
- R-D1 (the user): "shouldn't move much": the conclusions in this file hold, the figures shift a few per cent.

### Results (2026-12-18): R-D1 mostly right, short limits move more

Before = the last committed results (most on the station-centre cells, 2026-12-08 to 12-13), so each change mixes
the stop medians and the access rule. One-hour cities (residents) and the GPE 2031 gain:

| Within | before | after | change | GPE gain | step-free change | step-free GPE gain |
|---|---|---|---|---|---|---|
| 45 min | 1.247 M | 1.089 M | −12.7% | +0.1% → +0.3% | −12.4% | +0.1% → +0.3% |
| 60 min | 2.740 M | 2.656 M | −3.1% | +2.6% → +2.6% | −3.2% | +3.1% → +3.7% |
| 75 min | 4.238 M | 4.198 M | −0.9% | +6.5% → +6.7% | −0.2% | +8.4% → +7.9% |
| 90 min | 5.794 M | 5.775 M | −0.3% | +5.7% → +6.0% | +0.1% | +10.1% → +10.0% |

(60 min: the stop-median rerun before depth, `results/onehour/*-predepth.json`.)
- **Right on the conclusions:** the GPE's gains are unchanged at every limit. The ring-sized city at ~90 min holds
  (5.78 M). Pair speeds, the petite couronne's worst trips and the line 15 ring pairs move 1-3%.
- **Wrong on "a few per cent" at short limits:** the access rule adds a fixed 1-3 min at each end, a larger share of a
  short trip. 45-min city −13%. Jobs within 30 min −15% (mean over cells, `results/access/`). Jobs reached on short
  trips within Paris −24% (`paris-short-trips-current`). Saint-Lazare: the share of Paris within 30 min of it
  0.79 → 0.65 (`workplace_moves`).
- **Small counts that flipped, to reread before quoting:** GPE stations at or above the Paris median for jobs within
  60 min today 1 → 0 (`station_reach`), at 200 m with the GPE 1 → 4 (`station_vs_paris`).
- **Step-free dominance:** the known residue (cells faster step-free than for the walker, relinked cells, see
  2026-12-07) falls from 81 to 9 cells (520 residents, at most 3 min). The script exits 1 on any, as designed.
- **Bug fixed on the way:** `fine.egress_table` passed strided arrays to the Rust snapper (a pandas column of a
  two-column block): `l15_south_crowfly.py` failed. Now `np.ascontiguousarray`.
- L15 South: crow-fly speeds −2 to −9% (current median station 6.6 → 6.0 km/h, line 3 set). The page's inputs
  (`l15_south_origins.py`, `l15_south_local.py`) were not in the rerun list. Rerun after it, see the commit.

## 2026-12-17 — Isochrones from a point against isochrones to a point, preregistered (user question)

Question (the user): are isochrones stable when departure and arrival are flipped, computing to a point instead of
from it? Test (`scripts/isochrone_symmetry.py`): 100 cells drawn with probability proportional to residents (seed
17), current network (depth). For each, its row of the all-pairs matrix (times from it) against its column (times to
it from every cell, each origin leaving at random 08:00-09:00, median): the same request flipped, not an "arrive by"
search (the engine has none). Compared: residents within 30, 45 and 60 min both ways, the overlap of the two
isochrones, and the pair-by-pair difference in minutes.

Predictions (Claude's, the user gave none):
- S1: residents within 45 min differ by less than 5% for at least 80 of the 100 points.
- S2: per pair, the median |from − to| is 1-3 min. The largest gaps (10 min or more) are at suburban points served
  by infrequent buses or one-way loops, and at stations whose entrance and exit paths differ.
- S3: the 45-min isochrones overlap at 90% or more (Jaccard, residents-weighted) for the median point.

### Results (2026-12-17): times flip to within 2 min, head counts at a fixed limit less so

`results/symmetry/current.json`, `current_points.csv` (seconds to run: column reads of the stored matrix).
- **Times:** per point, the median |from − to| over the destinations within 90 min either way is 2.0 min
  (median point), correlation 0.90. No direction wins: residents within 45 min, to − from, median +0.0%.
- **S1 wrong:** residents within 45 min differ by less than 5% for 61 points, not 80. Median |change| 3.6%,
  90th percentile 17%. 30 min: 64 points; 60 min: 62.
- **S2 right on the size:** median |from − to| 2.0 min. Large gaps (share of pairs over 10 min) concentrate beyond
  20 km of Paris: 23% of pairs for the median point there, 2% inside 20 km. The worst, rural Seine-et-Marne
  (48.344, 2.603): 16k residents within 45 min from it, 3k to it, a median 19-21 min gap. Its morning trains run
  towards Paris, and few come back out between 08:00 and 10:00. The one-way exits (352 IDFM pathways run platform to
  entrance only) are not separated out: not tested.
- **S3 right, barely:** 45-min overlap 0.907 for the median point (p10 0.79). Inside 5 km 0.94, 10-20 km 0.86.
- **Why counts swing more than times:** the inner-suburb outliers (Saint-Denis 48.940, 2.382: +34%; Argenteuil
  48.955, 2.229: −28%; Montreuil-Rosny 48.895, 2.488: −25%) are 1.5-3 min shifts in one direction, with 235-255k
  residents sitting where one way is under 45 min and the other over. Near a dense edge, a 2-min shift moves a
  quarter of the count.
- Not tested: an "arrive by" search (the engine has none). Here each origin leaves at random 08:00-09:00 both ways,
  so trips to a point arrive later in the morning than trips from it.
- **Petite couronne only (user follow-up, not preregistered):** 100 points drawn by residents in 92, 93, 94 (`--area
  petite_couronne`, seed 17, `results/symmetry/current-petite_couronne.json`). Times: median |from − to| 2.0 min,
  correlation 0.94, pairs over 10 min 1.5% for the median point (p90 5.4%): no rural tail. Residents within 45 min:
  57 points within 5%, median |change| 4.2%, p90 14%, overlap 0.88 (60 min: 68 points, overlap 0.92). The 45-min
  line runs through Paris for most of these points, so a 2-4 min shift moves more people: Ivry-Vitry border 48.802, 2.403 −24%
  (1.51 → 1.15 M), Ivry by the Seine 48.824, 2.397 +19%. To-a-point reach slightly larger at 45 min (median +1.6%).

## 2026-12-18 — Trips inside the petite couronne on the full GPE, leg by leg (exploration, not preregistered)

User request: a sample of trips with their details saved (distances to the stations used, time and mode to reach
them, waits, walks, station access, in-vehicle time, the modes), point to point, both ends weighted by residents +
jobs. No expectations were stated before the run ("I don't know yet"): exploration, not in the track record.

`scripts/trip_details.py` (gpe2031, 92/93/94 without Paris, 10,000 trips, seed 17, 08:00-09:00 median minute's
journey). Tables in results/trips/l15_trips_pc/ (trips.parquet, legs.parquet), headline results/l15_trips_pc.json.
Checks: legs add up to each trip's minutes, no gaps, no negative leg; point-to-point times vs the cells' matrix:
median |diff| 1.1 min (mean +0.6).

First descriptive pass:
- 49% of the trips use line 15 (4,904). Straight-line length about the same as the others (median 13.6 km vs 13.0),
  and so is the time (60 vs 59 min). 126 trips walk all the way.
- Reaching the line-15 station: no ride before it for 28% (median 550 m from the origin, 15 min including the wait),
  bus 24% (1.6 km, 23 min), metro 15%, RER 10%, tram 8%. Walking only up to ~1 km: 98% within 500 m, 72% at
  500-1,000 m, 20% at 1-1.5 km, ~0 beyond 1.5 km.
- Line-15 trips have more rides (2.8 against 2.3) and more transfer time (walk 6.7 + wait 4.7 min, against
  4.6 + 3.6). The commonest chains: 15 then bus, bus-15-bus, bus then 15.
- Most-used boarding stations: Saint-Denis Pleyel, La Défense, Saint-Maur - Créteil, Créteil L'Échat,
  Rosny Bois-Perrier.

Line 15 users vs the others, and trams at the ends (same sample, computed in a session from the two tables, no
script):
- Line-15 trips are no faster than the others (60 vs 59 min median, same straight-line length). The user read it as
  "a bit of Braess paradox: any trip that used to be slower is now faster". More likely a selection effect, not
  Braess (no crowding in the model, so no line can make a trip slower): the trips on line 15 are those badly served
  without it. Comparing users with non-users on one network can't show the gain. Test: the same pairs, same
  departure minutes, on today's network (not run yet).
- Trips that start or end with a tram ride (1,616 of the 9,870 trips by transit) are no faster than those with a
  bus at an end, and slower than rail at both ends. Median straight-line speed, km/h (median minutes):

  | Straight line | Tram at an end | Bus at an end (no tram) | Rail at both ends |
  |---|---|---|---|
  | 0-5 km | 6.2 (35) | 5.3 (35) | 6.2 (34) |
  | 5-10 km | 8.8 (49) | 8.5 (52) | 9.8 (48) |
  | 10-15 km | 12.2 (62) | 12.3 (61) | 13.2 (57) |
  | 15-20 km | 14.9 (70) | 15.2 (69) | 16.4 (63) |
  | 20-40 km | 17.0 (81) | 17.5 (80) | 19.5 (71) |

  At 10-15 km the tram ride takes the bus ride's place, not the transfers: transfers 13 min (walk + wait) for tram-
  and bus-ended trips, against 7 with rail at both ends. 56% of the tram-ended trips also use line 15 (50% overall).
  Same caveat: tram-ended trips are those whose ends lie far from rail. Test: the same pairs with trams switched off
  (the engine's mode switch, not run yet).

## 2026-12-18 — Old caches deleted (user request: "keep the hashes and the generation, delete the files")

27.6 GiB deleted, recorded item by item in `results/caches/deleted-20261218.json`:
- 14 all-pairs matrices with their settings (network digest, departure, window, cell model…);
- 8 R5 networks;
- 7 parsed GTFS feeds and 6 scenario feed folders;
- egress caches;
- `data/check-20261217` (the 17 Dec validation feed);
- tonight's pre-depth backups.

Per item: the scenario (from the history of tests/test_cache_keys.py where pinned), and the commit it was built at
(approximate: the last commit before the file's date). Kept: everything the current networks use. Consequences:
`scripts/access_rule_checks.py` (D1-D4, pre-depth against depth) and the 17 Dec PRIM rebuild can't run without
rebuilding those networks and matrices first (hours). Their results stay committed. A test that checked the parsed
uncorrected IDFM feed now checks the corrected one, the current network's.

## 2026-12-19 — The network build in Rust: expected time, preregistered (ticket #45, step 1)

Written before measuring today's build (step 1) and before any of the port. Mine, not the user's: a Fermi
estimate, so not in the track record below.

Today, per network (README, #45): R5's network 1.5–3 min, then the bundle (export 7 s, cell tables 13 s). Once per
OSM extract: R5's street layer, ~30–45 s. Once per feed version: R5 parses the GTFS feed, ~40 s.

Expected after the port (steps 2–6 and 11), per network, from the corrected feed and the base street layer to a
bundle with its cell tables, on the M4 Pro:
- timetables (patterns, service, schedules): ~2 s,
- stops linked into the streets: ~1 s,
- transfers (a walk from each stop): ~3 s on all cores,
- the grid's and the entrances' linkage, the station walks, the lines: ~3 s,
- cell tables: unchanged, ~13 s (the port doesn't touch them, #46 does).

So **~20–30 s per network**, against ~2–3.5 min today: the JVM, R5's build and the Kryo round trip go. The street
layer: **~10–20 s** once per extract, the feed: **~5–10 s** once per version (or parsed again each build, if that is
fast enough not to cache).

Against: more than 60 s per network once ported, without a reason found in the measurements. Measured in step 1
(today's build, step by step, `results/engine45/`) and again after each step.

### Today's build, measured (2026-12-19, step 1)

`scripts/measure_build.py`, from cold caches (a scratch r5py cache, street layer and parsed feed), on battery. The
"today" figure above (2–3.5 min a network, from the README) was too high: the README's figure predates the bulk
copies and cached street layer.

| Step | current | current-stepfree |
|---|---|---|
| Feed parsed (once per feed version) | 41.6 s | 29.9 s |
| Street layer (once per OSM extract) | 30.4 s | 30.2 s |
| Timetables (`loadFromGtfs`) | 12.5 s | 9.6 s |
| Stops linked | 2.7 s | 2.3 s |
| Transfers | 11.8 s | 7.4 s |
| Network written, then loaded back | 5.1 s | 6.7 s |
| JVM start and imports | 1.7 s | 1.7 s |
| Bundle export (streets, linkage, pathways, two timetables, lines) | 7.5 s | 6.3 s |
| Cell tables (own process) | 14.1 s | 12.1 s |
| **Total, cold** | **127 s** | **106 s** |
| **Per network, feed and streets cached** | **~55 s** | **~46 s** |

Peak memory: 4.3 GB for the JVM process, 2.2 GB for the cell tables. Both bundles came out identical to the stored
ones, file for file (74/74): R5's build and the export are deterministic, and the references of step 0 are what the
starting commit builds.

So against today's ~55 s a network, the expected ~20–30 s is a ~2x gain, not the ~5x the estimate's "today" implied.
Most of what's left after the port is the cell tables (14 s), which #46 item 8 addresses.

### Result: the build without a JVM (2026-12-19, steps 2–5)

`scripts/measure_build.py --rust` (`results/engine45/build-rust-*.json`), the base street layer exported beforehand
(once per OSM extract, 3 s in a JVM):

| | current | current-stepfree |
|---|---|---|
| Feed read and loaded (Rust) | 6.6 s | 6.5 s |
| Streets with the stops linked, flags | 0.9 s | (with its base network's transfers and lifts) |
| Linkage, pathways, both days' transit arrays, lines | 3.1 s | |
| **Bundle** | **10.7 s** | **18.8 s** |
| Cell tables | 13.0 s | 11.5 s |
| **Total** | **23.9 s** (R5: ~55 s warm, 127 s cold) | **30.5 s** (R5: ~46 s, 106 s) |

Peak memory 1.6 GB (R5: 4.3 GB). Both bundles identical to R5's, file for file, as are the other five networks'.
The prediction (20–30 s a network) holds for the base networks, and a step-free network lands at its upper edge:
it also finds its base network's transfers and its lifts. The steps the estimate guessed (timetables ~2 s, linking
~1 s, transfers ~3 s) came in at about that, but reading the feed (6.6 s) is most of the bundle, and the cell tables
(13 s) are half the total: those are #46's.

### Result: the street layer (2026-12-19, step 11)

`idf_raptor.osm_streets` (R5's `loadFromOsm` without park-and-ride, ticket #45), timed on battery
(`results/engine45/streets.json`): **2.0 s** on 4 threads, 3.6 s on one, 0.6 GB, against 30 s for R5's (which
also wrote the OSM into a MapDB first). The estimate above, ~10–20 s once per extract, was wrong by 5–10x on the
fast side: the extract is 122 MB, two streaming passes over it decode in about a second, and labelling a million
ways is cheap once nothing goes through a database. So the street layer isn't cached any more: each build makes it.

Whole build, nothing cached, from the cleaned extract and the corrected feed to a bundle with its cell tables
(`measure_build.py --rust`): **26.6 s** for current, **32.9 s** for current-stepfree, against R5's 127 s and 106 s
cold. All 7 networks equal R5's (built from the extract without its park_ride tags), file for file.

## 2026-12-20 — Generated rail platforms and one flight at least, preregistered (user hypothesis, ticket #50)

Rule: platforms generated from the longest train per line along the OSM track, centred on IDFM's stop point,
access to the nearest point of the platform, and one flight of stairs at least (5 m) where no depth is sourced,
raised or sunk from track tags and elevation data.

**P-PL1 (the user):** it fixes at least 75% of the RER stations the user marked to revisit. The set is fixed
now: the 32 stations with an RER or Transilien line and verdict `non` in `results/station_pages/review.csv`
at commit 6381b7c. 75% is 24 stations.

**P-PL2 (Claude's):** 18 to 22 of the 32 (56-69%). Le Bourget (a transfer remark) can't move, and several
others depend on IDFM's point being near the platform's middle and on the height data.

Criterion, set before running. Station time = the median over its IDFM entrances of the time to the remarked
line's platform. Fixed if:

- the remark gives a number: the new time is within max(20 s, 25%) of it,
- the remark gives a direction only: the time moves at least 15 s that way, and a vertical part is counted
  where the remark asks for stairs.

Targets read from the remarks (current median in brackets):

| Station | Target | | Station | Target |
|---|---|---|---|---|
| issy-val-de-seine (199) | down, stairs | | le-guichet (152) | 60 |
| ivry-sur-seine (103) | stairs counted | | le-mee (239) | 60 |
| joinville-le-pont (148) | down, stairs | | le-parc-de-saint-maur (139) | 75 |
| juvisy (98) | down, stairs | | le-raincy-villemomble-montfermeil (94) | down, stairs |
| la-borne-blanche (192) | 30 | | le-vert-de-maisons (D, 140) | 60 |
| la-croix-de-berny (119) | 40 | | le-vesinet-centre (17) | 52 |
| la-ferte-alais (134) | 60 | | les-baconnets (78) | 60 |
| la-hacquiniere (94) | 60 | | les-boullereaux-champigny (18) | stairs counted, up |
| la-norville-saint-germain-les-arpajon (149) | 60 | | les-gresillons (109) | 60 |
| la-plaine-stade-de-france (39) | 70 | | les-noues (168) | 60 |
| la-varenne-chennevieres (140) | 60 | | les-yvris-noisy-le-grand (19) | 52 |
| laplace (121) | 81 | | lognes (66) | stairs counted |
| le-blanc-mesnil-b (206) | 45 | | louvres (49) | up, stairs |
| le-bourget (57) | transfer, not this rule | | lozere (60) | stairs counted |
| le-bras-de-fer (140) | 60 | | luxembourg (218) | 70 |
| le-chenay-gagny (43) | 65 | | maisons-alfort-alfortville (42) | 52 |

**Result (same day).** `scripts/generated_platforms.py`, `scripts/platforms_prediction.py`, results in
`results/platforms/`. Train lengths in `corrections/train_lengths.csv`, one source each.

- 1045 platforms generated, 6 with no track within 60 m. 601 have an OSM platform within 30 m. For the 2636
  entrance pairs with one, the distance to the generated platform differs from the distance to OSM's by 8.3 m
  (median, no bias, 66% within 15 m). IDFM's stop point differs by 27.9 m (31% within 15 m).
- Heights: BD TOPO (IGN web service) misses the user's estimates by 4-11 m (Issy 1.1 against 12, Laplace 2.8
  against 8, La Plaine 15.8 against 8, Les Boullereaux 10.2 against 6). Not used. OSM tags: 15 of the 171
  platforms without a depth are mostly on bridges. Rule kept: 8 m on those, 5 m elsewhere without a depth.
- Fixed 22 of 32. Misses: La Borne Blanche (213 s, the far entrance), Le Mée (100), Le Blanc-Mesnil (75 against
  45), Le Bourget (a transfer), Louvres (asked longer), and five now too fast: La Hacquinière, La Norville,
  Laplace, Le Parc de Saint-Maur, Les Baconnets (32-53 s against 60-81).
- Over all 4195 IDFM entrance-platform pairs: median 129 → 89 s, 3697 shorter, 443 longer.

## 2026-12-20 — IDFM's transfer times against the access rule, preregistered (user question, no prediction from the user)

User: "palais-royal-musee-du-louvre seems like an interesting test bed to assess how IDFM estimates transfer times.
Because I think these are oftentimes pretty fishy." The user made no prediction ("I don't know what it's going to
be").

Seen before preregistering (exploration, same day): over the 1,381 IDFM transfers between platforms of different
metro and RER lines, 42% are whole minutes, a straight-line fit is 211 s + 0.86 s/m (R² 0.60), the implied
straight-line speed has a median of 0.38 m/s. Palais-Royal 1 ↔ 7: IDFM 2:54-3:49, the rule 1:19-1:23.

Test: time every such transfer by the access rule (ticket #50), IDFM's 1.2 × the straight line at 0.947 m/s
between the nearest points of the two generated platforms, plus 4 s per metre of depth difference (depths as in
the model, sourced or the one-flight rule). Compare with IDFM's time. Information only: the model's transfer rule
(2026-12-17) is unchanged.

**T-R1 (Claude's):** the median ratio IDFM / rule is between 2.0 and 3.0.
**T-R2 (Claude's):** IDFM's time is over twice the rule's for more than half the transfers.
**T-R3 (Claude's):** the ratio is not lower at big interchanges (5 lines or more) than at two-line stations: IDFM
doesn't scale with the walk, so the ratio stays high everywhere.
**T-R4 (Claude's):** at Jussieu, the rule gives 7 ↔ 10 under 2:00 (IDFM: 7:30).

**Result (same day).** `scripts/transfer_rule_check.py`, `results/transfers/idfm_vs_rule.csv`. 1,381 transfers
at 106 stations. IDFM median 300 s, the rule 116 s.

- **T-R1 right:** median ratio 2.64 (quartiles 1.65-5.62).
- **T-R2 right:** IDFM over twice the rule for 65%.
- **T-R3 wrong:** the station median ratio is 2.28 at the 4 stations with 5 lines or more, 5.65 at the 46
  two-line stations. IDFM's times do grow with the station's size, the rule's more.
- **T-R4 right, but for a bad reason:** Jussieu 7 → 10 is 22 s by the rule (17.5 m apart, same depth in the
  data) against IDFM's 2:14-3:25. The other line 10 platform, 197 m away, is 4:10 by the rule against IDFM's 7:40.
- The rule has no floor: 30% of transfers come out under a minute, 10% have touching platforms, 5% touching
  and at the same listed depth, so near zero (Bonne-Nouvelle, Daumesnil: ratios of 300). Platforms that cross
  are at different levels, but the depth tables give one depth per station. Over the 963 transfers the rule
  times at a minute or more, the median ratio is 1.97.
- Palais-Royal 201 against 81 s (2.48), La Motte-Picquet 300 against 136 (2.17), République 300 against 79,
  Châtelet - Les Halles 419 against 220, Montparnasse 460 against 328.

**Transfer rule with a floor (the user, same day).** "Each transfer is at least one flight up, one flight down
or around 8 meters (it's pretty standard), plus some walking, at the IDFM speed." And a behavioural margin: "a
transfer to a subway can be done with zero margin, one to a train or a bus that has less than 15 minutes
frequency requires some padding." Rule tested: IDFM's 1.2 × the straight line between the generated platforms at
0.947 m/s, plus 4 s per metre of max(8 m, depth difference). The padding's size is not set yet: first counted,
by the peak headway of the platform transferred to (weekday 7:00-10:00). No prediction from the user.

**T-F1 (Claude's):** median IDFM / floor rule between 1.5 and 2.0.
**T-F2 (Claude's):** the floor rule exceeds IDFM's time for under 10% of transfers.
**T-F3 (Claude's):** under 10% of metro and RER transfers go to a platform served less often than every 15 min
at the peak.

**Result (same day).** Same script and file (columns floor_s, floor_ratio, to_headway_min). Peak headways on
Tuesday 2026-12-08, 7:00-10:00, in the platform's less frequent direction.

- **T-F1 wrong:** median IDFM / floor rule 2.37 (quartiles 1.62-4.22), above 1.5-2.0. Floor rule median 127 s
  against IDFM's 300 s. 24% of transfers still under a minute, 9% at the 32 s floor alone.
- **T-F2 right:** the floor rule over IDFM's time for 2.3% (32 transfers).
- **T-F3 right:** 4 transfers (0.3%) go to a platform served less often than every 15 min: RER E at Rosny-Bois-
  Perrier (18 min) and RER C at Pont de Rungis (16.4 min). IDFM declares transfers only at 106 stations, the
  central ones, so the margin barely touches this set. It would matter for transfers to suburban RER branches,
  Transilien and buses, which the model makes by walking the street, not through IDFM's transfers.
- Against the user's remarks: Jussieu 7 ↔ 10 54 s (the user: about a minute), La Motte-Picquet 2:16 against
  IDFM's 5:00 (the user: about half), Palais-Royal 1:53 against 3:21.

**Decision (the user, same day): the transfer rule replaces IDFM's times** in the corrected feed (v3), with
half the arriving platform's length added ("a transferring passenger will walk on average around half the length
of the platform upon unboarding, before reaching the virtual straight line between platforms"). Times are totals
with the engine's 60 s boarding wait, as IDFM's are taken. 1,373 transfers re-timed: median 3:55 against IDFM's
5:00 (median ratio 1.28), 260 now longer than IDFM's. Palais-Royal 1 ↔ 7 3:37 against 3:21, Jussieu 2:35 against
3:17, Bonne-Nouvelle 8 ↔ 9 (stacked, the user) 2:13 against 5:00, République 3:05 against 5:00. The margin for
infrequent services is ticket #51. Supersedes the 2026-12-17 rule (IDFM's declared time first) for metro and RER.

**Decision (the user, same day): one master knob for walking inside stations.** "Let's take it as a wonderful
world without slow walkers, but one where one can always only move in a zigzag pattern. Apply a divider of sqrt(2)
for walking inside a station, at normal street walking speed. [...] vertical speed is a factor of one's horizontal
speed [...] faster walkers outside will remain faster inside." Corrected feed v5 (depth.station_rule): √2 × the
straight line at the street speed (1.333 m/s), vertical at 0.1876 × that speed (4 s/m at 1.333). Replaces IDFM's
1.2 × straight at 0.947 m/s for every entrance pathway, the transfer rule (half platform included) and the street
transfers. Entrance-to-platform median: 2:02 (v1) → 1:17. Transfers: median 3:47 against IDFM's 5:00. Transilien
added (v4), terminus rule for RER and Transilien, line L in double units.

## 2026-12-20 — The new station rules and the one-hour city, preregistered (user prediction)

Written before any network rebuild (held back until the #45 merge, 2026-12-20).

Changes covered: generated platforms, one flight at least, Transilien, terminus rule, the transfer rule, the
station walk (corrected feed v5), and the 5 s boarding wait (#52). Scored on the full set, also reported, for
information, on a first rebuild with the station rules alone (no #52).

User: "I'd call it around 5%, and a slight bump in access figures for everyone, in particular on the RER, maybe
they gain high single digit percentages at what were previously the worst stations."

- **P1 (the user):** the one-hour city grows by about 5%. Right if +3% to +7%.
- **P2 (the user):** a slight bump for everyone. Right if the median cell's residents within 45 and within 60 min
  both grow, by under 5%.
- **P3 (the user):** the RER stations that were worst (top tenth of RER stations by old median entrance-to-platform
  time, corrected feed v1) gain high single digits. Right if their median gain in residents within 60 min of the
  station is +6% to +9.9%.
- **P4 (Claude's):** the one-hour city grows by +6% to +12% with all changes, about half that without #52.
- **Amended before any result (2026-12-21):** #52 is 10 s, not 5 s (the user: "make the wait 10 seconds, looks more
  realistic"). Since these were written, the timetables moved to 2027-01-05, step-free access changed, and RATP's
  guides and the heights per flight changed the depths (corrected feed v8 in all). P1-P4 stand as written, scored on
  the networks of feed v8 against those of feed v1 (2026-12-08). No matrix is computed yet: scoring waits for the
  user's go-ahead on the long run.

## 2026-12-20 — Step-free entrances from OpenStreetMap, preregistered (user prediction)

Found on the line 14 check: IDFM's GTFS marks every metro and rail entrance `wheelchair_boarding` 0 (unknown) and
every pathway a plain walkway, so the step-free network let a wheelchair user through every entrance at the walker's
time, stairs counted. PRIM routes through lifts only. With feed v5 the step-free PRIM test fails (group A median
-4.9 min, mean |err| 7.8, group D mean |err| 4.1).

The rule (proposed by Claude, accepted by the user): an entrance whose nearest OpenStreetMap entrance within 30 m is
tagged `wheelchair=no` is dropped from the step-free network. Untagged or unmapped entrances stay accessible, as
unknown values already do. Where OSM and IDFM disagree, OSM wins. Amended before testing: kept entrances keep the
walker's time. The lift rule of Saint-Maur - Créteil (42 m in one minute) was proposed, but it is faster than the
stairs (4 s per metre), and a step-free network is never faster than the walker's. Of 2,356 metro and rail entrances
with a pathway: OSM no 1,173, yes 683, limited 25, untagged 278, no OSM entrance within 30 m 196.

- **SF-OSM1 (the user):** the gap closes to two minutes. Right if the group A median of ours - PRIM is within
  ±2 min.
- **SF-OSM2 (Claude's):** group A median within ±2 min too, and the mean |err| of group A falls below 6 min.

### Results (2026-12-21): SF-OSM1 wrong, SF-OSM2 wrong

The rule as first written also shut platforms left with no entrance (without pathways the build would link them
to the street at their own point, faster than the walker). It then shut Nation's RER A, which IDFM rates accessible
and PRIM routes wheelchair users through: its lift is likely a way OSM maps apart from the tagged entrances. Amended
after testing: a platform IDFM rates accessible (`wheelchair_boarding` 1) keeps its entrances (11 platforms). 1,286
entrances dropped, 564 platforms shut, mostly ones already out.

On the 2026-12-08 reference: group A median -4.9 min, mean |err| 7.8, unchanged (with Nation wrongly shut the median
was -1.4, by accident). Groups B (-2.5, 7.5) and D (-0.8, 3.2) pass, D failed before. On the new reference
(2027-01-05, below): group A -5.0, 7.7. The rest of the gap is the unknown-counts-as-accessible rule: the model's step-free routes change at
stations IDFM rates unknown (0), Saint-Michel Notre-Dame (B to C), Châtelet - Les Halles (B to A), Chemin d'Antony
(RER C), and PRIM's wheelchair routes avoid them (H > E > U, D > A, TVM > 319). Corrected 2026-12-21: first
written as line 13 at Saint-Denis and RER C at Choisy-le-Roi, a guess, both rated accessible (the user: Saint-Denis -
Porte de Paris is accessible).

### Step-free by mode (2026-12-21, the user's rule, not preregistered)

The user: "only have what IDFM marks as accessible on the rail network, while we give the bus network the benefit of
the doubt when nothing is marked and assume trams 100% accessible". step_free VERSION 3: metro, RER and Transilien
stops only when marked 1 (after inheriting the station's value), trams and their trips always, buses and the rest
unless marked 2. On the 2027-01-05 reference, step-free local - PRIM: A -5.0 (mean |err| 6.5, was 7.7), B -1.4 (5.3,
was 6.3), C -0.3 (15.9, was 17.1), D -0.8 (3.2). The model's routes now take PRIM's lines (Saint-Michel Notre-Dame and
Chemin d'Antony gone). What is left in group A is timing on the same lines, tight changes PRIM won't count on
(Créteil to Arago: TVM > 319, a bus change at Alouettes / Pont d'Espagne, 64 min against 81), where the user trusts
the model. Group A's median limit raised from 4 to 6 min for that reason. (2026-12-29: that change isn't tight, see that day's
entry on the step-free check.)

### RATP's station guides: accessibility and depth brackets (2026-12-21, user request, not preregistered)

Sources the user found: RATP's "Guide des stations pour tous" (livrets par station, Mission Accessibilité, December
2022), one per line, downloaded by hand (the asset server's bot check refuses scripts) into
Bibliography/. Found for metro 1, 2, 4, 6, 8, 9, 10, 11, 12, 13, 14 and RER A and B (11 and 13 added the same night).
Not found for 3, 3 bis, 5, 7 and 7 bis. Lines 11 (before its 2024 extension) and 13 list no step-free station.
Saint-Denis - Porte de Paris (13): lifts a wheelchair can't use in the 2022 guide, IDFM rates both platforms 2, so it
stays not accessible (Wikipedia, which the user found, says accessible: no newer official source yet). Also the IDFM accessibility map of Paris
(October 2025, symbols only, not machine-readable) and RATP's accessibility press kit (May 2024: all 65 RATP RER A and B
stations accessible with a ramp, 32 metro stations, trams 100 %, Paris buses 100 %, suburban bus lines 87 %).
scripts/ratp_booklets.py reads each station page's icon captions into corrections/ratp_booklets.csv: 360 stations,
all matched to the feed's stops (ratp_booklets.matched).

- **Accessibility.** The guides agree with IDFM's rating except at 5 stations they call step-free and IDFM leaves
  unrated: Châtelet - Les Halles (A, B), Saint-Michel Notre-Dame (B), Val de Fontenay (A), part of Gare de Lyon (14).
  The guide now overrides (step_free VERSION 4). No metro station outside line 14 is step-free in the 2022 guides.
  PRIM still avoids Saint-Michel and Châtelet for wheelchair users: step-free group A mean |err| 6.5 -> 7.2, median
  -5.0 unchanged, all tests pass.
- **Depth.** The guides give a class to stations served by stairs only: under 6 m, 6 to 7.5 m, over 7.5 m from the
  street to the platform. 58 such stations: 48 have a depth outside their class, nearly all from flights x 6 m
  (2 flights = 12 m where RATP says under 7.5). The user's instruction: use the classes as a bracket. A depth outside
  goes to the nearest bound (depth.bracketed, corrected feed v6): 107 stop points with lines 11 and 13. Fitting the metres per flight to the
  55 bracketed stations with a flight count: 9 inside at 6 m, 49 at 3 m (but 2 flights x 3 m = 6 m sits on the
  shallow/medium boundary, so that count flatters). M_PER_FLIGHT (6 m, from 9 documented, mostly deep stations,
  NOTES 2026-12-17) is likely too high for the many stations outside the guides: the user's call.

All networks rebuilt (corrected feed v6, step-free s4), R5 test reference rewritten, fast tier 603 passed.

### Heights per flight, viaducts and floors (2026-12-21, user decisions, corrected feed v7)

The user: "it depends". Street View, line 2 at Stalingrad: a VW Crafter (about 2.6 m) and a 4.3 m clearance sign
under the lower cross-girder put the deck underside at about 5.5 m. Line 6, 76 boulevard Garibaldi: a Mercedes
Tourismo coach (3.6-3.7 m) puts it at 5.1-5.3 m, avenue de Ségur 5-5.5 m. The user: no sign where there is no girder,
so 4.5 m or more. With the deck (a through truss, the track low inside it) and the platform 1 m above the rails: 7 m.
Decisions:
- **Viaducts, lines 2 and 6: 7 m above the street** (VIADUCT_M). BD TOPO had Stalingrad at 9.6 m (Barbès 8.8, Jaurès
  10.8, La Chapelle 7.8), line 6 counted one flight up at 6 m.
- **3.5 m per flight** (M_PER_FLIGHT, 6 before): "one flight of stairs in historic stations is also generally around
  3.5 metres (high-ceiling floors equivalent)", reasonable for shallow cut and cover. scripts/guillaumes_3d.py now
  reads the same value (its anchors were flights x 6 m).
- **Floors in the guides x 3 m** (FLOOR_M): "the guide gives Liège as deep as quatre étages, which indicates a depth
  around 12 metres". Four stations: Liège, Porte d'Auteuil, Porte de Charenton (4 floors), Michel-Ange - Molitor on
  line 9 (5 floors).
RATP's brackets still apply after. The 6 m calibration (9 documented, mostly deep stations) stays valid for those,
which keep their documented depth.

### Timetables of 2027-01-05, and PRIM on tight bus transfers (2026-12-21, user decision)

Créteil (48.79, 2.455, by Créteil - Université) to Arago, Antony (cell 164471): PRIM 80.7 min at 08:00 on 2026-12-08,
the model 64. Over 60 departures (08:00-08:59) on 2027-01-05 with the same timetable on both sides, 42 of 60 agree
within a minute (median model 66.0, PRIM 70.6). The rest: the model takes the 08:21 TVM to Chevilly-Larue (08:47) and
the 319 at the same stop at 08:50, a 3-minute bus change. PRIM won't count on it and leaves at 08:13, or takes the
08:31 trip via RER C. The 319 runs every 22 minutes (ticket #51).

The user: "fine for a route planner, but a savvy user will know to look at the display on the bus stop and take a
faster route if available, so I'd trust my model over PRIM there." Tight bus changes stay.

The IDFM feed was updated (downloaded 2026-12-21, service 2026-12-17 to 2027-01-18, the 2026-12-04 file kept in
data/raw/gtfs_2026-12-04/). The busiest Tuesday is now 2027-01-05 (141,692 trips), every network's day. The PRIM
step-free reference was taken again at 08:00 on 2027-01-05 (98 requests, the same 50 pairs): everyone median -0.2
min, mean |err| 5.0 (groups A -0.5, B -1.2, C +0.2, D +1.6). The data snapshot (snapshot.json) is still 2026-12-04.

## 2026-12-21 — What the model measures: the network as scheduled, not a planned trip (user position, preregistered)

The user, on the gap with PRIM after the boarding wait went from R5's 60 s to 5 s (#52): "No more 60 seconds
boarding margin, no padding. If one has to connect with a bus and the margin is 2 minutes, they will transfer even
if it's tight. If one arrives on the platform and there's a train there, they'll board it if they can safely do so,
and so on. My engine then gets times using PRIM that are quite different, in some cases shorter, but I think it's
about the way one uses the networks, and my changes have, in general, made modeled trips quite a bit faster. I think
that's realistic, and that route planners answer a different question from mine. Mine is what's the theoretical
speed of the network, PRIM's is about guaranteeing a 'safe' travel time and not being late. Hard to tell who's right
and who's wrong, but I'm departing from this reference, as I am from R5's default 60 seconds boarding delay."

And, the same night: "It reminds me how padding is important for the suburban routes and long headway services. And
I think it could also be worth running scenarios where buses can show up 5 minutes early to 5 minutes late for
instance. There's also the fact a user might be unlikely to take an itinerary that relies on a tight bus transfer
when a more reliable one might cost five minutes and missing the bus 20, or simply because no route planner will
suggest it."

So PRIM stays a reference for the parts of a journey both sides take from the same data (in-vehicle times on the
same trips, walks, the lines taken), not a judge of total times. Three quantities, named apart from now on:
- **scheduled** (the model today): every trip on time, every change made as soon as one safely can.
- **adaptive**: the same traveller with the delays known (the fastest journey on a delayed timetable).
- **planned**: an itinerary chosen before leaving (on the schedule, or as a planner would), then ridden through the
  delays, a missed change costing the wait for the next trip.

PRIM is closest to planned, with margins in place of delays. The model's maps show scheduled.

- **SCH1 (the user):** the model is faster than PRIM because of the planner's margins, not because of an error. Test
  (criteria Claude's, confirmed by the user on 2026-12-21): on the pairs of `scripts/validate_prim_timed.py`
  and `scripts/prim_gaps.py`,
  split each gap (ours - PRIM, same departure) into in-vehicle time, walks (start, end, changes), waits at changes,
  boarding, and a route-choice part when the lines differ. Right if, where both take the same trips, in-vehicle times
  agree to the minute on 95% of legs and the median gap lies in waits at changes and boarding. Wrong if in-vehicle
  times on the same trips differ, or if most of the gap is in walks.
- **SCH2 (the user):** padding matters for suburban routes and long-headway services. A tight change to a bus or
  train running less often than every 15 min is often missed, at the cost of a headway. Test, with the delay
  scenarios (#53): planned minus scheduled, per journey, against the headway of the services changed
  to. Right if journeys with a change to a service rarer than every 15 min lose at least twice as much (median) as
  journeys whose changes are all to services every 15 min or better.
- **SCH3 (the user):** a traveller won't take an itinerary built on a tight bus change when a more reliable one costs
  5 min more and a miss costs 20, and no planner would suggest it. Test: the share of origin-destination pairs where
  the planned-best itinerary (lowest expected time over the delay draws) differs from the scheduled-best one, and
  what it costs. Right if, among the scheduled-best itineraries with a change of 3 min or less to a bus every 15 min
  or rarer, the planned-best is another itinerary for most of them (over half).
- **SCH4 (Claude's):** the GPE's gain grows when delays count. Its lines are automated and frequent, and they replace
  changes to infrequent buses. Right if the GPE's gain (2031 against current: the mean planned time over the sampled
  pairs, and the residents within 60 min of the sampled origins) is larger, planned than scheduled.
- **SCH5 (Claude's):** the GPE comparisons don't depend on the choice between scheduled and planned. Right if the
  ranking of communes by the GPE's gain keeps a Spearman correlation of 0.9 or more between scheduled times and
  times with margins (R5's 60 s boarding wait and the #51 margin).

Scenario parameters are the user's (±5 min for buses), not sourced values: they say so wherever they are used. Later,
IDFM's real-time data (SIRI, through PRIM) could give measured delay distributions per line.

## 2027-01-05 — The model against PRIM after the night's changes (2026-12-21, exploration, not preregistered)

The user: "a PRIM comparison (be clever with it, and you may use a few hundred requests)". The timed validation
again (scripts/validate_prim_timed.py, 60 pairs by residents and jobs, half where timing gains 5 min or more, 5
requests each over 08:00-09:00, seed 21, 300 requests), on 2027-01-05 on both sides, the networks of corrected feed
v8: the timetables of 2027-01-05, generated platforms, the transfer rule, the station walk, RATP's depth brackets,
3.5 m per flight, 7 m viaducts, the 10 s boarding wait. results/timed_prim/report_20270105_feed_v8.txt.

| | 2026-12-17 (feed v1, 60 s wait, IDFM's transfers) | 2027-01-05 (feed v8) |
|---|---|---|
| Turning up at random, model - PRIM: median / mean abs | -0.8 / 3.6 min | -2.6 / 5.5 min |
| Timed trip: median / mean abs | -0.6 / 3.5 | -4.1 / 5.7 |
| Wait removed by timing: model / PRIM median | 5.0 / 4.9 | 4.0 / 3.9 |
| Its correlation | 0.68 | 0.72 |

Not paired (other pairs, another day). The model is now about 2 min faster than PRIM per trip: the direction every
change of the night pointed to (shorter accesses, transfers by the rule, 50 s less at every boarding), and the
timing logic still agrees with PRIM's. The largest gaps (20-30 min) are trips ending on a suburban bus (Tzen4,
pair 44, B > D > Tzen4) or chaining buses (1102 > J, 450 > TVM > 382 > 319): the tight changes PRIM won't count on,
where the user trusts the model (2026-12-21, Chevilly-Larue). Not examined one by one.

## 2026-12-21 — An adaptive margin at changes, from delays and the cost of a miss (user position, rule to set)

The user, the same day as SCH1-SCH5: "I'd like to refine the model a bit and set some rules for it, since I think
PRIM is partly right to route using margins for buses. I think one thing that would work is to compute the margin
given delays and what a missed transfer costs. On a subway, timing transfers brings nothing and the schedule doesn't
affect the fastest route. On suburban service with 15 minutes headways or less, it does, quite a bit, and I think the
margin should be adaptive to reflect this."

This turns ticket #51's margin from a stand-in into a rule of the maps. The rule's form, its delay values, and the
test with its criteria are set with the user before anything is computed (below, when decided).

### What margin PRIM applies (2026-12-21, user request: "find out what margin PRIM does apply for each of these transfers")

From the PRIM answers already cached (`scripts/prim_margins.py`, 3,447 changes over 4 days, no request), and 2
requests on Chevilly-Larue. `results/prim_margins/changes.csv`.

- **A flat margin, set by IDFM's declared times, not by the headway.** Where IDFM declares a change (transfers.txt,
  2,978 of the changes), its time is PRIM's displayed walk plus 2 min (every change between metro, RER, train and
  tram: 1,853 of 1,853) or plus 3 min (most changes with a bus on one side: 881 of 1,124, the others 2 min). PRIM
  never offers a change shorter than the declared time (gap minus declared, minimum 0.00 min).
- **Same-stop changes** (no declared time, 469, almost all bus to bus): 2 min at least, never less.
- **No headway in it.** On 2027-01-05, the slack PRIM accepts (gap minus its walk) has the same 2.0 min floor
  whatever the wait for the next trip of the line boarded: 2.0-2.2 min when the next trip is 15, 24, 30 and 470 min
  later (Créteil 393 > 429, Saint-Cyr U > 6254, Claye-Souilly 2291 > 2128, Bonnelles 5242 > 5307). The median slack
  grows with the headway only because one waits longer for a rare service.
- **Chevilly-Larue was not a margin.** In PRIM's data the TVM reaches Chevilly-Larue at 08:47 and the 319 leaves at
  08:48 (from "Chevilly-Larue (Rungis)"), a 1 min change under the 2 min floor. In the model's feed the 319 leaves
  at 08:50. A timetable or stop difference between PRIM's data and the IDFM file, not a padding of infrequent buses
  (the entry of 2026-12-21 above read it as PRIM "won't count on it").

What it means for the model. The model already carries IDFM's 2-3 min wherever it uses IDFM's declared times (most
changes with a bus, at the street). It has no margin at same-stop changes (10 s, the boarding wait) and none at the
rail changes timed by the rule (the walk plus 10 s). So the gap with PRIM at changes is largest on metro and RER
changes inside stations and on same-stop bus changes, and smallest on declared bus changes, the opposite of an
adaptive margin.

The user, on Claude's proposal (m = d ln(H/d), d the spread of the arriving vehicle's delay, H the wait for the next
trip boarded, which gave 6-7 min for a bus to a bus or a train every 20-30 min): "7 minutes of margin is a bit absurd
and I think the realistic top of the range is more like 5." The margin is capped at 5 min.

The user, on when one aims for a departure: "metro is frequency based, and in my experience, taking a RER to Saint-Maur
Créteil at Auber after a metro at Villiers, I don't aim for a departure. I'll only do so if I can have a very reliable
time to the station and have to deal with 15 minutes headways or worse. Usually I'll aim if I'm catching a Sunday
morning Transilien from Pont Cardinet and will usually be on the platform 5 minutes before departure with my partner
who's more cautious than I am. Then, people vary, and when I walked to a TGV in Nice, I'd usually board only 2 or 3
minutes before departure after a 25 minutes walk, but I'm not typical."

The user, deciding (Claude had proposed a flat margin when walking to an infrequent service, timed mode only): "I'll
say apply a flat 3 minutes margin to anyone walking to a stop there. I also think the 'best time' and 'show up and go'
should have different methodology. Not the same rider. The 'show up and go' rider arrives at a station, doesn't look
at the schedule and will take whatever is there at the time. The timed rider will take the PRIM recommended margin
(they'll use a trip planner), but may catch say the previous metro on a transfer, for instance if their actual
transfer time is shorter than the planner's by more than a headway, they won't just let the train depart and take the
next one because nobody does that."

On catching an earlier trip, the user: "only the same line because this rider shows up to a platform, and whenever I
try to take the best out of the 2 or the 3 at Villiers, it fails because of the platform change. So the rider arrives
at a platform. It leaves a gap with some bus routes though, but I'll allow it for now."

**The rule (2026-12-21, the user's), two riders:**
- **Show up and go** (departures at random): arrives, doesn't look at the schedule, takes whatever is there. The model
  as it was: no margin, the 10 s boarding wait.
- **Timed** (the best departure): plans with a trip planner's margins, then rides the plan.
  - The plan: IDFM's declared change times as published (the walk plus 2 min, or plus 3 min with a bus: PRIM's, see
    above), 2 min at a same stop, and 3 min early when walking from the start to a stop whose next trip of the line
    is 15 min or more away.
  - The ride: the plan's lines and stops, with the model's own change times. At each change the rider stands on the
    planned platform and boards the first trip of the planned line that reaches the planned stop, earlier than
    planned when the real change is shorter by more than a headway. Never another line (a gap with bus stops that
    several lines share, accepted by the user).
- Supersedes Claude's d ln(H/d) margin (proposed and capped at 5 min above, not used). The delay scenarios (#53) stay
  apart.

**Preregistered (2026-12-21), the user's prediction:** "I predict the show up and go rider is still faster than PRIM and
that the timed rider falls in step with PRIM at less than 2 minutes margin except for transfers where I disagree on
the time it takes to change platforms (for instance 3 to 9 at Havre-Caumartin is between 60 and 90 seconds)."
Test (criteria Claude's, from the user's words): the PRIM timed comparison of 2027-01-05 (results/timed_prim/, the
300 cached answers, no new request), the networks of corrected feed v8 with the two riders.
- **TR1:** right if the show up and go rider's median gap to PRIM (model - PRIM, turning up at random) stays below 0.
- **TR2:** the timed rider against PRIM's timed trip, per pair. The pairs where one of PRIM's changes has a walk that
  differs from the model's change time (without its boarding wait) by more than 1 min are set apart (the user's
  exception), counted and listed. Right if the median absolute gap on the other pairs is under 2 min. Wrong otherwise.

**TR1 result (2026-12-21): right.** On the 300 cached answers (60 pairs, 2027-01-05, corrected feed v8, the engine
after the memory and engine merges, the comparison file identical to the one recorded in 93f8c3c), the show up and go
rider is faster than PRIM: median gap -2.6 min per request (291 compared, the model faster in 87%), -4.1 min per pair
(55 of 60 pairs faster, quartiles -7.5 and -1.5). TR2 waits for the timed rider.

**TR2 result (2026-12-21): wrong, on the edge.** `scripts/timed_rider_prim.py`, the same 300 cached answers, no
request. The user chose the method: the timed rider plans with PRIM itself ("use the PRIM method, and add the
necessary padding and the like to retroengineer PRIM as much as possible"), so PRIM's best journey is the plan (its
lines and stops), ridden on the day's timetable (the corrected v8 feed's trips).
- The replica first, PRIM reverse-engineered: PRIM's own walks, and at each change IDFM's declared time as published,
  else the walk plus 2 min, 2 min at a same stop. It lands on PRIM's arrival in 279 of 289 journeys (97%), so the
  ride and the margins are PRIM's.
- The timed rider: the model's walk to the first stop and the boarding wait before the planned first trip, 3 min
  earlier when the line's next trip there is 15 min or more later (32% of requests), the model's change times, the
  first trip of the planned line at each change, the model's walk at the end.
- Set apart by the rule (a change whose PRIM walk and model time differ by more than 1 min): 49 of 58 pairs. On the
  9 kept, the median absolute gap is 2.00 min (gaps -6.3, +4.3, -0.1, -0.3, -3.0, -0.1, -1.0, +2.0, +3.4), not under
  2: **wrong** by the letter.
- What the rule caught, for the record and not the test: 114 of 170 changes differ by more than 1 min, 82 of them
  because the model's change time there is IDFM's declared time (bus and other changes without generated platforms:
  PRIM's walk plus 3 min, or plus 2, less the 10 s wait), not a disagreement on walking. 29 of the 49 pairs are set
  apart only by those. The criterion, Claude's, meant the user's exception (platform changes timed differently) and
  caught the model's own padded times too. Over all 58 pairs: median absolute gap 1.55 min, median gap +0.6 (the
  rider slower), per request +0.4 (faster than PRIM in 43%).
- A finding for the model: the show up and go rider's bus changes carry IDFM's planner margin (2 to 3 min), its rail
  changes by the rule don't.

Havre-Caumartin's depths, checked with the user (2026-12-21): line 3 at 3.5 m (one flight, the Auber 3D model's
anchor, Wikipedia oldid 241682666: flush under the roadway, "à fleur de sol"), line 9 at 10.5 m (three flights down on
Albert Guillaumes' drawing havre_caumartin.png, x 3.5 m, the line 9 RATP guide giving no class). The user: "line 3 at
3.5 meters and line 9 at around 10 makes sense there." Kept on the rule. The change 3 to 9 is 97 s (87 s walking and
climbing, the 10 s boarding wait), the user's estimate 60 to 90 s.

The user's source (Cnam, "Stations Arts et Métiers, la ligne 3", stations-arts-et-metiers.pdf in Bibliography/, page 1):
"17 stations, toutes voûtées sauf quatre établies à fleur de sol (Saint-Lazare, Havre-Caumartin, Opéra et Père
Lachaise) avec plancher métallique." The model has all four line 3 platforms at 3.5 m (one flight: the Auber 3D
model's line 3 anchor for the first three, one flight counted for Père Lachaise). Saint-Lazare's drawing showed two
flights (results/depth/line_3.csv, low confidence), the 3D model's anchor holds it at one, as the source says.

Pereire - Levallois and Pernety (2026-12-21, the user's review of the station pages). The « pl. du Maréchal Juin »
door of the RER C building (accid 50147858) is linked by IDFM to line 3 only: the user, "it's a RER entrance"
(Street View). Added to the RER C platform, its 353-356 m links to line 3 removed (corrections/entrances.csv,
entrance_links_removed.csv), with the next corrected feed (v9). Pernety, rue Niepce (exit only): the user asked for
an exit time on the page (now shown, 1:20) and for √2 x the straight line, "same rule as everywhere". It is already
the case: 89 m is √2 x the 63 m from the entrance to the nearest end of the generated platform (77 m long), where
IDFM has 120-122 m (127-129 s). Claude's statement that IDFM's length there was shorter than the straight line was
wrong: it compared the re-timed length with the distance to the stop point, not to the platform.

Place des Fêtes (the user's review, 2026-12-21: "very wrong", about 27 m deep, and the line 11 and 7 bis platforms
overlap). The drawing's reading counted the 27 m escalator run as one flight (2 flights, 7 m). Now 30.5 m for both
lines (results/depth/estimates.csv: Wikipedia revision 241655443, "256 marches pour 27 mètres de profondeur", citing
RATP, plus a flight to the platforms), with corrected feed v9. The overlap: the generated platform takes the nearest
subway track of any line, and line 11's stop point IDFM:21951 snapped onto line 7 bis's track. The same happens at
12 stations (24 pairs of platforms of different lines on the same track: Bonne Nouvelle, Grands Boulevards,
Strasbourg - Saint-Denis, République and Oberkampf for lines 8, 9 and 5, Charles de Gaulle - Étoile, Gare de l'Est,
La Motte-Picquet, Montparnasse, Pyramides, Châtelet - Les Halles).

The fix (the user: "yes", 2026-12-21): a generated platform takes the nearest track that no other line's OSM route
uses (route=subway/train/light_rail relations, their ways tagged with the line's ref). OSM's routes tag only part of
some lines (7 bis: 5 ways, 9: 15), so untagged tracks stay candidates. On the raw feed: 74 platforms move, platforms
of different lines on one track 24 -> 9 pairs (left: Bonne Nouvelle and Strasbourg - Saint-Denis, lines 8 and 9,
whose 9 is barely tagged; Étoile 1 and 2; Place d'Italie 5 and 6). The moves fix wrong-line snaps: Pasteur's line 12
was on line 6's track, Michel-Ange - Molitor's 10 on 9's, Concorde's 8 on 1's, République's 8 on 11's. With v9.

Trams as rail stops (the user, 2026-12-21: "count tram stops the same way as other rail stops, with the platform
having length"). Tram lines (T1 to T14) and the airport VALs (route_type 0) get generated platforms on their own OSM
tracks (railway=tram, or rail for T11 to T13), as long as their stock (corrections/train_lengths.csv, Wikipedia;
several lengths from a summary of the article, or the stock model's, said in the note), a depth (at the street, a
flight in an OSM tunnel, 8 m up on a bridge), station pages and line pages. On the raw feed: 571 tram platforms,
every tram stop point but 7 VAL ones. With v9 their changes to and from metro, RER and Transilien platforms follow
the transfer rule (the walk plus the 10 s wait) instead of IDFM's declared times, which carry 2 to 3 min of margin:
changes with a tram get shorter (Pierrefitte - Stains, D to T11: 6:00 declared).

## 2026-12-21 — Line 14 access timed by the user (field measurement, not preregistered)

The user timed two accesses on line 14, entrance to stepping on the platform (or back), without the walk along the
platform: "From entrance to stepping on the platform, Mairie de Saint-Ouen to the platform towards Orly was 1:19 from
entrance #4, Pont Cardinet to entrance #2 (same direction) was 2:12, not counting the walk along the platform."

| Access | Timed | Model (v8 and v9 preview) | Of which climbing | Of which walking | Gap |
|---|---|---|---|---|---|
| Mairie de Saint-Ouen, entrance 4 (esplanade Jean Moulin) to IDFM:480290, down | 1:19 | 1:36 | 84 s (21 m) | 12 s (16 m) | +17 s |
| Pont Cardinet, IDFM:480286 to entrance 2 (r. Mstislav Rostropovitch), up | 2:12 | 3:12 | 80 s (20 m) | 112 s (149 m) | +60 s |

The model's walk ends at the platform's nearest end, so it compares with the timings. Pont Cardinet's 149 m is
√2 × 105 m, the straight line from the entrance to the platform's north end. At the model's 1.333 m/s, even the
straight line (79 s) plus the 80 s climb exceeds 2:12. Mairie de Saint-Ouen's 21 m in at most 71 s (1:19 less the
straight 11 m) is at most 3.4 s/m against the rule's 4 s/m. Two readings, not separable from two timings: the
user walks faster than 1.333 m/s, or the new line 14 stations' escalators and straight corridors beat the rule
(the √2 zigzag on a long straight corridor, as at Pierrefitte - Stains, D to T11). One rider, two accesses: an
observation, no rule change. The user (2026-12-21): "No need to update the times from these measurements, because
I'm not timing access to all the region's stations [...] but I think it's useful as calibration." Kept as a
calibration point: the rule runs slow on these two accesses, by 17 s and 60 s.

## 2026-12-21 — Heights, not depths, and elevated platforms at road clearance (user decisions)

The station pages give a platform's height to the street, signed (the user: "I'd like to switch from « profondeur »
to « hauteur », the current way is still ambiguous between elevated and underground / trench tracks"): −21 m under
the street, +7 m above it, 0 m at street level, ± 5 m where the one-flight rule doesn't know the side.

Elevated platforms without a sourced height (the user: "As for above ground stations that are elevated, I think
counting as the default the minimum required to respect road clearance (around 5 meters) is the right move"):
BRIDGE_M 8 m -> 5 m, the generated platforms mostly on an OSM bridge or embankment (rail, and trams on a bridge).
The viaducts of lines 2 and 6 keep their 7 m, from Street View (clearance 5 to 5.5 m, then the deck). With v9.

## 2026-12-21 — Heights from LiDAR HD, a first station: Fontenay-le-Fleury (ticket #58, exploratory, not preregistered)

The user: "take one station, download the dataset, and try to see if we can extract the necessary info". It works on
this one. IGN's tile (172 MB, flown 2022-03-14) is downloaded, hashed, read and deleted by
`scripts/lidar_heights.py`. Method and limits in results/lidar/README.md, values in
results/lidar/fontenay-le-fleury.json, a 3D view in outputs/lidar/.

- Platforms at 154.1 and 154.2 m, 0.55 and 0.64 m above their rails, spread 3 to 4 cm around a straight slope.
- The forecourt is level with platform 2 (−0.1 m). Platform 1 is reached by the underpass, its floor 3.2 to 3.3 m
  below the rails: 4.8 m up and 4.3 m down from the forecourt.
- The avenue is 4.6 m below the platforms, the underpass's north mouth 4.2 m, its south mouth 3.5 m: one flight. Check: the station
  stairs rise 4.12 m for the 26 steps OSM estimates, 16 cm a step.
- The road bridge and the footbridge west of the platforms: 8.0 to 8.1 m from rail to the top of the deck.
- Against the rule (one flight, 5 m, 20 s for every entrance and both platforms): ups plus downs run from 0 to 9.2 m
  over the 10 entrance-platform pairs, median 4.7. The rule is right on the middle and can't tell the level platform
  from the one across the tracks: IDFM's feed has one stop point for both.
- IDFM's entrance points are flat: two of the five stand at the underpass's mouths, where the ground 2 m away can be
  4 m higher. The height has to come from the footway, not from the point.

One station, an easy one (open air, well drawn in OSM). No model value changes. Before any does: the preregistered
comparison with the sourced heights (ticket #58).

## 2026-12-21 — Changes without the planner's margin (user decision)

The user, after TR2: "OK, then let's delete the time penalty for changes. Also, the show up and go rider is
opportunistic and will either walk or ride a bus at the end of a journey depending on which is faster. And how serious
is this padding? I guess it models in some cases the show up and go rider coming up to a stop, having a bus they
could take leave one minute later and then taking the next one, which is dumb."

The engine already takes the fastest of walking and riding at the end of a journey (and everywhere): the search keeps
every stop reached and the propagation the best of them, walking from the start included.

How serious, measured before the change (a copy of the current v8 network whose declared changes lose the margin,
200 origins drawn by residents, 08:00, show up and go): 189,707 of the network's 674,707 changes are IDFM's declared
times in force, 187,667 of them with a bus. Per origin (median over origins, cells weighted by residents): 1.1 min
saved on average (mean 1.7), 46% of cells faster, the 90th percentile of cells 5 min faster, the largest 22 min.
Residents within 45 min +4.9% (median over origins, mean +7.9%), within 60 min +4.2% (mean +9.7%). The copy took the
margin off the declared time without the engine's floor at the street walk: the rebuilt network will save a little
less. Scratch script: padding.py, not committed.

The rule (corrected feed v9, `corrections.unpadded_transfers`): a change left as IDFM declares it (not re-timed by the
rule or through the street) takes the declared time less 2 min, or less 3 min when one end is not a metro, RER,
Transilien, tram or cable stop (a bus), at least 0, plus the 10 s boarding wait. The engine keeps the street walk
where it is longer. The 3 min is most bus changes' margin, not all: 10 to 29% of them have 2 min (results/prim_margins),
and there the model's walk is 1 min short (methodology.md).

## 2026-12-21 — Measured or estimated: LiDAR HD on the open-air stations' pages (user decision, ticket #58)

The user: "these stations get a "measured" tag, and all others an "estimated" tag." A station is « mesurée » once the
user has validated its LiDAR HD heights in 3D, on its page of the local server. 648 of the 980 stations have a platform
in the open air. Rejected and unreviewed ones, and the underground ones, documented depths included, are « estimée ».

The tag says what the page shows, not what the model counts: its heights stay the platform table's until a position is
stated here and tested. The viaduct stations of lines 2 and 6 have the button too. A few ran as tests of the code
(Stalingrad, Bir-Hakeim, Barbès, Passy, Chevaleret), without looking at their height above the street: the 7 m of
2026-12-21 is still to be tested, and what counts against it is to be written before those stations are opened.

## 2026-12-21 — Platforms placed by hand in the 3D view (user request, ticket #58)

The user: "I'd like to be able to right click and say "hey platform is here!"". A right click on a point of the 3D
view, without moving, opens « Le quai est ici », with the station's stop points in the open air. The mark
(results/lidar/platform_marks.csv: stop point, Lambert-93, NGF height, date) becomes a platform: the surface clicked,
as long as the generated platform, along the nearest track and sloping with its rails. It replaces what the measure found
within 2 m, and takes its outline and its footways. The station is measured again at once. A right click near a mark
takes it back. On Fontenay-le-Fleury, a mark on platform 1 gives 154.20 m against 154.18 measured, and the same ways.

## 2026-12-21 — Heights only, and access times from the measures, each way (user decisions, ticket #58)

The right click changed the same evening. The user: "« le quai est ici » restarts everything, and it should only be
used to mark the height, not the location". A mark now gives a platform's height (« La hauteur du quai est ici »): the
platform keeps its place and slope, the figures follow at once, nothing is measured again. The platforms the laser
doesn't see (under a roof, built after the flight) are offered too. The first mark (Chaville Rive Gauche) goes to the
nearest platform.

Access times (the user: "I'd like the measurement to directly give the option to update the stored access times, per
direction"): from a validated measure, each entrance, platform and way can take the measured vertical part, 4 s per
metre climbed and descended (the project's rule), the walk kept. The updates (corrections/lidar_access.csv) enter the
model with the next corrected feed version, as one-way pathways. Not done: that rebuild (every network), and the
methodology paragraph, to write when it is.

The entrances are drawn in 3D where IDFM puts them (numbered points), joined to the footway they are measured from.

## 2026-12-21 — The timed rider in the engine, against PRIM and the prototype (ticket #60, a check, not preregistered)

The user: "Add the timed rider to the engine then". The rule above ("Changes without the planner's margin" and "An
adaptive margin at changes"), in the engine for the map's timed mode (ticket #60: the design and its tests). The
show up and go rider is unchanged (every identity check identical). This is a check of the implementation, not a
test of a position: no verdict, nothing in the track record.

`scripts/timed_rider_engine.py`, the 300 cached answers of 2027-01-05 (seed 21, 60 pairs, no request), the current
network (corrected feed v8). Per request, the engine's rider plans its own journey (the planner's best to the cell,
not PRIM's lines) and its trip is taken at its latest minute, plus the early margin (as the timed map counts it).
`results/timed_prim/timed_rider_engine_20270105.json`.
- Engine rider - PRIM, per pair (58, the median over PRIM's distinct trips as the prototype): median -0.01 min,
  median |gap| 2.63. Per request (284): median -0.55, |gap| 3.11, faster than PRIM in 53%.
- The prototype (PRIM's own plans ridden), on the same 281 requests: per pair median +0.59, |gap| 1.55; per request
  +0.42, |gap| 2.03.
- Engine - prototype, per request: median +0.18 min, |diff| 0.93. Where the engine plans PRIM's lines (161 of 281):
  |diff| 0.60, 70% of them 0 to 1 min above the prototype, which is the minute the engine leaves on (the timed pick's
  rule) where the prototype left to the second. The larger differences there come from the boarding rule (the
  model's, a full 10 s wait before the departure, where the prototype boarded a train leaving at the second it was
  ready: Gallieni, 351 > 318, 8 min) and from other stops of the same lines.
- Where the engine plans other lines than PRIM, it is often faster (pair 12: H > J in 61 min against PRIM's 1102 > J
  in 86) and sometimes slower (pair 50: 14 > A > 6542 in 81 min against PRIM's 14 > J > 6516 in 62): the plan is the
  planner's best by its planned arrival, and the rider can be slower than planned.

## 2026-12-21 — The timed rider en route: the first vehicle to the next change (user refinement)

After the engine's first timed rider (ticket #60, which rides the planned line only), the user asked whether the plan
should only fix the departure, then said: "No, not what I meant. They take the planned route, but will simply not wait
for the next train or the next bus, and will take whichever line is faster to get them to their next transfer
(applicable to buses, I guess a bit of an edge case)." Before that: "I don't expect the timed traveller to act any
differently from the turn up and go one once they are en route."

The rule, refined: the plan fixes the departure and the stops (each boarding stop and the stop where one gets off).
Between two of them the rider takes whatever vehicle reaches the next planned stop first, any line serving both stops
in that order, from the moment they are ready (the model's change time and boarding wait). Replaces "never another
line" for the ride, the planned stops staying fixed (the rider still arrives at a platform).

**In the engine (2026-12-21, ticket #60, a check, not preregistered, no verdict).** The engine's rider now takes,
between two planned stops, the vehicle of any line arriving first at the next one. Same cached answers and script as
"The timed rider in the engine" above (`results/timed_prim/timed_rider_engine_20270105.json`, recorded again):
- Engine rider - PRIM, per pair (58): median -0.41 min (planned line only: -0.01), median |gap| 2.43 (2.63). Per
  request (284): median -0.63 (-0.55), |gap| 3.08 (3.11), faster than PRIM in 55% (53%).
- The prototype on PRIM's plans (planned line only), unchanged: per pair +0.59, |gap| 1.55.
- Engine - prototype, per request: median +0.15, |diff| 0.93. Where the engine plans PRIM's lines (161): |diff| 0.62.
- With the model's own change times and no margin, the rider differs from its plan on 0.006% of stop-minutes at
  Châtelet and Meaux (a later trip of a pattern arriving first, by 2 to 3 min), 8 cells of the Châtelet map.

## 2026-12-21 — Underpasses marked by hand (user request, ticket #58)

The user: "I have an underpass here I'd very much like to tag as such so that twice its height is counted for crossing
the tracks". A right click gives an underpass's floor. Every access not seen whole whose entrance is across a track from
its platform goes down to it and up again. Tried without saving on Sèvres Rive Gauche, a floor 4 m under the platforms:
entrance 3 to platform 1, +0.4 m directly, becomes 3.4 m down and 3.8 up, the four ways the laser sees whole unchanged.
The measures now keep the tracks in the open air (version 6), outside the figures a verdict is about.

## 2026-12-21 — Does depth accuracy matter to what one reaches? (user question, exploration)

The user: "how much does accuracy on the depth of stations matter in terms of access? Take a few stations, fuzz
heights within +/- 50% and evaluate how much this changes in terms of reach area. Do this for both deep stations
around 22m (beyond that I'll assume they are elevator first access) and shallow ones, as well as Transiliens, with
departure points at each entrance. I've spent a hunk of yesterday and today trying to pin depth down and I am going
into quite a rabbit hole with it but it very much may not matter at all."

Method (scripts/depth_sensitivity.py, written before the run): 5 deep stations (about 20 m: Montreuil - Hôpital,
Pelleport, Mairie de Saint-Ouen, Maison Blanche, Châtelet - Les Halles), 4 shallow metro (Alésia, Bourse, Brochant,
Boucicaut, 6 to 7 m), 4 Transilien (Argenteuil, Bécon les Bruyères, Bois-le-Roi, Bessancourt, 5 m by rule). From each
entrance, the station's platform depths x 0.5, 0.75, 1.25, 1.5 (4 s per metre on the access), the current network,
08:00, show up and go. Residents and area within 30, 45, 60 min against the depths as they are. Not preregistered: no
threshold was stated for "matters".

Results (2026-12-21, results/depth_sensitivity/stations.json, 59 entrances, medians over entrances): a depth off by
half changes the access by 4 s per metre of error, so the residents reached move by the share of the isochrone's
edge that many seconds cover.

| Depth x | Deep (about 20 m) | Shallow metro (7 m) | Transilien (5 m) |
|---|---|---|---|
| 0.5 | -24 s: residents within 30 / 45 / 60 min +4.7 / +2.6 / +1.3% | -14 s: +2.1 / +0.9 / +0.4% | -10 s: +1.8 / +0.7 / +0.3% |
| 0.75 | -12 s: +2.5 / +1.4 / +0.7% | -7 s: +0.6 / +0.3 / +0.1% | -5 s: 0 |
| 1.25 | +12 s: -2.2 / -1.2 / -0.6% | +7 s: 0 | +5 s: 0 |
| 1.5 | +24 s: -4.2 / -2.0 / -1.1% | +14 s: -1.5 / -0.8 / -0.3% | +10 s: -1.4 / -0.9 / -0.5% |

- The deep stations' ±50% is ±20 to ±44 s at the station (Châtelet - Les Halles averages its platforms, 10 m),
  worth 2 to 3% of the residents within 45 min, 1 to 1.6% within 60.
- Shallow and Transilien stations: under 1% within 45 min at the median. Single entrances reach 4 to 5% (Alésia,
  Bessancourt), and Bois-le-Roi +12.5% within 60 min for 10 s less: a train caught or missed on a line every 30 to
  60 min, a timetable step more than a depth.
- The model counts whole minutes, so small shifts often change nothing (x 1.25 on shallow stations, Montreuil -
  Hôpital at x 1.5), and the effects are steps, not smooth.
- Not in the test: the same error at the destination station and at changes there. On a trip it adds up at most
  over both ends, and over many stations the errors partly cancel.
- For scale: Pont Cardinet's √2 walk was 60 s slow against the user's timing, the planner's margin on bus changes
  was 2 to 3 min (1.1 min per origin at the median).

The user, after these results: "Don't forget the exit as well and the vertical penalty for transfers." Second run,
method written before it (scripts/depth_sensitivity_network.py): a depth changes the walk in, the walk out (the
cells' egress table) and the rule's height term at changes (max(8 m, the difference)). Variants: one class of
platforms scaled at a time (deep, 15 m or more, shallow metro, RER and Transilien under 15 m) by 0.5, 0.75, 1.25,
1.5, and every station by its own random factor in [0.5, 1.5] (3 draws), in a copy of the current network's bundle.
Origins: 200 drawn by residents, and the 59 entrances above. Residents within 30, 45, 60 min.

Results (2026-12-21, results/depth_sensitivity/network.json; 1,256 platforms with a depth: 54 deep, 755 shallow metro,
437 RER and Transilien; medians over origins, and the 90th percentile of the absolute change):

| Variant | From residents: within 45 / 60 min | Mean minutes | From the entrances: within 45 / 60 min |
|---|---|---|---|
| Deep x 0.5 / x 1.5 | +0.4 / +0.6%, -0.4 / -0.7% (p90 2.8 to 3.1%) | -0.14 / +0.14 | +1.9 / +1.3%, -1.9 / -1.1% |
| Shallow metro x 0.5 / x 1.5 | +0.1 / +0.1%, -0.1 / -0.1% (p90 1.6%) | -0.03 / +0.05 | +0.3 / +0.1%, -0.3 / 0% |
| RER and Transilien x 0.5 / x 1.5 | +0.4 / +0.4%, -0.5 / -0.4% (p90 2.6 to 3.1%) | -0.07 / +0.07 | +0.4 / +0.1%, -0.4 / -0.2% |
| Every station its own factor in [0.5, 1.5] (3 draws) | 0 / -0.1% (p90 1.7 to 2.0%) | +0.02 to +0.03 | -0.1 to -1.2% / -0.1 to -0.7% |

- With access, exit and changes all counted, a whole class of stations off by half moves what a typical resident
  reaches within 45 min by half a percent at most, 0.14 min on the mean trip.
- Errors scattered across stations, the likely case, move it by nothing at the median and 2 s on the mean trip,
  1 to 2% for the origins most exposed (90th percentile).
- From the stations' own entrances, the deep ones move 2% within 45 min, the others under half a percent.
- The random draws lean slightly slower: the change rule's 8 m floor keeps shallower depths from shortening changes,
  while deeper ones lengthen them.

The user's conclusion (2026-12-21): "the depth hunt was yak shaving all along and this factor barely matters for
the trips." The depth rules stay as they are (sources where they exist, one flight otherwise), no more depth
research.

## 2026-12-21 — Do change times matter to what one reaches? (user request, exploration)

The user: "Now let's run the same analysis for transfer times." Method (scripts/transfer_sensitivity.py, written before
the run): the current network's changes in three classes, as the bundle holds them (the walk in force, the boarding
wait apart): the rule's re-timed metro, RER and Transilien changes, IDFM's declared times (bus changes, stops without
a generated platform, with the planner's margin on v8), and the street walks between nearby stops (R5's own). One
class scaled at a time by 0.5, 0.75, 1.25, 1.5, and every change by its own random factor in [0.5, 1.5] (3 draws), in
a copy of the bundle. 200 origins drawn by residents (the same as the depth run), 08:00, show up and go. Residents
within 30, 45, 60 min and the mean trip. Not in it: the 10 s boarding wait and changes at a same stop (no time in
the engine).
Added before the run, the user: "Also randomly make every change +/- 3 minutes as an additional scenario (capped
at instant on the low end, no negative times)": every change plus its own offset drawn in [-3, +3] min, at least 0,
3 draws.

Results (2026-12-21, results/transfer_sensitivity/network.json; the network's changes: 1,960 by the rule, median
99 s, 189,707 IDFM declared, median 368 s, 483,040 street walks between stops, median 486 s; medians over the 200
origins, p90 the 90th percentile of the absolute change):

| Variant | Residents within 45 min | Within 60 min | Mean trip |
|---|---|---|---|
| Rule x 0.5 / 0.75 / 1.25 / 1.5 | +2.8 / +1.2 / -0.6 / -1.0% (p90 4 to 12%) | +3.7 / +1.4 / -0.9 / -1.8% | -0.91 / -0.38 / +0.24 / +0.42 min |
| Declared x 0.5 / 0.75 / 1.25 / 1.5 | +5.6 / +1.6 / -0.5 / -0.9% (p90 3 to 22%) | +5.2 / +1.7 / -0.8 / -1.4% | -1.34 / -0.52 / +0.33 / +0.55 min |
| Street x 0.5 / 0.75 / 1.25 / 1.5 | +15.1 / +4.3 / -1.3 / -2.3% (p90 5 to 41%) | +11.1 / +3.4 / -1.6 / -2.6% | -2.63 / -0.82 / +0.37 / +0.60 min |
| Every change x its own factor in [0.5, 1.5] (3 draws) | +3.9 to +4.7% (p90 14 to 15%) | +3.1 to +3.7% | -0.76 to -0.83 min |
| Every change ±3 min at random, at least 0 (3 draws) | +3.9 to +4.6% (p90 12 to 13%) | +3.0 to +3.9% | -0.79 to -0.89 min |

- Change times matter about ten times more than depths: the rule's 1,960 metro and RER changes off by a quarter move
  the residents within 45 min by about 1%, more than every deep station off by half (0.4%).
- Scattered errors don't cancel here, unlike depths: symmetric random errors make the city 4 to 5% larger within
  45 min, because the search takes the changes that came out too short and avoids the ones too long. Noise in change
  times biases the model fast.
- The effects are lopsided: shorter changes gain more than longer ones lose, the search having other ways round.
- The street walks between stops are R5's own walks on OSM, scaled here as a walking speed would be: their large
  effect says walking between stops carries much of the network, not that their geometry is uncertain.
- On v8 the declared class still holds the planner's margin (removed in v9): its x 0.5 (+5.6%) is close to the margin's
  removal measured before (+4.9% within 45 min).





## 2026-12-21 — Access per train direction, shown not modelled (user decision, ticket #58)

The user: "station access should also be given per direction [...] I meant per direction for the train one takes",
then: "the model will remain rather crude, but I think splitting is too risky". So IDFM's single RER and Transilien stop
points stay one for both directions in the model. The measures say which trains leave from each platform: guessed from
the running side (on the left on the SNCF's lines, not guessed on A and B), set by the user on the right click. Tried on
Fontenay-le-Fleury, Sèvres, Chaville, Bellevue (line N: platform 1 towards Dreux or Rambouillet, 2 towards Montparnasse,
islands both ways, as the SNCF's even track towards Paris), Juvisy, Houilles (RER A: « sens à préciser »), Marly-le-Roi.

## 2026-12-21 — Are the timetables optimistic? (user position, preregistered)

The user: "OK, now it looks like my assumptions aren't too bad, and that my times match Google Maps pretty well. But
they aren't perfect to the minute, and I think I'm still being reasonable in terms of station access times. Could
it be the timetables are just really optimistic? I think this is the next order of work and the next thing to check
there."

Note: Google Maps and PRIM plan on the same published timetables (IDFM's GTFS), so agreeing with them says the model
reads the timetable as they do, not that the timetable holds on the ground.

Test (criteria Claude's, from the user's words, to confirm with the user before data is recorded): real-time data
recorded on ordinary weekdays (ticket #61, PRIM's real-time services, no request before the user agrees to a count),
matched to the timetable's trips of the same day.
- **OPT1:** right if, at the median over the trips recorded, a vehicle takes longer than scheduled between boarding
  and alighting (real arrival minus real departure, against the scheduled), for buses and for rail each.
- **OPT2:** right if, replaying the model's 60 PRIM pairs of 2027-01-05's comparison on the recorded vehicles (the
  show up and go rider, the same rides with the real times, and the trips cancelled taken out), the median trip is
  at least 1 min longer than on the timetable. Wrong if under 1 min.

## 2026-12-21 — Do the planners pad to cover delays? (user position)

The user: "My hypothesis about this is also that PRIM papers over delays and variance (mostly downwards) in metro speeds
by padding a lot via overestimation of the time to board, transfer times, platform access times. It produces mostly
realistic times, and also it tends to be cautious because travellers notice it more when they're late than when they're
early. So my claim is that the planners lie a little bit."

**Already seen when it was stated, so not a test** (`scripts/prim_metro.py`, 100 PRIM requests, all-metro trips of
2027-01-05, results/timed_prim/prim_metro_20270105.json, pairs kept on the model's route):
- Changes: padded. On the 25 trips with a change and the same lines and stations on both sides, the model is 1.9 min
  faster per change (mean), and IDFM's declared change times are PRIM's walk plus 2 min.
- Access and boarding: no padding seen against the model. Without a change, the median gap is -0.1 min (21 trips).
- Rides: none. PRIM's are the timetable's, to the second (41 of 41).

**A second idea of the user's, a question and not a claim:** "Could it be possible that PRIM tries to steer users away from
changes because its designers know users don't like changes, and instead of going for a "minimum changes" option, injects some
subjective time into it and overcounts the time consumed by changes? Or maybe I'm being optimistic as to the time a transfer
takes myself." The timings alone can't separate a dislike of changes from a margin for delays. The second half was looked at
on 2026-12-22 (République, Saint-Lazare).

**To test, on ordinary weekdays from 2027-01-05** (ticket #61's recordings. Criteria proposed by Claude,
agreed by the user on 2026-12-22, before any of those recordings). Trips by metro, RER or train whose real times can be read, PRIM's planned duration
against the same trip on the real vehicles, with the model's change times:
- **PAD1 (realistic):** right if, on trips with a change, PRIM's duration is within 2 min of the real one at the median.
- **PAD2 (cautious):** right if the real trip is no longer than PRIM's on at least 65% of the trips with a change.
- **PAD3 (it covers delays by the changes):** right if the share of trips longer in reality than PRIM's is at least 15 points
  higher without a change (no margin) than with one.
- The trial of 2026-12-22 (school holidays) doesn't count. If the metro's predictions prove unusable, the verdict is for
  RER and trains only, and says so. Why IDFM chose the margin is not something these data can show.

## 2026-12-21 — The transfer rule at République, against OSM's corridors (user request, exploration)

The user: "show me how one walks from one platform to another. This is a test of the rule. Also, the station has a total
of 2.3 km of corridors, and I doubt a single change requires 400m+ of walking, but I may be wrong there."

République is drawn in OSM down to the platforms (extract of 2026-12-04): 1.70 km of walking lines, 838 m of them on the
platforms. The 80 changes between lines, walked by the quickest way, averaged over where one gets off, at the rule's
own speeds (1.333 m/s, 4 s per metre climbed), stairs rising 0.55 m per metre of run (assumed). Page and working files
in outputs/republique/ (not in git).
- **No change takes 400 m:** the longest averages 218 m, 253 m from the worst spot (lower hall closed: 239 and 274 m).
- **The rule is close here:** the rule with v9's platforms less the traced walk, median -10 s, within 30 s on 61 of 80,
  short by more on 19, never long by more. Lower hall closed: -13 s, 52 of 80. Still short between line 3 and lines 8, 9
  and 11 (medians 36 to 51 s). IDFM's walk (declared less 2 min): median +14 s.
- **The half platform (the user, same evening: "my engine starts each transfer by walking half a platform's length,
  that's the conservative part"): right.** The rule counts half the platform x 1.41 (median 51 m), the traced walk
  averages 25 m of platform, 31% of its length, as exits are often near the middle. About 25 s too long. The corridors
  and stairs are about 36 s too short. The two errors offset each other: removing the half platform alone would leave
  the rule short.
- **Corrected twice the same evening, both times from the user looking at the page.** First version -56 s: the stairs from
  line 3 to the main hall were left out ("this route doesn't make any sense"). Second -22 s: the lower hall (level -2)
  and the passage under lines 8 and 9 (level -3) were missing ("it also drops an whole level"). Both are in OSM, as
  relations 6704978 and 6705357, and the extraction read ways only.
- **Not known:** two staircases inside the lower hall have no stated destination (joined to the main hall, the median
  doesn't move), two from line 8 towards Balard stop 10 m short of the passage. Both unused. The user says the lower
  hall is closed for works, no source found for it. One large station, not the network: no rule change follows from it.

**Position (the user, 2026-12-21, after this check):** "in terms of transfers, I think my method is mostly OK, it's just
that a planner using it, given how I take the median will be slower than expected half the time. It's about real times,
not guaranteed ones, and I think this fits a subway system". Not tested. The rule stays as it is.

## 2026-12-22 — The transfer rule at Saint-Lazare, against OSM's corridors (preregistered)

A second station for the check made at République, on the user's position that the rule "is mostly OK". Chosen for its
mapping (all line pairs joined in OSM), before any result. Changes between metro lines 3, 12, 13 and 14, every
platform to every platform of another line, everything open.

- **ST1:** right if the rule (v9 platforms) is within 30 s of the traced walk on at least 60% of the changes and the median
  gap is under 20 s either way. Against it: either one fails.

The 1.33 m/s, 4 s per metre climbed and 0.55 m of rise per metre of stairs stay as at République.

**Outcome: ST1 wrong.** Within 30 s on 18 of 48 changes (38%, 60% needed), median gap +10.6 s (under 20). 12 changes short by
more than 30 s, 18 long by more. The walks were fixed before the rule's figures were seen (lifts, one-way escalators, a flight
of steps tagged on one floor, ticket gates checked). `scripts/traced_changes.py saint-lazare`, results/traced_changes/.

- **Why, mostly: line 13's platforms are in the wrong place.** The generated ones are centred 58 and 66 m west of those OSM
  draws (other lines: 7 to 21 m), away from line 12 and towards 3 and 14. So 12 to 13 is 71 s too long, 13 to 14 is 70 s and
  3 to 13 is 47 s too short (medians).
- **After the fact, not a test:** the same rule with the platforms where OSM draws them gives 25 of 48 within 30 s, median
  +13 s, mean error 30 s instead of 46. Still under 60%. With a third of the platform instead of half: 32 of 48, median -3 s.
  Chosen after seeing the data, so it needs other stations before it means anything.
- IDFM's walk (declared less 2 min): median -3 s, but within 30 s on 22 of 48 only, 180 s flat for every change with line 14.
- **Corrected after the outcome was seen (the user, looking at the page):** "I 100% dont backtrack to get to line 13 from the 3
  eastboud, there's a straiway at the back of the train". The stairs were on the map. Towards Saint-Denis the traced walk
  doubled back along the other line 3 platform, a few seconds quicker. Walks now keep off other tracks' platforms unless that
  costs over 30 s. It was 17 of 48 and +16.5 s before: wrong either way.
- The longest change is 321 m on average (12 to 14), 365 m from the worst spot.

**Position (the user, 2026-12-22, after République, Saint-Lazare and Madeleine):** "I can call my rule a bit optimistic on
transfers, but overall I'd say it fits inside the 'fine' end of the spectrum, and it works much better than absorbing variance
through padding as IDFM does". Madeleine could not be traced: OSM draws its platforms only. The rule stays as it is.

## 2026-12-22 — Which metro lines bunch (user position)

**Position:** "line 13 is pretty reliable in terms of not bunching. I think line 3 bunches somewhat. And since the displays
work, all trains should have been captured by the feed."

**BU1, test, written before the run** (the general spread of the gaps by line had been seen, not this measure): 2026-12-22,
7:15 to 10:45, `realtime_metro` passages. Bunching = share of gaps under half the station's scheduled median gap, less the
share the timetable gets when blurred by the line's own fuzz (17 to 33 s). Median over the line's stations, the 12 lines
with 85% of their trains or more, line 14 out (its feed copies the timetable). Line 13 on its trunk, La Fourche to
Châtillon. Right if line 13 is among the 4 lowest of the 12, and line 3 above zero by 1 point or more. One holiday morning.

**Outcome: line 3 right, line 13 not supported.** Line 3: 3.6% of gaps under half the scheduled one, 0% for the blurred
timetable, +3.1 points (4th of 12). Line 13: 3.9% against 1.9%, +2.0 points, 6th of 12 from the most bunched, mid-table, not among the 4 lowest
(4, 11, 9, 8). Its gaps over twice the scheduled one: 10%, against 1%. Most: line 5, +6.6. Weak spots: line 9's fuzz (33 s,
the largest) may hide its real bunching, the fuzz being measured from the trains themselves, and most lines sit within
2 points of each other. That the feed captures every train is not tested: it needs trains counted on a platform.

## 2026-12-21 — The price of having to be on time (user position)

The user: "it also depends on the use case and the lives people lead. If one can get away with being 5 or 10 minutes late
or not". "A line that's late 10% of the time can end up costing the delay 100% of the time for some people, and delays
also compound. For two lines at 90% reliabilty, a linked trip that needs both ends up only 80% reliable".

The user's example: the platforms at Montparnasse are 27 min from their door, "but i would never dream of leaving only 30
even minutes before my train to Bordeaux I have booked and is now full, so Montparnasse feels around 35 to 40 minutes
away, not 27". "At 27 minutes, i'dd be at the terminus bumpers watching my TGV depart half the time."

A second example, from memory: "I worked at Gare de lyon for a month in 2013. and the commute felt like 20-22 minutes, but
for taking a TGV there, it fells like 35 minutes." Same station, 13 to 15 min apart by purpose. Both examples are booked
trains, so neither separates the metro's reliability from the train's own margin.

Without a train, the user's own margins: an exam at least 20 min, a job interview 10, a medical appointment 5 to 10, and
5 more if the place is unfamiliar. Same network, so the margin rises with the stakes, and not knowing the place is a
separate part. Stated from habit, in round numbers, not measured.

At the other end, opening a small place to the public a few days a week, "very low stakes": the user was routinely 5 to 10
min late, as visitors could call or be told. The margin can be negative, and a phone call replaces it.

A fallback counts too: on a direct Transilien trip the user had the RER A as a second way. Lines needed one after the
other multiply their failures, lines that can replace each other divide them.

A counter-example with a train: in another city, the user walked about 25 min to the station rather than take a tram up to
10 min faster, "because I could time my arrival to the station to the minute", and boarded TGVs at most 5 min before
departure, a missed one costing nothing. None was missed. So a booked train does not ask for a margin by itself. The
certainty of the walk and the low stakes changed together here: this does not say which of the two did it.

So the margin follows what is at stake on the trip, and is spent every time, not only on the bad days. Part of the 8 to
13 min is for the long-distance train itself (doors, coach, platform), not for the metro's reliability.

**On complaints:** "Everyone will complain about travel times, me included." The time people quote is the one they have to
allow, not the usual one. The user links the idea to Alon Levy's writing on the margin transit imposes, read years ago (post
not found again, so not a source here).

**On padding as the answer** (2026-12-22): the user's transfer rule "works much better than absorbing variance through padding
as IDFM does". A margin inside the travel time hides the uncertainty. A usual time and a safe time, shown apart, state it.

**On comfort, a third thing beside time and margin** (2026-12-22): from line 14 to line 12, Madeleine costs about 40 s more
than Saint-Lazare by the timetable, for half the walk. The user: "this essentially trades 30 seconds for a more relaxed
transfer. I may have been projecting, but this would be a choice i'd make every day i'm not in a dreadful hurry".

**On uneven gaps** (2026-12-22): "irregular trains are also a staple on line 9. Which also means the headway cannot be simply
averages, because with say a sequence of 2, 1, 3, 6, 2 minutes between trains, there's a 40% or so chance to land in the 6
minutes headway block". Exact: 6 of 14 min, 43%, and a mean wait of 1 min 56, not 1 min 24. So waits are taken from the
trains one by one, never from a mean headway. Its other side, from the platform: a long gap and a full train, then "a much
emptier one a minute or so later", and trains turned back at Porte de Montreuil. The operator has many reasons to "be a bit
relaxed about not running all the scheduled trains". On the morning of 2026-12-22, line 9: 20% of riders landed in a gap over
4 min (11% of the gaps), the next train came 3 min 30 after a gap over 5 min (median), no turnback seen.

**Tests, agreed by the user on 2026-12-22** (ticket #62, on the recordings of ticket #61 from 2027-01-04):

- **REL1 (the margin is earned):** on metro trips of 20 to 35 min to Montparnasse, the time that is enough 99 times out of
  100 is at least 5 min above the median (35 less 27, less 3 min assumed for the train part). Against it: under 5 min,
  the margin is mostly habit.
- **REL1 in January:** five days can't show a 1 in 100. Until months are recorded, REL1 is judged on the time enough 95
  times out of 100, at least 3 min above the median. Agreed with the user on 2026-12-22, before the January recordings, but
  after the trial morning of 2026-12-22 (all trips, 95th percentile 6.1 min above the ideal median).
- **REL2 (delays compound):** the gap between the time enough 19 times out of 20 (95%, set at 9 out of 10 at first, changed with the user before any
  data) and the median is at least 2 min larger
  with one change than on direct trips of similar length. Against it: under 2 min.

**What delays and uneven gaps cost** (2026-12-22, ticket #65). The user: "this deserves some fuzzing and a timetable correction
for the network, counting how much delays and irregular metros hurt travel times". The test: the timetable disturbed at random as
the trial morning was (gaps, missing trains, delays), many times over, and the same trips on each. Two riders: one who keeps the
lines planned on the timetable, one who knows how everything runs and picks the best. Then a stretched timetable, slower and less
frequent, set to the same waits and rides. Expected before the run (Claude's), after the replay of ticket #62 had been seen (+1.5
min on average, metro only +0.5):

- **FZ1:** everything together costs the rider who keeps their lines 1 to 2.5 min on average, the one who knows under 1 min.
- **FZ2:** the metro's irregularity and missing trains alone cost under 40 s on average on the trips that use the metro.
- **FZ3:** the stretched timetable gives the first rider's average cost within 25%, and under half of the rise at the 95th
  percentile.

**The feeds are taken as trustworthy, and line 3 at midday** (the user, 2026-12-22, ticket #65). "Let's assume the feeds are
trustworthy. And I often go down to line 3 and see 5 minutes waits on a weekday, in the middle of the day, well known cost
cutting measures". So a train missing from the metro's feed is a train that did not run, on lines 3B, 6 and 7B too.

- **L3M (line 3 thinned at midday):** on the ordinary weekdays recorded from 2027-01-04, 11:00 to 16:00, over the median station
  of line 3. "Often" is read as: at least 1 rider in 10, coming at random, lands in a gap of 5 min or more. Against it: fewer.
  Whether it is a cut in what was planned is a second question: trains run against the timetable's, and the timetable's own gaps.

**On the metro, people wait** (the user, 2026-12-22, ticket #65). "people don't adapt on the metro, because they'll only know about
the delay when already on the platform, then the right move in this situation is almost always to wait for the train to show up".
So the cost of delays on the metro is the one of the rider who keeps their lines.

- **WAIT1:** on the trips by metro and tram only, a rider who knows everything beforehand and picks the best saves under 10 s on
  average over the one who keeps their lines, and over 2 min on fewer than 1 departure in 20. That rider knows more than anyone on a
  platform, so little to gain for them is less still for a real one. Against it: more.

## 2026-12-22 — A platform per line where IDFM shares one stop between lines on separate tracks (the user's rule)

The user, on Saint-Michel Notre-Dame's page (B and C at one stop, `IDFM:monomodalStopPlace:44877`, its generated platform
on B's track, C's absent): "the platforms should follow each line's track here". IDFM's timetables put several lines at one
stop at 62 platforms of the station pages. Many are one platform in fact (Cergy A and L, Pantin E and P), some are apart,
on other levels or across the station: Saint-Michel B and C, Châtelet A and B/D, Gare du Nord B/D and H/K, Gare de Lyon A, D
and R, La Défense A and E, Porte Maillot C and E, Juvisy C and D.

The rule (the user's, for feed v9): where the lines of one stop run on separate OSM tracks, each line gets its own
generated platform on its own track, with its own access time and height, and the change between them is a change like any
other (the transfer rule). Where they share a track, one platform as now. Uniform, no list of stations.

The user, the same day, refining it: "I think there are platforms visible in openstreetmaps. Let's snap the platform for each
line to each RER stop here." Then: "just for this stop". So at Saint-Michel Notre-Dame only (a special case, the user's), B's and
C's platforms are the platforms mapped in OpenStreetMap beside each line's track. Everywhere else the generated stretch stays,
with the per-line split above (OSM's platforms serve only to check the generated ones, ticket #50).

Depths at Saint-Michel Notre-Dame, from the user's knowledge of the station (2026-12-22): "here rer C runs above the seine's
level while B and line 4 run under. I'd place the B at arounf 12 or 15 meters deep, and line 4 at around the same, C ar only 4
or 5 meters deep". Taken at the middle of each range: B and line 4 at 13.5 m below the street, C at 4.5 m (until now 8.75 m for
B and C, from flights counted, and 10.5 m for line 4). Source: the maintainer, a special case for this station.

The user's calls on the first run (2026-12-22): the 100 m search for a line's own track is approved. "split gare du nord's, and
B and D on the same platform is realistic, but they are underground in a through station (share tunnel) while the transilien
depart from above, at track level." So lines whose own tracks are on different levels (in a tunnel against at the surface)
are apart whatever the distance, a uniform test, and B with D stays one platform. And: "Also test for the best line 7 transfer
using the streets": the walk from Saint-Michel's RER platform to Châtelet's line 7, out by the best entrance, through the
streets on the model's own walking network, and down, against the rule's 9:39 and IDFM's 15:00.

The streets for changes between stations (the user, 2026-12-22, "yes" to the rule put after the street test): a declared
change between two different stations is timed through the streets, out by the best exit, the shortest walk on the model's
own street network at the walking speed, and in by the best entrance, as the street changes of
corrections/surface_transfers.csv are. Changes inside one station keep the corridor rule. Feed v9. Measured at Saint-Michel to
Châtelet first (results/transfers/street_changes.json): the streets shorter than the corridor rule on 32 of 40 changes, by up
to 3:26, longer on 2 by 15 to 20 s, all far under IDFM's 15:00.

The cap (the user, 2026-12-22, "this makes sense, let's do it"): the street walk between two stations can only shorten a
change, never lengthen it past IDFM's declared time less its planner margin (corrections.unpadded_transfers). The first run
without it made gaps in the street network into long changes: Orly T7 to line 14 from about 8:30 to 17:00 (the terminal's
corridors are not in OSM), La Chapelle to Gare du Nord from 5 to 7 min to 11 to 12, bus stops a street apart from 2 to 5 min
to about 24. Its cost: where the street walk is truly a little longer than IDFM's figure, the cap hides it (line 7 to
Saint-Michel B stays 6:54 instead of 7:14).

The street graph of these changes (the user, 2026-12-22: "build the street graph from OpenStreetMap before the feed, so a
fresh clone gives the same feed"). The first build took the current bundle's streets, so the feed depended on whether a
bundle was there. Finding: a bundle's street graph is not OpenStreetMap's alone. R5 links each of the feed's stops by
splitting the street under it, and later points snap onto the pieces. On the OSM streets with no stop linked, 1,505 of the
preview's 99,089 changes between stations moved (1,396 between bus stops, 106 bus to rail, 3 rail to rail), median 1 s,
10 by more than 30 s, at most 67 s. With the stops of IDFM's downloaded feed linked, as a bundle of that feed has them
(street_changes.street_graph, built before the feed, data/cache/streets/), all 99,089 equal the v8 bundle's, and the
rebuilt v9 preview equals the one built on the bundle, file for file. The graph is IDFM's feed's, not the corrected feed's
(it can't be: the feed is built from it), so a bundle of the corrected feed may walk a few changes a second or so apart.

- **SP1, to measure (no prediction):** how many shared stops split, and the access time each split line gains or loses,
  station by station. Checked on the pages: Saint-Michel's C platform on the quay's track, not B's.

## 2026-12-22 — A declared change is never slower than going out and back in (the user's position)

IDFM declares 15 min (900 s) from Saint-Michel Notre-Dame's RER stop to each of Châtelet - Les Halles' metro platforms, both
ways, 654 m apart in a straight line (one of about 360 declared pairs between stops 500 to 1,000 m apart, out of 193,289).
The transfer rule keeps 9:39 to 14:11 of it. A declared pair replaces the street walk between its two stops, so the
model cannot do better on foot. The user: "Why publish transfer times from saint michel to chatelet though?" then "In
particular with line 4 where it would be way wuicker to walk on the surface and go down again even".

- **SC1 (the user):** going out and back in, the model's own exit from the platform, the street walk and the entrance down
  to the other platform, is quicker than the declared change at Saint-Michel to Châtelet line 4. Against it: the surface
  route is not quicker there. Also measured, no prediction: on how many declared pairs the surface route is quicker, and by
  how much. If SC1 holds, the rule to put to the user: a declared change is capped by the surface route (feed v9).

The user, after: "why the hal would anyone want to change at chatelet. The only one that makes a bit of sense it to catch line
11, RER A, line 1, or the 14 from RER C or metro 10. The rest are nonsensical because catching rer B is best done here from line
4 or line 10", and "should be easier enough to generate trips with all possible transfers in all possible directions". The test:
for each declared change between two different stations (rail, metro and tram stops), a trip that would use it (from the stop
before on a trip arriving at its first stop, to the stop after on a trip leaving its second), routed by the engine, and whether
the fastest journey takes that change.

- **CS1 (the user):** of the declared changes from Saint-Michel Notre-Dame to Châtelet - Les Halles, the fastest journeys take
  only those from RER C or line 10 (Cluny - La Sorbonne) to lines 1, 11, 14 or RER A. Against it: any other is taken, or
  none of those is. Also measured, no prediction: the share of all declared changes between stations that any fastest trip
  takes.

**Both riders meet the real network** (the user, 2026-12-22, ticket #65). "I'm afraid it's going to be a lot of options to navigate."
And: "the timed rider should also use the real network, with warts and all and will occasionally miss a transfer or a train because of
a delay or cancellation". So the rider who times their departure plans on the published timetable and travels on what really runs. The
new lines: "applying the same delays as the three other automated lines would make sense".

**PRIM's margins and a target arrival time** (the user, 2026-12-22, tickets #61 and #65). "let's see if using the idfm/PRIM margins reduce
the rider's lateness compared to a target arrival time. I think the padding must absorb some of the variance, and that it would be
an indication I'm correct there". The test, on the disturbed timetables of ticket #65: a rider has to be there at a given time, and takes
the last departure whose planned arrival is in time. Planned once with the model's change times, once with PRIM's (IDFM's declared
times, else the walk plus 2 min, 2 min at a same stop), the same lines, then travelled on the disturbed timetable with the model's
walks. Trips with at least one change, targets every 5 min from 9:00 to 10:00. Set before the run:

- **PAD4 (the padding absorbs delays):** with PRIM's margins, the share of arrivals over 1 min after the target falls by at least a third.
  Against it: less.
- **PAD5 (it is well placed; Claude's question):** any margin makes one less late, by leaving earlier. PRIM's does at least as well as the same
  minutes, on average, taken flat off the target. Against it: the flat margin gives fewer late arrivals, by over 1 point.

**Who leaves early, and what counts** (the user, 2026-12-22, observation, ticket #65). "busses can leave early, rail (trams, rer transilliens,
metros), never". And "Negative delays are fine! If I happen the catch the previous late train with less margin than my planned
wait, it should count". Both are rules of scripts/disturbed_network.py: rail vehicles never leave a stop before their time, and
minutes gained count in the median, the average and the worst tenth.

## 2026-12-22 — A full timetable, without closures (user decision)
The user, on evening works on RER B and C: "we'll reconstruct a "full" timetable, without closures or anthing fo rhte sort." It gives the "everything
running" rule (2026-12-21) a timetable that follows it: the map's day, 2027-01-05, has works in IDFM's own timetable.

**The user's position (2026-12-22, after the build):** "this is a fictitious timetable, where the typical delays are counted, and the whole network is assumed to
run. That's a choice, and I think it's defensible: delays are spread in space and may be concentrated in time, while closures are spread in time and
concentrated in space, and the map shows space". In methodology.md ("Un réseau sans fermetures"). Its limit, stated there: some closures last, RER B's north
on weekday evenings all through 2027.

**Sources.** PRIM's traffic messages (one request, 2026-12-22 17:44), kept for that day in `corrections/works.csv` by `scripts/prim_messages.py`. IDFM's
feeds of 2026-12-21 (the model's) and 2026-12-04. Nothing is invented: every trip added is one IDFM published for another day.

**The rule** (`src/idf_transit/full_timetable.py`), the same for every line:
1. *A line with no trip at all from 4 to 17 January* takes Tuesday 2026-12-08 from the feed of 2026-12-04, an ordinary school week.
2. *A train line with works in the evening* (a message whose hours start from 20:00 and before 1:00) takes the trains of Saturday 2027-01-09, from the first hour,
   20:00 or later, after which Saturday never serves fewer stops. A train belongs to the hour it starts in.
3. *A train line with works in the day* takes, for the hours they touch, the trains of Thursday 2027-01-07.
4. *Replacement buses* of those lines go, over the same hours.

**Why Saturday evening:** RER B's full weekday evenings (21 to 23 December) and its Saturdays have the same number of trains at 22:00, 23:00 and midnight (48, 38, 17).
RER A, without works, has 34, 34, 18 on Thursday 7 January and 35, 35, 19 on the Saturday.

**Checks, set before building** (Claude's):
- FT1: no trip of the day changes outside the lines and hours above, and the other days of the feed don't change at all.
- FT2: after 22:00, RER B serves within 3% of the stops it serves on Tuesday 2026-12-22, whose timetable has no works. This tests rule 2 on a real full weekday.
- FT3: every stop of an added trip exists in the feed.

**Outcome (2026-12-22, `scripts/full_timetable.py`, `results/full_timetable.json`):** all three hold. FT1: 32 other days unchanged, nothing outside the plan.
FT2: 1,303 stops served by RER B from 22:00, for 1,301 on 22 December (980 in IDFM's timetable of 5 January). FT3: none unknown. An earlier build failed
FT2 (-25%).
Evenings refilled: B, C, D, E, P and H, and P from 11:00 to 14:00. Not J: its Saturday evenings aren't fuller, so its cut to Mantes stays. 79 lines are back
(T12, T13 and 77 bus lines, 3,233 trips). Evening trains in works are now those of a Saturday, whose hours can differ from a weekday's.

**Corrected the same day, when wired into feed v9:** the first version said the model has no train starting after midnight. Wrong: the engine takes the
day's night from the next day's calendar, where IDFM files those trains. The night of 5 to 6 January kept its works (RER E: no stop served) and lost the 79 lines at 0:00.
So the rule goes on into the night: from 0:00 to 3:00 the lines with evening works take Sunday 10 January's trains where they serve more stops (C, D, E, P, H
and J, not B, already fuller), and the missing lines run on 6 January too. FT1 as written ("the other days don't change at all") therefore no longer holds for 6
January, on purpose: the plan's lines only. The 31 other days are unchanged, FT2 and FT3 hold as before. The added trips' route shapes come from
December's feed where the new one lacks them.
**Corrected on 2026-12-26 (rule version 6), the T12 filled twice:** IDFM's file of 26 December has the T12 until the 31st and no tram in January, so its
whole timetable is generated (179 trams). The evening rule then read IDFM's empty evening as a cut one and added a Saturday's: 54 trams from 20:00 instead of
31. A line without a trip on the day no longer takes a Saturday evening. On the file, 23 trips go, all T12, all starting at 20:00 or later, and nothing else
changes. Departures from 8:00 to 9:00 can't use them, so the matrices keep their minutes (the user: "it should have no influence on the matrices, and they
won't need to be recomputed"): `scripts/carry_matrices.py` moves each to its new network once a sample of its rows, computed again there, is the same.
**No delay on the restored lines (the user, 2026-12-22): "no delay on the restored lines, and why is explained".** The corrections were fitted on the network
without them (T12, T13 and the others missing on 5 January), so none has one. They run as timetabled, a small advantage over the other lines.
Wired: `corrections.corrected_feed` builds from `full_timetable.feed()`. A v9 preview built from it has the same stops, entrances and changes as the one
from IDFM's feed, and the engine reads 208 trips of T12 on the day for none.

**Not covered:** bus stops skipped for roadworks (133 bus lines had a message for that day, and the timetable may or may not count them), stations closed (line 8 at
République: the timetable still calls there, so nothing to restore), a line that runs less for another reason than works.

## 2026-12-22 — Missing lines generated like the Grand Paris Express (the user's rule)

IDFM's feed of 2026-12-21 had no trip from 4 to 17 January on 79 lines (T12, T13, 77 bus lines). IDFM's traffic messages of
2026-12-22 announce no interruption on any of them, and several announce works or moved stops on them in January: the
operators hadn't delivered their January timetables yet. The feed downloaded on 2026-12-22 (data/raw/gtfs_check_2026-12-22/)
brings back 40 of them (Marne-la-Vallée's buses among them), 39 are still missing, T12, T13, Grand Melun's and Roissy Ouest's
among them. Ticket #66 filled them from the feed of 2026-12-04 (their trips of Tuesday 2026-12-08). The user: "Just generate
the missing lines the same way GPE gets generated as a fallback. Each line gets a frequency tier and and rough schedule and a
script fills in the blanks if the row is missing."

The rule: one IDFM feed only. A line with no trip on the map's day gets generated trips, as the Grand Paris Express lines do
(scenarios.py): its stops and run times from its own trips in the same feed on its last ordinary weekday, a frequency tier
(its headway at the peak and off peak) and a rough schedule (first and last departures), from those same trips, written by a
script into a table with their source, never typed by hand. A line that has trips on the day keeps them. To measure: how many
lines and trips are generated, and how far the generated day is from the line's real ordinary weekday it comes from.

## 2026-12-22 — The map's day is the timetable's download day (the user's rule)

The user: "the readme should just grab the days schedule, or the closest weekday it it runs on a weekend and that should be
it", then "yes, the snapshot's download date picks the day". So the map's day is no longer the Tuesday with the most trips
(network.representative_weekday): it is the day IDFM's feed was downloaded, or the nearest weekday when that day falls on a
weekend. The published figures come from the data snapshot, so the snapshot's download date picks their day, and a clone of
the snapshot reproduces them. With `--latest`, a user gets the day they download. Whatever that day holds comes with it,
holidays and works included, apart from what the full timetable undoes (works, ticket #66) and the lines missing that day,
generated (the rule above). Nothing in the code keeps a fixed date: the works list, the generated lines and the delays
follow the day. Holidays matter little to the user (5 to 13% fewer trips at the morning peak on a holiday Tuesday,
measured on the feed of 2026-12-21): the publication will say what schedule variation costs.

## 2026-12-22 — Cut evenings found from the timetable, refilled from the fullest Saturday (the user's go)

On the map's new day, Tuesday 2026-12-22 (feed of that day), stops served by trains starting at 22:00 / 23:00: RER C 143 / 0
(Saturday 19 December 362 / 269), RER D 106 / 0 (244 / 252), RER B 479 / 363 (544 / 469). PRIM's messages list no works for
RER C that evening, so the works list alone left its cut on the map, and the next Saturday, 26 December, is a holiday one,
thinner than the 19th (the other session's finding). The rule put to the user and approved ("yes"): the works list is no
longer the only trigger. A train, metro or tram line whose stops served in one hour from 20:00 to 23:00 fall under 80% of
that line's on its fullest Saturday evening in the feed has a cut evening, and takes that Saturday's trains from the hour
Saturday never serves fewer stops on (full_timetable.takeover), with its replacement buses removed. Lines on the works
list take their fullest Saturday too. 80%: under it the cuts above (0%, 0%, 77%), over it the ordinary differences between
a weekday and a Saturday evening (RER A 97% at 22:00, RER E 86% at 23:00). Hours after midnight don't decide it: the metro
runs later on Saturday nights.

The threshold, corrected before any network was built on it (2026-12-22): at 80% the rule flagged nine metro lines and T1,
whose holiday weekday evenings run at 0.58 to 0.93 of a Saturday's, as every week, not works. Measured on the day's feed,
each line's worst hour from 20:00 to 23:00 against its fullest Saturday: the cut lines at 0.21 or less (RER C, D, R, K,
Transilien L, six TER), then two TER at 0.50, then the metro from 0.58. So the threshold is 50%. RER B (0.77) is only
partly cut: its evening works come from the works list. Refilled on 2026-12-22: RER B, C, D, R, Transilien L and six TER,
from 19 December (L from 26 December), K and J unchanged (no Saturday fuller from the hour they would take over).

Checked on 2026-12-23: the v9 matrices are computed on the filled timetable, not a stale one. RER C from 23:00 serves 269 stops on
the map's day for 0 in IDFM's feed, RER D 252 for 0, RER B 469 for 363, and the six matrices name the networks built from it. For the next
run: the scenario and step-free feeds carry the stamp of the full timetable they come from, and `idf-transit network` and `bundle` build a
feed again when it has changed (its rule, the works list, IDFM's feed). Before, they kept the old one without a word.

## 2026-12-23 — The model's bus delays against the recorded morning (the user's position)

The user (2026-12-23): "Plot the histogram of the time delta between schedule and actual departure from the captured feed, and
for the model's buses. These should match." Stated as the test was set up, in the same session. The test: the buses whose feed
gives scheduled times (871 lines), 7:15 to 10:45 on 22 December, at every stop. The recorded departure (the last prediction
before the bus passed) minus the scheduled one, against the model's (the timetable with its delays minus the published one, as
the timetable pages show them, horaires.py). Counts against: distributions of another centre or shape.

| | Median | Mean | 5% to 95% | Over 1 min early | Not running |
|---|---|---|---|---|---|
| Recorded | +0.9 min | +1.6 min | −1.4 to +5.4 min | 6.9% | 8.5% of stop passages cancelled |
| Model | 0 | +0.2 min | −7.5 to +8.2 min | 34% | 13.3% of departures retired |

They don't match. The stretch (stretch.rs) spreads each two-hour block from its middle, so half the trips leave earlier than
planned, and it is fitted on what a trip costs, not on the delays. On the disturbed draws a trip with a bus costs a rider who
keeps their lines 2.1 min on average, and the engine, which knows the timetable it searches, 0.8 min. On the stretched
timetable the engine loses 2.2 min (results/disturbed_network/2026-12-22.json). So applying the recorded delays to the buses
would give the engine a disturbed timetable it knows in advance: it would take the late bus knowing it is late and count 0.8
min where riders lose 2.1. The way to have both: delays drawn trip by trip from the recordings, so the shape matches by
construction, with a rider who plans on the published timetable and rides on the delayed one, as the timed rider does
(rider.rs). Not built.

The same morning line by line (per line id, 7:15 to 10:45, medians):
- the 250 lines whose feed gives predictions only: 10% of the buses not seen (an upper bound on cancellations: a bus the feed
  doesn't report looks the same), waits 22% longer than published. The model retires 32% of their trips and its waits are 43%
  longer: the excess doubled (as_run.RAISE)
- the 446 lines with scheduled times and enough stops: waits 3% longer than published. They all take the pooled bus factor:
  14% retired, waits 15% longer. 64% of them ran within 5% of their timetable and still lose 12.5% of their trips
- bus 45 Plaine Saint-Denis: 94% of its buses seen, waits +12%, the model 22% retired, +27%
- no two of the 250 measured lines share a name, but disturbed_network.headway_lines groups them by name, not by line id: the
  two bus 45 would be merged if both gave predictions only

The user: measuring every bus line on its own is a future refinement, with daily recordings.

## 2026-12-23 — Two timetables: one to plan on, one to ride (the user's rule)

The user (2026-12-23), after BD1: "I think the correct way then is to have two timetables: one the traveler plans on, and the
real one they travel on. To get from one to the other, apply the delay distribution."

The rule: the rider plans on the published timetable and rides on a real one, the published timetable with each trip delayed
(or cancelled) as the recorded mornings were. That replaces the stretch (stretch.rs, as_run.RAISE), which only matches the mean
cost of a trip and has half the buses leave early. Ticket #71.

What it is checked by, before any figure is published on it:
- R1, by construction: the real timetable's delays, by mode, have the recording's distribution (BD1's histogram, and the
  same for trains, metro and trams): median, 5% and 95% within 30 s, the share early by over 1 min within 2 points, the
  cancelled share within 1 point.
- R2: on the real timetable, the rider who plans on the published one loses what disturbed_network's rider who keeps their
  lines loses (2.1 min on average for a trip with a bus, 1.2 min for every trip, results/disturbed_network/2026-12-22.json),
  within 0.3 min. Counts against: a gap larger than that, which would mean the riders differ in more than the timetable.
- Against the stretch, reported as found (no prediction): the one-hour city and the access tabs, on the v9 results (e2b2379).

## 2026-12-23 — Connection timing between rail and bus (the user's positions)

Seen first: the hover's walk, wait and ride, leg by leg, on a few dozen journeys from near Saint-Lazare. The user: "it allows
me to see how much time is spent waiting, and how poor the connection timing between rail and bus services are." Then:
"My call is it costs more than 5 minutes compared to what a timed service would bring, and that buses are in general poorly
timed compared to rail."

Rail here: metro, RER and Transilien. Trams reported apart, as found. The journeys: representative trips
(scripts/trip_details.py, ends drawn by residents + jobs, current network, leaving 08:00 to 09:00), each the map's journey at
its median departure, its changes with their walk and wait. No access maps.

- CT1: a change from rail to a bus costs more than 5 min against a timed connection. A timed connection: the bus leaves 2 min
  after the walk from the train ends (the planner's change margin). For each trip with a change from rail to a bus, the
  excess is the wait at those changes less 2 min each. Right if the mean excess over those trips is over 5 min. Counts
  against: 5 min or less.
- CT2: changes onto a bus are worse timed than changes onto rail. For each change, the wait, and the wait over half the
  line's headway at that stop at that time (1: no better than turning up at random, under 1: timed). Right if, onto buses
  against onto rail, both the median wait and the median ratio are higher. Partly right if one of the two. Counts against:
  neither.

## 2026-12-24 — The RER E to Mantes-la-Jolie in the future networks (the user's position)

The map's timetable (IDFM's feed of 2026-12-22, which runs to 2027-01-20) has no RER E trip west of Nanterre-La-Folie: its
2,945 RER E trips all turn at Nanterre-La-Folie, Chelles, Tournan or Villiers. The stations from Poissy to Mantes-la-Jolie
are served by lines J and N. The user: "It's going to be extended in february".

What is published: the project's managers announced commercial service to Mantes-la-Jolie on 2027-02-28 (Salon des Maires
d'Île-de-France, 2026-06-02, as the city of Mantes-la-Jolie reports it). The city says four trains an hour at the opening,
rising to six at the peaks by the end of 2029 or early 2030. The Yvelines département (2026-07-09, reported by
Infosyvelines on 2026-11-18) says the 2027 service would be smaller. Not yet read: IDFM's or SNCF's own service plan, the
stations served between Nanterre-La-Folie and Poissy, the run times, and what happens to line J's Poissy branch.

The position: the extension opens before the first future network's date, so the 2027, 2029 and 2031 networks carry the
RER E from Nanterre-La-Folie to Mantes-la-Jolie. The 2026 network stays the published timetable of the map's day, without
it. Its trains are generated like the Grand Paris Express lines' (scenarios.py): stops, run times and a frequency per
period, each value from a published document with its source, never typed by hand. This adds a non-GPE line to the GPE
networks, where the rule kept other projects apart: to confirm with the user. Its effect is reported apart from the GPE's
(the 2027 network with and without it), so the GPE's own stays measurable.

How it will be tested: once IDFM publishes a feed with the extension's trains, set the generated timetable beside it, stop
by stop and hour by hour (run times, trains per hour, first and last trains). Proposed, for the user to confirm before any
test: the generated version is wrong if a run time is off by more than 2 minutes end to end, or a frequency by more than
one train an hour at the peak.

Added the same day. The user confirms it for the 2027 network ("let's also add RER E to 2027, because it's coming"), in the
same rebuild as the changes inside a station (IS1). IDFM's own release of 2026-12-10 gives three trains an hour at the
opening, not the city's four, and has the RER E replace line J's Mantes trains via Poissy: both go into the networks. The
sources and what is still missing are in ticket #73. The criteria above are unchanged.

Later the same day, the timetable as generated, stated before any test (`rer_e.py`, `corrections/rer_e_2027.csv`,
`results/rer_e_mantes.json`). The user saved IDFM's two line committees of June 2026, which give the stops and the trains
an hour. They give no run times. Taken: line J's own times today for the same stops, and 4 min between Nanterre-La-Folie and
Houilles. Mantes - La Défense: 49 min at the peaks, 56 min all stops. The project says 40 min. The user: "40 minutes is for
some stop pattrns, but not the trains making all the stops". IDFM's page says so too ("pour les semi-directs"). Even the
2027 peak trains do not reach it at line J's speeds: RE1's 2 min end to end is likely to fail here if IDFM's timetable is
that fast. The map's day being in the school holidays, 15 trains are added to reach three an hour, and line J's 18
Les Mureaux trains come from January.

The same evening, on the 2031 network. The user: "is RER E gonna get a ramp up? 3 tph is very low", then "yes, raise 2031 to
6 per hour at peak". IDFM's documents give six trains an hour at the peaks to Mantes and 22 in the tunnel with the 2030
timetable, and the project's site gives their route, Mantes - Rosa Parks. Assumed: three of the six make every stop, in
place of line J's Les Mureaux trains, and the rest of the day stays as in 2027. The 2029 network keeps 2027's service: the
new timetable should start in December 2029, on three conditions. RE1's test is about the first published timetable, so it
does not cover this.

Added 2026-12-25. The user: "no separate GPE only 2027 network please". The 2027 network without the RER E, planned above to
measure the two apart, is dropped before it was ever built. From the next rebuild, the gains of the 2027, 2029 and 2031
networks are those of the Grand Paris Express and the RER E together, and are to be presented so. The figures of the Grand
Paris Express alone are those recorded before (`baselines/gpe/`). RE1's test and criteria are unchanged.

## 2026-12-24 — Boarding with no wait (the user's position, from the trip detail panel)

The trip detail panel (ticket #75) shows, for each departure minute of the hour, the journey the engine finds. The user:
"it reveals something interesting about the model: the traveller picks whatever is fastest this very minute, but I see a
few cases where they'll hop on a bus with zero minute wait, which isn't too realistic. And this is transparent about the
modelling choice as well, plus it shows the places where several routes are a wash in terms of speed."

What the model does (R5's): each minute, the traveller knows the timetable and takes the fastest journey from that
minute, boarding any vehicle that leaves at least the boarding allowance (10 s, board_wait_sec) after they reach its stop.
A wait shown as 0 min is under 30 s.

Measured on 300 places from 5 origins (Châtelet, the north-east of Paris, Créteil, Saint-Denis, Versailles), 08:00, the
current network, every minute of the hour (Bundle.detail): a boarding with under a minute's wait is 30% of first-vehicle
bus boardings, 21% of buses after a change, 25% and 22% for rail, metro and tram. Median wait 138 s for a bus, 134 s for
rail. Under 30 s: 13% of bus boardings, 8% of rail ones.

The position: boarding a bus with almost no wait is unrealistic, a bus's time at a stop being less certain than a train's.
Not a model change: the rule stays as it is until the user sets one, through a position here. The trip detail is also kept
as what it shows, the modelling choice made visible, with the places where several journeys are within a minute of each
other.

How it could be tested: against the recorded stop waits (ticket #71's stop-wait measure, the morning of 2026-12-22): how
long a rider who reaches a bus stop 10 s before its scheduled departure actually waits, against the 10 s the model counts.
What counts against the position: recorded buses that leave on schedule or later at least as often as the model assumes.

## 2026-12-24 — Changes inside one station: the rule, unless going out and back in is quicker (the user's proposal)

Finding, from the trip detail set beside the station pages: inside a station the engine does not always use the change rule.
The network build keeps the longer of the feed's change time and R5's walk through the streets between the two stops
(engine.with_idfm_transfers, from when the feed held IDFM's declared times). On v9, 351 of the 1,770 rail changes between lines
inside a station are lengthened that way, in 67 stations, 108 of them by over a minute, at Châtelet 19 of 130, all towards the
RER. It contradicts "Changes inside one station keep the corridor rule" (2026-12-22).

The user: "the idea there was not to use the idmf change time because they are way too pessimistic. Why doesn't the rule work
there? Could we do something like, if the time of get off -> exit -> walk -> reenter -> get to the platform is shorter than the
rule, then we use this time instead?" So: a change inside a station takes the rule's time, or the way out and back in when that
is shorter, never the longer of the two.

- **IS1, to measure (no prediction):** on how many of those changes the way out and back in (the best exit, the walk on the
  model's streets, the best entrance, the boarding wait: street_changes.py, already used between stations) is shorter than
  the rule, and by how much. Against the proposal's second half: hardly any is shorter, and the rule alone would do. Then
  what the changes become against what the engine counts today. No network is rebuilt for this.

**Measured (2026-12-24, results/transfers/in_station_changes.json, times without the boarding wait):** out and back in is shorter
than the rule by over 5 s on 661 of the 1,770 changes, in 96 stations, by 29 s at the median of those, over a minute on 126, at
most 2:46. The median change: 2:32 as the engine counts it now, 2:24 by the rule alone, 2:05 with the proposal. 253 changes would
lose over a minute against today. At Châtelet, line 4 to RER B/D goes from about 4:05 to 2:30 by the rule alone (out and back in is
longer there), RER A to line 7 from 10:30 to 8:22 by the way out. Often the street part is almost nothing (Gare de Lyon D to 1: 10 m):
it is then up to the entrance hall and down again. Not checked against measured walks. Applying it is for the next network rebuild.

**Decisions (2026-12-24, ticket #80).** Asked about the way out, the Grand Paris Express's changes, the step-free networks and
the two platforms of one line, the user: "1 yes, 2 explain, 3 yes, 4 yes". Then on 2: "If the published times are shorter, use the
published time, because the derived time are on today's ped network and one can assume idfm knows the layouts better than I
do" (the published times are the Société du Grand Paris's of 2015, not IDFM's). So:
1. Inside a station, the way out and back in also counts half the arriving platform, as the change rule does.
2. A change at a Grand Paris Express platform takes its published time as it is, without the street floor and without out and
   back in. The few at a time of the project's own stay as they were.
3. Step-free networks take the rule only, never out and back in.
4. The street floor also goes between two platforms of one line inside a station, at the feed's time.

**Correction of the measure above.** It compared a way out without a half platform, from the point of the platform nearest the exit,
against a rule that has it. That is where most of its gain came from. With the half platform on both sides
(results/transfers/in_station_preview.json), out and back in is shorter on 99 of the 1,770 changes, not 758, and by over 5 s on 80,
not 661, in 16 stations, by 16 s at the median of the 99 and at most 50 s (T1 to T8 at Saint-Denis). The median change is 2:24,
the rule's, not 2:05. The proposal's second half does little, then. The first, the end of the street floor, does most of the work.
At Châtelet, RER A to line 7 goes to 10:20 (rule 10:30), not 8:22. Gare de Lyon D to 1 and Châtelet 4 to B/D take the rule.

**The preview against v9, before the changes between stations (no network built).** Only transfers.txt differs, and in it only
those 99 changes. With the preview's times
the engine's table would hold 933 shorter walks of 685,089, none longer, none outside a station: 806 by over 5 s, by 25 s at the
median of those and at most 10:39. 422 are between two lines, 384 between two platforms of one line. On the 2031 network, 176 of
the 180 changes at a Grand Paris Express platform have a published time: 75 get shorter, 71 by over 5 s, by 2:14 at the median
of those and at most 7:32 (Bécon-les-Bruyères, line 15 to L). The 4 others are lines 16 and 17 on one platform at La Courneuve and
Le Bourget, 0:20 by the project's assumption, 1:11 and 0:57 longer with the floor, left so. The table's cell for Orly, 14 to
18, gives two times, 15 s across the platform and 1 min 30 by the mezzanine. It was read as 15 min and not used. It is now read as
the 1 min 30 the scenario already had.

**Between two stations** (results/transfers/street_changes_half_platform.json). Those changes went out and back in without a half
platform too. Measured first, then put to the user with Pont Cardinet, L to 14 (corrections/surface_transfers.csv), and the
paragraph for the site's methodology. The user, 2026-12-24: "1 yes, 2, it's OK for now but keep it internal, not for the website,
3, yes". So they count half the arriving platform, under the same cap (IDFM's declared time less its margin), nothing at a bus stop.
2,998 of 98,761 get longer, 2,766 by over 5 s, by 24 s at the median of the 2,998 and at most 2:18 (Stade de France D to
Saint-Denis - Pleyel 14). The cap holds 1,784 of them. 429 are between two stations of the pages, by 40 s at the median.
Pont Cardinet's four changes go from 5:25 to 6:19 (from the 14) and 6:56 (from the L), the boarding wait included.

**The preview with both.** 3,101 changes of transfers.txt move: the 99 inside a station as above, Pont Cardinet's 4, the 2,998
between stations, nothing else. In the engine's table, 929 walks inside a station get shorter and Pont Cardinet's 4 longer, 2,919
between stations longer (the street floor already hid the rest). On the step-free network the changes are the same pairs as today,
none new: 950 of 60,401 between stations get longer, none shorter, by 22 s at the median and at most 2:18.

**Châtelet, RER A to B/D** in 2:57 and back in 3:16: half the arriving platform (A 112 m, 1:59. B/D 130 m, 2:18), the 24 m between
the two platforms (34 m walked in zigzag, 0:26) and the least vertical part (8 m, 0:32). The 19 s between the two ways are the
two platform lengths, 224 m and 260 m.

## 2026-12-24 — What the checks against R5 catch, and fewer, harder ones (ticket #83)

**Question** (the user): "what about the parity check with stock R5? Task an agent to review the parity tests and design ones
that are the most difficult/informative and exercise all codepaths, in the least trys possible (I intend to use the base mac
mini in a cupboard as full time testing machine at some point, but for now let's accept we have limited compute to throw at
it)." The user stated no prediction.

**How it is measured.** A check is worth the errors it catches. Small deliberate faults (a `<` for a `<=`, a second more, a
round too few) go into a scratch copy of the engine, one at a time, never into the engine. A fault is caught when a check fails.
A fault nothing catches is read by hand: it changes no minute, or it is a gap. Against them: today's checks, and a set of small
networks made to be hard, that stock R5 7.5.1 has answered once.

**Expected, before any measurement (all Claude's):**

- **PT1, today's checks.** Those that need no Java (`cargo test`, the stored rows, the build tests, `engine_regression.py`)
  catch 70 to 85% of the faults in the code that decides a minute. Against it: outside.
- **PT2, the small networks.** Ten or fewer catch at least 90% of the same faults, and miss under 5% of those today's checks
  catch. Against it: either figure missed.
- **PT3, differences with R5.** The engine differs from stock R5 somewhere on the small networks, on an input Île-de-France
  doesn't have. One is suspected from reading: a stop too far from any street takes the walking time of the network's last
  vertex. Against it: no difference.
- **PT4, the cost.** The Java-free part under 60 s on one core and under 1 GB. R5's part, once, under 3 minutes in a 2 GB heap.
  Against it: more.
- **PT5, the backward pass (ticket #82).** R5's own minutes on every pair once the pairs in doubt are searched again, and none
  wrong among those it is sure of. Against it: one pair.

**Made precise on 2026-12-25,** after the small networks' first misses were read, before any fault was tried on today's checks:

- "The code that decides a minute" leaves out the functions stock R5 doesn't have (the timed rider, entrances, master networks...) and
  those that only mark streets for cycling. `scripts/parity_faults.py` lists both (`OURS`, `CYCLING`).
- Today's checks take too long for every fault: they are tried on 240 of them, drawn at random, the small networks on the same 240
  for the comparison and on all of them besides.
- The shares are given twice: of all the faults drawn, and of those left once the ones that can't change a minute are read out
  by hand (a guard against arrays that never come, a shortcut that only saves time, a value written twice).

**Outcome (2026-12-25).** The fault runs were paused before their end (the user, for the load on the machine). The figures and what is
missing are in ticket #83 and `results/parity/`. The readings by hand are Claude's.

- **PT1: not decided.** On the 240 faults drawn, today's checks without Java catch at least 152 (63%), and at least 133 of the 164 that can
  change a minute (81%). The build's replay stopped at a quarter: the 33 faults only it could still add decide between inside and outside.
- **PT2: wrong.** Four networks catch 145 of the 240 (60%) and 145 of the 164 (88%, 83 to 92), under 90% both ways. Of the faults today's
  checks catch, they miss 24 of 152 (16%), or 5 of 133 (4%) among those that can change a minute. Nine networks are kept. The five
  others aren't tried on the 240, and can't reach 90% of them: 76 of the 95 missed change no minute or aren't R5's. The small
  networks don't replace `cargo test`: together they catch 91% of the 164.
- **PT3: right.** Two differences, both fixed the same day by the user's decision: a stop too far from any street (the one suspected), and
  an edge of length zero, that no one suspected.
- **PT4: right.** 10 s for the nine networks, the browser's engine included, 9 s of processor time, 0.3 GB. R5's part: 12 s for seven
  networks, 0.72 GB.
- **PT5: wrong on the engine it was stated for, right since the fixes.** The pass had the search's own fault on a stop without a street,
  one pair on a network of three stops. Since: 446,682 pairs on 30 networks, all R5's minutes, none wrong among those it was sure of.

## 2026-12-24 — A full matrix in under ten minutes, network build included: expected gains, preregistered (ticket #82)

The user asks for a full matrix in under 10 minutes on this machine, network build included, from a count of the
operations strictly necessary against those computed. Read before writing this, from yesterday's logs
(`outputs/logs/v9-access-maps-nodelays-matrices.log`): 18 to 20 minutes a matrix without its build (rows 8.3 ms an
origin, 77.5k more origins for the reach curves only, 17 s of packing). Measured before writing this, on 512 random
origins: 8.6 ms an origin, and in the GPU search the merge pass takes 78 ms a batch whatever the batch holds. On 253
origins, a limit of 16 rides instead of 8 changes 4 minutes in 20 million.

What follows is not measured yet. All of it is Claude's:

- **MT1, waste in the present search.** Under 5% of the (stop, round, minute) checks of the merge and transfer passes
  find something to do, and under 25% of the pattern scans improve a stop. Against it: more than that.
- **MT2, the egress table.** Under 30% of the entries read give a cell its best time at one departure minute or more.
  Against it: more.
- **MT3, one pass for all origins.** The search is the same for every origin once they board. A backward pass over
  the timetable (the profile form of the connection scan, one label per boarding and destination: the earliest arrival,
  in whole minutes) replaces 157k searches. It gives the present engine's minutes on all pairs but those whose best
  journey needs more than 8 rides, and those through the 3 patterns whose trips overtake between 08:00 and 11:00.
  Expected: under 1 pair in 100,000 differs, and each one is known from its count of rides. Against it: a difference
  with another cause, or more than that.
- **MT4, its time.** On four CPU cores, no GPU, the 157k origins with their reach curves take under 4 minutes,
  extrapolated from a sample of destination blocks. Against it: more than 4 minutes.
- **MT5, the budget.** With MT4 and the build as it is today (about 2 minutes with the corrected feed), a full matrix
  and its build take under 10 minutes. Against it: more.

**Outcome, the same day** (`scripts/matrix_ops.py`, `results/matrix_ops/`, ticket #82):

- **MT1: right.** 1.3% of the merge and transfer checks find something to do (dense origins 3.9%, rural 0.1%). 19% of the
  pattern scans improve a stop (17% and 16%).
- **MT2: right, by far.** 3.3% of the entries of reached stops win a minute (dense 4.5%, rural 2.1%).
- **MT3: partly right.** The two causes are the ones expected, and there is no third: 0 pairs differ on 1.3 billion once
  the pairs in doubt are computed again. But the ride count was not enough to know them. The first version missed
  733 pairs of 327 million, all through the overtaking buses. Each label now carries that too. And near the centre 1.09
  pair in 100,000 differs before the second computation, just over the limit stated (0.44 on random blocks). The pass is
  then early, never late: by 1 to 6 minutes, or it reaches a cell the engine does not.
- **MT4: right.** The pass takes 96 to 106 s on four cores, and about 3 minutes with the walks and the origins computed
  again (about 55 s, inferred). Those run on the GPU in the test. On the CPU alone they would take about 60 s (inferred).
- **MT5: right on paper.** About 6 minutes for `gpe2031` from the raw files: a sum of stages measured apart, some scaled
  from samples. It has not been run end to end. The build is 2 min 58 s, not 2 minutes.

## 2026-12-24 — The backward pass in the engine, lossless then lossy (ticket #82)

**Decision.** Shown the figures above, the user, 2026-12-24: "Task an agent to do the engine optmization, lossless then
lossy". The goal is unchanged: "build a full matrix in under 10 minutes, network nuld included, on this machine". So the
exact path first (branch `matrix-backward-pass`), then the ones that change minutes, each an option, off by default
(branch `matrix-lossy`). Which of those to adopt is the user's to decide.

**Expected, before the production path exists (all Claude's):**

- **BP1, the time.** `gpe2031` from the raw files to the packed matrix with its reach curves, one run, four threads: 6 to
  7 minutes. Against it: more than 10.
- **BP2, exactness.** 0 pairs differ from the present engine on every pair of a full matrix, and 0 values on every reach
  curve. On the stored network against the stored matrix, and on the network built again with ticket #80 against the
  present engine on that same network. Against it: one difference.
- **BP3, the origins computed again.** 4,000 to 9,000 of the 157,239 on the published timetable. Against it: outside.
- **BP4, memory.** Peak under 8 GB. Against it: more.
- **BP5, the delays.** Longer rides make more buses overtake: over three times as many origins set aside as without, and
  still 0 differences on a sample. Against it: fewer, or a difference.
- **BP6, the other cases.** Step-free and another hour are covered as they are, 0 differences on samples. Against it: a
  difference, or a fallback.
- **BP7, fewer useless minimums.** Blocks of destinations close to each other (Z-order), with a minimum skipped when the
  boarding's best is no better than the origin's worst: 30% less core time. Adopted if it saves 20 s or more on a full
  matrix.
- **BP8, kept walks.** Keeping the cells-to-stops walks between scenarios saves under 13 s. Adopted if it saves 10 s or
  more.

**Outcome, the same day** (`scripts/matrix_ops.py`, `results/matrix_ops/`, ticket #82):

- **BP1: right on the target, a little better than expected.** 356 s (5 min 56 s) for `gpe2031`, one run: 166 s for the
  network, 190 s for the matrix and its curves. The matrix alone, a second time: 186 s. The present engine takes 1,167 s
  for that matrix.
- **BP2: right.** On the stored network against the stored matrix: 6,355,597,284 pairs, 0 differ. On the network built
  again with ticket #80 against the present engine on that network: 6,355,597,284 pairs, 0 differ. The four curve files:
  0 values of 37,737,360 differ, both times.
- **BP3: right.** 6,228 origins on the stored network, 6,254 on the one built again (4.0%).
- **BP4: right.** 5.5 GB at most.
- **BP5: right.** On 1,500 origins: 392 set aside with delays against 55 without, 7 times as many, and 0 differences
  outside the pairs listed.
- **BP6: right.** Step-free, 01:00 and 18:30: covered, 0 differences outside the pairs listed, no fallback. But at 18:30
  444 origins of 1,500 are set aside, and before the second computation the pass is up to 16 minutes early.
- **BP7: partly right.** The Z-order alone takes 35% of the core time away and saves 35 s: adopted. Skipping minimums by
  their bounds saves nothing: testing the bounds costs more than the minimums
  (0.290 s a block against 0.278 for whole vectors, 1.04 for parts of vectors).
- **BP8: under the bar, not adopted.** The walks from the stops take 7 s of the 13. Keeping them saves at most that, and
  nothing on a first build.

## 2026-12-25 — Less work in the full matrix, the same bytes (ticket #82)

The user, 2026-12-25: "OK, this is a getting a bit crazy. How far is it from the theoretical floor?", then "Once the
optimzation agent has finished, spawn another optimization agent with the current codebase and these findings". The method
is the user's: count the operations strictly necessary against those computed, then remove the difference. Counted before
writing this, on `gpe2031` at 08:00 (ticket #82 has the table). Of 6,254 origins searched again, 1,074 have a pair that
changes. 2.3% of the vector minimums of the origins' part lower a point in reach. A step-free feed parses 60 million rows
for 15 million.

**Expected, before any timing of the new code (all Claude's).** Adopted if the minutes, curves and network files stay the
same, byte for byte, and the gain over eight networks is worth the code:

- **LW1, two bounds.** Each boarding gets a label never later than the search and one never earlier, in place of one label
  and a mark. At most 4,500 origins stay in doubt at 08:00 on `gpe2031`, to at most 2,500 destinations. Against it: more,
  or one pair that differs outside the list.
- **LW2, the origins' part.** One-byte labels and a median over the arrivals that change: 215 core seconds become 80 to
  110. Against it: more than 130.
- **LW3, the search again.** 62 s become 25 to 35. Against it: more than 40.
- **LW4, rows, curves and packing.** Off Python's lock: 41 s become 12 to 20. Against it: more than 25.
- **LW5, the step-free feed.** Read once: 47 s become under 25. Against it: more than 30.
- **LW6, the total.** The matrix on a built network: 186 s become 100 to 125, one network. Eight networks from the raw
  files: 8 to 12 minutes less than today. Against it: more than 140 s, or less than 6 minutes.

**Outcomes** (2026-12-25, ticket #82 has the tables, most times taken beside other jobs):

- **LW1: right.** 4,163 origins in doubt, to 2,351 destinations, and no pair differs outside the list.
- **LW2: right, at the top of the range.** 110 core seconds in place of 215.
- **LW3: missed, without counting against it.** 38 s for 25 to 35 expected. The expectation was written with 256 random origins. The run
  now checks 1,000, asked for afterwards, about 8 s more.
- **LW4: wrong about the cause.** 38 s without Python's lock, over the 25. The time went in reading the pass's file back in pieces of
  16 KB (92 of 152 thread seconds). In pieces of 256 KB: 16 s in place of 32 on `gpe2031-stepfree`. On `gpe2031`, 80 thread
  seconds in place of 152, not timed with four threads.
- **LW5: right.** 11.2 s, master's code taking 48.6 in the same turn.
- **LW6: open.** 140 s for the matrix of `gpe2031`, at the bar, before the reads of 256 KB. The last code was only run on
  two threads (196 s), and the eight networks were not run.

## 2026-12-25 — Two differences with stock R5, fixed (the user's decision, ticket #83)

Found on small made-up networks, R5 v7.5.1's answers beside ours. The user, 2026-12-25: "write the two R5 fixes". In both the
engine now does what R5 does, on the server, in Python and in the browser. R5's answers are stored in `tests/data/parity`.

- **A stop too far from any street** (over 1,600 m) was given the walking time of the network's last vertex. It is no longer
  walked to. The site's files stay as they are: the browser's engine now reads their list of these stops.
- **A street edge of no length** now counts for 1 mm in the walks from the stops too, as in the walks from a point. Some changes
  and stop-to-cell walks get 1 or 2 mm longer once a network is built again.
- **After each network build**, `bundle.check_stops_without_street` refuses a network where a walk leads to such a stop. The
  engine before this fix fails it on the stored step-free networks, where that stop has no service, so no minute was wrong.

## 2026-12-25 — Is the 30-minute walking cap still necessary? Expectations before measuring (ticket #85)

The user asks whether the cap is "necessary anymore". They state no position. Everything below is Claude's, written before
any measurement on today's engine. Only the code has been read.

**What the code says, which the tests below check:**

- The cap binds on a click's walk to the first stop, on walking all the way, and on 36 changes IDFM declares over 30 min.
  It is also the limit of a station's exit and walk together, on the way out of the last stop.
- In a matrix the first walk is not a search from the point: it is the origin cell's row of the stop table, which R5's 2 km
  stop first. So there the cap should bind on walking all the way and the declared changes only.
- "No cap" is 120 minutes, the limit of a whole trip. R5's 2 km and 1 km stay unless said otherwise.

**Sample.** 400 clicks at the centres of cells drawn by population (seed 85), `current`, 08:00, every cell a destination. Then
150 to 200 each at the region's edges, where few buses run, step-free, at 22:30 and at 01:00, and on `gpe2031`. Intervals by
resampling the origins.

**Expected:**

- **WK1, how much.** Without a cap, under 1% of residents get another minute from the average click, and residents within 60
  min rise by under 0.1%. Against it: over 2%, or over 0.5%.
- **WK2, which walk.** Over 90% of those changes come from the walk to the first stop. Against it: under 70%.
- **WK3, where.** At the edges, with few buses, step-free and at 22:30, the share changed is at least 3 times WK1's. At 01:00
  at least 10 times. Against it: under twice, for two or more of the five.
- **WK4, 60 minutes is nearly no cap.** A 60-minute cap makes over 90% of the changes no cap makes. Against it: under 75%.
- **WK5, a click.** At Châtelet, on one core with the propagation on 8: 15 to 30 ms more at 60 min, 50 to 100 more without a
  cap, nearly all of it in the walk. Against it: outside.
- **WK6, the matrices.** Under 0.05% of the pairs change, the pass takes the same time within 5%, and only the walks between
  cells take longer. Against it: over 0.2% of pairs, or 10% of the time.
- **WK7, the site.** Its files change by under 1%. The streets a click must fetch and hold are multiplied by about 3 at 60 min
  and by 8 or more without a cap. Against it: under 1.5 times at 60 min.
- **WK8, are they journeys someone would make?** Over half of the changes, by residents, save under 5 min against the
  journey with the cap. Against it: over half save 10 min or more.
- **WK9, R5's own 2 km after the last stop.** Taking it to 2.4 km, so that every walk has the same 30 min, changes more
  residents' minutes than removing the cap. Against it: fewer.
- **WK10, the page's fill.** On the cells the cap leaves unreached and no cap reaches within 120 min, the page's estimate is
  within 5 min of the engine's for over half. Against it: under a third.

**What decides.** Fixed now, not to be changed afterwards:

- **"Not necessary anymore"** needs all three. The cost: under 20 ms more on the click at Châtelet, the matrices within 5%, the
  streets a click needs in the browser under twice. The published figures: residents within 60 min within 0.1% on average, and
  within 1% for 95% of the origins. The journeys: at least half of the changes, by residents, save 10 min or more.
- **"Still necessary"**: the cost is over twice one of those bars, or the figures move by over 0.5% on average through journeys
  that mostly save under 5 min.
- **In between**, the answer is another value or a separate limit, on the balance of the three, and the text says so.

### Outcomes (2026-12-25)

Measured with `scripts/walking_cap.py`, figures in `results/walking_cap/`. The expectations above are as they were written. The
answers and the recommendation are in ticket #85.

- **WK1: right.** 0.57% of residents get another minute (95% interval 0.22 to 1.02), and residents within 60 min rise by 0.025%.
- **WK2: right.** The walk to the first stop alone makes 0.547 of the 0.568%, so 96%. Walking all the way makes 60% of what enters
  the hour at a cap of 60.
- **WK3: partly.** Few buses 6.8 times, 22:30 3.5 times, 01:00 10.9 times. Step-free 2.6 times and the edges 1.7 times, short of 3.
- **WK4: right.** 60 min makes 97% of the changes no cap makes. 45 min already makes 94%.
- **WK5: partly.** At 60 min +18 ms with the propagation on 4 threads (not 8 as written), +20 on one core. Without a cap +48 and
  +49, just under the range. Only about half of it is in the walk, the rest is the search leaving from more stops.
- **WK6: wrong.** 0.35% of the pairs change without a cap, 0.11% at 60. The pass itself takes the same time within 1.3%, and the walks
  between cells go from 16 s to 34 at 60 and 123 without a cap. At 120 min the pass refuses the matrix, which was not foreseen.
- **WK7: partly.** The site's stop table gains 1.5% of entries, about 0.1 MB (from the entries, no site was exported). The streets
  a click fetches are 2.0 times at 60 and 6.6 without a cap, less than the 3 and 8 expected.
- **WK8: right.** 78% of the changes, by residents, save under 5 min. 3% save 10 or more, 14% are newly reached.
- **WK9: right, narrowly.** With the last walk at 2.4 km, 0.606% of residents get another minute, against 0.568% without a cap. The
  second figure's interval holds the first. Raising the changes between stops too gives 1.2%, approximately: 75 of the 685,089
  stored changes came out longer in that rebuild, unexplained.
- **WK10: wrong.** The page is within 5 min for 3% of those residents (1% with few buses, 9% at 01:00). It mostly leaves the cell
  empty or gives a later time.

**Two readings of the code were off.** The cap also binds, a little, on the last walk: 1.8% of the stop table's entries are at 30
min or more. And 24 declared changes are at 30 min or more, not 36.

**What decides, applied.** "Not necessary anymore" fails on all three for no cap: +48 ms and 6.6 times the streets, 9% more residents
within the hour for one origin in twenty (1% allowed), 3% of changes saving 10 min or more (half needed). The cost is over twice its
bars, so the cap is **still necessary**. A cap of 60 is at the bar on the click (+18 ms) and the streets (2.0 times), over it on the
matrices (about 9%), and fails on the origins and the journeys. Not measured: the 2 GB tablet, a whole matrix.

## 2026-12-25 — Walking all the way has no 30-minute cap (the user's decision, before its code, ticket #88)

After the evaluation above, the user: "Keepo 3à but remove it for trips that are 100% walking. And the logic can be simple
there: if the fastest transit trip is slower that the walking speed in a straight line, check walking."

- **The rule.** Every walk to, from and between stops keeps its 30 minutes. A trip made entirely on foot is limited only by the
  120 minutes of any trip. The map's time is the faster of the two.
- **The shortcut.** A walk is never faster than the straight line at walking speed. So only the cells whose time by transit is
  longer than that need their walk computed. It saves work and must not change a minute.
- **Minutes move**, on purpose: cells within 30 to 120 minutes on foot that transit serves more slowly, or not at all. They can
  only get shorter. The evaluation's samples give the size (`results/walking_cap/`).

How it is tested: the minutes with the shortcut equal those of a walk searched to 120 minutes for every cell, on every cell of
the sampled origins. On the small networks with stock R5's answers, they equal the faster of two R5 runs, one with transit and
30 minutes, one on foot and 120. One cell that differs counts against the shortcut. A cell that gets slower counts against the
rule's code.

**What "120 minutes" means** (2026-12-25, Claude's precision, written before the comparison, agreed with the coordinating
session). A trip on foot counts under 7,200 seconds, as a trip by transit does. R5 limited to 120 minutes on foot gives some
longer walks, up to 154 minutes on the two small networks: its limit stops the search at street corners, and the last stretch
to the point comes after. R5's walks of 120 minutes or more count as not reached in the comparison. It sets aside at most
248 of the 16,200 pairs asked of R5 on foot. This doesn't change what counts against the rule.

## 2026-12-25 — Four depths on line 11 (the maintainer)

The maintainer: "adding a few depths on line 11: Mairie des lilas 17 metres Serge gainsbourg 20 metres porte des lilas 22
metres télégraphe 24 metres". Taken as the platform's depth below the street, in `results/depth/estimates.csv`.
Where they come from, the maintainer: "simple google searches, not super firm numbers but it's in the right ballpark I think".
Approximate, no document kept. A sourced value replaces them if one is found (ticket #76 lists where to look).

| Station | Before (2 flights x 3.5 m) | Now | Access each way, at 4 s a metre |
|---|---|---|---|
| Mairie des Lilas | 7 m | 17 m | +40 s |
| Serge Gainsbourg | 7 m | 20 m | +52 s |
| Porte des Lilas | 7 m | 22 m | +60 s |
| Télégraphe | 7 m | 24 m | +68 s |

Line 3bis at Porte des Lilas already had 22 m (Wikipedia, 19 to 25 m): both lines are now at the same depth there. These
values count from the next build of the networks (corrected feed v10, with ticket #80).

## 2026-12-25 — A faster one-hour city, the same city: count and expected gains, preregistered (ticket #87)

The user, 2026-12-25: "And set an agent to optimize the city search, it's becoming a large part of the computation". The
city must not change. The method is the one of the matrices: count what is strictly needed against what is computed.

**Counted on the present script** (`current`, one run at 90 min, 309 s, and one at 45 min, 48 s, on a machine in use):

| Stage, 90 min | s | Needed | Computed | Needed / computed |
|---|---|---|---|---|
| Empty neighbours | 204 | 2 x 1,515 cells x 12,396 members: 38 million pairs | 13,911 searches, each to 304,239 cells: 4.2 billion pairs | 0.9% |
| Matrix rows read again, conflicts built | 55 | Each candidate's row once (about 45,000), the conflicts once | The rows three times per seed, 18 times in all, the conflicts six times | about 6% |
| Peeling, 12 starts | 26 | One look at the cells still in conflict per cell dropped | The same, over every candidate, in ten numpy passes | not counted |
| Local search, 12 starts | 12 | | | not counted |
| Near misses | 4 | | | |
| Opening, bundle, writing | 8 | Once per network | Once per budget | 25% |

**Expected before any new figure is measured (all Claude's):**

- **FC1, the empty neighbours.** By the backward pass, both ways, only between the two groups: 10 s or less at 90 min, 5 s or
  less at 45. Against it: more.
- **FC2, the search.** Rows read once, conflicts built once as bits, the peeling's loop in Rust: a third of its time or
  less at 90 min (first start to last, seeds' conflicts included). Against it: more.
- **FC3, a network.** The four budgets of `current` in under 2 minutes, for 595 s in the logs of 2026-12-23. Against it: more.
- **FC4, the same city.** `cells.csv` byte for byte and the same figures in `summary.json`, times and rows computed aside, on
  `current`, `gpe2031` and a step-free network, at the four budgets. Against it: one byte.
- **FC5, memory.** No more than the present script at 90 min (5.7 GB resident, 12.3 GB with the GPU's). Against it: more.
- **FC6, pairs in doubt.** Under 2% of the members and empty cells have to be searched again. Against it: more.

**Outcomes** (2026-12-25, four threads, other light work on the machine, one run each):

| Network, the four budgets | Present script (logs of 2026-12-23) | Now | Of which empty neighbours |
|---|---|---|---|
| `current` | 595 s | 63 s | 20 s |
| `gpe2031` | 668 s | 65 s | 22 s |
| `current-stepfree` | 450 s | 49 s | 16 s |

- **FC1: wrong.** Alone, 19 s at 90 min and 9 s at 45. The two passes themselves take about 6 s at 90. The rest is the walks from
  the cells' centres, opening the bundle and the pairs in doubt. Computed once for the four budgets, they take 16 to 22 s a
  network, for 333 to 470.
- **FC2: right.** At 90 min on `current`, 16 s for about 94: the conflicts, the peeling and the local search.
- **FC3: right.** 63 s.
- **FC4: right on what was compared.** Six cities against the present script run again today on the same matrices (`current` at 45
  and 90 min, `gpe2031` and `current-stepfree` at 45 and 60): `cells.csv` byte for byte, the summary's figures, the twelve starts
  and their numbers of iterations. The six others (`current` at 60 and 75, the two others at 75 and 90) against the files of
  2026-12-23, not made again today: the same too. The five other networks were not run.
- **FC5: right.** At 90 min on `current`, 3.6 GB resident for 5.7, 5.0 GB with the GPU's for 12.4. The four budgets in one process
  take no more: 3.3 and 4.9 GB.
- **FC6: right on two networks, wrong on the third.** 0.9% on `current` (128 of 13,911), 0.7% on `gpe2031` (111 of 15,310), 2.7% on `current-stepfree`
  (331 of 12,118).
- **Seen on the way.** The present script adds up the residents in conflict in single precision, exact up to 8,388,608. At 90 min
  a cell can be in conflict with 10.4 million. The new sums are exact. No city compared changed.

## 2026-12-25 — Faster clicks on the tablet, the same minutes: expected gains, preregistered (ticket #84)

The maintainer wants the time from click to map and the memory right on the 2 GB tablet before the site is published. From
the logs of today's torture runs, on the site as it is on master: the first click takes 5.1 s, of which 1.6 in the search and
2.1 in the propagation. The third and the fourth take 0.65 and 0.8. The engine's memory reaches 232 and 258 MB, for 197 and
204 on 24 December. The trip detail opens in 5 to 6 s.

**Expected, written before the new code was run or timed (all Claude's).** No minute changes. A gain within the spread of
alternated runs counts as none:

- **TC1, the first click.** It is slow because the browser runs the engine's quick, unoptimised code: it optimises a function once
  it has run enough, but a click's loops were one call each, which stays on the code it started with. Cut into functions called
  many times, and with the compiled code kept by the browser from one visit to the next, the first click's search and
  propagation take under 1.5 times the later ones'. Against it: more.
- **TC2, the propagation.** From stop times on 16 bits, entries that can't lower a time left out, and the median found bit by bit
  instead of by a selection: 0.8 s becomes 0.25 or less. Against it: over 0.4.
- **TC3, the search.** A stop's times written from one change to the next instead of one value a minute, and a pattern's first trip
  found by halving: 0.65 s becomes 0.45 or less. Against it: over 0.55.
- **TC4, the trip detail.** Its 60 searches in the same arrays, each cut at the time the map already gives: 5 s becomes 1.5 or less.
  And the engine grows by 15 MB or less instead of 40. Against it: over 2.5 s.
- **TC5, memory.** A click's times take 6.9 MB instead of 12.9. Switching a mode off no longer decodes the timetable again: the
  engine stays under 215 MB in both torture runs. Against it: more.

**Outcome (2026-12-26), on the tablet over USB.** Today's export against the one from before the speed work: six clicks, three runs of each,
alternated (within 0.1 s of each other), the trip detail once each, then both torture runs with today's.

| | Before | Now |
|---|---|---|
| Click to map, first (Châtelet) | 5.1 s | 2.5 s |
| Click to map, the five other places | 1.9 to 2.9 s | 1.3 to 2.1 s |
| Trip detail's list, eight places, median | 4.8 s | 1.9 s (1.1 to 3.9) |
| Engine's memory at most, torture runs | 232 and 258 MB | 188 and 210 MB |

- **TC1: right.** The first click's search and propagation take 1.25 s, for 3.6 before: 1.4 times the third and fourth clicks' (2.4 before).
- **TC2: partly right.** 0.28 to 0.32 s by place, for 0.80 to 0.89 (2.06 on the first click). Between the two marks. Reading a point's stops from
  the nearest was twice as slow, and leaving out entries that can't lower a time halved the reads without gaining any time: both dropped.
- **TC3: wrong.** 0.62 s on the third and fourth clicks, for 0.65 to 0.69: over the mark against it. Halving to find a trip is one of the two
  ideas named above: the native search got 3% slower with it and is 1 to 3% faster without. R5's scan stays. What gains is not riding
  again a trip already ridden in the same round, which wasn't foreseen, and most of it is on the first click (0.92 s for 1.56).
- **TC4: partly right on the time, wrong on the memory.** 1.9 s, between the two marks. The engine still grows by 32 MB when the detail opens, for 15 expected. The
  growth is not the journeys but the drawing of the walks, three arrays over every street corner, freed at once.
- **TC5: right.** 188 MB in the first torture run, 210 in the timed one: under 215. The cause named above was a small part of it.
  The large one was the walks all the way (ticket #88), which load streets up to 9 km around: those now come without what only a click there needs.

Both torture runs went to their end (96 actions in 8 minutes, 116 in 11): no page lost, no error, 33 ms a frame at the median to the last motion. The device had 115 MB
free at the lowest. A first try of the 96 stopped after 29, when the USB link dropped (adb's log, 10:22:13). The page was still running, and
the run was done again.

## 2026-12-26: The map's day is Tuesday 5 January 2027, from IDFM's file of 26 December (the user's decision)

The user, on the losses around Houilles: "seem a bit unrealistic". Then "are the early january timetable available yet?", "check it,
build a network using this new timetable and check access from a few damaged tiles in the current version", and "build the networks,
the matrices, the website and deploy". A version on Wednesday 23 December was built the same day (branch `dec-23`) and not used: it had the
same holiday timetables and the same strike.

**Why the 5th.** IDFM's file downloaded on 2026-12-26 covers 24 December to 22 January. Until Sunday 3 January lines run their holiday
timetables: 127,900 to 129,300 trips a weekday, for 144,117 on the 5th. On 22 December line J had 442 trains for 506, and a strike cut
the RER A's trains short (7 towards Paris at Houilles from 8:00 to 9:00, for 10). From the 11th, late trains of lines N, U and J are cut
short. `corrections/map_day.csv` holds the day and its reason. Every other file keeps its download day.

**Measured before building.** Against Tuesday 8 December (IDFM's file of the 4th): no train, metro or tram station missing. From 5:00 to
20:00, no such line serves over 7% fewer stops than the middle of the 8th and the 15th, except a TER (C01745, 21% fewer). Buses: 1,939
lines for 1,945, 2.64 million stop times on both days, 33,253 stops served for 33,269. Six evening and on-demand lines around Meulan, Les
Mureaux and Poissy have no trip in the file after Monday 4 January, and three on-demand lines (4591, 4592, 4595) keep one stop time in
40 or so. The user: "six lines is negligible". On two trial networks, the online map's 271 tiles that lose over 5% of the jobs within 45 min
in 2027 go from -15.1% to +6.1% on average (ticket #73).

**Checks, set before building (Claude's):**
- JA1: the new matrices give those 271 tiles the trial's jobs, exactly.
- JA2: over the region, under 5,000 residents lose over 10% of the jobs within 45 min in 2027, for 30,636 on 22 December.
- JA3: at 8:00, from 300 origins drawn at random, more pairs get faster than slower from 22 December to 5 January.
- JA4: the one-hour city of today's network holds at least the 3.086 million residents of 22 December.

**Outcome (2026-12-26):** all four hold. JA1: the same jobs for 2027. Today's trial network was replaced by the build before it could be
compared, its timetable is the same file for file. JA2: 2,793 residents. JA3: 43% of the pairs faster, 19% slower, 0.9 min less on average.
JA4: 3.127 million residents.

**Not foreseen: the losses move to Les Mureaux, Verneuil and Vernouillet.** Within 60 min, residents of the region losing over 10% of the
jobs in 2027 go from 26,657 to 41,502 (over 5%: 72,105 to 55,514), 22,482 of them at Les Mureaux, 10,447 at Verneuil, 6,745 at
Vernouillet, and within 50 min from 37,924 to 4,472. On an ordinary day three of line J's trains take 33 min from Les Mureaux to
Saint-Lazare from 8:00 to 9:00. In 2027 the RER E replaces them, in 36 to 42 min, with La Défense direct in 29 to 35. On 22 December those
trains didn't run, so the loss was hidden. It is the plan's (ticket #73), at the run times the model gives the RER E.

## 2026-12-27: The map's day is kept from one feed to the next (the user's decision, before its code, ticket #95)

For networks built again at night when IDFM's file changes, the user: "keep the day, I'll confirm the next Tuesday". The map's day no longer follows the download: it
stays while IDFM's file has it, then moves to an ordinary Tuesday the user has confirmed.

**What counts against it:** a network built on another day than the one confirmed, or a day changed without the user. **To watch:** how many pairs a new file moves for the same day, which nobody has measured.

## Track record (hypotheses stated before testing)

| Date | Hypothesis | Outcome |
|---|---|---|
| (before 2026-12-06) | The GPE would transform the one-hour city, expanding it out to line 15 | **Wrong**: +2.7% (2.74 → 2.82 M), stays centred on Paris; the ring-sized city exists at ~90 min with or without the GPE |
| 2026-12-06 | Modest gains because access stays bad (H1) | Partly right: ~730k petite-couronne residents still beyond 20 min walk of rapid transit with the GPE |
| 2026-12-06 | Modest gains because the GPE doesn't go where people are (H2) | Refined: it goes where people are, but mostly where they're already served (11% new coverage) |
| 2026-12-06 | Mediocre access (< 500k within 45 min) is common, and the GPE doesn't fix it | Mostly right: 22% of the petite couronne; the GPE lifts a third of them |
| 2026-12-06 | The one-hour city concentrates venues; outside it the petite couronne is less equipped | Right (x2 per resident), but inner Paris vs the rest (common reach) is the better model |
| 2026-12-06 | The one-hour city leans east because of population and the west's poor connections | Right, but the lean is thin (a west-leaning city is 1.6% smaller) |
| 2026-12-06 | The GPE won't give any place outside Paris a Paris-like access | Mostly right: best hub at 80% of the peak; Paris-like pockets 1 → 4 km² |
| 2026-12-06 | Gains damped because suburbs already reach the core, larger than any arc | Half right: the core damps relative gains, but the arcs are as large as the core |
| 2026-12-06 | P1–P4 (preregistered above) | Pending (ticket #15) |
| 2026-12-17 | D1: depth shrinks the one-hour city to 2.45-2.65 M (Claude's) | **Narrowly wrong**: 2.740 → 2.656 M (−3.1%), just above the range |
| 2026-12-17 | D2: depth cuts the GPE's gain below +2.0% (Claude's) | **Wrong**: unchanged at +2.6% (step-free +3.1 → +3.7%) |
| 2026-12-17 | D3: reach within 45 min of Châtelet falls 5-15% (Claude's) | **Right**: −6.5% (−19% within 30 min) |
| 2026-12-17 | D4: PRIM gap +1-2 min at deep ends, < 0.5 elsewhere (Claude's) | **Right**: +2.0 at deep ends (24 requests), +0.2 and 0.0 elsewhere |
| 2026-12-17 | S1: from/to 45-min reach within 5% for 80+ of 100 points (Claude's) | **Wrong**: 61 points; times agree (median 2.0 min), counts swing at dense edges |
| 2026-12-17 | S2: median gap from vs to of 1-3 min, big gaps at infrequent suburban service (Claude's) | **Right**: 2.0 min, gaps over 10 min beyond 20 km (23% of pairs vs 2%) |
| 2026-12-17 | S3: 45-min from/to overlap 90%+ for the median point (Claude's) | **Right, barely**: 0.907 |
| 2026-12-17 | R-D1: the analyses shouldn't move much on the depth networks (the user) | **Mostly right**: conclusions and GPE gains hold, 75-90 min within 1%. Short limits move more: 45-min city −13%, jobs within 30 min −15% |
| 2026-12-07 | Step-free one-hour city under a quarter of the walker's (2.743 M) | **Wrong**: 1.967 M step-free, 72% of the walker's (corrected model, best case); but the GPE doesn't close the gap (776k → 775k) and metro-only arrondissements drop out |
| 2026-12-11 | Cells reached through doors (median walk from each door) beat centroid attachment | **Right** on holes (the 15e and Orsay holes reach millions); figures 2–10% lower within 45 min, as a typical home is further than a centre's attachment |
| 2026-12-11 | Tile-to-tile walking (entrances and times between them) saves computing | **Wrong** in Paris: exact, but the overlay has more edges than the streets at 200 m and queries are no faster (1.3 vs 1.4 ms) |
| 2026-12-11 | Higher resolutions much cheaper with door/vertex times | **Partly right**: free once vertex times exist (5 m lattice in 0.8 ms); fewer targets than points at 10 m, more at 50–100 m in dense areas |
| 2026-12-11 | Step-free routes, stairs being the only obstacle, are a best case: external wheelchair routers come out longer or equal | **Right**: ours longer than ORS default by > 5% on 3% of 100 stair pairs, than Valhalla on 8% (its generic-ramp steps), never on controls; ORS strict 10% longer and no route for 21% |
| 2026-12-08 | Lifts where accessible stops are cut off by stairs: no more bus detours to M15 at Les Ardoines, step-free access improves around those stops, the step-free one-hour city grows | **Partly right**: the detour is gone (M15 boarded directly, within 1 min of the walker) and access improves locally (1,508 cells gain over 1%, 227 over 10%); but the one-hour city doesn't grow (1.967 → 1.970 M; 2.043 → 2.042 M with the GPE): the cut-off stops were reachable by transfer, so region-wide figures move by 0.1-0.3% |
| 2026-12-08 | One-hour cities seeded from L15 stations are pulled towards central Paris, for the walker and step-free | **Right**: 35 of 36 stations' best cities are the Paris city (centre ~1 km from Châtelet, 96-100% shared, all contain Châtelet), on both networks; only Bry - Villiers - Champigny gets a separate eastern city |
| 2026-12-09 | Petite couronne reaches Paris-like access only at long budgets; the GPE closes < 25% of its gap under 50 min; most GPE gains are at hour-plus commutes (stated after seeing the curves) | **Mostly right**: 90% of Paris at 92 → 71 min (jobs), 100 → 89 (residents); gap closed ≤ 20-24% at T ≤ 50 (12-16% at 45); 69-76% of the absolute gain at T ≥ 60. But relative gains peak at 40-50 min, so the robust form is minutes saved: 1-2 min on short trips, 5-8 on long ones |
| 2026-12-12 | S1–S3 (Line 15 South: sideways gains at 30–40 min for bus-then-RER places; local connectivity changes; sparse isochrones from missing feeders) | **S1 mostly wrong** (by its criteria; the broader form holds): sideways reach doubles (53k → 103k residents within 35 min) and Paris-ward reach gains 5%, but bus-then-RER places (12% of residents) gain +19k against +50k on average and are 1–4% of the top gainers. **S2 mostly wrong**: beyond 10 min from a platform the gain halves every 3 min of access; half the residents within 3.5 km get 4% of it; beyond a 15-min walk only 12% see sideways reach double, by tram and rail. **S3 partly right**: 22–29% of the gaps are empty and 79% of the missed residents are behind a slow bus or a long walk, but Vitry and Alfortville are closed at 35–40 min, 61% of the reach is closed on foot, and station access costs as much as feeders |
| 2026-12-13 | R1: suburbs already better connected than Paris proper (Vincennes beats much of the 20th at 30 min) | **Wrong at 30 min** (Vincennes's median resident beats 0% of the 20th; no RER area at the Paris median); **right at 45-60 min** (beats 74-80% of the 20th; 6-9 RER 400 m areas at or above the Paris median) |
| 2026-12-13 | R2: the RER lifestyle stays; a workplace moved from the 8th to a GPE station costs Parisians time | **Right** on what was tested: all 51 GPE workplaces are longer for the median Parisian than Saint-Lazare (+19.7 min median), the GPE closes 10% of the difference; Saint-Lazare's 45-min pool barely moves (4.79 -> 4.96 M) while suburban workplaces' pools grow, near the 8th's at 60 min. Whether jobs move is not modelled |
| 2026-12-13 | R3: the last decile of trips within the petite couronne doesn't move much with the GPE | **Right, narrowly**: median cell's 90th-percentile trip 83 -> 75 min (-9.6%, criterion < 10%), 99th 97 -> 89 (-8.2%); but residents with a 90th-percentile trip over 90 min fall from 0.99 M to 0.22 M |
| 2026-12-17 | T1: timed durations agree with PRIM as well as random-departure times (mean absolute difference within 1 min) | **Right**: 3.5 against 3.6 min |
| 2026-12-17 | T2: the wait removed by timing matches PRIM (medians within 1 min, correlation > 0.7) | **Partly right**: 5.0 against 4.9 min, but correlation 0.68 |
| 2026-12-20 | P-PL1: generated platforms and one flight fix at least 75% of the RER stations marked to revisit (the user) | **Wrong, narrowly**: 22 of 32 (69%), 24 needed. Of the 10 misses, 5 now come out faster than the user's estimate (32-53 s against 60-81) |
| 2026-12-20 | P-PL2: 18 to 22 of those 32 (Claude's) | **Right**, at the top of the range: 22 |
| 2026-12-20 | T-R1: IDFM / access rule for transfers, median 2.0-3.0 (Claude's) | **Right**: 2.64 |
| 2026-12-20 | T-R2: IDFM over twice the rule for most transfers (Claude's) | **Right**: 65% |
| 2026-12-20 | T-R3: the ratio no lower at 5+ line stations than at two-line ones (Claude's) | **Wrong**: 2.28 against 5.65 |
| 2026-12-20 | T-R4: Jussieu 7 ↔ 10 under 2:00 by the rule (Claude's) | **Right for the wrong reason**: 22 s, the rule has no floor (4:10 to the far line 10 platform) |
| 2026-12-20 | T-F1: IDFM / floor rule median 1.5-2.0 (Claude's) | **Wrong**: 2.37 |
| 2026-12-20 | T-F2: floor rule over IDFM for under 10% (Claude's) | **Right**: 2.3% |
| 2026-12-20 | T-F3: under 10% of transfers to platforms served less often than every 15 min (Claude's) | **Right**: 0.3% (4) |
| 2026-12-21 | SF-OSM1: step-free entrances from OSM close group A's gap to PRIM to ±2 min (the user) | **Wrong**: -4.9 on the 2026-12-08 reference, -5.0 on 2027-01-05. The rest comes from stations IDFM rates unknown, counted accessible (Saint-Michel Notre-Dame, Chemin d'Antony) |
| 2026-12-21 | SF-OSM2: group A median within ±2 min and mean abs error under 6 (Claude's) | **Wrong**: mean abs error 7.8, then 7.7 |
| 2026-12-17 | T3: where the model gains 5+ min from timing, PRIM gains 4+ too | **Right**: 8.1 min (model 7.5) |
| 2026-12-21 | SCH1–SCH5: the model measures the network as scheduled, delays and itinerary choice (preregistered above) | Pending (ticket #53) |
| 2026-12-21 | TR1: the show up and go rider is still faster than PRIM (the user) | **Right**: median gap -2.6 min per request, -4.1 per pair (55 of 60 pairs faster) |
| 2026-12-21 | TR2: the timed rider within 2 min of PRIM's timed trip, the change walks the user disputes set apart (the user) | **Wrong**, on the edge: median abs gap 2.00 min on the 9 pairs kept (49 of 58 set apart, 29 of them only by the model's own IDFM-declared bus changes). All pairs: 1.55 |
| 2026-12-21 | OPT1/OPT2: the timetables are optimistic, real trips at least 1 min longer at the median (the user) | Pending (ticket #61, real-time data to record) |
| 2026-12-21 | PAD1-PAD3: PRIM pads its changes to cover delays, realistic and on the cautious side (the user) | Pending (ticket #61, real-time data to record) |
| 2026-12-21 | REL1/REL2: having to be on time costs a margin on every trip, and delays compound with changes (the user) | Pending (ticket #62, real-time data to record) |
| 2026-12-22 | ST1: the transfer rule holds at Saint-Lazare (the user: "mostly OK") | **Wrong**: within 30 s on 18 of 48 changes (60% needed), median +10.6 s. Line 13's generated platforms are about 60 m off |
| 2026-12-22 | BU1: line 13 bunches little, line 3 somewhat | **Partly**: line 3 yes, +3.1 points of very short gaps beyond the blur (4th of 12). Line 13 not among the 4 lowest: +2.0, 6th. One holiday morning |
| 2026-12-22 | FZ1: delays and gaps cost 1 to 2.5 min to a rider who keeps their lines, under 1 to one who knows (Claude's) | **Right**: +1.3 and +0.7 min, on trips of 54 min. One holiday morning |
| 2026-12-22 | FZ2: the metro's gaps and missing trains cost under 40 s on the trips that use it (Claude's) | **Right**: 17 s with the feed taken at its word, 22 s on trips by metro and tram only (first run, lines 3B, 6 and 7B given the other lines' figures: 13 and 18 s) |
| 2026-12-22 | FZ3: a stretched timetable gives the first rider's cost within 25%, and under half of the rise at the 95th percentile (Claude's) | **Partly**: +0.9 min for +1.3 (32% short), and 1.3 of the 4.2 min at the 95th percentile. For the rider who knows, the engine's, it gives the same +0.7 |
| 2026-12-22 | L3M: 5 min waits are common on line 3 on weekdays at midday (the user) | Pending (ticket #65, recordings from 2027-01-04) |
| 2026-12-22 | WAIT1: knowing everything saves under 10 s on metro trips, over 2 min on fewer than 1 in 20 (the user: waiting is almost always right) | **Partly**: 7.6 s on average, but over 2 min on 7% of departures. An upper bound: that rider knows before leaving home. Nobody was tested deciding on the platform |
| 2026-12-22 | SP1: a platform per line where lines share one IDFM stop but run on separate tracks (the user's rule) | Pending (feed v9) |
| 2026-12-22 | SC1: from Saint-Michel to Châtelet line 4, going out and back in is quicker than the declared change (the user) | **Right, by little**: about 12:55 out and back in (exit 0:44 by r. Xavier Privas, 602 m on foot, 2:10 down by r. Saint-Denis) against 14:10 for the change, 1:15 less. The walk is the straight line times 1.3 at 4.8 km/h, not the street network. Station pages' v8 data |
| 2026-12-22 | CS1: from Saint-Michel to Châtelet, only the changes from RER C or line 10 to lines 1, 11, 14 or RER A are ever worth taking (the user) | **Wrong**: only the changes from RER B and C to line 7 are taken (B to 7 on 6 trips of 12, C to 7 on 8 of 12), none from C to lines 1, 11 or 14 (1.6 to 9.4 min slower at the median, the fastest stays on B to Châtelet - Les Halles or rides line 1 or 4). IDFM declares nothing from Cluny line 10 to Châtelet, nor from Saint-Michel to RER A. The walk to line 7 is 9:39 by the rule, IDFM says 15:00. Network-wide, 131 of 391 testable declared changes between rail stations (33.5%) are taken at least once (results/declared_changes/taken.json) |
| 2026-12-22 | PAD4: PRIM's margins absorb the delays of a rider with a target arrival time (the user) | **Right**: over 1 min late on 14% of arrivals for 26%, 45% fewer (a third needed), leaving 2.6 min earlier. Over 5 min late, 6% for 10%. Simulated on delays shaped by one holiday morning, at the published punctuality. First run, with rail able to leave early: 18% for 32%, same verdict |
| 2026-12-22 | PAD5: they are at least as good as the same minutes taken flat (Claude's question) | **Right, as a tie**: 13.9% against 13.6%. Where the margin is put changes nothing, except by metro and tram only, where flat is a little better (2.1% against 3.5%) |
| 2026-12-23 | BD1: the model's bus delays match the recorded ones in distribution (the user) | **Wrong**: recorded median +0.9 min, 6.9% over 1 min early. Model median 0, 34% over 1 min early, 5% to 95% from −7.5 to +8.2 min. The stretch is fitted on the mean cost of a trip, not on the delays |
| 2026-12-23 | CT1: a change from rail to a bus costs over 5 min against a timed connection (the user) | Pending |
| 2026-12-23 | CT2: changes onto a bus are worse timed than changes onto rail (the user) | Pending |
| 2026-12-23 | R1, R2: a real timetable drawn from the recorded delays matches them, and its planning rider loses what the recorded riders lose (the user's rule, ticket #71) | Pending |
| 2026-12-24 | RE1: the RER E runs to Mantes-la-Jolie in the 2027, 2029 and 2031 networks, its generated timetable within 2 min end to end and one train an hour at the peak of IDFM's first published one (the user) | Pending (ticket #73) |
| 2026-12-24 | ZW1: boarding a bus with almost no wait (under 1 min: 21 to 30% of bus boardings) is unrealistic (the user) | Pending |
| 2026-12-24 | IS1: inside a station, out and back in is sometimes shorter than the change rule (the user's proposal, no prediction) | **Measured**: shorter by over 5 s on 661 of 1,770 changes, over a minute on 126. **Corrected** the same day: that way out left out the half platform the rule counts. With it, by over 5 s on 80, none by over a minute, so the rule alone nearly does. Coded for the next rebuild (ticket #80) |
| 2026-12-24 | PT1–PT5: today's checks catch 70 to 85% of deliberate faults, ten small networks answered by R5 over 90%, and show a difference with R5 (Claude's) | **PT2 wrong**: four networks catch 60% of the faults drawn, 88% of those that can change a minute. **PT3 right**: two differences, both fixed. **PT4 right**: 10 s, no Java. **PT5 wrong at first** (the search's own fault, one pair), right since the fixes. PT1 not decided: at least 63%, or 81% of those that can change a minute, runs paused (ticket #83) |
| 2026-12-24 | MT1–MT5: a full matrix and its build in under 10 minutes by one backward pass for all origins (Claude's) | **MT1, MT2, MT4 right. MT3 partly**: exact once the pairs in doubt are computed again, but the ride count alone missed the overtaking buses, and dense blocks are just over the limit (1.09 in 100,000). **MT5 right on paper**: about 6 min, a sum of stages, not run end to end (ticket #82) |
| 2026-12-24 | BP1–BP8: the backward pass as the engine's path for full matrices: 6 to 7 min from the raw files, 0 differences on every pair and curve (Claude's) | **BP1 to BP6 right**: 356 s from the raw files (one run), 0 differences on 6.36 billion pairs, on two networks. **BP7 partly**: grouping neighbours saves 35 s, skipping minimums nothing. **BP8 under its bar** (7 s, 10 needed) |
| 2026-12-25 | FC1–FC6: the one-hour city's search several times faster, the same city (Claude's) | **FC2 to FC5 right**: the four cities of `current` in 63 s for 595, twelve cities the same on three networks. **FC1 wrong**: the empty neighbours take 19 s at 90 min, not 10. **FC6 wrong on the step-free network**: 2.7% searched again, not under 2% |
| 2026-12-25 | WK1–WK10: what the 30-minute walking cap changes and costs today (Claude's) | **WK1, WK2, WK4, WK8 right, WK9 narrowly. WK3, WK5, WK7 partly. WK6 and WK10 wrong**: without a cap 0.35% of a matrix's pairs change (under 0.05% expected), and the page's fill does not make up for the cap. By the criteria set before, a cap is still necessary (ticket #85) |
| 2026-12-25 | WA1: walking all the way without the 30-minute cap, its walk checked only where transit is slower than the straight line on foot, gives the same minutes as checking it everywhere (the user) | **Right**: 0 cells differ and 0 are slower, on 1,500 origins drawn at random in each of six matrices (three networks, 08:00 and 01:00) and on 100 clicks in each of eight cases. On the two small networks with stock R5's answers, the faster of its two runs. On 16 rows of `current`'s new matrix, trips on foot included, R5's own path gives the same minutes. Not compared on a whole matrix (ticket #88) |
| 2026-12-25 | LW1–LW6: less work in the full matrix, the same bytes: matrix 100 to 125 s, step-free feed under 25 s (Claude's) | **LW1, LW2, LW5 right. LW3 missed** (38 s, 35 at most expected). **LW4 wrong about the cause**: the reads, not Python's lock. **LW6 open**: 140 s before the last change, not timed after |
| 2026-12-25 | TC1 to TC5: a faster click on the tablet, with the same minutes (Claude's) | TC1 and TC5 right, TC2 and TC4's time between their marks, TC3 and TC4's memory wrong. First click 5.1 → 2.5 s, trip detail 4.8 → 1.9 s, engine at most 210 MB (2026-12-26) |
| 2026-12-26 | JA1 to JA4: the map on Tuesday 5 January 2027 clears most of the false losses of the west within 45 min, and most trips get faster (Claude's) | **Right**, but the losses within 60 min move to Les Mureaux, Verneuil and Vernouillet, where 22 December hid them |
| 2026-12-28 | HP1, HP2: leaving a station counts half the platform, and nothing else moves: no way in, no change, no pair faster (Claude's) | **HP1 right. HP2 not to the letter**: 0.025% of the pairs get faster, all from platforms drawn on newer tracks or doors that only let in, both in the same rebuild |
| 2026-12-30 | VB1 to VB3: the RER E and line P stop at Villiers - Champigny - Bry, and the change rule without half a platform where the GPE has no published time (the user) | **VB2 against**: 46 s under the published times in the median and 75 s away on average, against 26 s over and 68 s with the half platform. VB3 holds, after two faults of the first build. VB1 waits for a timetable |

## 2026-12-26 — Aimé Césaire's depth, line 12 (the maintainer)

The maintainer: "Spotted a mistake in line 12's Aimé Césaire station depth: it's closer to 25m than to 7", then "I have a idfm
source placing it at 22 metres": the leaflet of the line 12 extension (STIF and RATP, 13 May 2015), p. 2, "22 mètres de
profondeur" on the station's section. RATP's press kit of the opening (31 May 2022), p. 5, gives the same figure. Both are in
`results/depth/rer_values.csv` with their quotes, extracted by `scripts/rer_depth.py`. Neither says whether it is the platform
or the rail, about 1 m lower: taken as the platform's depth below the street, approximate.

| Station | Before (2 flights x 3.5 m) | Now | Access each way, at 4 s a metre |
|---|---|---|---|
| Aimé Césaire | 7 m | 22 m | +60 s |

The drawing counts a long escalator as one flight, which is why the flights rule misses the deep recent stations. Its two
neighbours, Mairie d'Aubervilliers and Front Populaire, are at 7 m by the same rule and are not changed here (ticket #76).
The minutes to and from Aimé Césaire move with the next build of the networks (corrected feed v11), not before.

## 2026-12-27 — Four more accesses timed by the user, on line 2 (field measurement, not preregistered)

The user, timing on 2026-12-26: "Monceau entrance to like 2 platform towards Nation, 0:32", "Belleville, platform to Nation from exit
#2 (not counting the walk alongside the platform), 1:01", "Belleville, entrance 6 to platform of line 2 towards dauphine, 01:08",
"Villiers, line 2 towards Dauphine to main exit / entrance, 0:57". Beside the model (corrected feed v10). The gap is the
model less the timing, as on 2026-12-21.

| Access | Timed | Model | Of which climbing | Of which walking | Gap |
|---|---|---|---|---|---|
| Monceau, entrance 1 to IDFM:463240 | 0:32 | 0:34 | 24 s (6 m) | 10 s (13 m) | +2 s |
| Belleville, IDFM:463111 to entrance 2 (r. de Belleville) | 1:01 | 0:42 | 28 s (7 m) | 14 s (19 m) | -19 s |
| Belleville, entrance 6 (r. Louis Bonnet) to IDFM:22128 | 1:08 | 1:03 | 28 s (7 m) | 35 s (47 m) | -5 s |
| Villiers, IDFM:22106 to entrance 1 (av. de Villiers), taken as the main one | 0:57 | 0:37 | 14 s (3.5 m) | 23 s (31 m) | -20 s |

With line 14's two (+17 s and +60 s), six timings: the model runs from 20 s fast to 60 s slow, median gap -2 s. Slow on the
new deep stations, fast by up to 20 s on these old shallow ones, where the way through the ticket hall is longer than √2 times
the straight line. Calibration points as before, no rule change.

Villiers, two things seen on the way:
- Its 3.5 m is the west access's single flight. The drawing counts two flights through the main hall. At 7 m the model gives 0:51.
  Corrected by the maintainer the same day (below).
- The model's line 2 platforms are about 60 m too far east: they are laid around IDFM's stop point (2.3157 E), and OpenStreetMap has the
  station's stops at 2.3149 to 2.3152 E. So entrance 3 (bd de Courcelles), which leads straight to the west end of the platforms, counts
  1:54. Corrected with the maintainer the same day (below).

## 2026-12-27 — Belleville's depth, line 11 (the maintainer)

The maintainer: "noticed how line 11's platforms are at 7 meters, while they cross line 2's and I think are closer to 12m at this
point". Right that 7 m is too shallow: line 11 passes under line 2 there, and both were at 7 m by the flights. The profile of the
line published in 1935 (Revue générale des chemins de fer, May 1935, Fig. 2) gives the street at 53.89 m at the line 2 end and the rail
at 42.50 m: the rail 11.4 m under the street, the platform about 10.4 m.

| Station | Before (2 flights x 3.5 m) | Now | Access each way, at 4 s a metre |
|---|---|---|---|
| Belleville, line 11 | 7 m | 10.4 m | +14 s |

In `results/depth/estimates.csv`, for the next build of the networks. Line 2 stays at 7 m. The same figure covers the
whole old line 11 (ticket #76).

## 2026-12-27 — Villiers' depths, lines 2 and 3 (the maintainer)

The maintainer: "7m is accurate for villiers. There's a ticket haul and faregates one level down, and the platforms are below that, so
call it two storeys, 7m for line 2, and line 3 1.6m below (the platforms run parallel)". The 1.6 m is the
lowering of line 3's station that French Wikipedia states (revision 241844542).

| Platforms | Before | Now | Access each way, at 4 s a metre |
|---|---|---|---|
| Line 2 | 3.5 m (1 flight, the west access) | 7 m | +14 s |
| Line 3 | 7 m (2 flights) | 8.6 m | +6 s |

Entrance 1 to line 2 towards Porte Dauphine goes from 0:37 to 0:51 in the model, against 0:57 timed. The depth comes from the
station's levels, not from the timing. The change between the two lines keeps its time: the rule climbs at least 8 m at every change.
In `results/depth/estimates.csv`, for the next build of the networks.

## 2026-12-27 — Villiers' platforms, one train length west (the maintainer)

The maintainer: "I guess idfm screwed up in the location. The entrance at avenue de villers is right at the back of westbound
trains, so I guess shifting them one train length west while keeping everything on the tracks would work". Both lines, whose
platforms run parallel and whose stop points IDFM places together. The platforms slide along their own tracks
(`corrections/platform_shifts.csv`, `station_platforms.shifts`). Their east end is then at the avenue de Villiers entrance, and their
centre within 15 m of the station's point in OpenStreetMap. Of the 1,813 generated platforms, these four move and no other.

Entrance to platform in the model, with the depths above:

| Entrance | Line 2, before | Now | Line 3, before | Now |
|---|---|---|---|---|
| 1, av. de Villiers | 0:37 | 0:51 | 0:59 to 1:02 | 1:05 to 1:08 |
| 2, bd des Batignolles (exit only) | 0:28 | 1:30 to 1:31 | 0:30 to 0:33 | 1:33 |
| 3, bd de Courcelles | 1:54 to 1:56 | 0:51 to 0:53 | 2:10 | 0:57 |

Before: corrected feed v10. Entrance 1 only changes by the depths: it was at one end of the platforms and is now at the other.
For the next build of the networks. The other stations' stop points were not checked against OpenStreetMap.

## 2026-12-27 — The old line 11 from its 1935 profile, and two stations of line 12 (the maintainer)

The maintainer, asked whether to correct the rest of the old line 11 from the profile and to set Mairie d'Aubervilliers and Front Populaire
to 20 m: "yes, correct depths". `scripts/profile_depths.py` for line 11, one rule for its twelve stations: the street where IDFM's entrances
to the line stand (their median), less the rail, less 1 m. Belleville follows it too, 9.3 m instead of the 10.4 m written above, which took the street
at the line 2 end only.

| Platforms | Before | Now | Access each way, at 4 s a metre |
|---|---|---|---|
| Châtelet | 6.6 m | 11.6 m | +20 s |
| Hôtel de Ville | 7 m | 12.1 m | +20 s |
| Rambuteau | 7 m | 8.2 m | +5 s |
| Arts et Métiers | 14 m | 10.3 m | -15 s |
| République | 17.5 m | 14.3 m | -13 s |
| Goncourt | 7 m | 13.6 m | +26 s |
| Belleville | 7 m | 9.3 m | +9 s |
| Pyrénées | 14 m | 21.7 m | +31 s |
| Jourdain | 10.5 m | 19.9 m | +38 s |
| Place des Fêtes | 30.5 m | 23.4 m | -28 s |
| Télégraphe | 24 m | 25.2 m | +5 s |
| Porte des Lilas | 22 m | 16.5 m | -22 s |
| Mairie d'Aubervilliers, line 12 | 7 m | 20 m | +52 s |
| Front Populaire, line 12 | 7 m | 20 m | +52 s |

Télégraphe and Porte des Lilas had the maintainer's figures of 2026-12-25, to be replaced by a sourced value if one was found. Mairie des Lilas and
Serge Gainsbourg, opened later, keep theirs. Approximate: the levels are those of 1935, read on a scan, and the street varies by up to 2 m
around the figure used. For the next build of the networks.

## 2026-12-27 — The networks rebuilt with these depths, on the Mac mini (the maintainer)

The eight networks, their matrices and their one-hour cities, from commit 139f408 on IDFM's file of 26 December, the one before: only the
corrections above can move a minute. Built on the Mac mini in 1 h 09. Run `2026-12-27-139f408`, the one it replaces is `2026-12-27-b5cfaa2`
(`scripts/matrix_runs.py`).

- **Pairs, today's network:** 0.41% of those reached in both move, 96% of them by one minute, +0.11 s on average over all.
- **Residents within 45 min:** 8.4 to 9.8% of the cells change, by about 1,600 to 1,800 residents (median). 23 to 27 cells change by over 5% and 5,000
  residents, all within 1 km of a corrected station. The largest: 2.74 to 2.52 million beside Aimé Césaire, today's network.
- **One-hour cities:** 3.127 to 3.123 million residents today, 3.219 to 3.218 in 2031. Over the four time budgets, -0.40% to +0.03%.
- **Step-free networks:** their four matrices are the ones before, to the byte: none of the corrected stations is step-free. They were computed
  for nothing, a third of the time. The nightly job has to compare the networks first (ticket #95).

## 2026-12-28: Leaving a station counts half the platform (the maintainer, before its code)

The maintainer: "Leaving the station should count the half platform length". Until now only a change counted it. The way out to the street
started at the platform's point nearest the exit, the same time as the way in, as if everyone rode in the carriage in front of their exit.

**The rule, one for every stop with a generated platform** (1,813, trams included): the way out is the way in plus half the platform, walked as in a
change (√2 at 4.8 km/h): about 40 s on most metro lines, 1 min 4 s on line 14, up to 2 min 18 s on the RER D. The way in doesn't move. Changes don't
either: those through the streets, or out and back in, counted it already.

**Not the Grand Paris Express's stations.** The maintainer: "we use only one point for the GPE, the rule ain't the same, no?". No platform is
drawn there: 36.5 s flat to that point plus the depth, the same both ways. An existing line's platform left through a Grand Paris Express entrance does count
its half. The stops without a generated platform (the Câble C1, some rail stations) keep their time.

**Checks, set before building (Claude's):**
- HP1: in the corrected feed, no way in and no change moves, and every way out of a generated platform is longer by half of it, to the second.
- HP2: on today's network, no pair of the matrix gets faster.

**Outcome of HP1 (2026-12-28):** holds. 5,735 ways in, none moved, `transfers.txt` identical, 5,412 ways out of the 1,813 platforms longer by half of
theirs, within 0.5 s (rounding). In 2031, the 472 ways to and from a Grand Paris Express platform don't move either. HP2 waits for the networks.

**Found on the way, a slip and not a rule:** the pathways from a Grand Paris Express entrance to an existing platform read IDFM's own timetable, where
the stops split by line (SP1) don't exist. At La Défense (E, L) and Massy - Palaiseau (B) they went to the stop's point, without the platform's
depth. They now read the timetable the rest of the model does. From the entrance: RER E 3:58 to 4:39, line L 3:32 to 2:41, RER A 2:55 to 2:48, and at Massy
RER B 1:25 to 1:24, RER C 1:24 to 1:30.

## 2026-12-28: The platforms were drawn on the tracks of an older OpenStreetMap extract (found, not a rule)

The maintainer asked for versions that follow the files. Listing what the timetables are made from showed one input that followed nothing: the
tracks the platforms are drawn on (`station_platforms.data`) were read once, on 21 December, from the extract of 4 December, and kept when
the extract of 22 December replaced it. So feeds v9 to v12, and every network since 22 December, have the streets of one extract and the platforms of the
other. A fresh clone reads both from the same.

**What it moves.** Read again from the extract in use, 27 of the 1,813 platforms move, 15 by over 10 m: Parc des Expositions (B) 46 m, Goussainville (D)
42 m, Les Boullereaux Champigny (E) 37 m, Stade de France Saint-Denis (D) 28 m, Aéroport CDG 1 (B) 26 m, Nogent - Le Perreux (E) 25 m. None is
gained or lost, and none changes between a bridge, a tunnel and the ground. At √2 and 4.8 km/h, 46 m is at most 49 s of walking.

**What follows.** The tracks are now read again when the extract changes, so the next networks have this change besides the half platform. HP2 (above, "no
pair of the matrix gets faster") was set for the half platform alone: near these 27 platforms a pair can get faster because of the tracks.

## 2026-12-29: The matrices counted half the platform twice (found, a mistake and not a rule)

The rebuild with the half platform (run `2026-12-29-6c8c475`) lost more than the rule can take: the one-hour city from 3.123 to 2.924 million residents,
Maisons-Alfort - Alfortville from 3.52 to 2.65 million within 45 min. HP2 holds there, no pair of today's network gets faster, so it didn't see it.

**The cause.** A matrix's origin left its cell by the cell's row of the table made to reach it ("walking taken as symmetric"). True on the streets, and nearly so
in the stations until the way out counted half the platform. From then on the way in counted it too, against the rule ("the way in doesn't move").
The isochrones from a click weren't concerned: they enter the stations by their entrances.

**Measured** on 260 origins of today's network, against the run before on the same file of IDFM's: +77 s on average instead of +41 s, residents within 45 min
-12.4% instead of -6.4%.

**Put right** (bundle v2, `doors.stop_access`): each network has the ways into its stations apart from the ways out, and a matrix's origin takes them. An
older slip goes with it: a door that only lets out (Saint-Sulpice, r. de Coëtlogon) was also a way in for the matrices.

**The checks that stay** (`tests/test_way_in.py`): a station's entry in each table differs from the other by what its doors do, a matrix leaves a cell as a
click does, on average, and the half platforms slow no trip by more than the longest of them, but for the 0.02% whose last walk passes its 30 minutes.
With the mistake put back, all three fail. The corrected network, built and compared with the run before on 255 origins: +41 s, no pair faster, -6.4%.

**Outcome of HP2 (2026-12-29, the whole matrix): not met to the letter.** Run `2026-12-29-ebbf4b7` against the last one without the half platform
(`2026-12-29-6ed5208`, same file of IDFM's), today's network, 1,820,764,573 pairs reached in both. 448,050 of them get faster (0.025%), by 1 or 2 min but for
six. They leave from 117 tiles, each with a station stop nearer than before, for one of two reasons that aren't the half platform:

| Reason | Tiles | Pairs |
|---|---|---|
| A platform drawn on the newer tracks, nearer to an entrance (foreseen on 2026-12-28, above) | 55 | 274,653 |
| A door that only lets in (31 ways in, at 25 stops): the matrices left a tile by the ways out, so they didn't see it. Not foreseen | 62 | 173,397 |

The second is the mirror of Saint-Sulpice's door, put right with it: a click already entered by these doors. The sample of 255 origins had none of the 117.

**The limit holds:** 415,805 pairs slow by more than 3 min, 0.023%, where the sample gave 0.02%. +39.7 s on average, 21.4 million pairs pass the 120 min.

**Beside PRIM (2026-12-29, no new request):** the 300 answers of 21 December (seed 21, 60 pairs), for the same day, 5 January 2027, against this run's networks. They
answer on IDFM's timetable of 21 December, the networks are made from the one of 29 December. `results/timed_prim/report_20270105_run_2026-12-29-ebbf4b7.txt`.

| Model - PRIM, median / mean abs | Feed v8, 2026-12-21 | This run |
|---|---|---|
| Turning up at random | -2.6 / 5.5 min | -2.5 / 5.7 |
| Timed trip | -4.1 / 5.7 | -3.7 / 5.6 |
| Correlation of the wait removed by timing | 0.72 | 0.75 |

## 2026-12-29: The step-free check against PRIM rides with PRIM's margins (the maintainer's decision)

Three step-free tests had failed since the night of 21 December (`test_step_free_matches_prim`, groups A, B and D). Asked for the reason,
the maintainer chose: "yes, do both", the test with PRIM's margins and this note. The model doesn't change, and neither do the limits.

**The cause: our change times, not the step-free access.** The same 50 trips on the same networks (run `2026-12-29-ebbf4b7`), leaving at
08:00 on 5 January 2027, step-free, model less PRIM in whole minutes, median (mean of the absolute gaps):

| Group | The model | With PRIM's margins | Limits |
|---|---|---|---|
| A | -6.5 (9.1) | -2.1 (4.8) | 6 (11) |
| B | -5.6 (7.5) | +0.1 (4.9) | 4 (10) |
| D | -7.6 (7.3) | -1.8 (3.2) | 3 (4) |

PRIM's margins are those of "What margin PRIM applies" (2026-12-21): IDFM's declared times as published, the walk plus 2 min where it declares
none, 2 min at a same stop. The model has none of them since two decisions of that day: the 10 s boarding wait, and the planner's margin taken off
the declared changes. Both undone on today's network, approximately, give the medians of the third column.

**An example** (group D, from Aubervilliers): the model gets off the 35 at 08:23 and takes the 60 at the same stop at 08:24. PRIM wants 2 min there and
takes the T3b: 52.6 min against 45.4.

**The test** now rides the networks with these margins (the timed rider's planner, ticket #60), so that a failure says something of the step-free access.
Its limits were set on the model's own times: with the margins, a gap of 4 min in the access could pass in group A.

**What the margins don't explain:**

- Créteil to Arago, TVM then 319, 64 min against 80.7, in groups A and B. The entry of 21 December calls it a tight change. It isn't: the TVM is at Alouettes
  at 08:27 and the 319 leaves Pont d'Espagne at 08:36. PRIM offers the change at Le Cor de Chasse instead, 08:43 to 08:48. Why isn't known.
- Ticket #67 has groups A and B failing on feed v8 already, when the declared changes still had their margin. The approximation gives A -3.5 and B -2.4 there,
  within the limits.

**A fault found on the way.** Since 2026-12-19, a network narrowed to one departure minute still answered for the whole hour when it computed on the CPU, and for the
minute on the GPU. `scripts/validate_prim_stepfree.py` always computes on the CPU: what it gave between the 19th and today is the hour's median. The step-free tests
and `compare-prim` were concerned on a machine without a supported GPU: 13 of 20 trips of `compare-prim` moved, by up to 7 min. The maps, the matrices and the
site always use the whole hour. Put right (`bundle.Bundle.query`), tested (`tests/test_compare_prim.py`).

**`compare-prim` on 20 new trips** (seed 1, 20 requests, 2026-12-29): leaving at that minute, median -2.8 min, mean gap 4.2, 75% within 5 min. The trip itself:
-2.8, 5.2, 65%.

## 2026-12-30: The RER E and line P stop at Villiers - Champigny - Bry, and the change rule at the Grand Paris Express's stations (the maintainer, before its code)

The maintainer, before line 15's official map: "found an error in the model, it's missing this connection". Line 15's station of Villiers - Champigny - Bry
(Bry - Villiers - Champigny in the Société du Grand Paris's files) has no change at all in the networks. The published one, "RER E (Projet)", 4 min 30, is
passed over without a word: the RER E's trains run by, 58 m away, and don't stop. Then: "Yes, let's do this. As for the current transers routed from the street,
let's use the same rule as for other transfers, without the half platform penalty because we'll assume the marked stop point to be at an arbitrary
location already".

**The new stop, in the 2031 network and its step-free version.** Sources in `corrections/new_stops.csv`, checked by `scripts/new_stop_sources.py`.

- Which trains: all those of the RER E's southern branch and line P's to Provins and Coulommiers, as the Région describes the project. No document found gives
  the trains an hour, nor says that some don't stop.
- When: end of 2030 (Région, 25 September 2025), "2030-2031 (sous réserve de financement)" (IDFM's line E committee, 24 June 2026), "2030 : Mise en service" (SNCF Réseau's page on the project, sent by the
  maintainer on 30 December). So not in the 2029 network.
- Time lost: 1 min 40 a train, the mean of Île-de-France Mobilités' study in the public inquiry's file. SNCF Réseau's gives 1 min 32. The times on the
  Paris side don't move, so that the trains keep their place in the tunnel: a train to Paris leaves the stations east of the new one 1 min 40 earlier, a train from
  Paris reaches them 1 min 40 later. Assumed.
- Change with line 15: the published 4 min 30. It is published for the RER E, and taken for line P too, which uses the same platforms.
- Way in: line 15's entrance (the two stations share their building), timed as for an existing line's platform. One flight of stairs, no depth being published.
- Left out: the Villiers trains' extension to Roissy-en-Brie (Est+), planned with the station but not funded.

**The changes without a published time.** At a Grand Paris Express station, the metro, train and tram platforms whose stop is within 300 m, and for which the Société du
Grand Paris gives no time, had no change of their own: the model walked through the streets, without any height. They take the rule of the other changes: the straight line
from the station's point to the nearest point of the platform, in zigzag, 4 s a metre of height with 8 m at least, the boarding wait. **Without half a platform, either way.**
300 m: the published changes go up to 284 m, those without a time up to 268 m, then from 322 m on. Farther, it is another station, reached through the streets as before (line 13 at
Carrefour Pleyel, 322 m). As for the other changes at these stations, no way out and back in (2026-12-24). It touches Bobigny (5, T1), Bondy (E, P, T4), Drancy - Bobigny (T1),
Fort d'Aubervilliers (7), Mairie d'Aubervilliers (12), Nogent - Le Perreux (E), Pont de Bondy (T1), Rosny (11, E), Stade de France (B), Val de Fontenay (A, E), Versailles Chantiers (V, TER) and
the airports' shuttles (CDGVAL, Orlyval). All in the 2031 network, but Orly's, there from 2027. (Listed again the same night: the first count, "nothing between 193 and 336 m",
missed the T1's stops and the shuttles. The 300 m were set before and haven't moved.)

**Two more published times passed over**, found on the way: "Tram Express Nord" at Le Bourget (3 to 4 min) and "Tram Express Sud" at Massy (4 min) are the T11 and the T12 under their
old names. They are read from now on, and the build says which published changes it leaves out. These two touch the 2027 and 2029 networks as well.

**Tests, set before measuring:**

- **VB1, the stop.** Once IDFM publishes a timetable with the station: wrong if some of these trains run past it, or if the time lost is more than 1 min away from 1 min 40. For the
  maintainer to confirm.
- **VB2, the rule without half a platform.** At the stations that have a published time, the same rule beside it, with and without half the arriving platform. Against it: a median gap
  over 1 min, or a smaller gap with the half platform.
- **VB3, nothing else moves.** Between the timetable before and after, only these changes, the entrances that come with them, and the trains that take the new stop. Against it: any other row.

**Results (2026-12-30, trial timetables built beside those in use, nothing rebuilt yet):**

- **VB2: against the position, by the second criterion.** On the 39 changes with a published time (median 4:00), the rule without half a platform gives 3:05. It is 46 s
  shorter in the median, 75 s away on average. With half the platform it is 26 s longer, 68 s away on average. The gap stays under 1 min, but the half platform comes closer to the published
  times (`results/gpe_change_rule.json`, `scripts/gpe_change_rule.py`). The rule is in the code without it, as asked. The maintainer kept it so on 30 December, with these figures in hand.
- **VB3: holds.** 2027: 8 rows of transfers and 14 of station access more, none gone. 2029: 16 and 26. 2031: 78 and 194, one stop, and 317 trains (236 of the RER E, 81 of line P) with one
  stop more. Each keeps its times to the second on the Paris side and moves by 100 s on the other. The first build failed this test: the published changes had lost the mark that
  makes the model take them as they are, and no train took the stop. Both faults were put right before this count, and each has its test.
- **What it does in 2031**, leaving in the hour from 8:00: from Villiers - Champigny - Bry, 3.89 M people within 45 min against 3.26. From Val de Fontenay 4.89 against 4.32: the change
  with the RER A takes 3:28, where the way through the streets took 8:40. From Roissy-en-Brie 265 k against 287: the trains lose 1 min 40, and buses timed on the
  old hours are missed.
- **Some changes are longer than before:** the streets had no height. Rosny with the RER E 2:06, Bobigny with line 5 2:31 against 1:18, Bondy with the RER E 2:18 against 1:36.
