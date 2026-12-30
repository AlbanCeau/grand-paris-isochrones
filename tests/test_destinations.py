"""travel_time_matrix(destinations=...) (the matrices propagate to the cells with residents or jobs only):
the same minutes as the full rows at those cells, in the order given, on the GPU and the CPU, pruned or
not, an origin outside the street network included."""
import numpy as np
import pytest

pytestmark = [pytest.mark.jvm, pytest.mark.needs("grid")]


@pytest.mark.parametrize("device", ["auto", "cpu"])
@pytest.mark.parametrize("prune", [True, False])
def test_destination_subset_equals_full_rows(device, prune, monkeypatch):
    import dataclasses

    from idf_transit import allpairs, engine, settings
    from idf_transit.isochrones import grid_destinations, travel_time_matrix

    s = settings.current()
    monkeypatch.setattr(settings, "current", lambda: dataclasses.replace(
        s, runtime=dataclasses.replace(s.runtime, prune=prune)))
    engine._PRUNED.clear()
    spec = allpairs.MatrixSpec.for_scenario()
    c = allpairs.cells()
    pts = grid_destinations()
    rows = np.array([5, 31000, 66000])
    origins = list(zip(pts.geometry.y.to_numpy()[c[rows]], pts.geometry.x.to_numpy()[c[rows]])) + [(49.6, 0.5)]
    rng = np.random.default_rng(4)
    dest = rng.permutation(len(pts))[:20000]  # any subset, any order
    kw = dict(device=device, **spec.routing())
    full = travel_time_matrix(origins, origin_cells=None, **kw, source="r5")
    sub = travel_time_matrix(origins, origin_cells=None, destinations=dest, **kw, source="r5")
    assert sub.shape == (len(origins), len(dest))
    assert np.array_equal(np.nan_to_num(sub, nan=-1), np.nan_to_num(full[:, dest], nan=-1))
    assert np.isnan(sub[-1]).all()  # not linked: nothing reached
    assert (~np.isnan(sub[:3])).sum() > 5000  # real isochrones, not empty rows
