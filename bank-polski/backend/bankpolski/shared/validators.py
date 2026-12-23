"""Check-digit validation of Polish and international identifiers."""
import re
from datetime import date

from .config import settings
from .errors import DomainError

IBAN_LENGTHS = {"PL": 28, "DE": 22, "FR": 27, "ES": 24, "IT": 27, "NL": 18, "BE": 16, "AT": 20, "CZ": 24, "SK": 24, "GB": 22, "CH": 21, "SE": 24,
                "NO": 15, "DK": 18, "LT": 20, "LV": 21, "EE": 20, "IE": 22, "PT": 25, "FI": 18, "LU": 20, "HU": 28, "RO": 24, "GR": 27, "UA": 29}
SEPA_COUNTRIES = set(IBAN_LENGTHS) - {"UA"} | {"SI", "HR", "BG", "CY", "MT", "IS", "LI", "MC"}


def _mod97(iban: str) -> int:
    return int("".join(str(int(c, 36)) for c in iban[4:] + iban[:4])) % 97


def normalise_iban(raw: str) -> str:
    """Accept an IBAN or a bare 26-digit Polish NRB, with or without spaces."""
    v = re.sub(r"[\s-]", "", raw or "").upper()
    if re.fullmatch(r"\d{26}", v):
        v = "PL" + v
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{10,30}", v) or len(v) != IBAN_LENGTHS.get(v[:2], len(v)) or _mod97(v) != 1:
        raise DomainError("INVALID_IBAN", value=raw)
    return v


def make_iban(sort_code: str, account: str) -> str:
    bban = sort_code + account
    check = 98 - int("".join(str(int(c, 36)) for c in bban + "PL00")) % 97
    return f"PL{check:02d}{bban}"


def sort_code(prefix7: str) -> str:
    """Append the check digit of a Polish bank sort code (weights 3 9 7 1 3 9 7)."""
    s = sum(int(d) * w for d, w in zip(prefix7, (3, 9, 7, 1, 3, 9, 7), strict=True))
    return prefix7 + str((10 - s % 10) % 10)


def own_iban(sequence: int, branch: int = 1) -> str:
    return make_iban(sort_code(f"{settings().bank_sort_prefix}{branch:03d}"), f"{sequence:016d}")


def is_own_iban(iban: str) -> bool:
    return iban.startswith("PL") and iban[4:8] == settings().bank_sort_prefix


def validate_bic(bic: str) -> str:
    v = (bic or "").replace(" ", "").upper()
    if not re.fullmatch(r"[A-Z]{6}[A-Z0-9]{2}([A-Z0-9]{3})?", v):
        raise DomainError("INVALID_BIC", value=bic)
    return v


def validate_pesel(pesel: str, birth: date | None = None) -> str:
    if not re.fullmatch(r"\d{11}", pesel or ""):
        raise DomainError("INVALID_PESEL")
    d = [int(c) for c in pesel]
    if (10 - sum(x * w for x, w in zip(d, (1, 3, 7, 9, 1, 3, 7, 9, 1, 3), strict=False)) % 10) % 10 != d[10]:
        raise DomainError("INVALID_PESEL")
    if birth and pesel[:6] != pesel_date(birth):
        raise DomainError("INVALID_PESEL", reason="birth_date")
    return pesel


def pesel_date(birth: date) -> str:
    offset = {18: 80, 19: 0, 20: 20, 21: 40}[birth.year // 100]
    return f"{birth.year % 100:02d}{birth.month + offset:02d}{birth.day:02d}"


def make_pesel(birth: date, serial: int) -> str:
    body = pesel_date(birth) + f"{serial % 10000:04d}"
    return body + str((10 - sum(int(c) * w for c, w in zip(body, (1, 3, 7, 9, 1, 3, 7, 9, 1, 3), strict=True)) % 10) % 10)


def validate_nip(nip: str) -> str:
    v = re.sub(r"[\s-]", "", nip or "").removeprefix("PL")
    if not re.fullmatch(r"\d{10}", v) or sum(int(c) * w for c, w in zip(v, (6, 5, 7, 2, 3, 4, 5, 6, 7), strict=False)) % 11 != int(v[9]):
        raise DomainError("INVALID_NIP")
    return v


def validate_regon(regon: str) -> str:
    v = re.sub(r"[\s-]", "", regon or "")
    if not re.fullmatch(r"\d{9}|\d{14}", v) or sum(int(c) * w for c, w in zip(v[:8], (8, 9, 2, 3, 4, 5, 6, 7), strict=True)) % 11 % 10 != int(v[8]):
        raise DomainError("INVALID_REGON")
    return v


def isin_check_digit(body: str) -> str:
    digits = "".join(str(int(c, 36)) for c in body)
    total = 0
    for i, c in enumerate(reversed(digits)):
        n = int(c) * (2 if i % 2 == 0 else 1)
        total += n - 9 if n > 9 else n
    return str((10 - total % 10) % 10)
