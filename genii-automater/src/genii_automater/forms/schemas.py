"""Structured representation of forms, mappings and completed drafts."""

from __future__ import annotations

import hashlib
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field

from ..documents.provenance import Provenance
from ..security.audit import canonical


class FieldType(StrEnum):
    TEXT = "text"
    MULTILINE = "multiline"
    EMAIL = "email"
    PHONE = "phone"
    URL = "url"
    DATE = "date"
    NUMBER = "number"
    INTEGER = "integer"
    CURRENCY = "currency"
    PERCENTAGE = "percentage"
    ADDRESS = "address"
    POSTCODE = "postcode"
    COUNTRY = "country"
    SELECT = "select"
    MULTISELECT = "multiselect"
    RADIO = "radio"
    CHECKBOX = "checkbox"
    FILE = "file"
    SIGNATURE = "signature"
    PASSWORD = "password"  # noqa: S105 - a field type


class FieldOption(BaseModel):
    value: str
    label: str


class Condition(BaseModel):
    """The field applies only while another field holds one of ``values``."""

    field: str
    values: list[str] = Field(default_factory=list)


class FormField(BaseModel):
    name: str
    label: str
    type: FieldType = FieldType.TEXT
    required: bool = False
    options: list[FieldOption] = Field(default_factory=list)
    pattern: str | None = None
    minimum: str | None = None
    maximum: str | None = None
    min_length: int | None = None
    max_length: int | None = None
    accept: str | None = None
    date_format: str | None = None
    placeholder: str = ""
    help: str = ""
    section: str = ""
    page: int = 1
    condition: Condition | None = None
    #: Present in the form but not currently displayed; its rule was not declared in the markup.
    hidden: bool = False
    #: A declaration, consent or signature. Only a person can give one, so it is never mapped from data.
    attestation: bool = False
    read_only: bool = False
    current_value: str | None = None
    #: How the filler finds the field again. Opaque outside the recogniser/filler pair for the form type.
    locator: dict[str, Any] = Field(default_factory=dict)


class FormSchema(BaseModel):
    form_name: str
    source: str
    source_type: Literal["html", "web", "pdf", "pdf_flat", "xlsx", "docx"]
    fields: list[FormField]
    pages: int = 1
    notes: list[str] = Field(default_factory=list)

    @property
    def fingerprint(self) -> str:
        """Identifies the form's structure, so a changed form is noticed before submission."""
        shape = [(f.name, f.label, f.type, f.required, [o.value for o in f.options]) for f in self.fields]
        return hashlib.sha256(canonical(shape).encode()).hexdigest()[:24]

    def field(self, name: str) -> FormField | None:
        return next((f for f in self.fields if f.name == name), None)


class SourceValue(BaseModel):
    """One known fact, e.g. key 'Registered office address' with its value and origin."""

    key: str
    value: Any
    source: Provenance = Field(default_factory=Provenance)


class SourceRecord(BaseModel):
    """Everything known about one subject (one company, one applicant)."""

    name: str
    values: list[SourceValue]


MappingStatus = Literal["mapped", "review", "missing", "conflict", "attestation", "not_applicable", "optional_blank"]


class FieldMapping(BaseModel):
    field: str
    label: str
    status: MappingStatus
    value: Any = None
    raw_value: Any = None
    source_key: str | None = None
    source: Provenance | None = None
    confidence: float = 0.0
    reason: str = ""
    alternatives: list[dict[str, Any]] = Field(default_factory=list)


class FormIssue(BaseModel):
    field: str | None = None
    severity: Literal["error", "warning"] = "error"
    code: str
    message: str


class FormDraft(BaseModel):
    """A prepared, validated form. ``ready`` means complete apart from human attestations and submission."""

    form: FormSchema
    subject: str
    mappings: list[FieldMapping]
    issues: list[FormIssue] = Field(default_factory=list)
    ready: bool = False

    @property
    def values(self) -> dict[str, Any]:
        return {m.field: m.value for m in self.mappings if m.status == "mapped" and m.value is not None}

    @property
    def attestations(self) -> list[FieldMapping]:
        return [m for m in self.mappings if m.status == "attestation"]

    @property
    def needs_input(self) -> list[FieldMapping]:
        """Fields only a person can settle before the form can go further."""
        blocked = {i.field for i in self.issues if i.severity == "error" and i.field}
        return [m for m in self.mappings if m.status in ("review", "conflict", "missing") or m.field in blocked]

    @property
    def confidence(self) -> float:
        scores = [m.confidence for m in self.mappings if m.status == "mapped"]
        return round(sum(scores) / len(scores), 3) if scores else 0.0

    def digest(self) -> str:
        body = {"form": self.form.fingerprint, "values": self.values}
        return hashlib.sha256(canonical(body).encode()).hexdigest()
