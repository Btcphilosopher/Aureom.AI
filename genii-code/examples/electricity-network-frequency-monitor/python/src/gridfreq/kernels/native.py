"""Bindings to the Rust kernel through its C interface."""

from __future__ import annotations

import ctypes
import os
import sys
from ctypes import POINTER, c_double, c_int32, c_size_t, c_ubyte, c_uint32
from functools import lru_cache
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

NAME = "rust"
ABI_VERSION = 1
Array = NDArray[np.float64]
_ERRORS = {-1: "null pointer", -2: "invalid argument", -3: "internal error in the Rust kernel"}


def candidates() -> list[Path]:
    """Where the library is looked for: GRIDFREQ_KERNEL first, then the Cargo build directory."""
    name = {"darwin": "libgridfreq_kernel.dylib", "win32": "gridfreq_kernel.dll"}.get(sys.platform, "libgridfreq_kernel.so")
    explicit = os.environ.get("GRIDFREQ_KERNEL")
    paths = [Path(explicit)] if explicit else []
    for parent in Path(__file__).resolve().parents:
        if (parent / "rust" / "Cargo.toml").exists():
            paths.append(parent / "rust" / "target" / "release" / name)
            break
    return paths


@lru_cache(maxsize=1)
def _library() -> ctypes.CDLL | None:
    path = next((p for p in candidates() if p.exists()), None)
    if path is None:
        return None
    library = ctypes.CDLL(str(path))
    library.gf_abi_version.restype = c_uint32
    if library.gf_abi_version() != ABI_VERSION:
        raise RuntimeError(f"{path} has interface version {library.gf_abi_version()}, expected {ABI_VERSION}. Rebuild it.")
    doubles = POINTER(c_double)
    signatures = {
        "gf_welch": (doubles, c_size_t, c_double, c_size_t, doubles),
        "gf_hampel": (doubles, c_size_t, c_size_t, c_double, c_double, doubles, POINTER(c_ubyte)),
        "gf_lowpass": (doubles, c_size_t, c_double, c_double, c_size_t, doubles),
        "gf_rocof": (doubles, c_size_t, c_double, c_size_t, doubles),
        "gf_envelope": (doubles, c_size_t, c_size_t, doubles, doubles, doubles),
    }
    for function, arguments in signatures.items():
        getattr(library, function).argtypes = arguments
        getattr(library, function).restype = c_int32
    return library


def available() -> bool:
    return _library() is not None


def _call(function: str, *arguments) -> None:
    library = _library()
    if library is None:
        raise RuntimeError("The Rust kernel is not built. Run: cargo build --release --manifest-path rust/Cargo.toml")
    code = getattr(library, function)(*arguments)
    if code == -2:
        raise ValueError(f"{function}: invalid argument")
    if code:
        raise RuntimeError(f"{function}: {_ERRORS.get(code, code)}")


def _in(array) -> tuple[Array, object]:
    data = np.ascontiguousarray(array, dtype=np.float64)
    return data, data.ctypes.data_as(POINTER(c_double))


def _out(length: int) -> tuple[Array, object]:
    data = np.empty(length, dtype=np.float64)
    return data, data.ctypes.data_as(POINTER(c_double))


def welch(signal: Array, rate: float, segment: int) -> Array:
    data, pointer = _in(signal)
    out, target = _out(segment // 2 + 1)
    _call("gf_welch", pointer, len(data), rate, segment, target)
    return out


def hampel(signal: Array, half_window: int, sigmas: float, floor: float) -> tuple[Array, NDArray[np.bool_]]:
    data, pointer = _in(signal)
    out, target = _out(len(data))
    replaced = np.zeros(len(data), dtype=np.uint8)
    _call("gf_hampel", pointer, len(data), half_window, sigmas, floor, target, replaced.ctypes.data_as(POINTER(c_ubyte)))
    return out, replaced.astype(bool)


def lowpass(signal: Array, rate: float, cutoff: float, half_length: int) -> Array:
    data, pointer = _in(signal)
    out, target = _out(len(data))
    _call("gf_lowpass", pointer, len(data), rate, cutoff, half_length, target)
    return out


def rocof(signal: Array, rate: float, window: int) -> Array:
    data, pointer = _in(signal)
    out, target = _out(len(data))
    _call("gf_rocof", pointer, len(data), rate, window, target)
    return out


def envelope(signal: Array, buckets: int) -> tuple[Array, Array, Array]:
    data, pointer = _in(signal)
    (low, a), (high, b), (mean, c) = _out(buckets), _out(buckets), _out(buckets)
    _call("gf_envelope", pointer, len(data), buckets, a, b, c)
    return low, high, mean
