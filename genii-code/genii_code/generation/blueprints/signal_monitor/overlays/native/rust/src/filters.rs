//! Filters that tolerate missing samples.

use crate::positive;
use std::f64::consts::PI;

/// Scales a median absolute deviation to the standard deviation of a normal distribution.
const MAD_TO_SIGMA: f64 = 1.482_602_218_505_602;

fn median_of_sorted(sorted: &[f64]) -> f64 {
    let n = sorted.len();
    if n % 2 == 1 {
        sorted[n / 2]
    } else {
        0.5 * (sorted[n / 2 - 1] + sorted[n / 2])
    }
}

/// Hampel filter: a sample further than `sigmas` robust deviations from the median of its window is
/// replaced by that median. `floor` is the smallest deviation treated as noise, so a constant signal
/// does not turn every digitisation step into an outlier.
///
/// Returns the cleaned signal and a mask of replaced samples. Missing samples stay missing.
pub fn hampel(signal: &[f64], half_window: usize, sigmas: f64, floor: f64) -> (Vec<f64>, Vec<bool>) {
    let n = signal.len();
    let mut cleaned = signal.to_vec();
    let mut replaced = vec![false; n];
    let mut sorted: Vec<f64> = Vec::with_capacity(2 * half_window + 1);
    let mut deviations: Vec<f64> = Vec::with_capacity(2 * half_window + 1);
    let insert = |sorted: &mut Vec<f64>, v: f64| {
        if v.is_finite() {
            let at = sorted.partition_point(|x| *x < v);
            sorted.insert(at, v);
        }
    };
    for v in signal.iter().take(half_window) {
        insert(&mut sorted, *v);
    }
    for i in 0..n {
        if i + half_window < n {
            insert(&mut sorted, signal[i + half_window]);
        }
        if i > half_window {
            let old = signal[i - half_window - 1];
            if old.is_finite() {
                let at = sorted.partition_point(|x| *x < old);
                sorted.remove(at);
            }
        }
        let value = signal[i];
        if !value.is_finite() || sorted.len() < 3 {
            continue;
        }
        let median = median_of_sorted(&sorted);
        deviations.clear();
        deviations.extend(sorted.iter().map(|x| (x - median).abs()));
        deviations.sort_unstable_by(f64::total_cmp);
        let sigma = (MAD_TO_SIGMA * median_of_sorted(&deviations)).max(floor);
        if (value - median).abs() > sigmas * sigma {
            cleaned[i] = median;
            replaced[i] = true;
        }
    }
    (cleaned, replaced)
}

/// Coefficients of a low-pass filter: ideal response shaped by a Blackman window, unit gain at 0 Hz.
pub fn lowpass_taps(rate: f64, cutoff: f64, half_length: usize) -> Vec<f64> {
    let length = 2 * half_length + 1;
    let ratio = 2.0 * cutoff / rate;
    let mut taps: Vec<f64> = (0..length)
        .map(|i| {
            let t = i as f64 - half_length as f64;
            let ideal = if t == 0.0 { ratio } else { (PI * ratio * t).sin() / (PI * t) };
            let phase = 2.0 * PI * i as f64 / (length - 1).max(1) as f64;
            ideal * (0.42 - 0.5 * phase.cos() + 0.08 * (2.0 * phase).cos())
        })
        .collect();
    let sum: f64 = taps.iter().sum();
    taps.iter_mut().for_each(|t| *t /= sum);
    taps
}

/// Zero-phase low-pass filter. Near gaps and at the ends the weights of the samples that exist are
/// renormalised; where they carry less than half of the total weight the result is missing.
pub fn lowpass(signal: &[f64], rate: f64, cutoff: f64, half_length: usize) -> Option<Vec<f64>> {
    if !positive(rate) || !positive(cutoff) || cutoff >= rate / 2.0 || half_length == 0 {
        return None;
    }
    let taps = lowpass_taps(rate, cutoff, half_length);
    let n = signal.len();
    let complete = signal.iter().all(|v| v.is_finite());
    let mut out = vec![f64::NAN; n];
    for (i, slot) in out.iter_mut().enumerate() {
        if complete && i >= half_length && i + half_length < n {
            let window = &signal[i - half_length..=i + half_length];
            *slot = window.iter().zip(&taps).map(|(v, t)| v * t).sum();
            continue;
        }
        let (mut total, mut weight) = (0.0, 0.0);
        let first = i.saturating_sub(half_length);
        let last = (i + half_length).min(n - 1);
        for j in first..=last {
            if signal[j].is_finite() {
                let tap = taps[j + half_length - i];
                total += tap * signal[j];
                weight += tap;
            }
        }
        if weight >= 0.5 {
            *slot = total / weight;
        }
    }
    Some(out)
}
