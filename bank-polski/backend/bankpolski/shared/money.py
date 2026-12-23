"""Exact decimal money. Floats never enter the ledger."""
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal

ZERO_DECIMALS = {"JPY"}
D = Decimal


def quantum(currency: str) -> Decimal:
    return D(1) if currency in ZERO_DECIMALS else D("0.01")


def rnd(amount, currency: str = "PLN") -> Decimal:
    return D(amount).quantize(quantum(currency), ROUND_HALF_UP)


def round_up(amount, currency: str = "PLN") -> Decimal:
    return D(amount).quantize(quantum(currency), ROUND_CEILING)
