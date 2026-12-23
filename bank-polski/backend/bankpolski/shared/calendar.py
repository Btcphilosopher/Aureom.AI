"""Polish banking calendar."""
from datetime import date, timedelta
from functools import lru_cache


def easter(year: int) -> date:
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    m = (32 + 2 * e + 2 * i - h - k) % 7
    n = (a + 11 * h + 22 * m) // 451
    month, day = divmod(h + m - 7 * n + 114, 31)
    return date(year, month, day + 1)


@lru_cache
def holidays(year: int) -> frozenset[date]:
    e = easter(year)
    fixed = [(1, 1), (1, 6), (5, 1), (5, 3), (8, 15), (11, 1), (11, 11), (12, 25), (12, 26)]
    if year >= 2025:
        fixed.append((12, 24))  # statutory day off since 2025
    return frozenset([date(year, m, d) for m, d in fixed] + [e, e + timedelta(1), e + timedelta(49), e + timedelta(60)])


def is_business_day(d: date) -> bool:
    return d.weekday() < 5 and d not in holidays(d.year)


def next_business_day(d: date) -> date:
    d += timedelta(1)
    while not is_business_day(d):
        d += timedelta(1)
    return d


def adjust(d: date) -> date:
    """Following-business-day convention."""
    return d if is_business_day(d) else next_business_day(d)


def add_months(d: date, months: int) -> date:
    y, m = divmod(d.year * 12 + d.month - 1 + months, 12)
    first_next = date(y + (m == 11), (m + 1) % 12 + 1, 1)
    return date(y, m + 1, min(d.day, (first_next - timedelta(1)).day))


def month_end(d: date) -> date:
    return add_months(d.replace(day=1), 1) - timedelta(1)
