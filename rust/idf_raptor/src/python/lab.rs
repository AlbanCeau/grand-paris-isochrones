//! `lab.rs` from Python (ticket #82, the `lab` feature).

use super::*;
use crate::lab;
use pyo3::types::PyDict;

pub(super) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(count_origin, m)?)?;
    Ok(())
}

/// One origin's search and propagation, counted: (stop times as `Transit.route(stop_major=True)`, search counts,
/// propagation counts).
#[pyfunction]
#[allow(clippy::too_many_arguments, clippy::type_complexity)]
#[pyo3(signature = (transit, egress, stops, secs, direct, *, speed, limit_s, from_time, to_time, max_rides,
                    max_trip_duration_minutes, walk_speed_mm_per_s, max_walk_time_minutes, board_wait_sec))]
fn count_origin<'py>(py: Python<'py>, transit: Bound<'py, PyTransit>, egress: Bound<'py, PyEgress>, stops: PyReadonlyArray1<i32>,
                     secs: PyReadonlyArray1<i32>, direct: PyReadonlyArray1<i32>, speed: i32, limit_s: i32, from_time: i32,
                     to_time: i32, max_rides: usize, max_trip_duration_minutes: i32, walk_speed_mm_per_s: i32,
                     max_walk_time_minutes: i32, board_wait_sec: i32)
                     -> PyResult<(Bound<'py, PyArray1<i32>>, Bound<'py, PyDict>, Bound<'py, PyDict>)> {
    let r = Request { from_time, to_time, max_rides, max_trip_duration_minutes, walk_speed_mm_per_s, max_walk_time_minutes,
                      board_wait_sec };
    let (t, table) = (&transit.get().inner, &egress.get().table);
    let (s, w, d) = (stops.as_slice()?, secs.as_slice()?, direct.as_slice()?);
    let (times, c, q) = py.allow_threads(|| {
        let (times, c) = lab::count_search(t, &r, s, w);
        let q = lab::count_propagation(table, &times, r.n_minutes(), d, speed, limit_s, max_trip_duration_minutes * 60);
        (times, c, q)
    });
    let (a, b) = (PyDict::new(py), PyDict::new(py));
    for (k, v) in c.fields() {
        a.set_item(k, v)?;
    }
    for (k, v) in q.fields() {
        b.set_item(k, v)?;
    }
    Ok((times.into_pyarray(py), a, b))
}
