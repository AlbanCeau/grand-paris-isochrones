//! The street layer of an OSM extract: R5's `StreetLayer.loadFromOsm` (R5 v7.5, osm-lib's reader), up to the base
//! layer that `r5_network.export_base_streets` exported, without park-and-ride (ticket #45: car access only, left
//! out; R5 as the reference reads the extract with its `park_ride` tags removed).
//!
//! Ways in id order (osm-lib's MapDB), each routable one cut at intersections (nodes referenced more than once by
//! ways that aren't buildings), at its last node and at impassable nodes; a vertex per OSM node as edges first reach
//! it (`(int) (deg * 1e7)` of osm-lib's fixed degrees over 1e7), except that an impassable node gets a new vertex at
//! each use. An edge pair per segment, its length R5's haversine over the nodes, truncated to millimetres, its
//! geometry the intermediate nodes' fixed degrees, its flags from the way's tags: permissions
//! (`USTraversalPermissionLabeler`), cycling stress (`LevelOfTrafficStressLabeler.label`), edge types
//! (`TypeOfEdgeLabeler`). Then stress at intersections (`applyIntersectionCosts`) and the islands pruned
//! (`TarjanIslandPruner`, under 40 vertices: cars, then walking, then cycling). Turn restrictions, speeds and street
//! classes are not built: the bundle holds none of them.
//!
//! The extract must be sorted (nodes, then ways, each by increasing id: osmium's order), as the build reads it in
//! two streaming passes: nodes and intersections, then ways.

use super::pbf::{self, Visit};
use crate::build::link::distance;
use std::sync::atomic::{AtomicUsize, Ordering};

// R5's EdgeStore.EdgeFlag bits.
pub const BIKE_PATH: i32 = 1 << 1;
pub const SIDEWALK: i32 = 1 << 2;
pub const CROSSING: i32 = 1 << 3;
pub const ROUNDABOUT: i32 = 1 << 4;
pub const STAIRS: i32 = 1 << 6;
pub const PLATFORM: i32 = 1 << 7;
pub const NO_THRU_TRAFFIC: i32 = 1 << 9;
pub const NO_THRU_TRAFFIC_PEDESTRIAN: i32 = 1 << 10;
pub const NO_THRU_TRAFFIC_BIKE: i32 = 1 << 11;
pub const NO_THRU_TRAFFIC_CAR: i32 = 1 << 12;
pub const ALLOWS_PEDESTRIAN: i32 = 1 << 15;
pub const ALLOWS_BIKE: i32 = 1 << 16;
pub const ALLOWS_CAR: i32 = 1 << 17;
pub const ALLOWS_WHEELCHAIR: i32 = 1 << 18;
pub const LIMITED_WHEELCHAIR: i32 = 1 << 19;
pub const LINKABLE: i32 = 1 << 20;
pub const BIKE_LTS_EXPLICIT: i32 = 1 << 27;
pub const BIKE_LTS_1: i32 = 1 << 28;
pub const BIKE_LTS_2: i32 = 1 << 29;
pub const BIKE_LTS_3: i32 = 1 << 30;
pub const BIKE_LTS_4: i32 = 1 << 31;
const ALL_LTS: i32 = BIKE_LTS_1 | BIKE_LTS_2 | BIKE_LTS_3 | BIKE_LTS_4;
/// StreetLayer.ALL_PERMISSIONS: a way allowing none of these makes no edge.
const ALL_PERMISSIONS: i32 = ALLOWS_BIKE | ALLOWS_CAR | ALLOWS_PEDESTRIAN | NO_THRU_TRAFFIC | NO_THRU_TRAFFIC_BIKE
    | NO_THRU_TRAFFIC_PEDESTRIAN | NO_THRU_TRAFFIC_CAR;
/// StreetLayer.MIN_SUBGRAPH_SIZE.
pub const MIN_SUBGRAPH_SIZE: usize = 40;

// Per node, what the build needs of its tags (VertexStore's flags).
const IMPASSABLE: u8 = 1;
const TRAFFIC_SIGNAL: u8 = 2;

// --------------------------------------------------------------------------- //
// Tags, with Java's string semantics where R5 relies on them
// --------------------------------------------------------------------------- //

/// An OSM entity's tags as osm-lib keeps them: in file order, `getTag` the first value of a key.
pub struct Tags<'a>(pub Vec<(&'a str, &'a str)>);

impl<'a> Tags<'a> {
    pub fn get(&self, key: &str) -> Option<&'a str> {
        self.0.iter().find(|t| t.0 == key).map(|t| t.1)
    }
    fn has(&self, key: &str) -> bool {
        self.get(key).is_some()
    }
    fn is(&self, key: &str, value: &str) -> bool {
        self.get(key) == Some(value)
    }
}

/// Java's `String.trim`: characters up to U+0020 off both ends.
fn java_trim(s: &str) -> &str {
    s.trim_matches(|c: char| c <= ' ')
}

/// Java's `Character.toUpperCase`/`toLowerCase` of one character: the simple mapping, the character itself when the
/// full mapping isn't one character.
fn simple_upper(c: char) -> char {
    let mut u = c.to_uppercase();
    match (u.next(), u.next()) {
        (Some(x), None) => x,
        _ => c,
    }
}
fn simple_lower(c: char) -> char {
    let mut u = c.to_lowercase();
    match (u.next(), u.next()) {
        (Some(x), None) => x,
        _ => c,
    }
}

/// Java's `String.equalsIgnoreCase`.
fn java_eq_ignore_case(a: &str, b: &str) -> bool {
    if a.encode_utf16().count() != b.encode_utf16().count() {
        return false;
    }
    a.chars().zip(b.chars()).all(|(x, y)| {
        x == y || {
            let (ux, uy) = (simple_upper(x), simple_upper(y));
            ux == uy || simple_lower(ux) == simple_lower(uy)
        }
    })
}

/// Java's `Double.parseDouble` for the forms tags hold (decimal, an optional f/d suffix, Infinity, NaN).
fn java_parse_double(s: &str) -> Option<f64> {
    let t = java_trim(s);
    let (sign, body) = match t.as_bytes().first() {
        Some(b'-') => (-1.0, &t[1..]),
        Some(b'+') => (1.0, &t[1..]),
        _ => (1.0, t),
    };
    match body {
        "Infinity" => return Some(sign * f64::INFINITY),
        "NaN" => return Some(f64::NAN),
        _ => {}
    }
    let body = body.strip_suffix(['d', 'D', 'f', 'F']).unwrap_or(body);
    if body.is_empty() || !body.bytes().all(|b| b.is_ascii_digit() || matches!(b, b'.' | b'e' | b'E' | b'+' | b'-')) {
        return None;
    }
    body.parse::<f64>().ok().map(|x| sign * x)
}

// --------------------------------------------------------------------------- //
// StreetLayer.isWayRoutable
// --------------------------------------------------------------------------- //

fn actually_exists_in_reality(value: Option<&str>, t: &Tags) -> bool {
    !(matches!(value, Some("construction" | "abandoned" | "removed" | "proposed" | "propossed" | "unbuilt"))
        || t.has("construction")
        || t.has("proposed"))
}

pub fn is_way_routable(t: &Tags) -> bool {
    let highway = t.get("highway");
    let mut routable = false;
    if (highway.is_some() && !matches!(highway, Some("services" | "rest_area" | "raceway")))
        || t.is("public_transport", "platform")
        || (t.is("railway", "platform") && !t.is("usage", "tourism"))
    {
        routable = actually_exists_in_reality(highway, t);
    }
    if routable && t.has("cycleway") {
        routable = actually_exists_in_reality(t.get("cycleway"), t);
    }
    routable
}

// --------------------------------------------------------------------------- //
// TraversalPermissionLabeler (USTraversalPermissionLabeler's defaults)
// --------------------------------------------------------------------------- //

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum Label {
    Yes,
    No,
    NoThruTraffic,
    Unknown,
    Limited,
}

impl Label {
    fn from_tag(tag: &str) -> Label {
        // "Some access tags are like designated;yes": the part before the first ';'
        let first = if tag.contains(';') { tag.split(';').next().unwrap_or("") } else { tag };
        let lower = first.to_lowercase();
        let t = java_trim(&lower);
        match t {
            "yes" | "1" | "true" | "official" | "unknown" | "public" | "permissive" | "designated" | "lane"
            | "track" | "shared_lane" | "share_busway" | "crossing" => Label::Yes,
            "no" | "0" | "false" | "license" | "restricted" | "prohibited" | "emergency" | "use_sidepath"
            | "dismount" => Label::No,
            "destination" | "customers" | "delivery" | "forestry" | "agricultural" | "residents" | "resident"
            | "customer" | "private" => Label::NoThruTraffic,
            _ if t.starts_with("opposite") => Label::Unknown,
            "limited" => Label::Limited,
            _ => Label::Unknown,
        }
    }
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum OneWay {
    No,
    Yes,
    Reverse,
}

impl OneWay {
    fn from_tag(tag: &str) -> OneWay {
        let lower = tag.to_lowercase();
        match java_trim(&lower) {
            "yes" | "true" | "1" => OneWay::Yes,
            "-1" | "reverse" => OneWay::Reverse,
            _ => OneWay::No,
        }
    }
}

// The mode tree: ACCESS > (FOOT > WHEELCHAIR), (VEHICLE > BICYCLE, CAR).
const ACCESS: usize = 0;
const FOOT: usize = 1;
const VEHICLE: usize = 2;
const WHEELCHAIR: usize = 3;
const BICYCLE: usize = 4;
const CAR: usize = 5;

fn parent(n: usize) -> Option<usize> {
    match n {
        FOOT | VEHICLE => Some(ACCESS),
        BICYCLE | CAR => Some(VEHICLE),
        WHEELCHAIR => Some(FOOT),
        _ => None,
    }
}

fn children(n: usize) -> &'static [usize] {
    match n {
        ACCESS => &[FOOT, VEHICLE],
        VEHICLE => &[BICYCLE, CAR],
        FOOT => &[WHEELCHAIR],
        _ => &[],
    }
}

/// TraversalPermissionLabeler's `defaultPermissions` once its static block and USTraversalPermissionLabeler's have
/// run (the latter adds cycling to pedestrian streets and bridleways, walking to cycleways and bridleways).
fn default_permissions(key: &str) -> Option<&'static [(usize, Label)]> {
    use Label::{No, Yes};
    Some(match key {
        "highway=motorway" | "highway=motorway_link" => &[(ACCESS, Yes), (BICYCLE, No), (FOOT, No)],
        "highway=trunk" | "highway=trunk_link" | "highway=primary" | "highway=primary_link" | "highway=secondary"
        | "highway=secondary_link" | "highway=tertiary" | "highway=tertiary_link" | "highway=unclassified"
        | "highway=residential" | "highway=living_street" | "highway=road" | "highway=service"
        | "highway=track" => &[(ACCESS, Yes)],
        "highway=pedestrian" | "highway=path" | "highway=bridleway" | "highway=cycleway" => {
            &[(ACCESS, No), (FOOT, Yes), (BICYCLE, Yes)]
        }
        "highway=footway" | "highway=steps" | "highway=platform" | "public_transport=platform" | "railway=platform"
        | "highway=corridor" => &[(ACCESS, No), (FOOT, Yes)],
        _ => return None,
    })
}

fn tree_for_way(t: &Tags) -> [Label; 6] {
    let mut tree = [Label::Unknown; 6];
    let key = if let Some(h) = t.get("highway") {
        format!("highway={}", java_trim(&h.to_lowercase()))
    } else if t.is("railway", "platform") {
        "railway=platform".to_string()
    } else if t.is("public_transport", "platform") {
        "public_transport=platform".to_string()
    } else {
        // R5 returns its shared default here (and would label it in place): no routable way gets here
        "highway=road".to_string()
    };
    let defaults = default_permissions(&key).or_else(|| default_permissions("highway=road")).unwrap();
    for &(n, l) in defaults {
        tree[n] = l;
    }
    tree
}

/// `applyLabel`: unknown labels change nothing.
fn apply_label(tree: &mut [Label; 6], node: usize, label: Label) {
    if label != Label::Unknown {
        tree[node] = label;
    }
}

fn apply_specific_permissions(tree: &mut [Label; 6], t: &Tags) {
    if let Some(v) = t.get("access") {
        apply_label(tree, ACCESS, Label::from_tag(v));
    }
    if let Some(v) = t.get("foot") {
        apply_label(tree, FOOT, Label::from_tag(v));
    }
    if let Some(s) = t.get("sidewalk") {
        if java_eq_ignore_case("both", s) || java_eq_ignore_case("left", s) || java_eq_ignore_case("right", s) {
            apply_label(tree, FOOT, Label::Yes);
        }
    }
    if let Some(v) = t.get("vehicle") {
        apply_label(tree, VEHICLE, Label::from_tag(v));
    }
    if let Some(v) = t.get("bicycle") {
        apply_label(tree, BICYCLE, Label::from_tag(v));
    }
    if let Some(v) = t.get("cycleway") {
        let l = Label::from_tag(v);
        if l != Label::No {
            apply_label(tree, BICYCLE, l);
        }
    }
    if let Some(v) = t.get("cycleway:both") {
        apply_label(tree, BICYCLE, Label::from_tag(v));
    }
    if let Some(v) = t.get("motor_vehicle") {
        apply_label(tree, CAR, Label::from_tag(v));
    }
    if let Some(v) = t.get("motorcar") {
        apply_label(tree, CAR, Label::from_tag(v));
    }
}

fn apply_wheelchair_permissions(tree: &mut [Label; 6], t: &Tags) {
    if t.is("highway", "steps") {
        apply_label(tree, WHEELCHAIR, Label::No);
    }
    if let Some(v) = t.get("wheelchair") {
        apply_label(tree, WHEELCHAIR, Label::from_tag(v));
    }
    if let Some(v) = t.get("ramp:wheelchair") {
        apply_label(tree, WHEELCHAIR, Label::from_tag(v));
    }
}

/// The first label up the tree from `node`.
fn walk(tree: &[Label; 6], mut node: usize) -> Label {
    loop {
        if tree[node] != Label::Unknown {
            return tree[node];
        }
        match parent(node) {
            Some(p) => node = p,
            None => return Label::Unknown,
        }
    }
}

fn apply_oneway(tree: &mut [OneWay; 6], node: usize, ow: OneWay) {
    tree[node] = ow;
    for &c in children(node) {
        apply_oneway(tree, c, ow);
    }
}

fn directional_tree(t: &Tags) -> [OneWay; 6] {
    let mut tree = [OneWay::No; 6];
    if t.is("highway", "motorway") || t.is("junction", "roundabout") {
        apply_oneway(&mut tree, ACCESS, OneWay::Yes);
    }
    if let Some(v) = t.get("oneway") {
        apply_oneway(&mut tree, ACCESS, OneWay::from_tag(v));
    }
    if let Some(v) = t.get("oneway:vehicle") {
        apply_oneway(&mut tree, VEHICLE, OneWay::from_tag(v));
    }
    if let Some(v) = t.get("oneway:motorcar") {
        apply_oneway(&mut tree, CAR, OneWay::from_tag(v));
    }
    if let Some(v) = t.get("oneway:bicycle") {
        apply_oneway(&mut tree, BICYCLE, OneWay::from_tag(v));
    }
    let mut sidepath = OneWay::No;
    if let Some(v) = t.get("bicycle:forward") {
        if Label::from_tag(v) == Label::No {
            sidepath = OneWay::Reverse;
        }
    }
    if let Some(v) = t.get("bicycle:backward") {
        if Label::from_tag(v) == Label::No {
            sidepath = OneWay::Yes;
        }
    }
    if sidepath != OneWay::No {
        apply_oneway(&mut tree, BICYCLE, sidepath);
    }
    apply_oneway(&mut tree, FOOT, OneWay::No);
    if let Some(v) = t.get("oneway:foot") {
        apply_oneway(&mut tree, FOOT, OneWay::from_tag(v));
    }
    tree
}

fn apply_opposite_bicycle_permissions(t: &Tags, flags: &mut i32) {
    let (left, right, cycleway) = (t.get("cycleway:left"), t.get("cycleway:right"), t.get("cycleway"));
    let mut added = false;
    if cycleway.is_some_and(|c| c.starts_with("opposite")) {
        *flags |= ALLOWS_BIKE;
        added = true;
    } else if right.is_some_and(|r| r.starts_with("opposite")) {
        *flags |= ALLOWS_BIKE;
        added = true;
    }
    if !added && left.is_some_and(|l| l.starts_with("opposite")) {
        *flags |= ALLOWS_BIKE;
    }
}

/// `TraversalPermissionLabeler.getPermissions` (not step-free: the base layer is shared by every network).
pub fn permissions(t: &Tags) -> (i32, i32) {
    let mut tree = tree_for_way(t);
    apply_specific_permissions(&mut tree, t);
    apply_wheelchair_permissions(&mut tree, t);
    let mut ret = 0;
    match walk(&tree, FOOT) {
        Label::Yes => ret |= ALLOWS_PEDESTRIAN,
        Label::NoThruTraffic => ret |= NO_THRU_TRAFFIC_PEDESTRIAN,
        _ => {}
    }
    match walk(&tree, WHEELCHAIR) {
        Label::Yes => ret |= ALLOWS_WHEELCHAIR,
        Label::Limited => ret |= LIMITED_WHEELCHAIR,
        _ => {}
    }
    match walk(&tree, BICYCLE) {
        Label::Yes => ret |= ALLOWS_BIKE,
        Label::NoThruTraffic => ret |= NO_THRU_TRAFFIC_BIKE,
        _ => {}
    }
    match walk(&tree, CAR) {
        Label::Yes => ret |= ALLOWS_CAR,
        Label::NoThruTraffic => ret |= NO_THRU_TRAFFIC_CAR,
        _ => {}
    }
    let (mut fwd, mut back) = (ret, ret);
    // applyDirectionalPermissions
    if t.get("cycleway:right").is_some_and(|v| Label::from_tag(v) == Label::Yes) {
        fwd |= ALLOWS_BIKE;
    }
    if t.get("cycleway:left").is_some_and(|v| Label::from_tag(v) == Label::Yes) {
        back |= ALLOWS_BIKE;
    }
    let dir = directional_tree(t);
    for (node, flag) in [(CAR, ALLOWS_CAR), (BICYCLE, ALLOWS_BIKE), (FOOT, ALLOWS_PEDESTRIAN)] {
        if dir[node] == OneWay::Yes {
            back &= !flag;
        }
        if dir[node] == OneWay::Reverse {
            fwd &= !flag;
        }
    }
    if dir[CAR] == OneWay::Reverse {
        apply_opposite_bicycle_permissions(t, &mut fwd);
    } else {
        apply_opposite_bicycle_permissions(t, &mut back);
    }
    (fwd, back)
}

// --------------------------------------------------------------------------- //
// LevelOfTrafficStressLabeler.label, TypeOfEdgeLabeler.label
// --------------------------------------------------------------------------- //

/// `EdgeStore.intToLts`.
fn int_to_lts(lts: i32) -> i32 {
    match lts {
        i32::MIN..=1 => BIKE_LTS_1,
        2 => BIKE_LTS_2,
        3 => BIKE_LTS_3,
        _ => BIKE_LTS_4,
    }
}

/// `getSpeedKmh`: `^([0-9][\.0-9]*?) ?(km/h|kmh|kph|mph|knots)?$`, then `Double.parseDouble` of the number.
fn speed_kmh(s: &str) -> f64 {
    let b = s.as_bytes();
    if !b.first().is_some_and(|c| c.is_ascii_digit()) {
        return f64::NAN;
    }
    let n = b.iter().take_while(|c| c.is_ascii_digit() || **c == b'.').count();
    let (number, rest) = s.split_at(n);
    let unit = rest.strip_prefix(' ').unwrap_or(rest);
    if !matches!(unit, "" | "km/h" | "kmh" | "kph" | "mph" | "knots") {
        return f64::NAN;
    }
    // digits and dots only: Rust's parse and Java's agree on what they accept ("5." yes, "5.0.1" no)
    let Ok(v) = number.parse::<f64>() else { return f64::NAN };
    match unit {
        "mph" => v * 1.609,
        "knots" => v * 1.852,
        _ => v,
    }
}

pub fn stress_label(t: &Tags, fwd: &mut i32, back: &mut i32) {
    if let Some(v) = t.get("lts") {
        if let Some(lts) = java_parse_double(v) {
            let flag = int_to_lts(lts as i32);
            *fwd |= flag | BIKE_LTS_EXPLICIT;
            *back |= flag | BIKE_LTS_EXPLICIT;
            return;
        }
    }
    if *fwd & ALLOWS_CAR == 0 && *back & ALLOWS_CAR == 0 {
        *fwd |= BIKE_LTS_1;
        *back |= BIKE_LTS_1;
        return;
    }
    if t.is("highway", "service") {
        return;
    }
    if t.is("highway", "residential") || t.is("highway", "living_street") {
        *fwd |= BIKE_LTS_1;
        *back |= BIKE_LTS_1;
        return;
    }
    let (mut fwd_lane, mut back_lane) = (false, false);
    if t.is("cycleway", "lane") {
        fwd_lane = true;
        back_lane = true;
    }
    if t.is("cycleway:left", "lane") || t.is("cycleway", "opposite") || t.is("cycleway:right", "opposite") {
        back_lane = true;
    }
    if t.is("cycleway:left", "opposite") || t.is("cycleway:right", "lane") {
        fwd_lane = true;
    }
    let max_speed = t.get("maxspeed").map_or(f64::NAN, speed_kmh);
    let lanes = t.get("lanes").and_then(|v| v.parse::<i32>().ok()).unwrap_or(i32::MAX);
    let mut default = BIKE_LTS_3;
    if lanes <= 3 && max_speed <= 25.0 * 1.61 {
        default = BIKE_LTS_2;
    }
    if lanes == i32::MAX && max_speed <= 25.0 * 1.61 {
        default = BIKE_LTS_2;
    }
    if t.is("highway", "unclassified") || t.is("highway", "tertiary") || t.is("highway", "tertiary_link") {
        if lanes <= 3 && max_speed.is_nan() {
            default = BIKE_LTS_2;
        }
        *fwd |= if fwd_lane { BIKE_LTS_2 } else { default };
        *back |= if back_lane { BIKE_LTS_2 } else { default };
    } else {
        if fwd_lane {
            *fwd |= default;
        }
        if back_lane {
            *back |= default;
        }
    }
    if *fwd & ALL_LTS == 0 {
        *fwd |= BIKE_LTS_4;
    }
    if *back & ALL_LTS == 0 {
        *back |= BIKE_LTS_4;
    }
}

fn is_cycleway(t: &Tags, back: bool) -> bool {
    let bidirectional = t.is("highway", "cycleway")
        || (t.is("highway", "path") && t.is("bicycle", "designated") && t.is("foot", "designated"))
        || t.is("cycleway", "lane")
        || t.is("cycleway", "track");
    if bidirectional {
        match t.get("oneway") {
            Some(o) => {
                if Label::from_tag(o) == Label::Yes {
                    return !back;
                }
            }
            None => return true,
        }
    }
    let opposite = t.is("cycleway", "opposite_lane") || t.is("cycleway", "opposite_track");
    if back {
        if t.get("cycleway:left").is_some_and(|v| Label::from_tag(v) == Label::Yes) {
            return true;
        }
        if opposite && t.get("oneway").is_some_and(|o| Label::from_tag(o) == Label::Yes) {
            return true;
        }
    } else {
        if t.get("cycleway:right").is_some_and(|v| Label::from_tag(v) == Label::Yes) {
            return true;
        }
        if opposite && matches!(t.get("oneway"), Some("-1" | "reverse")) {
            return true;
        }
    }
    false
}

fn is_sidewalk(t: &Tags, back: bool) -> bool {
    if let Some(s) = t.get("sidewalk") {
        let s = s.to_lowercase();
        if s == "both" {
            return true;
        } else if s == "none" || s == "no" || s == "false" {
            return false;
        }
        return if back { s == "left" } else { s == "right" };
    }
    (t.is("highway", "footway") && t.is("footway", "sidewalk"))
        || (t.is("highway", "cycleway") && t.is("foot", "designated"))
        || (t.is("highway", "path") && t.is("bicycle", "designated") && t.is("foot", "designated"))
        || (t.is("cycleway", "track") && t.is("segregated", "yes"))
}

pub fn type_label(t: &Tags, fwd: &mut i32, back: &mut i32) {
    let mut both = 0;
    if t.is("highway", "steps") {
        both |= STAIRS;
    }
    if !(t.is("tunnel", "yes") || t.is("covered", "yes") || t.is("highway", "motorway")) {
        both |= LINKABLE;
    }
    *fwd |= both;
    *back |= both;
    if *fwd & ALLOWS_BIKE != 0 && is_cycleway(t, false) {
        *fwd |= BIKE_PATH;
    }
    if *back & ALLOWS_BIKE != 0 && is_cycleway(t, true) {
        *back |= BIKE_PATH;
    }
    if is_sidewalk(t, false) {
        *fwd |= SIDEWALK;
    }
    if is_sidewalk(t, true) {
        *back |= SIDEWALK;
    }
    let mut both = 0;
    if t.is("footway", "crossing") || t.is("cycleway", "crossing") {
        both |= CROSSING;
    }
    if t.is("junction", "roundabout") {
        both |= ROUNDABOUT;
    }
    if t.is("highway", "platform") || t.is("public_transport", "platform") || t.is("railway", "platform") {
        both |= PLATFORM;
    }
    *fwd |= both;
    *back |= both;
}

/// StreetLayer.isImpassable (not step-free) and the traffic-signal vertex flag, from a node's tags.
fn node_bits(t: &Tags) -> u8 {
    if t.0.is_empty() {
        return 0;
    }
    let mut bits = 0;
    if t.is("highway", "traffic_signals") {
        bits |= TRAFFIC_SIGNAL;
    }
    let null_or_no = |v: Option<&str>| v.is_none() || v == Some("no");
    if t.is("entrance", "emergency")
        || (t.get("access") == Some("no") && null_or_no(t.get("foot")) && null_or_no(t.get("bicycle")))
    {
        bits |= IMPASSABLE;
    }
    bits
}

// --------------------------------------------------------------------------- //
// The two passes
// --------------------------------------------------------------------------- //

/// `f` over `items` on `threads` threads, results in order.
fn par_map<'a, T: Send, F>(items: &[&'a [u8]], threads: usize, f: F) -> Result<Vec<T>, String>
where
    F: Fn(&'a [u8]) -> Result<T, String> + Sync,
{
    let next = AtomicUsize::new(0);
    let done: Vec<(usize, Result<T, String>)> = std::thread::scope(|s| {
        let hs: Vec<_> = (0..threads.clamp(1, items.len().max(1)))
            .map(|_| {
                s.spawn(|| {
                    let mut mine = Vec::new();
                    loop {
                        let i = next.fetch_add(1, Ordering::Relaxed);
                        if i >= items.len() {
                            return mine;
                        }
                        mine.push((i, f(items[i])));
                    }
                })
            })
            .collect();
        hs.into_iter().flat_map(|h| h.join().expect("pbf worker panicked")).collect()
    });
    let mut out: Vec<Option<T>> = (0..items.len()).map(|_| None).collect();
    for (i, r) in done {
        out[i] = Some(r?);
    }
    Ok(out.into_iter().map(|x| x.expect("every blob read")).collect())
}

fn tags<'s>(strings: &'s [String], raw: &[(u32, u32)]) -> Tags<'s> {
    Tags(raw.iter().map(|&(k, v)| (strings[k as usize].as_str(), strings[v as usize].as_str())).collect())
}

/// Pass 1, one block: its nodes, and the node references of its ways that aren't buildings.
#[derive(Default)]
struct NodesPart {
    ids: Vec<i64>,
    lats: Vec<i32>,
    lons: Vec<i32>,
    bits: Vec<u8>,
    way_ids: Vec<i64>,
    refs: Vec<i64>,
}

impl Visit for NodesPart {
    fn node(&mut self, s: &[String], n: &pbf::Node<'_>) {
        self.ids.push(n.id);
        self.lats.push(n.fixed_lat);
        self.lons.push(n.fixed_lon);
        self.bits.push(node_bits(&tags(s, n.tags)));
    }
    fn way(&mut self, s: &[String], w: &pbf::Way<'_>) {
        self.way_ids.push(w.id);
        if !w.tags.iter().any(|&(k, _)| s[k as usize] == "building") {
            self.refs.extend_from_slice(w.refs);
        }
    }
}

/// A routable way, labelled: its nodes (indices, `u32::MAX` when missing) and its edges' flags.
struct RoutableWay {
    id: i64,
    nodes: Vec<u32>,
    fwd: i32,
    back: i32,
    permitted: bool,
}

/// Pass 2, one block: its routable ways.
struct WaysPart<'n> {
    node_ids: &'n [i64],
    ways: Vec<RoutableWay>,
}

impl Visit for WaysPart<'_> {
    fn node(&mut self, _: &[String], _: &pbf::Node<'_>) {}
    fn way(&mut self, s: &[String], w: &pbf::Way<'_>) {
        let t = tags(s, w.tags);
        if !is_way_routable(&t) {
            return;
        }
        let (mut fwd, mut back) = permissions(&t);
        let permitted = (fwd | back) & ALL_PERMISSIONS != 0;
        if permitted {
            stress_label(&t, &mut fwd, &mut back);
            type_label(&t, &mut fwd, &mut back);
        }
        let nodes = w
            .refs
            .iter()
            .map(|r| self.node_ids.binary_search(r).map_or(u32::MAX, |i| i as u32))
            .collect();
        self.ways.push(RoutableWay { id: w.id, nodes, fwd, back, permitted });
    }
}

/// The street layer as arrays: what `r5_network.export_base_streets` exported of R5's.
#[derive(Default)]
pub struct Streets {
    pub fixed_lats: Vec<i32>,
    pub fixed_lons: Vec<i32>,
    pub from: Vec<i32>,
    pub to: Vec<i32>,
    pub lengths_mm: Vec<i32>,
    pub osmids: Vec<i64>,
    /// Per directed edge (2 per pair: forward, backward).
    pub flags: Vec<i32>,
    /// Per pair, into `geom` (n_pairs + 1, counting ints: 2 per point).
    pub geom_offsets: Vec<i64>,
    /// Intermediate points as fixed lat, lon.
    pub geom: Vec<i32>,
}

/// What the build counted, for the log.
#[derive(Default, Debug)]
pub struct Counts {
    pub nodes: usize,
    pub ways: usize,
    pub routable_ways: usize,
    pub ways_without_permissions: usize,
    pub missing_nodes: usize,
    /// Vertices whose edges lost a mode to the island pruner: cars, walking, cycling.
    pub pruned_vertices: [usize; 3],
}

struct Builder<'n> {
    lats: &'n [i32],
    lons: &'n [i32],
    bits: &'n [u8],
    intersection: Vec<u8>,
    vertex_of: Vec<i32>,
    vbits: Vec<u8>,
    s: Streets,
}

impl Builder<'_> {
    /// `getVertexIndexForOsmNode`: the node's vertex, a new one if it has none or is impassable; -1 if missing.
    fn vertex_for(&mut self, node: u32) -> i32 {
        if node == u32::MAX {
            return -1;
        }
        let n = node as usize;
        let v = self.vertex_of[n];
        if v == -1 || self.vbits[v as usize] & IMPASSABLE != 0 {
            let v = self.s.fixed_lats.len() as i32;
            // VertexStore.addVertex(node.getLat(), node.getLon()): fixed / 1e7, then (int) (deg * 1e7)
            self.s.fixed_lats.push(((self.lats[n] as f64 / 1e7) * 1e7) as i32);
            self.s.fixed_lons.push(((self.lons[n] as f64 / 1e7) * 1e7) as i32);
            self.vbits.push(self.bits[n]);
            self.vertex_of[n] = v;
            return v;
        }
        v
    }

    /// `makeEdgePair` for the way's nodes `b..=e`.
    fn edge_pair(&mut self, w: &RoutableWay, b: usize, e: usize) {
        let from = self.vertex_for(w.nodes[b]);
        let to = self.vertex_for(w.nodes[e]);
        let nodes = &w.nodes[b..=e];
        if nodes.contains(&u32::MAX) {
            return;
        }
        // getEdgeLengthMillimeters, over node.getLat() = fixed / 1e7
        let deg = |n: u32| (self.lats[n as usize] as f64 / 1e7, self.lons[n as usize] as f64 / 1e7);
        let mut metres = 0.0;
        for p in nodes.windows(2) {
            let ((la0, lo0), (la1, lo1)) = (deg(p[0]), deg(p[1]));
            metres += distance(la0, lo0, la1, lo1);
        }
        if metres * 1000.0 > i32::MAX as f64 {
            return;
        }
        if !w.permitted {
            return;
        }
        self.s.from.push(from);
        self.s.to.push(to);
        self.s.lengths_mm.push((metres * 1000.0) as i32);
        self.s.osmids.push(w.id);
        if nodes.len() > 2 {
            for &n in &nodes[1..nodes.len() - 1] {
                self.s.geom.push(self.lats[n as usize]);
                self.s.geom.push(self.lons[n as usize]);
            }
        }
        self.s.geom_offsets.push(self.s.geom.len() as i64);
        self.s.flags.push(w.fwd);
        self.s.flags.push(w.back);
    }

    /// The loop of `loadFromOsm` over one routable way.
    fn way(&mut self, w: &RoutableWay, counts: &mut Counts) {
        counts.routable_ways += 1;
        counts.ways_without_permissions += usize::from(!w.permitted);
        let mut begin = 0;
        let last = w.nodes.len().saturating_sub(1);
        for n in 1..w.nodes.len() {
            let node = w.nodes[n];
            if node == u32::MAX {
                counts.missing_nodes += 1;
                break;
            }
            let i = node as usize;
            if self.intersection[i] >= 2 || n == last || self.bits[i] & IMPASSABLE != 0 {
                self.edge_pair(w, begin, n);
                begin = n;
            }
        }
    }
}

/// Outgoing and incoming directed edges per vertex, in edge order (`buildEdgeLists`).
struct EdgeLists {
    out_start: Vec<usize>,
    out: Vec<u32>,
    in_start: Vec<usize>,
    inc: Vec<u32>,
}

fn edge_from(s: &Streets, e: usize) -> usize {
    (if e % 2 == 0 { s.from[e / 2] } else { s.to[e / 2] }) as usize
}
fn edge_to(s: &Streets, e: usize) -> usize {
    (if e % 2 == 0 { s.to[e / 2] } else { s.from[e / 2] }) as usize
}

fn csr(nv: usize, ne: usize, key: impl Fn(usize) -> usize) -> (Vec<usize>, Vec<u32>) {
    let mut start = vec![0usize; nv + 1];
    for e in 0..ne {
        start[key(e) + 1] += 1;
    }
    for v in 0..nv {
        start[v + 1] += start[v];
    }
    let mut fill = start.clone();
    let mut list = vec![0u32; ne];
    for e in 0..ne {
        let v = key(e);
        list[fill[v]] = e as u32;
        fill[v] += 1;
    }
    (start, list)
}

impl EdgeLists {
    fn new(s: &Streets) -> Self {
        let (nv, ne) = (s.fixed_lats.len(), s.flags.len());
        let (out_start, out) = csr(nv, ne, |e| edge_from(s, e));
        let (in_start, inc) = csr(nv, ne, |e| edge_to(s, e));
        EdgeLists { out_start, out, in_start, inc }
    }
    fn outgoing(&self, v: usize) -> &[u32] {
        &self.out[self.out_start[v]..self.out_start[v + 1]]
    }
    fn incoming(&self, v: usize) -> &[u32] {
        &self.inc[self.in_start[v]..self.in_start[v + 1]]
    }
}

/// The highest of LTS 2-4 an edge's flags hold, 0 for none.
fn lts_level(f: i32) -> i32 {
    if f & BIKE_LTS_4 != 0 {
        4
    } else if f & BIKE_LTS_3 != 0 {
        3
    } else if f & BIKE_LTS_2 != 0 {
        2
    } else {
        0
    }
}

/// `LevelOfTrafficStressLabeler.applyIntersectionCosts`: each vertex without traffic signals takes the highest
/// stress of its edges, which every edge at it then takes if higher than its own (explicit LTS kept). R5 visits the
/// vertices in a hash map's order: the result doesn't depend on it, each edge ends with the highest of its own and
/// its ends' stress.
fn apply_intersection_costs(s: &mut Streets, vbits: &[u8], lists: &EdgeLists) {
    let nv = s.fixed_lats.len();
    let stress: Vec<i32> = (0..nv)
        .map(|v| {
            lists.incoming(v).iter().chain(lists.outgoing(v)).map(|&e| lts_level(s.flags[e as usize])).max().unwrap_or(0).max(1)
        })
        .collect();
    for e in 0..s.flags.len() {
        let f = s.flags[e];
        if f & BIKE_LTS_EXPLICIT != 0 {
            continue;
        }
        let (a, b) = (edge_from(s, e), edge_to(s, e));
        let mut lts = lts_level(f);
        let mut touched = false;
        for v in [a, b] {
            if vbits[v] & TRAFFIC_SIGNAL == 0 {
                touched = true;
                lts = lts.max(stress[v]);
            }
        }
        if touched {
            s.flags[e] = (f & !ALL_LTS) | int_to_lts(lts);
        }
    }
}

#[derive(Clone, Copy)]
enum Mode {
    Car,
    Walk,
    Bicycle,
}

/// `TarjanIslandPruner.run` for one mode: R5's iterative variant, step for step, then the mode's permission taken
/// off every edge at a vertex of a component under `MIN_SUBGRAPH_SIZE`. Returns how many vertices.
fn prune_islands(s: &mut Streets, lists: &EdgeLists, mode: Mode) -> usize {
    let nv = s.fixed_lats.len();
    let allowed = |f: i32| match mode {
        Mode::Walk => f & ALLOWS_PEDESTRIAN != 0,
        Mode::Car => f & ALLOWS_CAR != 0,
        Mode::Bicycle => f & (ALLOWS_BIKE | ALLOWS_PEDESTRIAN) != 0,
    };
    let mut disc = vec![-1i32; nv];
    let mut low = vec![-1i32; nv];
    let mut on_stack = vec![false; nv];
    let mut tarjan: Vec<u32> = Vec::new();
    let mut explore: Vec<u32> = Vec::new();
    let mut next = 0i32;
    let mut small: Vec<u32> = Vec::new();
    let flags = &s.flags;
    for source in 0..nv {
        if disc[source] != -1 {
            continue;
        }
        explore.push(source as u32);
        while let Some(v) = explore.pop() {
            let v = v as usize;
            if disc[v] != -1 {
                if !on_stack[v] {
                    continue;
                }
                let mut every = true;
                for &e in lists.outgoing(v) {
                    if !allowed(flags[e as usize]) {
                        continue;
                    }
                    let t = edge_to(s, e as usize);
                    if disc[t] == -1 {
                        every = false;
                    }
                    if disc[t] > disc[v] && low[v] > low[t] {
                        low[v] = low[t];
                    }
                }
                if every && disc[v] == low[v] {
                    let mark = small.len();
                    let mut size = 0usize;
                    loop {
                        let p = tarjan.pop().expect("the root is on the stack") as usize;
                        on_stack[p] = false;
                        small.push(p as u32);
                        size += 1;
                        if p == v {
                            break;
                        }
                    }
                    if size >= MIN_SUBGRAPH_SIZE {
                        small.truncate(mark);
                    }
                }
            } else {
                disc[v] = next;
                low[v] = next;
                next += 1;
                tarjan.push(v as u32);
                on_stack[v] = true;
                explore.push(v as u32);
                for &e in lists.outgoing(v) {
                    if !allowed(flags[e as usize]) {
                        continue;
                    }
                    let t = edge_to(s, e as usize);
                    if disc[t] == -1 {
                        explore.push(v as u32);
                        explore.push(t as u32);
                    } else if on_stack[t] && low[v] > disc[t] {
                        low[v] = disc[t];
                    }
                }
            }
        }
    }
    let clear = match mode {
        Mode::Car => ALLOWS_CAR,
        Mode::Bicycle => ALLOWS_BIKE,
        Mode::Walk => ALLOWS_PEDESTRIAN,
    };
    for &v in &small {
        let v = v as usize;
        for &e in lists.outgoing(v).iter().chain(lists.incoming(v)) {
            s.flags[e as usize] &= !clear;
        }
    }
    small.len()
}

/// The base street layer of the PBF extract `file` (its bytes), read on `threads` threads.
pub fn build(file: &[u8], threads: usize) -> Result<(Streets, Counts), String> {
    let blobs = pbf::blobs(file)?;
    let mut data: Vec<&[u8]> = Vec::new();
    for (kind, blob) in &blobs {
        match kind.as_str() {
            "OSMHeader" => pbf::check_header(&pbf::inflate(blob)?)?,
            "OSMData" => data.push(blob),
            _ => {}
        }
    }
    let mut counts = Counts::default();
    // pass 1: nodes, node bits, references by ways that aren't buildings
    let (mut ids, mut lats, mut lons, mut bits) = (Vec::new(), Vec::new(), Vec::new(), Vec::new());
    let mut intersection: Vec<u8> = Vec::new();
    let mut way_blobs: Vec<&[u8]> = Vec::new();
    let (mut last_way, mut seen_way) = (i64::MIN, false);
    let chunk = threads.max(1) * 8;
    for part in data.chunks(chunk) {
        let parts = par_map(part, threads, |b| {
            let mut p = NodesPart::default();
            pbf::read_block(&pbf::inflate(b)?, &mut p)?;
            Ok(p)
        })?;
        for (p, b) in parts.into_iter().zip(part) {
            if !p.ids.is_empty() {
                if seen_way {
                    return Err("the extract isn't sorted: nodes after ways (osmium sort)".into());
                }
                if p.ids.windows(2).any(|w| w[0] >= w[1]) || ids.last().is_some_and(|&l| l >= p.ids[0]) {
                    return Err("the extract isn't sorted: node ids not increasing (osmium sort)".into());
                }
                ids.extend_from_slice(&p.ids);
                lats.extend_from_slice(&p.lats);
                lons.extend_from_slice(&p.lons);
                bits.extend_from_slice(&p.bits);
            }
            if !p.way_ids.is_empty() {
                if !seen_way {
                    seen_way = true;
                    intersection = vec![0u8; ids.len()];
                }
                for &w in &p.way_ids {
                    if w <= last_way {
                        return Err("the extract isn't sorted: way ids not increasing (osmium sort)".into());
                    }
                    last_way = w;
                }
                counts.ways += p.way_ids.len();
                for r in &p.refs {
                    if let Ok(i) = ids.binary_search(r) {
                        intersection[i] = intersection[i].saturating_add(1);
                    }
                }
                way_blobs.push(*b);
            }
        }
    }
    counts.nodes = ids.len();
    if !seen_way {
        intersection = vec![0u8; ids.len()];
    }
    // pass 2: routable ways in id order, labelled in parallel, made into edges in order
    let mut b = Builder {
        lats: &lats,
        lons: &lons,
        bits: &bits,
        intersection,
        vertex_of: vec![-1; ids.len()],
        vbits: Vec::new(),
        s: Streets { geom_offsets: vec![0], ..Default::default() },
    };
    for part in way_blobs.chunks(chunk) {
        let parts = par_map(part, threads, |blob| {
            let mut p = WaysPart { node_ids: &ids, ways: Vec::new() };
            pbf::read_block(&pbf::inflate(blob)?, &mut p)?;
            Ok(p.ways)
        })?;
        for ways in parts {
            for w in &ways {
                b.way(w, &mut counts);
            }
        }
    }
    let Builder { vbits, mut s, .. } = b;
    let lists = EdgeLists::new(&s);
    apply_intersection_costs(&mut s, &vbits, &lists);
    counts.pruned_vertices[0] = prune_islands(&mut s, &lists, Mode::Car);
    counts.pruned_vertices[1] = prune_islands(&mut s, &lists, Mode::Walk);
    counts.pruned_vertices[2] = prune_islands(&mut s, &lists, Mode::Bicycle);
    Ok((s, counts))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::build::pbf::tests::write;

    fn t<'a>(kv: &[(&'a str, &'a str)]) -> Tags<'a> {
        Tags(kv.to_vec())
    }

    #[test]
    fn java_strings() {
        assert!(java_eq_ignore_case("BOTH", "both"));
        assert!(java_eq_ignore_case("r\u{131}ght", "right")); // dotless i upper-cases to I
        assert!(!java_eq_ignore_case("bothe", "both"));
        assert_eq!(java_trim("\t yes \n"), "yes");
        assert_eq!(java_parse_double(" 2.0 "), Some(2.0));
        assert_eq!(java_parse_double("3d"), Some(3.0));
        assert_eq!(java_parse_double("inf"), None);
        assert_eq!(Label::from_tag("Designated;yes"), Label::Yes);
        assert_eq!(Label::from_tag(" private "), Label::NoThruTraffic);
        assert_eq!(Label::from_tag("opposite_lane"), Label::Unknown);
        assert_eq!(OneWay::from_tag(" -1"), OneWay::Reverse);
    }

    #[test]
    fn speeds() {
        assert_eq!(speed_kmh("50"), 50.0);
        assert_eq!(speed_kmh("30 mph"), 30.0 * 1.609);
        assert_eq!(speed_kmh("5."), 5.0);
        assert!(speed_kmh("FR:urban").is_nan());
        assert!(speed_kmh("5.0.1").is_nan());
        assert!(speed_kmh("50 km/h ").is_nan());
        assert_eq!(speed_kmh("50 "), 50.0);
    }

    #[test]
    fn routable() {
        assert!(is_way_routable(&t(&[("highway", "footway")])));
        assert!(!is_way_routable(&t(&[("highway", "raceway")])));
        assert!(!is_way_routable(&t(&[("highway", "residential"), ("construction", "minor")])));
        assert!(is_way_routable(&t(&[("public_transport", "platform"), ("usage", "tourism")])));
        assert!(!is_way_routable(&t(&[("railway", "platform"), ("usage", "tourism")])));
        assert!(!is_way_routable(&t(&[("highway", "service"), ("cycleway", "proposed")])));
        assert!(!is_way_routable(&t(&[("building", "yes")])));
    }

    #[test]
    fn permissions_as_r5() {
        let p = |kv: &[(&str, &str)]| permissions(&t(kv));
        // a footway: walking (and wheelchairs, through FOOT), no cycling, no cars
        assert_eq!(p(&[("highway", "footway")]), (ALLOWS_PEDESTRIAN | ALLOWS_WHEELCHAIR, ALLOWS_PEDESTRIAN | ALLOWS_WHEELCHAIR));
        // steps: no wheelchairs
        assert_eq!(p(&[("highway", "steps")]).0, ALLOWS_PEDESTRIAN);
        // a one-way residential street: cars and bikes one way, walkers both
        let all = ALLOWS_PEDESTRIAN | ALLOWS_WHEELCHAIR | ALLOWS_BIKE | ALLOWS_CAR;
        assert_eq!(p(&[("highway", "residential"), ("oneway", "yes")]), (all, ALLOWS_PEDESTRIAN | ALLOWS_WHEELCHAIR));
        // contraflow cycling
        assert_eq!(
            p(&[("highway", "residential"), ("oneway", "yes"), ("cycleway", "opposite_lane")]).1,
            ALLOWS_PEDESTRIAN | ALLOWS_WHEELCHAIR | ALLOWS_BIKE
        );
        // private: no through traffic for every mode, wheelchairs not allowed (FOOT isn't YES)
        let ntt = NO_THRU_TRAFFIC_PEDESTRIAN | NO_THRU_TRAFFIC_BIKE | NO_THRU_TRAFFIC_CAR;
        assert_eq!(p(&[("highway", "service"), ("access", "private")]), (ntt, ntt));
        // a motorway: cars only, one way
        assert_eq!(p(&[("highway", "motorway")]), (ALLOWS_CAR, 0));
        // sidewalk tags let walkers onto a road that bans them
        assert_eq!(p(&[("highway", "trunk"), ("foot", "no"), ("sidewalk", "Both")]).0 & ALLOWS_PEDESTRIAN, ALLOWS_PEDESTRIAN);
    }

    #[test]
    fn stress_and_types() {
        let (mut f, mut b) = (ALLOWS_PEDESTRIAN | ALLOWS_CAR, ALLOWS_PEDESTRIAN | ALLOWS_CAR);
        let tags = t(&[("highway", "tertiary"), ("maxspeed", "30"), ("cycleway:right", "lane")]);
        stress_label(&tags, &mut f, &mut b);
        assert_eq!((f & ALL_LTS, b & ALL_LTS), (BIKE_LTS_2, BIKE_LTS_2));
        let (mut f, mut b) = (ALLOWS_CAR, ALLOWS_CAR);
        stress_label(&t(&[("highway", "primary"), ("maxspeed", "50")]), &mut f, &mut b);
        assert_eq!((f & ALL_LTS, b & ALL_LTS), (BIKE_LTS_4, BIKE_LTS_4));
        let (mut f, mut b) = (0, 0);
        type_label(&t(&[("highway", "steps"), ("tunnel", "yes")]), &mut f, &mut b);
        assert_eq!((f, b), (STAIRS, STAIRS));
        let (mut f, mut b) = (0, 0);
        type_label(&t(&[("highway", "footway"), ("footway", "sidewalk")]), &mut f, &mut b);
        assert_eq!((f, b), (LINKABLE | SIDEWALK, LINKABLE | SIDEWALK));
    }

    /// A small extract: two streets crossing, a dead end through an emergency exit, a building outline sharing a
    /// node (not an intersection), and an isolated footway (an island).
    #[test]
    fn builds_streets() {
        let fw = vec![("highway", "footway")];
        let mut nodes = vec![
            (1, 48.0, 2.0, vec![]),
            (2, 48.001, 2.0, vec![]),
            (3, 48.002, 2.0, vec![]),
            (4, 48.001, 1.999, vec![]),
            (5, 48.001, 2.001, vec![("entrance", "emergency")]),
            (6, 48.001, 2.002, vec![]),
            (7, 48.0015, 2.0005, vec![]),
        ];
        // the island: 3 nodes far away
        nodes.extend([(20, 47.0, 2.0, vec![]), (21, 47.001, 2.0, vec![]), (22, 47.002, 2.0, vec![])]);
        let ways = vec![
            (10, fw.clone(), vec![1, 2, 3]),
            (11, fw.clone(), vec![4, 2, 5, 6]),
            (12, vec![("building", "yes")], vec![3, 7, 6]),
            (13, fw.clone(), vec![20, 21, 22]),
        ];
        let f = write(&nodes, &ways);
        let (s, c) = build(&f, 2).unwrap();
        assert_eq!(c.nodes, 10);
        assert_eq!(c.ways, 4);
        assert_eq!(c.routable_ways, 3);
        // way 10 cut at node 2 (shared with 11): 1-2, 2-3; way 11 at 2 and at the exit (5): 4-2, 2-5, 5-6, the exit
        // getting a new vertex at each use; way 13 not cut
        assert_eq!(s.osmids, vec![10, 10, 11, 11, 11, 13]);
        assert_eq!(s.from, vec![0, 1, 3, 1, 5, 7]);
        assert_eq!(s.to, vec![1, 2, 1, 4, 6, 8]);
        assert_eq!(s.fixed_lats.len(), 9);
        assert_eq!(s.geom_offsets, vec![0, 0, 0, 0, 0, 0, 2]);
        assert_eq!(s.geom.len(), 2);
        // ~111 m between 48.000 and 48.001
        assert!((s.lengths_mm[0] - 111_130).abs() < 200, "{}", s.lengths_mm[0]);
        // the whole extract is islands (under 40 vertices): walking taken off everywhere, LTS 1 kept
        assert!(s.flags.iter().all(|f| f & ALLOWS_PEDESTRIAN == 0));
        assert!(s.flags.iter().all(|f| f & BIKE_LTS_1 != 0 && f & LINKABLE != 0));
        assert_eq!(c.pruned_vertices[1], 9);
    }
}
