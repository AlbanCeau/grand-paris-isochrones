# Heights read in IGN's LiDAR HD

**Closed on 2026-12-21** (ticket #58): depth barely changes what one reaches (NOTES.md, 2026-12-21), so the station
depths stay a model input as they are. The button and its window are off the station pages (the user, the same day).
The command below still measures a station and writes its 3D view. The tags « mesurée » and « estimée », and the
three validated stations' tables, stay on the pages.

Platforms, the difference in height between each entrance and each platform, bridges, underpasses and stairs, measured
in IGN's airborne laser survey (ticket #58), for stations with a platform in the open air. The user checks each station
in 3D and validates or rejects it. The model doesn't use these values.

**On the local server** (until ticket #58 closed), a station page with a platform in the open air had a button, « Mesurer et voir en 3D ». The
first click downloads the point clouds and measures the station (10 to 40 s), then opens the 3D view with the table of
differences, « Valider » and « Rejeter ». A validated station is tagged « mesurée » and its page shows the table. Every
other station is « estimée ». Same thing by hand:

```
uv run python scripts/lidar_heights.py fontenay-le-fleury
```

| File | What |
|---|---|
| `review.csv` | the user's verdict on each station (`oui`, `non`), remark, date, flight date and tiles |
| `<station>.json` | a judged station's measures, as they were when judged (and Fontenay-le-Fleury's, the first trial) |
| `platform_marks.csv` | what the user marked in the 3D view: platform heights (station, platform, the point clicked in Lambert-93 x and y, its NGF height, date; the first marks of 2026-12-21 have no platform and go to the nearest one), underpass floors (`kind` = `underpass`), and the trains a platform serves (`kind` = `direction`, `value`: the directions' keys) |
| `../../corrections/lidar_access.csv` | the access times the user updated from validated measures, each way (below) |
| `tiles.csv` | every tile read: IGN's URL, size, SHA-256, points, flight and edition dates, date retrieved |
| `data/cache/lidar/` (not in git) | `stations/`: each station's latest measures and 3D view (5 to 15 MB each), `tiles/`: the point clouds, 10 GB at most, the least recently used deleted first, `osm-…/`: the OpenStreetMap extract indexed by place |

**The point clouds aren't all kept.** The stations need more than 525 tiles of 100 to 200 MB. A tile is checked against
the hash in `tiles.csv` each time it is read. If IGN republishes it, the hash differs and the measure stops instead of
giving other heights.

## Source

Nuages de points LiDAR HD, IGN, Licence Ouverte 2.0. Tiles of 1 km, Lambert-93, NGF-IGN69 altitudes, found through
IGN's index (WFS layer `IGNF_LIDAR-HD_METADONNEE:metadata`, field `url_npl`). Accuracy, from the product's description
(DC_LiDAR_HD_1-0.pdf, version 1.0, July 2026, page 24,
https://data.geopf.fr/annexes/ressources/documentation/DC_LiDAR_HD_1-0.pdf, SHA-256 `bd9cfabe…36c35c`): the RMSE must
not exceed "50 cm en planimétrie" and "10 cm en altimétrie", with larger local differences possible.

## Which stations

A platform is in the open air when at least half of the generated platform runs on an OpenStreetMap track that isn't
tagged as a tunnel or covered: 648 of the 980 stations have one. A cutting counts as open air. In a station with both,
only the platforms in the open air are measured. Stations without an OSM track (the Câble C1, those outside the
extract) have no button.

## Method

OpenStreetMap says where things are, the laser how high they are.

- **Platform**: ground and bridge deck points inside OSM's platform, 1.9 to 4 m from its track's axis, fitted with a
  smooth slope. Pieces that touch are one platform. Where OSM draws only a line, or nothing, the strip beside the
  generated platform's track, if it stands at a platform's height.
- **A platform must stand** 0.3 to 1.4 m above its rails (trams: 0.12 to 0.6 m), else it is listed as not measured.
- **Under a roof** the surface isn't seen: rails + 1 m (the project's rule, results/depth/README.md), said in the
  table. Not measured when the rails aren't seen either.
- **Rails**: 90th percentile of the points on the two rails, every 10 m.
- **Footways and stairs**: median of the ground points within 75 cm of OSM's line, every metre. A spot whose points
  spread more than 1 m (a wall, a tunnel's mouth) is left out. What the laser doesn't see (an underpass, a hall) gets a
  steady slope between the two ends it sees.
- **Between an entrance and a platform**: IDFM's entrance is put on the nearest footway, within 15 m. The difference is
  the platform's height less the entrance's, the opposite when leaving. Where OSM has a continuous way, its ups and
  downs too, those under 30 cm left out.
- **A way isn't given** (only the direct difference) when OSM has none, when it is longer than 3 times the straight line
  plus 60 m, or when it can't be trusted: an underpass that would lie less than 1.9 m under the ground above it, or a
  stair that doesn't rise. Its stairs are then under a roof, and the laser missed them.
- **A height given by hand**: a right click on a point of the 3D view, without moving (or Ctrl and click), opens « La
  hauteur du quai est ici », with the station's platforms: the measured ones, and those the laser doesn't see (under a
  roof, built after the flight), drawn by OSM or along the generated platform. The platform keeps its place. It takes
  the height clicked where it was clicked, sloping along it like its measured surface, else its rails, else flat, and
  the differences and the ways' ups and downs follow. Nothing is measured again: the measure keeps each platform's
  base height along it and each way's profile. One height a platform. A right click near it takes it back.
- **An underpass marked by hand**: « Le sol du passage souterrain est ici », on the right click, gives the height of an
  underpass's floor (where the laser sees it, at a mouth). An access whose way the laser doesn't see all of, and whose
  straight line from the entrance to the nearest point of the platform crosses a track in the open air, then goes down
  to that floor and up again: the climb counts both, twice the depth when the two ends are level. With several marks,
  the one nearest the middle of that line. A floor above either end changes nothing. Ways the laser sees whole keep
  their own ups and downs.
- **Which trains leave from each platform** (RER and Transilien, where IDFM has one stop point for both directions;
  metro and tram stop points are one a direction already): each line's two directions, named after IDFM's termini on
  the line's route that lie on each side, else the next station. Guessed from the running side: trains run on the left
  on the SNCF's lines, so a platform with every track within 15 m on its right serves the way it faces, every track on
  its left the other way, tracks on both sides (an island) both. Not guessed for lines A and B (on the right in places)
  nor for a platform without a track beside it in the open air: « sens à préciser ». The right click on a platform
  sets it (« départs »), or brings back the guess. The model keeps one access time per stop point for both
  directions: this is shown, not used. It isn't part of what a verdict is about.
- **Bridges**: the top of the deck above the rail or path under it, read from ground points at the nearest spots seen
  on each side (`gap_m` between them). **Underpasses**: the rails above the floor, at the crossing.

## Access times, each way

Once the user has validated a station, each cell of the window's table (an entrance, a platform, entering or leaving)
shows the access time stored in the model and the one the measure gives, with a button to update it. The walk stays the
model's (the station walk to the generated platform). The vertical part becomes 4 s per metre the measured way climbs
and descends, or per metre of the direct difference where the way isn't known (the project's rule, 4 s a metre up or
down). The update goes to `corrections/lidar_access.csv`, one row per entrance, stop point and way, with the station,
the platform, the flight's date and the measure's time (the measure is the one kept in `results/lidar/<station>.json`).
A stop point served by several platforms (one IDFM point for both directions of an RER or Transilien line) takes the
last platform updated.

The corrected feed reads the table when it is built (`corrections.lidar_pathways`): a pathway updated in one way at
least becomes two one-way pathways, each with its own time. So the times enter the model with the next version of the
corrected feed (`corrections.VERSION`), and the station pages show them after it.

## Limits

- The flights read so far are from 2022 and 2023. A line opened since has no platform in it, and works done since don't
  show. The window gives the flight's date.
- IDFM's entrance points are flat and can be a few metres off: near an underpass's mouth, the footway decides the level.
- Trams have few entrances in IDFM's data: most are placed at the platform itself.
- A bridge's height is to the top of its deck, not the headroom. With a large `gap_m` on sloping ground it is rough (≈).
- Lines 2 and 6: platforms are often under a roof, and some viaduct stations can't be measured at all.
- Underground platforms: nothing.
