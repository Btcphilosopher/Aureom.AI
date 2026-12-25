"""Discounting, returns and levelised cost. All amounts are real (without inflation) unless a study says otherwise."""

from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np
from scipy.optimize import brentq


def annuity(rate: float, years: float) -> float:
    """Capital recovery factor: the yearly payment that repays 1 over `years`."""
    return 1 / years if abs(rate) < 1e-12 else rate / (1 - (1 + rate) ** -years)


def npv(rate: float, flows: Sequence[float]) -> float:
    """Present value of flows in years 0, 1, 2 …"""
    f = np.asarray(flows, float)
    return float((f / (1 + rate) ** np.arange(len(f))).sum())


def irr(flows: Sequence[float]) -> float | None:
    """The discount rate that makes the present value zero, between -95 % and 1000 %.

    A cost at the end of life, such as decommissioning, can add a second root. The one that counts for an investment is where
    the present value falls through zero as the rate rises. None when there is no such root or more than one.
    """
    f = [float(x) for x in flows]
    signs = [math.copysign(1, x) for x in f if abs(x) > 1e-9]
    if not signs or min(signs) > 0 or max(signs) < 0:
        return None
    grid = np.concatenate([np.linspace(-0.95, 0.5, 60), np.linspace(0.55, 10, 40)])
    values = [npv(r, f) for r in grid]
    steps = zip(grid[:-1], grid[1:], values[:-1], values[1:], strict=True)
    roots = [brentq(lambda r: npv(r, f), a, b) for a, b, va, vb in steps if va > 0 >= vb]
    return float(roots[0]) if len(roots) == 1 else None


def payback(flows: Sequence[float]) -> float | None:
    """Years until the undiscounted total turns positive and stays so, with interpolation inside the year."""
    total = np.cumsum(np.asarray(flows, float))
    if total[-1] < 0 or total[0] >= 0:
        return None if total[-1] < 0 else 0.0
    last = int(np.nonzero(total < 0)[0][-1])
    return last + float(-total[last] / (total[last + 1] - total[last]))


def wacc(debt_share: float, debt_rate: float, equity_return: float, tax: float = 0.0) -> float:
    return debt_share * debt_rate * (1 - tax) + (1 - debt_share) * equity_return


def interest_during_construction(rate: float, years: int) -> float:
    """Factor on overnight cost, with equal spending in the middle of each year."""
    return float(np.mean([(1 + rate) ** (years - y - 0.5) for y in range(years)])) if years > 0 else 1.0


def levelised(rate: float, costs: Sequence[float], output: Sequence[float]) -> float:
    """Present value of costs over present value of output."""
    produced = npv(rate, output)
    if produced <= 0:
        raise ValueError("There is no output to spread the cost over")
    return npv(rate, costs) / produced
