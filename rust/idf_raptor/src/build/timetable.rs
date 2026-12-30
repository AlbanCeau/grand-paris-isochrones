//! R5's transit layer from a GTFS feed (`TransitLayer.loadFromGtfs`, R5 v7.5), and a day's timetable arrays as
//! `r5_export.export_arrays` writes them into a bundle.
//!
//! Numbering, as R5's: stops in stop_id order (every row of stops.txt), service codes in service_id order, patterns
//! as their first usable trip comes in trip_id order (gtfs-lib's pattern of a trip: route, stops, pick-up and drop-off
//! types), routes as their first pattern comes. Trips within a pattern by first departure, a stable sort (R5's
//! `Collections.sort`), so equal departures keep trip_id order.

use super::gtfs::{Feed, StopTime, INT_MISSING};
pub use crate::answer::{add_days, days_from_epoch};
use geographiclib_rs::{Geodesic, InverseGeodesic};
use std::collections::HashMap;

pub const DAY_S: i32 = 86400;

/// R5's `RouteInfo`, the fields a bundle keeps.
#[derive(Debug, Clone)]
pub struct RouteInfo {
    pub route_id: String,
    pub short_name: Option<String>,
    pub long_name: Option<String>,
    pub route_type: i32,
    pub color: Option<String>,
    pub agency_name: Option<String>,
}

/// One trip pattern: its stops, and its trips sorted by first departure, `departures`/`arrivals` trip after trip.
#[derive(Debug, Clone)]
pub struct Pattern {
    pub route: u32,
    pub stops: Vec<u32>,
    pub pickup: Vec<bool>,
    pub dropoff: Vec<bool>,
    pub departures: Vec<i32>,
    pub arrivals: Vec<i32>,
    /// Service code of each trip.
    pub services: Vec<u32>,
}

impl Pattern {
    pub fn n_trips(&self) -> usize {
        self.services.len()
    }

    fn trip(&self, t: usize) -> (&[i32], &[i32]) {
        let n = self.stops.len();
        (&self.departures[t * n..(t + 1) * n], &self.arrivals[t * n..(t + 1) * n])
    }
}

pub struct Timetable {
    /// GTFS stop_id of each stop (unscoped), R5's order.
    pub stop_ids: Vec<String>,
    pub stop_names: Vec<Option<String>>,
    pub stop_lats: Vec<f64>,
    pub stop_lons: Vec<f64>,
    pub routes: Vec<RouteInfo>,
    pub patterns: Vec<Pattern>,
    /// Per service code: its calendar and exceptions (gtfs::Service).
    services: Vec<super::gtfs::Service>,
    /// Trips R5 left out, by reason (the log lines R5 writes).
    pub skipped: HashMap<&'static str, usize>,
}

/// gtfs-lib's `getInterpolatedStopTimesForTrip`: missing times filled from the other time of the stop, then the
/// stops without times between two timed ones by distance (GeoTools' GeodeticCalculator, which is GeographicLib on
/// WGS84). Err when the first or the last stop has no time.
fn interpolated(feed: &Feed, trip: usize) -> Result<Vec<StopTime>, &'static str> {
    let mut st = feed.trip_stop_times(trip).to_vec();
    if st.is_empty() {
        return Ok(st);
    }
    for s in &mut st {
        if s.arrival != INT_MISSING && s.departure == INT_MISSING {
            s.departure = s.arrival;
        }
        if s.arrival == INT_MISSING && s.departure != INT_MISSING {
            s.arrival = s.departure;
        }
    }
    if st[0].departure == INT_MISSING || st[st.len() - 1].departure == INT_MISSING {
        return Err("first and last stops do not both have times");
    }
    let geod = Geodesic::wgs84();
    let dist = |a: u32, b: u32| -> Result<f64, &'static str> {
        let (Some(a), Some(b)) = (feed.stops.get(a as usize), feed.stops.get(b as usize)) else {
            return Err("interpolation through a stop not in stops.txt");
        };
        Ok(geod.inverse(a.lat, a.lon, b.lat, b.lon))
    };
    let mut start: Option<usize> = None;
    for i in 0..st.len() {
        if st[i].departure == INT_MISSING && start.is_none() {
            start = Some(i);
        } else if st[i].departure != INT_MISSING {
            let Some(b) = start else { continue };
            let mut total = 0.0;
            let mut lengths = Vec::with_capacity(i - b);
            for k in b..i {
                let d = dist(st[k - 1].stop, st[k].stop)?;
                total += d;
                lengths.push(d);
            }
            total += dist(st[i - 1].stop, st[i].stop)?;
            let before = st[b - 1].departure;
            let total_time = st[i].arrival.wrapping_sub(before);
            let mut so_far = 0.0;
            for (j, k) in (b..i).enumerate() {
                so_far += lengths[j];
                // (int) (departureBeforeInterpolation + totalTime * (lengthSoFar / total)): Java's cast truncates,
                // saturates and maps NaN to 0, as Rust's `as`
                let t = (f64::from(before) + f64::from(total_time) * (so_far / total)) as i32;
                st[k].arrival = t;
                st[k].departure = t;
            }
            start = None;
        }
    }
    Ok(st)
}

/// R5's `TransitLayer.getTransitModes`: Err for the route types R5 refuses (it throws when filtering patterns).
pub fn transit_mode(route_type: i32) -> Result<&'static str, String> {
    let m = match route_type {
        100..=199 | 300..=499 => "RAIL",
        200..=299 | 700..=899 => "BUS",
        500..=699 => "SUBWAY",
        900..=999 => "TRAM",
        1000..=1099 | 1200..=1299 => "FERRY",
        1100..=1199 => "AIR",
        1300..=1399 => "GONDOLA",
        1400..=1499 => "FUNICULAR",
        0 | 12 => "TRAM",
        1 => "SUBWAY",
        2 => "RAIL",
        3 | 11 => "BUS",
        4 => "FERRY",
        5 => "CABLE_CAR",
        6 => "GONDOLA",
        7 => "FUNICULAR",
        _ => return Err(format!("route_type {route_type} not supported by R5")),
    };
    Ok(m)
}

impl Timetable {
    /// `TransitLayer.loadFromGtfs` on one feed. Errs where R5 would fail (frequency-based trips, which the bundle
    /// export refuses; a trip without a known service; a stop time at a stop not in stops.txt).
    pub fn from_feed(feed: &Feed) -> Result<Timetable, String> {
        if feed.n_frequencies > 0 {
            return Err(format!("{} frequencies.txt rows: frequency-based trips are not ported", feed.n_frequencies));
        }
        let service_code: HashMap<&str, u32> =
            feed.services.iter().enumerate().map(|(i, s)| (s.id.as_str(), i as u32)).collect();
        // gtfs-lib's pattern of a trip, from its raw stop times: route, stops, pick-up and drop-off types
        type Key = (Option<String>, Vec<u32>, Vec<i32>, Vec<i32>);
        let mut pattern_of_key: HashMap<Key, u32> = HashMap::new();
        let mut route_index: HashMap<String, u32> = HashMap::new();
        let mut routes = Vec::new();
        let mut patterns: Vec<Pattern> = Vec::new();
        let mut skipped: HashMap<&'static str, usize> = HashMap::new();
        for (t, trip) in feed.trips.iter().enumerate() {
            let st = match interpolated(feed, t) {
                Ok(st) => st,
                Err(e) if e.starts_with("first") => {
                    *skipped.entry(e).or_default() += 1;
                    continue;
                }
                Err(e) => return Err(format!("trip {}: {e}", trip.id)),
            };
            let mut previous = i32::MIN;
            let mut ok = true;
            for s in &st {
                if previous > s.arrival || s.arrival > s.departure {
                    ok = false;
                    break;
                }
                previous = s.departure;
            }
            if !ok {
                *skipped.entry("negative-time travel").or_default() += 1;
                continue;
            }
            if st.is_empty() {
                *skipped.entry("no stops").or_default() += 1;
                continue;
            }
            let raw = feed.trip_stop_times(t);
            let key: Key = (
                trip.route_id.clone(),
                raw.iter().map(|s| s.stop).collect(),
                raw.iter().map(|s| s.pickup).collect(),
                raw.iter().map(|s| s.dropoff).collect(),
            );
            let p = match pattern_of_key.get(&key) {
                Some(&p) => p as usize,
                None => {
                    if st.iter().any(|s| s.stop == u32::MAX) {
                        return Err(format!("trip {}: a stop time at a stop not in stops.txt", trip.id));
                    }
                    let route_id = trip.route_id.clone().unwrap_or_default();
                    let route = match route_index.get(&route_id) {
                        Some(&r) => r,
                        None => {
                            let r = feed.routes.get(&route_id).ok_or_else(|| format!("trip {}: unknown route {route_id}", trip.id))?;
                            let agency = r.agency_id.as_ref().and_then(|a| feed.agencies.get(a));
                            let Some(agency_name) = agency else {
                                return Err(format!("route {route_id}: no agency"));
                            };
                            routes.push(RouteInfo {
                                route_id: r.id.clone(),
                                short_name: r.short_name.clone(),
                                long_name: r.long_name.clone(),
                                route_type: r.route_type,
                                color: r.color.clone(),
                                agency_name: agency_name.clone(),
                            });
                            route_index.insert(route_id, routes.len() as u32 - 1);
                            routes.len() as u32 - 1
                        }
                    };
                    // PickDropType.forGtfsCode: codes above 3 become 0 (scheduled); NONE is 1
                    let allowed = |c: i32| -> Result<bool, String> {
                        if c < 0 {
                            return Err(format!("trip {}: pick-up or drop-off type {c}", trip.id));
                        }
                        Ok(c != 1)
                    };
                    patterns.push(Pattern {
                        route,
                        stops: st.iter().map(|s| s.stop).collect(),
                        pickup: st.iter().map(|s| allowed(s.pickup)).collect::<Result<_, _>>()?,
                        dropoff: st.iter().map(|s| allowed(s.dropoff)).collect::<Result<_, _>>()?,
                        departures: Vec::new(),
                        arrivals: Vec::new(),
                        services: Vec::new(),
                    });
                    pattern_of_key.insert(key, patterns.len() as u32 - 1);
                    patterns.len() - 1
                }
            };
            let service = trip
                .service_id
                .as_deref()
                .and_then(|s| service_code.get(s))
                .ok_or_else(|| format!("trip {}: unknown service {:?}", trip.id, trip.service_id))?;
            let pattern = &mut patterns[p];
            pattern.departures.extend(st.iter().map(|s| s.departure));
            pattern.arrivals.extend(st.iter().map(|s| s.arrival));
            pattern.services.push(*service);
        }
        for p in &mut patterns {
            sort_trips(p);
        }
        for r in &routes {
            transit_mode(r.route_type)?;
        }
        Ok(Timetable {
            stop_ids: feed.stops.iter().map(|s| s.id.clone()).collect(),
            stop_names: feed.stops.iter().map(|s| s.name.clone()).collect(),
            stop_lats: feed.stops.iter().map(|s| s.lat).collect(),
            stop_lons: feed.stops.iter().map(|s| s.lon).collect(),
            routes,
            patterns,
            services: feed.services.clone(),
            skipped,
        })
    }

    pub fn n_stops(&self) -> usize {
        self.stop_ids.len()
    }

    /// `TransitLayer.getActiveServicesForDate`: per service code, whether it runs on `date` (yyyymmdd).
    pub fn active_services(&self, date: i32) -> Vec<bool> {
        self.services.iter().map(|s| service_active(s, date)).collect()
    }

    /// `TransitLayer.patternsForStop` (`rebuildPatternsForStop`): the patterns at each stop, in pattern order.
    pub fn patterns_for_stop(&self) -> (Vec<usize>, Vec<u32>) {
        let mut per_stop: Vec<Vec<u32>> = vec![Vec::new(); self.n_stops()];
        for (p, pattern) in self.patterns.iter().enumerate() {
            for &s in &pattern.stops {
                let list = &mut per_stop[s as usize];
                if !list.contains(&(p as u32)) {
                    list.push(p as u32);
                }
            }
        }
        csr(per_stop)
    }

    /// The running trips of each pattern on `date` (R5's `FilteredPatterns` for every transit mode): None for a
    /// pattern not running, else its trips (indices, in the pattern's order) and R5's `noScheduledOvertaking`.
    fn filtered(&self, date: i32) -> Vec<Option<(Vec<usize>, bool)>> {
        let active = self.active_services(date);
        self.patterns
            .iter()
            .map(|p| {
                let trips: Vec<usize> = (0..p.n_trips()).filter(|&t| active[p.services[t] as usize]).collect();
                if trips.is_empty() {
                    return None;
                }
                let overtakes = trips.windows(2).any(|w| {
                    let (a, b) = (p.trip(w[0]).0, p.trip(w[1]).0);
                    a.iter().zip(b).any(|(x, y)| x > y)
                });
                Some((trips, !overtakes))
            })
            .collect()
    }

    /// The timetable arrays of `date` (yyyymmdd) as `r5_export.export_arrays` writes them, without the transfers.
    /// `span`: also the previous day's trips running past midnight (-24 h) and the next day's starting before
    /// `next_day_s` (+24 h), merged into each pattern by first departure (stable).
    pub fn day(&self, date: i32, span: bool, next_day_s: i32) -> DayArrays {
        let own = self.filtered(date);
        let others = if span {
            vec![(self.filtered(add_days(date, -1)), -DAY_S), (self.filtered(add_days(date, 1)), DAY_S)]
        } else {
            Vec::new()
        };
        let n = self.patterns.len();
        let mut out = DayArrays {
            running: vec![false; n],
            no_overtaking: vec![false; n],
            n_trips: vec![0; n],
            time_offsets: vec![0; n],
            departures: Vec::new(),
            arrivals: Vec::new(),
        };
        let mut total = 0i64;
        for (p, pattern) in self.patterns.iter().enumerate() {
            out.time_offsets[p] = total;
            let mut trips: Vec<(Vec<i32>, Vec<i32>)> = Vec::new();
            let mut own_no_overtaking = false;
            if let Some((ts, no)) = &own[p] {
                own_no_overtaking = *no;
                trips.extend(ts.iter().map(|&t| {
                    let (d, a) = pattern.trip(t);
                    (d.to_vec(), a.to_vec())
                }));
            }
            let n_own = trips.len();
            for (filtered, shift) in &others {
                let Some((ts, _)) = &filtered[p] else { continue };
                for &t in ts {
                    let (d, a) = pattern.trip(t);
                    let keep = if *shift < 0 {
                        a.iter().max().is_some_and(|&m| m >= DAY_S)
                    } else {
                        d.iter().min().is_some_and(|&m| m < next_day_s)
                    };
                    if keep {
                        trips.push((d.iter().map(|x| x + shift).collect(), a.iter().map(|x| x + shift).collect()));
                    }
                }
            }
            if trips.is_empty() {
                continue;
            }
            out.running[p] = true;
            if trips.len() > n_own {
                // stable: same-time trips keep their order (own first, then the previous day's, then the next's)
                trips.sort_by_key(|(d, _)| d.first().copied().unwrap_or(0));
                out.no_overtaking[p] =
                    !trips.windows(2).any(|w| w[0].0.iter().zip(&w[1].0).any(|(x, y)| y < x));
            } else {
                out.no_overtaking[p] = own_no_overtaking;
            }
            out.n_trips[p] = trips.len() as i64;
            for (d, a) in trips {
                out.departures.extend(d);
                out.arrivals.extend(a);
            }
            total += out.n_trips[p] * pattern.stops.len() as i64;
        }
        out
    }
}

/// The per-pattern arrays of one day (pattern stops and pick-up/drop-off types are the timetable's).
pub struct DayArrays {
    pub running: Vec<bool>,
    pub no_overtaking: Vec<bool>,
    pub n_trips: Vec<i64>,
    pub time_offsets: Vec<i64>,
    pub departures: Vec<i32>,
    pub arrivals: Vec<i32>,
}

/// Stable sort of a pattern's trips by first departure (`TripSchedule.compareTo`).
fn sort_trips(p: &mut Pattern) {
    let n = p.stops.len();
    let mut order: Vec<usize> = (0..p.n_trips()).collect();
    order.sort_by_key(|&t| p.departures[t * n]);
    let (d, a) = (p.departures.clone(), p.arrivals.clone());
    for (i, &t) in order.iter().enumerate() {
        p.departures[i * n..(i + 1) * n].copy_from_slice(&d[t * n..(t + 1) * n]);
        p.arrivals[i * n..(i + 1) * n].copy_from_slice(&a[t * n..(t + 1) * n]);
    }
    p.services = order.iter().map(|&t| p.services[t]).collect();
}

/// gtfs-lib's `Service.activeOn`.
fn service_active(s: &super::gtfs::Service, date: i32) -> bool {
    if let Some(&e) = s.dates.get(&date) {
        return e == 1;
    }
    let Some(c) = s.calendar else { return false };
    if !(c.end_date >= date && c.start_date <= date) {
        return false;
    }
    c.days[weekday(date)] == 1
}

/// Monday = 0 .. Sunday = 6, of a yyyymmdd date.
pub fn weekday(date: i32) -> usize {
    (days_from_epoch(date) + 3).rem_euclid(7) as usize // 1970-01-01 was a Thursday
}

pub fn csr<T: Copy>(lists: Vec<Vec<T>>) -> (Vec<usize>, Vec<T>) {
    let mut offsets = Vec::with_capacity(lists.len() + 1);
    offsets.push(0);
    let mut data = Vec::new();
    for l in lists {
        data.extend(l);
        offsets.push(data.len());
    }
    (offsets, data)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn dates() {
        assert_eq!(weekday(20261208), 1); // a Tuesday
        assert_eq!(weekday(19700101), 3);
        assert_eq!(add_days(20261231, 1), 20270101);
        assert_eq!(add_days(20240301, -1), 20240229);
        assert_eq!(add_days(20261208, -1), 20261207);
    }

    /// A feed with what R5's rules decide: ids out of order, a duplicate stop row and stop time, a stop without
    /// times between two timed ones, equal first departures, an exception date, a trip running past midnight.
    fn feed() -> Feed {
        use std::io::Write;
        let tables: [(&str, &str); 7] = [
            ("agency.txt", "agency_id,agency_name\nA,Agency\n"),
            ("routes.txt", "route_id,agency_id,route_short_name,route_long_name,route_type,route_color\nR,A,1,,3,FF0000\nS,A,,Long,1,\n"),
            // C first in the file, B twice (the later row wins: name B2)
            ("stops.txt", "stop_id,stop_name,stop_lat,stop_lon\nC,C,48.02,2.0\nA,A,48.0,2.0\nB,B1,48.01,2.0\nB,B2,48.01,2.0\nD,\"D, quoted\",48.03,2.0\n"),
            ("calendar.txt", "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\nWK,1,1,1,1,1,0,0,20260101,20261231\n"),
            ("calendar_dates.txt", "service_id,date,exception_type\nWK,20261209,2\nX,20261209,1\n"),
            // t2 and t1 on route R through A, B, C; t0 on route S; t3 like t1 with the same first departure;
            // t4 travels back in time (skipped); t5 runs past midnight
            ("trips.txt", "route_id,service_id,trip_id\nR,WK,t2\nR,WK,t1\nS,WK,t0\nR,WK,t3\nR,WK,t4\nR,WK,t5\nR,X,t6\n"),
            ("stop_times.txt", concat!(
                "trip_id,arrival_time,departure_time,stop_id,stop_sequence,pickup_type,drop_off_type\n",
                "t1,08:10:00,08:10:00,A,1,0,1\nt1,,,B,2,0,0\nt1,08:30:00,08:30:00,C,3,1,0\n",
                "t2,08:00:00,08:00:00,A,1,0,1\nt2,08:05:00,08:05:00,B,2,0,0\nt2,08:20:00,08:20:00,C,3,1,0\n",
                "t2,08:06:00,08:06:00,B,2,0,0\n",
                "t0,07:00:00,07:00:00,D,0,0,0\nt0,07:10:00,07:10:00,C,1,0,0\n",
                "t3,08:10:00,08:10:00,A,1,0,1\nt3,08:15:00,08:15:00,B,2,0,0\nt3,08:30:00,08:30:00,C,3,1,0\n",
                "t4,09:00:00,09:00:00,A,1,0,1\nt4,08:50:00,08:50:00,B,2,0,0\nt4,09:20:00,09:20:00,C,3,1,0\n",
                "t5,23:50:00,23:50:00,A,1,0,1\nt5,24:05:00,24:05:00,B,2,0,0\nt5,24:20:00,24:20:00,C,3,1,0\n",
                "t6,06:00:00,06:00:00,A,1,0,1\nt6,06:05:00,06:05:00,B,2,0,0\nt6,06:20:00,06:20:00,C,3,1,0\n",
            )),
        ];
        // one file per call: the tests run in parallel
        static N: std::sync::atomic::AtomicUsize = std::sync::atomic::AtomicUsize::new(0);
        let k = N.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
        let path = std::env::temp_dir().join(format!("idf_raptor_feed_{}_{k}.zip", std::process::id()));
        let mut zip = zip::ZipWriter::new(std::fs::File::create(&path).unwrap());
        for (name, body) in tables {
            zip.start_file(name, zip::write::SimpleFileOptions::default()).unwrap();
            zip.write_all(body.as_bytes()).unwrap();
        }
        zip.finish().unwrap();
        let feed = Feed::read(&path).unwrap();
        std::fs::remove_file(&path).ok();
        feed
    }

    #[test]
    fn loads_as_r5() {
        let f = feed();
        let ids: Vec<&str> = f.stops.iter().map(|s| s.id.as_str()).collect();
        assert_eq!(ids, ["A", "B", "C", "D"]);
        assert_eq!(f.stops[1].name.as_deref(), Some("B2"));
        assert_eq!(f.stops[3].name.as_deref(), Some("D, quoted"));
        let t = Timetable::from_feed(&f).unwrap();
        assert_eq!(t.skipped.get("negative-time travel"), Some(&1));
        // patterns as their first trip comes in trip_id order: t0 (route S), then t1 (route R)
        assert_eq!(t.patterns.len(), 2);
        assert_eq!(t.patterns[0].stops, [3, 2]);
        assert_eq!(t.patterns[1].stops, [0, 1, 2]);
        assert_eq!((t.patterns[0].route, t.patterns[1].route), (0, 1));
        assert_eq!(t.routes[0].route_id, "S");
        assert_eq!(t.patterns[1].pickup, [true, true, false]);
        assert_eq!(t.patterns[1].dropoff, [false, true, true]);
        // by first departure: t2 (08:00, its later B row: 08:06), t1 and t3 (08:10, trip_id order), t6, t5
        let p = &t.patterns[1];
        let firsts: Vec<i32> = (0..p.n_trips()).map(|k| p.trip(k).0[0]).collect();
        assert_eq!(firsts, [6 * 3600, 8 * 3600, 8 * 3600 + 600, 8 * 3600 + 600, 23 * 3600 + 3000]);
        assert_eq!(p.trip(1).0[1], 8 * 3600 + 360);
        // t1's B, halfway by distance between 08:10 and 08:30 (the second meridian degree-hundredth is a little
        // longer than the first): 08:19:59.99..., truncated
        assert_eq!(p.trip(2).0[1], 8 * 3600 + 1199);
        assert_eq!(p.trip(2).0[0], p.trip(3).0[0]);
        assert_eq!(p.trip(3).0[1], 8 * 3600 + 900); // t3 after t1
    }

    #[test]
    fn days_as_r5() {
        let t = Timetable::from_feed(&feed()).unwrap();
        // Tuesday 2026-12-08: WK runs; X doesn't
        let d = t.day(20261208, false, 8 * 3600);
        assert_eq!(d.running, [true, true]);
        assert_eq!(d.n_trips, [1, 4]);
        // Wednesday 2026-12-09: WK removed, X added (t6 only)
        let d = t.day(20261209, false, 8 * 3600);
        assert_eq!(d.n_trips, [0, 1]);
        assert_eq!(d.running, [false, true]);
        // span on 12-09: t0 of Thursday 12-10 starts before 08:00 (+24 h); t5 of 12-08 runs past midnight (-24 h)
        // and comes before t6
        let d = t.day(20261209, true, 8 * 3600);
        assert_eq!(d.n_trips, [1, 2]);
        assert_eq!(d.time_offsets, [0, 2]);
        assert_eq!(d.departures, [7 * 3600 + DAY_S, 7 * 3600 + 600 + DAY_S, -600, 300, 1200, 6 * 3600, 6 * 3600 + 300, 6 * 3600 + 1200]);
    }

    #[test]
    fn modes() {
        assert_eq!(transit_mode(3).unwrap(), "BUS");
        assert_eq!(transit_mode(700).unwrap(), "BUS");
        assert!(transit_mode(1500).is_err());
        assert!(transit_mode(9).is_err());
    }
}
