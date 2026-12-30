//! The one-hour city's search (src/idf_transit/onehour.py, ticket #87; not in R5): who conflicts with whom among k cells,
//! one bit a pair, and the loops over it.
//!
//! A bit matrix: k rows of `words(k)` words, cell j of row i the bit j % 64 of its word j / 64. Bits past k are 0.

use std::sync::Mutex;

pub fn words(k: usize) -> usize {
    k.div_ceil(64)
}

/// For each of `rows` (n bytes each): the bit of `cols[j]` is set when its byte is under `t`.
pub fn within(rows: &[u8], n: usize, cols: &[u32], t: u8) -> Vec<u64> {
    assert!(cols.iter().all(|&c| (c as usize) < n));
    let mut out = Vec::with_capacity(rows.len() / n * words(cols.len()));
    for row in rows.chunks_exact(n) {
        for part in cols.chunks(64) {
            let mut under = [0u8; 64];
            for (u, &c) in under.iter_mut().zip(part) {
                *u = (row[c as usize] < t) as u8;
            }
            let mut word = 0;
            for (b, x) in under.as_chunks::<8>().0.iter().enumerate() {
                // eight bytes of 0 or 1 to eight bits, the first the lowest
                word |= (u64::from_le_bytes(*x).wrapping_mul(0x0102_0408_1020_4080) >> 56) << (8 * b);
            }
            out.push(word);
        }
    }
    out
}

/// Hacker's Delight 7-3, bit 0 the lowest: bit j of word i to bit i of word j.
fn transpose(a: &mut [u64; 64]) {
    let (mut j, mut m) = (32, 0x0000_0000_FFFF_FFFFu64);
    while j != 0 {
        let mut k = 0;
        while k < 64 {
            let t = ((a[k] >> j) ^ a[k + j]) & m;
            a[k] ^= t << j;
            a[k + j] ^= t;
            k = (k + j + 1) & !j;
        }
        j >>= 1;
        m ^= m << j;
    }
}

/// "i reaches j in time", every pair, to "i and j conflict": one of them doesn't reach the other. No cell conflicts
/// with itself.
pub fn conflicts(bits: &mut [u64], k: usize) {
    let w = words(k);
    assert_eq!(bits.len(), k * w);
    // the bits of block b that are cells
    let cells = |b: usize| if (b + 1) * 64 <= k { u64::MAX } else { (1 << (k % 64)) - 1 };
    for i in 0..w {
        for j in i..w {
            let (mut a, mut b) = ([0u64; 64], [0u64; 64]);
            (i * 64..k.min((i + 1) * 64)).for_each(|r| a[r % 64] = bits[r * w + j]);
            (j * 64..k.min((j + 1) * 64)).for_each(|r| b[r % 64] = bits[r * w + i]);
            transpose(&mut b);
            (0..64).for_each(|r| a[r] = !(a[r] & b[r]) & cells(j));
            if i == j {
                (0..64).for_each(|r| a[r] &= !(1 << r));
            }
            (i * 64..k.min((i + 1) * 64)).for_each(|r| bits[r * w + j] = a[r % 64]);
            transpose(&mut a);
            (j * 64..k.min((j + 1) * 64)).for_each(|r| bits[r * w + i] = a[r % 64] & cells(i));
        }
    }
}

/// Per cell of `rows`, the sum of `weights` over the cells it conflicts with; 0 for the others. Whole numbers and halves
/// (the populations) add up exactly.
pub fn weigh(bits: &[u64], weights: &[f64], rows: &[bool], threads: usize) -> Vec<f64> {
    let (k, w) = (weights.len(), words(weights.len()));
    assert!(bits.len() == k * w && rows.len() == k);
    // for each eight cells with a weight, the sum of every subset of them
    let tables: Vec<(usize, [f64; 256])> = weights.chunks(8).enumerate().filter(|(_, x)| x.iter().any(|&v| v != 0.0)).map(|(b, x)| {
        let mut t = [0f64; 256];
        for s in 1..256usize {
            t[s] = t[s & (s - 1)] + x.get(s.trailing_zeros() as usize).copied().unwrap_or(0.0);
        }
        (b, t)
    }).collect();
    let mut out = vec![0f64; k];
    let parts: Mutex<Vec<(usize, &mut [f64])>> = Mutex::new(out.chunks_mut(512).enumerate().map(|(c, x)| (c * 512, x)).collect());
    std::thread::scope(|scope| {
        for _ in 0..threads.max(1) {
            scope.spawn(|| loop {
                let Some((first, part)) = parts.lock().unwrap().pop() else { break };
                for (i, x) in (first..).zip(part).filter(|(i, _)| rows[*i]) {
                    let row = &bits[i * w..][..w];
                    *x = tables.iter().map(|(b, t)| t[(row[b / 8] >> (8 * (b % 8))) as u8 as usize]).sum();
                }
            });
        }
    });
    out
}

/// Drops, from the cells whose `score` is over 0.5, the one with the lowest `pop` / `score` (the first of equals), takes
/// its residents off the score of those it conflicts with, and starts again until none is left. `score`: per cell, the
/// residents of the set it conflicts with, 0 outside the set. Returned: the cells dropped, in order.
///
/// A score only goes down (no population is negative): a cell at 0.5 or under is out of it for good.
pub fn peel(bits: &[u64], pop: &[f64], score: &[f64]) -> Vec<u32> {
    const LANES: usize = 8;
    let (k, w) = (pop.len(), words(pop.len()));
    assert!(bits.len() == k * w && score.len() == k);
    let mut out = vec![];
    // the cells still in play, ascending: number, residents, score. Those out since the last packing: a score of 0
    let mut at: Vec<u32> = (0..k as u32).filter(|&i| score[i as usize] > 0.5).collect();
    let mut people: Vec<f64> = at.iter().map(|&i| pop[i as usize]).collect();
    let mut score: Vec<f64> = at.iter().map(|&i| score[i as usize]).collect();
    let mut ratio = vec![0f64; at.len()];
    loop {
        // the lowest ratio, lane by lane (a cell out: infinity), then its first place
        let n = at.len();
        let mut low = [f64::INFINITY; LANES];
        for ((r, s), p) in ratio.chunks_mut(LANES).zip(score.chunks(LANES)).zip(people.chunks(LANES)) {
            for i in 0..r.len() {
                let v = if s[i] > 0.5 { p[i] / s[i] } else { f64::INFINITY };
                r[i] = v;
                low[i] = if v < low[i] { v } else { low[i] };
            }
        }
        let least = low.iter().copied().fold(f64::INFINITY, f64::min);
        if least == f64::INFINITY {
            return out;
        }
        let x = ratio.iter().position(|&r| r == least).unwrap();
        let (cell, residents) = (at[x], people[x]);
        out.push(cell);
        let row = &bits[cell as usize * w..][..w];
        score[x] = 0.0;
        let mut left = 0;
        for (s, &i) in score.iter_mut().zip(&at) {
            *s -= residents * (row[i as usize / 64] >> (i % 64) & 1) as f64;
            left += (*s > 0.5) as usize;
        }
        if (n - left) * 8 > n {
            let mut to = 0;
            for i in 0..n {
                if score[i] > 0.5 {
                    (at[to], people[to], score[to]) = (at[i], people[i], score[i]);
                    to += 1;
                }
            }
            at.truncate(to);
            people.truncate(to);
            score.truncate(to);
            ratio.truncate(to);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::raptor::tests::Rng;

    /// k of n cells, their times both ways, and their conflicts, from the definition.
    fn case(rng: &mut Rng, k: usize) -> (Vec<u8>, usize, Vec<u32>, Vec<bool>) {
        let n = k + rng.next(40) as usize;
        let mut cols: Vec<u32> = (0..n as u32).collect();
        while cols.len() > k {
            cols.remove(rng.next(cols.len() as u64) as usize);
        }
        let most = 61 + rng.next(60);
        let rows: Vec<u8> = (0..k * n).map(|_| rng.next(most) as u8).collect();
        let late = |i: usize, j: usize| rows[i * n + cols[j] as usize] >= 60;
        let conflict = (0..k * k).map(|x| x / k != x % k && (late(x / k, x % k) || late(x % k, x / k))).collect();
        (rows, n, cols, conflict)
    }

    /// `peel`'s definition, cell by cell.
    fn plain(conflict: &[bool], pop: &[f64], mut score: Vec<f64>) -> Vec<u32> {
        let k = pop.len();
        let mut out = vec![];
        loop {
            let mut best: Option<(f64, usize)> = None;
            for i in (0..k).filter(|&i| score[i] > 0.5) {
                let r = pop[i] / score[i];
                if best.is_none_or(|b| r < b.0) {
                    best = Some((r, i));
                }
            }
            let Some((_, x)) = best else { return out };
            out.push(x as u32);
            (0..k).for_each(|i| score[i] -= pop[x] * conflict[x * k + i] as u8 as f64);
            score[x] = 0.0;
        }
    }

    #[test]
    fn the_definitions_cell_by_cell() {
        for seed in 0..200 {
            let mut rng = Rng(seed * 7919 + 1);
            let k = if seed % 5 == 0 { 64 * (1 + rng.next(3) as usize) } else { 1 + rng.next(200) as usize };
            let (rows, n, cols, conflict) = case(&mut rng, k);
            // read a few rows at a time
            let mut bits: Vec<u64> = rows.chunks(n * (1 + rng.next(9) as usize)).flat_map(|r| within(r, n, &cols, 60)).collect();
            conflicts(&mut bits, k);
            assert_eq!(bits.len(), k * words(k));
            let bit = |i: usize, j: usize| bits[i * words(k) + j / 64] >> (j % 64) & 1 == 1;
            assert!((0..k).all(|i| (0..64 * words(k)).all(|j| bit(i, j) == (j < k && conflict[i * k + j]))), "case {seed}: conflicts");
            // few values, so many equal ratios, and cells with nobody
            let pop: Vec<f64> = (0..k).map(|_| rng.next(12) as f64 / 2.0).collect();
            let set: Vec<bool> = (0..k).map(|_| rng.chance(80)).collect();
            let weights: Vec<f64> = (0..k).map(|i| if set[i] { pop[i] } else { 0.0 }).collect();
            let score: Vec<f64> = (0..k).map(|i| if set[i] {
                (0..k).map(|j| weights[j] * conflict[i * k + j] as u8 as f64).sum()
            } else { 0.0 }).collect();
            assert_eq!(weigh(&bits, &weights, &set, 1 + seed as usize % 3), score, "case {seed}: weights");
            assert_eq!(peel(&bits, &pop, &score), plain(&conflict, &pop, score), "case {seed}: peeling");
        }
    }
}
