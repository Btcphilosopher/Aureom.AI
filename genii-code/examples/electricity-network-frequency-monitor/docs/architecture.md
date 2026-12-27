# Architecture

## Flow

```mermaid
flowchart LR
  csv[CSV file] --> ingest
  device[Measuring device] -- "POST /live/readings" --> live[Live monitor]
  live --> store
  ingest --> store[(SQLite history)]
  store --> filtering[Cleaning]
  filtering --> spectrum[Spectrum]
  filtering --> anomaly[Detectors]
  filtering -.-> kernel[Rust kernel]
  spectrum -.-> kernel
  anomaly -.-> kernel
  filtering --> r[R statistics]
  spectrum --> api[HTTP API]
  anomaly --> api
  spectrum --> report[Reports]
  anomaly --> report
  api --> dashboard[Kotlin dashboard]
  live -- "server-sent events" --> dashboard
```

## Interfaces

**Python and Rust.** The kernel is a shared library with a C interface ([`ffi.rs`](../rust/src/ffi.rs)), loaded with `ctypes`. Arrays are passed as pointers without copying. Every function returns a status code; a panic is caught at the boundary and reported as an error. `gf_abi_version` must match on both sides, so an outdated library is refused instead of misread. `kernels/reference.py` implements the same definitions in NumPy: it is the fallback when the library is not built, and the yardstick in the tests.

**Python and Kotlin.** JSON over HTTP. The engine writes an example of every response to `contract/`; the Kotlin tests parse those files, and a Python test fails when they no longer match the implementation. A change that would break the dashboard therefore fails a build.

**Python and R.** `statistics_r.py` starts `Rscript r/analyse.R` for each request and exchanges JSON over standard input and output. R only needs the `jsonlite` package.

## Numerical methods

| Step | Method | Why |
|---|---|---|
| Spikes | Hampel filter: a reading more than 6 scaled median absolute deviations from its neighbours' median | Removes single wrong readings, leaves real steps |
| Smoothing | Symmetric windowed-sinc low-pass | No delay, so event times stay correct |
| Gaps | Kept as missing; bridged by interpolation only for the spectrum | A gap is information, not a value |
| Rate of change | Least-squares slope over 0.5 s | Less sensitive to noise than a difference |
| Spectrum | Welch's method: overlapping Hann segments, averaged | Lower variance than one FFT |
| Oscillations | Peaks at least 8 times above the median of their surroundings | Adapts to coloured noise |

The FFT computes twiddle factors and bit reversal once per segment length, transforms two real segments with one complex FFT, and spreads segments over the available cores. Results do not depend on the number of threads.

## Events

| Event | Condition | Severity |
|---|---|---|
| Limit excursion | More than 0.2 Hz from nominal | Critical beyond 0.5 Hz |
| Rate of change | More than 0.125 Hz/s | Critical beyond 1.0 Hz/s |
| Oscillation | Sustained peak between 0.1 and 2 Hz, 10 mHz or more | Warning |
| Spike | Single reading that contradicts its neighbours | Info |
| Gap | Missing readings | Warning |
