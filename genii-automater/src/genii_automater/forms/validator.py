"""Checks a mapped form before anything is filled in."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from typing import Any

from ..documents import values
from .adapt import canonical_country, truthy
from .ontology import concept_in_context
from .schemas import FieldMapping, FieldType, FormField, FormIssue, FormSchema


def validate_value(field: FormField, value: Any) -> list[FormIssue]:
    issues: list[FormIssue] = []

    def bad(code: str, message: str) -> None:
        issues.append(FormIssue(field=field.name, code=code, message=f"{field.label}: {message}"))

    if value in (None, "", []):
        return issues
    text = str(value)
    if field.type == FieldType.EMAIL and not values.EMAIL.fullmatch(text):
        bad("email", f"'{text}' is not a valid email address")
    if field.type == FieldType.DATE:
        parsed = values.parse_date(text, day_first=not (field.date_format or "").lower().startswith("mm"))
        if parsed is None:
            bad("date", f"'{text}' is not a valid date")
        else:
            low = values.parse_date(field.minimum) if field.minimum else None
            high = values.parse_date(field.maximum) if field.maximum else None
            if low and parsed.value < low.value:
                bad("range", f"{text} is earlier than {field.minimum}")
            if high and parsed.value > high.value:
                bad("range", f"{text} is later than {field.maximum}")
    if (
        field.type in (FieldType.NUMBER, FieldType.INTEGER, FieldType.CURRENCY, FieldType.PERCENTAGE)
        and not field.options
    ):
        number = values.parse_number(text)
        if number is None:
            bad("number", f"'{text}' is not a number")
        else:
            if field.minimum not in (None, "") and number < Decimal(str(field.minimum)):
                bad("range", f"{text} is below the minimum of {field.minimum}")
            if field.maximum not in (None, "") and number > Decimal(str(field.maximum)):
                bad("range", f"{text} is above the maximum of {field.maximum}")
            if field.type == FieldType.CURRENCY and number < 0:
                bad("range", f"{text} is negative")
            if field.type == FieldType.PERCENTAGE and not 0 <= number <= 100:
                bad("range", f"{text} is not between 0 and 100")
    if field.options and field.type not in (FieldType.CHECKBOX,):
        allowed = {o.value for o in field.options}
        for item in value if isinstance(value, list) else [value]:
            if str(item) not in allowed:
                bad("option", f"'{item}' is not one of the choices")
    if field.pattern and isinstance(value, str):
        try:
            if not re.fullmatch(field.pattern, text):
                bad(
                    "pattern",
                    f"'{text}' is not in the format the form expects" + (f" ({field.help})" if field.help else ""),
                )
        except re.error:
            pass  # a browser-only regular expression; the browser itself checks it when the page is filled
    if field.min_length and len(text) < field.min_length:
        bad("length", f"must be at least {field.min_length} characters")
    if field.max_length and len(text) > field.max_length:
        bad("length", f"must be at most {field.max_length} characters")
    return issues


def validate_form(form: FormSchema, mappings: list[FieldMapping], *, today: date | None = None) -> list[FormIssue]:
    issues: list[FormIssue] = []
    by_concept: dict[str, tuple[FormField, Any]] = {}
    for field, m in zip(form.fields, mappings, strict=True):
        if m.status == "missing":
            issues.append(
                FormIssue(field=field.name, code="missing", message=f"{field.label}: required, and {m.reason}")
            )
        elif m.status == "conflict":
            issues.append(FormIssue(field=field.name, code="conflict", message=f"{field.label}: {m.reason}"))
        elif m.status == "review":
            severity = "error" if field.required else "warning"
            issues.append(
                FormIssue(
                    field=field.name,
                    code="uncertain_mapping",
                    severity=severity,  # type: ignore[arg-type]
                    message=f"{field.label}: needs checking ({m.confidence:.0%} confident) - {m.reason}",
                )
            )
        if m.status == "mapped":
            issues.extend(validate_value(field, m.value))
            concept, score = concept_in_context(field.label or field.name, field.section)
            if concept and score >= 0.8:
                by_concept.setdefault(concept, (field, m.value))
    issues.extend(_cross_checks(form, mappings, by_concept, today or date.today()))
    return issues


def _cross_checks(
    form: FormSchema, mappings: list[FieldMapping], known: dict[str, tuple[FormField, Any]], today: date
) -> list[FormIssue]:
    out: list[FormIssue] = []

    def contradiction(field: FormField, message: str) -> None:
        out.append(FormIssue(field=field.name, code="contradiction", message=message))

    def day(concept: str) -> date | None:
        if concept not in known:
            return None
        parsed = values.parse_date(known[concept][1])
        return parsed.value if parsed else None

    start, end = day("start_date"), day("end_date")
    if start and end and end < start:
        contradiction(known["end_date"][0], f"the end date {end} is before the start date {start}")
    for concept, what in (("incorporation_date", "date of incorporation"), ("date_of_birth", "date of birth")):
        if (d := day(concept)) and d > today:
            contradiction(known[concept][0], f"the {what} {d} is in the future")
    if (d := day("insurance_expiry")) and d < today:
        out.append(
            FormIssue(
                field=known["insurance_expiry"][0].name, severity="warning", code="expired",
                message=f"the insurance expired on {d}",
            )
        )  # fmt: skip
    if "vat_registered" in known and "vat_number" in known and truthy(known["vat_registered"][1]) is False:
        contradiction(known["vat_number"][0], "a VAT number is given but the company is marked as not VAT registered")
    country = canonical_country(str(known["country"][1])) if "country" in known else None
    if country and "vat_number" in known:
        prefix = re.match(r"[A-Za-z]{2}", str(known["vat_number"][1]))
        named = canonical_country(prefix.group()) if prefix else None
        if named and named != country:
            contradiction(
                known["vat_number"][0],
                f"the VAT number belongs to {named.title()} but the country is {country.title()}",
            )
    if country and country != "united kingdom" and "postcode" in known:
        if values.UK_POSTCODE.fullmatch(str(known["postcode"][1])):
            contradiction(known["postcode"][0], f"a UK postcode is given but the country is {country.title()}")
    # "Confirm email" style fields must repeat the first value exactly.
    named_values = {m.field: m for m in mappings if m.status == "mapped"}
    for field in form.fields:
        if re.search(r"\b(confirm|re-?enter|repeat)\b", field.label, re.I) and field.name in named_values:
            base = re.sub(r"\b(confirm|re-?enter|repeat)\b", "", field.label, flags=re.I).strip().lower()
            for other in form.fields:
                if other.name != field.name and base and base in other.label.lower() and other.name in named_values:
                    if named_values[other.name].value != named_values[field.name].value:
                        contradiction(field, f"{field.label} does not match {other.label}")
    return out
