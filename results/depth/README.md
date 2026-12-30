# Station depth: tables, sources and methodology

How far each platform is from the street, for the existing metro (in flights of stairs) and the Grand Paris
Express (in metres). Built to replace two assumptions of the model: IDFM's entrance pathways, which are flat
(1.2 × straight line at 0.95 m/s, no stairs), and the fixed 2 min access to every Grand Paris Express platform.
The model takes them through `src/idf_transit/depth.py`. Findings and context: NOTES.md, 2026-12-17, "Station depth".

**Sign.** Every table stores depth below the street as positive and height above it as negative (line 18's and
line 17's elevated stations, viaduct stations: `direction=up` in the flight tables, a negative `depth_m` elsewhere).
A document reporting a height ("hauteur des quais 10,4 m") gives a negative value, never a depth.

## Files

| File | What | Made by |
|---|---|---|
| `platforms.csv` | the depth the model takes for every platform of today's network, and of the Grand Paris Express in 2031, resolved from the tables below, with its source | `idf-transit station-access` |
| `line_<n>.csv` | existing metro, one row per station of line n, flights between the street and the line's platform | reading the documents (below), by hand |
| `gpe.csv` | Grand Paris Express, one row per (line, station), platform depth in metres, chosen value | `scripts/gpe_depth.py` |
| `estimates.csv` | depths estimated from stated facts or observed (a photo) where no document gives one, with every input and assumption, and the station page's wording (`shown`) | by hand, from the inputs listed |
| `profile_1935_line_11.csv` | the old line 11's rail and street levels, read by eye on the line's 1935 profile. The depths go to `estimates.csv` | `scripts/profile_depths.py` |
| `calibration.csv` | metres per flight on the stations with both, error of the 6 m conversion | `scripts/depth_calibration.py` |
| `rer_underground.csv` | RER stations underground per line, from OpenStreetMap's tracks | `scripts/rer_underground.py` |
| `rer_values.csv` | RER and metro platform depths stated in documents, with page and quote | `scripts/rer_depth.py` |
| `wiki_values.csv` | depths and heights stated in the French Wikipedia station articles, with revision and quote | `scripts/wiki_depth.py` |
| `guillaumes_3d.csv` | depths in Albert Guillaumes' 3D models of 12 complexes, anchored, beside the flight counts | `scripts/guillaumes_3d.py` |
| `cable_c1.csv` | the Câble C1's stations (above ground), OSM building heights and their planning-permit sources | `scripts/cable_stations.py` |
| `gpe_values.csv` | every depth statement found in the Grand Paris Express documents, with page and quote | `scripts/gpe_depth.py` |
| `osm_levels.csv`, `osm_level_check.csv` | OpenStreetMap platform levels of each documented platform, and the order check | `scripts/osm_platform_levels.py` |
| `documents.csv` | every source file: URL or Wikipedia revision, size, SHA-256, date retrieved | `scripts/depth_manifest.py` |

The downloaded documents are in `data/raw/depth_docs/`, the PDFs in `Bibliography/` (not in the repository: Wikipedia, SGP, Albert Guillaumes,
NGE, see the licences below). `documents.csv` pins them.

## Existing metro: flights of stairs

**No open document gives metres for the old network.** IDFM's data has no depth (pathways are flat, no stair
counts), OpenStreetMap tracks carry levels but no heights, IGN's BD TOPO doesn't map the underground metro (and
gives its underground RER tracks a placeholder altitude of 30 m). SGP's documents give a general figure: "le
métro parisien circule entre 7 à 15 mètres sous terre" (Grand Paris Express magazine, line 16, no. 2).

**Unit.** `flights_best`: the number of flights of stairs (fixed or mechanical) a passenger takes between the
street and the line's platform, by the entrance that needs the fewest. A short flight from an end hall down to
the platform counts as one. `direction`: `down`, or `up` for the viaduct stations of lines 2 and 6. `mezzanine`:
a hall or footbridge over the platforms (not an end hall at platform level). `lift_drawn`: a lift between the
street and the platform appears in the drawing.

**Sources, per station.**
1. *Albert Guillaumes' drawings* (stations.albertguillaumes.cat, file in `drawing`, URL and SHA-256 in
   `documents.csv`): exploded axonometric views of 336 Paris stations, drawn by the author from field sketches
   and construction plans since the early 2010s (Inkscape plans, some stacked in Blender). Flights, halls, ticket
   gates, lifts and the platforms' levels are drawn, the vertical spacing is exaggerated for legibility: they give
   the count of flights, never metres.
2. *The station's French Wikipedia article*, one revision (`wikipedia_oldid`): how the station is built
   (vault, metal deck flush under the roadway, viaduct, open cut) and any stated access arrangement. The
   passages read are in `outputs/depth/line_<n>_passages.md` (`scripts/depth_docs.py <n>`).
3. *Heights above the street* (`height_m`, viaducts): IGN BD TOPO 3.5, Paris, rail altitude minus the street's
   (`scripts/bdtopo_depth.py`), right for viaducts (line 2: 7.8 to 10.8 m).

**How a row is read.** For each station: open the drawing, find the line's platforms (coloured line), follow each
entrance ("Accés") to them, count the flights on the shortest one, note a mezzanine, lifts and the direction.
Then read the Wikipedia passages for the construction and any statement that corrects the drawing (a station
"établie à fleur de sol" has short flights). `notes` says what was seen, `structure` what Wikipedia says.
`confidence`: high when the drawing and Wikipedia agree on the access, medium when only the drawing says it, low
when the line's platform is reached through a complex the drawing doesn't resolve (Châtelet, Bastille).

**Metres from flights** (`calibration.csv`, `scripts/depth_calibration.py`): where no document gives the depth,
depth = flights x 6 m. Calibrated on the old-network stations (not line 14) whose depth Wikipedia states and that
have a flight count: 9 stations, median 6.2 m per flight (2.8 to 11). At 6 m, 6 of their 9 access times are within
+-30%, median error 26%. The misses are atypical flights: a stairwell of short ones, or a few very long ones.
Stations converted from flights carry the same spread: about one in three beyond +-30%. Line 14's stations (deep boxes, a few long escalators) run 9-10 m per flight and are
documented in metres. `direction`: `down`, `up` (viaducts), or `level` (platform at street level, 0 flights).

**Which depth a station gets:** a document's (gpe.csv, rer_values.csv, wiki_values.csv not marked for review),
else an estimate from stated facts (`estimates.csv`), else Albert Guillaumes' 3D model of the complex
(`guillaumes_3d.csv`, below), else flights x 6 m. Pelleport and Saint-Fargeau (line 3bis),
7 short flights round a lift shaft, show why: at 6 m per flight they would be 48 m deep. The steps give 22 m
(`estimates.csv`), and the line's article states 19 to 25 m for them and Porte des Lilas (used, midpoint 22 m).

**This reading is manual.** It can be redone, not re-run: the inputs are pinned, the protocol above is the rule.
Reading drawings with exaggerated height, a second reader may differ by one flight at about half the stations
(the end hall's short flight). One flight is worth 10 to 20 s.

## Grand Paris Express: metres

**Documents** (newest first, `scripts/gpe_depth.py`, `DOCS`):
- SGP's station web pages, grandparisexpress.fr/ligne-…/gare-… (retrieved 2026-12-17 by
  `scripts/gpe_depth_pages.py`, 61 pages): "N mètres … C'est la profondeur des quais …" and similar sentences.
- SGP station leaflets ("fascicule", 2025): Nanterre La Folie, La Défense, Rueil - Suresnes Mont-Valérien.
- NGE, Webuild, Equans: press kit on the Line 15 West design-build contract, 30 May 2024.
- SGP: "Portfolio des gares", line 18, 2021 (on IDFM's site, behind a Cloudflare check: downloaded in a browser).
- SGP: "La Ligne 15 Sud", press kit, March 2017, one page per station.
- French Wikipedia, every station on SGP's list, unopened ones included (`scripts/depth_docs.py GPE`: "<name>
  (métro de Paris)", else Wikipedia's search, recorded; `wiki_values.csv`; second after SGP's pages): the infobox's
  `position = -20 m` and the text, the future tense being normal in an unopened station's article. Lines: the one the
  sentence names, else the station's lines on SGP's site. Stade de France 20 m, Parc des Expositions 14 m above the
  ground, La Courneuve Six Routes 20 m. Earlier: line 14's extension
  stations, and Saint-Denis Pleyel at 27 m for lines 14 to 17 ("Les six voies des lignes 14, 15, 16 et 17 sont
  situées au même niveau"). The renamed stations are mapped to SGP's names (Maison Blanche - Paris XIIIe,
  Saint-Ouen RER, Pont de Rungis, Kremlin-Bicêtre Hôpital, M.I.N. Porte de Thiais, Chevilly Trois Communes).

**Extraction.** Every page of every document is converted to text (`pdftotext -raw`, page by page) and searched
with the patterns in `PATTERNS` ("Profondeur des quais : 28 m", "PROFONDEUR DES QUAIS 20,1 m", "HAUTEUR DES QUAIS
10,4 m", "32 m DE PROFONDEUR", "25 mètres de profondeur de quai", "quais situés à 32 mètres de profondeur"). Each
match is a candidate (`gpe_values.csv`) with its document, page, exact quote and station. The station is: the
leaflet's own; in the 2017 press kit, the station whose chapter the page is in (its table of contents); elsewhere,
the station whose name the page writes as a heading in capitals; on a web page, the page's station. Names follow
SGP's station list (`gares_shp`, as in the scenarios), with the renamed stations mapped (Palaiseau = Polytechnique,
Orsay - Gif = Université Paris-Saclay, CEA Saint-Aubin = Christ de Saclay, Saint-Quentin Est = Guyancourt). The
line comes from the statement ("de la ligne 16") or the page's address (/ligne-15-est/…). Heights above the ground
(line 18's elevated stations, 17's Parc des Expositions) are negative.

**Choice.** One value per (line, station): the newest document that gives one. The others stay in `other_values`.

**Checks and disagreements.**
- Every value extracted from a PDF was compared with a reading of the page by hand: all agree.
- Bondy's page states "… la profondeur des quais en gare Nogent - Le Perreux" (24 m, Nogent's figure): flagged
  and left out, Bondy has no value.
- NGE's 2024 press kit is 4 to 5 m deeper than SGP's pages at all four stations it covers (Bécon 40/35,
  Bois-Colombes 32/28, Les Agnettes 32/28, Les Grésillons 27/23): probably the station box's floor, not the
  platform. SGP's figure is kept.
- Noisy - Champs, line 15: 13.5 m (SGP page, line 16 at 21 m) against 22 m (2017 press kit). The station leaflet's
  section shows platforms at −14.06 m and −21.81 m: the page is kept.
- Line 18 (2021 portfolio against the pages): Massy - Palaiseau 19.6/22, Satory 22/25, Versailles Chantiers 25/21.
  The pages are kept, design changes after 2021 are likely.
- Not found: Bondy (its page quotes Nogent's figure), Kremlin-Bicêtre Hôpital, M.I.N. Porte de Thiais, Chevilly
  Trois Communes, Aéroport d'Orly (open, their articles give no depth), CDG T2, CDG T4, Le Mesnil-Amelot. Earlier list: Aéroport d'Orly, Aéroport Charles de Gaulle, Le Mesnil-Amelot,
  Parc des Expositions (elevated, no height stated), Kremlin-Bicêtre Hôpital, Chevilly, L'Haÿ-les-Roses.

## RER: underground stations

**Which stations** (`rer_underground.csv`, `scripts/rer_underground.py`): an RER station is underground for a
line when more than half of that line's OpenStreetMap track within 80 m of the station (its route relations' ways,
clipped to the circle) is tagged `tunnel=yes`, `covered=yes`, or a negative `layer` or `level`. The OSM ways that
decide it are listed. This includes covered cuttings and stations under new-town centres (Cergy, Évry, Chessy):
the reading records how far down they are. 71 of 253 station-line pairs.

**Depths in metres** (`rer_values.csv`, `scripts/rer_depth.py`): documents that state a platform depth or the
street's and the platform's elevations, each with its own pattern (`DOCS`), page and quote.
- Châtelet - Les Halles, A/B/D: 22.5 m, five levels below the street. Autorité environnementale, avis délibéré
  n° Ae 2011-83 (8 February 2012), p. 4: "six niveaux, numérotés de 0 en surface (+35 NGF) jusqu'à -5 pour la
  salle des quais des lignes A, B et D du RER (+12,50 NGF)".
- Aimé Césaire, line 12: 22 m. RATP, press kit of the opening (31 May 2022), p. 5, "Zoom sur la station Aimé Césaire":
  "22 mètres de profondeur". The project's leaflet (STIF and RATP, 13 May 2015), p. 2, gives the same figure on its
  section of the station. Neither says what is measured, taken as the platform. The drawing's two flights gave 7 m.
- Mairie d'Aubervilliers, line 12: 20 m, the same leaflet, p. 2, on its section of the station.

**The old line 11** (`scripts/profile_depths.py`): the 1935 article on the line gives the street and the rail in metres at each of its twelve
stations. A depth is the street's level where IDFM's entrances to line 11 stand (their median: the street slopes by up to 4 m
along a station), less the rail's, less 1 m from the rail to the platform. Two checks on the reading: each rail level follows from the
printed slope and length before it, and no escalator of the article's table rises more than its station's depth.

**Flights of stairs**: the underground stations are read like the metro (Albert Guillaumes' drawings, French
Wikipedia "Gare de …" articles, `scripts/depth_docs.py <letter>`), into `line_<letter>.csv`.

## Wikipedia statements in metres

`scripts/wiki_depth.py` reads every cached article (one revision each) and keeps the sentences that state a depth
for platforms, tracks or the station ("Ses quais sont situés à une profondeur de 20 mètres"), or a height above the
ground for an elevated one (negative). Left out: any sentence about tunnels, shafts, works (diaphragm walls "jusqu'à 73 mètres", a tunnelling machine
"à près de 30 mètres"), footbridges, pylons. The infobox's `position = -N m` is read too. The line is the one the
sentence names first, else the article's only line, else the line its section heading names (a subsection inherits
its parent's: Mairie de Saint-Ouen, "Prolongement de la ligne 14" > "Structure"). Marked for review, not used as they stand: the future tense
(a project described in an existing station's article: a Grand Paris Express station, a 1900 plan), and sentences
giving several figures (comparisons: "détrônant Abbesses dont les quais sont situés à 36 mètres").

## Albert Guillaumes' 3D models

`scripts/guillaumes_3d.py` reads the 12 glTF models of Paris station complexes he publishes (17 stations: the Opéra -
Auber model covers six). They are in metres and, unlike his PNG drawings, not exaggerated vertically (Châtelet: the
RER 24 m below its entrances, 22.5 m documented). Each line's track is a long strip in its colour, matched to the
official line colours (GTFS) among the lines serving the station. Platform = rail + 1 m.

The street level cannot be read from the models: in an exploded view the entrances rise to their labels, so their
tops differ (Châtelet 3, 2, 1, -1) and the halls below gather more pieces than the street. So only the height
differences between lines are used, anchored on one line per model: a documented depth (Châtelet: the RER, Ae
2011-83), else the model's shallowest metro line at its flights x 6 m. One colour match is excluded by hand, with its
reason (`NOT_TRACKS`: Auber, "line 9" strips at the entrances' level).

Results that differ from the flight counts: Trocadéro line 9 24 m (flights: 12), République line 3 20.5 (12), Nation
line 9 19 (12), Pasteur line 12 19 (12); the deep RER: Étoile A 32 m, Nation A 31, Auber A 32.5, Haussmann E 31.5.
Châtelet's shallow lines come out shallower than their flights (line 1 5.5 m, line 7 3.5).

## Câble C1

The five stations are above ground: the cabins board inside the station building. OSM gives two building heights
from the planning permits (Villa Nova 8.3 m, La Végétale 7.5 m: upper bounds on the boarding height, not the
boarding height) and Pointe du Lac at `layer=2`. Wikipedia has an article for Limeil-Brévannes only, and no height;
IDFM's pages on the line are behind a Cloudflare check. Boarding height: to settle (one flight up, by the 5 m per
flight rule, is consistent with both buildings).

## OpenStreetMap cross-check

`scripts/osm_platform_levels.py`: each OSM platform gets its lines from the route relations it belongs to, its own
`route_ref`, or the lines whose tracks pass within 12 m at the same level. For each documented station, the levels
of the line's platforms within 250 m. Within a station, the deeper line should have the lower level. Limits: about
2,100 platforms in Île-de-France, half with a level, and no unopened line, so only the open network can be
checked. First result: Charles de Gaulle - Étoile, line 1 (2 flights) at level −2, line 2 (3 flights) at −3,
agrees.

## Reproduce

```
uv run python scripts/depth_docs.py <line>        # Wikipedia articles and drawings, passages to read
uv run python scripts/bdtopo_depth.py             # viaduct heights (needs data/raw/bdtopo/D075.7z)
uv run python scripts/gpe_depth_pages.py          # SGP station pages and leaflets
uv run python scripts/gpe_depth.py                # gpe_values.csv, gpe.csv
uv run python scripts/rer_underground.py          # rer_underground.csv
uv run python scripts/rer_depth.py                # rer_values.csv
uv run python scripts/profile_depths.py           # the old line 11, in estimates.csv
uv run python scripts/wiki_depth.py               # wiki_values.csv (after depth_docs.py for every line)
uv run python scripts/cable_stations.py           # cable_c1.csv
uv run python scripts/guillaumes_3d.py            # guillaumes_3d.csv (after the line tables and wiki_values.csv)
uv run python scripts/osm_platform_levels.py --refresh
uv run python scripts/depth_manifest.py           # documents.csv
```

The SGP line 18 portfolio has to be downloaded in a browser (URL in `documents.csv`) into
`Bibliography/` (any folder), under the name `SGP_PORTFOLIO-DES-GARES L18_2021.pdf`.

## Licences and reuse

- Wikipedia: CC BY-SA 4.0. The tables cite revisions and paraphrase, they don't copy articles.
- Albert Guillaumes' drawings: "© Albert Guillaumes", no licence. Consulted and credited, never republished. The
  tables record only facts read from them (counts of flights).
- SGP documents and pages, NGE's press kit: figures quoted with their source.
- IGN BD TOPO: Licence Ouverte 2.0.
- OpenStreetMap: ODbL.
