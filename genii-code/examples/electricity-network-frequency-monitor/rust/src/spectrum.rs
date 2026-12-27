//! Power spectral density by Welch's method.

use crate::fft::Plan;
use crate::positive;
use std::f64::consts::PI;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::thread;

/// Segments summed together before the partial sums are combined. Fixing this number, rather than
/// dividing the work by the number of threads, makes the result identical on every machine.
const BATCH: usize = 16;

/// Below this many samples starting threads costs more than it saves.
const PARALLEL_THRESHOLD: usize = 200_000;

/// Periodic Hann window and the sum of its squares.
pub(crate) fn hann(n: usize) -> (Vec<f64>, f64) {
    let window: Vec<f64> = (0..n).map(|i| 0.5 - 0.5 * (2.0 * PI * i as f64 / n as f64).cos()).collect();
    let energy = window.iter().map(|w| w * w).sum();
    (window, energy)
}

/// One-sided density in units²/Hz: Hann window, 50 % overlap, mean removed from every segment.
///
/// `signal` must be finite; `segment` must be a power of two no longer than the signal.
/// Returns `None` when these conditions do not hold.
pub fn welch(signal: &[f64], rate: f64, segment: usize) -> Option<Vec<f64>> {
    let threads = thread::available_parallelism().map_or(1, |n| n.get());
    welch_with_threads(signal, rate, segment, if signal.len() < PARALLEL_THRESHOLD { 1 } else { threads })
}

/// [`welch`] with an explicit number of threads. The result does not depend on it.
pub fn welch_with_threads(signal: &[f64], rate: f64, segment: usize, threads: usize) -> Option<Vec<f64>> {
    if segment < 2 || !segment.is_power_of_two() || signal.len() < segment || !positive(rate) {
        return None;
    }
    let (window, energy) = hann(segment);
    let plan = Plan::new(segment);
    let step = segment / 2;
    let count = (signal.len() - segment) / step + 1;
    let batches = count.div_ceil(BATCH);

    let sum_batch = |batch: usize, buffer: &mut [f64], scratch: &mut Vec<(f64, f64)>| {
        let mut total = vec![0.0; step + 1];
        for index in batch * BATCH..((batch + 1) * BATCH).min(count) {
            let part = &signal[index * step..index * step + segment];
            let mean = part.iter().sum::<f64>() / segment as f64;
            for ((slot, value), weight) in buffer.iter_mut().zip(part).zip(&window) {
                *slot = (value - mean) * weight;
            }
            plan.accumulate_power(buffer, scratch, &mut total);
        }
        total
    };

    let mut partial: Vec<(usize, Vec<f64>)> = if threads <= 1 || batches <= 1 {
        let (mut buffer, mut scratch) = (vec![0.0; segment], Vec::new());
        (0..batches).map(|b| (b, sum_batch(b, &mut buffer, &mut scratch))).collect()
    } else {
        let next = AtomicUsize::new(0);
        thread::scope(|scope| {
            let workers: Vec<_> = (0..threads.min(batches))
                .map(|_| {
                    scope.spawn(|| {
                        let (mut buffer, mut scratch, mut done) = (vec![0.0; segment], Vec::new(), Vec::new());
                        loop {
                            let batch = next.fetch_add(1, Ordering::Relaxed);
                            if batch >= batches {
                                return done;
                            }
                            done.push((batch, sum_batch(batch, &mut buffer, &mut scratch)));
                        }
                    })
                })
                .collect();
            workers.into_iter().flat_map(|w| w.join().expect("worker panicked")).collect()
        })
    };
    partial.sort_unstable_by_key(|(batch, _)| *batch);

    let mut density = vec![0.0; step + 1];
    for (_, part) in &partial {
        for (total, p) in density.iter_mut().zip(part) {
            *total += p;
        }
    }
    let scale = 1.0 / (rate * energy * count as f64);
    for (k, value) in density.iter_mut().enumerate() {
        *value *= if k == 0 || k == step { scale } else { 2.0 * scale };
    }
    Some(density)
}
