"""Currency conversion through PLN mid rates, the convention used by the National Bank of Poland."""

import datetime as dt
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from backend.core.errors import ApiError
from backend.core.models import FxRate

CURRENCIES = ("PLN", "EUR", "GBP", "USD", "CZK", "SEK")
CENT = Decimal("0.01")


def cents(value: Decimal | float | int) -> Decimal:
    return Decimal(str(value)).quantize(CENT, ROUND_HALF_UP)


class Fx:
    """Latest known rate per currency, loaded once per use."""

    def __init__(self, db: Session, on: dt.date | None = None):
        rates = db.scalars(
            select(FxRate)
            .where(FxRate.valid_on <= (on or dt.date.today()))
            .ext(distinct_on(FxRate.currency))
            .order_by(FxRate.currency, FxRate.valid_on.desc())
        ).all()
        self.rates = {r.currency: r.pln_per_unit for r in rates} | {"PLN": Decimal(1)}
        self.sources = sorted({r.source for r in rates})

    def convert(self, amount: Decimal | float | int, source: str, target: str) -> Decimal:
        try:
            return cents(Decimal(str(amount)) * self.rates[source] / self.rates[target])
        except KeyError:
            raise ApiError(422, "currency_unsupported", {"from": source, "to": target}) from None

    def table(self, target: str) -> dict[str, float]:
        """Multipliers for use in SQL or numpy."""
        return {c: float(r / self.rates[target]) for c, r in self.rates.items()}
