//! Stops linked into the streets: R5's `StreetLayer.associateStops` (R5 v7.5).
//!
//! Each stop, in stop order, gets a new vertex at its coordinates (`(int) (deg * 1e7)`), then `findSplit` (WALK,
//! 1600 m) on the streets as they are by then, earlier stops' splits included. Within 5 m of an end of the edge, the
//! stop links to that end (the nearer one, the end on a tie); else the edge pair is split there: shortened in place to
//! the split (its spatial index entries kept), and a new pair from the split to the old end, with the same flags and
//! the rest of the geometry, indexed by its envelope. Then a link pair from the stop's vertex to the street vertex,
//! all modes allowed and LINK set in both directions, its length the haversine distance (`GeometryUtils.distance`)
//! truncated to millimetres. A stop with no street within 1600 m keeps its vertex, unlinked.

use crate::snap::{cos_lat, fm_to_radians, Snapper, LINK_RADIUS_METERS};

/// R5's `StreetLayer.SNAP_RADIUS_MM`.
pub const SNAP_RADIUS_MM: i32 = 5000;
/// LINK and ALLOWS_PEDESTRIAN, _BIKE, _CAR, _WHEELCHAIR (`allowAllModes`, then `setFlag(LINK)`).
pub const LINK_EDGE_FLAGS: i32 = (1 << 14) | (1 << 15) | (1 << 16) | (1 << 17) | (1 << 18);
/// R5's `GeometryUtils.RADIUS_OF_EARTH_M`.
const RADIUS_OF_EARTH_M: f64 = 6_367_450.0;

/// R5's `GeometryUtils.distance` (metres, haversine). FastMath's toRadians and cos as R5 has them (snap); sin, pow
/// and asin from the standard library, within an ulp of FastMath's: the link lengths, truncated to millimetres, are
/// checked against R5's on every network (tests/test_build_streets.py).
pub fn distance(lat0: f64, lon0: f64, lat1: f64, lon1: f64) -> f64 {
    let theta0 = fm_to_radians(lat0);
    let theta1 = fm_to_radians(lat1);
    let lambda0 = fm_to_radians(lon0);
    let lambda1 = fm_to_radians(lon1);
    let theta_comb = (theta1 - theta0) / 2.0;
    let lambda_comb = (lambda1 - lambda0) / 2.0;
    let s_theta = theta_comb.sin();
    let s_lambda = lambda_comb.sin();
    let cos0 = cos_lat(lat0).unwrap_or_else(|| theta0.cos());
    let cos1 = cos_lat(lat1).unwrap_or_else(|| theta1.cos());
    let under = s_theta * s_theta + cos0 * cos1 * (s_lambda * s_lambda);
    2.0 * RADIUS_OF_EARTH_M * under.sqrt().asin()
}

/// Streets with the stops linked: per directed edge `flags`, and per stop its vertex (-1: not linked).
pub struct Linked {
    pub streets: Snapper,
    pub flags: Vec<i32>,
    pub stop_vertex: Vec<i32>,
}

/// `associateStops` over `streets` (the base layer, indexed as R5 indexes it on load) with `flags` per directed edge.
pub fn link_stops(mut streets: Snapper, mut flags: Vec<i32>, stop_lats: &[f64], stop_lons: &[f64]) -> Linked {
    assert_eq!(flags.len(), 2 * streets.n_pairs());
    let mut stop_vertex = Vec::with_capacity(stop_lats.len());
    for (&lat, &lon) in stop_lats.iter().zip(stop_lons) {
        // createAndLinkVertex: the stop's vertex first, linked or not
        let v = streets.push_vertex((lat * 1e7) as i32, (lon * 1e7) as i32);
        let Some(split) = streets.find_split(lat, lon, LINK_RADIUS_METERS) else {
            stop_vertex.push(-1);
            continue;
        };
        // getOrCreateVertexNear
        let p = (split.edge >> 1) as usize;
        let (from, to, _) = streets.pair(p);
        let street = if split.distance0_mm < SNAP_RADIUS_MM || split.distance1_mm < SNAP_RADIUS_MM {
            if split.distance0_mm < split.distance1_mm { from } else { to }
        } else {
            let nv = streets.push_vertex(split.fixed_lat, split.fixed_lon) as i32;
            // splitGeometryAfter(seg): the first `seg` intermediate points before, the rest after
            let geom = streets.pair_geom(p);
            let seg = split.seg as usize;
            let after = geom[(2 * seg).min(geom.len())..].to_vec();
            streets.truncate_pair(p, nv, split.distance0_mm, seg);
            streets.push_pair(nv, to, split.distance1_mm, &after, true);
            let (f, b) = (flags[2 * p], flags[2 * p + 1]);
            flags.push(f);
            flags.push(b);
            nv
        };
        let (slat, slon) = streets.vertex(street as usize);
        let length_mm = (distance(lat, lon, f64::from(slat) / 1e7, f64::from(slon) / 1e7) * 1000.0) as i32;
        streets.push_pair(v as i32, street, length_mm, &[], false);
        flags.push(LINK_EDGE_FLAGS);
        flags.push(LINK_EDGE_FLAGS);
        stop_vertex.push(v as i32);
    }
    Linked { streets, flags, stop_vertex }
}

#[cfg(test)]
mod tests {
    use super::*;

    const WALK: i32 = (1 << 15) | (1 << 20); // ALLOWS_PEDESTRIAN | LINKABLE

    /// One straight street from (48.0, 2.0) to (48.0, 2.01), ~745 m, one intermediate point.
    fn street() -> (Snapper, Vec<i32>) {
        let s = Snapper::new(vec![480_000_000, 480_000_000], vec![20_000_000, 20_100_000], vec![0], vec![1],
                             vec![744_890], &[WALK, WALK], vec![0, 2], vec![480_000_000, 20_050_000]).unwrap();
        (s, vec![WALK, WALK])
    }

    #[test]
    fn splits_and_links() {
        let (s, flags) = street();
        // a stop 20 m north of the street's first quarter, one near its start, one far away
        let l = link_stops(s, flags, &[48.00018, 48.00001, 49.0], &[2.0025, 2.00001, 2.0]);
        let st = &l.streets;
        // vertices: 2 base, stop 0, its split, stop 1 (snapped to vertex 0), stop 2 (unlinked)
        assert_eq!(st.n_vertices(), 6);
        assert_eq!(l.stop_vertex, [2, 4, -1]);
        // pairs: the street cut at the split, its second part, link 0, link 1
        assert_eq!(st.n_pairs(), 4);
        let (f0, t0, l0) = st.pair(0);
        let (f1, t1, l1) = st.pair(1);
        assert_eq!((f0, t0, f1, t1), (0, 3, 3, 1));
        assert_eq!(l0 + l1, 744_890);
        assert!(st.pair_geom(0).is_empty() && st.pair_geom(1) == [480_000_000, 20_050_000]);
        assert_eq!(st.pair(2).0, 2);
        assert_eq!(st.pair(2).1, 3);
        assert_eq!(st.pair(3), (4, 0, st.pair(3).2));
        assert_eq!(&l.flags[2..], &[WALK, WALK, LINK_EDGE_FLAGS, LINK_EDGE_FLAGS, LINK_EDGE_FLAGS, LINK_EDGE_FLAGS]);
        // the link's length is the distance to the split point, ~20 m
        assert!((19_500..20_500).contains(&st.pair(2).2), "{}", st.pair(2).2);
    }

    #[test]
    fn haversine() {
        // 0.01 degree of latitude: ~1111 m on R5's sphere
        let d = distance(48.0, 2.0, 48.01, 2.0);
        assert!((d - 1111.3).abs() < 0.2, "{d}");
    }
}
