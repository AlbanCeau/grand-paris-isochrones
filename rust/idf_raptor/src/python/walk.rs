//! `WalkGraph`: the walkable street graph (walk times, stop egress, fine lattice points).

use super::*;

pub(super) fn check_points(p: &crate::fine::Points, n_vertices: usize) -> PyResult<()> {
    let n = p.edge.len();
    if [p.v0.len(), p.v1.len(), p.d0.len(), p.d1.len(), p.dte.len(), p.lat.len(), p.lon.len()].iter().any(|&l| l != n) {
        return Err(PyValueError::new_err("point arrays differ in length"));
    }
    if (0..n).any(|i| p.edge[i] >= 0 && (p.v0[i] < 0 || p.v1[i] < 0 || p.v0[i] as usize >= n_vertices
                                          || p.v1[i] as usize >= n_vertices)) {
        return Err(PyValueError::new_err("point linked to a vertex out of range"));
    }
    Ok(())
}

/// R5's walkable street graph, for stop distance tables (see the streets
/// module). Arrays from R5's EdgeStore: per edge pair `from`, `to`,
/// `lengths_mm`; per directed edge `flags`.
#[pyclass(frozen, name = "WalkGraph")]
pub(super) struct PyWalkGraph(pub(super) crate::streets::WalkGraph);

#[pymethods]
impl PyWalkGraph {
    #[new]
    fn new(
        from: PyReadonlyArray1<i32>,
        to: PyReadonlyArray1<i32>,
        lengths_mm: PyReadonlyArray1<i32>,
        flags: PyReadonlyArray1<i32>,
        n_vertices: usize,
    ) -> PyResult<Self> {
        crate::streets::WalkGraph::new(from.as_slice()?, to.as_slice()?, lengths_mm.as_slice()?, flags.as_slice()?, n_vertices)
            .map(Self)
            .map_err(PyValueError::new_err)
    }

    /// R5's walk search from an origin (see ``streets::walk_times``):
    /// seconds to every vertex (UNREACHED if not reached). ``seeds``: the
    /// two ends of the origin's edge and their times.
    fn walk_times<'py>(
        &self,
        py: Python<'py>,
        seeds: Vec<(i32, i32)>,
        speed_m_per_s: f32,
        limit_s: i32,
    ) -> Bound<'py, PyArray1<i32>> {
        let out = py.allow_threads(|| crate::streets::walk_times(&self.0, &seeds, speed_m_per_s, limit_s));
        out.into_pyarray(py)
    }

    /// R5's stop distance tables from these street vertices (negative:
    /// unlinked stop, empty table): CSR (offsets, vertices, mm), each
    /// table sorted by vertex.
    /// Egress costs (mm) from stops to any points (fine::stop_egress): `origins` the stops' street
    /// vertices, `envs` (n, 4) their envelopes (min lat, max lat, min lon, max lon, degrees); the
    /// points' linkage and coordinates. Returns (point, stop index, cost) arrays.
    #[allow(clippy::too_many_arguments)]
    #[pyo3(signature = (origins, envs, edge, v0, v1, d0, d1, dte, lat, lon, limit_mm = crate::streets::DISTANCE_TABLE_LIMIT_MM))]
    fn stop_egress<'py>(&self, py: Python<'py>, origins: PyReadonlyArray1<i32>, envs: PyReadonlyArray2<f64>,
                        edge: PyReadonlyArray1<i32>, v0: PyReadonlyArray1<i32>, v1: PyReadonlyArray1<i32>,
                        d0: PyReadonlyArray1<i32>, d1: PyReadonlyArray1<i32>, dte: PyReadonlyArray1<i32>,
                        lat: PyReadonlyArray1<f64>, lon: PyReadonlyArray1<f64>, limit_mm: i32)
                        -> PyResult<(Bound<'py, PyArray1<u32>>, Bound<'py, PyArray1<u32>>, Bound<'py, PyArray1<i32>>)> {
        let o = origins.as_slice()?;
        let e = envs.as_slice()?;
        if envs.shape() != [o.len(), 4] {
            return Err(PyValueError::new_err("envs: one (min lat, max lat, min lon, max lon) per origin"));
        }
        let envs: Vec<[f64; 4]> = e.chunks(4).map(|c| [c[0], c[1], c[2], c[3]]).collect();
        let pts = crate::fine::Points { edge: edge.as_slice()?, v0: v0.as_slice()?, v1: v1.as_slice()?,
            d0: d0.as_slice()?, d1: d1.as_slice()?, dte: dte.as_slice()?, lat: lat.as_slice()?, lon: lon.as_slice()? };
        check_points(&pts, self.0.n_vertices())?;
        if o.iter().any(|&v| v >= self.0.n_vertices() as i32) {
            return Err(PyValueError::new_err("origin vertex out of range"));
        }
        let t = py.allow_threads(|| crate::fine::stop_egress(&self.0, o, &envs, limit_mm, &pts));
        let (a, b, c): (Vec<u32>, Vec<u32>, Vec<i32>) = (t.iter().map(|x| x.0).collect(), t.iter().map(|x| x.1).collect(),
                                                         t.iter().map(|x| x.2).collect());
        Ok((a.into_pyarray(py), b.into_pyarray(py), c.into_pyarray(py)))
    }

    /// The points' whole egress table (fine::egress_points), CSR by point: (offsets, stops, costs).
    /// `exits`: None, or (edge, v0, v1, d0, d1, dte, offsets, stops, mm) of the exits near the points.
    #[allow(clippy::too_many_arguments, clippy::type_complexity)]
    #[pyo3(signature = (origins, stop_ids, envs, exit_stops, edge, v0, v1, d0, d1, dte, lat, lon, exits = None, limit_mm = crate::streets::DISTANCE_TABLE_LIMIT_MM))]
    fn egress_points<'py>(&self, py: Python<'py>, origins: PyReadonlyArray1<i32>, stop_ids: PyReadonlyArray1<i32>,
                          envs: PyReadonlyArray2<f64>, exit_stops: PyReadonlyArray1<i32>,
                          edge: PyReadonlyArray1<i32>, v0: PyReadonlyArray1<i32>, v1: PyReadonlyArray1<i32>,
                          d0: PyReadonlyArray1<i32>, d1: PyReadonlyArray1<i32>, dte: PyReadonlyArray1<i32>,
                          lat: PyReadonlyArray1<f64>, lon: PyReadonlyArray1<f64>,
                          exits: Option<(PyReadonlyArray1<i32>, PyReadonlyArray1<i32>, PyReadonlyArray1<i32>,
                                         PyReadonlyArray1<i32>, PyReadonlyArray1<i32>, PyReadonlyArray1<i32>,
                                         PyReadonlyArray1<i64>, PyReadonlyArray1<i32>, PyReadonlyArray1<i64>)>,
                          limit_mm: i32)
                          -> PyResult<(Bound<'py, PyArray1<i64>>, Bound<'py, PyArray1<i32>>, Bound<'py, PyArray1<i32>>)> {
        let o = origins.as_slice()?;
        let ids = stop_ids.as_slice()?;
        if envs.shape() != [o.len(), 4] || ids.len() != o.len() {
            return Err(PyValueError::new_err("origins, stop_ids and envs (n, 4) must agree"));
        }
        let envs: Vec<[f64; 4]> = envs.as_slice()?.chunks(4).map(|c| [c[0], c[1], c[2], c[3]]).collect();
        let xs = exit_stops.as_slice()?;
        if xs.windows(2).any(|w| w[0] > w[1]) {
            return Err(PyValueError::new_err("exit_stops must be sorted"));
        }
        let pts = crate::fine::Points { edge: edge.as_slice()?, v0: v0.as_slice()?, v1: v1.as_slice()?,
            d0: d0.as_slice()?, d1: d1.as_slice()?, dte: dte.as_slice()?, lat: lat.as_slice()?, lon: lon.as_slice()? };
        check_points(&pts, self.0.n_vertices())?;
        let nv = self.0.n_vertices();
        if o.iter().any(|&v| v >= nv as i32) {
            return Err(PyValueError::new_err("origin vertex out of range"));
        }
        let ex = match &exits {
            None => None,
            Some((e, a, b, c0, c1, t, off, st, mm)) => {
                let off: Vec<usize> = off.as_slice()?.iter().map(|&x| x as usize).collect();
                let (e, a, b) = (e.as_slice()?, a.as_slice()?, b.as_slice()?);
                if off.len() != e.len() + 1 || off.last().copied() != Some(st.len()) || st.len() != mm.len()
                    || (0..e.len()).any(|i| e[i] >= 0 && (a[i] < 0 || b[i] < 0 || a[i] as usize >= nv || b[i] as usize >= nv)) {
                    return Err(PyValueError::new_err("bad exits"));
                }
                Some((off, e, a, b, c0.as_slice()?, c1.as_slice()?, t.as_slice()?, st.as_slice()?, mm.as_slice()?))
            }
        };
        let g = &self.0;
        let (off, st, co) = py.allow_threads(|| {
            let exits = ex.as_ref().map(|(off, e, a, b, c0, c1, t, st, mm)| crate::fine::Exits {
                edge: e, v0: a, v1: b, d0: c0, d1: c1, dte: t, offsets: off, stops: st, mm });
            crate::fine::egress_points(g, o, ids, &envs, exits.as_ref(), xs, limit_mm, &pts)
        });
        Ok((off.into_pyarray(py), st.into_pyarray(py), co.into_pyarray(py)))
    }

    /// Whole minutes to the points without an egress table (fine::search_minutes): the stops and
    /// exits as ``egress_points``, the click's `stop_times` [minute][stop] (s) and walk `direct` (s).
    /// With `ridden` (the timed rider's times along the plans, [minute][stop] as ``Rider.ridden``; `stop_times` then
    /// the planner's, ``Rider.planned``) and `early_s`: the timed rider's map (fine::search_rider_minutes), (minutes
    /// by rank, uint8 (TIMED_RANKS, points), 255 not reached; trip counts), as ``Query.rider_minutes``.
    #[allow(clippy::too_many_arguments, clippy::type_complexity)]
    #[pyo3(signature = (origins, stop_ids, envs, exit_stops, edge, v0, v1, d0, d1, dte, lat, lon, stop_times, direct,
                        speed_mm_per_s, egress_limit_s, max_travel_time_s, percentile, exits = None,
                        limit_mm = crate::streets::DISTANCE_TABLE_LIMIT_MM, step_s = 60, vertex_fixed = None,
                        ridden = None, early_s = 0))]
    fn search_minutes<'py>(&self, py: Python<'py>, origins: PyReadonlyArray1<i32>, stop_ids: PyReadonlyArray1<i32>,
                           envs: PyReadonlyArray2<f64>, exit_stops: PyReadonlyArray1<i32>,
                           edge: PyReadonlyArray1<i32>, v0: PyReadonlyArray1<i32>, v1: PyReadonlyArray1<i32>,
                           d0: PyReadonlyArray1<i32>, d1: PyReadonlyArray1<i32>, dte: PyReadonlyArray1<i32>,
                           lat: PyReadonlyArray1<f64>, lon: PyReadonlyArray1<f64>, stop_times: PyReadonlyArray2<i32>,
                           direct: PyReadonlyArray1<i32>, speed_mm_per_s: i32, egress_limit_s: i32, max_travel_time_s: i32,
                           percentile: f64,
                           exits: Option<(PyReadonlyArray1<i32>, PyReadonlyArray1<i32>, PyReadonlyArray1<i32>,
                                          PyReadonlyArray1<i32>, PyReadonlyArray1<i32>, PyReadonlyArray1<i32>,
                                          PyReadonlyArray1<i64>, PyReadonlyArray1<i32>, PyReadonlyArray1<i64>)>,
                           limit_mm: i32, step_s: i32,
                           vertex_fixed: Option<(PyReadonlyArray1<i32>, PyReadonlyArray1<i32>)>,
                           ridden: Option<PyReadonlyArray2<i32>>, early_s: i32) -> PyResult<PyObject> {
        let coords = match &vertex_fixed {
            Some((a, b)) if a.len() == self.0.n_vertices() && b.len() == self.0.n_vertices() => Some((a.as_slice()?, b.as_slice()?)),
            Some(_) => return Err(PyValueError::new_err("vertex_fixed: one (lat, lon) per vertex")),
            None => None,
        };
        let o = origins.as_slice()?;
        let ids = stop_ids.as_slice()?;
        if envs.shape() != [o.len(), 4] || ids.len() != o.len() {
            return Err(PyValueError::new_err("origins, stop_ids and envs (n, 4) must agree"));
        }
        let envs: Vec<[f64; 4]> = envs.as_slice()?.chunks(4).map(|c| [c[0], c[1], c[2], c[3]]).collect();
        let xs = exit_stops.as_slice()?;
        let pts = crate::fine::Points { edge: edge.as_slice()?, v0: v0.as_slice()?, v1: v1.as_slice()?,
            d0: d0.as_slice()?, d1: d1.as_slice()?, dte: dte.as_slice()?, lat: lat.as_slice()?, lon: lon.as_slice()? };
        check_points(&pts, self.0.n_vertices())?;
        let nv = self.0.n_vertices();
        let [n_it, n_stops] = stop_times.shape() else { unreachable!() };
        let (n_it, n_stops) = (*n_it, *n_stops);
        let st = stop_times.as_slice()?;
        let dir = direct.as_slice()?;
        if dir.len() != pts.edge.len() || o.iter().any(|&v| v >= nv as i32) || ids.iter().any(|&s| s < 0 || s as usize >= n_stops) {
            return Err(PyValueError::new_err("bad origins or direct times"));
        }
        let ex = match &exits {
            None => None,
            Some((e, a, b, c0, c1, t, off, est, mm)) => {
                let off: Vec<usize> = off.as_slice()?.iter().map(|&x| x as usize).collect();
                let (e, a, b) = (e.as_slice()?, a.as_slice()?, b.as_slice()?);
                if off.len() != e.len() + 1 || off.last().copied() != Some(est.len()) || est.len() != mm.len()
                    || est.as_slice()?.iter().any(|&s| s < 0 || s as usize >= n_stops)
                    || (0..e.len()).any(|i| e[i] >= 0 && (a[i] < 0 || b[i] < 0 || a[i] as usize >= nv || b[i] as usize >= nv)) {
                    return Err(PyValueError::new_err("bad exits"));
                }
                Some((off, e, a, b, c0.as_slice()?, c1.as_slice()?, t.as_slice()?, est.as_slice()?, mm.as_slice()?))
            }
        };
        let g = &self.0;
        let r = crate::fine::Rules { speed_mm_per_s, egress_limit_s, max_travel_time_s, percentile, limit_mm, step_s };
        // the rider's times [stop][minute] (RiderTimes::ridden)
        let ridden: Option<Vec<i32>> = match &ridden {
            None => None,
            Some(a) => {
                if a.shape() != [n_it, n_stops] {
                    return Err(PyValueError::new_err("ridden: stop_times' shape"));
                }
                let a = a.as_slice()?;
                let mut by_stop = vec![0i32; a.len()];
                for it in 0..n_it {
                    for s in 0..n_stops {
                        by_stop[s * n_it + it] = a[it * n_stops + s];
                    }
                }
                Some(by_stop)
            }
        };
        enum Out {
            Minutes(Vec<i32>),
            Rider(Vec<u8>, Vec<u8>),
        }
        let m = py.allow_threads(|| {
            let exits = ex.as_ref().map(|(off, e, a, b, c0, c1, t, est, mm)| crate::fine::Exits {
                edge: e, v0: a, v1: b, d0: c0, d1: c1, dte: t, offsets: off, stops: est, mm });
            let src = crate::fine::Sources { vertex: o, stop_id: ids, envs: &envs, exits: exits.as_ref() };
            match &ridden {
                None => Out::Minutes(crate::fine::search_minutes(g, &src, xs, &pts, st, n_it, n_stops, dir, r, coords)),
                Some(rd) => {
                    let (ranks, counts) = crate::fine::search_rider_minutes(g, &src, xs, &pts, st, n_it, n_stops, dir, r,
                                                                           coords, &crate::fine::RiderInputs { ridden: rd, early_s });
                    Out::Rider(ranks, counts)
                }
            }
        });
        Ok(match m {
            Out::Minutes(m) => m.into_pyarray(py).into_any().unbind(),
            Out::Rider(ranks, counts) => {
                let n = pts.edge.len();
                let ranks = numpy::ndarray::Array2::from_shape_vec((crate::propagation::TIMED_RANKS, n), ranks)
                    .map_err(|e| PyValueError::new_err(e.to_string()))?;
                (ranks.into_pyarray(py), counts.into_pyarray(py)).into_pyobject(py)?.into_any().unbind()
            }
        })
    }

    /// Walks (mm) from origins linked to edges (station exits; their linkage) to the points
    /// (fine::split_walks), those within `limit_mm`: (point, origin index, mm) arrays.
    #[allow(clippy::too_many_arguments)]
    #[pyo3(signature = (o_edge, o_v0, o_v1, o_d0, o_d1, o_dte, edge, v0, v1, d0, d1, dte, lat, lon, limit_mm = crate::streets::DISTANCE_TABLE_LIMIT_MM))]
    fn split_walks<'py>(&self, py: Python<'py>, o_edge: PyReadonlyArray1<i32>, o_v0: PyReadonlyArray1<i32>,
                        o_v1: PyReadonlyArray1<i32>, o_d0: PyReadonlyArray1<i32>, o_d1: PyReadonlyArray1<i32>,
                        o_dte: PyReadonlyArray1<i32>, edge: PyReadonlyArray1<i32>, v0: PyReadonlyArray1<i32>,
                        v1: PyReadonlyArray1<i32>, d0: PyReadonlyArray1<i32>, d1: PyReadonlyArray1<i32>,
                        dte: PyReadonlyArray1<i32>, lat: PyReadonlyArray1<f64>, lon: PyReadonlyArray1<f64>, limit_mm: i32)
                        -> PyResult<(Bound<'py, PyArray1<u32>>, Bound<'py, PyArray1<u32>>, Bound<'py, PyArray1<i32>>)> {
        let pts = crate::fine::Points { edge: edge.as_slice()?, v0: v0.as_slice()?, v1: v1.as_slice()?,
            d0: d0.as_slice()?, d1: d1.as_slice()?, dte: dte.as_slice()?, lat: lat.as_slice()?, lon: lon.as_slice()? };
        check_points(&pts, self.0.n_vertices())?;
        let (oe, ov0, ov1) = (o_edge.as_slice()?, o_v0.as_slice()?, o_v1.as_slice()?);
        let (od0, od1, odte) = (o_d0.as_slice()?, o_d1.as_slice()?, o_dte.as_slice()?);
        let n = oe.len();
        if [ov0.len(), ov1.len(), od0.len(), od1.len(), odte.len()].iter().any(|&l| l != n)
            || (0..n).any(|i| oe[i] >= 0 && (ov0[i] < 0 || ov1[i] < 0 || ov0[i] as usize >= self.0.n_vertices()
                                             || ov1[i] as usize >= self.0.n_vertices())) {
            return Err(PyValueError::new_err("bad origin linkage"));
        }
        let t = py.allow_threads(|| crate::fine::split_walks(&self.0, oe, ov0, ov1, od0, od1, odte, limit_mm, &pts));
        let (a, b, c): (Vec<u32>, Vec<u32>, Vec<i32>) = (t.iter().map(|x| x.0).collect(), t.iter().map(|x| x.1).collect(),
                                                         t.iter().map(|x| x.2).collect());
        Ok((a.into_pyarray(py), b.into_pyarray(py), c.into_pyarray(py)))
    }

    /// The cells' egress tables from their doors (``doors::door_egress``): CSR by cell (offsets,
    /// stops, mm). Arguments as ``egress_points`` for the stops and exits; doors as vertex, lat, lon,
    /// cell and median (mm), cut-off doors left out.
    #[allow(clippy::too_many_arguments, clippy::type_complexity)]
    #[pyo3(signature = (origins, stop_ids, envs, exit_stops, door_vertex, door_lat, door_lon, door_cell, door_med, n_cells, exits = None, limit_mm = crate::streets::DISTANCE_TABLE_LIMIT_MM))]
    fn door_egress<'py>(&self, py: Python<'py>, origins: PyReadonlyArray1<i32>, stop_ids: PyReadonlyArray1<i32>,
                        envs: PyReadonlyArray2<f64>, exit_stops: PyReadonlyArray1<i32>,
                        door_vertex: PyReadonlyArray1<i32>, door_lat: PyReadonlyArray1<f64>,
                        door_lon: PyReadonlyArray1<f64>, door_cell: PyReadonlyArray1<u32>,
                        door_med: PyReadonlyArray1<i32>, n_cells: usize,
                        exits: Option<(PyReadonlyArray1<i32>, PyReadonlyArray1<i32>, PyReadonlyArray1<i32>,
                                       PyReadonlyArray1<i32>, PyReadonlyArray1<i32>, PyReadonlyArray1<i32>,
                                       PyReadonlyArray1<i64>, PyReadonlyArray1<i32>, PyReadonlyArray1<i64>)>,
                        limit_mm: i32)
                        -> PyResult<(Bound<'py, PyArray1<i64>>, Bound<'py, PyArray1<i32>>, Bound<'py, PyArray1<i32>>)> {
        let (o, ids) = (origins.as_slice()?, stop_ids.as_slice()?);
        if envs.shape() != [o.len(), 4] || ids.len() != o.len() {
            return Err(PyValueError::new_err("origins, stop_ids and envs (n, 4) must agree"));
        }
        let envs: Vec<[f64; 4]> = envs.as_slice()?.chunks(4).map(|c| [c[0], c[1], c[2], c[3]]).collect();
        let xs = exit_stops.as_slice()?;
        if xs.windows(2).any(|w| w[0] > w[1]) {
            return Err(PyValueError::new_err("exit_stops must be sorted"));
        }
        let nv = self.0.n_vertices();
        let (dv, dla, dlo, dc, dm) = (door_vertex.as_slice()?, door_lat.as_slice()?, door_lon.as_slice()?,
                                      door_cell.as_slice()?, door_med.as_slice()?);
        if [dla.len(), dlo.len(), dc.len(), dm.len()].iter().any(|&l| l != dv.len())
            || dv.iter().any(|&v| v < 0 || v as usize >= nv) || dc.iter().any(|&c| c as usize >= n_cells)
            || o.iter().any(|&v| v >= nv as i32) {
            return Err(PyValueError::new_err("bad doors or origins"));
        }
        let ex = match &exits {
            None => None,
            Some((e, a, b, c0, c1, t, off, st, mm)) => {
                let off: Vec<usize> = off.as_slice()?.iter().map(|&x| x as usize).collect();
                let (e, a, b) = (e.as_slice()?, a.as_slice()?, b.as_slice()?);
                if off.len() != e.len() + 1 || off.last().copied() != Some(st.len()) || st.len() != mm.len()
                    || (0..e.len()).any(|i| e[i] >= 0 && (a[i] < 0 || b[i] < 0 || a[i] as usize >= nv || b[i] as usize >= nv)) {
                    return Err(PyValueError::new_err("bad exits"));
                }
                Some((off, e, a, b, c0.as_slice()?, c1.as_slice()?, t.as_slice()?, st.as_slice()?, mm.as_slice()?))
            }
        };
        let g = &self.0;
        let (off, st, co) = py.allow_threads(|| {
            let exits = ex.as_ref().map(|(off, e, a, b, c0, c1, t, st, mm)| crate::fine::Exits {
                edge: e, v0: a, v1: b, d0: c0, d1: c1, dte: t, offsets: off, stops: st, mm });
            crate::doors::door_egress(g, o, ids, &envs, exits.as_ref(), xs, limit_mm, dv, dla, dlo, dc, dm, n_cells)
        });
        Ok((off.into_pyarray(py), st.into_pyarray(py), co.into_pyarray(py)))
    }

    /// The cells' egress tables by stop medians (``doors::stop_medians``): CSR by cell (offsets,
    /// stops, mm). Stops and exits as ``egress_points``; points as (v0, v1, d0, d1, dte, lat, lon),
    /// each point's cell and the points per cell.
    #[allow(clippy::too_many_arguments, clippy::type_complexity)]
    #[pyo3(signature = (origins, stop_ids, envs, exit_stops, v0, v1, d0, d1, dte, lat, lon, point_cell, cell_n, exits = None, limit_mm = crate::streets::DISTANCE_TABLE_LIMIT_MM))]
    fn stop_medians<'py>(&self, py: Python<'py>, origins: PyReadonlyArray1<i32>, stop_ids: PyReadonlyArray1<i32>,
                         envs: PyReadonlyArray2<f64>, exit_stops: PyReadonlyArray1<i32>,
                         v0: PyReadonlyArray1<i32>, v1: PyReadonlyArray1<i32>, d0: PyReadonlyArray1<i32>,
                         d1: PyReadonlyArray1<i32>, dte: PyReadonlyArray1<i32>, lat: PyReadonlyArray1<f64>,
                         lon: PyReadonlyArray1<f64>, point_cell: PyReadonlyArray1<u32>, cell_n: PyReadonlyArray1<u32>,
                         exits: Option<(PyReadonlyArray1<i32>, PyReadonlyArray1<i32>, PyReadonlyArray1<i32>,
                                        PyReadonlyArray1<i32>, PyReadonlyArray1<i32>, PyReadonlyArray1<i32>,
                                        PyReadonlyArray1<i64>, PyReadonlyArray1<i32>, PyReadonlyArray1<i64>)>,
                         limit_mm: i32)
                         -> PyResult<(Bound<'py, PyArray1<i64>>, Bound<'py, PyArray1<i32>>, Bound<'py, PyArray1<i32>>)> {
        let (o, ids) = (origins.as_slice()?, stop_ids.as_slice()?);
        if envs.shape() != [o.len(), 4] || ids.len() != o.len() {
            return Err(PyValueError::new_err("origins, stop_ids and envs (n, 4) must agree"));
        }
        let envs: Vec<[f64; 4]> = envs.as_slice()?.chunks(4).map(|c| [c[0], c[1], c[2], c[3]]).collect();
        let xs = exit_stops.as_slice()?;
        let nv = self.0.n_vertices();
        let pts = crate::doors::CellPoints { v0: v0.as_slice()?, v1: v1.as_slice()?, d0: d0.as_slice()?,
                                             d1: d1.as_slice()?, dte: dte.as_slice()? };
        let (la, lo, pc, cn) = (lat.as_slice()?, lon.as_slice()?, point_cell.as_slice()?, cell_n.as_slice()?);
        let n = pts.v0.len();
        if [pts.v1.len(), pts.d0.len(), pts.d1.len(), pts.dte.len(), la.len(), lo.len(), pc.len()].iter().any(|&l| l != n)
            || pts.v0.iter().chain(pts.v1.iter()).any(|&v| v >= nv as i32)
            || pc.iter().any(|&c| c as usize >= cn.len()) || o.iter().any(|&v| v >= nv as i32) {
            return Err(PyValueError::new_err("bad points, cells or origins"));
        }
        let ex = match &exits {
            None => None,
            Some((e, a, b, c0, c1, t, off, st, mm)) => {
                let off: Vec<usize> = off.as_slice()?.iter().map(|&x| x as usize).collect();
                let (e, a, b) = (e.as_slice()?, a.as_slice()?, b.as_slice()?);
                if off.len() != e.len() + 1 || off.last().copied() != Some(st.len()) || st.len() != mm.len()
                    || (0..e.len()).any(|i| e[i] >= 0 && (a[i] < 0 || b[i] < 0 || a[i] as usize >= nv || b[i] as usize >= nv)) {
                    return Err(PyValueError::new_err("bad exits"));
                }
                Some((off, e, a, b, c0.as_slice()?, c1.as_slice()?, t.as_slice()?, st.as_slice()?, mm.as_slice()?))
            }
        };
        let g = &self.0;
        let (off, st, co) = py.allow_threads(|| {
            let exits = ex.as_ref().map(|(off, e, a, b, c0, c1, t, st, mm)| crate::fine::Exits {
                edge: e, v0: a, v1: b, d0: c0, d1: c1, dte: t, offsets: off, stops: st, mm });
            crate::doors::stop_medians(g, o, ids, &envs, exits.as_ref(), xs, limit_mm, &pts, la, lo, pc, cn)
        });
        Ok((off.into_pyarray(py), st.into_pyarray(py), co.into_pyarray(py)))
    }

    /// One entry of ``stop_medians``' table with the walk it is the length of (``doors::stop_median_walk``): (mm, the
    /// exit taken or None, the mm to it, the sample point walked to, the street vertices walked). ``origin``, ``env``:
    /// the stop's street vertex and envelope; the points: the cell's alone; ``exits``: the stop's own, one row per way
    /// to an exit (its linkage and mm). ``fixed``: the street vertices' latitudes and longitudes (ten-millionths of a
    /// degree). None: no entry.
    #[allow(clippy::too_many_arguments, clippy::type_complexity)]
    #[pyo3(signature = (origin, env, v0, v1, d0, d1, dte, lat, lon, fixed, exits = None, limit_mm = crate::streets::DISTANCE_TABLE_LIMIT_MM))]
    fn stop_median_walk(&self, py: Python<'_>, origin: i32, env: [f64; 4], v0: PyReadonlyArray1<i32>, v1: PyReadonlyArray1<i32>,
                        d0: PyReadonlyArray1<i32>, d1: PyReadonlyArray1<i32>, dte: PyReadonlyArray1<i32>,
                        lat: PyReadonlyArray1<f64>, lon: PyReadonlyArray1<f64>, fixed: (PyReadonlyArray1<i32>, PyReadonlyArray1<i32>),
                        exits: Option<(PyReadonlyArray2<i32>, PyReadonlyArray1<i64>)>, limit_mm: i32)
                        -> PyResult<Option<(i32, Option<usize>, i64, usize, Vec<u32>)>> {
        let nv = self.0.n_vertices() as i32;
        let pts = crate::doors::CellPoints { v0: v0.as_slice()?, v1: v1.as_slice()?, d0: d0.as_slice()?,
                                             d1: d1.as_slice()?, dte: dte.as_slice()? };
        let (la, lo) = (lat.as_slice()?, lon.as_slice()?);
        let n = pts.v0.len();
        let (fl, fo) = (fixed.0.as_slice()?, fixed.1.as_slice()?);
        if [pts.v1.len(), pts.d0.len(), pts.d1.len(), pts.dte.len(), la.len(), lo.len()].iter().any(|&l| l != n)
            || fl.len() != nv as usize || fo.len() != nv as usize
            || pts.v0.iter().chain(pts.v1.iter()).any(|&v| v >= nv) || origin >= nv {
            return Err(PyValueError::new_err("bad points or origin"));
        }
        // the exits' linkage by column (edge, v0, v1, d0, d1, dte), one row each
        let ex = match &exits {
            None => None,
            Some((link, mm)) => {
                let (rows, mm) = (link.as_slice()?, mm.as_slice()?);
                if link.shape() != [mm.len(), 6] || rows.chunks(6).any(|r| r[0] >= 0 && (r[1].min(r[2]) < 0 || r[1].max(r[2]) >= nv)) {
                    return Err(PyValueError::new_err("bad exits"));
                }
                let col: [Vec<i32>; 6] = std::array::from_fn(|k| rows.iter().skip(k).step_by(6).copied().collect());
                Some((col, (0..=mm.len()).collect::<Vec<usize>>(), vec![0; mm.len()], mm))
            }
        };
        let w = py.allow_threads(|| {
            let exits = ex.as_ref().map(|([e, a, b, c0, c1, t], offsets, stops, mm)| crate::fine::Exits {
                edge: e, v0: a, v1: b, d0: c0, d1: c1, dte: t, offsets, stops, mm });
            crate::doors::stop_median_walk(&self.0, origin, env, exits.as_ref(), limit_mm, &pts, la, lo,
                                           &|v| (fl[v as usize], fo[v as usize]))
        });
        Ok(w.map(|w| (w.mm, w.exit.map(|x| x.0), w.exit.map_or(0, |x| x.1), w.point, w.path)))
    }

    /// Median walking distance (mm) from each door to its cell's points (``doors::door_medians``):
    /// cells as CSR, points ``point_offsets`` into (v0, v1, d0, d1, dte), doors ``door_offsets``
    /// into ``doors``. One value per door, i32 max when more than half the points are beyond ``limit_mm``.
    #[pyo3(signature = (point_offsets, v0, v1, d0, d1, dte, door_offsets, doors, limit_mm = 2_000_000))]
    #[allow(clippy::too_many_arguments)]
    fn door_medians<'py>(&self, py: Python<'py>, point_offsets: PyReadonlyArray1<i64>, v0: PyReadonlyArray1<i32>,
                         v1: PyReadonlyArray1<i32>, d0: PyReadonlyArray1<i32>, d1: PyReadonlyArray1<i32>,
                         dte: PyReadonlyArray1<i32>, door_offsets: PyReadonlyArray1<i64>, doors: PyReadonlyArray1<i32>,
                         limit_mm: i32) -> PyResult<Bound<'py, PyArray1<i32>>> {
        let (po, dof, ds) = (point_offsets.as_slice()?, door_offsets.as_slice()?, doors.as_slice()?);
        let pts = crate::doors::CellPoints { v0: v0.as_slice()?, v1: v1.as_slice()?, d0: d0.as_slice()?,
                                             d1: d1.as_slice()?, dte: dte.as_slice()? };
        let n = pts.v0.len();
        if po.len() != dof.len() || po.is_empty() || po[po.len() - 1] as usize != n || dof[dof.len() - 1] as usize != ds.len()
            || [pts.v1.len(), pts.d0.len(), pts.d1.len(), pts.dte.len()].iter().any(|&l| l != n)
            || pts.v0.iter().chain(pts.v1.iter()).any(|&v| v >= self.0.n_vertices() as i32) {
            return Err(PyValueError::new_err("bad cells, points or doors"));
        }
        let out = py.allow_threads(|| crate::doors::door_medians(&self.0, po, &pts, dof, ds, limit_mm));
        Ok(out.into_pyarray(py))
    }

    #[pyo3(signature = (origins, limit_mm = crate::streets::DISTANCE_TABLE_LIMIT_MM))]
    #[allow(clippy::type_complexity)]
    fn distance_tables<'py>(
        &self,
        py: Python<'py>,
        origins: PyReadonlyArray1<i32>,
        limit_mm: i32,
    ) -> PyResult<(Bound<'py, PyArray1<i64>>, Bound<'py, PyArray1<i32>>, Bound<'py, PyArray1<i32>>)> {
        let origins = origins.as_slice()?.to_vec();
        let (o, v, d) = py.allow_threads(|| crate::streets::distance_tables(&self.0, &origins, limit_mm));
        Ok((o.into_pyarray(py), v.into_pyarray(py), d.into_pyarray(py)))
    }
}
