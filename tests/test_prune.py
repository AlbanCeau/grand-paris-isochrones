"""Pruned egress tables (prune.rs, settings.Runtime.prune) give the same minutes and line tags as the
full tables: on the bundle path (live map, web version), with modes taken out, and on the engine path
(matrices), CPU propagation."""
import numpy as np
import pytest

ORIGINS = [(48.8584, 2.3470), (48.8811, 2.3155), (48.7900, 2.4550), (48.9356, 2.3539), (48.70978, 2.18796)]


@pytest.mark.needs("bundle")
def test_bundle_pruned_equals_full():
    from idf_transit import bundle

    full = bundle.Bundle(bundle.path_for("current"), prune=False)
    pruned = bundle.Bundle(bundle.path_for("current"), prune=True)
    assert pruned.grid is not full.grid
    dep = bundle.departure(full.day, "08:00")
    night = bundle.departure(full.day, "23:30")
    for lat, lon in ORIGINS:
        for d, off in ((dep, ()), (dep, ("metro",)), (night, ())):
            a, b = full.travel_times(lat, lon, d, off), pruned.travel_times(lat, lon, d, off)
            assert np.array_equal(a, b, equal_nan=True), (lat, lon, d, off)
        ta, tb = full.travel_times_tagged(lat, lon, dep), pruned.travel_times_tagged(lat, lon, dep)
        for x, y in zip(ta, tb):
            assert np.array_equal(np.asarray(x), np.asarray(y), equal_nan=True), (lat, lon, "tagged")


@pytest.mark.jvm
@pytest.mark.needs("grid")
def test_engine_pruned_equals_full():
    from idf_transit import engine, isochrones, r5_export

    pointset = r5_export.grid_pointset()
    template = r5_export.regional_task(None, isochrones.DEFAULT_MODES,
                                       departure=isochrones._departure(None),
                                       departure_time_window=__import__("datetime").timedelta(minutes=60),
                                       percentiles=[50], max_time=__import__("datetime").timedelta(minutes=120),
                                       speed_walking=isochrones.WALK_SPEED_KMH, max_public_transport_rides=8,
                                       max_time_walking=isochrones.MAX_WALK)
    template.destinationPointSets = [pointset]
    for lat, lon in ORIGINS[:3]:
        task = template.clone()
        task.fromLat, task.fromLon = lat, lon
        prep = engine.prepare(task, pointset, pathways=True, transfers="idfm", service_days="span")
        full = engine.export_egress(pointset, True)
        pruned = engine.pruned_egress(pointset, True, prep.transit, prep.speed_mm_per_s, prep.egress_limit_s)
        assert pruned is not full
        kw = dict(speed_mm_per_s=prep.speed_mm_per_s, egress_limit_s=prep.egress_limit_s,
                  max_travel_time_s=prep.max_travel_time_s, percentiles=prep.percentiles)
        assert np.array_equal(full.propagate(prep.stop_times, prep.direct, **kw),
                              pruned.propagate(prep.stop_times, prep.direct, **kw)), (lat, lon)
