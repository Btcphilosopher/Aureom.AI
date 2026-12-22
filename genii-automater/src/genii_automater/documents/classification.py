"""Document type identification from weighted textual evidence. Reports 'unknown' rather than guess."""

from __future__ import annotations

import re

from pydantic import BaseModel

from .extraction import DocumentContent

_SIGNALS: dict[str, list[tuple[str, float]]] = {
    "invoice": [
        (r"\binvoice\b", 3), (r"invoice (no|number|date|#)", 3), (r"\b(vat|tax)\b", 1), (r"(amount|total|balance) due", 2),
        (r"payment terms|due date|pay by", 1.5), (r"sub-?\s?total", 1), (r"\bbill to\b", 1.5),
    ],
    "purchase_order": [
        (r"purchase order", 3.5), (r"\bp\.?o\.? (no|number)", 1.5), (r"ship to|deliver(y)? (to|address|date)", 1.5),
        (r"order date", 1.5), (r"authori[sz]ed by", 1),
    ],
    "receipt": [(r"\breceipt\b", 4), (r"\b(card|cash|visa|mastercard)\b", 1), (r"change due", 2), (r"thank you", 0.5)],
    "contract": [
        (r"\b(this )?agreement\b", 2.5), (r"\bhereby|hereinafter|whereas\b", 2), (r"governing law", 2),
        (r"terminat(e|ion)", 1), (r"\bparties\b", 1.5), (r"signed (for|by|on behalf)", 1.5), (r"liabilit(y|ies)", 1),
    ],
    "application_form": [
        (r"application form|registration form|enrol?ment form|onboarding form", 4), (r"please complete", 2),
        (r"for office use", 2), (r"_{5,}|\.{8,}", 1.5), (r"signature", 1), (r"\*\s*(are |is )?required", 2),
    ],
    "bank_statement": [
        (r"statement of account|bank statement", 4), (r"opening balance", 2), (r"closing balance", 2), (r"sort code", 1),
    ],
    "cv": [(r"curriculum vitae|\br[eé]sum[eé]\b", 4), (r"work experience|employment history", 2), (r"education", 1),
           (r"references", 0.5), (r"skills", 1)],
    "report": [(r"executive summary", 3), (r"\breport\b", 1.5), (r"key findings|recommendations|conclusion", 1.5),
               (r"\b(q[1-4]|quarter|monthly|annual)\b", 1)],
    "letter": [(r"\bdear (sir|madam|mr|mrs|ms|dr|\w+)", 3), (r"yours (sincerely|faithfully)|kind regards", 3)],
    "financial_data": [(r"\b(revenue|sales|turnover)\b", 1.5), (r"\b(region|quarter|units|target)\b", 1.5)],
}  # fmt: skip


class Classification(BaseModel):
    type: str
    confidence: float
    scores: dict[str, float]
    evidence: list[str]


def classify(doc: DocumentContent) -> Classification:
    text = f"{doc.metadata.get('title', '')}\n{doc.text}".lower()
    head = text[:400]
    scores: dict[str, float] = {}
    evidence: dict[str, list[str]] = {}
    for kind, signals in _SIGNALS.items():
        for pattern, weight in signals:
            if m := re.search(pattern, text):
                scores[kind] = scores.get(kind, 0) + weight + (weight * 0.5 if re.search(pattern, head) else 0)
                evidence.setdefault(kind, []).append(m.group().strip())
    if doc.metadata.get("form_fields", 0) >= 3:
        scores["application_form"] = scores.get("application_form", 0) + 6
        evidence.setdefault("application_form", []).append(f"{doc.metadata['form_fields']} fillable fields")
    if not scores:
        return Classification(type="unknown", confidence=0.0, scores={}, evidence=[])
    ranked = sorted(scores.items(), key=lambda kv: -kv[1])
    best, top = ranked[0]
    second = ranked[1][1] if len(ranked) > 1 else 0.0
    strength = min(1.0, top / 8)
    margin = (top - second) / top
    confidence = round(min(0.99, 0.35 * strength + 0.35 * margin + 0.3 * min(1.0, top / 5)), 3)
    rounded = {k: round(v, 2) for k, v in ranked[:5]}
    if top < 3 or confidence < 0.35:
        return Classification(type="unknown", confidence=confidence, scores=rounded, evidence=evidence[best])
    return Classification(type=best, confidence=confidence, scores=rounded, evidence=evidence[best])
