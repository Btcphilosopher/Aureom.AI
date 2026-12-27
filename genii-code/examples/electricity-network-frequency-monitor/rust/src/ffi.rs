//! C interface used by the Python package.
//!
//! Every function returns 0 on success and a negative code otherwise. Pointers must reference at least
//! the documented number of elements; null pointers are rejected. A panic never crosses the boundary.

use crate::{envelope, filters, rocof, spectrum};
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::slice::{from_raw_parts, from_raw_parts_mut};

pub const OK: i32 = 0;
pub const NULL_POINTER: i32 = -1;
pub const INVALID_ARGUMENT: i32 = -2;
pub const PANICKED: i32 = -3;

fn guarded(body: impl FnOnce() -> i32) -> i32 {
    catch_unwind(AssertUnwindSafe(body)).unwrap_or(PANICKED)
}

/// Version of this interface. The Python side refuses a library with a different one.
#[no_mangle]
pub extern "C" fn gf_abi_version() -> u32 {
    1
}

/// Welch density. `out` holds `segment / 2 + 1` values.
///
/// # Safety
/// `signal` must point to `n` readable values and `out` to `segment / 2 + 1` writable ones.
#[no_mangle]
pub unsafe extern "C" fn gf_welch(signal: *const f64, n: usize, rate: f64, segment: usize, out: *mut f64) -> i32 {
    if signal.is_null() || out.is_null() {
        return NULL_POINTER;
    }
    guarded(|| match spectrum::welch(from_raw_parts(signal, n), rate, segment) {
        Some(density) => {
            from_raw_parts_mut(out, density.len()).copy_from_slice(&density);
            OK
        }
        None => INVALID_ARGUMENT,
    })
}

/// Hampel filter. `replaced` receives 1 for every sample that was replaced.
///
/// # Safety
/// `signal` must point to `n` readable values, `out` and `replaced` to `n` writable ones.
#[no_mangle]
pub unsafe extern "C" fn gf_hampel(
    signal: *const f64, n: usize, half_window: usize, sigmas: f64, floor: f64, out: *mut f64, replaced: *mut u8,
) -> i32 {
    if signal.is_null() || out.is_null() || replaced.is_null() {
        return NULL_POINTER;
    }
    guarded(|| {
        let (cleaned, mask) = filters::hampel(from_raw_parts(signal, n), half_window, sigmas, floor);
        from_raw_parts_mut(out, n).copy_from_slice(&cleaned);
        for (slot, hit) in from_raw_parts_mut(replaced, n).iter_mut().zip(mask) {
            *slot = hit as u8;
        }
        OK
    })
}

/// Zero-phase low-pass filter.
///
/// # Safety
/// `signal` must point to `n` readable values and `out` to `n` writable ones.
#[no_mangle]
pub unsafe extern "C" fn gf_lowpass(
    signal: *const f64, n: usize, rate: f64, cutoff: f64, half_length: usize, out: *mut f64,
) -> i32 {
    if signal.is_null() || out.is_null() {
        return NULL_POINTER;
    }
    guarded(|| match filters::lowpass(from_raw_parts(signal, n), rate, cutoff, half_length) {
        Some(filtered) => {
            from_raw_parts_mut(out, n).copy_from_slice(&filtered);
            OK
        }
        None => INVALID_ARGUMENT,
    })
}

/// Rate of change.
///
/// # Safety
/// `signal` must point to `n` readable values and `out` to `n` writable ones.
#[no_mangle]
pub unsafe extern "C" fn gf_rocof(signal: *const f64, n: usize, rate: f64, window: usize, out: *mut f64) -> i32 {
    if signal.is_null() || out.is_null() {
        return NULL_POINTER;
    }
    guarded(|| match rocof::rocof(from_raw_parts(signal, n), rate, window) {
        Some(slope) => {
            from_raw_parts_mut(out, n).copy_from_slice(&slope);
            OK
        }
        None => INVALID_ARGUMENT,
    })
}

/// Chart envelope: minimum, maximum and mean per bucket.
///
/// # Safety
/// `signal` must point to `n` readable values and each output to `buckets` writable ones.
#[no_mangle]
pub unsafe extern "C" fn gf_envelope(
    signal: *const f64, n: usize, buckets: usize, low: *mut f64, high: *mut f64, mean: *mut f64,
) -> i32 {
    if signal.is_null() || low.is_null() || high.is_null() || mean.is_null() {
        return NULL_POINTER;
    }
    guarded(|| {
        let (lo, hi, avg) = envelope::envelope(from_raw_parts(signal, n), buckets);
        from_raw_parts_mut(low, buckets).copy_from_slice(&lo);
        from_raw_parts_mut(high, buckets).copy_from_slice(&hi);
        from_raw_parts_mut(mean, buckets).copy_from_slice(&avg);
        OK
    })
}
