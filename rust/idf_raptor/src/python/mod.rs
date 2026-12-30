//! The Python extension (PyO3): thin wrappers over the crate's modules, one file per class.

use crate::propagation::{
    direct_times, propagate, EgressTable, Linkage, OriginSplit, PropagationParams,
};
use crate::raptor::{Request, Transit, Worker, UNREACHED};
use numpy::{
    IntoPyArray, PyArray1, PyArray2, PyReadonlyArray1, PyReadonlyArray2, PyUntypedArrayMethods,
};
use numpy::PyArray3;
#[cfg(feature = "gpu")]
use numpy::PyReadonlyArray3;
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

#[cfg(feature = "build")]
mod build;
mod answer;
mod backward;
mod convert;
mod egress;
mod functions;
#[cfg(feature = "lab")]
mod lab;
mod query;
mod rider;
mod snap;
mod transit;
mod walk;

use convert::*;
use egress::PyEgress;
#[cfg(feature = "gpu")]
use functions::gpu_travel_times;
use functions::{city_conflicts, city_peel, city_weigh, city_within, cos_lat, fine_tile_points, reach_curves, reach_curves_u8, stretch};
use query::PyQuery;
use snap::PySnapper;
use transit::PyTransit;
use walk::PyWalkGraph;

#[pymodule]
fn idf_raptor(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<PyTransit>()?;
    m.add_class::<PyEgress>()?;
    m.add_class::<PyWalkGraph>()?;
    m.add_class::<PySnapper>()?;
    m.add_class::<PyQuery>()?;
    m.add_class::<query::PyPlaces>()?;
    m.add_class::<rider::PyPlanner>()?;
    m.add_class::<rider::PyRider>()?;
    m.add("RIDE_NONE", crate::rider::RIDE_NONE)?;
    m.add("EARLY_BIT", crate::rider::EARLY_BIT)?;
    m.add_class::<answer::PyLines>()?;
    m.add_function(wrap_pyfunction!(answer::answer, m)?)?;
    m.add_function(wrap_pyfunction!(answer::departure_date, m)?)?;
    m.add_function(wrap_pyfunction!(answer::minute_bytes, m)?)?;
    m.add_function(wrap_pyfunction!(answer::keep_timed, m)?)?;
    m.add("MAX_MINUTES", crate::answer::MAX_MINUTES)?;
    m.add("NIGHT_END_S", crate::answer::NIGHT_END_S)?;
    #[cfg(feature = "build")]
    m.add_class::<build::PyTimetable>()?;
    #[cfg(feature = "build")]
    m.add_function(wrap_pyfunction!(build::link_stops, m)?)?;
    #[cfg(feature = "build")]
    m.add_function(wrap_pyfunction!(build::find_transfers, m)?)?;
    #[cfg(feature = "build")]
    m.add_function(wrap_pyfunction!(build::gtfs_stop_ids, m)?)?;
    #[cfg(feature = "build")]
    m.add_function(wrap_pyfunction!(build::osm_streets, m)?)?;
    m.add_function(wrap_pyfunction!(cos_lat, m)?)?;
    m.add_function(wrap_pyfunction!(reach_curves, m)?)?;
    m.add_function(wrap_pyfunction!(reach_curves_u8, m)?)?;
    m.add_class::<backward::PyBackward>()?;
    m.add_class::<backward::PyOrigins>()?;
    m.add_function(wrap_pyfunction!(city_within, m)?)?;
    m.add_function(wrap_pyfunction!(city_conflicts, m)?)?;
    m.add_function(wrap_pyfunction!(city_weigh, m)?)?;
    m.add_function(wrap_pyfunction!(city_peel, m)?)?;
    m.add_function(wrap_pyfunction!(stretch, m)?)?;
    m.add_function(wrap_pyfunction!(fine_tile_points, m)?)?;
    m.add("UNREACHED", UNREACHED)?;
    m.add("HAS_GPU", cfg!(feature = "gpu"))?;
    #[cfg(feature = "gpu")]
    m.add_function(wrap_pyfunction!(gpu_travel_times, m)?)?;
    #[cfg(feature = "lab")]
    lab::register(m)?;
    Ok(())
}
