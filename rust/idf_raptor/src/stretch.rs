//! A timetable as its lines really run (ticket #65; not in R5): each pattern's gaps and rides multiplied. The live
//! server and the web version correct their timetables with this same code (as_run.py, wasm.rs transit_core).
//!
//! The day is cut into blocks of two hours and a block's trips spread from its middle, so an evening train moves by
//! minutes, not hours, and a line's branches stay in step. A trip pushed out of its block does not run: it becomes a
//! copy of the nearest trip that does (the one before, else the one after), so the trips stay in order. With none
//! left, all the pattern's times are 0, before any rider.

/// Seconds: the blocks' length, and the middle of one of them.
pub const BLOCK_S: f64 = 7200.0;
pub const MIDDLE_S: f64 = 8.5 * 3600.0;

/// Multiplies pattern `p`'s gaps by `gaps[p]` and its rides by `ride[p]`, in place; 1 and 1 leave it as it was. The
/// arrays are `Transit`'s. `no_overtaking` is set again for the patterns changed (R5's rule: no trip leaves a stop
/// before the previous one).
#[allow(clippy::too_many_arguments)]
pub fn stretch(pattern_offsets: &[usize], n_trips: &[usize], time_offsets: &[usize], departures: &mut [i32],
               arrivals: &mut [i32], no_overtaking: &mut [bool], gaps: &[f64], ride: &[f64]) -> Result<(), String> {
    let np = n_trips.len();
    if pattern_offsets.len() != np + 1 || [time_offsets.len(), no_overtaking.len(), gaps.len(), ride.len()] != [np; 4]
        || departures.len() != arrivals.len()
    {
        return Err("stretch: one value per pattern".into());
    }
    for p in 0..np {
        let (g, r, n, len, base) = (gaps[p], ride[p], n_trips[p], pattern_offsets[p + 1] - pattern_offsets[p], time_offsets[p]);
        if (g == 1.0 && r == 1.0) || n == 0 || len == 0 {
            continue;
        }
        let d = departures.get_mut(base..base + n * len).ok_or("stretch: times out of the arrays")?;
        let a = &mut arrivals[base..base + n * len];
        let mut runs = vec![false; n];
        for t in 0..n {
            let start = d[t * len] as f64;
            let middle = MIDDLE_S + ((start - MIDDLE_S) / BLOCK_S).round_ties_even() * BLOCK_S;
            let off = (start - middle) * g;
            runs[t] = off.abs() <= BLOCK_S / 2.0;
            for x in d[t * len..(t + 1) * len].iter_mut().chain(&mut a[t * len..(t + 1) * len]) {
                *x = (middle + off + (*x as f64 - start) * r).max(1.0).round_ties_even() as i32;
            }
        }
        let first = runs.iter().position(|&x| x);
        let mut before = None;
        for t in 0..n {
            if runs[t] {
                before = Some(t);
                continue;
            }
            match before.or(first) {
                Some(k) => {
                    d.copy_within(k * len..(k + 1) * len, t * len);
                    a.copy_within(k * len..(k + 1) * len, t * len);
                }
                None => {
                    d[t * len..(t + 1) * len].fill(0);
                    a[t * len..(t + 1) * len].fill(0);
                }
            }
        }
        no_overtaking[p] = (len..n * len).all(|i| d[i] >= d[i - len]);
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    /// One pattern of two stops, a trip every `gap` seconds from 7:30 to 9:30 (one block), 10 min of ride.
    fn line(gap: i32) -> (Vec<i32>, usize) {
        let starts: Vec<i32> = (27_000..34_200).step_by(gap as usize).collect();
        (starts.iter().flat_map(|&s| [s, s + 600]).collect(), starts.len())
    }

    fn run(gap: i32, g: f64, r: f64) -> (Vec<i32>, Vec<i32>, bool) {
        let (was, n) = line(gap);
        let (mut d, mut a, mut free) = (was.clone(), was.clone(), [true]);
        stretch(&[0, 2], &[n], &[0], &mut d, &mut a, &mut free, &[g], &[r]).unwrap();
        assert_eq!(d, a);
        (was, d, free[0])
    }

    #[test]
    fn untouched_at_one() {
        let (was, d, free) = run(120, 1.0, 1.0);
        assert!(was == d && free);
    }

    #[test]
    fn gaps_and_rides_grow_in_order() {
        let (was, d, free) = run(120, 1.5, 1.1);
        assert!(free);
        assert!(d.chunks(2).all(|t| t[1] - t[0] == 660));
        let mut starts: Vec<i32> = d.chunks(2).map(|t| t[0]).collect();
        assert!(starts.windows(2).all(|w| w[1] - w[0] == 180 || w[1] == w[0]));  // a longer gap, or a copy
        starts.dedup();
        assert!((starts.len() as f64 - was.len() as f64 / 2.0 / 1.5).abs() <= 1.0);
        assert!(starts.iter().all(|&s| (27_000..=34_200).contains(&s)));
    }

    #[test]
    fn a_trip_alone_pushed_out_never_leaves() {
        let (mut d, mut a, mut free) = (vec![27_010, 27_610], vec![27_010, 27_610], [true]);
        stretch(&[0, 2], &[1], &[0], &mut d, &mut a, &mut free, &[1.2], &[1.0]).unwrap();
        assert_eq!((d, a), (vec![0, 0], vec![0, 0]));
    }

    #[test]
    fn sizes_are_checked() {
        assert!(stretch(&[0, 2], &[1], &[0], &mut [1, 2], &mut [1, 2], &mut [true], &[], &[1.0]).is_err());
        assert!(stretch(&[0, 2], &[2], &[0], &mut [1, 2], &mut [1, 2], &mut [true], &[2.0], &[1.0]).is_err());
    }
}
