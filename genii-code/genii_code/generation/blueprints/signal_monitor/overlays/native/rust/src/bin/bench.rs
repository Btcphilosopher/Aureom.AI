//! Timings of the kernel, as JSON on stdout. Run with `cargo run --release --bin bench`.
//!
//! Each figure is the median of repeated runs on the same input: one day of 10 Hz data.

use gridfreq_kernel::{envelope::envelope, filters, rocof::rocof, spectrum::welch};
use std::hint::black_box;
use std::time::Instant;

fn measure(name: &str, samples: usize, mut body: impl FnMut()) -> String {
    body();
    let budget = Instant::now();
    let mut times = Vec::new();
    while times.len() < 5 || (budget.elapsed().as_secs_f64() < 1.0 && times.len() < 200) {
        let start = Instant::now();
        body();
        times.push(start.elapsed().as_secs_f64());
    }
    times.sort_by(f64::total_cmp);
    let median = times[times.len() / 2];
    format!(
        "{{\"name\":\"{name}\",\"seconds\":{median:.9},\"runs\":{},\"samples_per_second\":{:.0}}}",
        times.len(),
        samples as f64 / median
    )
}

fn main() {
    let rate = 10.0;
    let n = 864_000;
    let mut state = 0x9E37_79B9_7F4A_7C15u64;
    let signal: Vec<f64> = (0..n)
        .map(|i| {
            state ^= state << 13;
            state ^= state >> 7;
            state ^= state << 17;
            let noise = (state >> 11) as f64 / (1u64 << 53) as f64 - 0.5;
            @{nominal} + 0.03 * (i as f64 * 0.31).sin() + 0.01 * noise
        })
        .collect();
    let results = [
        measure("welch_day_segment_8192", n, || {
            black_box(welch(black_box(&signal), rate, 8192));
        }),
        measure("hampel_day_window_21", n, || {
            black_box(filters::hampel(black_box(&signal), 10, 6.0, 0.001));
        }),
        measure("lowpass_day_taps_41", n, || {
            black_box(filters::lowpass(black_box(&signal), rate, 1.0, 20));
        }),
        measure("rocof_day_window_10", n, || {
            black_box(rocof(black_box(&signal), rate, 10));
        }),
        measure("envelope_day_1000", n, || {
            black_box(envelope(black_box(&signal), 1000));
        }),
    ];
    println!("{{\"benchmarks\":[{}]}}", results.join(","));
}
