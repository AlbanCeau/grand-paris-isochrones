//! `Egress`: destination points, their linkage and egress table; propagation, CPU and GPU.

use super::*;
use super::rider::{PyPlanner, PyRider};

/// Destination points for the port of R5's propagation: how they are linked
/// to the streets, and their egress cost table (stops nearby, in mm).
/// Build it with `idf_transit.fastraptor.export_egress`.
#[pyclass(frozen, name = "Egress")]
pub(super) struct PyEgress {
    pub(super) link: Linkage,
    pub(super) table: EgressTable,
    #[cfg(feature = "gpu")]
    pub(super) gpu: std::sync::Mutex<Option<crate::gpu::GpuPropagator>>,
    #[cfg(feature = "gpu")]
    pub(super) gpu_order: std::sync::Mutex<Option<Vec<u32>>>,
}

#[pymethods]
impl PyEgress {
    #[new]
    #[allow(clippy::too_many_arguments)]
    fn new(
        edge: PyReadonlyArray1<i32>,
        vertex0: PyReadonlyArray1<i32>,
        vertex1: PyReadonlyArray1<i32>,
        distance0_mm: PyReadonlyArray1<i32>,
        distance1_mm: PyReadonlyArray1<i32>,
        distance_to_edge_mm: PyReadonlyArray1<i32>,
        table_offsets: PyReadonlyArray1<i64>,
        table_stops: PyReadonlyArray1<i32>,
        table_costs_mm: PyReadonlyArray1<i32>,
    ) -> PyResult<Self> {
        let link = linkage([edge, vertex0, vertex1, distance0_mm, distance1_mm, distance_to_edge_mm])?;
        let offsets = usize_vec(table_offsets, "table_offsets")?;
        let (stops, costs_mm) = (table_stops.as_slice()?, table_costs_mm.as_slice()?);
        check_table(&link, &offsets, stops, costs_mm)?;
        Ok(Self::of(link, EgressTable { offsets, stops: stops.to_vec(), costs_mm: costs_mm.to_vec() }))
    }

    /// `Egress(...)` without the entries `prune_mask` would drop for `transits` (the same minutes, tags and hover
    /// routes), read from the arrays given and only those kept copied: no whole table in memory first, and no mask
    /// and copies through numpy (Bundle's load, its arrays mapped from the bundle's files).
    #[staticmethod]
    #[allow(clippy::too_many_arguments)]
    #[pyo3(signature = (edge, vertex0, vertex1, distance0_mm, distance1_mm, distance_to_edge_mm, table_offsets,
                        table_stops, table_costs_mm, transits, *, walk_mm, limit_s, tol_s=0))]
    fn pruned_from<'py>(
        py: Python<'py>,
        edge: PyReadonlyArray1<i32>,
        vertex0: PyReadonlyArray1<i32>,
        vertex1: PyReadonlyArray1<i32>,
        distance0_mm: PyReadonlyArray1<i32>,
        distance1_mm: PyReadonlyArray1<i32>,
        distance_to_edge_mm: PyReadonlyArray1<i32>,
        table_offsets: PyReadonlyArray1<i64>,
        table_stops: PyReadonlyArray1<i32>,
        table_costs_mm: PyReadonlyArray1<i32>,
        transits: Vec<PyRef<'py, PyTransit>>,
        walk_mm: i32,
        limit_s: i32,
        tol_s: i32,
    ) -> PyResult<Self> {
        if walk_mm <= 0 {
            return Err(PyValueError::new_err("walk_mm must be positive"));
        }
        let link = linkage([edge, vertex0, vertex1, distance0_mm, distance1_mm, distance_to_edge_mm])?;
        let offsets = usize_vec(table_offsets, "table_offsets")?;
        let (stops, costs_mm) = (table_stops.as_slice()?, table_costs_mm.as_slice()?);
        check_table(&link, &offsets, stops, costs_mm)?;
        let ts: Vec<&Transit> = transits.iter().map(|t| &t.inner).collect();
        let view = crate::prune::TableView { offsets: &offsets, stops, costs_mm };
        let table = py.allow_threads(|| {
            let keep = crate::prune::egress_keep_within(view, walk_mm, limit_s, &ts, tol_s);
            crate::prune::filter(view, &keep)
        });
        Ok(Self::of(link, table))
    }

    #[getter]
    fn n_points(&self) -> usize {
        self.link.edge.len()
    }

    /// Which egress table entries can ever give a point its best time
    /// (prune.rs: dropping the others changes no minute and no hover route),
    /// over every timetable in `transits`.
    #[pyo3(signature = (transits, *, walk_mm, limit_s, tol_s=0))]
    fn prune_mask<'py>(&self, py: Python<'py>, transits: Vec<PyRef<'py, PyTransit>>, walk_mm: i32, limit_s: i32,
                       tol_s: i32) -> PyResult<Bound<'py, PyArray1<bool>>> {
        if walk_mm <= 0 {
            return Err(PyValueError::new_err("walk_mm must be positive"));
        }
        let ts: Vec<&Transit> = transits.iter().map(|t| &t.inner).collect();
        let keep = py.allow_threads(|| crate::prune::egress_keep_within(&self.table, walk_mm, limit_s, &ts, tol_s));
        Ok(keep.into_pyarray(py))
    }

    /// Direct (street-only) travel time in seconds to each point
    /// (LinkedPointSet.eval). `vertex_times` is dense over street vertices.
    #[pyo3(signature = (vertex_times, *, on_street_mm_per_s, off_street_mm_per_s, origin_split=None))]
    fn direct_times<'py>(
        &self,
        py: Python<'py>,
        vertex_times: PyReadonlyArray1<i32>,
        on_street_mm_per_s: i32,
        off_street_mm_per_s: i32,
        origin_split: Option<(i32, i32, i32)>,
    ) -> PyResult<Bound<'py, PyArray1<i32>>> {
        let vt = vertex_times.as_slice()?;
        self.check_vertices(vt.len())?;
        if on_street_mm_per_s <= 0 || off_street_mm_per_s <= 0 {
            return Err(PyValueError::new_err("speeds must be positive"));
        }
        let origin =
            origin_split.map(|(edge, distance0_mm, distance_to_edge_mm)| OriginSplit {
                edge,
                distance0_mm,
                distance_to_edge_mm,
            });
        let out = py.allow_threads(|| {
            direct_times(
                &self.link,
                vt,
                on_street_mm_per_s,
                off_street_mm_per_s,
                origin,
            )
        });
        Ok(out.into_pyarray(py))
    }

    /// Travel time percentiles in whole minutes to each point, shape
    /// (n_percentiles, n_points), UNREACHED kept: R5's PerTargetPropagater +
    /// TravelTimeReducer. `stop_times` is FastRaptorWorker's output
    /// (iterations x stops); `direct` the street-only times in seconds.
    #[allow(clippy::too_many_arguments)]
    #[pyo3(signature = (stop_times, direct, *, speed_mm_per_s, egress_limit_s, max_travel_time_s, percentiles))]
    fn propagate<'py>(
        &self,
        py: Python<'py>,
        stop_times: PyReadonlyArray2<i32>,
        direct: PyReadonlyArray1<i32>,
        speed_mm_per_s: i32,
        egress_limit_s: i32,
        max_travel_time_s: i32,
        percentiles: Vec<f64>,
    ) -> PyResult<Bound<'py, PyArray2<i32>>> {
        let shape = stop_times.shape().to_vec();
        let (n_it, n_stops) = (shape[0], shape[1]);
        let st = stop_times.as_slice()?;
        let d = direct.as_slice()?;
        if d.len() != self.link.edge.len() || n_it == 0 || speed_mm_per_s <= 0 {
            return Err(PyValueError::new_err("bad propagation inputs"));
        }
        if self.table.stops.iter().any(|&s| s as usize >= n_stops) {
            return Err(PyValueError::new_err(
                "egress table refers to a stop beyond stop_times",
            ));
        }
        if percentiles.is_empty() || percentiles.iter().any(|&p| !(p == crate::propagation::TIMED || (p > 0.0 && p <= 100.0))) {
            return Err(PyValueError::new_err("percentiles must be in (0, 100], or 0 for a timed departure"));
        }
        let params = PropagationParams {
            speed_mm_per_s,
            egress_limit_s,
            max_travel_time_s,
        };
        let rows = py.allow_threads(|| {
            propagate(&self.table, st, n_it, n_stops, d, params, &percentiles)
        });
        let n_points = d.len();
        let flat: Vec<i32> = rows.into_iter().flatten().collect();
        let arr = numpy::ndarray::Array2::from_shape_vec((percentiles.len(), n_points), flat)
            .map_err(|e| PyValueError::new_err(e.to_string()))?;
        Ok(arr.into_pyarray(py))
    }

    /// `propagate` for a timed departure (propagation::propagate_timed_by_stop): (minutes by rank, uint8 (TIMED_RANKS,
    /// n_points), 255 not reached; trip counts, (n_points,)). Row `timed_rank(n, n_ref)` against a compared network.
    #[allow(clippy::too_many_arguments)]
    #[pyo3(signature = (stop_times, direct, *, speed_mm_per_s, egress_limit_s, max_travel_time_s))]
    fn propagate_timed<'py>(
        &self,
        py: Python<'py>,
        stop_times: PyReadonlyArray2<i32>,
        direct: PyReadonlyArray1<i32>,
        speed_mm_per_s: i32,
        egress_limit_s: i32,
        max_travel_time_s: i32,
    ) -> PyResult<(Bound<'py, PyArray2<u8>>, Bound<'py, PyArray1<u8>>)> {
        let shape = stop_times.shape().to_vec();
        let (n_it, n_stops) = (shape[0], shape[1]);
        let d = direct.as_slice()?;
        if d.len() != self.link.edge.len() || n_it == 0 || speed_mm_per_s <= 0 {
            return Err(PyValueError::new_err("bad propagation inputs"));
        }
        if self.table.stops.iter().any(|&s| s as usize >= n_stops) {
            return Err(PyValueError::new_err("egress table refers to a stop beyond stop_times"));
        }
        let by_stop = crate::propagation::stop_major(stop_times.as_slice()?, n_it, n_stops);
        let params = PropagationParams { speed_mm_per_s, egress_limit_s, max_travel_time_s };
        let (m, c) = py.allow_threads(|| {
            crate::propagation::propagate_timed_by_stop(&self.table, &by_stop, n_it, n_stops, d, params)
        });
        let m = numpy::ndarray::Array2::from_shape_vec((crate::propagation::TIMED_RANKS, d.len()), m)
            .map_err(|e| PyValueError::new_err(e.to_string()))?;
        Ok((m.into_pyarray(py), c.into_pyarray(py)))
    }

    /// `propagate` for one percentile with each point's line tag (`Transit.route_tagged`):
    /// the tag of the journey giving the point its time; 0 when walking is as fast.
    /// Returns (minutes, tags), each (n_points,).
    #[allow(clippy::too_many_arguments)]
    #[pyo3(signature = (stop_times, stop_tags, direct, *, speed_mm_per_s, egress_limit_s, max_travel_time_s, percentile))]
    fn propagate_tagged<'py>(
        &self,
        py: Python<'py>,
        stop_times: PyReadonlyArray2<i32>,
        stop_tags: PyReadonlyArray2<i32>,
        direct: PyReadonlyArray1<i32>,
        speed_mm_per_s: i32,
        egress_limit_s: i32,
        max_travel_time_s: i32,
        percentile: f64,
    ) -> PyResult<(Bound<'py, PyArray1<i32>>, Bound<'py, PyArray1<i32>>)> {
        let shape = stop_times.shape().to_vec();
        let (n_it, n_stops) = (shape[0], shape[1]);
        if stop_tags.shape() != shape.as_slice() {
            return Err(PyValueError::new_err("stop_tags must have stop_times' shape"));
        }
        let st = stop_times.as_slice()?;
        let sg = stop_tags.as_slice()?;
        let d = direct.as_slice()?;
        if d.len() != self.link.edge.len() || n_it == 0 || speed_mm_per_s <= 0 {
            return Err(PyValueError::new_err("bad propagation inputs"));
        }
        if self.table.stops.iter().any(|&s| s as usize >= n_stops) {
            return Err(PyValueError::new_err("egress table refers to a stop beyond stop_times"));
        }
        if !(percentile == crate::propagation::TIMED || (percentile > 0.0 && percentile <= 100.0)) {
            return Err(PyValueError::new_err("percentile must be in (0, 100], or 0 for a timed departure"));
        }
        let params = PropagationParams { speed_mm_per_s, egress_limit_s, max_travel_time_s };
        let (m, g) = py.allow_threads(|| {
            crate::propagation::propagate_tagged(&self.table, st, sg, n_it, n_stops, d, params, percentile)
        });
        Ok((m.into_pyarray(py), g.into_pyarray(py)))
    }

    /// The timed rider's map at these points (rider::rider_minutes, ticket #60; the finer map's in timed mode): `rider`
    /// a click's search (`Query.rider`, its timetable's stops numbered as this table's), `direct` the click's walk to
    /// the points. Returns (minutes by rank, uint8 (TIMED_RANKS, points), 255 not reached; trip counts), as
    /// `Query.rider_minutes` for the grid.
    #[pyo3(signature = (planner, rider, direct, *, speed_mm_per_s, egress_limit_s, max_travel_time_s))]
    #[allow(clippy::too_many_arguments)]
    fn rider_minutes<'py>(&self, py: Python<'py>, planner: &PyPlanner, rider: &PyRider, direct: PyReadonlyArray1<i32>,
                          speed_mm_per_s: i32, egress_limit_s: i32, max_travel_time_s: i32)
                          -> PyResult<(Bound<'py, PyArray2<u8>>, Bound<'py, PyArray1<u8>>)> {
        let (d, n_stops, params) = self.rider_inputs(rider, &direct, speed_mm_per_s, egress_limit_s, max_travel_time_s)?;
        let early_s = planner.inner.rules.early_s;
        let (m, c) = py.allow_threads(|| crate::rider::rider_minutes(&self.table, &rider.times, n_stops, d, params, early_s));
        let m = numpy::ndarray::Array2::from_shape_vec((crate::propagation::TIMED_RANKS, d.len()), m)
            .map_err(|e| PyValueError::new_err(e.to_string()))?;
        Ok((m.into_pyarray(py), c.into_pyarray(py)))
    }

    /// `rider_minutes` with each point's line tag (rider::rider_minutes_tagged): (minutes, UNREACHED kept; tags), as
    /// `Query.rider_minutes_tagged`. `rider`: searched with `pattern_tags`.
    #[pyo3(signature = (planner, rider, direct, *, speed_mm_per_s, egress_limit_s, max_travel_time_s))]
    #[allow(clippy::too_many_arguments)]
    fn rider_minutes_tagged<'py>(&self, py: Python<'py>, planner: &PyPlanner, rider: &PyRider, direct: PyReadonlyArray1<i32>,
                                 speed_mm_per_s: i32, egress_limit_s: i32, max_travel_time_s: i32)
                                 -> PyResult<(Bound<'py, PyArray1<i32>>, Bound<'py, PyArray1<i32>>)> {
        if !rider.times.tagged() {
            return Err(PyValueError::new_err("the rider was searched without pattern_tags"));
        }
        let (d, n_stops, params) = self.rider_inputs(rider, &direct, speed_mm_per_s, egress_limit_s, max_travel_time_s)?;
        let early_s = planner.inner.rules.early_s;
        let (m, g) = py.allow_threads(|| {
            crate::rider::rider_minutes_tagged(&self.table, &rider.times, n_stops, d, params, early_s)
        });
        Ok((m.into_pyarray(py), g.into_pyarray(py)))
    }

    #[cfg(feature = "gpu")]
    /// GPU version of `propagate` for a batch of origins: `stop_times`
    /// (origins, stops, iterations), i.e. stop-major, `direct` (origins,
    /// points); returns (origins, percentiles, points). Byte-identical to `propagate`.
    #[allow(clippy::too_many_arguments)]
    #[pyo3(signature = (stop_times, direct, *, speed_mm_per_s, egress_limit_s, max_travel_time_s, percentiles))]
    fn propagate_gpu<'py>(
        &self,
        py: Python<'py>,
        stop_times: PyReadonlyArray3<i32>,
        direct: PyReadonlyArray2<i32>,
        speed_mm_per_s: i32,
        egress_limit_s: i32,
        max_travel_time_s: i32,
        percentiles: Vec<f64>,
    ) -> PyResult<Bound<'py, PyArray3<i32>>> {
        let shape = stop_times.shape().to_vec();
        let (n_orig, n_stops, n_it) = (shape[0], shape[1], shape[2]);
        let n_points = self.link.edge.len();
        if direct.shape() != [n_orig, n_points] || n_it == 0 || speed_mm_per_s <= 0 {
            return Err(PyValueError::new_err("bad batch shapes or parameters"));
        }
        if self.table.stops.iter().any(|&s| s as usize >= n_stops) {
            return Err(PyValueError::new_err(
                "egress table refers to a stop beyond stop_times",
            ));
        }
        if percentiles.is_empty()
            || percentiles.len() > 4
            || percentiles.iter().any(|&p| !(p > 0.0 && p <= 100.0))
        {
            return Err(PyValueError::new_err("1 to 4 percentiles in (0, 100]"));
        }
        let (st, d) = (stop_times.as_slice()?, direct.as_slice()?);
        let (table, cell) = (&self.table, &self.gpu);
        let order = self
            .gpu_order
            .lock()
            .map_err(|_| PyValueError::new_err("poisoned"))?
            .clone();
        let flat = py
            .allow_threads(|| {
                let mut guard = cell.lock().map_err(|_| "GPU state poisoned".to_string())?;
                let stale = guard.as_ref().is_none_or(|g| {
                    g.speed_mm_per_s != speed_mm_per_s || g.egress_limit_s != egress_limit_s
                });
                if stale {
                    *guard = Some(crate::gpu::GpuPropagator::new(
                        table,
                        speed_mm_per_s,
                        egress_limit_s,
                        order.as_deref(),
                    )?);
                }
                guard.as_mut().unwrap().propagate(
                    st,
                    n_orig,
                    n_it,
                    n_stops,
                    d,
                    max_travel_time_s,
                    &percentiles,
                )
            })
            .map_err(PyValueError::new_err)?;
        let arr =
            numpy::ndarray::Array3::from_shape_vec((n_orig, percentiles.len(), n_points), flat)
                .map_err(|e| PyValueError::new_err(e.to_string()))?;
        Ok(arr.into_pyarray(py))
    }

    #[cfg(feature = "gpu")]
    /// Processing order of the points on the GPU (a permutation), e.g. a
    /// Z-order curve over their grid positions. Only affects speed.
    fn set_gpu_order(&self, order: PyReadonlyArray1<u32>) -> PyResult<()> {
        let o = order.as_slice()?.to_vec();
        if o.len() != self.link.edge.len() {
            return Err(PyValueError::new_err("order must have one entry per point"));
        }
        *self
            .gpu_order
            .lock()
            .map_err(|_| PyValueError::new_err("poisoned"))? = Some(o);
        *self
            .gpu
            .lock()
            .map_err(|_| PyValueError::new_err("poisoned"))? = None; // rebuild on next call
        Ok(())
    }

    #[cfg(feature = "gpu")]
    /// Free the per-batch GPU buffers (stop times, walk-only times, results);
    /// the egress table stays on the GPU. Reallocated by the next call.
    fn release_gpu(&self) -> PyResult<()> {
        if let Some(g) = self.gpu.lock().map_err(|_| PyValueError::new_err("poisoned"))?.as_mut() {
            g.release();
        }
        Ok(())
    }

    #[cfg(feature = "gpu")]
    /// Name of the GPU adapter, once `propagate_gpu` has been called.
    #[getter]
    fn gpu_adapter(&self) -> Option<String> {
        self.gpu
            .lock()
            .ok()?
            .as_ref()
            .map(|g| g.adapter_name.clone())
    }
}

/// The linkage's six arrays, copied, of one length.
fn linkage(a: [PyReadonlyArray1<i32>; 6]) -> PyResult<Linkage> {
    let [edge, vertex0, vertex1, distance0_mm, distance1_mm, distance_to_edge_mm] = a;
    let link = Linkage {
        edge: i32_vec(edge)?,
        vertex0: i32_vec(vertex0)?,
        vertex1: i32_vec(vertex1)?,
        distance0_mm: i32_vec(distance0_mm)?,
        distance1_mm: i32_vec(distance1_mm)?,
        distance_to_edge_mm: i32_vec(distance_to_edge_mm)?,
    };
    let n = link.edge.len();
    if [&link.vertex0, &link.vertex1, &link.distance0_mm, &link.distance1_mm, &link.distance_to_edge_mm]
        .iter()
        .any(|v| v.len() != n)
    {
        return Err(PyValueError::new_err("array lengths are inconsistent"));
    }
    Ok(link)
}

/// An egress table for `link`'s points: offsets over them, no negative stop or cost.
fn check_table(link: &Linkage, offsets: &[usize], stops: &[i32], costs_mm: &[i32]) -> PyResult<()> {
    if stops.len() != costs_mm.len() {
        return Err(PyValueError::new_err("array lengths are inconsistent"));
    }
    check_csr(offsets, link.edge.len(), stops.len(), "table_offsets")?;
    if stops.iter().any(|&s| s < 0) || costs_mm.iter().any(|&c| c < 0) {
        return Err(PyValueError::new_err("negative stop index or cost"));
    }
    Ok(())
}

impl PyEgress {
    fn of(link: Linkage, table: EgressTable) -> Self {
        PyEgress {
            link,
            table,
            #[cfg(feature = "gpu")]
            gpu: std::sync::Mutex::new(None),
            #[cfg(feature = "gpu")]
            gpu_order: std::sync::Mutex::new(None),
        }
    }

    pub(super) fn check_vertices(&self, n_vertices: usize) -> PyResult<()> {
        let bad = |v: &Vec<i32>| {
            v.iter()
                .zip(&self.link.edge)
                .any(|(&x, &e)| e >= 0 && (x < 0 || x as usize >= n_vertices))
        };
        if bad(&self.link.vertex0) || bad(&self.link.vertex1) {
            return Err(PyValueError::new_err("vertex index beyond vertex_times"));
        }
        Ok(())
    }
}

impl PyEgress {
    /// `rider_minutes`' checks: the walk to the points, the rider's stop count, the propagation's parameters.
    fn rider_inputs<'a>(&self, rider: &PyRider, direct: &'a PyReadonlyArray1<i32>, speed_mm_per_s: i32, egress_limit_s: i32,
                        max_travel_time_s: i32) -> PyResult<(&'a [i32], usize, PropagationParams)> {
        let d = direct.as_slice()?;
        let n_it = rider.times.n_it;
        if d.len() != self.link.edge.len() || n_it == 0 || speed_mm_per_s <= 0 {
            return Err(PyValueError::new_err("bad propagation inputs"));
        }
        let n_stops = rider.times.len() / n_it;
        if self.table.stops.iter().any(|&s| s as usize >= n_stops) {
            return Err(PyValueError::new_err("egress table refers to a stop beyond the rider's"));
        }
        Ok((d, n_stops, PropagationParams { speed_mm_per_s, egress_limit_s, max_travel_time_s }))
    }
}
