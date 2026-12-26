//! Power spectral density by Welch's method.

use crate::{fft, positive};
use std::f64::consts::PI;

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
    if segment < 2 || !segment.is_power_of_two() || signal.len() < segment || !positive(rate) {
        return None;
    }
    let (window, energy) = hann(segment);
    let mut density = vec![0.0; segment / 2 + 1];
    let mut buffer = vec![0.0; segment];
    let mut count = 0usize;
    for start in (0..=signal.len() - segment).step_by(segment / 2) {
        let part = &signal[start..start + segment];
        let mean = part.iter().sum::<f64>() / segment as f64;
        for i in 0..segment {
            buffer[i] = (part[i] - mean) * window[i];
        }
        for (total, p) in density.iter_mut().zip(fft::power(&buffer)) {
            *total += p;
        }
        count += 1;
    }
    let scale = 1.0 / (rate * energy * count as f64);
    let last = density.len() - 1;
    for (k, value) in density.iter_mut().enumerate() {
        *value *= if k == 0 || k == last { scale } else { 2.0 * scale };
    }
    Some(density)
}
