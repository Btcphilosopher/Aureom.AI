"""Form recognition, mapping, validation and completion."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import pytest
from openpyxl import load_workbook

from genii_automater.core.errors import GeniiError
from genii_automater.forms.engine import FormEngine
from genii_automater.forms.filler import fill_file
from genii_automater.forms.recognizer import recognise_file, recognise_html
from genii_automater.forms.schemas import FieldType, FormSchema, SourceRecord
from genii_automater.forms.sources import load_source, merge_records, record_from_dict
from genii_automater.testenv import samples

HTML = """
<title>Supplier details</title>
<form>
 <fieldset><legend>Company</legend>
  <label for=n>Registered company name *</label><input id=n name=company required maxlength=60>
  <label for=t>Company type</label>
  <select id=t name=ctype required><option value="">Select…</option><option value=ltd>Limited company</option>
   <option value=llp>Limited liability partnership</option><option value=sole>Sole trader</option></select>
  <label for=v>Is the company VAT registered?</label>
  <select id=v name=vat_registered required><option value="">Select…</option><option>Yes</option><option>No</option></select>
  <div data-show-when="vat_registered=Yes"><label for=vn>VAT number</label><input id=vn name=vat_no required></div>
  <label for=y>Year established</label><input id=y name=year type=number min=1800 max=2100>
 </fieldset>
 <fieldset><legend>Preferred contact method</legend>
  <label><input type=radio name=method value=email required> Email</label>
  <label><input type=radio name=method value=phone> Telephone</label></fieldset>
 <label for=e>Contact email *</label><input id=e name=email type=email required>
 <label for=w>Insurance certificate</label><input id=w name=cert type=file accept=".pdf" required>
 <label><input type=checkbox name=agree required> I agree to the supplier terms and conditions</label>
 <input type=hidden name=csrf value=x><button type=submit>Submit registration</button>
</form>"""


def html_form(html: str = HTML) -> FormSchema:
    return recognise_html(html, name="Supplier details", source="test.html")


def record(**values: Any) -> SourceRecord:
    return record_from_dict({k.replace("_", " "): v for k, v in values.items()}, name="Test Ltd")


def status(draft: Any) -> dict[str, str]:
    return {m.field: m.status for m in draft.mappings}


# --- recognition ---------------------------------------------------------------------------------


def test_html_form_structure() -> None:
    form = html_form()
    by = {f.name: f for f in form.fields}
    assert set(by) == {"company", "ctype", "vat_registered", "vat_no", "year", "method", "email", "cert", "agree"}
    assert by["company"].label == "Registered company name" and by["company"].required
    assert by["company"].max_length == 60 and by["company"].section == "Company"
    assert next(o.label for o in by["ctype"].options) == "Limited company", "the 'Select…' prompt is not an option"
    assert by["vat_no"].condition is not None and by["vat_no"].condition.values == ["Yes"]
    assert by["method"].type == FieldType.RADIO and [o.value for o in by["method"].options] == ["email", "phone"]
    assert by["method"].label == "Preferred contact method"
    assert by["cert"].type == FieldType.FILE and by["cert"].accept == ".pdf"
    assert by["agree"].attestation, "terms and conditions are for a person to accept"


@pytest.mark.parametrize(
    ("name", "kind", "count"),
    [("supplier-form.pdf", "pdf", 20), ("flat-form.pdf", "pdf_flat", 8), ("supplier-form.xlsx", "xlsx", 9),
     ("supplier-form.docx", "docx", 8)],
)  # fmt: skip
def test_file_forms_are_recognised(sample_dir: Path, name: str, kind: str, count: int) -> None:
    form = recognise_file(sample_dir / name)
    assert form.source_type == kind and len(form.fields) == count
    assert all(f.label for f in form.fields)
    assert any(f.required for f in form.fields)


def test_pdf_form_types_and_rules(sample_dir: Path) -> None:
    form = recognise_file(sample_dir / "supplier-form.pdf")
    f = {x.name: x for x in form.fields}
    assert f["company_address"].label == "Company registered address"
    assert f["incorporated"].type == FieldType.DATE and f["incorporated"].date_format
    assert f["legal_form"].type == FieldType.SELECT and len(f["legal_form"].options) == 5
    assert f["registration_number"].max_length == 8
    assert f["contact_email"].type == FieldType.EMAIL
    assert f["declaration"].attestation


def test_not_a_form_is_refused(tmp_path: Path) -> None:
    from docx import Document

    d = Document()
    d.add_paragraph("Minutes of the meeting held on Monday. Nothing here needs completing.")
    d.save(str(tmp_path / "minutes.docx"))
    with pytest.raises(GeniiError):
        recognise_file(tmp_path / "minutes.docx")


# --- mapping -------------------------------------------------------------------------------------


def test_specification_example_maps_with_source_and_confidence(sample_dir: Path) -> None:
    """'Company registered address' on the form comes from 'Registered office address' in the source."""
    source = load_source(sample_dir / "company.xlsx")[0]
    draft = FormEngine().prepare(recognise_file(sample_dir / "supplier-form.pdf"), source)
    m = next(x for x in draft.mappings if x.label == "Company registered address")
    assert m.status == "mapped" and m.value == samples.COMPANY["Registered office address"]
    assert m.source_key == "Registered office address" and m.confidence >= 0.85
    assert m.source and m.source.document == "company.xlsx" and m.source.cell and m.source.sha256
    for x in draft.mappings:
        if x.status == "mapped":
            assert x.source is not None and 0 < x.confidence <= 1


def test_missing_information_is_flagged_never_invented(sample_dir: Path) -> None:
    source = load_source(sample_dir / "company.xlsx")[0]
    draft = FormEngine().prepare(recognise_file(sample_dir / "supplier-form.pdf"), source)
    m = next(x for x in draft.mappings if x.field == "insurance_expiry")
    assert m.status == "missing" and m.value is None
    assert not draft.ready and "insurance_expiry" not in draft.values
    assert [x.field for x in draft.needs_input] == ["insurance_expiry"]


def test_user_answer_completes_the_form_and_is_validated(sample_dir: Path) -> None:
    source = load_source(sample_dir / "company.xlsx")[0]
    form = recognise_file(sample_dir / "supplier-form.pdf")
    bad = FormEngine().prepare(form, source, provided={"insurance_expiry": "sometime next year"})
    assert not bad.ready and "insurance_expiry" in [m.field for m in bad.needs_input]
    good = FormEngine().prepare(form, source, provided={"insurance_expiry": "31 March 2027"})
    assert good.ready and good.values["insurance_expiry"] == "31/03/2027"
    assert next(m for m in good.mappings if m.field == "insurance_expiry").source.method == "user"  # type: ignore[union-attr]


def test_ambiguous_label_goes_to_review() -> None:
    html = "<form><label>Address *<input name=address required></label></form>"
    draft = FormEngine().prepare(
        html_form(html), record(Registered_address="1 High St, Leeds, LS1 1AA", Delivery_address="9 Dock Rd, Hull, HU1 1AA")
    )  # fmt: skip
    m = draft.mappings[0]
    assert m.status in ("review", "conflict") and not draft.ready
    offered = {str(a["value"]) for a in m.alternatives} | {str(m.value)}
    assert {"1 High St, Leeds, LS1 1AA", "9 Dock Rd, Hull, HU1 1AA"} <= offered


def test_conflicting_sources_are_reported() -> None:
    merged = merge_records([
        record_from_dict({"VAT number": "GB 482 7165 03"}, name="A", document="crm.json"),
        record_from_dict({"VAT number": "GB 999 9999 73"}, name="A", document="old.json"),
    ])  # fmt: skip
    draft = FormEngine().prepare(html_form("<form><label>VAT number *<input name=v required></label></form>"), merged)
    assert draft.mappings[0].status == "conflict" and not draft.ready
    offered = {draft.mappings[0].value, *(a["value"] for a in draft.mappings[0].alternatives)}
    assert offered == {"GB 482 7165 03", "GB 999 9999 73"}


def test_conditional_field_follows_its_gate() -> None:
    base = {
        "Company name": "Test Ltd",
        "Company type": "Private limited company",
        "Contact email": "a@test.example",
    }
    vat = {"VAT number": "GB 482 7165 03"}
    yes = FormEngine().prepare(html_form(), record_from_dict({**base, **vat}, name="T"))
    assert yes.values["vat_registered"] == "Yes" and status(yes)["vat_no"] == "mapped"
    assert next(m for m in yes.mappings if m.field == "vat_registered").source.method == "derived"  # type: ignore[union-attr]
    no = FormEngine().prepare(html_form(), record_from_dict({**base, **vat, "VAT registered": "No"}, name="T"))
    assert status(no)["vat_no"] == "not_applicable" and "vat_no" not in no.values
    unknown = FormEngine().prepare(html_form(), record_from_dict(base, name="T"))
    assert status(unknown)["vat_registered"] in ("missing", "review")
    answered = FormEngine().prepare(html_form(), record_from_dict(base, name="T"), provided={"vat_registered": "Yes"})
    assert status(answered)["vat_no"] == "missing", "the answer opened a field nothing can fill"


def test_similar_but_different_concepts_do_not_match() -> None:
    draft = FormEngine().prepare(
        html_form("<form><label>VAT number *<input name=v required></label></form>"),
        record(Company_number="09482716"),
    )
    assert draft.mappings[0].status == "missing", "a company number is not a VAT number"


def test_attestations_are_never_answered_from_data() -> None:
    draft = FormEngine().prepare(
        html_form(), record(I_agree_to_the_supplier_terms_and_conditions="Yes"), provided={"agree": True}
    )
    assert next(m for m in draft.mappings if m.field == "agree").status == "attestation"
    assert "agree" not in draft.values


def test_learned_mappings_store_keys_not_values(sample_dir: Path) -> None:
    source = load_source(sample_dir / "company.xlsx")[0]
    draft = FormEngine().prepare(recognise_file(sample_dir / "supplier-form.pdf"), source)
    learned = FormEngine.learned_mappings(draft)
    assert learned and not any("Harrowmere" in v or "12345678" in v for v in learned.values())
    odd = html_form("<form><label>Outfit moniker *<input name=o required></label></form>")
    assert FormEngine().prepare(odd, source).mappings[0].status == "missing"
    taught = FormEngine().prepare(odd, source, approved_mappings={"outfit moniker": "company legal name"})
    assert taught.values == {"o": "Harrowmere Instruments Ltd"}


# --- validation ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("label", "kind", "value"),
    [("Email", "email", "priya at harrowmere"), ("Start date", "date", "31/02/2027"), ("Employees", "number", "lots"),
     ("Website", "url", "not a site")],
)  # fmt: skip
def test_incorrect_values_are_rejected(label: str, kind: str, value: str) -> None:
    form = html_form(f"<form><label>{label} *<input name=x type={kind} required></label></form>")
    draft = FormEngine().prepare(form, record_from_dict({label: value}, name="T"))
    assert not draft.ready and draft.needs_input


def test_contradictions_are_found() -> None:
    form = html_form(
        "<form><label>Contract start date<input name=s type=date></label>"
        "<label>Contract end date<input name=e type=date></label>"
        "<label>Date of incorporation<input name=i type=date></label></form>"
    )
    future = date(date.today().year + 5, 1, 1).isoformat()
    draft = FormEngine().prepare(
        form,
        record_from_dict(
            {"Start date": "2027-05-01", "End date": "2027-04-01", "Date of incorporation": future}, name="T"
        ),
    )
    codes = [(i.field, i.code) for i in draft.issues]
    assert ("e", "contradiction") in codes and ("i", "contradiction") in codes and not draft.ready


def test_length_and_range_rules() -> None:
    form = html_form(
        "<form><label>Company name<input name=c maxlength=5 required></label>"
        "<label>Number of employees<input name=n type=number min=1 max=10 required></label></form>"
    )
    draft = FormEngine().prepare(form, record(Company_name="Harrowmere", Number_of_employees=42))
    assert {i.field for i in draft.issues if i.severity == "error"} == {"c", "n"}


# --- completion ----------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["supplier-form.pdf", "flat-form.pdf", "supplier-form.xlsx", "supplier-form.docx"])
def test_filled_file_is_read_back_and_original_untouched(sample_dir: Path, tmp_path: Path, name: str) -> None:
    original = sample_dir / name
    before = original.read_bytes()
    form = recognise_file(original)
    draft = FormEngine().prepare(form, load_source(sample_dir / "company.xlsx")[0])
    result = fill_file(form, original, tmp_path / name, draft.values)
    assert result.verified and set(result.filled) == set(draft.values)
    assert original.read_bytes() == before
    from genii_automater.documents.extraction import load_document

    text = load_document(tmp_path / name).text
    assert "Harrowmere Instruments Ltd" in text and "Priya Raman" in text


def test_filler_refuses_to_overwrite_the_original(sample_dir: Path, tmp_path: Path) -> None:
    import shutil

    copy = tmp_path / "form.pdf"
    shutil.copy(sample_dir / "supplier-form.pdf", copy)
    form = recognise_file(copy)
    with pytest.raises(GeniiError):
        fill_file(form, copy, copy, {"company_name": "X"})


def test_spreadsheet_form_values_cannot_become_formulas(sample_dir: Path, tmp_path: Path) -> None:
    form = recognise_file(sample_dir / "supplier-form.xlsx")
    source = record_from_dict({"Company name": '=HYPERLINK("http://evil.example","x")'}, name="T")
    draft = FormEngine().prepare(form, source)
    fill_file(
        form,
        sample_dir / "supplier-form.xlsx",
        tmp_path / "o.xlsx",
        {"legal_entity_name": draft.values["legal_entity_name"]},
    )
    cell = load_workbook(tmp_path / "o.xlsx").active["B4"]  # type: ignore[index]
    assert cell.data_type == "s"


def test_batch_source_has_one_record_per_row(tmp_path: Path) -> None:
    path = tmp_path / "suppliers.csv"
    path.write_text("Company name,Contact email\nAlpha Ltd,a@alpha.example\nBeta Ltd,b@beta.example\n")
    records = load_source(path)
    assert [r.name for r in records] == ["Alpha Ltd", "Beta Ltd"]
    form = html_form("<form><label>Supplier name *<input name=n required></label></form>")
    assert [FormEngine().prepare(form, r).values["n"] for r in records] == ["Alpha Ltd", "Beta Ltd"]
