# Corrections to IDFM's feed

Tables of sourced corrections, applied by `src/idf_transit/corrections.py` (`build(src, dst)`) to a copy of IDFM's
GTFS: the corrected feed. R5 and the Rust engine both read the corrected file. Every row says where it comes from.

Not used by the model yet: it switches to the corrected feed once, with the transfer rule (NOTES.md, 2026-12-17),
after a preregistration and one rebuild of all networks.

## map_day.csv

The day of the map, where the maintainer chose one (holidays, a strike): the download it is chosen from, the day used, the reason and its source.
It is kept for every later download until another row, so that a nightly rebuild compares the same day (the maintainer, 2026-12-27: "keep the
day, I'll confirm the next Tuesday"). Before the first row: the download day itself, or the nearest weekday on a weekend.
Added by hand, on the maintainer's decision (NOTES.md 2026-12-26).

## entrances.csv

Entrances that IDFM lists in its Accès dataset (data.iledefrance-mobilites.fr, `acces`, `relations-acces`) but
that its feed doesn't connect to a station's stop. Each row adds an entrance -> stop pathway timed by IDFM's own
rule, measured on the feed: length = straight line x 1.200, time = length / 0.947 m/s (the medians of IDFM's
5,435 pathways). No depth, as in IDFM's own pathways.

- Châtelet - Les Halles (RER A, B, D): the feed connects 3 entrances (Forum - Porte Lescot, Porte Berger,
  Porte Marguerite de Navarre). The Forum's 5 other entrances (Portes Rambuteau, Saint-Eustache, du Jour, du
  Louvre, du Pont Neuf) are linked by IDFM to Les Halles (line 4) only, but lead through the Forum's levels to the
  RER exchange hall (Albert Guillaumes' drawing of the station). Rue Montorgueil serves line 4's north end only:
  not added.

- Pereire - Levallois (RER C): the « pl. du Maréchal Juin » entrance (accid 50147858) is the door of the RER C
  station building (Street View, the user, 2026-12-21). IDFM's Accès dataset links it to Pereire (line 3), 355 m
  away, and its feed has no pathway to the RER C platform about 25 m away. Added to the RER C platform. Its links
  to line 3 are removed (entrance_links_removed.csv).

## lidar_access.csv

Entrance -> stop access times the user updated, one way at a time, from station heights measured in IGN's LiDAR HD
and validated in 3D (ticket #58, `lidar_review.py`, results/lidar/README.md). Each row: the entrance, the stop point,
the way (`in` to the platform, `out` to the street), the metres the way climbs and descends (`vertical_m`), its ups,
downs and difference, how it was measured (`path` along OSM's footways, else the direct difference), the station, the
platform, the flight's date and the measure's time (the measure: results/lidar/<station>.json). The pathway's time is
its station walk plus 4 s per metre of `vertical_m`, the other way keeping the depth's time: a two-way pathway becomes
two one-way ones (`lidar_pathways`).

## entrance_links_removed.csv

Entrance -> stop pathways of IDFM's feed that lead nowhere real, removed in both directions before anything else is
timed. Each row names the pair, its source and why.

- Pereire (line 3): the RER C building's door (accid 50147858) linked to line 3's platforms (353-356 m), see
  entrances.csv. Line 3 has its own « pl. du Maréchal Juin » entrance (accid 50147887).

## platform_shifts.csv

Stop points that IDFM places too far along their own track. The model lays a platform around the stop point, so a
misplaced point gives every entrance the wrong walk. Each row slides one stop's platform along its track by a number of train
lengths (`train_lengths`, corrections/train_lengths.csv) towards the `west` or the `east` (`station_platforms.shifts`). IDFM's point itself stays where it
is in the feed. By hand, on the maintainer's decision only.

- Villiers (lines 2 and 3): one train length west (NOTES.md 2026-12-27).

## osm_walk_islands.txt, osm_walk_stepfree_islands.txt

OSM way ids the cleaned OSM extracts leave out: walkable ways with no walkable link to the rest of the network
(rail yards, estates whose exits are tagged private), found by `idf-transit network --find-islands` on the
snapshot's extract (`network.find_islands`, `step_free` for the wheelchair network). In the repository so that a
clone builds the same network (2026-12-18: they were in `data/processed/`, which a clone doesn't have).

## as_run.csv

Not a correction of the feed: per line and operator, by how much its gaps (`gaps`) and rides (`ride`) are multiplied on the network
"as it really runs" (`src/idf_transit/as_run.py`, ticket #65). `days`: the days recorded from PRIM's live feed it was read
from, each line brought to its published punctuality (`results/idfm_punctuality.json`). Written by `scripts/disturbed_network.py`, not by hand. A line that isn't in it runs as planned (too few trips to
measure, or no difference), except the new Grand Paris Express lines, which take the mean of lines 1, 4 and 14.

## rer_e_2027.csv

The RER E's trains to Mantes-la-Jolie from 28 February 2027: trains an hour, stops and hours by kind of train and direction.
Not a correction of today's feed: it is read by `src/idf_transit/rer_e.py` for the networks from 2027 on (ticket #73).
The rows of the 2030 timetable (six trains an hour at the peaks) are for the 2031 network: their stops are an assumption.
Written by `scripts/rer_e_sources.py` from IDFM's line J committee of 2026-06-26 (pages 30 to 32) and line E committee of
2026-06-24 (page 15).

## new_stops.csv

Stations opened on existing lines beside a Grand Paris Express one: the lines that stop there, the year, the seconds a train loses, each with its document,
page and quote. Not a correction of today's feed: it is read by `src/idf_transit/new_stops.py` for the networks from that year on (NOTES.md 2026-12-30).
Villiers - Champigny - Bry, on the RER E and line P, for the 2031 network. Written by `scripts/new_stop_sources.py`.
