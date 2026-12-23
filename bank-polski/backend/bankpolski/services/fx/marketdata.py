"""Exchange-rate providers. The simulator is for development; NbpProvider reads the official NBP table A in production."""
import json
import math
import random
import urllib.request
from datetime import date
from decimal import Decimal
from typing import Protocol

from ...shared.config import settings

# Starting points of the simulation only; not market data.
BASE = {"EUR": 4.25, "USD": 3.65, "GBP": 4.88, "CHF": 4.56, "JPY": 0.0241, "SEK": 0.385, "NOK": 0.362, "DKK": 0.569, "CZK": 0.172, "CAD": 2.62, "AUD": 2.38}
VOL = {"EUR": .055, "USD": .105, "GBP": .09, "CHF": .08, "JPY": .12, "SEK": .085, "NOK": .095, "DKK": .055, "CZK": .06, "CAD": .095, "AUD": .105}


class MarketDataProvider(Protocol):
    source: str
    def rates(self, on: date, previous: dict[str, Decimal]) -> dict[str, Decimal]: ...


class SimulatedProvider:
    """Mean-reverting random walk with a common złoty factor. Deterministic for a given date, so runs are repeatable."""
    source = "SIMULATED"

    def rates(self, on, previous):
        rng = random.Random(f"fx:{on}")
        common, out = rng.gauss(0, 1), {}
        for ccy, base in BASE.items():
            prev = float(previous.get(ccy, base))
            own = rng.gauss(0, 1)
            z = 0.6 * common + 0.8 * own if ccy != "DKK" else 0  # DKK is pegged to the euro
            step = VOL[ccy] / math.sqrt(252) * z + 0.01 * math.log(base / prev)
            out[ccy] = Decimal(f"{prev * math.exp(step):.8f}")
        out["DKK"] = Decimal(f"{float(out['EUR']) / 7.46:.8f}")
        return out


class NbpProvider:
    """Official NBP Web API, table A (average rates)."""
    source = "NBP"
    url = "https://api.nbp.pl/api/exchangerates/tables/a/{}/?format=json"

    def rates(self, on, previous):
        with urllib.request.urlopen(self.url.format(on.isoformat()), timeout=10) as r:  # noqa: S310 - fixed https URL
            table = json.load(r)[0]
        return {x["code"]: Decimal(str(x["mid"])) for x in table["rates"] if x["code"] in BASE}


def provider() -> MarketDataProvider:
    return NbpProvider() if settings().market_data == "nbp" else SimulatedProvider()
