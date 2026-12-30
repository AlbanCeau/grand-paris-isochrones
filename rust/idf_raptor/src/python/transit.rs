//! `Transit`: timetables and the transit search (raptor), from Python.

use super::*;
use crate::raptor::Shared;

/// Transit data for the port of R5's FastRaptorWorker. Build it with
/// `idf_transit.fastraptor.export_transit`, which reads R5's own structures.
#[pyclass(frozen, name = "Transit")]
pub(super) struct PyTransit {
    pub(super) inner: Transit,
    #[cfg(feature = "gpu")]
    pub(super) gpu: std::sync::Mutex<Option<crate::gpu_raptor::GpuRaptor>>,
}

#[pymethods]
impl PyTransit {
    #[new]
    #[allow(clippy::too_many_arguments)]
    fn new(
        n_stops: usize,
        pattern_offsets: PyReadonlyArray1<i64>,
        pattern_stops: PyReadonlyArray1<i32>,
        pickup: PyReadonlyArray1<bool>,
        dropoff: PyReadonlyArray1<bool>,
        running: PyReadonlyArray1<bool>,
        no_overtaking: PyReadonlyArray1<bool>,
        n_trips: PyReadonlyArray1<i64>,
        time_offsets: PyReadonlyArray1<i64>,
        departures: PyReadonlyArray1<i32>,
        arrivals: PyReadonlyArray1<i32>,
        stop_pattern_offsets: PyReadonlyArray1<i64>,
        stop_patterns: PyReadonlyArray1<i32>,
        street_transfer_offsets: PyReadonlyArray1<i64>,
        street_transfers: PyReadonlyArray1<i32>,
        gtfs_transfer_offsets: PyReadonlyArray1<i64>,
        gtfs_transfers: PyReadonlyArray1<i32>,
    ) -> PyResult<Self> {
        let t = Transit {
            n_stops,
            pattern_offsets: Shared::new(usize_vec(pattern_offsets, "pattern_offsets")?),
            pattern_stops: Shared::new(i32_vec(pattern_stops)?),
            pickup: Shared::new(bool_vec(pickup)?),
            dropoff: Shared::new(bool_vec(dropoff)?),
            running: bool_vec(running)?,
            no_overtaking: Shared::new(bool_vec(no_overtaking)?),
            n_trips: Shared::new(usize_vec(n_trips, "n_trips")?),
            time_offsets: Shared::new(usize_vec(time_offsets, "time_offsets")?),
            departures: Shared::new(i32_vec(departures)?),
            arrivals: Shared::new(i32_vec(arrivals)?),
            stop_pattern_offsets: Shared::new(usize_vec(stop_pattern_offsets, "stop_pattern_offsets")?),
            stop_patterns: Shared::new(stop_patterns
                .as_slice()?
                .iter()
                .map(|&p| p as u32)
                .collect()),
            street_transfer_offsets: Shared::new(usize_vec(
                street_transfer_offsets,
                "street_transfer_offsets",
            )?),
            street_transfers: Shared::new(i32_vec(street_transfers)?),
            gtfs_transfer_offsets: Shared::new(usize_vec(gtfs_transfer_offsets, "gtfs_transfer_offsets")?),
            gtfs_transfers: Shared::new(i32_vec(gtfs_transfers)?),
            transfer_masks: None,
        };
        // Validate shapes once, so routing can index without surprises.
        let n_patterns = t.running.len();
        check_csr(
            &t.pattern_offsets,
            n_patterns,
            t.pattern_stops.len(),
            "pattern_offsets",
        )?;
        check_csr(
            &t.stop_pattern_offsets,
            n_stops,
            t.stop_patterns.len(),
            "stop_pattern_offsets",
        )?;
        check_csr(
            &t.street_transfer_offsets,
            n_stops,
            t.street_transfers.len(),
            "street_transfer_offsets",
        )?;
        check_csr(
            &t.gtfs_transfer_offsets,
            n_stops,
            t.gtfs_transfers.len(),
            "gtfs_transfer_offsets",
        )?;
        if t.pickup.len() != t.pattern_stops.len()
            || t.dropoff.len() != t.pattern_stops.len()
            || t.no_overtaking.len() != n_patterns
            || t.n_trips.len() != n_patterns
            || t.time_offsets.len() != n_patterns
            || t.arrivals.len() != t.departures.len()
        {
            return Err(PyValueError::new_err("array lengths are inconsistent"));
        }
        for p in 0..n_patterns {
            let len = t.pattern_offsets[p + 1] - t.pattern_offsets[p];
            if t.time_offsets[p] + t.n_trips[p] * len > t.departures.len() {
                return Err(PyValueError::new_err(format!(
                    "pattern {p}: trip times out of range"
                )));
            }
        }
        if t.pattern_stops
            .iter()
            .chain(t.street_transfers.iter().step_by(2))
            .chain(t.gtfs_transfers.iter().step_by(2))
            .any(|&s| s < 0 || s as usize >= n_stops)
            || t.stop_patterns.iter().any(|&p| p as usize >= n_patterns)
        {
            return Err(PyValueError::new_err("stop or pattern index out of range"));
        }
        Ok(PyTransit {
            inner: t,
            #[cfg(feature = "gpu")]
            gpu: std::sync::Mutex::new(None),
        })
    }

    #[getter]
    fn n_stops(&self) -> usize {
        self.inner.n_stops
    }

    #[cfg(feature = "gpu")]
    /// Free the GPU transit search's working buffers (~2 GB for 64 origins),
    /// kept between batches; the timetable stays on the GPU. Reallocated by
    /// the next call.
    fn release_gpu(&self) -> PyResult<()> {
        if let Some(g) = self.gpu.lock().map_err(|_| PyValueError::new_err("GPU state poisoned"))?.as_ref() {
            g.release();
        }
        Ok(())
    }

    #[cfg(feature = "gpu")]
    /// GPU version of `route(..., stop_major=True)` for a batch of origins
    /// sharing the request: `access` is a list of (stops, seconds) arrays.
    /// Returns (origins, stops, minutes). Byte-identical to `route`.
    #[allow(clippy::too_many_arguments)]
    #[pyo3(signature = (access, *, from_time, to_time, max_rides, max_trip_duration_minutes, walk_speed_mm_per_s, max_walk_time_minutes, board_wait_sec=60))]
    fn route_gpu<'py>(
        &self,
        py: Python<'py>,
        access: Vec<(PyReadonlyArray1<i32>, PyReadonlyArray1<i32>)>,
        from_time: i32,
        to_time: i32,
        max_rides: usize,
        max_trip_duration_minutes: i32,
        walk_speed_mm_per_s: i32,
        max_walk_time_minutes: i32,
        board_wait_sec: i32,
    ) -> PyResult<Bound<'py, numpy::PyArray3<i32>>> {
        if to_time <= from_time || walk_speed_mm_per_s <= 0 || max_rides == 0 {
            return Err(PyValueError::new_err("bad request parameters"));
        }
        let acc: Vec<(Vec<i32>, Vec<i32>)> = access
            .into_iter()
            .map(|(s, t)| Ok((i32_vec(s)?, i32_vec(t)?)))
            .collect::<PyResult<_>>()?;
        let request = Request {
            from_time,
            to_time,
            max_rides,
            max_trip_duration_minutes,
            walk_speed_mm_per_s,
            max_walk_time_minutes,
            board_wait_sec,
        };
        let (transit, cell) = (&self.inner, &self.gpu);
        let flat = py
            .allow_threads(|| {
                let mut guard = cell.lock().map_err(|_| "GPU state poisoned".to_string())?;
                let stale = guard.as_ref().is_none_or(|g| {
                    g.walk_speed_mm_per_s != walk_speed_mm_per_s
                        || g.max_walk_time_minutes != max_walk_time_minutes
                });
                if stale {
                    *guard = Some(crate::gpu_raptor::GpuRaptor::new(
                        transit,
                        walk_speed_mm_per_s,
                        max_walk_time_minutes,
                    )?);
                }
                guard.as_ref().unwrap().route(&request, &acc)
            })
            .map_err(PyValueError::new_err)?;
        let (k, n_min) = (acc.len(), request.n_minutes());
        let arr = numpy::ndarray::Array3::from_shape_vec((k, self.inner.n_stops, n_min), flat)
            .map_err(|e| PyValueError::new_err(e.to_string()))?;
        Ok(arr.into_pyarray(py))
    }

    /// One departure minute with predecessors (paths module), for showing the
    /// lines used: a dict of (rounds, n_stops) int32 arrays nt_time,
    /// nt_pattern, nt_trip, nt_board, nt_board_time, nt_round (arrival by
    /// vehicle and how) and bt_time, bt_from (best time with transfers: from
    /// stop, -1 vehicle, -2 access). Times are clock seconds.
    #[allow(clippy::too_many_arguments)]
    #[pyo3(signature = (access_stops, access_times, *, departure, max_rides, max_trip_duration_minutes, walk_speed_mm_per_s, max_walk_time_minutes, board_wait_sec=60))]
    fn route_paths<'py>(
        &self,
        py: Python<'py>,
        access_stops: PyReadonlyArray1<i32>,
        access_times: PyReadonlyArray1<i32>,
        departure: i32,
        max_rides: usize,
        max_trip_duration_minutes: i32,
        walk_speed_mm_per_s: i32,
        max_walk_time_minutes: i32,
        board_wait_sec: i32,
    ) -> PyResult<Bound<'py, pyo3::types::PyDict>> {
        let stops = i32_vec(access_stops)?;
        let times = i32_vec(access_times)?;
        if stops.len() != times.len() || stops.iter().any(|&s| s < 0 || s as usize >= self.inner.n_stops) {
            return Err(PyValueError::new_err("bad access stops"));
        }
        if walk_speed_mm_per_s <= 0 || max_rides == 0 {
            return Err(PyValueError::new_err("bad request parameters"));
        }
        let request = Request {
            from_time: departure,
            to_time: departure + 60,
            max_rides,
            max_trip_duration_minutes,
            walk_speed_mm_per_s,
            max_walk_time_minutes,
            board_wait_sec,
        };
        let transit = &self.inner;
        let p = py.allow_threads(|| crate::paths::route_paths(transit, &request, &stops, &times, departure));
        let shape = (max_rides + 1, transit.n_stops);
        let d = pyo3::types::PyDict::new(py);
        type Field = fn(&crate::paths::Label) -> i32;
        let fields: [(&str, Field); 8] = [
            ("nt_time", |x| x.nt_time), ("nt_pattern", |x| x.nt_pattern), ("nt_trip", |x| x.nt_trip), ("nt_board", |x| x.nt_board),
            ("nt_board_time", |x| x.nt_board_time), ("nt_round", |x| x.nt_round), ("bt_time", |x| x.bt_time), ("bt_from", |x| x.bt_from)];
        for (k, field) in fields {
            d.set_item(k, numpy::ndarray::Array2::from_shape_fn(shape, |(r, s)| field(p.at(r, s))).into_pyarray(py))?;
        }
        Ok(d)
    }

    /// Travel times in seconds, shape (n_minutes, n_stops), row 0 = latest
    /// departure minute, like FastRaptorWorker.route(). Unreached = 2**31 - 1.
    #[allow(clippy::too_many_arguments)]
    #[pyo3(signature = (access_stops, access_times, *, from_time, to_time, max_rides, max_trip_duration_minutes, walk_speed_mm_per_s, max_walk_time_minutes, board_wait_sec=60, stop_major=false))]
    fn route<'py>(
        &self,
        py: Python<'py>,
        access_stops: PyReadonlyArray1<i32>,
        access_times: PyReadonlyArray1<i32>,
        from_time: i32,
        to_time: i32,
        max_rides: usize,
        max_trip_duration_minutes: i32,
        walk_speed_mm_per_s: i32,
        max_walk_time_minutes: i32,
        board_wait_sec: i32,
        stop_major: bool,
    ) -> PyResult<Bound<'py, PyArray2<i32>>> {
        let stops = i32_vec(access_stops)?;
        let times = i32_vec(access_times)?;
        if stops.len() != times.len()
            || stops
                .iter()
                .any(|&s| s < 0 || s as usize >= self.inner.n_stops)
        {
            return Err(PyValueError::new_err("bad access stops"));
        }
        if to_time <= from_time || walk_speed_mm_per_s <= 0 || max_rides == 0 {
            return Err(PyValueError::new_err("bad request parameters"));
        }
        let request = Request {
            from_time,
            to_time,
            max_rides,
            max_trip_duration_minutes,
            walk_speed_mm_per_s,
            max_walk_time_minutes,
            board_wait_sec,
        };
        let n_stops = self.inner.n_stops;
        let transit = &self.inner;
        let flat = py.allow_threads(|| {
            Worker::new(transit, request, &stops, &times).route_layout(stop_major)
        });
        let n_it = flat.len() / n_stops;
        let shape = if stop_major {
            (n_stops, n_it)
        } else {
            (n_it, n_stops)
        };
        let arr = numpy::ndarray::Array2::from_shape_vec(shape, flat)
            .map_err(|e| PyValueError::new_err(e.to_string()))?;
        Ok(arr.into_pyarray(py))
    }

    /// `route` (iteration-major) with each arrival's line tag, same shape: the last heavy
    /// line ridden (`pattern_tags`: per pattern a line id >= 0, or -1 for a feeder) and
    /// whether a feeder came after it, as `(line + 1) << 1 | feeder` (0: no ride).
    #[allow(clippy::too_many_arguments)]
    #[pyo3(signature = (access_stops, access_times, pattern_tags, *, from_time, to_time, max_rides, max_trip_duration_minutes, walk_speed_mm_per_s, max_walk_time_minutes, board_wait_sec=60))]
    fn route_tagged<'py>(
        &self,
        py: Python<'py>,
        access_stops: PyReadonlyArray1<i32>,
        access_times: PyReadonlyArray1<i32>,
        pattern_tags: PyReadonlyArray1<i32>,
        from_time: i32,
        to_time: i32,
        max_rides: usize,
        max_trip_duration_minutes: i32,
        walk_speed_mm_per_s: i32,
        max_walk_time_minutes: i32,
        board_wait_sec: i32,
    ) -> PyResult<(Bound<'py, PyArray2<i32>>, Bound<'py, PyArray2<i32>>)> {
        let stops = i32_vec(access_stops)?;
        let times = i32_vec(access_times)?;
        let ptags = i32_vec(pattern_tags)?;
        if stops.len() != times.len() || stops.iter().any(|&s| s < 0 || s as usize >= self.inner.n_stops) {
            return Err(PyValueError::new_err("bad access stops"));
        }
        if ptags.len() != self.inner.running.len() || ptags.iter().any(|&t| t < -1 || t >= (1 << 29)) {
            return Err(PyValueError::new_err("pattern_tags: one per pattern, -1 or a line id"));
        }
        if to_time <= from_time || walk_speed_mm_per_s <= 0 || max_rides == 0 {
            return Err(PyValueError::new_err("bad request parameters"));
        }
        let request = Request { from_time, to_time, max_rides, max_trip_duration_minutes, walk_speed_mm_per_s,
                                max_walk_time_minutes, board_wait_sec };
        let n_stops = self.inner.n_stops;
        let transit = &self.inner;
        let (t, g) = py.allow_threads(|| crate::raptor::route_tagged_parallel(transit, request, &stops, &times, &ptags));
        let shape = (t.len() / n_stops, n_stops);
        let t = numpy::ndarray::Array2::from_shape_vec(shape, t).map_err(|e| PyValueError::new_err(e.to_string()))?;
        let g = numpy::ndarray::Array2::from_shape_vec(shape, g).map_err(|e| PyValueError::new_err(e.to_string()))?;
        Ok((t.into_pyarray(py), g.into_pyarray(py)))
    }
}
