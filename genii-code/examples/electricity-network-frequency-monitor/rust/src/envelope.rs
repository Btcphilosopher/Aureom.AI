//! Reduction of long series for charts.

/// Minimum, maximum and mean of `buckets` equal parts of the signal, so that a chart of a year of data
/// still shows every excursion. A bucket without data is NaN in all three.
pub fn envelope(signal: &[f64], buckets: usize) -> (Vec<f64>, Vec<f64>, Vec<f64>) {
    let n = signal.len();
    let (mut low, mut high, mut mean) = (vec![f64::NAN; buckets], vec![f64::NAN; buckets], vec![f64::NAN; buckets]);
    for b in 0..buckets {
        let (start, end) = (b * n / buckets, (b + 1) * n / buckets);
        let (mut lo, mut hi, mut sum, mut count) = (f64::INFINITY, f64::NEG_INFINITY, 0.0, 0usize);
        for v in signal[start..end].iter().filter(|v| v.is_finite()) {
            lo = lo.min(*v);
            hi = hi.max(*v);
            sum += v;
            count += 1;
        }
        if count > 0 {
            low[b] = lo;
            high[b] = hi;
            mean[b] = sum / count as f64;
        }
    }
    (low, high, mean)
}
