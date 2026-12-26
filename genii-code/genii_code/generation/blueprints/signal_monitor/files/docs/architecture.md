# Architecture

## Flow

```mermaid
flowchart LR
  csv[CSV file] --> ingest
#% if realtime
  device[Measuring device] -- "POST /live/readings" --> live[Live monitor]
  live --> store
#% endif
  ingest --> store[(SQLite history)]
  store --> filtering[Cleaning]
  filtering --> spectrum[Spectrum]
  filtering --> anomaly[Detectors]
#% if native
  filtering -.-> kernel[Rust kernel]
  spectrum -.-> kernel
  anomaly -.-> kernel
#% endif
#% if r_statistics
  filtering --> r[R statistics]
#% endif
  spectrum --> api[HTTP API]
  anomaly --> api
#% if reporting
  spectrum --> report[Reports]
  anomaly --> report
#% endif
#% if dashboard
  api --> dashboard[Kotlin dashboard]
#% if realtime
  live -- "server-sent events" --> dashboard
#% endif
#% endif
```

## Interfaces
#% if native

**Python and Rust.** The kernel is a shared library with a C interface ([`ffi.rs`](../rust/src/ffi.rs)), loaded with `ctypes`. Arrays are passed as pointers without copying. Every function returns a status code; a panic is caught at the boundary and reported as an error. `gf_abi_version` must match on both sides, so an outdated library is refused instead of misread. `kernels/reference.py` implements the same definitions in NumPy: it is the fallback when the library is not built, and the yardstick in the tests.
#% endif
#% if dashboard

**Python and Kotlin.** JSON over HTTP. The engine writes an example of every response to `contract/`; the Kotlin tests parse those files, and a Python test fails when they no longer match the implementation. A change that would break the dashboard therefore fails a build.
#% endif
#% if r_statistics

**Python and R.** `statistics_r.py` starts `Rscript r/analyse.R` for each request and exchanges JSON over standard input and output. R only needs the `jsonlite` package.
#% endif

## Numerical methods

| Step | Method | Why |
|---|---|---|
| Spikes | Hampel filter: a reading more than 6 scaled median absolute deviations from its neighbours' median | Removes single wrong readings, leaves real steps |
| Smoothing | Symmetric windowed-sinc low-pass | No delay, so event times stay correct |
| Gaps | Kept as missing; bridged by interpolation only for the spectrum | A gap is information, not a value |
| Rate of change | Least-squares slope over 0.5 s | Less sensitive to noise than a difference |
| Spectrum | Welch's method: overlapping Hann segments, averaged | Lower variance than one FFT |
| Oscillations | Peaks at least 8 times above the median of their surroundings | Adapts to coloured noise |
#% if native

#% if fft_plan
The FFT computes twiddle factors and bit reversal once per segment length, transforms two real segments with one complex FFT, and spreads segments over the available cores. Results do not depend on the number of threads.
#% else
The FFT is an iterative radix-2 transform, so segment lengths are powers of two.
#% endif
#% endif

## Events

| Event | Condition | Severity |
|---|---|---|
| Limit excursion | More than @{operational} Hz from nominal | Critical beyond @{statutory} Hz |
| Rate of change | More than @{rocof_warning} Hz/s | Critical beyond @{rocof_critical} Hz/s |
| Oscillation | Sustained peak between 0.1 and 2 Hz, 10 mHz or more | Warning |
| Spike | Single reading that contradicts its neighbours | Info |
| Gap | Missing readings | Warning |
