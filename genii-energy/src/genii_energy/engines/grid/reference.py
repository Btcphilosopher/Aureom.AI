"""An independent power-flow solver.

It shares no code with pandapower. Every AC result is checked against it: the branch admittances are built again from the
model, the mismatch is recomputed from the reported voltages, and the case is solved again from a flat start.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from scipy.sparse import coo_matrix, csc_matrix, csr_matrix, diags, hstack, vstack
from scipy.sparse.csgraph import connected_components
from scipy.sparse.linalg import splu, spsolve

from genii_energy.model.components import Line, Transformer
from genii_energy.model.system import EnergySystem
from genii_energy.model.validation import open_branches


@dataclass
class Branches:
    """Branches as two-port admittances in per unit on the system base."""

    ids: list[str]
    f: np.ndarray
    t: np.ndarray
    yff: np.ndarray
    yft: np.ndarray
    ytf: np.ndarray
    ytt: np.ndarray
    x: np.ndarray
    """Series reactance in per unit, for the DC approximation."""
    limit_mva: np.ndarray
    v_from_kv: np.ndarray = field(default_factory=lambda: np.array([]))
    limit_ka: np.ndarray = field(default_factory=lambda: np.array([]))


def branch_admittances(
    system: EnergySystem,
    index: dict[str, int],
    v_kv: np.ndarray,
    taps: dict[str, int] | None = None,
    base_mva: float = 100.0,
    circuits: dict[str, int] | None = None,
) -> Branches:
    taps, circuits, opened = taps or {}, circuits or {}, open_branches(system)
    rows: list[tuple] = []
    w = 2 * math.pi * system.frequency_hz
    for ln in system.of(Line):
        n = circuits.get(ln.id, ln.circuits)
        if ln.id in opened or n < 1 or ln.bus_from not in index or ln.bus_to not in index:
            continue
        f, t = index[ln.bus_from], index[ln.bus_to]
        zb = v_kv[f] ** 2 / base_mva
        z = complex(ln.r_ohm_per_km, ln.x_ohm_per_km) * ln.length_km / n / zb
        half = 1j * w * ln.c_nf_per_km * 1e-9 * ln.length_km * n * zb / 2
        y = 1 / z
        rows.append(
            (
                ln.id,
                f,
                t,
                y + half,
                -y,
                -y,
                y + half,
                z.imag,
                math.sqrt(3) * v_kv[f] * ln.max_i_ka * n,
                v_kv[f],
                ln.max_i_ka * n,
            )
        )
    for tr in system.of(Transformer):
        n = circuits.get(tr.id, tr.units)
        if tr.id in opened or n < 1 or tr.bus_hv not in index or tr.bus_lv not in index:
            continue
        f, t = index[tr.bus_hv], index[tr.bus_lv]
        zk = tr.vk_percent / 100 * base_mva / tr.sn_mva / n
        rk = tr.vkr_percent / 100 * base_mva / tr.sn_mva / n
        z = complex(rk, math.sqrt(zk**2 - rk**2))
        # Magnetising branch, split between the two ends.
        ym_abs = tr.i0_percent / 100 * tr.sn_mva * n / base_mva
        g = tr.pfe_kw / 1000 * n / base_mva
        ym = complex(g, -math.sqrt(max(ym_abs**2 - g**2, 0.0)))
        a = 1 + taps.get(tr.id, tr.tap_pos) * tr.tap_step_percent / 100
        y = 1 / z
        rows.append(
            (
                tr.id,
                f,
                t,
                (y + ym / 2) / a**2,
                -y / a,
                -y / a,
                y + ym / 2,
                z.imag,
                tr.sn_mva * n,
                v_kv[f],
                tr.sn_mva * n / math.sqrt(3) / v_kv[f],
            )
        )
    if not rows:
        return Branches(
            [],
            *(np.array([], int),) * 2,
            *(np.array([], complex),) * 4,
            np.array([]),
            np.array([]),
            np.array([]),
            np.array([]),
        )
    ids, f, t, yff, yft, ytf, ytt, x, lim, vf, ka = zip(*rows, strict=True)
    return Branches(
        list(ids),
        np.array(f),
        np.array(t),
        np.array(yff),
        np.array(yft),
        np.array(ytf),
        np.array(ytt),
        np.array(x),
        np.array(lim),
        np.array(vf),
        np.array(ka),
    )


def admittance_matrix(b: Branches, n: int, shunt_pu: np.ndarray | None = None) -> csr_matrix:
    shunt = np.zeros(n, complex) if shunt_pu is None else shunt_pu
    d = np.arange(n)
    return coo_matrix(
        (
            np.concatenate([b.yff, b.yft, b.ytf, b.ytt, shunt]),
            (np.concatenate([b.f, b.f, b.t, b.t, d]), np.concatenate([b.f, b.t, b.f, b.t, d])),
        ),
        shape=(n, n),
    ).tocsr()


@dataclass
class Solution:
    converged: bool
    v: np.ndarray
    iterations: int
    mismatch: float


def newton(
    y: csr_matrix,
    s: np.ndarray,
    v0: np.ndarray,
    ref: np.ndarray,
    pv: np.ndarray,
    pq: np.ndarray,
    tol: float = 1e-10,
    max_iter: int = 30,
) -> Solution:
    """Newton-Raphson in polar form. `s` is the net injection in per unit."""
    va, vm = np.angle(v0), np.abs(v0)
    v = v0.astype(complex)
    pvpq = np.concatenate([pv, pq]).astype(int)
    norm = np.inf
    for k in range(max_iter + 1):
        mis = v * np.conj(y @ v) - s
        f = np.concatenate([mis[pvpq].real, mis[pq].imag])
        norm = float(np.abs(f).max()) if f.size else 0.0
        if norm < tol:
            return Solution(True, v, k, norm)
        if k == max_iter or not np.isfinite(norm):
            break
        i = y @ v
        dv, dvn = diags(v), diags(v / np.abs(v))
        ds_dvm = dv @ (y @ dvn).conj() + diags(i).conj() @ dvn
        ds_dva = 1j * dv @ (diags(i) - y @ dv).conj()
        ds_dvm, ds_dva = csr_matrix(ds_dvm), csr_matrix(ds_dva)
        j = vstack([
            hstack([ds_dva[pvpq][:, pvpq].real, ds_dvm[pvpq][:, pq].real]),
            hstack([ds_dva[pq][:, pvpq].imag, ds_dvm[pq][:, pq].imag]),
        ])  # fmt: skip
        try:
            dx = spsolve(csc_matrix(j), -f)
        except RuntimeError:
            break
        va[pvpq] += dx[: len(pvpq)]
        vm[pq] += dx[len(pvpq) :]
        v = vm * np.exp(1j * va)
    return Solution(False, v, max_iter, norm)


def dc_flow(b: Branches, p: np.ndarray, ref: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Linear power flow. Returns angles in radians and branch flows in per unit."""
    n = len(p)
    bb = 1 / b.x
    m = coo_matrix(
        (
            np.concatenate([bb, bb, -bb, -bb]),
            (np.concatenate([b.f, b.t, b.f, b.t]), np.concatenate([b.f, b.t, b.t, b.f])),
        ),
        shape=(n, n),
    ).tocsc()
    keep = np.setdiff1d(np.arange(n), ref)
    theta = np.zeros(n)
    if keep.size:
        theta[keep] = splu(m[keep][:, keep]).solve(p[keep])
    return theta, (theta[b.f] - theta[b.t]) * bb


def separate_parts(b: Branches, n: int) -> np.ndarray:
    """A number for each bus. Buses with the same number are joined by lines and transformers."""
    return connected_components(coo_matrix((np.ones(len(b.f)), (b.f, b.t)), shape=(n, n)), directed=False)[1]


def flow_matrices(b: Branches, n: int) -> np.ndarray:
    """Power transfer distribution factors: change of each branch flow for an injection at each bus.

    The first bus of every separate part of the network is its reference.
    """
    ref = np.unique(separate_parts(b, n), return_index=True)[1]
    bb = 1 / b.x
    m = np.zeros((n, n))
    np.add.at(m, (b.f, b.f), bb)
    np.add.at(m, (b.t, b.t), bb)
    np.add.at(m, (b.f, b.t), -bb)
    np.add.at(m, (b.t, b.f), -bb)
    keep = np.setdiff1d(np.arange(n), ref)
    xm = np.zeros((n, n))
    xm[np.ix_(keep, keep)] = np.linalg.inv(m[np.ix_(keep, keep)])
    return (xm[b.f] - xm[b.t]) * bb[:, None]


def branch_power(b: Branches, v: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Complex power entering each branch at both ends, per unit."""
    sf = v[b.f] * np.conj(b.yff * v[b.f] + b.yft * v[b.t])
    st = v[b.t] * np.conj(b.ytf * v[b.f] + b.ytt * v[b.t])
    return sf, st
