//! The parallel spectrum must not depend on how many threads computed it.

use gridfreq_kernel::spectrum::welch_with_threads;

#[test]
fn result_is_identical_for_any_number_of_threads() {
    let signal: Vec<f64> = (0..50_000).map(|i| @{nominal} + 0.02 * (i as f64 * 0.7).sin() + 0.001 * ((i * 7919) % 101) as f64).collect();
    let one = welch_with_threads(&signal, 10.0, 512, 1).unwrap();
    for threads in [2, 3, 8] {
        assert_eq!(one, welch_with_threads(&signal, 10.0, 512, threads).unwrap(), "{threads} threads");
    }
}
