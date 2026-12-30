//! `Planner` and `Rider`: the timed rider (rider.rs, ticket #60) from Python. `Query.rider` searches, the other
//! `Query.rider_*` methods read its result.

use super::*;
use crate::rider::{Planner, PlannerRules, RiderTimes};

/// The timed rider's planner for a network's stops: IDFM's declared change times as published (CSR by the stop
/// changed from, targets ascending, seconds), and the planner's margins.
#[pyclass(frozen, name = "Planner")]
pub(super) struct PyPlanner {
    pub(super) inner: Planner,
}

#[pymethods]
impl PyPlanner {
    #[new]
    #[allow(clippy::too_many_arguments)]
    #[pyo3(signature = (n_stops, declared_offsets, declared_targets, declared_secs, *,
                        undeclared_extra_s = 120, same_stop_s = 120, early_s = 180, early_headway_s = 900))]
    fn new(n_stops: usize, declared_offsets: PyReadonlyArray1<i64>, declared_targets: PyReadonlyArray1<i32>,
           declared_secs: PyReadonlyArray1<i32>, undeclared_extra_s: i32,
           same_stop_s: i32, early_s: i32, early_headway_s: i32) -> PyResult<Self> {
        let rules = PlannerRules { undeclared_extra_s, same_stop_s, early_s, early_headway_s };
        Planner::new(n_stops, usize_vec(declared_offsets, "declared_offsets")?, i32_vec(declared_targets)?,
                     i32_vec(declared_secs)?, rules)
            .map(|inner| PyPlanner { inner })
            .map_err(PyValueError::new_err)
    }

    /// Resident bytes.
    #[getter]
    fn nbytes(&self) -> usize {
        self.inner.bytes()
    }

    /// The margins: (undeclared_extra_s, same_stop_s, early_s, early_headway_s).
    #[getter]
    fn rules(&self) -> (i32, i32, i32, i32) {
        let r = self.inner.rules;
        (r.undeclared_extra_s, r.same_stop_s, r.early_s, r.early_headway_s)
    }
}

/// A click's timed rider search (`Query.rider`): its access walk and the planner's and rider's times per stop and
/// minute, for `Query.rider_minutes`, `rider_minutes_tagged`, `rider_route` and `rider_point`.
#[pyclass(frozen, name = "Rider")]
pub(super) struct PyRider {
    pub(super) times: RiderTimes,
    pub(super) stops: Vec<i32>,
    pub(super) secs: Vec<i32>,
    pub(super) direct: Vec<i32>,
    pub(super) from_time: i32,
    pub(super) window_min: i32,
}

#[pymethods]
impl PyRider {
    /// Resident bytes of the times.
    #[getter]
    fn nbytes(&self) -> usize {
        self.times.bytes()
    }

    /// The planner's times, (minutes, stops), latest departure first (as `Transit.route`).
    fn planned<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyArray2<i32>>> {
        transposed(py, &self.times.planned_i32(), self.times.n_it)
    }

    /// The rider's times along the plans, (minutes, stops), with the early margin's flag (`EARLY_BIT`), RIDE_NONE
    /// where not ridden.
    fn ridden<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyArray2<i32>>> {
        transposed(py, &self.times.ridden_i32(), self.times.n_it)
    }
}

fn transposed<'py>(py: Python<'py>, by_stop: &[i32], n_it: usize) -> PyResult<Bound<'py, PyArray2<i32>>> {
    let n_stops = by_stop.len() / n_it.max(1);
    let mut out = vec![0i32; by_stop.len()];
    for s in 0..n_stops {
        for i in 0..n_it {
            out[i * n_stops + s] = by_stop[s * n_it + i];
        }
    }
    let a = numpy::ndarray::Array2::from_shape_vec((n_it, n_stops), out).map_err(|e| PyValueError::new_err(e.to_string()))?;
    Ok(a.into_pyarray(py))
}
