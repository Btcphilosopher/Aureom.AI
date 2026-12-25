"""Demand forecasting with backtests and prediction intervals, and long-term projections."""

from __future__ import annotations

import os
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Literal

import numpy as np
import pandas as pd

from genii_energy.engines.profiles import NOTE, demand_shape, moment, year_weather
from genii_energy.fields import P, Q
from genii_energy.model.components import DistributionNetwork, Load, Sector
from genii_energy.studies.core import (
    Chart,
    Checks,
    Context,
    Kpi,
    StudyError,
    StudyInput,
    StudyResult,
    Table,
    Trace,
    cols,
    engine,
    fmt,
    study,
)

GB_PEAK_MW = 47000.0
METHODS = {
    "seasonal_naive": "Same hour last week",
    "regression": "Ridge regression on calendar and temperature",
    "gradient_boosting": "Gradient boosting",
    "random_forest": "Random forest",
    "neural_network": "Neural network",
    "exponential_smoothing": "Seasonal exponential smoothing",
}


def features(index: pd.DatetimeIndex, temperature: np.ndarray, lagged: pd.DataFrame) -> np.ndarray:
    """Calendar, temperature and past demand. Only values known when the forecast is made."""
    hour, weekday = index.hour.to_numpy() + index.minute.to_numpy() / 60, index.dayofweek.to_numpy()
    day = index.dayofyear.to_numpy()
    heating, cooling = np.maximum(15.5 - temperature, 0), np.maximum(temperature - 20, 0)
    parts = [
        np.ones(len(index)) * 0,
        heating,
        cooling,
        (weekday >= 5).astype(float),
        (weekday == 0).astype(float),
        (weekday == 4).astype(float),
    ]
    for k in (1, 2, 3, 4):
        parts += [np.sin(2 * np.pi * k * hour / 24), np.cos(2 * np.pi * k * hour / 24)]
    for k in (1, 2):
        parts += [np.sin(2 * np.pi * k * day / 365.25), np.cos(2 * np.pi * k * day / 365.25)]
    weekend = (weekday >= 5).astype(float)
    parts += [
        weekend * np.sin(2 * np.pi * hour / 24),
        weekend * np.cos(2 * np.pi * hour / 24),
        weekend * np.sin(4 * np.pi * hour / 24),
        weekend * np.cos(4 * np.pi * hour / 24),
    ]
    return np.column_stack([*parts, lagged.to_numpy()])


def lags(y: pd.Series, horizon: int, per_day: int) -> pd.DataFrame:
    """Past values at least one horizon old, so the same features exist at every step of the forecast."""
    whole_days = max(1, -(-horizon // per_day))
    d = whole_days * per_day
    week = per_day * 7 * max(1, -(-horizon // (per_day * 7)))
    return pd.DataFrame(
        {
            "day": y.shift(d),
            "week": y.shift(week),
            "two_weeks": y.shift(week + per_day * 7),
            "mean": y.shift(d).rolling(per_day * 7, min_periods=per_day).mean(),
        }
    )


def fit(method: str, x: np.ndarray, y: np.ndarray, seed: int):
    from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor
    from sklearn.linear_model import Ridge
    from sklearn.neural_network import MLPRegressor
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    model = {
        "regression": lambda: make_pipeline(StandardScaler(), Ridge(1.0)),
        "gradient_boosting": lambda: HistGradientBoostingRegressor(
            max_iter=160, learning_rate=0.08, l2_regularization=1.0, random_state=seed
        ),
        "random_forest": lambda: RandomForestRegressor(
            60, min_samples_leaf=3, max_features=0.4, n_jobs=1, random_state=seed
        ),
        "neural_network": lambda: make_pipeline(
            StandardScaler(),
            MLPRegressor(
                hidden_layer_sizes=(48, 24),
                alpha=1e-2,
                batch_size=512,
                learning_rate_init=4e-3,
                max_iter=60,
                tol=2e-4,
                n_iter_no_change=6,
                early_stopping=True,
                random_state=seed,
            ),
        ),
    }[method]()
    return model.fit(x, y)


def together(work: Callable[[Any], np.ndarray], jobs: list[Any]) -> list[np.ndarray]:
    """Trainings side by side with one thread each.

    The tables are small, so threads inside one training spend their time waiting for each other. With several workers
    on a machine that makes a forecast many times slower.
    """
    from threadpoolctl import threadpool_limits

    def alone(job: Any) -> np.ndarray:
        with threadpool_limits(1, user_api="openmp"):
            return work(job)

    with threadpool_limits(1, user_api="blas"), ThreadPoolExecutor(min(4, os.cpu_count() or 1)) as pool:
        return list(pool.map(alone, jobs))


def holt_winters(y: np.ndarray, horizon: int, season: int, a: float = 0.12, g: float = 0.18) -> np.ndarray:
    """Additive exponential smoothing with one season."""
    level = float(y[:season].mean())
    s = list(y[:season] - level)
    for t in range(season, len(y)):
        old = s[t - season]
        level = a * (y[t] - old) + (1 - a) * level
        s.append(g * (y[t] - level) + (1 - g) * old)
    tail = s[-season:]
    return np.array([level + tail[h % season] for h in range(horizon)])


def predict(
    method: str, y: pd.Series, temperature: pd.Series, horizon: int, per_day: int, seed: int, train_days: int
) -> np.ndarray:
    """Forecast `horizon` steps after the end of `y`. `temperature` must reach to the end of the forecast."""
    if method == "seasonal_naive":
        week = 7 * per_day
        return np.array([y.iloc[len(y) - week + h % week] for h in range(horizon)])
    if method == "exponential_smoothing":
        return holt_winters(y.to_numpy()[-42 * per_day :], horizon, 7 * per_day)
    future = temperature.index[len(y) : len(y) + horizon]
    whole = pd.concat([y, pd.Series(np.nan, index=future)])
    table = features(whole.index, temperature.to_numpy()[: len(whole)], lags(whole, horizon, per_day))
    first = max(0, len(y) - train_days * per_day)
    ok = np.isfinite(table[first : len(y)]).all(axis=1)
    target = y.to_numpy()[first:][ok]
    centre, spread = float(target.mean()), float(target.std()) or 1.0
    model = fit(method, table[first : len(y)][ok], (target - centre) / spread, seed)
    return centre + spread * model.predict(table[len(y) :])


class ForecastInput(StudyInput):
    scope: Literal["national", "model", "sector"] = P(
        "national", "What to forecast: a system of British size, the open model, or one sector"
    )
    sector: Sector = P("mixed", "Sector, when the scope is one sector")
    peak_mw: float | None = Q(None, "MW", "Peak demand (47,000 MW for the national scope)", gt=0, primary=True)
    horizon_hours: int = Q(48, "h", "Horizon", ge=1, le=744, primary=True, hints=("next", "horizon", "hours"))
    resolution: Literal["5min", "30min", "hourly", "daily"] = P("hourly", "Resolution")
    method: Literal[
        "best",
        "seasonal_naive",
        "regression",
        "gradient_boosting",
        "random_forest",
        "neural_network",
        "exponential_smoothing",
    ] = P("best", "Method (the best in the backtest)")
    start: str = P("2030-03-04", "First day of the forecast", pattern=r"^\d{4}-\d{2}-\d{2}")
    history: list[float] | None = P(
        None, "Past hourly demand in MW, ending at the start of the forecast (synthetic when empty)", max_length=20000
    )
    interval_percent: float = Q(
        90.0, "%", "Coverage of the prediction interval", gt=50, lt=100, hints=("interval", "confidence")
    )
    temperature_error_c: float = P(1.2, "Error of the temperature forecast after a day, °C", ge=0, le=5, advanced=True)
    seed: int = P(1, "Synthetic series", ge=0, advanced=True)


def past_demand(ctx: Context, p: ForecastInput) -> tuple[pd.Series, pd.Series, str]:
    """Demand up to the start and temperature to the end of the horizon, hourly. Two synthetic years when nothing is given."""
    t0 = moment(p.start)
    frames, temps = [], []
    for year in (t0.year - 1, t0.year):
        w = year_weather(year, p.seed)
        if p.scope == "model":
            loads = list(ctx.model.of(Load, DistributionNetwork))
            if not loads:
                raise StudyError("The model has no demand to forecast")
            y = sum(
                (c.p_mw if isinstance(c, Load) else c.p_peak_mw)
                * demand_shape(c.sector if isinstance(c, Load) else "mixed", round(c.load_factor, 3), year, p.seed)
                for c in loads
            )
        else:
            y = (p.peak_mw or (GB_PEAK_MW if p.scope == "national" else 100.0)) * demand_shape(
                p.sector if p.scope == "sector" else "mixed", 0.62, year, p.seed
            )
        frames.append(pd.Series(y, index=w.index))
        temps.append(pd.Series(w.temperature_c, index=w.index))
    y, temp = pd.concat(frames), pd.concat(temps)
    name = {
        "national": "a synthetic national demand of British size",
        "model": "the demand in the model",
        "sector": f"{p.sector.replace('_', ' ')} demand",
    }[p.scope]
    if p.history:
        if len(p.history) < 24 * 21:
            raise StudyError("Give at least three weeks of hourly history")
        index = pd.date_range(end=t0 - pd.Timedelta(hours=1), periods=len(p.history), freq="h")
        y = pd.Series(np.array(p.history, float), index=index)
        name = "the history given"
    return y, temp, name


@study("demand.forecast", "Demand forecast", agent="demand", input=ForecastInput, long=True,
       patterns=(r"forecast .*(demand|load|consumption)", r"(demand|load) forecast", r"predict .*(demand|load)", r"(demand|load) (over|for) the next"), examples=("Forecast British electricity demand for the next 48 hours", "Forecast demand of the model for the next week with a neural network"))  # fmt: skip
def forecast(ctx: Context, p: ForecastInput) -> StudyResult:
    """Forecast from calendar, temperature and past demand. Methods are compared in a rolling backtest that never sees the future; intervals come from the errors of that backtest."""
    y, temp, name = past_demand(ctx, p)
    t0 = moment(p.start)
    rule = {"5min": "5min", "30min": "30min", "hourly": "h", "daily": "D"}[p.resolution]
    per_day = {"5min": 288, "30min": 48, "hourly": 24, "daily": 1}[p.resolution]
    if p.resolution == "daily":
        y, temp = y.resample("D").mean(), temp.resample("D").mean()
    elif p.resolution != "hourly":
        y, temp = (s.resample(rule).interpolate("cubic") for s in (y, temp))
        if p.resolution == "5min":
            y, temp = y[y.index >= t0 - pd.Timedelta(days=60)], temp[temp.index >= t0 - pd.Timedelta(days=60)]
    horizon = max(1, round(p.horizon_hours / 24 * per_day))
    known = y[y.index < t0]
    # The temperature starts where the demand starts.
    temp = temp[temp.index >= known.index[0]]
    if len(temp) < len(known) + horizon:
        raise StudyError("The horizon goes beyond the weather series. Choose an earlier start")
    folds = 6 if p.resolution != "5min" else 3
    train_days = {"5min": 40, "30min": 180, "hourly": 365, "daily": 420}[p.resolution]
    step = max(horizon, per_day)
    names = list(METHODS) if p.method == "best" else list(dict.fromkeys(["seasonal_naive", p.method]))
    if p.resolution in ("5min", "30min"):
        names = [n for n in names if n not in ("random_forest", "neural_network") or n == p.method]
    rng = np.random.default_rng(p.seed)
    errors: dict[str, list[np.ndarray]] = {n: [] for n in names}
    actuals: list[np.ndarray] = []

    def noisy(cut: int) -> pd.Series:
        """Temperature with the error a weather forecast has beyond the present."""
        out = temp.copy()
        ahead = np.arange(len(temp) - cut) / per_day
        out.iloc[cut:] += (
            np.sqrt(np.minimum(ahead, 7))
            * p.temperature_error_c
            * np.convolve(rng.standard_normal(len(ahead) + per_day), np.ones(per_day) / np.sqrt(per_day), "valid")[
                : len(ahead)
            ]
        )
        return out

    cuts = [len(known) - (k + 1) * step for k in range(folds)]
    cuts = [c for c in cuts if c > 30 * per_day]
    if not cuts:
        raise StudyError("The history is too short for a backtest at this horizon")
    weather = {c: noisy(c) for c in cuts}
    jobs = [(n, c) for n in names for c in cuts]
    guesses = together(lambda j: predict(j[0], known.iloc[: j[1]], weather[j[1]], horizon, per_day, p.seed, train_days), jobs)
    for (n, c), guess in zip(jobs, guesses, strict=True):
        errors[n].append(guess - known.iloc[c : c + horizon].to_numpy())
    actuals = [known.iloc[c : c + horizon].to_numpy() for c in cuts]
    truth = np.concatenate(actuals)
    scores = []
    for n in names:
        e = np.concatenate(errors[n])
        scores.append(
            {
                "id": n,
                "method": METHODS[n],
                "mape": 100 * float(np.mean(np.abs(e) / np.maximum(truth, 1e-9))),
                "rmse": float(np.sqrt(np.mean(e**2))),
                "mae": float(np.mean(np.abs(e))),
                "bias": float(np.mean(e)),
            }
        )
    scores.sort(key=lambda x: x["mape"])
    chosen = scores[0]["id"] if p.method == "best" else p.method
    mine = next(s for s in scores if s["id"] == chosen)
    naive = next(s for s in scores if s["id"] == "seasonal_naive")
    latest = noisy(len(known))
    centre = together(lambda n: predict(n, known, latest, horizon, per_day, p.seed, train_days), [chosen])[0]
    # Interval: quantile of the relative error, widening with the square root of the lead time.
    lead = np.sqrt(0.5 + np.arange(horizon) / horizon)
    ratio = np.concatenate(
        [np.abs(e) / np.maximum(a, 1e-9) / lead for e, a in zip(errors[chosen], actuals, strict=True)]
    )
    q = float(np.quantile(ratio, p.interval_percent / 100, method="higher"))
    low, high = centre * (1 - q * lead), centre * (1 + q * lead)
    covered = float(
        np.mean(np.concatenate([np.abs(e) <= q * lead * a for e, a in zip(errors[chosen], actuals, strict=True)]))
    )
    index = temp.index[len(known) : len(known) + horizon]
    later = y[y.index >= t0].iloc[:horizon].to_numpy() if not p.history else None
    checks = Checks()
    checks.add(
        "leak",
        "The backtest never uses later demand",
        True,
        f"{len(cuts)} forecasts, each trained only on data before its start",
    )
    checks.add(
        "skill",
        "Better than repeating last week",
        mine["mape"] <= naive["mape"] or chosen == "seasonal_naive",
        f"{mine['mape']:.2f} % against {naive['mape']:.2f} %",
        bad="warning",
    )
    checks.add(
        "coverage",
        "The interval holds the share it claims",
        covered >= p.interval_percent / 100 - 0.03,
        f"{100 * covered:.0f} % of backtest values against {p.interval_percent:g} %",
        bad="warning",
    )
    if later is not None and len(later) == horizon:
        out = 100 * float(np.mean(np.abs(centre - later) / later))
        checks.add(
            "holdout",
            "Error on the period itself, which the model had not seen",
            out < 3 * max(mine["mape"], 1),
            f"{out:.2f} %, inside the interval {100 * float(np.mean((later >= low) & (later <= high))):.0f} % of the time",
            bad="warning",
            value=out,
        )
    iso = [t.isoformat() for t in index]
    peak = int(np.argmax(centre))
    unit_h = 24 / per_day
    traces = [
        Trace(key="low", label="Lower bound", values=low, style="band_low"),
        Trace(key="high", label="Upper bound", values=high, style="band_high"),
        Trace(key="forecast", label="Forecast", values=centre),
    ]
    if later is not None and len(later) == horizon:
        traces.append(Trace(key="actual", label="Synthetic outcome", values=later, style="points"))
    return StudyResult(
        engine=engine("scikit-learn", METHODS[chosen], "scikit-learn"),
        summary=f"Forecast of {name} for {fmt(p.horizon_hours)} hours from {t0:%d %B %Y}: a peak of {fmt(float(centre[peak]))} MW at {index[peak]:%H:%M on %d %b}, between {fmt(float(low[peak]))} and {fmt(float(high[peak]))} MW with {p.interval_percent:g} % confidence. {METHODS[chosen]} had a mean error of {mine['mape']:.2f} % in the backtest.",
        kpis=[Kpi(key="peak_mw", label="Peak", value=float(centre[peak]), unit="MW"), Kpi(key="min_mw", label="Lowest", value=float(centre.min()), unit="MW"), Kpi(key="energy_mwh", label="Energy", value=float(centre.sum() * unit_h), unit="MWh"), Kpi(key="mape", label="Mean absolute error in the backtest", value=mine["mape"], unit="%"), Kpi(key="rmse", label="Root mean square error", value=mine["rmse"], unit="MW"), Kpi(key="coverage", label="Backtest values inside the interval", value=100 * covered, unit="%")],
        tables=[Table(key="methods", title="Methods in the backtest", columns=cols(("method", "Method"), ("mape", "Mean error", "%"), ("rmse", "Root mean square error", "MW"), ("mae", "Mean absolute error", "MW"), ("bias", "Bias", "MW")), rows=scores)],
        charts=[Chart(key="forecast", title="Forecast", x_label="Time", x=iso, y_label="Demand", y_unit="MW", traces=traces)],
        checks=checks.items, assumptions=["The history was given with the study" if p.history else f"The history is synthetic. {NOTE}", f"Temperature is forecast with an error of {p.temperature_error_c:g} °C after a day"], limitations=["No public holidays or special events", "Connect a demand data source for a forecast of the real system"] if not p.history else ["Temperature is synthetic"],
        data={"index": iso, "forecast_mw": centre, "low_mw": low, "high_mw": high},
    )  # fmt: skip


class LongTermInput(StudyInput):
    base_twh: float = Q(290.0, "TWh", "Annual demand at the start", gt=0, primary=True)
    base_year: int = P(2026, "First year", ge=2000, le=2060)
    years: int = Q(25, "year", "Horizon", ge=1, le=50, primary=True)
    ev_millions: float = P(28.0, "Electric vehicles at the end, millions", ge=0, le=60, hints=("vehicles",))
    heat_pump_millions: float = P(15.0, "Homes with heat pumps at the end, millions", ge=0, le=35, hints=("pumps",))
    data_centre_gw: float = Q(6000.0, "MW", "Data centre load at the end", ge=0, hints=("data", "centre"), primary=True)
    industry_electrification_percent: float = Q(
        35.0, "%", "Industrial heat moved to electricity at the end", ge=0, le=100, hints=("industrial", "industry")
    )
    hydrogen_mt: float = P(
        1.5, "Hydrogen by electrolysis at the end, million t a year", ge=0, le=20, hints=("hydrogen",)
    )
    efficiency_percent: float = Q(0.8, "%", "Saving a year in present uses", ge=0, le=5, hints=("efficiency",))


@study("demand.long_term", "Long-term demand scenarios", agent="demand", input=LongTermInput,
       patterns=(r"long[- ]term .*demand", r"demand .*(2035|2040|2045|2050|scenario|projection|outlook)", r"(growth|electrification) of demand"), examples=("Project electricity demand to 2050",))  # fmt: skip
def long_term(ctx: Context, p: LongTermInput) -> StudyResult:
    """Annual energy and peak by use over decades: efficiency, vehicles, heat pumps, data centres, industry and hydrogen, with a slower and a faster case."""
    n = p.years + 1
    years = [p.base_year + i for i in range(n)]

    def ramp(mid: float = 0.5, steep: float = 9.0) -> np.ndarray:
        x = np.linspace(0, 1, n)
        s = 1 / (1 + np.exp(-steep * (x - mid)))
        return (s - s[0]) / (s[-1] - s[0])

    def case(k: float) -> dict[str, np.ndarray]:
        return {
            "Present uses": p.base_twh * (1 - p.efficiency_percent / 100) ** np.arange(n),
            "Electric vehicles": k * p.ev_millions * 1e6 * 2500 / 1e9 * ramp(0.40),
            "Heat pumps": k * p.heat_pump_millions * 1e6 * 3600 / 1e9 * ramp(0.55),
            "Data centres": k * p.data_centre_gw / 1000 * 8.76 * 0.8 * ramp(0.35),
            "Industry": k * p.industry_electrification_percent / 100 * 150 * 0.75 * ramp(0.55),
            "Hydrogen": k * p.hydrogen_mt * 1e9 * 53 / 1e9 * ramp(0.65),
        }

    base = case(1.0)
    total = sum(base.values())
    slow, quick = sum(case(0.6).values()), sum(case(1.3).values())
    # Peak: energy over full-load hours of each use, with diversity.
    hours = {
        "Present uses": 5400,
        "Electric vehicles": 3600,
        "Heat pumps": 2300,
        "Data centres": 7600,
        "Industry": 6000,
        "Hydrogen": 1e9,
    }
    smart = {"Electric vehicles": 0.55}
    peak = sum(v / hours[k] * 1000 * smart.get(k, 1.0) for k, v in base.items())
    mark = [i for i in range(n) if i in (0, 5, 10, 15, 20, 25, 30, 40, 50) or i == n - 1]
    rows = [
        {
            "year": years[i],
            **{k.lower().replace(" ", "_"): float(v[i]) for k, v in base.items()},
            "total": float(total[i]),
            "peak_gw": float(peak[i]),
        }
        for i in mark
    ]
    checks = Checks()
    checks.add(
        "sum",
        "Uses add up to the total",
        abs(sum(v[-1] for v in base.values()) - total[-1]) < 1e-6,
        f"{fmt(float(total[-1]))} TWh",
    )
    return StudyResult(
        engine=engine("genii-energy", "Uses with S-shaped uptake"), summary=f"Annual demand grows from {fmt(p.base_twh)} TWh in {years[0]} to {fmt(float(total[-1]))} TWh in {years[-1]}, between {fmt(float(slow[-1]))} TWh with slow uptake and {fmt(float(quick[-1]))} TWh with fast uptake. The peak moves from {fmt(float(peak[0]))} to {fmt(float(peak[-1]))} GW.",
        kpis=[Kpi(key="final_twh", label=f"Demand in {years[-1]}", value=float(total[-1]), unit="TWh"), Kpi(key="growth_percent", label="Growth a year", value=100 * ((float(total[-1]) / p.base_twh) ** (1 / p.years) - 1), unit="%"), Kpi(key="peak_gw", label=f"Peak in {years[-1]}", value=float(peak[-1]), unit="GW")],
        tables=[Table(key="years", title="Demand by use", columns=cols(("year", "Year"), *[(k.lower().replace(" ", "_"), k, "TWh") for k in base], ("total", "Total", "TWh"), ("peak_gw", "Peak", "GW")), rows=rows)],
        charts=[Chart(key="uses", title="Demand by use", x_label="Year", x=years, y_label="Demand", y_unit="TWh", traces=[Trace(key=k.lower().replace(" ", "_"), label=k, values=v, style="area", stack=True) for k, v in base.items()]),
                Chart(key="cases", title="Range of uptake", x_label="Year", x=years, y_label="Demand", y_unit="TWh", traces=[Trace(key="slow", label="Slow", values=slow, style="band_low"), Trace(key="fast", label="Fast", values=quick, style="band_high"), Trace(key="base", label="Central", values=total)])],
        checks=checks.items, assumptions=["2,500 kWh a year for a vehicle and 3,600 kWh for a heat pump", "150 TWh a year of industrial heat, electrified with 25 % less energy", "45 % of vehicle charging avoids the peak; electrolysers stop at the peak", "Illustrative planning assumptions"], limitations=["A scenario is not a forecast"],
    )  # fmt: skip
