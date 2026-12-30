# Working on this repository

For people and coding assistants alike. The README says what the project does and how to run it. This file says how
the work is done here. Read it before changing anything.

## Where things are written

- `README.md`: what the project does, how to run it, the engine, the checks ("Checking results") and the model in short.
- `methodology.md`: the model's rules and assumptions, as the site shows them.
- `NOTES.md`: research findings and the maintainer's positions stated before testing, dated, with a track record.
- `results/`: the headline figures of each analysis, committed with the code that produced them.

The project was developed in a private repository. The ticket numbers (#45), the commit ids in the notes and the results, and the scripts
named `mini_*.sh`, which run the rebuilds on the maintainer's own machine, refer to it and aren't here.

## The engine stays exact

The Rust engine reproduces Conveyal R5 byte for byte, and every published figure rests on that.

- A change to the engine, the network build, the bundle or the query path leaves the minutes unchanged. If minutes
  must move, the change says which and why. Run the identity checks listed in the README: `scripts/engine_regression.py
  check`, `scripts/verify_bundle.py`, the build tests, `cargo test --release --lib`, and `scripts/web_identity.py` for
  the browser engine.
- Run them when the engine changes, not each time a scenario network or a map is produced.
- After a Rust change, rebuild the extension from the repository root: `uv sync --reinstall-package idf-raptor`. Run
  from `rust/idf_raptor`, it uninstalls the project's other packages.
- The model's extensions beyond R5 (a walking limit per leg, cells as stop medians, the depth access rule, step-free
  networks) are checked by their own tests.

## Research practice

- **Positions before tests.** When the maintainer states a position about the network, write it in `NOTES.md` first,
  in their words and dated, with how it will be tested and what result counts against it. Then test. Record the
  outcome in the track record as it is (right, partly, wrong, refined), and never change the criteria afterwards.
- **Results with commits.** An analysis records its headline with `idf_transit.results.record` into `results/`,
  committed with its script. Before a model change, commit the current results as the baseline. Compare with
  `scripts/compare_results.py name@commit name`.
- **Sourced values.** Every value taken from a document carries its source (document, URL, page or revision, the exact
  quote), a methodology paragraph and a script that extracts it again. Nothing is typed in by hand.
- **Model rules.** Transfer times, station access and walking follow the rules in the README and `methodology.md`.
  Change them only with the maintainer, through a position in `NOTES.md` first.
- **Versions.** A timetable's name follows from everything it is made from (`src/idf_transit/versions.py`): a table or a file that
  changes needs no version number, and the live server says which one did. A rule changed in the code does: raise its module's
  `VERSION` (or `scenarios.FEED_VERSION`). A new table a build reads is added to `versions.py` (`tests/test_versions.py` checks it).
  The map's lines, stations and bus routes follow the timetable the same way (`layers.VERSION` for their rules).
- **Uniform rules.** A rule that gives an odd value at one station stays a rule: write the assumption and the example
  into `methodology.md` rather than adding a special case. Special cases only when the maintainer asks.
- **Heuristics.** The one-hour city search is a heuristic. Agreement across starting points is enough, stated honestly
  (how close, not "the same"). No bounds or exact solvers.
- **References.** PRIM (IDFM's journey planner) is the reference for validation, but it has holes: set it beside IDFM's
  declared times and OSM walks, and flag where they disagree. Entrance to platform times are approximate: never
  present them as accurate to the minute.
- **Scenarios.** The 2027, 2029 and 2031 networks hold the committed Grand Paris Express lines and the RER E to
  Mantes-la-Jolie (ticket #73). Their gains are those of both together, and are presented so. Other projects, studied or
  imagined, are fantasy scenarios, kept apart. `baselines/gpe/` holds the figures of the GPE alone, from before the RER E
  was added.

## The machine

The reference machine is a laptop with 24 GB of RAM.

- One big job at a time, and never two JVMs. Day to day, run `uv run pytest -m "not jvm"`. The `jvm` tier loads an R5
  network (about 10 GB): stop the live server first.
- Load lazily, free what's done, cache to `data/cache/` rather than hold things in memory. Check peak memory
  (`/usr/bin/time -l`), not only speed.
- Long runs stay around 16 W. Speed up by doing less work (fewer rows, reuse, pruning), not by adding cores. CPU and GPU
  together only as an opt-in.
- Ask before starting a long run nobody asked for.
- Only the latest matrices and networks are kept. Of an earlier one, only what makes it again: the commit and the packed timetables,
  about 11 MB a run (`scripts/matrix_runs.py keep`, then `restore RUN`). The stops and the times between them are in one file for all
  runs, `data/runs/stops.zip`, where a row is never changed nor taken out (`src/idf_transit/run_stops.py`). Any run kept can be built again from these: its commit
  stays in master's history, and nothing of an earlier one is deleted before `keep` has made the new one's networks again. Working copies for tests or a
  study are deleted once done: after a rebuild, they are the only ones to hold the old matrices, and take gigabytes.

## The web version

- The local server (`idf-transit live`, http://127.0.0.1:8777) is the reference: the published site must look and
  behave like it. Restart it after any Python change. `tests/test_page_parity.py` guards the page.
- Performance work on the site is measured on a low-memory device (a 2 GB Android tablet), not on the laptop.

## Writing

- No semicolons in the site's text, French or English: use a full stop, a comma or a colon. The site is published under
  the maintainer's name, in their voice. Licence texts and code are exempt.
- Present access times as approximate.

## Git

- Secrets (`.env`, `PRIM_API_KEY`) are never committed. `data/` and `outputs/` stay out of git.
- Work on a branch. The maintainer reviews and merges.
- The maintainer tests the README's starter guide by hand, on a fresh clone. Don't clone or build to test it: report
  what to fix.
- Third-party code: a file translated from another project names its source in its header, and `THIRD-PARTY.md`
  carries that project's notice and licence.
