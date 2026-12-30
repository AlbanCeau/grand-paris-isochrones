//! The network build (ticket #45): GTFS and OSM to a bundle as R5 builds its network, without a JVM. Each part
//! numbers what it makes as R5 does, so that a bundle written from it equals the one written from R5's network,
//! array for array (scripts/bundle_diff.py).

pub mod gtfs;
pub mod pbf;
pub mod osm;
pub mod timetable;
pub mod link;
pub mod transfers;
pub mod trove;
