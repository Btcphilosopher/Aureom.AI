"""Matches what is known to what a form asks for, with a confidence and a source for every value."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Protocol

from rapidfuzz import fuzz

from ..documents import values
from ..documents.provenance import Provenance
from .adapt import adapt_value, plain
from .ontology import CONCEPTS, RELATED, concept_in_context, concept_of, normalise
from .schemas import FieldMapping, FieldType, FormField, FormSchema, SourceRecord, SourceValue


class LabelSimilarity(Protocol):
    """Optional semantic scorer (see ``intelligence.embeddings``)."""

    def similarity(self, a: str, b: str) -> float: ...


@dataclass(frozen=True)
class Candidate:
    value: SourceValue
    score: float
    reason: str


class FieldMapper:
    def __init__(
        self,
        *,
        auto_accept: float = 0.85,
        review: float = 0.55,
        similarity: LabelSimilarity | None = None,
        approved: dict[str, str] | None = None,
        day_first: bool = True,
    ) -> None:
        self.auto_accept = auto_accept
        self.review = review
        self.similarity = similarity
        #: Normalised form label -> normalised source key, from mappings a person has approved before.
        self.approved = approved or {}
        self.day_first = day_first

    def label_score(self, field: FormField, key: str) -> tuple[float, str]:
        label = field.label or field.name
        a, b = normalise(label), normalise(key)
        if self.approved.get(a) == b and b:
            return 0.99, "previously approved mapping"
        if a and a == b:
            return 1.0, "same label"
        field_concept, fs = concept_in_context(label, field.section)
        if field_concept is None and field.name:
            field_concept, fs = concept_of(field.name)
            fs *= 0.95
        key_concept, ks = concept_of(key)
        if field_concept and key_concept:
            strength = min(fs, ks)
            meaning = field_concept.replace("_", " ")
            if field_concept == key_concept:
                return round(0.97 * strength, 3), f"both mean '{meaning}'"
            related = RELATED.get(frozenset({field_concept, key_concept}))
            if related:
                return round(related * strength, 3), f"'{key}' is related to '{meaning}' but not the same"
            return 0.0, "different meaning"
        lexical = max(fuzz.token_sort_ratio(a, b), 0.9 * fuzz.token_set_ratio(a, b) if len(b.split()) > 1 else 0) / 100
        score, reason = (lexical * 0.9 if lexical >= 0.6 else 0.0), "similar wording"
        if self.similarity:
            semantic = self.similarity.similarity(label, key) * 0.84
            if semantic > score:
                score, reason = semantic, "similar meaning"
        return round(score, 3), reason

    def candidates(self, field: FormField, record: SourceRecord) -> list[Candidate]:
        out = []
        for sv in record.values:
            if sv.value in (None, ""):
                continue
            score, reason = self.label_score(field, sv.key)
            if score >= self.review * 0.8:
                out.append(Candidate(sv, score, reason))
        out.extend(self._derived(field, record, out))
        return sorted(out, key=lambda c: -c.score)

    def _derived(self, field: FormField, record: SourceRecord, direct: list[Candidate]) -> list[Candidate]:
        """Values assembled from, or found inside, other known values."""
        if any(c.score >= self.auto_accept for c in direct):
            return []
        concept, strength = concept_in_context(field.label or field.name, field.section)
        if concept is None:
            return []
        known: dict[str, SourceValue] = {}
        for sv in record.values:
            c, s = concept_of(sv.key)
            if c and s >= 0.85 and sv.value not in (None, ""):
                known.setdefault(c, sv)

        def derived(key: str, value: str, score: float, reason: str, parts: list[SourceValue]) -> list[Candidate]:
            source = Provenance(
                document=parts[0].source.document,
                sha256=parts[0].source.sha256,
                method="derived",
                excerpt="from " + ", ".join(p.key for p in parts),
            )
            return [Candidate(SourceValue(key=key, value=value, source=source), round(score * strength, 3), reason)]

        if concept in ("registered_address", "address", "billing_address"):
            order = ("address_line1", "address_line2", "city", "county", "postcode", "country")
            parts = [known[c] for c in order if c in known]
            if "address_line1" in known and "postcode" in known:
                score = 0.92 if concept != "billing_address" else 0.6
                return derived(
                    "address lines",
                    ", ".join(plain(p.value) for p in parts),
                    score,
                    "assembled from address parts",
                    parts,
                )
        whole = known.get("registered_address") or known.get("address")
        if concept == "postcode" and whole and (m := values.UK_POSTCODE.search(plain(whole.value))):
            return derived(whole.key, f"{m[1].upper()} {m[2].upper()}", 0.93, "postcode found in the address", [whole])
        if concept in ("address_line1", "city") and whole:
            bits = [b.strip() for b in re.split(r"[,\n]", plain(whole.value)) if b.strip()]
            bits = [b for b in bits if not values.UK_POSTCODE.fullmatch(b)]
            if concept == "address_line1" and len(bits) >= 2:
                return derived(whole.key, bits[0], 0.8, "first line of the address", [whole])
            if concept == "city" and len(bits) >= 3:
                return derived(
                    whole.key, bits[1] if len(bits) == 3 else bits[-2], 0.6, "taken from the address", [whole]
                )
        person = known.get("full_name") or known.get("contact_name")
        if concept in ("first_name", "last_name") and person:
            names = plain(person.value).split()
            if len(names) >= 2:
                part = names[0] if concept == "first_name" else " ".join(names[1:])
                # Splitting is only certain for two-word names.
                return derived(person.key, part, 0.9 if len(names) == 2 else 0.6, "split from the full name", [person])
        if concept in ("full_name", "contact_name") and {"first_name", "last_name"} <= known.keys():
            parts = [known["first_name"], known["last_name"]]
            return derived("full name", " ".join(plain(p.value) for p in parts), 0.95, "first and last name", parts)
        if concept == "vat_registered" and "vat_number" in known:
            return derived("VAT number", "yes", 0.9, "a VAT number is on record", [known["vat_number"]])
        return []

    def map_field(self, field: FormField, record: SourceRecord) -> FieldMapping:
        base: dict[str, Any] = {"field": field.name, "label": field.label}
        if field.attestation:
            return FieldMapping(
                **base, status="attestation", reason="a declaration, consent or signature must be given by a person"
            )
        if field.type == FieldType.PASSWORD:
            return FieldMapping(**base, status="missing", reason="passwords are never filled from data")
        if field.read_only:
            return FieldMapping(
                **base, status="not_applicable", reason="the field is read-only", value=field.current_value
            )

        usable, problems = [], []
        for cand in self.candidates(field, record):
            adapted = adapt_value(cand.value.value, field, day_first=self.day_first)
            if not adapted.ok:
                problems.append((cand, adapted.note))
                continue
            usable.append((round(cand.score * adapted.factor, 3), cand, adapted))
        usable.sort(key=lambda t: -t[0])

        if not usable or usable[0][0] < self.review:
            if problems and problems[0][0].score >= self.auto_accept:
                cand, note = problems[0]
                return FieldMapping(
                    **base, status="review", raw_value=plain(cand.value.value), source_key=cand.value.key,
                    source=cand.value.source, confidence=round(cand.score * 0.3, 3), reason=note,
                )  # fmt: skip
            status = "missing" if field.required else "optional_blank"
            return FieldMapping(**base, status=status, reason="no approved source holds this information")

        score, best, adapted = usable[0]
        alternatives = [
            {"value": a.value, "source_key": c.value.key, "source": c.value.source.describe(), "confidence": s}
            for s, c, a in usable[1:4]
        ]
        result = FieldMapping(
            **base,
            status="mapped" if score >= self.auto_accept else "review",
            value=adapted.value,
            raw_value=plain(best.value.value),
            source_key=best.value.key,
            source=best.value.source,
            confidence=score,
            reason="; ".join(r for r in (best.reason, adapted.note) if r),
            alternatives=alternatives,
        )
        # Different values with practically equal claims: a person decides, whatever the score.
        rivals = [a for s, c, a in usable[1:] if s >= score - 0.05 and _differs(a.value, adapted.value)]
        if rivals:
            listed = ", ".join(f"'{r.value}'" for r in rivals[:3])
            result.status = "conflict"
            result.reason = f"sources disagree: '{adapted.value}' or {listed}"
        elif "but not the same" in best.reason:
            # A general label ("Address") that several specific sources could answer in different ways.
            others = [
                c for _, c, a in usable[1:] if "but not the same" in c.reason and _differs(a.value, adapted.value)
            ]
            if others:
                names = " or ".join(f"'{c.value.key}'" for c in (best, *others[:2]))
                result.status, result.reason = "review", f"the label could mean {names}"
        return result

    def map_form(self, form: FormSchema, record: SourceRecord) -> list[FieldMapping]:
        mappings = {f.name: self.map_field(f, record) for f in form.fields}
        for f in form.fields:
            if f.condition is None:
                continue
            gate = mappings.get(f.condition.field)
            actual = gate.value if gate else None
            shown = {str(v).lower() for v in (actual if isinstance(actual, list) else [actual])}
            wanted = {v.lower() for v in f.condition.values} or {"true"}
            if not shown & wanted:
                mappings[f.name] = FieldMapping(
                    field=f.name, label=f.label, status="not_applicable",
                    reason=f"only asked when '{f.condition.field}' is {' or '.join(f.condition.values) or 'selected'}",
                )  # fmt: skip
        return [mappings[f.name] for f in form.fields]


def _differs(a: Any, b: Any) -> bool:
    def norm(v: Any) -> str:
        return re.sub(r"\W+", "", str(v)).lower()

    return norm(a) != norm(b)


def concept_label(concept: str) -> str:
    return CONCEPTS[concept][1][0] if concept in CONCEPTS else concept
