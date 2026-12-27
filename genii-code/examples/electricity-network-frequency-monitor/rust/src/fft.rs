//! Fast Fourier transform of real signals for power-of-two lengths.
//!
//! A [`Plan`] holds everything that depends only on the length: the bit-reversal permutation and the
//! twiddle factors. A real signal of length `n` is packed into a complex one of length `n/2` and the two
//! interleaved spectra are separated afterwards, which halves the work of a general complex transform.

use std::f64::consts::PI;

pub struct Plan {
    length: usize,
    reversal: Vec<u32>,
    /// `exp(-2πi k / half)` for every stage, stored stage by stage so that each pass reads sequentially.
    stages: Vec<Vec<(f64, f64)>>,
    /// `exp(-2πi k / length)`, used to separate the packed spectra.
    split: Vec<(f64, f64)>,
}

impl Plan {
    /// # Panics
    /// If `length` is not a power of two of at least 2.
    pub fn new(length: usize) -> Self {
        assert!(length.is_power_of_two() && length >= 2, "length must be a power of two");
        let half = length / 2;
        let bits = half.trailing_zeros();
        let reversal = (0..half as u32).map(|i| if bits == 0 { 0 } else { i.reverse_bits() >> (32 - bits) }).collect();
        let twiddle = |k: usize, n: usize| {
            let (sin, cos) = (-2.0 * PI * k as f64 / n as f64).sin_cos();
            (cos, sin)
        };
        let stages = (1..=bits).map(|s| (0..1usize << (s - 1)).map(|k| twiddle(k, 1 << s)).collect()).collect();
        let split = (0..=half / 2).map(|k| twiddle(k, length)).collect();
        Plan { length, reversal, stages, split }
    }

    pub fn len(&self) -> usize {
        self.length
    }

    pub fn is_empty(&self) -> bool {
        false
    }

    /// Adds the squared magnitudes of bins `0..=length/2` of the transform of `signal` to `total`.
    /// `scratch` is reused between calls so that no memory is allocated per transform.
    pub fn accumulate_power(&self, signal: &[f64], scratch: &mut Vec<(f64, f64)>, total: &mut [f64]) {
        let half = self.length / 2;
        assert_eq!(signal.len(), self.length);
        assert_eq!(total.len(), half + 1);
        scratch.clear();
        scratch.extend(self.reversal.iter().map(|&j| (signal[2 * j as usize], signal[2 * j as usize + 1])));
        let z = scratch.as_mut_slice();
        for twiddles in &self.stages {
            let m = twiddles.len();
            for block in z.chunks_exact_mut(2 * m) {
                let (low, high) = block.split_at_mut(m);
                for ((a, b), &(cos, sin)) in low.iter_mut().zip(high.iter_mut()).zip(twiddles) {
                    let t = (b.0 * cos - b.1 * sin, b.0 * sin + b.1 * cos);
                    *b = (a.0 - t.0, a.1 - t.1);
                    *a = (a.0 + t.0, a.1 + t.1);
                }
            }
        }
        let (re, im) = z[0];
        total[0] += (re + im) * (re + im);
        total[half] += (re - im) * (re - im);
        for k in 1..=half / 2 {
            let (a, b) = (z[k], z[half - k]);
            let even = (0.5 * (a.0 + b.0), 0.5 * (a.1 - b.1));
            let odd = (0.5 * (a.1 + b.1), 0.5 * (b.0 - a.0));
            let (cos, sin) = self.split[k];
            let t = (odd.0 * cos - odd.1 * sin, odd.0 * sin + odd.1 * cos);
            let (x, y) = ((even.0 + t.0, even.1 + t.1), (even.0 - t.0, even.1 - t.1));
            total[k] += x.0 * x.0 + x.1 * x.1;
            if k != half - k {
                total[half - k] += y.0 * y.0 + y.1 * y.1;
            }
        }
    }
}

/// Squared magnitudes of the first `n/2 + 1` bins of the transform of a real signal.
pub fn power(signal: &[f64]) -> Vec<f64> {
    let plan = Plan::new(signal.len());
    let mut total = vec![0.0; signal.len() / 2 + 1];
    plan.accumulate_power(signal, &mut Vec::new(), &mut total);
    total
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn impulse_has_a_flat_spectrum() {
        let mut x = vec![0.0; 64];
        x[0] = 1.0;
        for p in power(&x) {
            assert!((p - 1.0).abs() < 1e-12);
        }
    }

    #[test]
    fn matches_the_definition_of_the_transform_for_every_small_length() {
        for n in [2usize, 4, 8, 16, 32, 128] {
            let x: Vec<f64> = (0..n).map(|i| ((i * i) as f64 * 0.37).sin() + 0.1 * i as f64).collect();
            for (k, p) in power(&x).into_iter().enumerate() {
                let (mut re, mut im) = (0.0, 0.0);
                for (i, v) in x.iter().enumerate() {
                    let (s, c) = (-2.0 * PI * (k * i) as f64 / n as f64).sin_cos();
                    re += v * c;
                    im += v * s;
                }
                assert!((p - (re * re + im * im)).abs() < 1e-9 * (1.0 + p), "length {n}, bin {k}");
            }
        }
    }

    #[test]
    #[should_panic(expected = "power of two")]
    fn rejects_other_lengths() {
        power(&[0.0; 12]);
    }
}
