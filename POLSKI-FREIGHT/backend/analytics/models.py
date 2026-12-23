"""Statistical models over market observations.

Every result names its method, data source, sample size and error on data the model
did not see, alongside a simple baseline, so a reader can judge whether to trust it.
"""

import datetime as dt
import threading
from typing import Any

import numpy as np
import pandas as pd
from pydantic import BaseModel
from sklearn.ensemble import GradientBoostingRegressor
from sklearn.linear_model import LinearRegression, Ridge
from sklearn.metrics import mean_absolute_error
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.core.errors import ApiError
from backend.core.models import MarketObservation

MIN_OBSERVATIONS = 200
COLUMNS = [
    "observed_on",
    "origin_name",
    "origin_country",
    "origin_region",
    "destination_name",
    "destination_country",
    "vehicle_type",
    "distance_km",
    "weight_kg",
    "price_eur",
    "empty_km",
    "fuel_eur_l",
    "source",
]


class Quality(BaseModel):
    method: str
    baseline: str
    sources: list[str]
    observations: int
    tested_on: int
    mean_absolute_error: float
    baseline_error: float
    unit: str


_lock = threading.Lock()
_frame: tuple[tuple, pd.DataFrame] | None = None
_price: tuple[tuple, "PriceModel"] | None = None


def observations(db: Session) -> tuple[tuple, pd.DataFrame]:
    """All market observations, reloaded only when rows were added."""
    global _frame
    key = tuple(db.execute(select(func.count(), func.max(MarketObservation.created_at))).one())
    with _lock:
        if _frame is None or _frame[0] != key:
            rows = db.execute(select(*(getattr(MarketObservation, c) for c in COLUMNS))).all()
            frame = pd.DataFrame(rows, columns=COLUMNS)
            for column in ("distance_km", "price_eur", "empty_km", "fuel_eur_l"):
                frame[column] = frame[column].astype(float)
            frame["observed_on"] = pd.to_datetime(frame["observed_on"])
            frame["vehicle_type"] = frame["vehicle_type"].astype(str)
            _frame = (key, frame)
        return _frame


class PriceModel:
    """Gradient boosting on price per kilometre, tested on the most recent fifth of the data."""

    def __init__(self, frame: pd.DataFrame):
        if len(frame) < MIN_OBSERVATIONS:
            raise ApiError(409, "insufficient_data", {"required": MIN_OBSERVATIONS, "available": len(frame)})
        frame = frame.sort_values("observed_on")
        self.types = sorted(frame["vehicle_type"].unique())
        self.start = frame["observed_on"].min()
        self.sources = sorted(frame["source"].unique())
        x, y = self._features(frame), (frame["price_eur"] / frame["distance_km"]).to_numpy()
        cut = int(len(frame) * 0.8)
        self.model = GradientBoostingRegressor(
            n_estimators=160, max_depth=4, learning_rate=0.07, subsample=0.8, random_state=7
        )
        self.model.fit(x[:cut], y[:cut])
        baseline = LinearRegression().fit(x[:cut, :1], y[:cut])
        residuals = y[cut:] - self.model.predict(x[cut:])
        self.low, self.high = np.quantile(residuals, [0.1, 0.9])
        self.quality = Quality(
            method="gradient boosting (scikit-learn), chronological hold-out",
            baseline="linear regression on distance",
            sources=self.sources,
            observations=len(frame),
            tested_on=len(frame) - cut,
            mean_absolute_error=round(mean_absolute_error(y[cut:], self.model.predict(x[cut:])), 3),
            baseline_error=round(mean_absolute_error(y[cut:], baseline.predict(x[cut:, :1])), 3),
            unit="EUR/km",
        )
        self.drivers = dict(
            sorted(
                ((n, round(float(v), 3)) for n, v in zip(self.names, self.model.feature_importances_, strict=True)),
                key=lambda item: -item[1],
            )[:6]
        )

    @property
    def names(self) -> list[str]:
        return [
            "distance",
            "weight",
            "fuel",
            "cross_border",
            "season_sin",
            "season_cos",
            "trend",
            "from_poland",
            *self.types,
        ]

    def _features(self, f: pd.DataFrame) -> np.ndarray:
        angle = 2 * np.pi * f["observed_on"].dt.dayofyear / 365.25
        columns = [
            np.log(f["distance_km"]),
            f["weight_kg"] / 1000,
            f["fuel_eur_l"],
            f["origin_country"] != f["destination_country"],
            np.sin(angle),
            np.cos(angle),
            (f["observed_on"] - self.start).dt.days / 365,
            f["origin_country"] == "PL",
            *(f["vehicle_type"] == t for t in self.types),
        ]
        return np.column_stack([np.asarray(c, dtype=float) for c in columns])

    def predict(
        self,
        *,
        distance_km: float,
        weight_kg: float,
        fuel_eur_l: float,
        origin: str,
        destination: str,
        vehicle_type: str,
        on: dt.date,
    ) -> dict[str, float]:
        row = pd.DataFrame(
            [
                {
                    "distance_km": distance_km,
                    "weight_kg": weight_kg,
                    "fuel_eur_l": fuel_eur_l,
                    "origin_country": origin,
                    "destination_country": destination,
                    "vehicle_type": vehicle_type,
                    "observed_on": pd.Timestamp(on),
                }
            ]
        )
        rate = float(self.model.predict(self._features(row))[0])
        return {
            "rate_eur_km": round(rate, 3),
            "price_eur": round(rate * distance_km, 2),
            "low_eur": round((rate + self.low) * distance_km, 2),
            "high_eur": round((rate + self.high) * distance_km, 2),
        }


def price_model(db: Session) -> PriceModel:
    global _price
    key, frame = observations(db)
    with _lock:
        if _price is None or _price[0] != key:
            _price = (key, PriceModel(frame))
        return _price[1]


class Forecast(BaseModel):
    history: list[dict[str, Any]]
    forecast: list[dict[str, Any]]
    seasonal_index: dict[int, float]
    quality: Quality
    assumptions: list[str]


def forecast(frame: pd.DataFrame, weeks: int = 8) -> Forecast:
    """Weekly orders: ridge regression on trend, yearly seasonality and the recent level."""
    if frame.empty:
        raise ApiError(409, "insufficient_data")
    complete = frame["observed_on"].max().to_period("W-SUN").start_time
    weekly = (
        frame[frame["observed_on"] < complete]
        .groupby(pd.Grouper(key="observed_on", freq="W-MON", label="left", closed="left"))
        .size()
        .astype(float)
    )
    if len(weekly) < 60:
        raise ApiError(409, "insufficient_data", {"required_weeks": 60, "available_weeks": len(weekly)})

    def features(dates: pd.DatetimeIndex, level: float) -> np.ndarray:
        day = dates.dayofyear.to_numpy() / 365.25 * 2 * np.pi
        trend = (dates - weekly.index[0]).days.to_numpy() / 365
        return np.column_stack(
            [trend, np.sin(day), np.cos(day), np.sin(2 * day), np.cos(2 * day), np.full(len(dates), level)]
        )

    def fit(series: pd.Series) -> tuple[Ridge, float]:
        # The level enters as a constant correction taken from the last four residuals.
        model = Ridge(alpha=0.5).fit(features(series.index, 0.0), series)
        return model, float((series - model.predict(features(series.index, 0.0)))[-4:].mean()) * 0.5

    held = 8
    model, level = fit(weekly[:-held])
    tested = weekly[-held:]
    error = float(np.abs(tested - (model.predict(features(tested.index, 0.0)) + level)).mean())
    naive = float(np.abs(tested - weekly[:-held].iloc[-4:].mean()).mean())
    model, level = fit(weekly)
    future = pd.date_range(weekly.index[-1] + pd.Timedelta(weeks=1), periods=weeks, freq="W-MON")
    values = model.predict(features(future, 0.0)) + level
    spread = 1.28 * float((weekly - model.predict(features(weekly.index, 0.0))).std())
    monthly = weekly.groupby(weekly.index.month).mean() / weekly.mean()
    return Forecast(
        history=[{"week": d.date(), "orders": int(v)} for d, v in weekly[-52:].items()],
        forecast=[
            {
                "week": d.date(),
                "orders": round(max(v, 0), 1),
                "low": round(max(v - spread, 0), 1),
                "high": round(v + spread, 1),
            }
            for d, v in zip(future, values, strict=True)
        ],
        seasonal_index={int(m): round(float(v), 3) for m, v in monthly.items()},
        quality=Quality(
            method="ridge regression with trend and yearly seasonality",
            baseline="mean of the last four weeks",
            sources=sorted(frame["source"].unique()),
            observations=len(weekly),
            tested_on=held,
            mean_absolute_error=round(error, 2),
            baseline_error=round(naive, 2),
            unit="orders per week",
        ),
        assumptions=[
            "The yearly pattern repeats.",
            "The recent level persists.",
            "Bands cover about 80 % of past deviations.",
        ],
    )
