//! `Timetable`: a GTFS feed loaded as R5 loads it (the build module), for writing bundles without a JVM.

use super::*;
use crate::build::{gtfs::Feed, timetable::Timetable};
use pyo3::types::PyDict;

/// R5's transit layer of one GTFS feed (`TransitLayer.loadFromGtfs`): stops, routes and trip patterns numbered as
/// R5 numbers them, and a day's trips as the bundle stores them.
#[pyclass(frozen, name = "Timetable")]
pub(super) struct PyTimetable(Timetable);

fn i64_of(v: &[usize]) -> Vec<i64> {
    v.iter().map(|&x| x as i64).collect()
}

#[pymethods]
impl PyTimetable {
    /// Read the GTFS zip at `path`.
    #[new]
    fn new(py: Python<'_>, path: std::path::PathBuf) -> PyResult<Self> {
        py.allow_threads(|| Feed::read(&path).and_then(|f| Timetable::from_feed(&f)))
            .map(Self)
            .map_err(PyValueError::new_err)
    }

    /// GTFS stop_id of each stop (R5's stop index).
    #[getter]
    fn stop_ids(&self) -> Vec<String> {
        self.0.stop_ids.clone()
    }

    /// stop_name of each stop, None when empty.
    #[getter]
    fn stop_names(&self) -> Vec<Option<String>> {
        self.0.stop_names.clone()
    }

    /// (lat, lon) of each stop, NaN when missing.
    fn stop_coordinates<'py>(&self, py: Python<'py>) -> (Bound<'py, PyArray1<f64>>, Bound<'py, PyArray1<f64>>) {
        (self.0.stop_lats.clone().into_pyarray(py), self.0.stop_lons.clone().into_pyarray(py))
    }

    /// R5's routes (RouteInfo), in R5's order: a dict of lists (route_id, short_name, long_name, route_type,
    /// color, agency_name), None for empty fields.
    fn routes<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
        let r = &self.0.routes;
        let d = PyDict::new(py);
        d.set_item("route_id", r.iter().map(|x| x.route_id.clone()).collect::<Vec<_>>())?;
        d.set_item("short_name", r.iter().map(|x| x.short_name.clone()).collect::<Vec<_>>())?;
        d.set_item("long_name", r.iter().map(|x| x.long_name.clone()).collect::<Vec<_>>())?;
        d.set_item("route_type", r.iter().map(|x| x.route_type).collect::<Vec<_>>().into_pyarray(py))?;
        d.set_item("color", r.iter().map(|x| x.color.clone()).collect::<Vec<_>>())?;
        d.set_item("agency_name", r.iter().map(|x| x.agency_name.clone()).collect::<Vec<_>>())?;
        Ok(d)
    }

    /// The patterns' arrays, every day alike: pattern_route, pattern_offsets, pattern_stops, pickup, dropoff,
    /// stop_pattern_offsets, stop_patterns (R5's patternsForStop).
    fn patterns<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
        let ps = &self.0.patterns;
        let mut offsets = vec![0usize];
        for p in ps {
            offsets.push(offsets.last().unwrap() + p.stops.len());
        }
        let (spo, sp) = self.0.patterns_for_stop();
        let d = PyDict::new(py);
        d.set_item("pattern_route", ps.iter().map(|p| p.route as i32).collect::<Vec<_>>().into_pyarray(py))?;
        d.set_item("pattern_offsets", i64_of(&offsets).into_pyarray(py))?;
        d.set_item("pattern_stops", ps.iter().flat_map(|p| p.stops.iter().map(|&s| s as i32)).collect::<Vec<_>>().into_pyarray(py))?;
        d.set_item("pickup", ps.iter().flat_map(|p| p.pickup.iter().copied()).collect::<Vec<_>>().into_pyarray(py))?;
        d.set_item("dropoff", ps.iter().flat_map(|p| p.dropoff.iter().copied()).collect::<Vec<_>>().into_pyarray(py))?;
        d.set_item("stop_pattern_offsets", i64_of(&spo).into_pyarray(py))?;
        d.set_item("stop_patterns", sp.iter().map(|&p| p as i32).collect::<Vec<_>>().into_pyarray(py))?;
        Ok(d)
    }

    /// The trips of `date` (yyyymmdd) as the bundle stores them (r5_export.export_arrays): running, no_overtaking,
    /// n_trips, time_offsets, departures, arrivals. `span`: the service days "span" (the previous day's trips past
    /// midnight, the next day's before `next_day_s`).
    #[pyo3(signature = (date, span, next_day_s = 8 * 3600))]
    fn day<'py>(&self, py: Python<'py>, date: i32, span: bool, next_day_s: i32) -> PyResult<Bound<'py, PyDict>> {
        let a = py.allow_threads(|| self.0.day(date, span, next_day_s));
        let d = PyDict::new(py);
        d.set_item("running", a.running.into_pyarray(py))?;
        d.set_item("no_overtaking", a.no_overtaking.into_pyarray(py))?;
        d.set_item("n_trips", a.n_trips.into_pyarray(py))?;
        d.set_item("time_offsets", a.time_offsets.into_pyarray(py))?;
        d.set_item("departures", a.departures.into_pyarray(py))?;
        d.set_item("arrivals", a.arrivals.into_pyarray(py))?;
        Ok(d)
    }

    /// Trips R5 leaves out, by reason.
    #[getter]
    fn skipped(&self) -> std::collections::HashMap<String, usize> {
        self.0.skipped.iter().map(|(k, v)| (k.to_string(), *v)).collect()
    }
}

/// R5's `associateStops` (build::link): the stops linked into the base street layer, as R5 does it while building a
/// network. The base layer as `r5_network.export_base_streets` writes it; `stop_lats`/`stop_lons` in stop order
/// (`Timetable.stop_coordinates`). Returns the streets with the stops linked (fixed_lats, fixed_lons, from, to,
/// lengths_mm, flags, geom_offsets, geom) and `stop_vertex`, each stop's vertex (-1: not linked).
#[pyfunction]
#[allow(clippy::too_many_arguments)]
pub(super) fn link_stops<'py>(
    py: Python<'py>,
    fixed_lats: PyReadonlyArray1<i32>,
    fixed_lons: PyReadonlyArray1<i32>,
    from: PyReadonlyArray1<i32>,
    to: PyReadonlyArray1<i32>,
    lengths_mm: PyReadonlyArray1<i32>,
    flags: PyReadonlyArray1<i32>,
    geom_offsets: PyReadonlyArray1<i64>,
    geom: PyReadonlyArray1<i32>,
    stop_lats: PyReadonlyArray1<f64>,
    stop_lons: PyReadonlyArray1<f64>,
) -> PyResult<Bound<'py, PyDict>> {
    let offsets = usize_vec(geom_offsets, "geom_offsets")?;
    let flags = i32_vec(flags)?;
    let snapper = crate::snap::Snapper::new(
        i32_vec(fixed_lats)?, i32_vec(fixed_lons)?, i32_vec(from)?, i32_vec(to)?, i32_vec(lengths_mm)?, &flags,
        offsets, i32_vec(geom)?,
    )
    .map_err(PyValueError::new_err)?;
    let (lats, lons) = (stop_lats.as_slice()?.to_vec(), stop_lons.as_slice()?.to_vec());
    if lats.len() != lons.len() {
        return Err(PyValueError::new_err("stop_lats and stop_lons differ in length"));
    }
    let l = py.allow_threads(|| crate::build::link::link_stops(snapper, flags, &lats, &lons));
    let (la, lo, f, t, len, go, g) = l.streets.into_arrays();
    let d = PyDict::new(py);
    d.set_item("fixed_lats", la.into_pyarray(py))?;
    d.set_item("fixed_lons", lo.into_pyarray(py))?;
    d.set_item("from", f.into_pyarray(py))?;
    d.set_item("to", t.into_pyarray(py))?;
    d.set_item("lengths_mm", len.into_pyarray(py))?;
    d.set_item("flags", l.flags.into_pyarray(py))?;
    d.set_item("geom_offsets", i64_of(&go).into_pyarray(py))?;
    d.set_item("geom", g.into_pyarray(py))?;
    d.set_item("stop_vertex", l.stop_vertex.into_pyarray(py))?;
    Ok(d)
}

/// R5's `TransferFinder.findTransfers` (build::transfers): the walking transfers out of each stop, within 1 km,
/// only the closest stop of each pattern. The streets with the stops linked (`link_stops`; R5's flags as they are
/// while the network is built), each stop's vertex, the patterns at each stop (`Timetable.patterns`'
/// stop_pattern_offsets, stop_patterns). Returns (offsets, packed): per stop, (target stop, mm) pairs sorted by
/// target, as the bundle's street_transfer_offsets and street_transfers before IDFM's times.
#[pyfunction]
#[allow(clippy::too_many_arguments)]
#[pyo3(signature = (from, to, lengths_mm, flags, n_vertices, stop_vertex, stop_pattern_offsets, stop_patterns, limit_mm = crate::build::transfers::TRANSFER_DISTANCE_LIMIT_MM))]
pub(super) fn find_transfers<'py>(
    py: Python<'py>,
    from: PyReadonlyArray1<i32>,
    to: PyReadonlyArray1<i32>,
    lengths_mm: PyReadonlyArray1<i32>,
    flags: PyReadonlyArray1<i32>,
    n_vertices: usize,
    stop_vertex: PyReadonlyArray1<i32>,
    stop_pattern_offsets: PyReadonlyArray1<i64>,
    stop_patterns: PyReadonlyArray1<i32>,
    limit_mm: i32,
) -> PyResult<(Bound<'py, PyArray1<i64>>, Bound<'py, PyArray1<i32>>)> {
    let g = crate::streets::WalkGraph::new(from.as_slice()?, to.as_slice()?, lengths_mm.as_slice()?, flags.as_slice()?, n_vertices)
        .map_err(PyValueError::new_err)?;
    let sv = i32_vec(stop_vertex)?;
    let po = usize_vec(stop_pattern_offsets, "stop_pattern_offsets")?;
    let pats: Vec<u32> = stop_patterns.as_slice()?.iter().map(|&p| p as u32).collect();
    check_csr(&po, sv.len(), pats.len(), "stop_pattern_offsets")?;
    let (off, packed) = py.allow_threads(|| crate::build::transfers::find_transfers(&g, &sv, &po, &pats, limit_mm));
    Ok((i64_of(&off).into_pyarray(py), packed.into_pyarray(py)))
}

/// The stop ids of a GTFS zip in R5's stop order, from stops.txt alone (R5's stop index without loading the feed).
#[pyfunction]
pub(super) fn gtfs_stop_ids(py: Python<'_>, path: std::path::PathBuf) -> PyResult<Vec<String>> {
    py.allow_threads(|| Feed::read_stop_ids(&path)).map_err(PyValueError::new_err)
}

/// The base street layer of an OSM PBF extract (build::osm: R5's `loadFromOsm` without park-and-ride), as
/// `r5_network.export_base_streets` exported R5's: fixed_lats, fixed_lons, from, to, lengths_mm, osmids, flags (2 per
/// pair), geom_offsets, geom; and `counts`, what the build counted. The extract must be sorted (osmium's order).
#[pyfunction]
#[pyo3(signature = (path, threads = 4))]
pub(super) fn osm_streets(py: Python<'_>, path: std::path::PathBuf, threads: usize) -> PyResult<Bound<'_, PyDict>> {
    let (s, c) = py
        .allow_threads(|| {
            let file = std::fs::read(&path).map_err(|e| format!("{}: {e}", path.display()))?;
            crate::build::osm::build(&file, threads)
        })
        .map_err(PyValueError::new_err)?;
    let d = PyDict::new(py);
    d.set_item("fixed_lats", s.fixed_lats.into_pyarray(py))?;
    d.set_item("fixed_lons", s.fixed_lons.into_pyarray(py))?;
    d.set_item("from", s.from.into_pyarray(py))?;
    d.set_item("to", s.to.into_pyarray(py))?;
    d.set_item("lengths_mm", s.lengths_mm.into_pyarray(py))?;
    d.set_item("osmids", s.osmids.into_pyarray(py))?;
    d.set_item("flags", s.flags.into_pyarray(py))?;
    d.set_item("geom_offsets", s.geom_offsets.into_pyarray(py))?;
    d.set_item("geom", s.geom.into_pyarray(py))?;
    let k = PyDict::new(py);
    k.set_item("nodes", c.nodes)?;
    k.set_item("ways", c.ways)?;
    k.set_item("routable_ways", c.routable_ways)?;
    k.set_item("ways_without_permissions", c.ways_without_permissions)?;
    k.set_item("missing_nodes", c.missing_nodes)?;
    k.set_item("pruned_vertices", c.pruned_vertices.to_vec())?;
    d.set_item("counts", k)?;
    Ok(d)
}
