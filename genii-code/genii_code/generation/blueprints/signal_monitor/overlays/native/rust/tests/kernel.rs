//! Behaviour of the kernel on signals whose correct answer is known in closed form.

use gridfreq_kernel::{envelope::envelope, ffi, filters, rocof::rocof, spectrum::welch};
use std::f64::consts::PI;

fn tone(n: usize, rate: f64, frequency: f64, amplitude: f64) -> Vec<f64> {
    (0..n).map(|i| @{nominal} + amplitude * (2.0 * PI * frequency * i as f64 / rate).sin()).collect()
}

#[test]
fn welch_puts_the_power_of_a_tone_at_its_frequency() {
    let (rate, segment) = (10.0, 1024);
    let frequency = 51.0 * rate / segment as f64;
    let density = welch(&tone(20_000, rate, frequency, 0.05), rate, segment).unwrap();
    let peak = (0..density.len()).max_by(|a, b| density[*a].total_cmp(&density[*b])).unwrap();
    assert_eq!(peak, 51);
    // The integral over the peak is the mean square of a sine, amplitude² / 2.
    let power: f64 = density[45..58].iter().sum::<f64>() * rate / segment as f64;
    assert!((power - 0.05f64.powi(2) / 2.0).abs() < 1e-7, "power {power}");
}

#[test]
fn welch_density_integrates_to_the_variance() {
    let mut state = 7u64;
    let noise: Vec<f64> = (0..100_000)
        .map(|_| {
            state = state.wrapping_mul(6_364_136_223_846_793_005).wrapping_add(1_442_695_040_888_963_407);
            (state >> 11) as f64 / (1u64 << 53) as f64 - 0.5
        })
        .collect();
    let mean = noise.iter().sum::<f64>() / noise.len() as f64;
    let variance = noise.iter().map(|v| (v - mean).powi(2)).sum::<f64>() / noise.len() as f64;
    let integral: f64 = welch(&noise, 50.0, 512).unwrap().iter().sum::<f64>() * 50.0 / 512.0;
    assert!((integral / variance - 1.0).abs() < 0.01, "{integral} vs {variance}");
}

#[test]
fn welch_rejects_impossible_requests() {
    assert!(welch(&[0.0; 100], 10.0, 100).is_none(), "not a power of two");
    assert!(welch(&[0.0; 100], 10.0, 128).is_none(), "longer than the signal");
    assert!(welch(&[0.0; 100], 0.0, 64).is_none(), "no sampling rate");
}

#[test]
fn hampel_removes_spikes_and_keeps_everything_else() {
    let mut signal = tone(500, 10.0, 0.05, 0.1);
    let original = signal.clone();
    signal[100] += 0.8;
    signal[300] -= 0.5;
    signal[200] = f64::NAN;
    let (cleaned, replaced) = filters::hampel(&signal, 10, 6.0, 0.001);
    assert_eq!(replaced.iter().filter(|r| **r).count(), 2);
    assert!(replaced[100] && replaced[300]);
    assert!((cleaned[100] - original[100]).abs() < 0.03);
    assert!(cleaned[200].is_nan(), "a missing sample is not invented");
    assert_eq!(cleaned[50], signal[50]);
}

#[test]
fn hampel_leaves_a_constant_signal_alone() {
    let mut signal = vec![@{nominal}; 100];
    signal[40] += 0.001;
    assert!(filters::hampel(&signal, 5, 6.0, 0.001).1.iter().all(|r| !r));
}

#[test]
fn lowpass_keeps_slow_and_removes_fast_variation() {
    let slow = tone(2000, 10.0, 0.02, 0.1);
    let mixed: Vec<f64> = slow.iter().enumerate().map(|(i, v)| v + 0.05 * (2.0 * PI * 3.0 * i as f64 / 10.0).sin()).collect();
    let filtered = filters::lowpass(&mixed, 10.0, 1.0, 20).unwrap();
    for i in 50..1950 {
        assert!((filtered[i] - slow[i]).abs() < 1e-3, "sample {i}: {} vs {}", filtered[i], slow[i]);
    }
}

#[test]
fn lowpass_bridges_short_gaps_and_leaves_long_ones_missing() {
    let mut signal = vec![@{nominal}; 200];
    signal[80..82].fill(f64::NAN);
    signal[120..150].fill(f64::NAN);
    let filtered = filters::lowpass(&signal, 10.0, 1.0, 10).unwrap();
    assert!(filtered[135].is_nan(), "nothing is known in the middle of a long gap");
    for (i, v) in filtered.iter().enumerate().filter(|(i, _)| !(118..152).contains(i)) {
        assert!((v - @{nominal}).abs() < 1e-9, "sample {i}: {v}");
    }
}

#[test]
fn rocof_of_a_ramp_is_its_slope() {
    let ramp: Vec<f64> = (0..100).map(|i| @{nominal} - 0.4 * i as f64 / 10.0).collect();
    let slope = rocof(&ramp, 10.0, 5).unwrap();
    assert!(slope[0].is_nan() && slope[1].is_nan() && slope[99].is_nan());
    for v in &slope[2..98] {
        assert!((v + 0.4).abs() < 1e-9);
    }
}

#[test]
fn envelope_never_hides_an_excursion() {
    let mut signal = vec![@{nominal}; 10_000];
    signal[7_777] = @{nominal} - 0.6;
    signal[..500].fill(f64::NAN);
    let (low, high, mean) = envelope(&signal, 20);
    assert_eq!(low[15], @{nominal} - 0.6);
    assert!(low[0].is_nan() && high[0].is_nan() && mean[0].is_nan());
    assert_eq!(high[1], @{nominal});
}

#[test]
fn c_interface_reports_errors_instead_of_crashing() {
    let signal = [@{nominal}; 64];
    let mut out = [0.0; 33];
    unsafe {
        assert_eq!(ffi::gf_welch(std::ptr::null(), 64, 10.0, 64, out.as_mut_ptr()), ffi::NULL_POINTER);
        assert_eq!(ffi::gf_welch(signal.as_ptr(), 64, 10.0, 63, out.as_mut_ptr()), ffi::INVALID_ARGUMENT);
        assert_eq!(ffi::gf_welch(signal.as_ptr(), 64, 10.0, 64, out.as_mut_ptr()), ffi::OK);
    }
}
