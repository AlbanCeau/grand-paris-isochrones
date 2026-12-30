//! `Backward`: whole matrices by one backward pass over the timetable (backward.rs, matrix_pass.py).

use super::*;
use crate::backward::{Backward, Block, Counts, Origins, Walks, Work, D};
use pyo3::types::PyDict;
use std::fs::File;
use std::os::fd::{AsRawFd, FromRawFd};
use std::os::unix::fs::FileExt;
use std::sync::atomic::{AtomicUsize, Ordering::Relaxed};
use std::sync::Mutex;

/// One request on one timetable. ValueError when the pass does not cover it.
#[pyclass(frozen, name = "Backward")]
pub(super) struct PyBackward(Backward, i32);

/// The origins' boardings and walks (`Backward.origins`).
#[pyclass(frozen, name = "BackwardOrigins")]
pub(super) struct PyOrigins {
    boardings: Origins,
    walk_off: Vec<i64>,
    walk_points: Vec<i32>,
    walk_minutes: Vec<u8>,
    linked: Vec<bool>,
}

#[pymethods]
impl PyBackward {
    /// Points per block.
    #[classattr]
    const BLOCK: usize = D;

    #[new]
    #[allow(clippy::too_many_arguments)]
    #[pyo3(signature = (transit, *, from_time, to_time, max_rides, max_trip_duration_minutes, walk_speed_mm_per_s,
                        max_walk_time_minutes, board_wait_sec, egress_limit_s, egress_mm_per_s))]
    fn new(py: Python<'_>, transit: Bound<'_, PyTransit>, from_time: i32, to_time: i32, max_rides: usize, max_trip_duration_minutes: i32,
           walk_speed_mm_per_s: i32, max_walk_time_minutes: i32, board_wait_sec: i32, egress_limit_s: i32, egress_mm_per_s: i32)
           -> PyResult<Self> {
        let r = Request { from_time, to_time, max_rides, max_trip_duration_minutes, walk_speed_mm_per_s, max_walk_time_minutes,
                          board_wait_sec };
        if egress_mm_per_s <= 0 {
            return Err(PyValueError::new_err("egress_mm_per_s must be positive"));
        }
        let t = &transit.get().inner;
        py.allow_threads(|| Backward::new(t, &r, egress_limit_s)).map(|b| PyBackward(b, egress_mm_per_s)).map_err(PyValueError::new_err)
    }

    /// (boardings in the window, of which where the search may take a later trip).
    fn n_boardings(&self) -> (usize, usize) {
        self.0.n_boardings()
    }

    /// The origins: the stops each walks to (CSR: offsets, stops, seconds), the points each reaches on foot
    /// (`Query.walks_to`), and the order they are computed in.
    #[allow(clippy::too_many_arguments)]
    fn origins(&self, py: Python<'_>, offsets: PyReadonlyArray1<i64>, stops: PyReadonlyArray1<i32>, secs: PyReadonlyArray1<i32>,
               walk_offsets: PyReadonlyArray1<i64>, walk_points: PyReadonlyArray1<i32>, walk_minutes: PyReadonlyArray1<u8>,
               linked: PyReadonlyArray1<bool>, order: PyReadonlyArray1<i64>, threads: usize) -> PyResult<PyOrigins> {
        let (off, st, sec) = (offsets.as_slice()?, stops.as_slice()?, secs.as_slice()?);
        let order: Vec<u32> = order.as_slice()?.iter().map(|&o| u32::try_from(o).unwrap_or(u32::MAX)).collect();
        let o = PyOrigins { boardings: py.allow_threads(|| self.0.origins(off, st, sec, &order, threads)).map_err(PyValueError::new_err)?,
                            walk_off: walk_offsets.as_slice()?.to_vec(), walk_points: walk_points.as_slice()?.to_vec(),
                            walk_minutes: walk_minutes.as_slice()?.to_vec(), linked: linked.as_slice()?.to_vec() };
        if o.linked.len() != o.boardings.len() {
            return Err(PyValueError::new_err("linked: one per origin"));
        }
        o.walks().check(o.linked.len(), &self.0).map_err(PyValueError::new_err)?;
        Ok(o)
    }

    /// Blocks `blocks` of `egress`'s points, from every origin. Block b's minutes (origins x BLOCK bytes, 255: not
    /// reached) go to the open file `fd` at b x origins x BLOCK. Returned: the pairs in doubt (origin, point), whose minute
    /// may be too low, and what it took.
    #[allow(clippy::too_many_arguments)]
    fn run<'py>(&self, py: Python<'py>, egress: Bound<'py, PyEgress>, origins: Bound<'py, PyOrigins>, blocks: Vec<usize>, rank: usize,
                fd: i32, threads: usize) -> PyResult<(Bound<'py, PyArray2<i64>>, Bound<'py, PyDict>)> {
        let (table, o) = (&egress.get().table, origins.get());
        let n_blocks = (table.offsets.len() - 1).div_ceil(D);
        if blocks.iter().any(|&b| b >= n_blocks) || rank >= self.0.n_minutes()
            || table.stops.iter().any(|&s| s < 0 || s as usize >= self.0.n_stops()) {
            return Err(PyValueError::new_err("block, rank or egress stop out of range"));
        }
        // borrowed: the caller's file stays open
        let file = std::mem::ManuallyDrop::new(unsafe { File::from_raw_fd(fd) });
        debug_assert_eq!(file.as_raw_fd(), fd);
        let next = AtomicUsize::new(0);
        let done: Mutex<(Vec<(u32, u64)>, Counts, Option<std::io::Error>)> = Default::default();
        py.allow_threads(|| {
            std::thread::scope(|scope| {
                for _ in 0..threads.max(1).min(blocks.len()) {
                    scope.spawn(|| {
                        let mut w = Work::new(&self.0);
                        while let Some(&b) = blocks.get(next.fetch_add(1, Relaxed)) {
                            let Block { minutes, doubt, counts } =
                                self.0.block(b, table, self.1, &o.boardings, &o.walks(), &o.linked, rank, &mut w);
                            let bytes = minutes.as_flattened();
                            let wrote = file.write_all_at(bytes, (b * bytes.len()) as u64);
                            let mut d = done.lock().unwrap();
                            d.0.extend(doubt.iter().map(|&(o, p)| (o, (b * D) as u64 + p as u64)));
                            d.1.add(&counts);
                            if let Err(e) = wrote {
                                d.2 = Some(e);
                                return;
                            }
                        }
                    });
                }
            });
        });
        let (mut doubt, c, failed) = done.into_inner().unwrap();
        if let Some(e) = failed {
            return Err(e.into());
        }
        doubt.sort_unstable();
        let flat: Vec<i64> = doubt.iter().flat_map(|&(o, p)| [o as i64, p as i64]).collect();
        let d = PyDict::new(py);
        for (k, v) in [("minimums", c.minimums), ("origin_minimums", c.origin_minimums), ("labels", c.labels)] {
            d.set_item(k, v)?;
        }
        d.set_item("labels_s", c.labels_s)?;
        d.set_item("minutes_s", c.minutes_s)?;
        let pairs = numpy::ndarray::Array2::from_shape_vec((doubt.len(), 2), flat).map_err(|e| PyValueError::new_err(e.to_string()))?;
        Ok((pairs.into_pyarray(py), d))
    }
}

#[pymethods]
impl PyOrigins {
    fn n_boardings(&self) -> usize {
        self.boardings.n_boardings()
    }
}

impl PyOrigins {
    fn walks(&self) -> Walks<'_> {
        Walks { off: &self.walk_off, points: &self.walk_points, minutes: &self.walk_minutes }
    }
}
