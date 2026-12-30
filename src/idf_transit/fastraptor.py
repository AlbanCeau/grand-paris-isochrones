"""Rust port of R5's travel time computation: the names the identity checks and
older code use, gathered from where they live now.

- engine: the Rust engine (walk search, transit search, propagation, GPU
  batches), JVM-free;
- r5_export: what it reads out of R5 (requests, timetables, point sets);
- r5_reference: R5's own computations, the references.

``route(transit, task, access)`` must be byte-identical to ``route_r5``,
``travel_times_minutes`` to ``travel_times_minutes_r5`` (scripts/verify_fastraptor.py).
The registries (``_TRANSIT``, ``_EGRESS``...) are the engine's own objects.
"""

from __future__ import annotations

from .config import CACHE, WALK_MM_PER_S, WALK_SPEED_KMH  # noqa: F401
from .engine import (  # noqa: F401
    _EGRESS,
    _GPU_ORDER,
    _LOCK,
    _PS_KEYS,
    _TRANSIT,
    _WALK,
    BOARD_WAIT_S,
    EGRESS_CACHE,
    EGRESS_VERSION,
    TRANSFERS,
    UNREACHED,
    Access,
    Prepared,
    WalkLimits,
    _egress_arrays_cached,
    _float32_mm,
    _r5_search_limit,
    _walk_graph,
    access,
    export_egress,
    export_transit,
    idfm_transfers,
    prepare,
    propagate,
    propagate_gpu,
    release_gpu,
    route,
    route_gpu,
    set_gpu_order,
    travel_times_gpu,
    travel_times_minutes,
    walk_speed_mm_per_s,
    with_idfm_transfers,
)
from .r5_export import (  # noqa: F401
    DAY_S,
    NEXT_DAY_S,
    SERVICE_DAYS,
    _csr,
    _int_list,
    _overtakes,
    export_arrays,
    request,
)
from .r5_export import egress_arrays as _egress_arrays  # noqa: F401
from .r5_export import pointset_key as _pointset_key  # noqa: F401
from .r5_reference import (  # noqa: F401
    _initial_states_r5,
    access_r5,
    route_r5,
    synthetic_access,
    travel_times_minutes_r5,
)
