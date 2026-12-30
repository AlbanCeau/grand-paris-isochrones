//! `Query`: the walk from an origin and the hover route (query.rs's `origin_walk`,
//! `access_from_walk` and `route_to`, the browser's own code) over a bundle's existing objects,
//! borrowed: no copy of the streets, the grid or the entrances.

use super::*;
use crate::query::{access_from_walk, origin_walk, route_to, Pathways, Settings, Streets, WalkIssue};
use crate::rows::ByDeparture;
use super::rider::{PyPlanner, PyRider};

#[pyclass(frozen, name = "Query")]
pub(super) struct PyQuery {
    settings: Settings,
    snapper: Py<PySnapper>,
    walk: Py<PyWalkGraph>,
    stop_vertex: Vec<i32>,
    stop: Vec<i32>,
    grid: Py<PyEgress>,
    entrances: Option<(Py<PyEgress>, Pathways)>,
    pavement: std::sync::OnceLock<Result<crate::on_foot::Pavement, String>>,
}

/// Points walked to (on_foot.rs `Places`), with the arrays its threads leave behind.
#[pyclass(frozen, name = "Places")]
pub(super) struct PyPlaces {
    inner: crate::on_foot::Places,
    query: Py<PyQuery>,
    scratch: std::sync::Mutex<Vec<crate::on_foot::Scratch>>,
}

#[pymethods]
impl PyPlaces {
    /// The grid points `points` of `query`, or any points linked to its streets as `links` (edge, vertex0, vertex1, distance0,
    /// distance1, distance to the edge: `Egress`' own six arrays), each at its (`lat`, `lon`). The first of a query makes its
    /// streets for many walks (0.3 s).
    #[new]
    #[pyo3(signature = (query, points, lat, lon, links = None))]
    fn new(py: Python<'_>, query: Py<PyQuery>, points: PyReadonlyArray1<i64>, lat: PyReadonlyArray1<f64>, lon: PyReadonlyArray1<f64>,
           links: Option<Py<PyEgress>>) -> PyResult<Self> {
        let (lat, lon) = (lat.as_slice()?, lon.as_slice()?);
        let q = query.get();
        let table = links.as_ref().unwrap_or(&q.grid).get();
        table.check_vertices(q.walk.get().0.n_vertices())?;
        let l = &table.link;
        let links = points.as_slice()?.iter().map(|&p| usize::try_from(p).ok().filter(|&p| p < l.edge.len()).map(|p| {
            [l.edge[p], l.vertex0[p], l.vertex1[p], l.distance0_mm[p], l.distance1_mm[p], l.distance_to_edge_mm[p]]
        })).collect::<Option<Vec<_>>>().ok_or_else(|| PyValueError::new_err("places: point out of range"))?;
        let inner = py.allow_threads(|| q.pavement()?.places(crate::on_foot::Places::new(Some(links), lat, lon)?))
            .map_err(PyValueError::new_err)?;
        Ok(PyPlaces { inner, query, scratch: Default::default() })
    }

    /// Trips entirely on foot (on_foot.rs), a last step on finished minutes: each row of `minutes` (uint8, 255 not reached), from
    /// (`lat`, `lon`) to these places, lowered in place where walking all the way arrives sooner. One core: call it from several
    /// threads. Returns the pairs lowered.
    fn faster_on_foot(&self, py: Python<'_>, lat: PyReadonlyArray1<f64>, lon: PyReadonlyArray1<f64>,
                      mut minutes: numpy::PyReadwriteArray2<u8>) -> PyResult<usize> {
        let (lat, lon) = (lat.as_slice()?, lon.as_slice()?);
        let n = self.inner.len();
        if minutes.shape() != [lat.len(), n] || lat.len() != lon.len() {
            return Err(PyValueError::new_err("faster_on_foot: a row per origin, a column per place"));
        }
        let rows = minutes.as_slice_mut()?;
        Ok(py.allow_threads(|| {
            let mut w = self.scratch.lock().unwrap().pop().unwrap_or_default();
            let mut lowered = 0;
            for ((row, &la), &lo) in rows.chunks_mut(n.max(1)).zip(lat).zip(lon) {
                let sooner = self.sooner_from((la, lo), row, &mut w);
                lowered += sooner.len();
                sooner.into_iter().for_each(|(i, t)| row[i as usize] = (t / 60) as u8);
            }
            self.scratch.lock().unwrap().push(w);
            lowered
        }))
    }

    /// `faster_on_foot` for one origin, `minutes` left as they are: the ranks of the places reached sooner on foot, and the
    /// walk's seconds.
    #[allow(clippy::type_complexity)]
    fn sooner<'py>(&self, py: Python<'py>, lat: f64, lon: f64, minutes: PyReadonlyArray1<u8>)
                   -> PyResult<(Bound<'py, PyArray1<i64>>, Bound<'py, PyArray1<i32>>)> {
        let m = minutes.as_slice()?;
        if m.len() != self.inner.len() {
            return Err(PyValueError::new_err("sooner: one minute per place"));
        }
        let (at, secs): (Vec<i64>, Vec<i32>) = py.allow_threads(|| {
            let mut w = self.scratch.lock().unwrap().pop().unwrap_or_default();
            let found = self.sooner_from((lat, lon), m, &mut w);
            self.scratch.lock().unwrap().push(w);
            found.into_iter().map(|(i, t)| (i as i64, t)).unzip()
        });
        Ok((at.into_pyarray(py), secs.into_pyarray(py)))
    }
}

impl PyPlaces {
    fn sooner_from(&self, at: (f64, f64), minutes: &[u8], w: &mut crate::on_foot::Scratch) -> Vec<(u32, i32)> {
        let q = self.query.get();
        let pavement = q.pavement().expect("made with the places");
        q.with_streets(|st| crate::on_foot::faster_on_foot(st, Some(pavement), &self.inner, at, minutes, w, false, |_| true))
            .expect("all the streets are here").unwrap_or_default()
    }
}

impl PyQuery {
    /// The streets made for many walks (on_foot.rs), once.
    fn pavement(&self) -> Result<&crate::on_foot::Pavement, String> {
        self.pavement.get_or_init(|| self.with_streets(|st| {
            crate::on_foot::Pavement::new(st.walk, st.settings.walk_speed_mode, |v| st.snapper.vertex(v))
        })).as_ref().map_err(String::clone)
    }

    fn with_streets<R>(&self, f: impl FnOnce(&Streets) -> R) -> R {
        let st = Streets {
            settings: &self.settings,
            snapper: &self.snapper.get().0,
            member: None,
            walk: &self.walk.get().0,
            stop_vertex: &self.stop_vertex,
            stop: &self.stop,
            grid: &self.grid.get().link,
            shared_grid: None,
            entrances: self.entrances.as_ref().map(|(e, pw)| (&e.get().link, pw)),
        };
        f(&st)
    }

    /// The settings with a rider search's window.
    fn with_window(&self, rider: &PyRider) -> Settings {
        Settings { window_min: rider.window_min, ..self.settings.clone() }
    }
}

#[pymethods]
impl PyQuery {
    /// A bundle's query: its Snapper, WalkGraph and grid Egress (and, with pathways, its
    /// entrances' Egress and the pathways: entrance, stop, mm, station_stops), the street
    /// vertex of each stop (-1: none) and that stop, and its request settings.
    #[new]
    #[allow(clippy::too_many_arguments)]
    #[pyo3(signature = (snapper, walk, grid, stop_vertex, stop, *, walk_speed_mode, walk_mm, off_mm, max_walk_min,
                        max_trip_min, max_rides, window_min, percentiles, entrances = None, pathways = None,
                        board_wait_sec = 60))]
    fn new(
        snapper: Py<PySnapper>,
        walk: Py<PyWalkGraph>,
        grid: Py<PyEgress>,
        stop_vertex: PyReadonlyArray1<i32>,
        stop: PyReadonlyArray1<i32>,
        walk_speed_mode: f32,
        walk_mm: i32,
        off_mm: i32,
        max_walk_min: i32,
        max_trip_min: i32,
        max_rides: usize,
        window_min: i32,
        percentiles: Vec<f64>,
        entrances: Option<Py<PyEgress>>,
        pathways: Option<(PyReadonlyArray1<i32>, PyReadonlyArray1<i32>, PyReadonlyArray1<i64>, PyReadonlyArray1<i32>)>,
        board_wait_sec: i32,
    ) -> PyResult<Self> {
        let n = walk.get().0.n_vertices();
        if snapper.get().0.n_vertices() != n {
            return Err(PyValueError::new_err("Snapper and WalkGraph have different vertex counts"));
        }
        grid.get().check_vertices(n)?;
        let (stop_vertex, stop) = (i32_vec(stop_vertex)?, i32_vec(stop)?);
        if stop_vertex.len() != stop.len() || stop_vertex.iter().any(|&v| v < -(n as i64) as i32 || v as i64 >= n as i64) {
            return Err(PyValueError::new_err("stop_vertex: lengths differ or vertex out of range"));
        }
        if walk_mm <= 0 || off_mm <= 0 || !(walk_speed_mode > 0.0) || max_rides == 0 || percentiles.is_empty() {
            return Err(PyValueError::new_err("bad settings"));
        }
        let entrances = match (entrances, pathways) {
            (None, None) => None,
            (Some(e), Some((ent, st, mm, ss))) => {
                e.get().check_vertices(n)?;
                let pw = Pathways { entrance: i32_vec(ent)?, stop: i32_vec(st)?, mm: mm.as_slice()?.to_vec(),
                                    station_stops: { let mut v = i32_vec(ss)?; v.sort_unstable(); v } };
                let n_ent = e.get().link.edge.len();
                if pw.stop.len() != pw.entrance.len() || pw.mm.len() != pw.entrance.len()
                    || pw.entrance.iter().any(|&x| x < 0 || x as usize >= n_ent) || pw.stop.iter().any(|&x| x < 0) {
                    return Err(PyValueError::new_err("pathways: lengths differ or index out of range"));
                }
                Some((e, pw))
            }
            _ => return Err(PyValueError::new_err("entrances and pathways go together")),
        };
        let settings = Settings { walk_speed_mode, walk_mm, off_mm, max_walk_min, max_trip_min, max_rides, window_min,
                                  percentiles, step_s: 60, board_wait_sec };
        Ok(PyQuery { settings, snapper, walk, stop_vertex, stop, grid, entrances, pavement: Default::default() })
    }

    /// The walk from an origin: (access stops, seconds, direct seconds to every grid point,
    /// seconds to every street vertex, the origin's split as (edge, distance0_mm,
    /// distance_to_edge_mm)), or None when it can't be linked.
    #[allow(clippy::type_complexity)]
    fn access<'py>(&self, py: Python<'py>, lat: f64, lon: f64) -> Option<(
        Bound<'py, PyArray1<i32>>, Bound<'py, PyArray1<i32>>, Bound<'py, PyArray1<i32>>, Bound<'py, PyArray1<i32>>,
        (i32, i32, i32))> {
        let acc = py.allow_threads(|| self.with_streets(|st| origin_walk(st, lat, lon).map(|w| access_from_walk(st, w))))?;
        let o = acc.origin;
        Some((acc.stops.into_pyarray(py), acc.secs.into_pyarray(py), acc.direct.into_pyarray(py),
              acc.vertex_times.into_pyarray(py), (o.edge, o.distance0_mm, o.distance_to_edge_mm)))
    }

    /// The walks from many origins to the grid points `points` (origin_walks.rs), the minutes of `access`'s direct times:
    /// (offsets, points reached as ranks in `points`, whole minutes, whether each origin is linked).
    #[allow(clippy::type_complexity)]
    fn walks_to<'py>(&self, py: Python<'py>, lat: PyReadonlyArray1<f64>, lon: PyReadonlyArray1<f64>, points: PyReadonlyArray1<i64>,
                     threads: usize)
                     -> PyResult<(Bound<'py, PyArray1<i64>>, Bound<'py, PyArray1<i32>>, Bound<'py, PyArray1<u8>>, Bound<'py, PyArray1<bool>>)> {
        let at: Vec<(f64, f64)> = lat.as_slice()?.iter().copied().zip(lon.as_slice()?.iter().copied()).collect();
        let points: Vec<usize> = points.as_slice()?.iter().map(|&p| usize::try_from(p).unwrap_or(usize::MAX)).collect();
        let w = py.allow_threads(|| self.with_streets(|st| crate::origin_walks::origin_walks(st, &at, &points, threads)))
            .map_err(PyValueError::new_err)?;
        Ok((w.off.into_pyarray(py), w.points.into_pyarray(py), w.minutes.into_pyarray(py), w.linked.into_pyarray(py)))
    }

    /// The stops walked to from many origins and the seconds (origin_walks.rs `origin_stops`), ``access``'s first two arrays:
    /// (offsets, stops, seconds). An origin not linked has none.
    #[allow(clippy::type_complexity)]
    fn stops_from<'py>(&self, py: Python<'py>, lat: PyReadonlyArray1<f64>, lon: PyReadonlyArray1<f64>, threads: usize)
                       -> PyResult<(Bound<'py, PyArray1<i64>>, Bound<'py, PyArray1<i32>>, Bound<'py, PyArray1<i32>>)> {
        let at: Vec<(f64, f64)> = lat.as_slice()?.iter().copied().zip(lon.as_slice()?.iter().copied()).collect();
        let (off, stops, secs) = py.allow_threads(|| self.with_streets(|st| crate::origin_walks::origin_stops(st, &at, threads)))
            .map_err(PyValueError::new_err)?;
        Ok((off.into_pyarray(py), stops.into_pyarray(py), secs.into_pyarray(py)))
    }

    /// An isochrone on the CPU, as the browser computes it (query.rs `origin_walk`, `stop_times`, `travel_times`: one
    /// code path): whole minutes to every grid point (UNREACHED: not within the trip limit), or with ``timed`` the
    /// minutes by rank ((TIMED_RANKS, points) bytes, row 0 the map's) and each point's trip count. None when the
    /// origin can't be linked. ``threads``: the propagation's threads for the minutes (0: the machine's,
    /// ``raptor::n_threads``), for a click only (matrices and batches keep one core: the power budget).
    #[allow(clippy::type_complexity, clippy::too_many_arguments)]
    #[pyo3(signature = (transit, lat, lon, *, from_time, timed = false, threads = 1))]
    fn travel_times<'py>(&self, py: Python<'py>, transit: &PyTransit, lat: f64, lon: f64, from_time: i32, timed: bool,
                         threads: usize) -> PyResult<Option<PyObject>> {
        let t = &transit.inner;
        let egress = &self.grid.get().table;
        let n = egress.offsets.len() - 1;
        let threads = if threads == 0 { crate::raptor::n_threads() } else { threads };
        let out = py.allow_threads(|| {
            self.with_streets(|st| {
                let acc = access_from_walk(st, origin_walk(st, lat, lon)?);
                let times = crate::query::stop_times(st.settings, t, &acc, from_time, None);
                Some(if timed {
                    Err(crate::query::travel_times_timed(st.settings, egress, &acc, &times))
                } else {
                    Ok(crate::query::travel_times_on(threads, st.settings, egress, &acc, &times))
                })
            })
        });
        Ok(match out {
            None => None,
            Some(Ok(m)) => Some(m.into_pyarray(py).into_any().unbind()),
            Some(Err((ranks, counts))) => {
                let rows = ranks.len() / n.max(1);
                let ranks = numpy::ndarray::Array2::from_shape_vec((rows, n), ranks)
                    .map_err(|e| PyValueError::new_err(e.to_string()))?;
                Some((ranks.into_pyarray(py), counts.into_pyarray(py)).into_pyobject(py)?.into_any().unbind())
            }
        })
    }

    /// The hover route to grid point `cell`: (whole minutes or None, departure second, walk_only,
    /// exact or None, legs as (pattern, boarding stop, alighting stop, board time, alight time)).
    /// `stop_times`: the window's search, (minutes, stops), latest departure first; `direct_cell`:
    /// the walk all the way to the cell.
    #[allow(clippy::too_many_arguments, clippy::type_complexity)]
    #[pyo3(signature = (transit, access_stops, access_secs, direct_cell, stop_times, *, from_time, cell, percentile=None, keep=0, parts=false))]
    fn route_to(&self, py: Python<'_>, transit: &PyTransit, access_stops: PyReadonlyArray1<i32>,
                access_secs: PyReadonlyArray1<i32>, direct_cell: i32, stop_times: PyReadonlyArray2<i32>, from_time: i32,
                cell: usize, percentile: Option<f64>, keep: u8, parts: bool) -> PyResult<PyObject> {
        let (stops, secs) = (access_stops.as_slice()?, access_secs.as_slice()?);
        let t = &transit.inner;
        if stops.len() != secs.len() || stops.iter().any(|&x| x < 0 || x as usize >= t.n_stops) {
            return Err(PyValueError::new_err("bad access stops"));
        }
        let shape = stop_times.shape();
        if shape[1] != t.n_stops || shape[0] == 0 {
            return Err(PyValueError::new_err("stop_times: (minutes, stops of the transit)"));
        }
        let egress = &self.grid.get().table;
        if cell + 1 >= egress.offsets.len() {
            return Err(PyValueError::new_err("cell out of range"));
        }
        let st = ByDeparture { times: stop_times.as_slice()?, n_stops: t.n_stops };
        let s = &self.settings;
        let request = Request {
            from_time,
            to_time: from_time + s.window_min * 60,
            max_rides: s.max_rides,
            max_trip_duration_minutes: s.max_trip_min,
            walk_speed_mm_per_s: s.off_mm,
            max_walk_time_minutes: s.max_walk_min,
            board_wait_sec: s.board_wait_sec,
        };
        let pct = percentile.unwrap_or(s.percentiles[0]);
        if !(pct == crate::propagation::TIMED || (pct > 0.0 && pct <= 100.0)) {
            return Err(PyValueError::new_err("percentile must be in (0, 100], or 0 for a timed departure"));
        }
        let r = py.allow_threads(|| route_to(s, egress, t, stops, secs, direct_cell, &st, request, cell, pct, if keep == 0 { usize::MAX } else { keep as usize }));
        route_tuple(py, r, parts)
    }

    /// The trip detail's walks (ticket #75), read from the engine's own search and choices (query.rs access_leg,
    /// direct_leg): (coords [(lat, lon)], the engine's seconds, of which the street part, the pathway's, the entrance
    /// or -1); None when the click isn't linked or the stop not reached. `walk_access`: from a click to `stop`;
    /// `walk_direct`: from a click to grid point `cell` (at `point`, lat and lon), on foot all the way, under the trip's
    /// limit. The walk at the end: `walk_end`.
    fn walk_access(&self, py: Python<'_>, lat: f64, lon: f64, stop: i32) -> Option<(Vec<(f64, f64)>, i32, i32, i32, i32)> {
        py.allow_threads(|| self.with_streets(|st| crate::query::access_leg(st, lat, lon, stop)))
            .map(|w| (w.coords, w.total, w.street, w.station_s, w.entrance))
    }

    #[allow(clippy::type_complexity)]
    fn walk_direct(&self, py: Python<'_>, lat: f64, lon: f64, cell: usize, point: (f64, f64))
                   -> PyResult<Option<(Vec<(f64, f64)>, i32, i32, i32, i32)>> {
        if cell >= self.grid.get().link.edge.len() {
            return Err(PyValueError::new_err("cell out of range"));
        }
        let w = py.allow_threads(|| self.with_streets(|st| {
            let to = crate::on_foot::Places::new(Some(vec![st.link(cell)]), &[point.0], &[point.1])?;
            Ok::<_, String>(crate::query::direct_leg(st, lat, lon, &to, |_| true).expect("all the streets are here"))
        })).map_err(PyValueError::new_err)?;
        Ok(w.map(|w| (w.coords, w.total, w.street, w.station_s, w.entrance)))
    }

    /// The walk at the end drawn (query.rs end_coords): the street vertices of ``WalkGraph.stop_median_walk``, from the
    /// stop or the exit ``from_exit`` to the sample point ``to``, all (lat, lon).
    #[pyo3(signature = (path, to, from_exit = None))]
    fn walk_end(&self, py: Python<'_>, path: Vec<u32>, to: (f64, f64), from_exit: Option<(f64, f64)>) -> PyResult<Option<Vec<(f64, f64)>>> {
        let (snapper, walk) = (&self.snapper.get().0, &self.walk.get().0);
        if path.iter().any(|&v| v as usize >= snapper.n_vertices()) {
            return Err(PyValueError::new_err("bad path"));
        }
        Ok(py.allow_threads(|| crate::query::end_coords(snapper, None, walk, from_exit, &path, to)))
    }

    /// Every departure minute's journey to `cell` (routes_all, the trip detail panel, ticket #75), latest departure first, as the
    /// panel reads them, JSON (answer::detail_json, `lines`' names): the browser's own code.
    #[allow(clippy::too_many_arguments)]
    #[pyo3(signature = (transit, access_stops, access_secs, direct_cell, stop_times, lines, *, from_time, cell))]
    fn routes_all(&self, py: Python<'_>, transit: &PyTransit, access_stops: PyReadonlyArray1<i32>,
                  access_secs: PyReadonlyArray1<i32>, direct_cell: i32, stop_times: PyReadonlyArray2<i32>,
                  lines: &super::answer::PyLines, from_time: i32, cell: usize) -> PyResult<String> {
        let (stops, secs) = (access_stops.as_slice()?, access_secs.as_slice()?);
        let t = &transit.inner;
        if stops.len() != secs.len() || stops.iter().any(|&x| x < 0 || x as usize >= t.n_stops) {
            return Err(PyValueError::new_err("bad access stops"));
        }
        let shape = stop_times.shape();
        if shape[1] != t.n_stops || shape[0] == 0 {
            return Err(PyValueError::new_err("stop_times: (minutes, stops of the transit)"));
        }
        let egress = &self.grid.get().table;
        if cell + 1 >= egress.offsets.len() {
            return Err(PyValueError::new_err("cell out of range"));
        }
        let st = ByDeparture { times: stop_times.as_slice()?, n_stops: t.n_stops };
        let s = &self.settings;
        let request = Request {
            from_time,
            to_time: from_time + s.window_min * 60,
            max_rides: s.max_rides,
            max_trip_duration_minutes: s.max_trip_min,
            walk_speed_mm_per_s: s.off_mm,
            max_walk_time_minutes: s.max_walk_min,
            board_wait_sec: s.board_wait_sec,
        };
        let (rs, map) = py.allow_threads(|| crate::query::routes_all(s, egress, t, stops, secs, direct_cell, &st, request, cell));
        lines.panel(&rs, map)
    }

    /// The timed rider's search for a click (rider.rs, ticket #60): the walk, then the planner's and the rider's times
    /// over the window (`window_min`: the settings' when None). None when the origin can't be linked.
    /// `pattern_tags`: the plans' line tags too (`rider_minutes_tagged`).
    #[pyo3(signature = (transit, planner, lat, lon, *, from_time, pattern_tags = None, window_min = None))]
    #[allow(clippy::too_many_arguments)]
    fn rider(&self, py: Python<'_>, transit: &PyTransit, planner: &PyPlanner, lat: f64, lon: f64, from_time: i32,
             pattern_tags: Option<PyReadonlyArray1<i32>>, window_min: Option<i32>) -> PyResult<Option<PyRider>> {
        let t = &transit.inner;
        if planner.inner.n_stops() != t.n_stops {
            return Err(PyValueError::new_err("the planner's stops are not the timetable's"));
        }
        let tags = pattern_tags.map(|a| a.as_slice().map(|x| x.to_vec())).transpose()?;
        if tags.as_ref().is_some_and(|g| g.len() != t.running.len()) {
            return Err(PyValueError::new_err("pattern_tags: one per pattern"));
        }
        let mut settings = self.settings.clone();
        if let Some(w) = window_min {
            settings.window_min = w;
        }
        let window = settings.window_min;
        Ok(py.allow_threads(|| {
            self.with_streets(|st| {
                let acc = access_from_walk(st, origin_walk(st, lat, lon)?);
                let times = crate::query::rider_times(&settings, t, &planner.inner, &acc.stops, &acc.secs, from_time,
                                                      tags.as_deref());
                Some(PyRider { times, stops: acc.stops, secs: acc.secs, direct: acc.direct, from_time,
                               window_min: window })
            })
        }))
    }

    /// The timed rider's map from `rider` (`Query.rider`): (minutes by rank, uint8 (TIMED_RANKS, points), 255 not
    /// reached; trip counts, (points,)), as `travel_times(timed=True)`.
    fn rider_minutes<'py>(&self, py: Python<'py>, transit: &PyTransit, planner: &PyPlanner, rider: &PyRider)
                          -> PyResult<(Bound<'py, PyArray2<u8>>, Bound<'py, PyArray1<u8>>)> {
        let egress = &self.grid.get().table;
        let n = egress.offsets.len() - 1;
        let s = self.with_window(rider);
        let (ranks, counts) = py.allow_threads(|| {
            crate::query::travel_times_rider(&s, egress, &transit.inner, &planner.inner, &rider.direct, &rider.times)
        });
        let ranks = numpy::ndarray::Array2::from_shape_vec((crate::propagation::TIMED_RANKS, n), ranks)
            .map_err(|e| PyValueError::new_err(e.to_string()))?;
        Ok((ranks.into_pyarray(py), counts.into_pyarray(py)))
    }

    /// The timed rider's map with each point's line tag: (minutes, UNREACHED kept; tags), as
    /// `Egress.propagate_tagged` in timed mode. `rider`: searched with `pattern_tags`.
    fn rider_minutes_tagged<'py>(&self, py: Python<'py>, transit: &PyTransit, planner: &PyPlanner, rider: &PyRider)
                                 -> PyResult<(Bound<'py, PyArray1<i32>>, Bound<'py, PyArray1<i32>>)> {
        if !rider.times.tagged() {
            return Err(PyValueError::new_err("the rider was searched without pattern_tags"));
        }
        let egress = &self.grid.get().table;
        let s = self.with_window(rider);
        let (m, g) = py.allow_threads(|| {
            crate::query::travel_times_rider_tagged(&s, egress, &transit.inner, &planner.inner, &rider.direct,
                                                    &rider.times)
        });
        Ok((m.into_pyarray(py), g.into_pyarray(py)))
    }

    /// The timed rider's minutes to grid point `cell`, per departure minute (latest first): (seconds, UNREACHED
    /// not reached; walked all the way; the plan's early margin), before the margin is added.
    #[allow(clippy::type_complexity)]
    fn rider_point<'py>(&self, py: Python<'py>, transit: &PyTransit, rider: &PyRider, cell: usize)
                        -> PyResult<(Bound<'py, PyArray1<i32>>, Bound<'py, PyArray1<bool>>, Bound<'py, PyArray1<bool>>)> {
        let egress = &self.grid.get().table;
        if cell + 1 >= egress.offsets.len() {
            return Err(PyValueError::new_err("cell out of range"));
        }
        let s = self.with_window(rider);
        let pm = crate::query::rider_point(&s, egress, &transit.inner, rider.direct[cell], &rider.times, cell);
        Ok((pm.secs.into_pyarray(py), pm.walk.into_pyarray(py), pm.early.into_pyarray(py)))
    }

    /// The timed rider's hover route to grid point `cell` (query.rs `rider_route`): as `route_to`, the legs as ridden.
    /// `keep`: the compared network's trip count to the cell (0: alone).
    #[allow(clippy::type_complexity)]
    #[pyo3(signature = (transit, planner, rider, cell, keep = 0, parts = false))]
    fn rider_route(&self, py: Python<'_>, transit: &PyTransit, planner: &PyPlanner, rider: &PyRider, cell: usize,
                   keep: u8, parts: bool) -> PyResult<PyObject> {
        let egress = &self.grid.get().table;
        if cell + 1 >= egress.offsets.len() {
            return Err(PyValueError::new_err("cell out of range"));
        }
        let s = self.with_window(rider);
        let r = py.allow_threads(|| {
            crate::query::rider_route(&s, egress, &transit.inner, &planner.inner, &rider.stops, &rider.secs,
                                      rider.direct[cell], &rider.times, rider.from_time, cell,
                                      if keep == 0 { usize::MAX } else { keep as usize })
        });
        route_tuple(py, r, parts)
    }

    /// The timed rider's trips to grid point `cell` (query.rs `rider_routes`, the trip detail panel, ticket #75) as the panel
    /// reads them, JSON (answer::detail_json, `lines`' names): the browser's own code. `walk`: the walk all the way, seconds,
    /// when the map shows it. `keep` as `rider_route`.
    #[pyo3(signature = (transit, planner, rider, cell, lines, keep = 0, walk = None))]
    #[allow(clippy::too_many_arguments)]
    fn rider_detail(&self, py: Python<'_>, transit: &PyTransit, planner: &PyPlanner, rider: &PyRider, cell: usize,
                    lines: &super::answer::PyLines, keep: u8, walk: Option<i32>) -> PyResult<String> {
        let egress = &self.grid.get().table;
        if cell + 1 >= egress.offsets.len() {
            return Err(PyValueError::new_err("cell out of range"));
        }
        let s = self.with_window(rider);
        let (routes, shown) = py.allow_threads(|| {
            let trips = crate::query::rider_routes(&s, egress, &transit.inner, &planner.inner, &rider.stops, &rider.secs,
                                                   rider.direct[cell], &rider.times, rider.from_time, cell,
                                                   if keep == 0 { usize::MAX } else { keep as usize });
            match walk {
                Some(secs) => crate::query::routes_or_walk(trips, rider.from_time, secs),
                None => trips,
            }
        });
        lines.panel(&routes, shown)
    }
}

/// A hover route for Python: (minutes or None, departure second, walk_only, exact or None, legs), and with `parts`
/// four more: the walk, wait and ride of each leg, the walk at the end (query.rs `breakdown`), the walks amiss as (leg,
/// the walk's own seconds or None: not found) and the map's seconds when the journey takes another time.
fn route_tuple(py: Python<'_>, r: crate::query::Route, parts: bool) -> PyResult<PyObject> {
    Ok(if parts {
        let issues: Vec<(usize, Option<i32>)> = r.issues.iter()
            .map(|&(leg, x)| (leg, match x { WalkIssue::NotFound => None, WalkIssue::Cut(full) => Some(full) })).collect();
        (r.minutes, r.departure_s, r.walk_only, r.exact, r.legs, r.parts, r.egress_s, issues, r.map_s)
            .into_pyobject(py)?.into_any().unbind()
    } else {
        (r.minutes, r.departure_s, r.walk_only, r.exact, r.legs).into_pyobject(py)?.into_any().unbind()
    })
}
