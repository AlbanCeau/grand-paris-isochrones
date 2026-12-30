//! A GTFS feed read as R5's gtfs-lib reads it (com.conveyal.gtfs in R5 v7.5): the tables R5's network uses, with
//! gtfs-lib's field rules and its MapDB tables' order.
//!
//! - An empty field is missing; a missing column too (javacsv returns "" for an unknown header).
//! - Integers: missing gives the column's default (0, as `getIntField`), unparsable gives `INT_MISSING`. Times
//!   (H:MM:SS, hours up to 72) likewise. Out-of-range values are kept (gtfs-lib only records an error).
//! - A later row with the same key replaces the earlier one (`insertCheckingDuplicateKey`: `Map.put`), except in
//!   calendar.txt and calendar_dates.txt, where the first row of a service (or of a service and date) is kept.
//! - Tables are MapDB tree maps: stops, trips and services come out sorted by id, compared as Java strings (UTF-16
//!   code units); stop times by trip, then stop_sequence.
//! - Fields are trimmed of surrounding whitespace (javacsv's TrimWhitespace, on by default).

use std::cmp::Ordering;
use std::collections::HashMap;
use std::io::Read;

/// gtfs-lib's `Entity.INT_MISSING`.
pub const INT_MISSING: i32 = i32::MIN;

#[derive(Debug, Clone)]
pub struct Stop {
    pub id: String,
    pub name: Option<String>,
    pub lat: f64,
    pub lon: f64,
    pub location_type: i32,
    pub parent_station: Option<String>,
    pub wheelchair_boarding: Option<String>,
}

#[derive(Debug, Clone)]
pub struct Route {
    pub id: String,
    pub agency_id: Option<String>,
    pub short_name: Option<String>,
    pub long_name: Option<String>,
    pub route_type: i32,
    pub color: Option<String>,
}

#[derive(Debug, Clone)]
pub struct Trip {
    pub id: String,
    pub route_id: Option<String>,
    pub service_id: Option<String>,
}

/// calendar.txt: monday..sunday flags, start and end dates as yyyymmdd integers.
#[derive(Debug, Clone, Copy)]
pub struct Calendar {
    pub days: [i32; 7],
    pub start_date: i32,
    pub end_date: i32,
}

/// A service: its calendar and its calendar_dates exceptions (date as yyyymmdd, `INT_MISSING` if unparsable,
/// -> exception_type).
#[derive(Debug, Clone)]
pub struct Service {
    pub id: String,
    pub calendar: Option<Calendar>,
    pub dates: HashMap<i32, i32>,
}

/// One stop time. `stop` indexes `Feed::stops`, `u32::MAX` for an id not in stops.txt.
#[derive(Debug, Clone, Copy)]
pub struct StopTime {
    pub arrival: i32,
    pub departure: i32,
    pub stop: u32,
    pub sequence: i32,
    pub pickup: i32,
    pub dropoff: i32,
}

pub struct Feed {
    /// Sorted by id (R5's stop index).
    pub stops: Vec<Stop>,
    pub routes: HashMap<String, Route>,
    /// agency_id -> agency_name.
    pub agencies: HashMap<String, Option<String>>,
    /// Sorted by id.
    pub trips: Vec<Trip>,
    /// Sorted by id (R5's service codes).
    pub services: Vec<Service>,
    /// Per trip, its stop times by stop_sequence: `stop_times[trip_offsets[t]..trip_offsets[t + 1]]`.
    pub trip_offsets: Vec<usize>,
    pub stop_times: Vec<StopTime>,
    /// Rows of frequencies.txt naming a loaded trip (R5 would make frequency-based trips of them).
    pub n_frequencies: usize,
}

/// Java's `String.compareTo`: UTF-16 code units. Byte order is the same for ASCII.
pub fn java_cmp(a: &str, b: &str) -> Ordering {
    if a.is_ascii() && b.is_ascii() {
        a.as_bytes().cmp(b.as_bytes())
    } else {
        a.encode_utf16().cmp(b.encode_utf16())
    }
}

/// One table's rows, with gtfs-lib's field accessors.
struct Table<R: Read> {
    columns: HashMap<String, usize>,
    reader: csv::Reader<R>,
    record: csv::ByteRecord,
}

impl<R: Read> Table<R> {
    fn next(&mut self) -> Result<bool, String> {
        self.reader.read_byte_record(&mut self.record).map_err(|e| e.to_string())
    }

    fn raw(&self, column: &str) -> Option<&[u8]> {
        let i = *self.columns.get(column)?;
        let f = self.record.get(i)?;
        (!f.is_empty()).then_some(f)
    }

    /// `getStringField`: None when missing or empty.
    fn string(&self, column: &str) -> Option<String> {
        self.raw(column).map(|f| String::from_utf8_lossy(f).into_owned())
    }

    /// `getIntField`: `default` when missing, `INT_MISSING` when unparsable.
    fn int(&self, column: &str, default: i32) -> i32 {
        match self.raw(column) {
            None => default,
            Some(f) => java_parse_int(f).unwrap_or(INT_MISSING),
        }
    }

    /// `getDoubleField`: NaN when missing or unparsable.
    fn double(&self, column: &str) -> f64 {
        self.raw(column)
            .and_then(|f| std::str::from_utf8(f).ok())
            .and_then(|s| s.trim().parse::<f64>().ok())
            .unwrap_or(f64::NAN)
    }

    /// `getTimeField`: seconds since midnight, `INT_MISSING` when missing or unparsable.
    fn time(&self, column: &str) -> i32 {
        let Some(f) = self.raw(column) else { return INT_MISSING };
        // String.split(":") drops trailing empty strings
        let mut parts: Vec<&[u8]> = f.split(|&c| c == b':').collect();
        while parts.len() > 1 && parts.last().is_some_and(|p| p.is_empty()) {
            parts.pop();
        }
        if parts.len() != 3 {
            return INT_MISSING;
        }
        match (java_parse_int(parts[0]), java_parse_int(parts[1]), java_parse_int(parts[2])) {
            (Some(h), Some(m), Some(s)) => h.wrapping_mul(3600).wrapping_add(m.wrapping_mul(60)).wrapping_add(s),
            _ => INT_MISSING,
        }
    }

    /// `getDateField` (yyyymmdd): the date as an integer, `INT_MISSING` when unparsable or missing.
    fn date(&self, column: &str) -> i32 {
        let Some(f) = self.raw(column) else { return INT_MISSING };
        if f.len() != 8 || !f.iter().all(u8::is_ascii_digit) {
            return INT_MISSING;
        }
        let v: i32 = std::str::from_utf8(f).unwrap().parse().unwrap();
        let (y, m, d) = (v / 10000, v / 100 % 100, v % 100);
        if !(1..=12).contains(&m) || d < 1 || d > days_in_month(y, m) {
            return INT_MISSING;
        }
        v
    }
}

/// `Integer.parseInt`: an optional sign, ASCII digits, within i32.
fn java_parse_int(f: &[u8]) -> Option<i32> {
    let (neg, digits) = match f.first()? {
        b'-' => (true, &f[1..]),
        b'+' => (false, &f[1..]),
        _ => (false, f),
    };
    if digits.is_empty() || !digits.iter().all(u8::is_ascii_digit) {
        return None;
    }
    let mut v: i64 = 0;
    for &c in digits {
        v = v * 10 + i64::from(c - b'0');
        if v > i64::from(i32::MAX) + 1 {
            return None;
        }
    }
    let v = if neg { -v } else { v };
    i32::try_from(v).ok()
}

pub fn days_in_month(y: i32, m: i32) -> i32 {
    match m {
        1 | 3 | 5 | 7 | 8 | 10 | 12 => 31,
        4 | 6 | 9 | 11 => 30,
        _ if (y % 4 == 0 && y % 100 != 0) || y % 400 == 0 => 29,
        _ => 28,
    }
}

/// The zip's entry for `name` (also in a subfolder, as gtfs-lib accepts), or None.
fn open_table(zip: &mut zip::ZipArchive<std::fs::File>, name: &str) -> Result<Option<Table<std::io::Cursor<Vec<u8>>>>, String> {
    let file = format!("{name}.txt");
    let index = match zip.index_for_name(&file) {
        Some(i) => Some(i),
        None => (0..zip.len()).rev().find(|&i| zip.name_for_index(i).is_some_and(|n| n.is_ok_and(|n| n.ends_with(&file)))),
    };
    let Some(index) = index else { return Ok(None) };
    let mut entry = zip.by_index(index).map_err(|e| format!("{file}: {e}"))?;
    // read whole: the zip entry borrows the archive; stop_times.txt (~1 GB) is read by `read_stop_times` instead
    let mut bytes = Vec::with_capacity(entry.size() as usize);
    entry.read_to_end(&mut bytes).map_err(|e| format!("{file}: {e}"))?;
    table_from(std::io::Cursor::new(bytes)).map(Some)
}

fn table_from<R: Read>(input: R) -> Result<Table<R>, String> {
    let mut reader = csv::ReaderBuilder::new()
        .has_headers(true)
        .flexible(true)
        .trim(csv::Trim::All)
        .from_reader(input);
    let headers = reader.byte_headers().map_err(|e| e.to_string())?.clone();
    let mut columns = HashMap::new();
    for (i, h) in headers.iter().enumerate() {
        columns.entry(String::from_utf8_lossy(h).trim().to_string()).or_insert(i);
    }
    Ok(Table { columns, reader, record: csv::ByteRecord::new() })
}

impl Feed {
    /// Read the feed at `path` (a GTFS zip).
    pub fn read(path: &std::path::Path) -> Result<Feed, String> {
        let file = std::fs::File::open(path).map_err(|e| format!("{}: {e}", path.display()))?;
        let mut zip = zip::ZipArchive::new(file).map_err(|e| format!("{}: {e}", path.display()))?;

        let mut agencies = HashMap::new();
        if let Some(mut t) = open_table(&mut zip, "agency")? {
            while t.next()? {
                if let Some(id) = t.string("agency_id") {
                    agencies.insert(id, t.string("agency_name"));
                }
            }
        }

        // calendar.txt, then calendar_dates.txt, joined into services (first row of a key kept)
        let mut services: HashMap<String, Service> = HashMap::new();
        if let Some(mut t) = open_table(&mut zip, "calendar")? {
            while t.next()? {
                let Some(id) = t.string("service_id") else { continue };
                let s = services.entry(id.clone()).or_insert_with(|| Service { id, calendar: None, dates: HashMap::new() });
                if s.calendar.is_none() {
                    let days = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"].map(|d| t.int(d, 0));
                    s.calendar = Some(Calendar { days, start_date: t.int("start_date", 0), end_date: t.int("end_date", 0) });
                }
            }
        }
        if let Some(mut t) = open_table(&mut zip, "calendar_dates")? {
            while t.next()? {
                let Some(id) = t.string("service_id") else { continue };
                let date = t.date("date");
                let exception = t.int("exception_type", 0);
                let s = services.entry(id.clone()).or_insert_with(|| Service { id, calendar: None, dates: HashMap::new() });
                s.dates.entry(date).or_insert(exception);
            }
        }
        let mut services: Vec<Service> = services.into_values().collect();
        services.sort_by(|a, b| java_cmp(&a.id, &b.id));

        let mut routes = HashMap::new();
        if let Some(mut t) = open_table(&mut zip, "routes")? {
            let single_agency = (agencies.len() == 1).then(|| agencies.keys().next().unwrap().clone());
            while t.next()? {
                let Some(id) = t.string("route_id") else { continue };
                let agency_id = match t.string("agency_id") {
                    Some(a) if agencies.contains_key(&a) => Some(a),
                    _ => single_agency.clone(),
                };
                routes.insert(id.clone(), Route {
                    id,
                    agency_id,
                    short_name: t.string("route_short_name"),
                    long_name: t.string("route_long_name"),
                    route_type: t.int("route_type", 0),
                    color: t.string("route_color"),
                });
            }
        }

        let mut stops: HashMap<String, Stop> = HashMap::new();
        if let Some(mut t) = open_table(&mut zip, "stops")? {
            while t.next()? {
                let Some(id) = t.string("stop_id") else { continue };
                stops.insert(id.clone(), Stop {
                    id,
                    name: t.string("stop_name"),
                    lat: t.double("stop_lat"),
                    lon: t.double("stop_lon"),
                    location_type: t.int("location_type", 0),
                    parent_station: t.string("parent_station"),
                    wheelchair_boarding: t.string("wheelchair_boarding"),
                });
            }
        }
        let mut stops: Vec<Stop> = stops.into_values().collect();
        stops.sort_by(|a, b| java_cmp(&a.id, &b.id));
        let stop_index: HashMap<&str, u32> = stops.iter().enumerate().map(|(i, s)| (s.id.as_str(), i as u32)).collect();

        let mut trips: HashMap<String, Trip> = HashMap::new();
        if let Some(mut t) = open_table(&mut zip, "trips")? {
            while t.next()? {
                let Some(id) = t.string("trip_id") else { continue };
                trips.insert(id.clone(), Trip { id, route_id: t.string("route_id"), service_id: t.string("service_id") });
            }
        }
        let mut trips: Vec<Trip> = trips.into_values().collect();
        trips.sort_by(|a, b| java_cmp(&a.id, &b.id));
        let trip_index: HashMap<&str, u32> = trips.iter().enumerate().map(|(i, t)| (t.id.as_str(), i as u32)).collect();

        let mut n_frequencies = 0;
        if let Some(mut t) = open_table(&mut zip, "frequencies")? {
            while t.next()? {
                if t.raw("trip_id").is_some_and(|id| trip_index.contains_key(String::from_utf8_lossy(id).as_ref())) {
                    n_frequencies += 1;
                }
            }
        }

        let (trip_offsets, stop_times) = read_stop_times(&mut zip, &trip_index, &stop_index, trips.len())?;
        drop(stop_index);
        drop(trip_index);
        Ok(Feed { stops, routes, agencies, trips, services, trip_offsets, stop_times, n_frequencies })
    }

    /// The stop ids of the feed at `path` in R5's stop order (sorted as Java strings, later duplicates kept once),
    /// reading stops.txt only: R5's stop index without loading the feed.
    pub fn read_stop_ids(path: &std::path::Path) -> Result<Vec<String>, String> {
        let file = std::fs::File::open(path).map_err(|e| format!("{}: {e}", path.display()))?;
        let mut zip = zip::ZipArchive::new(file).map_err(|e| format!("{}: {e}", path.display()))?;
        let mut ids = std::collections::HashSet::new();
        if let Some(mut t) = open_table(&mut zip, "stops")? {
            while t.next()? {
                if let Some(id) = t.string("stop_id") {
                    ids.insert(id);
                }
            }
        }
        let mut ids: Vec<String> = ids.into_iter().collect();
        ids.sort_by(|a, b| java_cmp(a, b));
        Ok(ids)
    }

    pub fn trip_stop_times(&self, trip: usize) -> &[StopTime] {
        &self.stop_times[self.trip_offsets[trip]..self.trip_offsets[trip + 1]]
    }
}

/// stop_times.txt streamed from the zip, grouped by trip (in `trips` order) and sorted by stop_sequence; of two rows
/// with the same trip and sequence, the later one (MapDB `put`). Rows of unknown trips are dropped: nothing reads them.
fn read_stop_times(
    zip: &mut zip::ZipArchive<std::fs::File>,
    trip_index: &HashMap<&str, u32>,
    stop_index: &HashMap<&str, u32>,
    n_trips: usize,
) -> Result<(Vec<usize>, Vec<StopTime>), String> {
    let Some(index) = zip.index_for_name("stop_times.txt").or_else(|| {
        (0..zip.len()).rev().find(|&i| zip.name_for_index(i).is_some_and(|n| n.is_ok_and(|n| n.ends_with("stop_times.txt"))))
    }) else {
        return Ok((vec![0; n_trips + 1], Vec::new()));
    };
    let entry = zip.by_index(index).map_err(|e| format!("stop_times.txt: {e}"))?;
    let mut t = table_from(std::io::BufReader::with_capacity(1 << 20, entry))?;
    let mut keys: Vec<(u32, i32, u32)> = Vec::new(); // (trip, sequence, row)
    let mut rows: Vec<StopTime> = Vec::new();
    while t.next()? {
        let Some(trip) = t.raw("trip_id").and_then(|id| trip_index.get(String::from_utf8_lossy(id).as_ref()).copied()) else {
            continue;
        };
        let stop = t.raw("stop_id").and_then(|id| stop_index.get(String::from_utf8_lossy(id).as_ref()).copied()).unwrap_or(u32::MAX);
        let st = StopTime {
            arrival: t.time("arrival_time"),
            departure: t.time("departure_time"),
            stop,
            sequence: t.int("stop_sequence", 0),
            pickup: t.int("pickup_type", 0),
            dropoff: t.int("drop_off_type", 0),
        };
        keys.push((trip, st.sequence, rows.len() as u32));
        rows.push(st);
    }
    drop(t);
    keys.sort_unstable();
    // of equal (trip, sequence), the last row in the file: the last of the sorted run
    let mut out = Vec::with_capacity(keys.len());
    let mut offsets = vec![0usize; n_trips + 1];
    for (i, &(trip, seq, row)) in keys.iter().enumerate() {
        if keys.get(i + 1).is_some_and(|&(t2, s2, _)| t2 == trip && s2 == seq) {
            continue;
        }
        out.push(rows[row as usize]);
        offsets[trip as usize + 1] += 1;
    }
    for t in 0..n_trips {
        offsets[t + 1] += offsets[t];
    }
    Ok((offsets, out))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn java_ints() {
        assert_eq!(java_parse_int(b"12"), Some(12));
        assert_eq!(java_parse_int(b"+7"), Some(7));
        assert_eq!(java_parse_int(b"-2147483648"), Some(i32::MIN));
        assert_eq!(java_parse_int(b"2147483648"), None);
        assert_eq!(java_parse_int(b"1.0"), None);
        assert_eq!(java_parse_int(b""), None);
        assert_eq!(java_parse_int(b"-"), None);
    }

    #[test]
    fn java_string_order() {
        assert_eq!(java_cmp("IDFM:1", "IDFM:10"), Ordering::Less);
        assert_eq!(java_cmp("B", "a"), Ordering::Less);
        // U+FFFD (one UTF-16 unit, 0xFFFD) sorts after U+1F600 (surrogates 0xD83D...) in Java
        assert_eq!(java_cmp("\u{FFFD}", "\u{1F600}"), Ordering::Greater);
    }
}
