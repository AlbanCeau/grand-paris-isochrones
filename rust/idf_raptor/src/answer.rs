//! The query layer (ticket #45 step 7, #29): what a live map's answer is made of around the search, written once for
//! its two callers, the live server (`idf_raptor.Lines`, `idf_raptor.answer`, through PyO3) and the browser (wasm.rs):
//!
//! - the night rule: a departure before 05:00 means the night after the representative day (`departure`);
//! - minutes as bytes: whole minutes, 255 not reached within the trip limit, at most 120 (`minute_byte`);
//! - reach curves: residents and jobs reachable within each minute (`reach`);
//! - a timed map against a compared network: the median over as many trips as the compared one has (`keep_timed`);
//! - line tags: per pattern its rail line, and the lines a map's tags name (`Lines`);
//! - the hover route's legs with their names (`Lines::leg`);
//! - an answer's body (minutes, the compared network's after them, then the line tags, uint16 per cell) and the meta
//!   both callers send (`answer`); each adds its own timings.

use crate::propagation::TIMED_RANKS;
use crate::query::WalkIssue;
use crate::raptor::UNREACHED;

/// The routing limit; `UNREACHED_BYTE` is beyond it.
pub const MAX_MINUTES: i32 = 120;
pub const UNREACHED_BYTE: u8 = 255;
/// Before this time of day, a departure means the night after the representative day.
pub const NIGHT_END_S: i32 = 5 * 3600;
/// The map's modes, the order of `Lines::pattern_mode`'s indices (bundle.MODES).
pub const MODES: [&str; 5] = ["metro", "rer", "transilien", "tram", "bus"];
/// The rail modes whose lines tag a map (Bundle.HEAVY_MODES).
pub const HEAVY_MODES: [&str; 4] = ["metro", "rer", "transilien", "tram"];

// --------------------------------------------------------------------------- //
// Dates (yyyymmdd integers)
// --------------------------------------------------------------------------- //
pub fn days_from_epoch(date: i32) -> i64 {
    // Howard Hinnant's days_from_civil
    let (y, m, d) = (i64::from(date / 10000), i64::from(date / 100 % 100), i64::from(date % 100));
    let y = if m <= 2 { y - 1 } else { y };
    let era = y.div_euclid(400);
    let yoe = y - era * 400;
    let doy = (153 * (m + if m > 2 { -3 } else { 9 }) + 2) / 5 + d - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    era * 146097 + doe - 719468
}

/// `date` (yyyymmdd) plus `days`.
pub fn add_days(date: i32, days: i32) -> i32 {
    let z = days_from_epoch(date) + i64::from(days) + 719468;
    let era = z.div_euclid(146097);
    let doe = z - era * 146097;
    let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    let y = yoe + era * 400 + i64::from(m <= 2);
    (y * 10000 + m * 100 + d) as i32
}

/// The timetable's date of a departure at `secs` (seconds after midnight) on the representative `day` (yyyymmdd):
/// the night after it before `NIGHT_END_S` (bundle.departure).
pub fn departure(day: i32, secs: i32) -> i32 {
    if secs < NIGHT_END_S { add_days(day, 1) } else { day }
}

/// "YYYY-MM-DDTHH:MM:SS" (Python's datetime.isoformat).
pub fn iso(date: i32, secs: i32) -> String {
    format!("{:04}-{:02}-{:02}T{:02}:{:02}:{:02}", date / 10000, date / 100 % 100, date % 100, secs / 3600,
            secs / 60 % 60, secs % 60)
}

/// "HH:MM" of a time of day in seconds, past midnight wrapped (the hover route's times).
pub fn hm(secs: i32) -> String {
    format!("{:02}:{:02}", secs.div_euclid(3600).rem_euclid(24), secs.div_euclid(60).rem_euclid(60))
}

// --------------------------------------------------------------------------- //
// Minutes, reach curves, the timed comparison
// --------------------------------------------------------------------------- //
/// Whole minutes (`UNREACHED`: not within the trip limit) as the map's byte.
pub fn minute_byte(m: i32) -> u8 {
    if m == UNREACHED { UNREACHED_BYTE } else { m.clamp(0, MAX_MINUTES) as u8 }
}

/// Residents and jobs reachable within 0..=MAX_MINUTES minutes: per minute the weights of the cells reached by then,
/// summed cell by cell in order, rounded half to even (numpy's `round`).
pub fn reach(m: &[u8], pop: &[f64], jobs: &[f64]) -> (Vec<i64>, Vec<i64>) {
    let n = MAX_MINUTES as usize + 1;
    let (mut p, mut j) = (vec![0.0f64; n], vec![0.0f64; n]);
    for (i, &x) in m.iter().enumerate() {
        if (x as i32) <= MAX_MINUTES {
            p[x as usize] += pop[i];
            j[x as usize] += jobs[i];
        }
    }
    for k in 1..n {
        p[k] += p[k - 1];
        j[k] += j[k - 1];
    }
    let round = |v: Vec<f64>| v.into_iter().map(|x| x.round_ties_even() as i64).collect();
    (round(p), round(j))
}

/// A timed map against a compared network (propagation.rs `timed_pick_keep`): per cell, the median over as many
/// trips as the compared network has (`ref_counts`), the slowest dropped where this network has more (`counts`).
/// `ranks`: this network's minutes by rank, TIMED_RANKS rows of one byte per cell, row 0 the median; the row
/// `timed_rank` names, the last one beyond (the page clamps those).
pub fn keep_timed(ranks: &[u8], counts: &[u8], ref_counts: &[u8]) -> Vec<u8> {
    let n = counts.len();
    let pi = |x: i32| (x + 1) / 2 - 1; // percentile_index(x, 50), x >= 1
    (0..n)
        .map(|k| {
            let (c, r) = (counts[k] as i32, ref_counts[k] as i32);
            let j = if c == 0 || r == 0 { 0 } else { (pi(c) - pi(c.min(r))).clamp(0, TIMED_RANKS as i32 - 1) as usize };
            let t = ranks[j * n + k];
            if t == UNREACHED_BYTE { UNREACHED_BYTE } else { t.min(MAX_MINUTES as u8) }
        })
        .collect()
}

// --------------------------------------------------------------------------- //
// Lines
// --------------------------------------------------------------------------- //
/// A network's lines as its caller numbers them (the server: the bundle's lines/; the browser: the master network's
/// common numbering): per pattern its route and mode (an index into `MODES`, others "other"), per route its name,
/// GTFS type and colour (IDFM's where the feed differs, linecolours), per stop its name.
#[derive(Clone, Debug, Default)]
pub struct Lines {
    pub pattern_route: Vec<i32>,
    pub pattern_mode: Vec<u8>,
    pub route_name: Vec<String>,
    pub route_type: Vec<i32>,
    pub route_color: Vec<String>,
    pub stop_name: Vec<String>,
    /// per route, the mode of its first pattern
    route_mode: Vec<&'static str>,
}

/// A line a map's tags name.
#[derive(Clone, Debug, PartialEq)]
pub struct LineTag {
    pub id: i32,
    pub name: String,
    pub color: String,
    pub mode: &'static str,
}

/// A hover route's leg, named.
#[derive(Clone, Debug, PartialEq)]
pub struct Leg {
    pub line: String,
    pub route_type: i32,
    pub color: String,
    pub from: String,
    pub to: String,
    pub board: String,
    pub alight: String,
}

impl Lines {
    pub fn new(pattern_route: Vec<i32>, pattern_mode: Vec<u8>, route_name: Vec<String>, route_type: Vec<i32>,
               route_color: Vec<String>, stop_name: Vec<String>) -> Result<Lines, String> {
        let nr = route_name.len();
        if pattern_mode.len() != pattern_route.len() || route_type.len() != nr || route_color.len() != nr
            || pattern_route.iter().any(|&r| r < 0 || r as usize >= nr)
        {
            return Err("lines: inconsistent lengths or routes".into());
        }
        let mut route_mode: Vec<Option<&'static str>> = vec![None; nr];
        for (&r, &m) in pattern_route.iter().zip(&pattern_mode) {
            route_mode[r as usize].get_or_insert(MODES.get(m as usize).copied().unwrap_or("other"));
        }
        let route_mode = route_mode.into_iter().map(|m| m.unwrap_or("other")).collect();
        Ok(Lines { pattern_route, pattern_mode, route_name, route_type, route_color, stop_name, route_mode })
    }

    /// Per pattern, for the tagged search: its route for a rail mode (metro, RER, Transilien, tram), else -1.
    pub fn pattern_tags(&self) -> Vec<i32> {
        self.pattern_route
            .iter()
            .zip(&self.pattern_mode)
            .map(|(&r, &m)| if (m as usize) < HEAVY_MODES.len() { r } else { -1 })
            .collect()
    }

    /// The rail lines a map's cell tags name (`(route + 1) << 1 | feeder`, 0 or 1: none), by route.
    pub fn line_tags(&self, tags: impl IntoIterator<Item = i32>) -> Vec<LineTag> {
        let ids: std::collections::BTreeSet<i32> = tags.into_iter().filter(|&g| g >= 2).map(|g| (g >> 1) - 1).collect();
        ids.into_iter()
            .filter(|&r| (r as usize) < self.route_name.len())
            .map(|r| {
                let c = &self.route_color[r as usize];
                LineTag { id: r, name: self.route_name[r as usize].clone(),
                          color: format!("#{}", if c.is_empty() { "888888" } else { c }),
                          mode: self.route_mode[r as usize] }
            })
            .collect()
    }

    /// A route leg (pattern, boarding stop, alighting stop, board time, alight time), named.
    pub fn leg(&self, leg: [i32; 5]) -> Leg {
        let [pattern, board, alight, t_board, t_alight] = leg;
        let r = self.pattern_route[pattern as usize] as usize;
        let stop = |s: i32| self.stop_name.get(s as usize).cloned().unwrap_or_default();
        Leg { line: self.route_name[r].clone(), route_type: self.route_type[r], color: self.route_color[r].clone(),
              from: stop(board), to: stop(alight), board: hm(t_board), alight: hm(t_alight) }
    }
}

// --------------------------------------------------------------------------- //
// JSON (no dependency: what the meta needs)
// --------------------------------------------------------------------------- //
pub fn json_str(out: &mut String, s: &str) {
    out.push('"');
    for ch in s.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out.push('"');
}

fn json_ints(out: &mut String, v: &[i64]) {
    out.push('[');
    for (i, x) in v.iter().enumerate() {
        if i > 0 {
            out.push(',');
        }
        out.push_str(&x.to_string());
    }
    out.push(']');
}

pub fn lines_json(out: &mut String, lines: &[LineTag]) {
    out.push('[');
    for (i, l) in lines.iter().enumerate() {
        if i > 0 {
            out.push(',');
        }
        out.push_str(&format!("{{\"id\":{},\"name\":", l.id));
        json_str(out, &l.name);
        out.push_str(",\"color\":");
        json_str(out, &l.color);
        out.push_str(",\"mode\":");
        json_str(out, l.mode);
        out.push('}');
    }
    out.push(']');
}

/// The hover route as the page reads it (LiveEngine.route): minutes (null: not reached), departure, walk_only, exact
/// when known, legs named. Only when something is amiss (query.rs `WalkIssue`, `Route::map_s`): a leg's `walk_issue`
/// ("not_found", or "cut" with the walk's own `walk_full_s`), and `map_minutes`, the time the map counts for this
/// departure when the journey takes another.
pub fn route_json(lines: &Lines, r: &crate::query::Route) -> String {
    journey_json(lines, r, false)
}

/// The journeys of the trip detail (query.rs `routes_all`, `rider_routes`), a list: each as `route_json`, its legs with where they come from
/// (`pattern`, `from_stop`, `to_stop`: the timetable's numbers) and their times to the second (`board_s`, `alight_s`), `counted_s`,
/// the seconds the map counts for it, and `map` on the one whose time the map shows.
pub fn detail_json(lines: &Lines, routes: &[crate::query::Route], shown: usize) -> String {
    let mut o = String::from("[");
    for (i, r) in routes.iter().enumerate() {
        if i > 0 {
            o.push(',');
        }
        o.push_str(&journey_json(lines, r, true));
        if i == shown {
            o.pop();
            o.push_str(",\"map\":true}");
        }
    }
    o.push(']');
    o
}

/// The walks of a journey (bundle.py `detail_walks`): the first (`access`) and the last (`egress`), or on foot all the way
/// (`direct`), each where there is one: coords [[lon, lat]], seconds.
pub fn walks_json(walks: &[(&str, Option<&crate::query::WalkLeg>)]) -> String {
    let mut o = String::from("{");
    for (name, w) in walks.iter().filter_map(|&(name, w)| Some((name, w?))) {
        if o.len() > 1 {
            o.push(',');
        }
        json_str(&mut o, name);
        o.push_str(":{\"coords\":[");
        for (i, (lat, lon)) in w.coords.iter().enumerate() {
            o.push_str(&format!("{}[{lon},{lat}]", if i > 0 { "," } else { "" }));
        }
        o.push_str(&format!("],\"total_s\":{}", w.total));
        if name != "direct" {
            o.push_str(&format!(",\"street_s\":{},\"station_s\":{},\"entrance\":{}", w.street, w.station_s, w.entrance));
        }
        o.push('}');
    }
    o.push('}');
    o
}

fn journey_json(lines: &Lines, r: &crate::query::Route, stops: bool) -> String {
    let mut o = String::from("{\"minutes\":");
    o.push_str(&r.minutes.map_or("null".to_string(), |m| m.to_string()));
    o.push_str(",\"departure\":");
    json_str(&mut o, &hm(r.departure_s));
    o.push_str(&format!(",\"walk_only\":{}", r.walk_only));
    if let Some(e) = r.exact {
        o.push_str(&format!(",\"exact\":{e}"));
    }
    o.push_str(",\"legs\":[");
    for (i, leg) in r.legs.iter().enumerate() {
        let l = lines.leg(*leg);
        if i > 0 {
            o.push(',');
        }
        o.push_str("{\"line\":");
        json_str(&mut o, &l.line);
        o.push_str(&format!(",\"type\":{},\"color\":", l.route_type));
        json_str(&mut o, &l.color);
        o.push_str(",\"from\":");
        json_str(&mut o, &l.from);
        o.push_str(",\"to\":");
        json_str(&mut o, &l.to);
        o.push_str(",\"board\":");
        json_str(&mut o, &l.board);
        o.push_str(",\"alight\":");
        json_str(&mut o, &l.alight);
        if let Some([walk, wait, ride]) = r.parts.get(i) {
            o.push_str(&format!(",\"walk_s\":{walk},\"wait_s\":{wait},\"ride_s\":{ride}"));
        }
        match r.issues.iter().find(|(k, _)| *k == i) {
            Some((_, WalkIssue::NotFound)) => o.push_str(",\"walk_issue\":\"not_found\""),
            Some((_, WalkIssue::Cut(full))) => o.push_str(&format!(",\"walk_issue\":\"cut\",\"walk_full_s\":{full}")),
            None => {}
        }
        if stops {
            let [pattern, from, to, board, alight] = leg;
            o.push_str(&format!(",\"pattern\":{pattern},\"from_stop\":{from},\"to_stop\":{to},\"board_s\":{board},\"alight_s\":{alight}"));
        }
        o.push('}');
    }
    o.push(']');
    if let (Some(e), false) = (r.egress_s, r.parts.is_empty()) {
        o.push_str(&format!(",\"egress_s\":{e}"));
    }
    if let Some(m) = r.map_s {
        o.push_str(&format!(",\"map_minutes\":{}", m / 60));
    }
    if let (true, Some(t)) = (stops, r.counted_s) {
        o.push_str(&format!(",\"counted_s\":{t}"));
    }
    if r.at_random {
        o.push_str(",\"at_random\":true");
    }
    o.push('}');
    o
}

// --------------------------------------------------------------------------- //
// An answer
// --------------------------------------------------------------------------- //
/// One network's minutes for a click: one byte per cell; for a timed map its trip counts and its minutes by rank
/// (`keep_timed`'s rows, row 0 the median); for a tagged one its cells' line tags.
#[derive(Default)]
pub struct Side {
    pub m: Vec<u8>,
    pub counts: Option<Vec<u8>>,
    pub ranks: Option<Vec<u8>>,
    pub tags: Option<Vec<i32>>,
}

/// What a click asked: the network shown and the one compared (when not the same, with a baseline), the modes taken
/// out (as asked), the departure (timetable date, seconds), timed or not.
pub struct Ask<'a> {
    pub scenario: &'a str,
    pub reference: Option<&'a str>,
    pub off: &'a [String],
    pub date: i32,
    pub secs: i32,
    pub timed: bool,
}

/// An answer's body and meta (LiveEngine.query, worker.js tt): the minutes (a timed comparison: the median over as
/// many trips as the compared network has), then the compared network's, then this network's line tags (uint16 per
/// cell, 0 where not reached); the meta's departure, scenario, modes out, timed, reach curves (and the compared
/// network's, `base_*`), the lines the tags name. Also the compared network's trip counts when the minutes kept them
/// (the hover route reads them: `propagation::keep_of`).
pub fn answer(a: Side, b: Option<Side>, ask: &Ask, lines: &Lines, pop: &[f64], jobs: &[f64])
              -> (Vec<u8>, String, Option<Vec<u8>>) {
    let mut m = a.m;
    let mut kept = None;
    if let (true, Some(b)) = (ask.timed, &b) {
        if let (Some(ranks), Some(counts), Some(rc)) = (&a.ranks, &a.counts, &b.counts) {
            m = keep_timed(ranks, counts, rc);
            kept = Some(rc.clone());
        }
    }
    let mut meta = String::from("{\"departure\":");
    json_str(&mut meta, &iso(ask.date, ask.secs));
    meta.push_str(",\"scenario\":");
    json_str(&mut meta, ask.scenario);
    meta.push_str(",\"off\":[");
    for (i, o) in ask.off.iter().enumerate() {
        if i > 0 {
            meta.push(',');
        }
        json_str(&mut meta, o);
    }
    meta.push_str(&format!("],\"timed\":{}", ask.timed));
    let (rp, rj) = reach(&m, pop, jobs);
    meta.push_str(",\"reach_pop\":");
    json_ints(&mut meta, &rp);
    meta.push_str(",\"reach_jobs\":");
    json_ints(&mut meta, &rj);
    let mut body = m;
    if let Some(b) = &b {
        meta.push_str(",\"ref\":");
        json_str(&mut meta, ask.reference.unwrap_or(""));
        let (bp, bj) = reach(&b.m, pop, jobs);
        meta.push_str(",\"base_reach_pop\":");
        json_ints(&mut meta, &bp);
        meta.push_str(",\"base_reach_jobs\":");
        json_ints(&mut meta, &bj);
        meta.push_str(",\"baseline\":true");
    }
    if let Some(tags) = &a.tags {
        let n = tags.len();
        let zeroed: Vec<i32> = tags.iter().zip(&body[..n]).map(|(&g, &x)| if x == UNREACHED_BYTE { 0 } else { g }).collect();
        meta.push_str(",\"tagged\":true,\"lines\":");
        lines_json(&mut meta, &lines.line_tags(zeroed.iter().copied()));
        if let Some(b) = &b {
            body.extend_from_slice(&b.m);
        }
        for g in zeroed {
            body.extend_from_slice(&(g.clamp(0, u16::MAX as i32) as u16).to_le_bytes());
        }
    } else if let Some(b) = &b {
        body.extend_from_slice(&b.m);
    }
    meta.push('}');
    (body, meta, kept)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn night_rule_and_times() {
        assert_eq!(departure(20261208, 8 * 3600), 20261208);
        assert_eq!(departure(20261208, 3600), 20261209);
        assert_eq!(departure(20261231, 0), 20270101);
        assert_eq!(iso(20261209, 3600 + 300), "2026-12-09T01:05:00");
        assert_eq!(hm(25 * 3600 + 120), "01:02");
    }

    #[test]
    fn reach_rounds_half_to_even() {
        let (p, j) = reach(&[0, 1, 255, 1], &[0.5, 1.0, 9.0, 1.0], &[2.5, 0.0, 1.0, 0.0]);
        assert_eq!((p[0], p[1], p[120]), (0, 2, 2)); // 0.5 -> 0, 2.5 -> 2
        assert_eq!(j[0], 2);
    }

    #[test]
    fn timed_comparison() {
        // 2 cells; ranks rows: median, rank 1.. (TIMED_RANKS rows)
        let n = 2;
        let mut ranks = vec![UNREACHED_BYTE; TIMED_RANKS * n];
        ranks[..2].copy_from_slice(&[30, 40]);
        ranks[2..4].copy_from_slice(&[28, 38]);
        ranks[4..6].copy_from_slice(&[25, 35]);
        // cell 0: 5 trips here, 2 on the compared network: pi(5)=2, pi(2)=0 -> rank 2; cell 1: no comparison
        assert_eq!(keep_timed(&ranks, &[5, 4], &[2, 0]), vec![25, 40]);
        // far more trips than the compared network's one: the last row
        ranks[(TIMED_RANKS - 1) * n] = 11;
        assert_eq!(keep_timed(&ranks, &[60, 0], &[1, 0])[0], 11);
    }

    #[test]
    fn lines_and_answer() {
        let l = Lines::new(vec![0, 1, 0], vec![0, 4, 0], vec!["1".into(), "21".into()], vec![1, 3],
                           vec!["FFCD00".into(), String::new()], vec!["A".into(), "B".into()]).unwrap();
        assert_eq!(l.pattern_tags(), vec![0, -1, 0]);
        let t = l.line_tags([0, 1, 2, 3, 4]);
        assert_eq!(t.len(), 2);
        assert_eq!((t[0].name.as_str(), t[0].color.as_str(), t[0].mode), ("1", "#FFCD00", "metro"));
        assert_eq!((t[1].color.as_str(), t[1].mode), ("#888888", "bus"));
        let ask = Ask { scenario: "gpe2031", reference: Some("current"), off: &["bus".to_string()], date: 20261208,
                        secs: 8 * 3600, timed: false };
        let a = Side { m: vec![3, 255], tags: Some(vec![2, 2]), ..Default::default() };
        let b = Side { m: vec![4, 5], ..Default::default() };
        let (body, meta, kept) = answer(a, Some(b), &ask, &l, &[1.0, 2.0], &[0.0, 1.0]);
        assert_eq!(body, vec![3, 255, 4, 5, 2, 0, 0, 0]);
        assert!(kept.is_none());
        assert!(meta.starts_with("{\"departure\":\"2026-12-08T08:00:00\",\"scenario\":\"gpe2031\",\"off\":[\"bus\"]"));
        assert!(meta.contains("\"ref\":\"current\"") && meta.contains("\"baseline\":true"));
        assert!(meta.contains("\"lines\":[{\"id\":0,\"name\":\"1\",\"color\":\"#FFCD00\",\"mode\":\"metro\"}]"));
    }

    #[test]
    fn a_route_says_what_is_amiss_only_when_something_is() {
        let l = Lines::new(vec![0, 1], vec![0, 4], vec!["1".into(), "21".into()], vec![1, 3],
                           vec!["FFCD00".into(), String::new()], vec!["A".into(), "B".into()]).unwrap();
        let mut r = crate::query::Route { minutes: Some(20), departure_s: 8 * 3600, exact: Some(true),
                                          legs: vec![[0, 0, 1, 28_920, 29_400], [1, 1, 0, 29_460, 29_700]],
                                          parts: vec![[60, 60, 480], [0, 60, 240]], egress_s: Some(300), ..Default::default() };
        let plain = route_json(&l, &r);
        assert!(!plain.contains("walk_issue") && !plain.contains("map_minutes"), "{plain}");
        assert!(plain.ends_with("\"walk_s\":0,\"wait_s\":60,\"ride_s\":240}],\"egress_s\":300}"), "{plain}");
        r.issues = vec![(0, WalkIssue::Cut(200)), (1, WalkIssue::NotFound)];
        (r.exact, r.map_s) = (Some(false), Some(18 * 60 + 59));
        let odd = route_json(&l, &r);
        assert!(odd.contains("\"ride_s\":480,\"walk_issue\":\"cut\",\"walk_full_s\":200}"), "{odd}");
        assert!(odd.contains("\"ride_s\":240,\"walk_issue\":\"not_found\"}"), "{odd}");
        assert!(odd.contains("\"exact\":false") && odd.ends_with(",\"egress_s\":300,\"map_minutes\":18}"), "{odd}");
    }
}
