//! Free functions: the batched GPU search and propagation, reach curves, R5's cos(lat).

use super::*;

#[cfg(feature = "gpu")]
/// Transit search and propagation on the GPU for a batch of origins sharing
/// one request, without stop times leaving the GPU: travel time percentiles
/// in whole minutes, (origins, percentiles, points). Byte-identical to
/// `Transit.route` followed by `Egress.propagate` for each origin.
#[pyfunction]
#[allow(clippy::too_many_arguments)]
#[pyo3(signature = (transit, egress, access, direct, *, from_time, to_time, max_rides, max_trip_duration_minutes,
                    walk_speed_mm_per_s, max_walk_time_minutes, board_wait_sec=60, speed_mm_per_s, egress_limit_s,
                    max_travel_time_s, percentiles))]
pub(super) fn gpu_travel_times<'py>(
    py: Python<'py>,
    transit: Bound<'py, PyTransit>,
    egress: Bound<'py, PyEgress>,
    access: Vec<(PyReadonlyArray1<i32>, PyReadonlyArray1<i32>)>,
    direct: PyReadonlyArray2<i32>,
    from_time: i32,
    to_time: i32,
    max_rides: usize,
    max_trip_duration_minutes: i32,
    walk_speed_mm_per_s: i32,
    max_walk_time_minutes: i32,
    board_wait_sec: i32,
    speed_mm_per_s: i32,
    egress_limit_s: i32,
    max_travel_time_s: i32,
    percentiles: Vec<f64>,
) -> PyResult<Bound<'py, PyArray3<i32>>> {
    let (t, e) = (transit.get(), egress.get());
    let k = access.len();
    let n_points = e.link.edge.len();
    if direct.shape() != [k, n_points]
        || to_time <= from_time
        || walk_speed_mm_per_s <= 0
        || max_rides == 0
    {
        return Err(PyValueError::new_err(
            "bad batch shapes or request parameters",
        ));
    }
    if speed_mm_per_s <= 0
        || percentiles.is_empty()
        || percentiles.len() > 4
        || percentiles.iter().any(|&p| !(p > 0.0 && p <= 100.0))
    {
        return Err(PyValueError::new_err("bad propagation parameters"));
    }
    if e.table.stops.iter().any(|&s| s as usize >= t.inner.n_stops) {
        return Err(PyValueError::new_err(
            "egress table refers to a stop beyond the transit network",
        ));
    }
    let acc: Vec<(Vec<i32>, Vec<i32>)> = access
        .into_iter()
        .map(|(s, x)| Ok((i32_vec(s)?, i32_vec(x)?)))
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
    let n_min = request.n_minutes();
    let d = direct.as_slice()?;
    let order = e
        .gpu_order
        .lock()
        .map_err(|_| PyValueError::new_err("poisoned"))?
        .clone();
    let flat = py
        .allow_threads(|| -> Result<Vec<i32>, String> {
            if k == 0 {
                return Ok(vec![]);
            }
            let mut raptor = t.gpu.lock().map_err(|_| "GPU state poisoned".to_string())?;
            if raptor.as_ref().is_none_or(|g| {
                g.walk_speed_mm_per_s != walk_speed_mm_per_s
                    || g.max_walk_time_minutes != max_walk_time_minutes
            }) {
                *raptor = Some(crate::gpu_raptor::GpuRaptor::new(
                    &t.inner,
                    walk_speed_mm_per_s,
                    max_walk_time_minutes,
                )?);
            }
            let mut prop = e.gpu.lock().map_err(|_| "GPU state poisoned".to_string())?;
            if prop.as_ref().is_none_or(|g| {
                g.speed_mm_per_s != speed_mm_per_s || g.egress_limit_s != egress_limit_s
            }) {
                *prop = Some(crate::gpu::GpuPropagator::new(
                    &e.table,
                    speed_mm_per_s,
                    egress_limit_s,
                    order.as_deref(),
                )?);
            }
            let timing = std::env::var_os("IDF_GPU_TIMING").is_some();
            let t0 = std::time::Instant::now();
            let (times, _) = raptor
                .as_ref()
                .unwrap()
                .route_to_buffer(&request, &acc)?
                .unwrap();
            if timing {
                // sync so that the propagation timing below excludes the search
                let enc = t0.elapsed().as_secs_f64() * 1e3;
                raptor.as_ref().unwrap().wait()?;
                eprintln!("gpu transit: {k} origins | {:.1} ms (encode + submit {enc:.1} ms)", t0.elapsed().as_secs_f64() * 1e3);
            }
            prop.as_mut().unwrap().propagate_from_buffer(
                &times,
                k,
                n_min,
                t.inner.n_stops,
                d,
                max_travel_time_s,
                &percentiles,
            )
        })
        .map_err(PyValueError::new_err)?;
    let arr = numpy::ndarray::Array3::from_shape_vec((k, percentiles.len(), n_points), flat)
        .map_err(|e| PyValueError::new_err(e.to_string()))?;
    Ok(arr.into_pyarray(py))
}

/// Reach curves from a (rows, points) array of travel times in minutes
/// (NaN = not reached): (rows, weights, m) float32, the weight reachable
/// within t + 1 minutes for t = 0..m (see ``streets::reach_curves``).
#[pyfunction]
pub(super) fn reach_curves<'py>(
    py: Python<'py>,
    times: PyReadonlyArray2<f32>,
    weights: PyReadonlyArray2<f64>,
    m: usize,
) -> PyResult<Bound<'py, PyArray3<f32>>> {
    let (rows, n) = (times.shape()[0], times.shape()[1]);
    if weights.shape()[1] != n {
        return Err(PyValueError::new_err("weights must have one column per point"));
    }
    let w = weights.shape()[0];
    let t = times.as_slice()?;
    let ws = weights.as_slice()?;
    let out = py.allow_threads(|| {
        let cols: Vec<&[f64]> = (0..w).map(|k| &ws[k * n..(k + 1) * n]).collect();
        crate::streets::reach_curves(t, n, &cols, m)
    });
    let arr = numpy::ndarray::Array3::from_shape_vec((rows, w, m), out)
        .map_err(|e| PyValueError::new_err(e.to_string()))?;
    Ok(arr.into_pyarray(py))
}

/// ``reach_curves`` from the matrix's bytes (255: not reached), on ``threads`` threads.
#[pyfunction]
pub(super) fn reach_curves_u8<'py>(py: Python<'py>, times: PyReadonlyArray2<u8>, weights: PyReadonlyArray2<f64>, m: usize,
                                   threads: usize) -> PyResult<Bound<'py, PyArray3<f32>>> {
    let (rows, n, w) = (times.shape()[0], times.shape()[1], weights.shape()[0]);
    if weights.shape()[1] != n || n == 0 || m > 255 {
        return Err(PyValueError::new_err("weights must have one column per point, and m be 255 at most"));
    }
    let (t, ws) = (times.as_slice()?, weights.as_slice()?);
    let out = py.allow_threads(|| {
        let cols: Vec<&[f64]> = ws.chunks(n).collect();
        crate::streets::reach_curves_u8(t, n, &cols, m, threads)
    });
    let arr = numpy::ndarray::Array3::from_shape_vec((rows, w, m), out).map_err(|e| PyValueError::new_err(e.to_string()))?;
    Ok(arr.into_pyarray(py))
}

/// The one-hour city's bit matrices (city.rs): for each row of ``rows`` (minutes), which of ``cols`` are under ``t``.
#[pyfunction]
pub(super) fn city_within<'py>(py: Python<'py>, rows: PyReadonlyArray2<u8>, cols: PyReadonlyArray1<u32>, t: u8)
                               -> PyResult<Bound<'py, PyArray2<u64>>> {
    let (n, r, c) = (rows.shape()[1], rows.as_slice()?, cols.as_slice()?);
    if n == 0 || c.is_empty() || c.iter().any(|&x| x as usize >= n) {
        return Err(PyValueError::new_err("no column, or one out of range"));
    }
    let out = py.allow_threads(|| crate::city::within(r, n, c, t));
    let arr = numpy::ndarray::Array2::from_shape_vec((rows.shape()[0], crate::city::words(c.len())), out)
        .map_err(|e| PyValueError::new_err(e.to_string()))?;
    Ok(arr.into_pyarray(py))
}

fn city_bits(shape: &[usize], k: usize) -> PyResult<()> {
    if k == 0 || shape != [k, crate::city::words(k)] {
        return Err(PyValueError::new_err("bits must be (cells, cells / 64) and the others one per cell"));
    }
    Ok(())
}

/// In place, "reaches in time" to "conflict": one of the two doesn't reach the other in time.
#[pyfunction]
pub(super) fn city_conflicts(py: Python<'_>, mut bits: numpy::PyReadwriteArray2<u64>) -> PyResult<()> {
    let k = bits.shape()[0];
    city_bits(bits.shape(), k)?;
    let b = bits.as_slice_mut()?;
    py.allow_threads(|| crate::city::conflicts(b, k));
    Ok(())
}

/// Per cell of the mask ``rows``, the sum of ``weights`` over the cells it conflicts with, 0 for the others.
#[pyfunction]
pub(super) fn city_weigh<'py>(py: Python<'py>, bits: PyReadonlyArray2<u64>, weights: PyReadonlyArray1<f64>, rows: PyReadonlyArray1<bool>,
                              threads: usize) -> PyResult<Bound<'py, PyArray1<f64>>> {
    let (b, w, r) = (bits.as_slice()?, weights.as_slice()?, rows.as_slice()?);
    city_bits(bits.shape(), w.len())?;
    city_bits(bits.shape(), r.len())?;
    Ok(py.allow_threads(|| crate::city::weigh(b, w, r, threads)).into_pyarray(py))
}

/// The cells dropped by the peeling, in order. ``score``: per cell, the residents of the set it conflicts with, 0 outside.
#[pyfunction]
pub(super) fn city_peel<'py>(py: Python<'py>, bits: PyReadonlyArray2<u64>, pop: PyReadonlyArray1<f64>, score: PyReadonlyArray1<f64>)
                             -> PyResult<Bound<'py, PyArray1<u32>>> {
    let (b, p, s) = (bits.as_slice()?, pop.as_slice()?, score.as_slice()?);
    city_bits(bits.shape(), p.len())?;
    city_bits(bits.shape(), s.len())?;
    Ok(py.allow_threads(|| crate::city::peel(b, p, s)).into_pyarray(py))
}

/// R5's projection factor at a latitude: FastMath.cos(FastMath.toRadians(lat)).
#[pyfunction]
pub(super) fn cos_lat(lat: f64) -> Option<f64> {
    crate::snap::cos_lat(lat)
}

/// fine::tile_points (the lattice's points, without pyproj): (lat, lon) arrays.
#[pyfunction]
pub(super) fn fine_tile_points<'py>(py: Python<'py>, x0: f64, y0: f64, step_m: f64, size: usize, tx: i32, ty: i32)
                                     -> (Bound<'py, PyArray1<f64>>, Bound<'py, PyArray1<f64>>) {
    let (a, b) = crate::fine::tile_points(x0, y0, step_m, size, tx, ty);
    (a.into_pyarray(py), b.into_pyarray(py))
}

/// The timetable arrays with each pattern's gaps and rides multiplied (stretch.rs): departures, arrivals and
/// no_overtaking, new arrays.
#[pyfunction]
#[allow(clippy::too_many_arguments, clippy::type_complexity)]
pub(super) fn stretch<'py>(
    py: Python<'py>,
    pattern_offsets: PyReadonlyArray1<i64>,
    n_trips: PyReadonlyArray1<i64>,
    time_offsets: PyReadonlyArray1<i64>,
    departures: PyReadonlyArray1<i32>,
    arrivals: PyReadonlyArray1<i32>,
    no_overtaking: PyReadonlyArray1<bool>,
    gaps: PyReadonlyArray1<f64>,
    ride: PyReadonlyArray1<f64>,
) -> PyResult<(Bound<'py, PyArray1<i32>>, Bound<'py, PyArray1<i32>>, Bound<'py, PyArray1<bool>>)> {
    let us = |a: &PyReadonlyArray1<i64>| -> PyResult<Vec<usize>> { Ok(a.as_slice()?.iter().map(|&x| x as usize).collect()) };
    let (po, nt, to) = (us(&pattern_offsets)?, us(&n_trips)?, us(&time_offsets)?);
    let (mut d, mut a, mut free) = (departures.as_slice()?.to_vec(), arrivals.as_slice()?.to_vec(), no_overtaking.as_slice()?.to_vec());
    let (g, r) = (gaps.as_slice()?, ride.as_slice()?);
    py.allow_threads(|| crate::stretch::stretch(&po, &nt, &to, &mut d, &mut a, &mut free, g, r)).map_err(PyValueError::new_err)?;
    Ok((d.into_pyarray(py), a.into_pyarray(py), free.into_pyarray(py)))
}
