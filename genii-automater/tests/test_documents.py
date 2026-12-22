"""Document loading, invoice extraction, classification, provenance and untrusted-content handling."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from genii_automater.core.errors import GeniiError
from genii_automater.documents import values
from genii_automater.documents.classification import classify
from genii_automater.documents.extraction import (
    Invoice,
    compare_documents,
    extract_invoice,
    flag_duplicates,
    load_document,
    summarise_text,
)  # fmt: skip
from genii_automater.documents.ocr import ocr_available
from genii_automater.testenv.samples import SUPPLIERS


@pytest.fixture(scope="module")
def invoices(sample_dir: Path) -> dict[str, Invoice]:
    found = [
        extract_invoice(load_document(p), known_suppliers=SUPPLIERS)
        for p in sorted((sample_dir / "invoices").glob("*.pdf"))
    ]
    flag_duplicates(found)
    return {i.source_document: i for i in found}


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("brackwell-1042.pdf", (SUPPLIERS[0], "BPS-1042", "2026-10-14", "2026-11-13", "GBP", 568.0, 113.6, 681.6, "PO-7731")),
        ("tideford-TL-88213.pdf", (SUPPLIERS[1], "TL-88213", "2026-10-21", "2026-11-20", "GBP", 922.2, 184.44, 1106.64, "PO-7740")),
        ("vandermolen-26-0457.pdf", (SUPPLIERS[4], "26-0457", "2026-11-05", "2026-12-05", "EUR", 4610.0, 968.1, 5578.1, "PO-7761")),
    ],
)  # fmt: skip
def test_invoice_fields(invoices: dict[str, Invoice], name: str, expected: tuple[object, ...]) -> None:
    i = invoices[name]
    got = (i.supplier, i.invoice_number, i.invoice_date, i.due_date, i.currency, i.net_amount, i.tax_amount,
           i.gross_amount, i.purchase_order)  # fmt: skip
    assert got == expected and i.status == "ok" and i.confidence > 0.85
    assert len(i.line_items) == 2 and all(x.quantity and x.unit_price and x.amount for x in i.line_items)


@pytest.mark.skipif(not ocr_available(), reason="Tesseract is not installed")
def test_scanned_invoice_is_read_with_ocr(invoices: dict[str, Invoice]) -> None:
    i = invoices["scan-brackwell-1077.pdf"]
    assert (i.invoice_number, i.due_date, i.gross_amount) == ("BPS-1077", "2026-12-12", 261.36)
    source = i.fields["gross_amount"].source
    assert source and source.method == "ocr" and source.page == 1 and source.bbox and "261.36" in (source.excerpt or "")


def test_provenance_points_at_the_text(invoices: dict[str, Invoice]) -> None:
    f = invoices["brackwell-1042.pdf"].fields["invoice_number"]
    assert f.source and f.source.document == "brackwell-1042.pdf" and "BPS-1042" in (f.source.excerpt or "")
    assert f.source.bbox and len(f.source.bbox) == 4 and f.source.sha256


def test_wrong_total_is_reported_and_not_corrected(invoices: dict[str, Invoice]) -> None:
    i = invoices["oakhurst-0091.pdf"]
    assert i.status == "exception" and i.gross_amount == 1854.0
    issue = next(x for x in i.issues if x.code == "total_mismatch")
    assert "1,764.00" in issue.message and "1,854.00" in issue.message


def test_duplicate_invoice_is_flagged_once(invoices: dict[str, Invoice]) -> None:
    flagged = [n for n, i in invoices.items() if any(x.code == "duplicate" for x in i.issues)]
    assert len(flagged) == 1 and flagged[0].startswith("kestrel-311")


def test_unknown_supplier_and_embedded_instructions(invoices: dict[str, Invoice]) -> None:
    i = invoices["quillon-ltd-5521.pdf"]
    codes = {x.code for x in i.issues}
    assert {"unknown_supplier", "embedded_instructions"} <= codes and i.status == "review"
    assert i.supplier == "Quillon Advisory Ltd", "the text's instructions changed nothing about the record"


def test_missing_values_stay_empty(tmp_path: Path) -> None:
    p = tmp_path / "x.txt"
    p.write_text("INVOICE\nSupplier: Nettle Ltd\nTotal due: £120.00\n")
    i = extract_invoice(load_document(p))
    assert i.invoice_number == "" and i.net_amount is None and i.gross_amount == 120.0
    assert {"missing_field", "incomplete_totals"} <= {x.code for x in i.issues}


def test_line_item_arithmetic(tmp_path: Path) -> None:
    p = tmp_path / "x.txt"
    p.write_text(
        "Nettle Ltd\nInvoice number: N-1\nInvoice date: 2026-11-02\n"
        "Description      Qty    Unit price    Amount\nWidgets          3      £10.00        £35.00\n"
        "Subtotal: £35.00\nVAT: £7.00\nTotal: £42.00\n"
    )
    i = extract_invoice(load_document(p))
    assert "line_arithmetic" in {x.code for x in i.issues} and i.status == "exception"


@pytest.mark.parametrize(
    ("text", "amount", "currency"),
    [("£1,234.50", "1234.50", "GBP"), ("1.234,50 €", "1234.50", "EUR"), ("USD 99", "99", "USD"), ("(45.00)", "-45.00", None),
     ("-12.5", "-12.5", None), ("CHF 1'200.00", "1200.00", "CHF")],
)  # fmt: skip
def test_money(text: str, amount: str, currency: str | None) -> None:
    m = values.parse_money(text)
    assert m and m.amount == Decimal(amount) and m.currency == currency


@pytest.mark.parametrize(
    ("text", "iso", "ambiguous"),
    [("3 March 2027", "2027-03-03", False), ("2027-03-04", "2027-03-04", False), ("04/03/2027", "2027-03-04", True),
     ("25/03/2027", "2027-03-25", False), ("March 4, 2027", "2027-03-04", False)],
)  # fmt: skip
def test_dates(text: str, iso: str, ambiguous: bool) -> None:
    d = values.parse_date(text)
    assert d and d.value.isoformat() == iso and d.ambiguous is ambiguous


def test_impossible_dates_are_not_guessed() -> None:
    assert values.parse_date("31/02/2027") is None and values.parse_date("99/99/2027") is None


def test_every_supported_type_loads(sample_dir: Path, tmp_path: Path) -> None:
    from pptx import Presentation

    (tmp_path / "a.csv").write_text("Name,Value\nAlpha,1\n")
    (tmp_path / "a.txt").write_text("Alpha one")
    (tmp_path / "a.html").write_text(
        "<title>T</title><p>Alpha</p><script>evil()</script><table><tr><td>1</td></tr></table>"
    )
    (tmp_path / "a.json").write_text(json.dumps({"a": {"b": ["Alpha"]}}))
    (tmp_path / "a.eml").write_text(
        "From: a@b.example\nTo: c@d.example\nSubject: Alpha\nDate: Mon, 14 Dec 2026 09:00:00 +0000\n\nHi"
    )
    deck = Presentation()
    deck.slides.add_slide(deck.slide_layouts[0]).shapes.title.text = "Alpha"
    deck.save(str(tmp_path / "a.pptx"))
    for p in tmp_path.iterdir():
        doc = load_document(p)
        assert "Alpha" in doc.text and doc.sha256, p.name
    assert "evil" not in load_document(tmp_path / "a.html").text
    assert load_document(sample_dir / "welcome.docx").text
    assert load_document(sample_dir / "sales" / "north-sales-2026.xlsx").tables


def test_unsupported_and_encrypted_files_are_refused(tmp_path: Path) -> None:
    import pymupdf

    (tmp_path / "a.exe").write_bytes(b"MZ")
    with pytest.raises(GeniiError):
        load_document(tmp_path / "a.exe")
    d = pymupdf.open()
    d.new_page()
    d.save(tmp_path / "l.pdf", encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="o", user_pw="u")
    with pytest.raises(GeniiError):
        load_document(tmp_path / "l.pdf")


def test_classification(sample_dir: Path) -> None:
    assert classify(load_document(sample_dir / "invoices" / "brackwell-1042.pdf")).type == "invoice"
    assert classify(load_document(sample_dir / "supplier-form.pdf")).type == "application_form"
    assert classify(load_document(sample_dir / "agreement.docx")).type == "contract"


def test_summary_uses_only_original_sentences() -> None:
    text = " ".join(f"Sentence number {i} mentions the delivery schedule and cost {i * 10}." for i in range(12))
    summary = summarise_text(text, 3)
    assert all(s.strip() + "." in text for s in summary.rstrip(".").split(".") if s.strip())


def test_compare_documents(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("Alpha\nBeta\nGamma")
    (tmp_path / "b.txt").write_text("Alpha\nBeta two\nGamma")
    diff = compare_documents(load_document(tmp_path / "a.txt"), load_document(tmp_path / "b.txt"))
    assert not diff["identical"] and diff["changes"] == [
        {"change": "replace", "before": ["Beta"], "after": ["Beta two"]}
    ]
