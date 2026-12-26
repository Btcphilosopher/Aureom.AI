//! Rate of change of frequency.

use crate::positive;

/// Least-squares slope over a centred window of `window` samples, in units per second.
/// The result is missing where the window is incomplete or contains a missing sample.
pub fn rocof(signal: &[f64], rate: f64, window: usize) -> Option<Vec<f64>> {
    if window < 2 || !positive(rate) {
        return None;
    }
    let n = signal.len();
    let mut out = vec![f64::NAN; n];
    let centre = (window - 1) as f64 / 2.0;
    let offsets: Vec<f64> = (0..window).map(|j| j as f64 - centre).collect();
    let norm = rate / offsets.iter().map(|t| t * t).sum::<f64>();
    for (start, part) in signal.windows(window).enumerate() {
        // NaN in the window propagates into the slope, which is exactly the meaning wanted here.
        let slope: f64 = part.iter().zip(&offsets).map(|(v, t)| v * t).sum();
        out[start + (window - 1) / 2] = slope * norm;
    }
    Some(out)
}
