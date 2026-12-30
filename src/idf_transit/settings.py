"""Run settings: which network, which travel model, how to compute.

Read from the environment in one place (``Settings.from_env``), at first use:

- ``scenario``: the network (IDF_SCENARIO: current, l15s, gpe2027, ...). One per
  process: the R5 network, its stop index, point sets and timetable caches are
  process-wide singletons, so ``activate`` refuses to switch once one is loaded
  (the bundle module writes other networks' bundles in a subprocess).
- ``Model``: what changes the results, all of it in the cache keys
  (IDF_TRANSFERS, IDF_SERVICE_DAYS, IDF_PATHWAYS, IDF_CELLS, IDF_DELAYS).
- ``Runtime``: how they are computed, never in a key (IDF_ENGINE, IDF_DEVICE,
  IDF_WORKERS, IDF_JVM_MEMORY, IDF_SCRUB, IDF_PRUNE, IDF_MATRICES). ``workers`` is 2 by default, so that a
  whole matrix fits a machine with 8 GB (the user, 2026-12-29): more with IDF_WORKERS, ``idf-transit --workers``,
  ``activate(workers=...)`` or the ``workers`` of ``allpairs.compute`` and ``travel_time_matrix``. The R5 engine computes R5's own model
  whatever ``Model`` says: ``effective_model`` is the model actually computed.
- ``map_delays``: does the map count the delays (as_run.py, ticket #65)? An optional module, off by
  default and not validated (the user, 2026-12-23): ``--delays`` or IDF_MAP_DELAYS=1 turn it on. On: a departure at random routes on
  the networks as they really run (live server and web export), the City, Residents and Jobs
  tabs read the matrices and one-hour cities computed with the delays (``idf-transit
  access-maps``), and the site has its delays page. Off: the published timetable everywhere, no
  delays page. Never in a cache key: it picks which results the map reads (``Model.delays`` is
  the one in the keys), read through ``map_delays()``.

Entry points set the scenario with ``activate(scenario)`` (``--scenario`` beats
IDF_SCENARIO); everything else reads ``current()``. ``config.SCENARIO`` and the
``isochrones`` constants (TRANSFERS, ENGINE, ...) are read-only views of it.
"""

from __future__ import annotations

import argparse
import dataclasses
import os
from collections.abc import Mapping
from dataclasses import dataclass, field

from .config import WALK_SPEED_KMH

TRANSFERS = ("idfm", "r5")
SERVICE_DAYS = ("span", "r5")
CELLS = ("stops", "centre")
ENGINES = ("rust", "r5")
DEVICES = ("auto", "gpu", "cpu")
MATRICES = ("pass", "search")
MAX_WALK_MIN = 30  # every walking leg (R5's default; isochrones.MAX_WALK)


def _check(name: str, value, allowed) -> None:
    if value not in allowed:
        raise ValueError(f"{name} must be one of {allowed}, not {value!r}")


@dataclass(frozen=True)
class Model:
    """What changes the travel times (cache keys include all of it)."""

    transfers: str = "idfm"  # "idfm": IDFM's minimum transfer times on top of R5's walks; "r5": R5's own
    service_days: str = "span"  # "span": trips of the days before and after running at the query's times
    pathways: bool = True  # reach station stops through their entrances (GTFS pathways.txt)
    max_walk_min: int = MAX_WALK_MIN
    walk_kmh: float = WALK_SPEED_KMH
    # a 200 m cell: "stops", per stop the median walk to the cell's 25 m points (doors.stop_egress,
    # NOTES.md 2026-12-11); "centre": its centre attached to the nearest street (R5's point set)
    cells: str = "stops"
    # the network with its delays (as_run.py, ticket #65): the map's City, Residents and Jobs tabs. Off for the
    # studies (scripts/), on the published timetable
    delays: bool = False

    def __post_init__(self):
        _check("transfers", self.transfers, TRANSFERS)
        _check("service_days", self.service_days, SERVICE_DAYS)
        _check("cells", self.cells, CELLS)

    def for_engine(self, engine: str) -> Model:
        """The model an engine computes: R5 knows only its own transfers, service
        days and platform points."""
        return (dataclasses.replace(self, transfers="r5", service_days="r5", pathways=False, cells="centre", delays=False)
                if engine == "r5" else self)


@dataclass(frozen=True)
class Runtime:
    """How travel times are computed (identical results; never in a key)."""

    engine: str = "rust"  # "rust": our port; "r5": everything in R5 (the reference)
    device: str = "auto"  # GPU when available ("auto"), required ("gpu") or never ("cpu")
    workers: int = 2  # origins routed in parallel threads: 4.1 GB at most for a matrix, 8.5 with 4
    jvm_memory: str = "12G"
    scrub: bool = True  # drop R5's walking tables once the Rust copies exist (network.scrub_java)
    # drop egress entries that can never give a cell its best time (prune.rs; same minutes, same routes)
    prune: bool = True
    # whole matrices: "pass", one backward pass for every origin (matrix_pass.py); "search", a search from each (the reference)
    matrices: str = "pass"
    # finished matrices and the networks' stop times written packed, without loss. False: as they are, for tools that read
    # them directly (11 times the room for a matrix). Either is read whatever this says
    pack: bool = True

    def __post_init__(self):
        _check("engine", self.engine, ENGINES)
        _check("device", self.device, DEVICES)
        _check("matrices", self.matrices, MATRICES)
        if self.workers < 1:
            raise ValueError(f"workers must be 1 or more, not {self.workers}")


@dataclass(frozen=True)
class Settings:
    scenario: str = "current"
    model: Model = field(default_factory=Model)
    runtime: Runtime = field(default_factory=Runtime)
    map_delays: bool = False  # the map counts the delays (module docstring); IDF_MAP_DELAYS=1, --delays: on

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        env = os.environ if env is None else env
        model = Model(transfers=env.get("IDF_TRANSFERS", "idfm"), service_days=env.get("IDF_SERVICE_DAYS", "span"),
                      pathways=env.get("IDF_PATHWAYS", "1") not in ("0", "false", "no"),
                      cells=env.get("IDF_CELLS", "stops"), delays=env.get("IDF_DELAYS", "0") in ("1", "true", "yes"))
        rt = Runtime()
        runtime = Runtime(engine=env.get("IDF_ENGINE", rt.engine), device=env.get("IDF_DEVICE", rt.device),
                          workers=int(env.get("IDF_WORKERS", rt.workers)),
                          prune=env.get("IDF_PRUNE", "1") not in ("0", "false", "no"),
                          jvm_memory=env.get("IDF_JVM_MEMORY", rt.jvm_memory), scrub=env.get("IDF_SCRUB", "1") != "0",
                          matrices=env.get("IDF_MATRICES", rt.matrices),
                          pack=env.get("IDF_PACK", "1") not in ("0", "false", "no"))
        return cls(env.get("IDF_SCENARIO", "current"), model, runtime,
                   map_delays=env.get("IDF_MAP_DELAYS", "0") in ("1", "true", "yes"))

    def effective_model(self) -> Model:
        return self.model.for_engine(self.runtime.engine)


_CURRENT: list[Settings] = []


def current() -> Settings:
    """The process's settings (from the environment at first use)."""
    if not _CURRENT:
        _CURRENT.append(Settings.from_env())
    return _CURRENT[0]


def map_delays() -> bool:
    """Does the map count the delays (``Settings.map_delays``)? The live server, the web export, the tabs'
    layers and ``idf-transit access-maps`` all ask here."""
    return current().map_delays


def _network_loaded() -> str | None:
    """The scenario whose R5 network this process loaded, if any."""
    import sys

    net = sys.modules.get("idf_transit.r5_network")
    if net is not None and net._load_network.cache_info().currsize:
        return current().scenario
    return None


def activate(scenario: str | None = None, workers: int | None = None, pack: bool | None = None, **changes) -> Settings:
    """Set the scenario (and/or Settings fields, or ``Runtime.workers`` and ``Runtime.pack``) for this process. Refuses to
    change the scenario once a network is loaded."""
    s = current()
    runtime = {k: v for k, v in (("workers", workers), ("pack", pack)) if v is not None}
    if runtime:
        changes["runtime"] = dataclasses.replace(changes.get("runtime", s.runtime), **runtime)
    if scenario is not None and scenario != s.scenario:
        from . import scenarios

        if not scenarios.known(scenario):
            raise ValueError(f"unknown scenario {scenario!r}: current, {', '.join(scenarios.SCENARIOS)}, "
                             f"or one of them + '-stepfree'")
        loaded = _network_loaded()
        if loaded:
            raise RuntimeError(f"the {loaded} network is already loaded in this process: one network per process")
        changes["scenario"] = scenario
    _CURRENT[:] = [dataclasses.replace(s, **changes)]
    return _CURRENT[0]


def add_arguments(ap: argparse.ArgumentParser, default: str | None = None) -> None:
    """``--scenario``: the network to compute on (default: IDF_SCENARIO, or ``default``)."""
    from . import scenarios

    ap.add_argument("--scenario", default=default, choices=["current", *scenarios.SCENARIOS, *scenarios.STEP_FREE],
                    help="network (default: IDF_SCENARIO or current)" if default is None else f"network (default {default})")


def from_arguments(a: argparse.Namespace) -> Settings:
    """Activate the parsed ``--scenario``, if given."""
    return activate(getattr(a, "scenario", None))
