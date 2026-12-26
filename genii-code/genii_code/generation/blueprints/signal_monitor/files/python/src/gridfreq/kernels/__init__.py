"""Numerical kernels, computed by the Rust library when it is built and by NumPy otherwise.

Both implement the same definitions, and `tests/test_kernels.py` holds them to it. `backend()` says which
one is active, and the API reports it, so results can always be traced to the code that produced them.
"""

from __future__ import annotations

from types import ModuleType

#% if native
from gridfreq.kernels import native, reference

_active: ModuleType = native if native.available() else reference
#% else
from gridfreq.kernels import reference

_active: ModuleType = reference
#% endif


def backend() -> str:
    return _active.NAME


def use(name: str) -> None:
    """Select a backend explicitly: "numpy"@{', or "rust" when the library is built' if native else ''}."""
    global _active
    if name == "numpy":
        _active = reference
#% if native
    elif name == "rust" and native.available():
        _active = native
#% endif
    else:
        raise ValueError(f"Backend not available: {name}")


def welch(signal, rate, segment):
    return _active.welch(signal, rate, segment)


def hampel(signal, half_window, sigmas=6.0, floor=0.001):
    return _active.hampel(signal, half_window, sigmas, floor)


def lowpass(signal, rate, cutoff, half_length):
    return _active.lowpass(signal, rate, cutoff, half_length)


def rocof(signal, rate, window):
    return _active.rocof(signal, rate, window)


def envelope(signal, buckets):
    return _active.envelope(signal, buckets)
