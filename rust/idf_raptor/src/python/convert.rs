//! Converting and checking arrays passed from Python.

use super::*;

pub(super) fn usize_vec(a: PyReadonlyArray1<i64>, name: &str) -> PyResult<Vec<usize>> {
    a.as_slice()?
        .iter()
        .map(|&v| {
            usize::try_from(v)
                .map_err(|_| PyValueError::new_err(format!("{name}: negative offset")))
        })
        .collect()
}

pub(super) fn bool_vec(a: PyReadonlyArray1<bool>) -> PyResult<Vec<bool>> {
    Ok(a.as_slice()?.to_vec())
}

pub(super) fn i32_vec(a: PyReadonlyArray1<i32>) -> PyResult<Vec<i32>> {
    Ok(a.as_slice()?.to_vec())
}

pub(super) fn check_csr(offsets: &[usize], n: usize, data_len: usize, name: &str) -> PyResult<()> {
    if offsets.len() != n + 1
        || offsets[0] != 0
        || *offsets.last().unwrap() != data_len
        || offsets.windows(2).any(|w| w[0] > w[1])
    {
        return Err(PyValueError::new_err(format!("{name}: malformed offsets")));
    }
    Ok(())
}
