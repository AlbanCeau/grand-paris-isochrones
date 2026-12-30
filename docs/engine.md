# The engine: R5 as the reference, Rust for the rest

> **Don't trust it any farther than you can test it.** It has only been tested on Île-de-France. It is byte identical
> to R5 on everything I have tried, but only within test coverage (the test suite is in the repository). It is my
> LLM-assisted work, not Conveyal's, and not an official release of R5. It may catch fire and explode at any moment:
> it hasn't been field tested or independently validated, so treat its results accordingly.

[Conveyal R5](https://github.com/conveyal/r5) (v7.5, through r5py) is the reference. Everything the project builds and routes runs in one Rust crate, `rust/idf_raptor`, ported from R5 and checked against it: the same networks, numbered as R5 numbers them, and the same minutes, byte for byte. Java is needed only to run R5 for those checks, and for requests a bundle doesn't answer (ticket #45).

**The network build** (`idf-transit bundle`, `netbuild.py`, Rust `build/`): from the cleaned OSM extract and the GTFS feed to a network's query bundle, ~30 s a network (R5: ~2 min from cold caches, NOTES.md).
- **Streets** (`build/pbf.rs`, `build/osm.rs`): R5's `loadFromOsm`. Ways are cut at intersections and impassable nodes, labelled with R5's permissions, edge types and cycling stress, and islands under 40 vertices are pruned. 2 s for Île-de-France (R5: 30 s). Without park-and-ride, which serves car access only: R5, as the reference, reads a copy of the extract without its `park_ride` tags (`r5_network.r5_osm`).
- **Timetables** (`build/gtfs.rs`, `build/timetable.rs`): the feed read as gtfs-lib reads it, then R5's patterns, service days and interpolated stop times.
- **Stops linked to the streets** (`build/link.rs`) and **walking transfers** (`build/transfers.rs`). Where R5 breaks ties by a hash map's iteration order, the port reproduces that order (`build/trove.rs`).
- **The bundle** (`bundle.py`): streets, the grid's and the station entrances' links to them, the timetables of the representative day and of the night after it, line names, the request settings, then the cell tables (stop medians, `doors.py`).
- **Checked:** the 7 networks' bundles equal R5's, file for file (`tests/test_build_*.py`, `scripts/measure_build.py --rust`, against bundles R5 builds with `scripts/measure_build.py --record`).

**Routing.** R5's stages, ported:
- **Transit search:** `FastRaptorWorker` + `RaptorState`, without R5's two passes over every stop at each minute and round (ticket #46): times past the trip limit stay and mean unreached, and each round merges only the stops the previous round changed this minute, as the GPU does (below). The same minutes: `raptor.rs` tests the search against R5's passes on random networks, and the checks below run as before.
- **Propagation to cells:** `PerTargetPropagater`, `LinkedPointSet.eval` (walk-only times) and `TravelTimeReducer` (percentiles, minutes).
- **Origin on the streets:** `findSplit` (`snap.rs`).
- **Walk search from the origin** (`streets.rs`), with R5's `StreetRouter` rules: each edge takes `ceil(length / speed)` s, at least 1 s, with no turn costs on foot. It never takes two link edges in a row, the time limit is strict, and the search starts from the two ends of the origin's edge, timed as in `setOrigin`.

**Callers and backends.**
- **One query layer** (`query.rs`, `answer.rs`): the walk, the search and the propagation, then the answer the map shows (minutes as bytes, reach curves, line tags, the timed comparison, the night rule). The live server calls it through PyO3 (`bundle.py`, `live.py`), and the web version through WebAssembly (`wasm.rs`, `engine.js`): one code path, two callers.
- **Backends:** the CPU (one thread, as in the browser, except the live map's clicks, which run on the CPU and propagate on every core, at most 8), the GPU (below), and a multi-core search for line colours (below).
- **Matrices and isochrones from Python** (`allpairs.py`, `isochrones.py`): from the bundles (`Bundle.matrix_rows`, `Bundle.travel_times`), and whole matrices by the backward pass (below).
- **R5's request pipeline** (`engine.py`, `r5_export.py`, `r5_reference.py`): the same Rust engine fed from R5's network in the JVM. It is the harness of the checks below, and serves requests a bundle doesn't answer.

**Whole matrices: one backward pass** (`backward.rs`, `matrix_pass.py`, ticket #82). Not in R5, and the same minutes.
- **The idea.** A cell's time at a departure minute is the lowest, over the boardings the origin can walk to, of the earliest arrival from that boarding. The second part doesn't depend on the origin. So the timetable is read once per block of 256 destinations, latest departure first, for the 157,239 origins together. Each origin then takes the minimum over its own boardings.
- **What R5 does that this doesn't:** its limit on rides, and a line whose buses overtake, where R5 boards the first to leave and not the first to arrive. So each boarding has two labels, one never later than R5 and one never earlier. Where an origin gets the same minute from both, that is R5's. The other pairs are listed and the search computes them again. The proof is at the top of `backward.rs`.
- **Never wrong in silence.** A request or a timetable the argument doesn't cover is refused, and the search computes the matrix. The whole rows of 1,000 random origins, and what is searched again, are compared with the pass before anything is kept. One difference outside the listed pairs throws the pass away, loudly.
- **Destinations and origins in Z-order.** Neighbours have nearly the same labels: a third less time.
- **Speed** (M4 Pro, `gpe2031`, four threads): 140 s for the 79,722 rows and every reach curve, beside other jobs, against about 1,190 s by the search. Up to 8.5 GB of memory (3.9 on two threads with `MallocLargeCache=0`, in 196 s: the default since 2026-12-29, `--workers` or `IDF_WORKERS` for more), and 14 GB of temporary disk.
- **A few cells to a few others** (`matrix_pass.rows`): the empty cells next to a one-hour city, to and from its members, from the cells' centres (`scripts/one_hour_city.py` `times_between`, ticket #87).
- `IDF_MATRICES=search` computes everything by the search, the reference.
- **Packed, or as they are.** A finished matrix is `matrix.u8z`: blocks of 64 rows, each row as its difference with the one before, deflated, checked before the plain file goes. A day's stop times are packed the same way, by trip (`timecode.py`). Both are exact, and read alike by the code. `--uncompressed` or `IDF_PACK=0` writes them as they are, for other tools: `matrix.u8`, a byte per pair, row after row, and `arrivals.npy` and `departures.npy`. `idf-transit --uncompressed allpairs` unpacks a matrix already there, without the option it is packed again, and `scripts/pack_timetables.py [--unpack]` does it for the networks. On the Mac mini (M1), `gpe2031` takes 6.36 GB instead of 0.63, half a minute to go from one to the other, and 60 rows at random are read in 0.02 s instead of 0.85.

**What ties each part to R5:**

| Part | Check |
|---|---|
| Street layer | `tests/test_build_osm.py`: every array equals R5's |
| Timetables, stops linked, transfers, the bundle | `tests/test_build_*.py`, `scripts/measure_build.py --rust`: every file equals R5's bundle |
| Walking islands | `tests/test_islands.py` |
| Each stage and every path, the browser's engine included, on small networks built to be difficult | `tests/test_parity.py`: R5's stored answers, no Java (ticket #83) |
| Transit search and propagation, CPU and GPU | `scripts/verify_fastraptor.py` (and `--hard`), below |
| The bundle's query path (`findSplit`, the request) | `scripts/verify_bundle.py`, `tests/test_bundle_reference.py` |
| Matrices | `tests/test_golden_rows.py`, `scripts/matrix_rows_check.py`: rows equal the stored ones |
| Whole matrices, the backward pass against the search | `cargo test --release --lib backward` on random networks, `tests/test_matrix_pass.py` on a made-up region, `scripts/matrix_ops.py check` on the region's networks, and every run on its own rows |
| The CPU engine, change to change | `scripts/engine_regression.py check [--tagged]`: 2000 recorded isochrones |
| The web engine | `scripts/web_identity.py`: the same answers as the live server's |
| The trip detail in the browser | `scripts/detail_identity.py`: the same journeys and walks as the live server's |

- **Byte-identical to R5.** `scripts/verify_fastraptor.py` (with `IDF_CELLS=centre`: R5 knows only cell centres, and at R5's 60 s boarding wait) checks 444 cases at two levels, comparing the outputs byte for byte:
  1. the transit search against R5's `FastRaptorWorker`: 1.1 billion values;
  2. the full result against R5's complete `TravelTimeComputer`: travel times to all 304k cells, 108 million values.

  Both levels: 0 differences. `--hard` runs 378 more cases, also with 0 differences:
  - awkward origins: Châtelet, Gare du Nord, La Défense, the airports, Chessy, Île Saint-Louis, parks, Rungis, rural edges;
  - night departures from 00:15 to 04:00, windows across midnight, a 180-min window, 240-min limits;
  - extremes: 1 and 12 rides, 2.5 and 8 km/h, 45 and 60-min walks, 3 and 4 percentiles;
  - every request's 21 origins in one GPU batch. The cases cover origins across the region, departure times, windows, ride limits, time limits, walking speeds and limits, mode subsets, dates, and random synthetic access sets. The pytest suite checks both engines give identical travel-time matrices, including with parallel threads.
- **Speed.**
  - Per origin, CPU: the walk search takes ~1 ms, against ~0.24 CPU-s for R5's search plus copying its times out of Java.
  - Batched runs: 13 ms per origin with reach curves, against 20.5 ms before (10.5 ms after the GPU changes below). They're limited by the GPU; the CPU preparation takes ~7 ms per origin, spread over 6 threads.
  - A single isochrone (live map) runs on the CPU: 86 ms at Châtelet, 51 at Massy, against 117 and 62 on the GPU, where one origin pays the fixed cost of the transit search's ~1,560 small passes. `IDF_DEVICE=gpu` puts clicks back on the GPU.
  - Through R5's network, each request is cloned from one template: building it through r5py checked the date against every GTFS service, ~2 ms of Python per origin, much more under thread contention.
- **Line tags, and a multi-core search for them.** `Transit.route_tagged` / `Egress.propagate_tagged` (and `Bundle.travel_times_tagged`) return, with the minutes, each cell's line tag: the last heavy line of its median journey, plus a feeder bit (`raptor::ride_tag`). The departure window is cut into one chunk per performance core (8 here), searched on separate threads (`route_tagged_parallel`), and propagation spreads the cells over the same threads. Propagation reduces times as `propagate` does, then looks up one tag per cell, at its median minute.
  - **Speed.** ~40 ms per isochrone from Châtelet (25–40 ms), against ~95 ms for the GPU path and ~110 ms for R5's sequential search plus propagation on one core (~80 ms with the propagation on every core). Single-threaded, as in the browser, tags cost ~5% over the plain search.
  - **Accuracy.** The window's chunks are searched apart, each first searching 6 extra later minutes (`WARMUP_MINUTES`), because a range search carries later minutes' arrivals forward. Cell minutes are identical to R5's on `scripts/engine_regression.py`'s 2000 origins, and to the web engine's on 200 queries. Without the warm-up, 3 of 2000 origins had cells 1 minute off.
  - **Not exact at every stop.** About 1 origin in 4 still has ~18 of its 3.2 million stop times different. Only a full 60-minute warm-up removes that, which removes the parallelism. This search runs only in line-colour mode, and there it gives the clicked network's minutes as well as its colours, since one call returns both (the fine tiles too). Outside that mode, and for the compared network, the time maps keep R5's exact search, as do the hover routes. An exact multi-core search will replace it (tickets #27, #46).
  - **Tags of equal-time journeys** can differ between the multi-core and single-thread searches: 99.84% of cells agree (`web_identity.py`).
- **The timed rider** (ticket #60, `rider.rs`, `rider.py`): the map's timed mode ("leave timed to the timetable"), on the live server and in the browser. Two riders: the show up and go rider is R5's search above, untouched. The timed rider plans like IDFM's planner (PRIM): IDFM's declared change times as published (the raw feed's transfers.txt), 2 min at a same stop, the model's walk plus 2 min where nothing is declared, 3 min early when its first line's next trip is 15 min or more away. Then it follows the plan's stops with the model's change times: between two planned stops it takes the vehicle of any line that reaches the next one first (earlier than planned when the change is shorter, later when longer; the user's refinement, NOTES.md 2026-12-21). The planner is R5's range search with two labels per stop (arrival by vehicle, boarding), each label carrying its ride; the timed map aggregates the rider's minutes as the timed pick did (each trip once, at its latest minute). Its data, built at the first timed click: IDFM's declared pairs in the network's numbering (~2 MB). No bundle change. `Bundle.travel_times(timed=True)` without `rider=True` is the old timed pick over the show up and go minutes (earlier studies, `validate_prim_timed.py`). The finer map in timed mode follows the same rule at its points: per point and minute the plan with the best planned arrival (the least stop among equal seconds, the egress table's first entry), the ridden time reported, reduced as the 200 m map's (a comparison keeps the compared network's trip counts). The live server reads the click's rider search with each tile's egress table (`Egress.rider_minutes`); the browser searches the planner's times without egress tables (`fine.rs` `search_rider_minutes`).
  - **Checked:** with the model's own change times and no margin, the planner equals R5's search at every stop and minute, the rider is never later than its plan, and where every pattern's trips keep their order (R5 boards the first trip to leave, the rider takes the first to arrive) the rider's map equals the old timed pick, rank for rank (`cargo test --release --lib rider` on random networks, `tests/test_timed.py` on the region's network); each ridden leg keeps the planned stops and arrives as early as any vehicle serving them allows (brute force); the Villiers case (a change shorter than planned by more than a headway catches an earlier train); the early margin from a 15 min wait. `scripts/web_identity.py --rider`: the browser's timed rider against the live server's, finer maps included. The finer map's search against egress tables on random cases with many equal seconds (`cargo test --release --lib rider_search`), and on the region's network, at the grid's own cells against the 200 m map (`tests/test_fine.py`). `scripts/timed_rider_engine.py`: against PRIM's timed trips and the prototype on PRIM's own plans (`scripts/timed_rider_prim.py`), from cached answers.
  - **Cost:** a timed click searches the planner instead of R5's search, with the rides: 2 to 2.5 times a plain click on the CPU (269 ms at Châtelet on one core), ~26 MB of times per click instead of 13, and 13 MB more WebAssembly memory at the first timed click in the browser (`scripts/engine_speed.py --rider`, ticket #60).
- **Not ported:** frequency-based trips and Monte Carlo draws, egress modes other than walking, egress pick-up delays, paths. The IDFM feed and our settings use none of these: the build refuses a feed with frequency-based trips, and R5's export functions refuse networks or settings that would need the others.

**GPU** (`device="auto"`, the default, or `"gpu"` / `"cpu"`, `IDF_DEVICE` to override). With a GPU, both Rust stages run on it through wgpu (Metal on macOS), and stop times stay on the GPU between them. The CPU threads only run the walk searches and the walk-only times. Results are byte-identical to the CPU engine, and so to R5.

- **Transit search** (`gpu_raptor.rs`): R5's rounds and departure minutes in sequence, each step a parallel pass.
  - Scan: one thread per (origin, trip pattern), scanning only patterns at stops updated in the previous round. Arrival times are combined with atomic minimums, so the result doesn't depend on thread order.
  - "Updated" flags carry the minute and round that set them, so they never need clearing.
  - Merge (round r starts from round r − 1) touches only stops where round r − 1 fell during this minute: every round ends each minute at most the previous one, so elsewhere round r already holds the minimum. Copying all 53.5k stops every round ran at the memory bandwidth limit.
  - Results are recorded minute-major, so neighbouring threads write neighbouring addresses, then transposed once into the stop-major layout propagation reads.
  - The search buffers (~2 GB per batch of 64) are kept between batches: allocating and zero-filling them cost ~100 ms of GPU time per batch.
  - R5's clearing of times over the limit is applied when results are recorded, which is equivalent because every comparison during the search uses a candidate below the limit.
  - Trip lookup uses binary search on patterns without overtaking.
- **Propagation** (`gpu.rs`): one 32-wide SIMD group per cell, two departure minutes per thread held in registers, and a 64-value bitonic sort by lane exchanges. Cells are processed in Z-order. A start-up probe checks the SIMD width; otherwise, or for windows over 64 minutes, a workgroup-memory kernel is used.
- **Tests:**
  - Rust tests compare the GPU against the CPU on random data: 300 random networks for the transit search, plus a large network with many origins, which catches races between threads.
  - `verify_fastraptor.py` checks the GPU against R5 on every real-origin case.
  - pytest compares full matrices.
- **Measured** (M4 Pro, 512 random matrix origins, 60-minute window, all 304k cells, batches of 64): **10.5 ms per origin** wall, of which 5.6 ms transit search (scan 2.4, transfers 1.4, merge 1.2) and 4.1 ms propagation (3.5 GPU, 0.6 upload and read back). Before the merge, record and buffer changes: 13.5 ms (transit 8.7). Batches of 128 are no faster.
- **Profiling:** `IDF_GPU_TIMING=1` prints, per batch, the transit search and propagation times (with a GPU sync between them); `IDF_GPU_STEPS=1` prints GPU time per transit step from GPU timestamps (one pass per dispatch, for profiling only).

```sh
uv run pytest tests/test_build_osm.py tests/test_build_streets.py tests/test_build_transit.py tests/test_build_bundle.py
                                               # the build against R5's bundles (~3 min, data/cache/reference)
uv run python scripts/measure_build.py --scenario current --rust   # the build timed, compared file for file
IDF_CELLS=centre uv run python scripts/verify_fastraptor.py     # full identity sweep (~8 min, R5's cell centres)
IDF_CELLS=centre uv run python scripts/verify_fastraptor.py --hard   # hard cases: awkward origins, night, extremes, GPU batches (~15 min)
cd rust/idf_raptor && cargo test --release --lib   # Rust unit tests (GPU and the build included)
uv run pytest tests/test_parity.py             # nine small networks against R5's stored answers (10 s, no Java, no data/)
uv run python scripts/verify_bundle.py         # live query path (bundles, Rust findSplit) against R5 (~2 min; --all-cells)
uv run python scripts/engine_regression.py check [--tagged]   # 2000 recorded isochrones, byte for byte (~1 min)
uv run idf-transit web --exact --out outputs/web-exact  # an unrounded export, for the check below
uv run python scripts/web_identity.py          # the web engine against the live one, plain, tagged and finer maps (~3 min)
uv run python scripts/web_identity.py --rider  # the same in timed mode: the timed rider (ticket #60), its finer maps too
uv run python scripts/web_identity.py --real   # the same on the networks with their delays (ticket #65)
uv run python scripts/detail_identity.py       # the trip detail's panel, the site's worker against the live server (~45 s)
```

