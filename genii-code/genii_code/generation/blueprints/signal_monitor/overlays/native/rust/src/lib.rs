//! Numerical kernel for power-system frequency data.
//!
//! Missing samples are represented as NaN throughout. The Python package calls these functions through
//! the C interface in [`ffi`]; a NumPy implementation of the same definitions lives in
//! `python/src/gridfreq/kernels/reference.py` and the two are compared in the test suite.

pub mod envelope;
pub mod ffi;
pub mod fft;
pub mod filters;
pub mod rocof;
pub mod spectrum;

/// True for a usable positive parameter; false for zero, negative values and NaN.
pub(crate) fn positive(value: f64) -> bool {
    value > 0.0
}
