"""The form engine: analyse, map, validate, prepare."""

from __future__ import annotations

from typing import Any

from ..documents.provenance import Provenance
from .adapt import adapt_value
from .mapper import FieldMapper, LabelSimilarity
from .ontology import normalise
from .schemas import FieldMapping, FormDraft, FormField, FormSchema, SourceRecord
from .validator import validate_form, validate_value


class FormEngine:
    def __init__(
        self,
        *,
        auto_accept: float = 0.85,
        review: float = 0.55,
        similarity: LabelSimilarity | None = None,
        day_first: bool = True,
    ) -> None:
        self.auto_accept, self.review = auto_accept, review
        self.similarity, self.day_first = similarity, day_first

    def prepare(
        self,
        form: FormSchema,
        record: SourceRecord,
        *,
        provided: dict[str, Any] | None = None,
        approved_mappings: dict[str, str] | None = None,
    ) -> FormDraft:
        """Map and validate. ``provided`` holds answers a person gave for fields that could not be settled."""
        mapper = FieldMapper(
            auto_accept=self.auto_accept, review=self.review, similarity=self.similarity,
            approved=approved_mappings, day_first=self.day_first,
        )  # fmt: skip
        by_label = {f.label.lower(): f.name for f in form.fields}
        answers = {by_label.get(str(k).lower(), k): v for k, v in (provided or {}).items()}
        # Answers join the record first, so conditional fields see them.
        mappings = mapper.map_form(form, record)
        if answers:
            overridden = {n: _answered(form.field(n), v, self.day_first) for n, v in answers.items() if form.field(n)}
            gates = {m.field: overridden.get(m.field, m) for m in mappings}
            mappings = [self._regate(f, gates, mapper, record, overridden) for f in form.fields]
        issues = validate_form(form, mappings)
        ready = not any(i.severity == "error" for i in issues) and not any(
            m.status in ("missing", "conflict") for m in mappings
        )
        return FormDraft(form=form, subject=record.name, mappings=mappings, issues=issues, ready=ready)

    @staticmethod
    def _regate(
        field: FormField,
        gates: dict[str, FieldMapping],
        mapper: FieldMapper,
        record: SourceRecord,
        overridden: dict[str, FieldMapping],
    ) -> FieldMapping:
        if field.name in overridden:
            return overridden[field.name]
        current = gates[field.name]
        if field.condition is None:
            return current
        gate = gates.get(field.condition.field)
        shown = gate is not None and str(gate.value).lower() in {v.lower() for v in field.condition.values or ["true"]}
        if shown and current.status == "not_applicable":
            return mapper.map_field(field, record)
        if not shown and current.status != "not_applicable":
            return FieldMapping(
                field=field.name, label=field.label, status="not_applicable", reason="condition not met"
            )
        return current

    @staticmethod
    def learned_mappings(draft: FormDraft) -> dict[str, str]:
        """Label-to-source pairs from an approved draft. Keys only; the values themselves are not kept."""
        return {
            normalise(m.label): normalise(m.source_key)
            for m in draft.mappings
            if m.status == "mapped" and m.source_key and m.source and m.source.method not in ("derived", "user")
        }


def _answered(field: FormField | None, value: Any, day_first: bool) -> FieldMapping:
    assert field is not None
    base: dict[str, Any] = {"field": field.name, "label": field.label, "source_key": field.label}
    source = Provenance(method="user")
    if field.attestation:
        # An attestation is given at approval time, bound to the exact wording, not as an ordinary answer.
        return FieldMapping(field=field.name, label=field.label, status="attestation",
                            reason="a declaration, consent or signature must be given by a person")  # fmt: skip
    if value in (None, ""):
        status = "missing" if field.required else "optional_blank"
        return FieldMapping(field=field.name, label=field.label, status=status, reason="left blank by the user")
    adapted = adapt_value(value, field, day_first=day_first)
    problems = [] if adapted.ok else [adapted.note]
    problems += [i.message for i in validate_value(field, adapted.value)] if adapted.ok else []
    if problems:
        return FieldMapping(**base, status="review", raw_value=value, source=source, reason="; ".join(problems))
    return FieldMapping(
        **base, status="mapped", value=adapted.value, raw_value=value, source=source, confidence=1.0,
        reason="provided by the user",
    )  # fmt: skip
