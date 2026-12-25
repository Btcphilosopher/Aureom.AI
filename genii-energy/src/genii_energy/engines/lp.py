"""A small builder for linear and mixed-integer programmes with blocks of variables, solved by HiGHS through SciPy."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, linprog, milp
from scipy.sparse import coo_matrix


@dataclass
class Solution:
    ok: bool
    message: str
    objective: float = 0.0
    x: np.ndarray = field(default_factory=lambda: np.zeros(0))
    duals: dict[str, np.ndarray] = field(default_factory=dict)
    """Change of the objective when the right-hand side of a named equality rises by 1. Only for linear programmes."""


class Programme:
    """Minimise cost over named blocks of variables. Rows are added in groups, all of the same shape."""

    def __init__(self) -> None:
        self.size = 0
        self.blocks: dict[str, np.ndarray] = {}
        self._lo: list[np.ndarray] = []
        self._hi: list[np.ndarray] = []
        self._cost: list[np.ndarray] = []
        self._whole: list[np.ndarray] = []
        self._rows: list[tuple[str, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = []
        self.rows = 0

    def var(self, name: str, n: int = 1, lo=0.0, hi=np.inf, cost=0.0, whole: bool = False) -> np.ndarray:
        at = np.arange(self.size, self.size + n)
        self.size += n
        self.blocks[name] = at
        for store, v in ((self._lo, lo), (self._hi, hi), (self._cost, cost), (self._whole, float(whole))):
            store.append(np.broadcast_to(np.asarray(v, float), (n,)).copy())
        return at

    def add(self, terms: list[tuple[np.ndarray, object]], lo=-np.inf, hi=np.inf, name: str = "") -> None:
        """Add m rows. A term holds the columns, shape (m,) or (m, k), and coefficients that broadcast to them."""
        m = max(np.atleast_1d(c).shape[0] for c, _ in terms)
        r, cc, vv = [], [], []
        for c, v in terms:
            c = np.atleast_1d(c)
            if c.ndim == 1:
                c = np.broadcast_to(c, (m,)).reshape(m, 1) if c.shape[0] in (1, m) else c.reshape(1, -1)
            v = np.asarray(v, float)
            v = np.broadcast_to(v.reshape(-1, 1) if v.ndim == 1 and v.shape[0] == m and c.shape[1] != m else v, c.shape)
            r.append(np.repeat(np.arange(m), c.shape[1]) + self.rows)
            cc.append(c.ravel())
            vv.append(v.ravel())
        low, high = (np.broadcast_to(np.asarray(b, float), (m,)).copy() for b in (lo, hi))
        self._rows.append((name, np.concatenate(r), np.concatenate(cc), np.concatenate(vv), low, high))
        self.rows += m

    def solve(self, time_limit: float = 40.0, gap: float = 1e-4) -> Solution:
        lo, hi, cost, whole = (np.concatenate(v) for v in (self._lo, self._hi, self._cost, self._whole))
        rows, cs, vs = (np.concatenate([q[k] for q in self._rows]) for k in (1, 2, 3))
        a = coo_matrix((vs, (rows, cs)), shape=(self.rows, self.size)).tocsr()
        low, high = np.concatenate([q[4] for q in self._rows]), np.concatenate([q[5] for q in self._rows])
        if whole.any():
            r = milp(cost, constraints=LinearConstraint(a, low, high), bounds=Bounds(lo, hi), integrality=whole, options={"time_limit": time_limit, "mip_rel_gap": gap})
            return Solution(r.x is not None, str(r.message), float(r.fun) if r.x is not None else 0.0, r.x if r.x is not None else np.zeros(0))
        eq = low == high
        up, dn = ~eq & np.isfinite(high), ~eq & np.isfinite(low)
        from scipy.sparse import vstack

        ub = vstack([a[up], -a[dn]]) if (up | dn).any() else None
        r = linprog(cost, A_ub=ub, b_ub=np.concatenate([high[up], -low[dn]]) if ub is not None else None, A_eq=a[eq] if eq.any() else None, b_eq=low[eq] if eq.any() else None, bounds=np.column_stack([lo, hi]), method="highs", options={"time_limit": time_limit})
        if r.status != 0:
            return Solution(False, str(r.message))
        duals = {}
        if eq.any():
            full = np.full(self.rows, np.nan)
            full[eq] = r.eqlin.marginals
            k = 0
            for name, *_, l0, _h in self._rows:
                if name:
                    duals[name] = full[k : k + len(l0)]
                k += len(l0)
        return Solution(True, str(r.message), float(r.fun), r.x, duals)
