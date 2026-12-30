# Isochrones Grand Paris Express

This repo reproduces the maps one can find at transports.albanceau.com. Long story short, I was asking myself a few questions about the impact of the Grand Paris Express networks, wanted to be able to run my own little accessibility studies, had a few interrogations about mutual access (the area defined as mutually reachable pairs in a region), and had also noticed interactive isochrone tools for Paris were pretty limited, with no buses, walking assumed to be on a straight line, and did not include future transit projects.

This led me to start on this thing, and it has gotten quite a bit more ambitious than what I first expected. This repo exists so anyone can verify the results on my website, and also because I wanted the optimized R5 port that was built for it to be useable by anyone who needs to run region scale access studies on a budget.

## Setup

You need [uv](https://docs.astral.sh/uv/) and [rustup](https://rustup.rs). From the root of the repo:

```sh
uv sync                              # installs everything and compiles the engine
uv run idf-transit isochrones-live   # downloads the data (~900 MB), builds the networks, opens the map
```

This builds today's network and the 2031 one, then serves the map on http://127.0.0.1:8777. The other networks are built when first chosen in the map's menu. Steps already done are skipped.

Or step by step, for today's network only:

```sh
uv run idf-transit download    # the data, into data/raw/ (--latest: today's data from each source)
uv run idf-transit prepare     # the 200 m grid and the map layers
uv run idf-transit bundle      # today's network
uv run idf-transit live        # the map
```

To build another network, name it before the command:

```sh
uv run idf-transit --scenario gpe2031 bundle
```

The networks are `current`, `gpe2027`, `gpe2029` and `gpe2031`. Add `-stepfree` for the step-free version, for example `gpe2031-stepfree`.

## The live map

![The live map, with the isochrone following the cursor from the north of Paris to the centre and the west](/docs/images/isochrones.webp)

*Moving the starting point in real time. In the north of Paris, crossing the Gare du Nord tracks changes the number of residents within an hour by a million, because no street crosses them for 1.8 km.*

`uv run idf-transit live` serves the same map as transports.albanceau.com, on http://127.0.0.1:8777. The buttons at the top left choose the network, and the menu at the top right what the map shows:

- **Isochrones:** click anywhere, or search for an address under "Departure", to see how far one can go. The slider sets the time, from 15 minutes to 2 hours, and the panel counts the inhabitants and jobs within it.
- **Access: residents** and **Access: jobs:** how many can be reached from each point of the region within a given time, or how long it takes to reach a given number of them.
- **The one-hour city:** the largest population who can all reach each other within an hour, or within 45, 75 or 90 minutes.

The last three need the full matrices: until these are computed, the map gives the command to run instead (see below).

With a future network, the arrows on each side of the colour scale switch to the comparison with today's. "Parameters" is where to turn on the step-free network, choose to leave at random or timed to the timetable, colour the map by the last line taken, or remove a mode, such as buses, from the isochrone.

Right click on a destination (long press on a phone) and choose "Show the detail" to see the trips behind its travel time, departure by departure. The "Share" buttons copy a link to the map as it is shown, or save it as an image.

## Isochrones

There are three ways to compute one, once the network is built.

On the live map, by clicking anywhere:

```sh
uv run idf-transit live        # http://127.0.0.1:8777
```

From the terminal, with the coordinates of the starting point:

```sh
uv run idf-transit isochrone --lat 48.8620 --lon 2.3462 --name "Châtelet"
uv run idf-transit --scenario gpe2031 isochrone --lat 48.8620 --lon 2.3462 --time 18:00 --thresholds 30,45,60
```

This prints the inhabitants and jobs within each time, and writes to `outputs/isochrones/` a map (`.html`), the outlines (`.geojson`) and the time to every tile (`.travel_times.parquet`).

From Python, in a script or a notebook run with `uv run`:

```python
from idf_transit import settings
from idf_transit.isochrones import isochrone_polygons, reach_curve, travel_time_matrix, travel_times

settings.activate("gpe2031")                         # the network, before the first query (default: current)

chatelet = (48.8620, 2.3462)
times = travel_times(chatelet)                       # minutes to every tile, a GeoDataFrame
bands = isochrone_polygons(times, [15, 30, 45, 60])  # the outlines
curve = reach_curve(times)                           # inhabitants and jobs within 5, 10, ... 120 minutes

minutes = travel_time_matrix([chatelet, (48.8925, 2.2380)])  # several points at once, one row each
```

Isochrones are computed for 200 m square tiles, on the same grid INSEE uses for its Filosofi data. For each stop within 2 km of a tile, the walk to the tile is the median walk to sample points inside it, spaced 25 m apart and close to a street. Points that can't be reached count as infinitely far, so a stop only serves a tile if at least half of its points can be reached from it. The time to the tile is that of the best stop: arrival at the stop, plus this median walk. Walks follow the pedestrian network, and start from the station's exits where these are known. If walking all the way is faster, that time is used instead, measured to the centre of the tile.

Resolution can be adjusted, from the 200m default all the way down to 10m, but such fine grids are only practical in interactive modes, to recompute isochrones into zoomed in areas. I don't recommend attempting to compute a full region wide isochrone below a 100m cell size. 

## Point to point trips

![The live map with the list of the fastest trips from Châtelet to Meudon, one per departure minute](/docs/images/trip-detail.webp)

*From Châtelet to Meudon: the fastest trip for each minute of departure, on the live map.*

The details of a trip can be extracted from Python, on any network already built. A trip starts from an exact point and ends at a 200 m tile.

```python
import datetime as dt

import numpy as np

from idf_transit import bundle

network = bundle.load("current")                           # or gpe2031, etc.
leaving = dt.datetime.combine(network.day, dt.time(8, 0))  # the network's day, at 8:00
start, end = (48.7905, 2.4553), (48.8925, 2.2380)          # Créteil, La Défense

# the tile closest to the destination
lat, lon = network.centres()
tile = int(np.argmin((lat - end[0]) ** 2 + ((lon - end[1]) * np.cos(np.radians(end[0]))) ** 2))

trip = network.route_answer(*start, leaving, tile)
every = network.detail(*start, leaving, tile)
timed = network.detail(*start, leaving, tile, timed=True)

shown = next(t for t in every if t.get("map"))
walks = network.detail_walks(*start, tile, shown["legs"])
```

- `route_answer` returns the trip shown on the map, the one with the median time over the hour: its length in `minutes`, its `departure`, and its `legs`. Each leg has the `line`, the stops (`from`, `to`), the times (`board`, `alight`), and the seconds spent walking to the stop, waiting and riding (`walk_s`, `wait_s`, `ride_s`). `egress_s` is the last walk, in seconds. If the tile can't be reached, `minutes` is `None`.
- `detail` returns the fastest trip for each departure minute of the hour, the latest departure first. The one shown on the map is marked with `map`.
- `detail` with `timed=True` returns the trips of the timed rider instead.
- `detail_walks` returns the path and duration of the walks to the first stop and from the last one (`access`, `egress`), with the time in the street and in the station (`street_s`, `station_s`), and the position of each stop.

## Walking limits

There's a 30 minutes walking cap, here for performance and also as an assumption of the model: a traveler will simply not take a trip if it includes a more than 30 minutes walk at some point. This is adjustable as a parameter, at the cost of slower searches (the 30 minutes cap prevents the walk search from propagating to the whole Île-de-France pedestrian network). Trips made entirely on foot have no cap.

## Stations, access times and transfers

Access times are computed by taking the straight line distance from an entrance to the nearest point of the platform to be reached, multiplied by √2 to account for detours inside, assuming the same walking speed as on the street. A penalty is also applied by depth, corresponding to 4 seconds per vertical meter, scaling linearly with walking speed to account for the fact faster walkers also tend to be faster up and down stairs. While boarding, I assume anyone who has reached the platform can then board a train after 10 seconds, while alighting passengers are supposed to walk half the length of the platform, accounting for the fact exits may be located anywhere along the platform.

Île-de-France Mobilités only reports single points for every stop, not platforms, which leads to some fudge in terms of exact access and transfers. I have tried to make stops more realistic, at least for currently operating stations, by taking stopping points and reconstructing platforms using marked railways on OpenStreetMap. Platforms are reconstructed assuming the marked stop point sits at its midpoint, and setting its length based on the length of the longest train serving it. This is of course hypothetical, and platforms on line 7bis come out at 62 meters, while the real ones are 75 meters in length. This is on purpose, the idea there being to count the part of the actual platform where one can actually board a train in seconds. Platform depths are also approximated, since there isn't a single authoritative source on them. They are thus set by hypothesis, from engineering documents where I was able to locate them, or from automated analysis of Albert Guillaumes' drawings. I hope to be able to refine the estimates in the future, but that requires checking every single platform in the network. This is a long, manual process on the 1,380 platforms not at street level in the 2031 network, across 773 stations. Depths are visible interactively by going to /stations in the web server. 

## Transfer times

Transfer times are derived in much the same way as access times are. A transfer counts a walk along half the length of a platform, the depth difference between the two transfer platforms, counted as at least 8 meters, and the straight line distance between the closest points of the two platforms. 

## Walking speed

Default is 4.8 km/h, it's an adjustable parameter in the model.

## Access matrices, reach curves and the one hour city

This repo is built for fast isochrones, to allow for fast and efficient computation of full reach curves for every single point of the region. This requires full everywhere-to-everywhere travel time matrices, i.e. one full isochrone per tile in the region. The matrices use both the CPU and the GPU. The CPU first computes every pair in a single pass over the timetable, then the GPU computes again the few pairs where this pass isn't certain to give the exact minute, plus 1,000 random tiles as a check. The GPU part takes 20 of the 48 minutes below. The networks are built on the CPU, and the search for the one hour cities runs almost entirely on it. All this will still keep a machine busy for a while. A CPU only fallback is available, at the cost of longer compute, which I haven't measured.

I run all my computations on a base model M1 Mac mini (2020, 8 GB of memory), with two threads. For the eight networks, it takes about 1 h 10:

| Step | Eight networks | Each |
|---|---|---|
| Building the networks | 10 min | 1 to 2 min |
| Matrices and reach curves | 48 min | 4 to 10 min |
| One hour cities, for 45, 60, 75 and 90 minutes | 14 min | 1 to 2 min |

This leaves out the download and the 200 m grid, which are only done once. With the station pages, the website and all the checks, the total is just under two hours. Anything recent that people actually run compute tasks on should do better, unless memory bandwidth gets in the way: I have only measured it on Apple chips.

Full matrices for the eight networks in this repo take up 5GB, but computation requires 17GB of available disk space on top of this for temporary files. RAM wise, each thread takes up around 2GB of memory, and the default value is 2, to accommodate even low spec machines. 

## One-hour city

The one hour city is one of the first things that pushed me to start on this project. The fifteen minutes city has been a prominent part of urban planning policy for over a decade now, but the one hour city is, in my opinion, the one we really inhabit. This is however a bit of a difficult problem to pin down, since the problem is fundamentally degenerate: all the pairs of points within x time of each other is really of infinite size. This degeneracy is lifted by taking the maximum weight clique, i.e. the set of mutually reachable tiles containing the highest population. 

![Map of the 2031 one-hour city, with the tiles that miss it by 1 to 15 minutes](/docs/images/one-hour-city.webp)

*The one-hour city on the 2031 network, in green. In orange, the places that miss it by 15 minutes or less.*

To launch the computation of the matrices only, use 

```sh
uv run idf-transit --scenario gpe2031 allpairs              # one network, built first if needed
uv run idf-transit --scenario gpe2031 --workers 4 allpairs  # with 4 threads
```

The reach curves, by population and by jobs, are computed by the same command. To read both from Python:

```python
from idf_transit import allpairs
from idf_transit.census import load_grid

matrix = allpairs.Matrix.open("gpe2031")
tiles = load_grid().iloc[allpairs.cells()]  # the tiles, in the order of the matrix

minutes = matrix.m[0]                       # from the first tile to all the others, 255 when out of reach
inhabitants, jobs = matrix.reach[0]         # reached from it in under 1, 2, ... 120 minutes
in_45_min = matrix.reach[:, 0, 45 - 1]      # inhabitants reached in under 45 minutes, from every tile
```

And the one hour city with 

```sh
uv run python scripts/one_hour_city.py --scenario gpe2031                        # 60 minutes
uv run python scripts/one_hour_city.py --scenario gpe2031 --minutes 45 60 75 90  # several durations
```

For a full run, with one hour cities, inhabitants and jobs reach curves and mutually accessible city, use 

```sh
uv run idf-transit --scenario gpe2031 access-maps           # one network, asks before starting

for n in current gpe2027 gpe2029 gpe2031; do                # all eight
  uv run idf-transit --scenario $n access-maps --yes
  uv run idf-transit --scenario $n-stepfree access-maps --yes
done
```

The matrix and the curves of a network are written to `data/cache/allpairs/<id>/`. The id comes from the network and its settings, and `allpairs` prints the folder at the end:

| File | Content |
|---|---|
| `matrix.u8z` | the travel times in minutes, compressed |
| `reach.f32` | the reach curves of the tiles with inhabitants or jobs |
| `reach_neighbours.f32`, `reach_rail.f32`, `reach_petite_couronne.f32` | the same for empty tiles: next to the others, near a station, elsewhere in Paris and the petite couronne |
| `settings.json` | the network and settings used |
| `done_rows.npy`, `reach_done.npy`, etc. | what has been computed so far |

Matrices and timetables are compressed on disk, without any loss: the eight matrices take about 4 GB instead of 51. To store everything uncompressed, for use with other tools, add `--uncompressed` or set `IDF_PACK=0`:

```sh
uv run idf-transit --scenario gpe2031 --uncompressed allpairs
```

The matrix is then `matrix.u8`, one byte per pair, row after row.

The one hour city is written to `outputs/onehour/` for today's network and `outputs/onehour/<network>/` for the others, with a subfolder for other durations (`45min/`, `75min/`, `90min/`):

| File | Content |
|---|---|
| `cells.csv` | every tile with inhabitants or jobs, whether it is in the city (`in_set`), and by how many minutes it just misses it (`minutes_short`) |
| `runs.csv` | each search, its starting station and what it found |
| `summary.json` | the totals: inhabitants, jobs, tiles, settings |

It uses a greedy algorithm to find the pairs, and is for now the least well validated part of this repo, while all travel times are checked against R5. 

## Step-free networks (wheelchair)

The step free network uses Île-de-France Mobilités' own tags for stops. A wheelchair user, who can use the full OpenStreetMap pedestrian network at the modelled walking speed, but cannot use stairs, is the reference step free user. Metro and train stations are retained in the step free network if marked as wheelchair accessible in the Île-de-France Mobilités data. Tram stops always are, and bus stops are unless marked as not accessible.

## Grand Paris Express scenarios

For now, the scenarios count the Grand Paris Express new lines: 15, 16, 17 and 18, plus the new RER E extension to Mantes-la-Jolie. 

![Map of the minutes gained from Villejuif on the 2031 network](/docs/images/gain-2031.webp)

*Minutes gained from Villejuif on the 2031 network, against today's, for the places within an hour.*

### End of 2027

At the end of 2027, the RER E extension, the line 15 south (Pont de Sèvres - Noisy-Champs) and line 18, from Aéroport d'Orly to CEA Saint-Aubin, have entered service. On the time window used to evaluate access, which matches the 8:00-8:59 default for computing isochrones, line 15 has 20 trains per hour in each direction, and the new RER E segment from Nanterre-La Folie to Mantes-la-Jolie gets 3 eastbound and two westbound trains per hour. Line 18 gets 15 trains per hour.

### End of 2029

Lines 16 (Saint-Denis Pleyel - Noisy-Champs) and 17 (Saint-Denis Pleyel - Parc des Expositions) have entered service at this point, with 15 trains per hour in both directions on each line, and 30 on the common trunk between Saint-Denis Pleyel and Le Bourget RER, where both lines share the same tracks. RER E keeps the same frequency.

### 2031 

The west and east sections of line 15 have opened, which makes it a full ring, line 17 goes on to Le Mesnil-Amelot and line 18 to Versailles Chantiers, and eastbound, RER E gets 6 trains per hour, with the same 2 as before westbound. A new infill station is also built at Bry-Villiers-Champigny, where RER E and Transilien P trains stop with a change to line 15.

## Testing

There are about 1,400 tests, in three levels, depending on what is already on the machine:

```sh
uv run pytest -m "not jvm and not data"  # right after the setup, without any data (about a minute)
uv run pytest -m "not jvm"               # once the data is downloaded and the networks are built (about 12 minutes)
uv run pytest -m jvm                     # against R5 itself: needs Java 21 and about 10 GB of memory (about 7 minutes)
```

The first two were timed on an M1 Mac mini with 8 GB of memory, with every network and matrix built for the second, and the last one on an M4 Pro laptop.

A test that needs data or a network that isn't there is skipped, so the number of skipped tests tells how much was left out. The Rust engine has its own tests on top of these:

```sh
cd rust/idf_raptor && cargo test --release --lib
```

### Against R5

The reference is Conveyal R5 v7.5.1. The comparison is made with R5's own rules, since this repo adds its own on top for stations, transfers and walks. These have their own tests, but no reference implementation to compare them with.

```sh
uv run pytest tests/test_parity.py       # small networks built to be difficult (about 10 s)
```

This compares the engine with the answers R5 gave on these networks, which are stored in the repo, so neither Java nor any data is needed. On the real region, `scripts/parity_region.py` draws origins, departure times, modes and walking limits at random, and compares the travel times to every tile. For 1.24 billion reachable pairs tested, on the current, 2029 and 2031 networks, the results have come out identical to the minute. Pairs that are out of reach for both engines are not counted.

### Against Île-de-France Mobilités' journey planner

```sh
uv run idf-transit compare-prim --trips 100
```

This draws random trips on today's network, and sets the travel times of the model beside those of the official journey planner. It needs a free [PRIM](https://prim.iledefrance-mobilites.fr) key, written as `PRIM_API_KEY=...` in a `.env` file at the root of the repo, and makes one request per trip. The planner has its own walks and margins at each change, so a gap shows where to look, not which one is wrong.

## The engine

The engine is a Rust and GPU R5 port, optimized for this specific regional access workload. I used it as a reference implementation, and, seeing how slow everything was, set out to optimize its run time to be able to produce full matrices in a reasonable timeframe locally. The method used there essentially boils down to "Hey Claude, take this Java tool and optimize the bits that currently take the most time, in Rust", although I did spend around a day on it, all told. Treat it as a targeted rewrite of the original R5 functions, with a GPU port for region wide access studies. The results are byte identical to R5 for every test vector I threw at it, and I would guess it's not very hard to reoptimize the same functions, or other ones for different jobs using code generation agents. From profiling the current engine, another 2.5x improvement in speed seems to be possible.

### Rider behaviour

Two riders are modeled here. One leaves whenever, but they know schedules and travel times exactly, can time their walk to the second, and will ride whatever combination gets them to their destination the fastest. This is somewhat unrealistic, because this rider would accept two additional transfers if it allows them to gain a single minute. For under 45 minutes trips, they may use up to 7 different vehicles, which I doubt anybody would attempt in real life, albeit in rare cases. I may build a more realistic untimed rider in the future. For now, these trip times may be taken as the theoretically absolute fastest trip possible for any departure minute, given the timetable and a rider who only cares about travel time, and discounts waiting, transfers and their general comfort absolutely.

The second rider is the timed one. They have an itinerary that matches the official transit routing tool (the rules derived through the PRIM API), shows up at the station with some margin (up to 3 minutes before departure for a headway of 15 minutes or more), and then will take whatever series of vehicles gets them to their planned destination stop (in the case of a one seat ride) or to the next stop of their itinerary in the case of a linked trip.

In the metro core of Paris, with frequent subway service, timing a departure doesn't matter, while it does pay back for suburban riders on infrequent RER or Transilien riders.

## Related work

The use of the concept of cliques applied to urban transport isn't new, although representing the maximum weight clique on a map is, as far as I know, only done by me (it requires fast routing and pruning algorithms, and has only become practical as a sort of throwaway question with the rise of code generation tools that can brutally optimize routing and pruning algorithms for very specific workloads with minimal human input). However, I have seen this concept used by [Šfiligoj et al. 2026](https://doi.org/10.1038/s41598-026-35542-1) for metro stations. [Biazzo et al. 2019](https://doi.org/10.1098/rsos.190979) don't use cliques, but score cities by the area and the number of people reachable from each point, much like the inhabitants map here.


### What comes next

*These items are the closest thing I have to a roadmap for this project, but I offer no promise to actually get to them, they are the items I find interesting at the moment and believe could make this tool more useful to planners, individuals or businesses trying to anticipate a move, transit advocacy groups or operators. This is a pretty catch all list, because this is, for now, a personal project. I'd be very happy to discuss any needs any organisation feels they have that could make this piece of software part of their decision making toolkit.*

- Missing lines and connections. The initial release foregoes T Zen 5, simply because I had missed it in my overview of new transit projects, and I expect other such misses to have made their way into the models of future networks, since there isn't a single published dataset of future openings, and new lines only appear in open data at opening. 
- Testing: I consider the existing test suite to be adequate for release, but it still needs more coverage, and I intend to redesign the test suite in the future to include property based and metamorphic testing as well as fuzzing. My goal would be to essentially dedicate the downtime of my personal server for a few weeks to testing. I fully expect the initial release to contain plenty of bugs I haven't found yet, and will happily read and respond to any submitted bug report.
- Delays: The current engine assumes all transit in the region moves at timetable speed, meaning the current version's access figures should be considered to be an upper bound, and its trip times a lower bound. I am currently archiving the live traffic feeds from Île-de-France Mobilités, and intend to refine the engine to account for delays.
- Platform depths and locations: most of these are approximate. Leaving out trams, about a third of the platforms use a default depth, half are estimated by counting flights of stairs on drawings, and the rest come from documents, 3D models or other estimates. From my tests, this barely changes what a typical resident can reach, so a full review isn't a priority, but I am still checking a list of 27 deep stations, 9 of them done so far. Likewise, deep stations are mostly accessed via elevator, while the model counts the same time per meter of depth everywhere, and I haven't looked in detail at which stations of the networks are stairs and escalators first versus elevator first, so in some cases depth penalties might be overstated.
- Scenarios: for now, I only run scenarios with the Grand Paris Express, the RER E extension to Mantes-la-Jolie and walkers, but with stations far apart and very high service speeds, I expect the usefulness of the new lines to be strongly affected by improvements to the access to stations. They might take the form of dedicated bus corridors, making cycling to stations safe and convenient, or new tram lines.
- 2040 metro extensions: 16 of them are actively being studied, with lines 1, 2, 3, 4, 5, 7, 9, 10, 11, 12, 14 and 18 possibly being extended at one or both ends by 2040. The engine, the interactive isochrone maps and the reach curves are ready for these scenarios. What is still missing is the code to extend an existing line, and the positions, run times and frequencies for the new stations.
- Development scenarios: job and population density are maintained constant, at the values from the latest available datasets. Accounting for changes in population distribution, new employers and housing projects near Grand Paris Express stations and hubs, and how the geography of population and employment reacts to new transit could help improve the accuracy of forecasts. It can also help disentangle cases where only transit is improved from cases where this access upgrade comes with additional job and housing density, and how much value is left on the table by doing one without the other.
- Other cities and regions: Île-de-France isn't the only region with transit improvements in the works, and in particular, many cities across France are working on redeploying regional rail for local RER style service: frequent, through running trains using existing tracks across the metro area, with very high service speeds in networks that have been relying on slow trams and buses. These are also interesting case studies.
- Live reach curves updates. Full everywhere to everywhere travel matrices can already be computed in minutes on a half a decade old entry level machine, meaning a change to the network could show up in the reach curves within minutes. The next step is to only recompute what a change affects, to get closer to live updates.
- Accessibility studies from the command line: the package can already compute isochrones from any place and full matrices for a network, but turning them into a study still takes some Python. I'd like to add commands that write the residents and jobs within reach of each tile, commune or département as a table, compare two networks, and count other destinations, such as hospitals or schools.
- Demand response: The current tool is purely an access tool, but it cannot predict how demand reacts to new services, which lines are at risk of saturation, or which transit projects would actually get riders. This is the most ambitious item of this list, and I would only consider tackling it after having handled testing, the 2040 scenarios and adapted the tool to other metro regions.

## Contact

You can reach me at [contact@albanceau.com](mailto:contact@albanceau.com).

## Data

| Data | Used for | Licence |
|---|---|---|
| [Public transport timetables (GTFS)](https://data.iledefrance-mobilites.fr/explore/dataset/offre-horaires-tc-gtfs-idfm/), Île-de-France Mobilités | timetables, stops, transfers, station entrances, step-free access | [Licence Mobilités](https://cloud.fabmob.io/s/eYWWJBdM3fQiFNm) |
| [Station entrances](https://data.iledefrance-mobilites.fr/explore/dataset/acces/), Île-de-France Mobilités | a few entrances missing from the timetable file | Licence Ouverte 2.0 |
| [OpenStreetMap](https://www.openstreetmap.org/copyright), [Geofabrik's extract](https://download.geofabrik.de/europe/france/ile-de-france.html) | streets, paths and stairs, platforms and tracks | ODbL |
| [Filosofi 2021, 200 m grid](https://www.insee.fr/fr/statistiques/8735162), INSEE | inhabitants of each tile | Licence Ouverte 2.0 |
| [Census 2023, jobs at the place of work](https://www.insee.fr/fr/statistiques/9002680), INSEE | jobs of each commune | Licence Ouverte 2.0 |
| [Sirene](https://www.data.gouv.fr/datasets/5b7ffc618b4c4169d30727e0/), INSEE | where these jobs are within the commune | Licence Ouverte 2.0 |
| [Commune boundaries](https://etalab-datasets.geo.data.gouv.fr/contours-administratifs/), Etalab, from IGN's Admin Express | outlines of the region and communes | Licence Ouverte 2.0 |
| Grand Paris Express [stations](https://www.data.gouv.fr/datasets/point-de-localisation-des-gares-du-grand-paris-express), [travel times](https://www.data.gouv.fr/datasets/temps-de-parcours-intergares-previsionnels) and [transfer times](https://www.data.gouv.fr/datasets/temps-de-correspondance-previsionnels-dans-les-gares), Société des grands projets | the future lines | Licence Ouverte 2.0 |
| [Line 15 South, route](https://www.data.gouv.fr/datasets/ligne-15-sud-trace-et-localisation-des-gares), Société des grands projets | drawing the line on the map | none stated |

Platform depths come from Albert Guillaumes' station drawings (© Albert Guillaumes, consulted but not republished), documents from the Société des grands projets, French Wikipedia articles (CC BY-SA 4.0) and OpenStreetMap. Every document is listed in `results/depth/documents.csv`.

The interactive map uses [OpenFreeMap](https://openfreemap.org) for its background and IGN's Géoplateforme for the address search.

Street and walking data are © OpenStreetMap contributors. For the timetables, the Licence Mobilités asks for this mention: contient des informations de [Horaires prévus sur les lignes de transport en commun d'Ile-de-France (GTFS Datahub)](https://data.iledefrance-mobilites.fr/explore/dataset/offre-horaires-tc-gtfs-idfm/), présentement mises à disposition aux conditions de la « [Licence Mobilités](https://cloud.fabmob.io/s/eYWWJBdM3fQiFNm) ». The timetables used here are a corrected copy, and the corrections are in `corrections/`.

## Licence

The code is under the MIT licence, see `LICENSE`. Parts of the engine are translated from Conveyal R5 and the libraries it uses, whose licences and notices are in `THIRD-PARTY.md`.

The data keep their own licences, listed in the table above, and so do the figures derived from them, in `results/` and on the website. The corrected timetable the model runs on is published with the data, under the Licence Mobilités, as this licence asks.

## Layout

```
src/idf_transit/   the Python package: data, networks, isochrones, matrices, live map, website
rust/idf_raptor/   the engine: network build, routing on CPU and GPU, WebAssembly version for the browser
corrections/       tables that correct or complete the timetables, with their sources
scripts/           analyses and checks
results/           the main figures of each analysis, with the commit that produced them
tests/             the test suite, with R5's stored answers
docs/engine.md     how the engine works, and what ties each part to R5
methodology.md     the rules and assumptions of the model
NOTES.md           research notes, dated
data/, outputs/    downloaded data, networks, matrices and maps (not in git, can be made again)
```
