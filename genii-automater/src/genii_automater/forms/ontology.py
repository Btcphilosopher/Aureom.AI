"""What business form labels mean.

Two labels match when they name the same concept, however they are worded. Concepts that sound alike
but differ in fact (legal name and trading name, registered and delivery address) are kept apart, so
similar wording alone can never put one in the other's place.
"""

from __future__ import annotations

import re
from functools import lru_cache

from rapidfuzz import fuzz

from .schemas import FieldType

# concept -> (type, aliases)
CONCEPTS: dict[str, tuple[FieldType, list[str]]] = {
    "company_name": (FieldType.TEXT, [
        "company name", "legal name", "registered name", "company legal name", "full legal name of company",
        "registered company name", "organisation name", "business name", "legal entity name", "company",
        "name of organisation", "employer name"]),
    "trading_name": (FieldType.TEXT, ["trading name", "trading as", "doing business as", "dba", "trade name", "brand name"]),
    "company_number": (FieldType.TEXT, [
        "company number", "company registration number", "registration number", "companies house number", "crn",
        "registered number", "incorporation number", "company reg number", "company id number"]),
    "vat_number": (FieldType.TEXT, [
        "vat number", "vat registration number", "vat id", "vat reg number", "tax registration number", "gst number"]),
    "vat_registered": (FieldType.CHECKBOX, ["vat registered", "is company vat registered", "registered for vat"]),
    "tax_id": (FieldType.TEXT, ["tax id", "utr", "unique taxpayer reference", "ein", "tax identification number"]),
    "duns_number": (FieldType.TEXT, ["duns number", "duns", "d u n s number"]),
    "legal_form": (FieldType.TEXT, ["legal form", "company type", "type of company", "business type", "legal status",
                                    "entity type", "type of organisation", "business structure"]),
    "incorporation_date": (FieldType.DATE, [
        "date of incorporation", "incorporation date", "date established", "date of registration", "date founded",
        "company formation date", "date company formed"]),
    "industry": (FieldType.TEXT, ["industry", "sector", "industry sector", "nature of business", "business sector",
                                  "line of business", "main business activity"]),
    "sic_code": (FieldType.TEXT, ["sic code", "sic", "industry code", "nace code"]),
    "annual_turnover": (FieldType.CURRENCY, [
        "annual turnover", "turnover", "annual revenue", "yearly revenue", "annual sales", "gross annual turnover",
        "last financial year turnover", "revenue last financial year"]),
    "employee_count": (FieldType.INTEGER, [
        "number of employees", "employees", "headcount", "staff count", "company size", "employee count",
        "number of staff", "full time employees", "total employees"]),
    "registered_address": (FieldType.ADDRESS, [
        "registered address", "registered office address", "company registered address", "registered office",
        "legal address", "head office address", "headquarters address", "principal place of business"]),
    "address": (FieldType.ADDRESS, ["address", "company address", "full address", "business address", "postal address",
                                    "correspondence address", "mailing address", "home address"]),
    "trading_address": (FieldType.ADDRESS, ["trading address", "operating address", "premises address", "site address"]),
    "billing_address": (FieldType.ADDRESS, ["billing address", "invoice address", "accounts address"]),
    "delivery_address": (FieldType.ADDRESS, ["delivery address", "shipping address", "ship to address"]),
    "address_line1": (FieldType.TEXT, ["address line 1", "street address", "address 1", "street", "building and street"]),
    "address_line2": (FieldType.TEXT, ["address line 2", "address 2", "apartment suite unit"]),
    "city": (FieldType.TEXT, ["city", "town", "town city", "town or city", "post town", "locality"]),
    "county": (FieldType.TEXT, ["county", "state", "region", "province", "state province region"]),
    "postcode": (FieldType.POSTCODE, ["postcode", "post code", "zip", "zip code", "postal code"]),
    "country": (FieldType.COUNTRY, ["country", "country of registration", "country of incorporation",
                                    "country of residence", "registered country"]),
    "contact_name": (FieldType.TEXT, [
        "contact name", "primary contact", "main contact", "contact person", "primary contact name",
        "name of contact", "key contact", "account manager name", "contact"]),
    "contact_role": (FieldType.TEXT, ["job title", "position", "role", "contact role", "contact job title", "title position",
                                      "contact position", "position in company"]),
    "contact_email": (FieldType.EMAIL, [
        "email", "email address", "contact email", "contact email address", "e mail", "primary email", "work email",
        "business email", "primary contact email"]),
    "accounts_email": (FieldType.EMAIL, ["accounts email", "remittance email", "finance email", "billing email",
                                         "invoice email", "accounts payable email", "accounts receivable email"]),
    "contact_phone": (FieldType.PHONE, [
        "telephone", "phone", "telephone number", "phone number", "contact number", "contact telephone",
        "contact phone", "business telephone", "daytime telephone", "primary contact phone"]),
    "mobile": (FieldType.PHONE, ["mobile", "mobile number", "cell phone", "mobile telephone number"]),
    "website": (FieldType.URL, ["website", "web address", "company website", "url", "homepage", "website url"]),
    "bank_name": (FieldType.TEXT, ["bank name", "name of bank", "bank"]),
    "account_name": (FieldType.TEXT, ["account name", "bank account name", "account holder", "name on account",
                                      "account holder name", "beneficiary name"]),
    "sort_code": (FieldType.TEXT, ["sort code", "bank sort code", "branch sort code"]),
    "account_number": (FieldType.TEXT, ["account number", "bank account number"]),
    "iban": (FieldType.TEXT, ["iban", "international bank account number"]),
    "bic": (FieldType.TEXT, ["bic", "swift", "swift code", "bic swift code", "swift bic"]),
    "currency": (FieldType.TEXT, ["currency", "trading currency", "preferred currency", "invoicing currency"]),
    "payment_terms": (FieldType.TEXT, ["payment terms", "credit terms", "standard payment terms", "payment terms days"]),
    "insurance_provider": (FieldType.TEXT, ["insurer", "insurance provider", "insurance company", "name of insurer"]),
    "insurance_policy": (FieldType.TEXT, ["insurance policy number", "policy number", "insurance policy"]),
    "insurance_expiry": (FieldType.DATE, ["insurance expiry date", "insurance expiry", "policy expiry date",
                                          "insurance valid until", "policy end date"]),
    "insurance_cover": (FieldType.CURRENCY, ["insurance cover", "level of cover", "public liability cover",
                                             "public liability insurance", "sum insured"]),
    "first_name": (FieldType.TEXT, ["first name", "given name", "forename", "given names", "christian name"]),
    "last_name": (FieldType.TEXT, ["last name", "surname", "family name"]),
    "full_name": (FieldType.TEXT, ["full name", "name", "applicant name", "your name", "customer name", "name of applicant"]),
    "date_of_birth": (FieldType.DATE, ["date of birth", "dob", "birth date"]),
    "nationality": (FieldType.TEXT, ["nationality", "citizenship"]),
    "ni_number": (FieldType.TEXT, ["national insurance number", "ni number", "nino", "social security number", "ssn"]),
    "start_date": (FieldType.DATE, ["start date", "available from", "commencement date", "date available"]),
    "end_date": (FieldType.DATE, ["end date", "finish date", "termination date"]),
    "products_services": (FieldType.MULTILINE, [
        "products and services", "goods or services supplied", "description of goods or services",
        "products services supplied", "services provided", "description of services", "goods services offered"]),
    "certifications": (FieldType.TEXT, ["certifications", "accreditations", "quality certifications", "iso certifications"]),
    "purchase_order": (FieldType.TEXT, ["purchase order number", "po number", "purchase order"]),
    "invoice_number": (FieldType.TEXT, ["invoice number", "invoice no", "invoice reference", "bill number", "invoice id"]),
    "invoice_date": (FieldType.DATE, ["invoice date", "date of invoice", "date of issue", "bill date"]),
    "due_date": (FieldType.DATE, ["due date", "payment due", "payment due date", "date due"]),
    "net_amount": (FieldType.CURRENCY, ["net amount", "net total", "amount before tax", "subtotal"]),
    "tax_amount": (FieldType.CURRENCY, ["tax amount", "vat amount", "total vat", "total tax"]),
    "gross_amount": (FieldType.CURRENCY, ["gross amount", "gross total", "total due", "amount due", "invoice total", "total amount"]),
    "customer_reference": (FieldType.TEXT, ["customer reference", "reference", "your reference", "account reference"]),
}  # fmt: skip

#: Concepts where one can stand in for the other when nothing better exists. The value goes to review
#: rather than being accepted, unless the score clears the auto-accept threshold.
RELATED: dict[frozenset[str], float] = {
    frozenset({"address", "registered_address"}): 0.88,
    frozenset({"address", "trading_address"}): 0.7,
    frozenset({"address", "billing_address"}): 0.65,
    frozenset({"address", "delivery_address"}): 0.65,
    frozenset({"registered_address", "trading_address"}): 0.55,
    frozenset({"registered_address", "billing_address"}): 0.55,
    frozenset({"contact_name", "full_name"}): 0.88,
    frozenset({"contact_phone", "mobile"}): 0.72,
    frozenset({"contact_email", "accounts_email"}): 0.6,
    frozenset({"company_name", "account_name"}): 0.6,
    frozenset({"company_name", "trading_name"}): 0.45,
    frozenset({"company_name", "full_name"}): 0.4,
    frozenset({"tax_id", "vat_number"}): 0.3,
}

_ABBREVIATIONS = {
    "no": "number", "num": "number", "nr": "number", "nbr": "number", "tel": "telephone", "ph": "phone",
    "addr": "address", "add": "address", "co": "company", "reg": "registered", "regd": "registered", "org": "organisation",
    "organization": "organisation", "qty": "quantity", "dept": "department", "acct": "account", "acc": "account",
    "a": "", "c": "", "cust": "customer", "inc": "incorporation", "yr": "year", "emp": "employees", "ref": "reference",
    "mob": "mobile", "fax": "fax",
}  # fmt: skip
_COMPANY_WORDS = {"supplier", "vendor", "business", "firm", "organisation", "applicant company", "your company"}
_STOP = {"the", "of", "your", "you", "please", "enter", "provide", "state", "give", "a", "an", "for", "is", "are", "in",
         "at", "s", "if", "applicable", "optional", "required", "details", "and", "or", "to", "what", "as", "field"}  # fmt: skip
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_HINT = re.compile(r"\([^)]*\)|\*|\brequired\b|\boptional\b", re.I)


@lru_cache(maxsize=8192)
def normalise(label: str) -> str:
    """Lower-case content words with abbreviations expanded: ``Co. Reg No*`` -> ``company registered number``."""
    text = _CAMEL.sub(" ", _HINT.sub(" ", label))
    words = re.findall(r"[a-z0-9]+", text.lower().replace("'s", ""))
    out = []
    for i, w in enumerate(words):
        if w in ("a", "c") and i + 1 < len(words) and words[i + 1] in ("c", "number"):  # "A/C number"
            if w == "a":
                out.append("account")
            continue
        w = _ABBREVIATIONS.get(w, w)
        if w in _STOP and not (w == "state" and len(words) <= 2):
            continue
        out.append("company" if w in _COMPANY_WORDS else w)
    deduped = [w for i, w in enumerate(out) if w and (i == 0 or w != out[i - 1])]
    return " ".join(deduped)


@lru_cache(maxsize=1)
def _aliases() -> list[tuple[str, frozenset[str], str]]:
    seen: dict[str, str] = {}
    for concept, (_, names) in CONCEPTS.items():
        for name in [concept.replace("_", " "), *names]:
            seen.setdefault(normalise(name), concept)
    return [(alias, frozenset(alias.split()), concept) for alias, concept in seen.items()]


@lru_cache(maxsize=8192)
def concept_of(label: str) -> tuple[str | None, float]:
    """The concept a label names, and how sure that is (0 to 1)."""
    norm = normalise(label)
    if not norm:
        return None, 0.0
    tokens = frozenset(norm.split())
    best: tuple[float, int, str | None] = (0.0, 0, None)
    for alias, alias_tokens, concept in _aliases():
        if norm == alias:
            score = 1.0
        elif tokens == alias_tokens:
            score = 0.97
        elif len(alias_tokens) >= 2 and alias_tokens < tokens:
            score = 0.95 - 0.05 * (len(tokens) - len(alias_tokens))
        else:
            ratio = fuzz.ratio(norm, alias) / 100
            score = ratio * 0.95 if ratio >= 0.88 and len(alias) >= 6 else 0.0
        if (score, len(alias_tokens)) > best[:2]:
            best = (score, len(alias_tokens), concept)
    return (best[2], round(best[0], 3)) if best[0] >= 0.7 else (None, 0.0)


_GENERIC = {"name", "number", "address", "date", "email", "email address", "telephone", "phone", "type", "title",
            "reference", "company", "start", "end", "expiry date", "phone number", "telephone number"}  # fmt: skip


def concept_in_context(label: str, section: str = "") -> tuple[str | None, float]:
    """Use the section heading when the label alone is generic: 'Bank details' + 'Account name'."""
    norm = normalise(label)
    if section and norm in {normalise(g) for g in _GENERIC}:
        concept, score = concept_of(f"{section} {label}")
        if concept and score >= 0.85:
            return concept, round(score * 0.98, 3)
    return concept_of(label)


def type_from_label(label: str) -> FieldType | None:
    concept, score = concept_of(label)
    if concept and score >= 0.85:
        kind = CONCEPTS[concept][0]
        return None if kind in (FieldType.CHECKBOX, FieldType.TEXT) else kind
    low = f" {normalise(label)} "
    for words, kind in (
        ((" email ", " mail "), FieldType.EMAIL),
        ((" telephone ", " phone ", " mobile "), FieldType.PHONE),
        ((" date ", " dob "), FieldType.DATE),
        ((" postcode ", " zip "), FieldType.POSTCODE),
        ((" website ", " url "), FieldType.URL),
        ((" percentage ", " percent "), FieldType.PERCENTAGE),
        ((" amount ", " turnover ", " revenue ", " salary ", " price ", " gbp "), FieldType.CURRENCY),
        ((" address ",), FieldType.ADDRESS),
        ((" signature ", " signed "), FieldType.SIGNATURE),
    ):
        if any(w in low for w in words):
            return kind
    return None


_ATTEST = re.compile(
    r"\bI\s+(hereby\s+)?(confirm|agree|declare|certify|consent|accept|acknowledge|authori[sz]e|understand|have read)\b"
    r"|\bwe\s+(hereby\s+)?(confirm|agree|declare|certify|consent|accept)\b"
    r"|terms (and|&) conditions|\bdeclaration\b|\bsignature\b|\bsigned\b|\bopt[- ]?in\b|\bconsent\b",
    re.I,
)


def is_attestation(label: str, kind: FieldType) -> bool:
    return kind == FieldType.SIGNATURE or (
        kind in (FieldType.CHECKBOX, FieldType.TEXT, FieldType.RADIO) and bool(_ATTEST.search(label))
    )
