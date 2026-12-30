//! `Snapper`: R5's findSplit, snapping a point to the streets.

use super::*;

/// R5's StreetLayer.findSplit for WALK (see the snap module): the arrays
/// of R5's VertexStore and EdgeStore. ``geom_offsets``/``geom``: each edge
/// pair's intermediate points as CSR of fixed (lat, lon) ints.
#[pyclass(frozen, name = "Snapper")]
pub(super) struct PySnapper(pub(super) crate::snap::Snapper);

#[pymethods]
impl PySnapper {
    #[new]
    #[allow(clippy::too_many_arguments)]
    fn new(
        fixed_lats: PyReadonlyArray1<i32>,
        fixed_lons: PyReadonlyArray1<i32>,
        from: PyReadonlyArray1<i32>,
        to: PyReadonlyArray1<i32>,
        lengths_mm: PyReadonlyArray1<i32>,
        flags: PyReadonlyArray1<i32>,
        geom_offsets: PyReadonlyArray1<i64>,
        geom: PyReadonlyArray1<i32>,
    ) -> PyResult<Self> {
        let offsets = usize_vec(geom_offsets, "geom_offsets")?;
        crate::snap::Snapper::new(
            i32_vec(fixed_lats)?, i32_vec(fixed_lons)?, i32_vec(from)?, i32_vec(to)?, i32_vec(lengths_mm)?,
            flags.as_slice()?, offsets, i32_vec(geom)?,
        )
        .map(Self)
        .map_err(PyValueError::new_err)
    }

    /// findSplit(lat, lon, radius_m, WALK): None, or a dict with edge, seg,
    /// vertex0, vertex1, distance0_mm, distance1_mm, distance_to_edge_mm.
    #[pyo3(signature = (lat, lon, radius_m = crate::snap::LINK_RADIUS_METERS))]
    fn find_split<'py>(&self, py: Python<'py>, lat: f64, lon: f64, radius_m: f64) -> PyResult<Option<Bound<'py, pyo3::types::PyDict>>> {
        let Some(s) = py.allow_threads(|| self.0.find_split(lat, lon, radius_m)) else { return Ok(None) };
        let d = pyo3::types::PyDict::new(py);
        d.set_item("edge", s.edge)?;
        d.set_item("seg", s.seg)?;
        d.set_item("vertex0", s.vertex0)?;
        d.set_item("vertex1", s.vertex1)?;
        d.set_item("distance0_mm", s.distance0_mm)?;
        d.set_item("distance1_mm", s.distance1_mm)?;
        d.set_item("distance_to_edge_mm", s.distance_to_edge_mm)?;
        Ok(Some(d))
    }

    /// Many points at once (all cores): (n, 7) int32 rows of edge, seg,
    /// vertex0, vertex1, distance0_mm, distance1_mm, distance_to_edge_mm;
    /// edge = -1 where no street is in range.
    #[pyo3(signature = (lats, lons, radius_m = crate::snap::LINK_RADIUS_METERS))]
    fn find_splits<'py>(&self, py: Python<'py>, lats: PyReadonlyArray1<f64>, lons: PyReadonlyArray1<f64>,
                        radius_m: f64) -> PyResult<Bound<'py, PyArray2<i32>>> {
        let (la, lo) = (lats.as_slice()?.to_vec(), lons.as_slice()?.to_vec());
        if la.len() != lo.len() {
            return Err(PyValueError::new_err("lats and lons differ in length"));
        }
        let n = la.len();
        let mut out = vec![-1i32; n * 7];
        py.allow_threads(|| {
            let threads = std::thread::available_parallelism().map_or(1, |t| t.get()).min(n.max(1));
            let per = n.div_ceil(threads.max(1)).max(1);
            std::thread::scope(|scope| {
                for (c, block) in out.chunks_mut(per * 7).enumerate() {
                    let (la, lo) = (&la, &lo);
                    scope.spawn(move || {
                        for (r, row) in block.chunks_mut(7).enumerate() {
                            let i = c * per + r;
                            if let Some(s) = self.0.find_split(la[i], lo[i], radius_m) {
                                row.copy_from_slice(&[s.edge, s.seg, s.vertex0, s.vertex1, s.distance0_mm,
                                                      s.distance1_mm, s.distance_to_edge_mm]);
                            }
                        }
                    });
                }
            });
        });
        numpy::ndarray::Array2::from_shape_vec((n, 7), out)
            .map(|a| a.into_pyarray(py))
            .map_err(|e| PyValueError::new_err(e.to_string()))
    }

    #[getter]
    fn n_vertices(&self) -> usize {
        self.0.n_vertices()
    }
}
