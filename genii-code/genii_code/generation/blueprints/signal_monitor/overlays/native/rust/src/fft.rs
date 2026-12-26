//! Fast Fourier transform for power-of-two lengths.

use std::f64::consts::PI;

/// In-place forward transform of `re + i*im` (iterative radix-2, decimation in time).
///
/// # Panics
/// If the slices differ in length or the length is not a power of two.
pub fn fft(re: &mut [f64], im: &mut [f64]) {
    let n = re.len();
    assert_eq!(n, im.len(), "real and imaginary parts differ in length");
    assert!(n.is_power_of_two(), "length must be a power of two");
    if n == 1 {
        return;
    }
    let shift = usize::BITS - n.trailing_zeros();
    for i in 0..n {
        let j = i.reverse_bits() >> shift;
        if i < j {
            re.swap(i, j);
            im.swap(i, j);
        }
    }
    let mut len = 2;
    while len <= n {
        let half = len / 2;
        for start in (0..n).step_by(len) {
            for k in 0..half {
                let (sin, cos) = (-2.0 * PI * k as f64 / len as f64).sin_cos();
                let (a, b) = (start + k, start + k + half);
                let tr = re[b] * cos - im[b] * sin;
                let ti = re[b] * sin + im[b] * cos;
                re[b] = re[a] - tr;
                im[b] = im[a] - ti;
                re[a] += tr;
                im[a] += ti;
            }
        }
        len *= 2;
    }
}

/// Squared magnitudes of the first `n/2 + 1` bins of the transform of a real signal.
pub fn power(signal: &[f64]) -> Vec<f64> {
    let mut re = signal.to_vec();
    let mut im = vec![0.0; signal.len()];
    fft(&mut re, &mut im);
    (0..=signal.len() / 2).map(|k| re[k] * re[k] + im[k] * im[k]).collect()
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
    fn matches_the_definition_of_the_transform() {
        let n = 32;
        let x: Vec<f64> = (0..n).map(|i| ((i * i) as f64 * 0.37).sin() + 0.1 * i as f64).collect();
        for (k, p) in power(&x).into_iter().enumerate() {
            let (mut re, mut im) = (0.0, 0.0);
            for (i, v) in x.iter().enumerate() {
                let (s, c) = (-2.0 * PI * (k * i) as f64 / n as f64).sin_cos();
                re += v * c;
                im += v * s;
            }
            assert!((p - (re * re + im * im)).abs() < 1e-9 * (1.0 + p), "bin {k}");
        }
    }

    #[test]
    #[should_panic(expected = "power of two")]
    fn rejects_other_lengths() {
        power(&[0.0; 12]);
    }
}
