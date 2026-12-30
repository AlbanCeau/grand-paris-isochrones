//! The query layer (answer.rs) for the live server: `Lines` and `answer`, the browser's own code.

use super::*;
use crate::answer::{Ask, Lines, Side};
use crate::query::WalkIssue;
use pyo3::types::{PyBytes, PyDict, PyList};

/// A network's lines (answer::Lines): per pattern its route and its mode (an index into bundle.MODES, others
/// "other"), per route its name, GTFS type and colour, per stop its name.
#[pyclass(frozen, name = "Lines")]
pub(super) struct PyLines(pub(super) Lines);

#[pymethods]
impl PyLines {
    #[new]
    fn new(pattern_route: PyReadonlyArray1<i32>, pattern_mode: PyReadonlyArray1<u8>, route_name: Vec<String>,
           route_type: PyReadonlyArray1<i32>, route_color: Vec<String>, stop_name: Vec<String>) -> PyResult<Self> {
        Lines::new(i32_vec(pattern_route)?, pattern_mode.as_slice()?.to_vec(), route_name, i32_vec(route_type)?,
                   route_color, stop_name)
            .map(Self)
            .map_err(PyValueError::new_err)
    }

    /// Per pattern, for the tagged search: its route for a rail mode, else -1.
    fn pattern_tags<'py>(&self, py: Python<'py>) -> Bound<'py, PyArray1<i32>> {
        self.0.pattern_tags().into_pyarray(py)
    }

    /// The rail lines cell tags name: [{id, name, color, mode}] by route.
    fn line_tags<'py>(&self, py: Python<'py>, tags: PyReadonlyArray1<i32>) -> PyResult<Bound<'py, PyList>> {
        let out = PyList::empty(py);
        for l in self.0.line_tags(tags.as_slice()?.iter().copied()) {
            let d = PyDict::new(py);
            d.set_item("id", l.id)?;
            d.set_item("name", l.name)?;
            d.set_item("color", l.color)?;
            d.set_item("mode", l.mode)?;
            out.append(d)?;
        }
        Ok(out)
    }

    /// A route leg (pattern, boarding stop, alighting stop, board time, alight time), named: {line, type, color, from,
    /// to, board, alight} (times "HH:MM").
    fn leg<'py>(&self, py: Python<'py>, leg: [i32; 5]) -> PyResult<Bound<'py, PyDict>> {
        if leg[0] < 0 || leg[0] as usize >= self.0.pattern_route.len() {
            return Err(PyValueError::new_err("pattern out of range"));
        }
        let l = self.0.leg(leg);
        let d = PyDict::new(py);
        d.set_item("line", l.line)?;
        d.set_item("type", l.route_type)?;
        d.set_item("color", l.color)?;
        d.set_item("from", l.from)?;
        d.set_item("to", l.to)?;
        d.set_item("board", l.board)?;
        d.set_item("alight", l.alight)?;
        Ok(d)
    }

    /// The hover route as the page reads it, JSON: minutes (None: not reached), departure second, walk_only, exact
    /// (None: unknown), legs as (pattern, boarding stop, alighting stop, board time, alight time), and when known each
    /// leg's walk, wait and ride (`parts`) and the walk at the end (`egress_s`), seconds (query.rs `breakdown`), the
    /// walks amiss (`issues`: leg, the walk's own seconds or None: not found) and the map's seconds for this departure
    /// when the journey takes another time (`map_s`).
    #[pyo3(signature = (minutes, departure_s, walk_only, exact, legs, parts = None, egress_s = None, issues = None, map_s = None))]
    #[allow(clippy::too_many_arguments)]
    fn route(&self, minutes: Option<i32>, departure_s: i32, walk_only: bool, exact: Option<bool>, legs: Vec<[i32; 5]>,
             parts: Option<Vec<[i32; 3]>>, egress_s: Option<i32>, issues: Option<Vec<(usize, Option<i32>)>>,
             map_s: Option<i32>) -> PyResult<String> {
        let r = self.journey((minutes, departure_s, walk_only, exact, legs, parts.unwrap_or_default(), egress_s,
                              issues.unwrap_or_default(), map_s))?;
        Ok(crate::answer::route_json(&self.0, &r))
    }
}

/// A journey as query.rs' ``route_tuple`` gives it, with its parts.
type Journey = (Option<i32>, i32, bool, Option<bool>, Vec<[i32; 5]>, Vec<[i32; 3]>, Option<i32>, Vec<(usize, Option<i32>)>, Option<i32>);

impl PyLines {
    /// The trip detail's journeys as the panel reads them (answer::detail_json), checked as `journey`.
    pub(super) fn panel(&self, routes: &[crate::query::Route], shown: usize) -> PyResult<String> {
        if routes.iter().flat_map(|r| &r.legs).any(|l| l[0] < 0 || l[0] as usize >= self.0.pattern_route.len()) {
            return Err(PyValueError::new_err("pattern out of range"));
        }
        Ok(crate::answer::detail_json(&self.0, routes, shown))
    }

    fn journey(&self, (minutes, departure_s, walk_only, exact, legs, parts, egress_s, issues, map_s): Journey)
               -> PyResult<crate::query::Route> {
        if legs.iter().any(|l| l[0] < 0 || l[0] as usize >= self.0.pattern_route.len()) {
            return Err(PyValueError::new_err("pattern out of range"));
        }
        if !parts.is_empty() && parts.len() != legs.len() {
            return Err(PyValueError::new_err("parts: one per leg"));
        }
        let issues = issues.into_iter()
            .map(|(leg, full)| (leg, full.map_or(WalkIssue::NotFound, WalkIssue::Cut))).collect();
        Ok(crate::query::Route { minutes, departure_s, walk_only, exact, legs, parts, egress_s, issues, map_s, ..Default::default() })
    }
}

/// The timetable date (yyyymmdd) of a departure at `secs` on the representative `day` (the night rule).
#[pyfunction]
pub(super) fn departure_date(day: i32, secs: i32) -> i32 {
    crate::answer::departure(day, secs)
}

/// Whole minutes (UNREACHED: not reached) as the map's bytes.
#[pyfunction]
pub(super) fn minute_bytes<'py>(py: Python<'py>, minutes: PyReadonlyArray1<i32>) -> PyResult<Bound<'py, PyArray1<u8>>> {
    Ok(minutes.as_slice()?.iter().map(|&m| crate::answer::minute_byte(m)).collect::<Vec<u8>>().into_pyarray(py))
}

/// A timed map against a compared network (answer::keep_timed): per point, this network's median over as many trips
/// as the compared one has. `ranks`: uint8 (TIMED_RANKS, points), row 0 the median; `counts`, `ref_counts`: the trip
/// counts. The finer map's timed comparison, as the 200 m map's (`answer`).
#[pyfunction]
pub(super) fn keep_timed<'py>(py: Python<'py>, ranks: PyReadonlyArray2<u8>, counts: PyReadonlyArray1<u8>,
                              ref_counts: PyReadonlyArray1<u8>) -> PyResult<Bound<'py, PyArray1<u8>>> {
    let n = counts.len();
    if ranks.shape() != [crate::propagation::TIMED_RANKS, n] || ref_counts.len() != n {
        return Err(PyValueError::new_err("ranks (TIMED_RANKS, n), counts and ref_counts (n,)"));
    }
    Ok(crate::answer::keep_timed(ranks.as_slice()?, counts.as_slice()?, ref_counts.as_slice()?).into_pyarray(py))
}

/// An answer (answer::answer): (body bytes, meta JSON without the caller's timings, the compared network's trip
/// counts when the minutes kept them). `m`: this network's minute bytes; `counts`, `ranks` (TIMED_RANKS rows,
/// row 0 the median): a timed map's; `tags`: a tagged map's; `ref_*`: the compared network's.
#[pyfunction]
#[allow(clippy::too_many_arguments, clippy::type_complexity)]
#[pyo3(signature = (lines, m, pop, jobs, *, scenario, date, secs, off, timed, reference=None, ref_m=None,
                    counts=None, ranks=None, ref_counts=None, tags=None))]
pub(super) fn answer<'py>(
    py: Python<'py>,
    lines: &PyLines,
    m: PyReadonlyArray1<u8>,
    pop: PyReadonlyArray1<f64>,
    jobs: PyReadonlyArray1<f64>,
    scenario: &str,
    date: i32,
    secs: i32,
    off: Vec<String>,
    timed: bool,
    reference: Option<&str>,
    ref_m: Option<PyReadonlyArray1<u8>>,
    counts: Option<PyReadonlyArray1<u8>>,
    ranks: Option<PyReadonlyArray2<u8>>,
    ref_counts: Option<PyReadonlyArray1<u8>>,
    tags: Option<PyReadonlyArray1<i32>>,
) -> PyResult<(Bound<'py, PyBytes>, String, Option<Bound<'py, PyArray1<u8>>>)> {
    let n = m.len();
    let (pop, jobs) = (pop.as_slice()?, jobs.as_slice()?);
    if pop.len() != n || jobs.len() != n {
        return Err(PyValueError::new_err("pop and jobs: one per cell"));
    }
    let same = |x: &Option<PyReadonlyArray1<u8>>| x.as_ref().is_none_or(|a| a.len() == n);
    if !same(&ref_m) || !same(&counts) || !same(&ref_counts) || tags.as_ref().is_some_and(|t| t.len() != n) {
        return Err(PyValueError::new_err("one value per cell"));
    }
    let ranks = match ranks {
        None => None,
        Some(r) => {
            if r.shape() != [crate::propagation::TIMED_RANKS, n] {
                return Err(PyValueError::new_err("ranks: (TIMED_RANKS, cells), row 0 the map's"));
            }
            Some(r.as_slice()?.to_vec())
        }
    };
    let vec8 = |x: Option<PyReadonlyArray1<u8>>| -> PyResult<Option<Vec<u8>>> {
        x.map(|a| a.as_slice().map(<[u8]>::to_vec)).transpose().map_err(Into::into)
    };
    let a = Side { m: m.as_slice()?.to_vec(), counts: vec8(counts)?, ranks, tags: tags.map(|t| i32_vec(t)).transpose()? };
    let ref_counts = vec8(ref_counts)?;
    let b = vec8(ref_m)?.map(|m| Side { m, counts: ref_counts, ..Default::default() });
    let ask = Ask { scenario, reference, off: &off, date, secs, timed };
    let (body, meta, kept) = crate::answer::answer(a, b, &ask, &lines.0, pop, jobs);
    Ok((PyBytes::new(py, &body), meta, kept.map(|k| k.into_pyarray(py))))
}
