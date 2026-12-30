//! Walking transfers between stops: R5's `TransferFinder.findTransfers` (R5 v7.5, transfers from OSM only, as r5py
//! builds networks).
//!
//! From each linked stop, R5's walk search by distance from the stop's vertex, limited to 1 km
//! (`TRANSFER_DISTANCE_LIMIT_METERS`; the search of `streets::Search`, two link edges never in a row). The stops
//! reached, the source stop left out, then only the closest stop of each pattern through them
//! (`retainClosestStopsOnPatterns`: a stop is kept if it is the closest one of at least one of its patterns).
//!
//! Between stops equally far on a pattern, the first one met stays, so the order R5 meets them decides: the order of
//! a Trove map (`trove::TroveIntIntMap`) filled in the order of another (`stopForStreetVertex`, sized for every
//! stop), the source stop put in when a walk leads back to it, then removed. Reproduced here: it decides one transfer
//! in ~630k on the L15 South and GPE 2027 networks. Each stop's transfers come out sorted by target stop (R5's own
//! order follows the map; the bundle sorts them anyway).

use super::trove::TroveIntIntMap;
use crate::streets::{Search, WalkGraph};
use std::collections::HashMap;
use std::sync::atomic::{AtomicUsize, Ordering};

/// R5's `TransitLayer.TRANSFER_DISTANCE_LIMIT_METERS`, in mm.
pub const TRANSFER_DISTANCE_LIMIT_MM: i32 = 1_000_000;

/// The transfers out of each stop as CSR: offsets (two entries per transfer) and (target stop, distance mm) packed.
/// `stop_vertex`: each stop's street vertex (-1: not linked); `patterns_for_stop` as `Timetable::patterns_for_stop`.
pub fn find_transfers(
    g: &WalkGraph,
    stop_vertex: &[i32],
    pattern_offsets: &[usize],
    patterns: &[u32],
    limit_mm: i32,
) -> (Vec<usize>, Vec<i32>) {
    let n_stops = stop_vertex.len();
    let mut vertex_stop: HashMap<i32, u32> = HashMap::with_capacity(n_stops);
    for (s, &v) in stop_vertex.iter().enumerate() {
        if v >= 0 {
            vertex_stop.insert(v, s as u32);
        }
    }
    // stopForStreetVertex (TransitLayer.rebuildTransientIndexes): each stop put under its vertex, in stop order;
    // getReachedStops meets the stops in its iteration order
    let mut by_vertex = TroveIntIntMap::with_capacity(n_stops as i32, 0.5);
    for (s, &v) in stop_vertex.iter().enumerate() {
        by_vertex.put(v, s as i32);
    }
    let mut rank = vec![u32::MAX; n_stops];
    for (r, (v, s)) in by_vertex.entries().enumerate() {
        if v != -1 {
            rank[s as usize] = r as u32;
        }
    }
    let rank = &rank;
    let threads = std::thread::available_parallelism().map_or(1, |n| n.get()).min(8).min(n_stops.max(1));
    let next = AtomicUsize::new(0);
    const CHUNK: usize = 64;
    let mut parts: Vec<(usize, Vec<Vec<(i32, i32)>>)> = std::thread::scope(|scope| {
        let handles: Vec<_> = (0..threads)
            .map(|_| {
                scope.spawn(|| {
                    let mut search = Search::new(g.n_vertices());
                    let mut done = Vec::new();
                    loop {
                        let start = next.fetch_add(CHUNK, Ordering::Relaxed);
                        if start >= n_stops {
                            break;
                        }
                        let lists = (start..(start + CHUNK).min(n_stops))
                            .map(|s| transfers_from(g, &mut search, s, stop_vertex, &vertex_stop, rank, pattern_offsets, patterns, limit_mm))
                            .collect();
                        done.push((start, lists));
                    }
                    done
                })
            })
            .collect();
        handles.into_iter().flat_map(|h| h.join().unwrap()).collect()
    });
    parts.sort_unstable_by_key(|p| p.0);
    let mut offsets = Vec::with_capacity(n_stops + 1);
    let mut packed = Vec::new();
    offsets.push(0);
    for (_, lists) in parts {
        for l in lists {
            for (to, mm) in l {
                packed.push(to);
                packed.push(mm);
            }
            offsets.push(packed.len());
        }
    }
    (offsets, packed)
}

#[allow(clippy::too_many_arguments)]
fn transfers_from(
    g: &WalkGraph,
    search: &mut Search,
    source: usize,
    stop_vertex: &[i32],
    vertex_stop: &HashMap<i32, u32>,
    rank: &[u32],
    pattern_offsets: &[usize],
    patterns: &[u32],
    limit_mm: i32,
) -> Vec<(i32, i32)> {
    let v = stop_vertex[source];
    if v < 0 || v as usize >= g.n_vertices() {
        return Vec::new();
    }
    // getReachedStops: the reached stops put into a fresh map in stopForStreetVertex's order (the source too, when a
    // walk leads back to it), then the source stop removed
    let mut reached: Vec<(u32, i32)> = search
        .run(g, v as usize, limit_mm)
        .into_iter()
        .filter_map(|(vertex, d)| vertex_stop.get(&vertex).map(|&s| (s, d)))
        .collect();
    reached.sort_unstable_by_key(|&(s, _)| rank[s as usize]);
    let mut map = TroveIntIntMap::new();
    for &(s, d) in &reached {
        map.put(s as i32, d);
    }
    map.remove(source as i32);
    // retainClosestStopsOnPatterns: the first strictly closest stop of each pattern, in the map's order
    let mut best: HashMap<u32, (u32, i32)> = HashMap::new();
    for (s, d) in map.entries() {
        let s = s as u32;
        for &p in &patterns[pattern_offsets[s as usize]..pattern_offsets[s as usize + 1]] {
            match best.get(&p) {
                Some(&(_, bd)) if bd <= d => {}
                _ => {
                    best.insert(p, (s, d));
                }
            }
        }
    }
    let keep: std::collections::HashSet<u32> = best.values().map(|&(s, _)| s).collect();
    let mut out: Vec<(i32, i32)> = map.entries().filter(|(s, _)| keep.contains(&(*s as u32))).collect();
    out.sort_unstable();
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    const WALK: i32 = 1 << 15;
    const LINK: i32 = 1 << 14;

    #[test]
    fn closest_stop_of_each_pattern() {
        // a street 0-1-2-3 (300 m each); stops 0..3 hang off vertices 0..3 by 10 m links (stop vertices 4..7)
        let mut from = vec![0, 1, 2];
        let mut to = vec![1, 2, 3];
        let mut len = vec![300_000, 300_000, 300_000];
        let mut flags = vec![WALK; 6];
        for s in 0..4 {
            from.push(4 + s);
            to.push(s);
            len.push(10_000);
            flags.extend([WALK | LINK, WALK | LINK]);
        }
        let g = WalkGraph::new(&from, &to, &len, &flags, 8).unwrap();
        // pattern 0 serves stops 1, 2, 3; pattern 1 serves stop 3 only
        let pattern_offsets = [0, 0, 1, 2, 4];
        let patterns = [0, 0, 0, 1];
        let (off, packed) = find_transfers(&g, &[4, 5, 6, 7], &pattern_offsets, &patterns, TRANSFER_DISTANCE_LIMIT_MM);
        // from stop 0: stop 1 (closest on pattern 0) and stop 3 (only stop of pattern 1), stop 2 dropped
        assert_eq!(&packed[off[0]..off[1]], &[1, 320_000, 3, 920_000]);
        // from stop 3: stop 2 is the closest on pattern 0; nothing else serves pattern 1
        assert_eq!(&packed[off[3]..off[4]], &[2, 320_000]);
    }
}
