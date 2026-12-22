"""Excel, Word, PowerPoint, PDF and email operations."""

from __future__ import annotations

import shutil
from datetime import date
from pathlib import Path

import pandas as pd
import pymupdf
import pytest
from docx import Document
from openpyxl import load_workbook
from pptx import Presentation

from genii_automater.core.errors import GeniiError
from genii_automater.office import charts, email, excel, pdf, powerpoint, word
from genii_automater.office.convert import convert
from genii_automater.office.report import Report
from genii_automater.testenv import samples


@pytest.fixture(scope="module")
def sales(sample_dir: Path) -> list[Path]:
    return sorted((sample_dir / "sales").glob("*.xlsx"))


# --- Excel ---------------------------------------------------------------------------------------


def test_inspect_finds_headers_and_formulas(sales: list[Path]) -> None:
    info = excel.inspect_workbook(sales[0])[0]
    assert info.header_row == 3 and info.headers == ["Month", "Region", "Product", "Units", "Revenue", "Target"]
    assert any(f.startswith("=SUM(E4") for f in info.formulas.values())


def test_consolidation_aligns_different_headings(sales: list[Path]) -> None:
    c = excel.consolidate(sales)
    assert c.common_fields == ["Month", "Region", "Product", "Units", "Revenue", "Target"]
    assert len(c.frame) == 81 and set(c.frame["Region"]) == {"North", "South", "West"}
    assert c.renamed["south-sales-2026.xlsx"]["Net sales"] == "Revenue"
    assert c.cleaning["west-sales-2026.xlsx"].converted["Sales value"] == "number", "money stored as text is read"
    total = sum(t["Revenue"] for t in c.control_totals.values())
    assert c.frame["Revenue"].sum() == pytest.approx(total)


def test_workbooks_without_common_fields_are_refused(tmp_path: Path) -> None:
    pd.DataFrame({"Alpha": [1], "Beta": ["x"]}).to_excel(tmp_path / "a.xlsx", index=False)
    pd.DataFrame({"Gamma": [1], "Delta": ["y"]}).to_excel(tmp_path / "b.xlsx", index=False)
    with pytest.raises(GeniiError):
        excel.consolidate([tmp_path / "a.xlsx", tmp_path / "b.xlsx"])


def test_cleaning_reports_unreadable_values() -> None:
    frame = pd.DataFrame(
        {" Name ": ["A ", "A ", "B", "C", "D", "E", None], "Value": ["1,200", "1,200", "£3", "4", "5", "n/a", None]}
    )
    clean, report = excel.clean_table(frame)
    assert list(clean.columns) == ["Name", "Value"] and report.duplicates_removed == 1 and report.empty_removed == 1
    assert clean["Value"].sum() == 1212 and report.unreadable == [{"row": 6, "column": "Value", "value": "n/a"}]


def test_pivot(sales: list[Path]) -> None:
    frame = excel.consolidate(sales).frame
    table = excel.pivot(frame, "Region", ["Revenue"])
    assert table["Revenue"].sum() == pytest.approx(frame["Revenue"].sum())
    with pytest.raises(GeniiError):
        excel.pivot(frame, "Nope", ["Revenue"])


def test_outputs_never_overwrite(tmp_path: Path) -> None:
    wb, ws = excel.new_workbook("Data")
    ws["A1"] = 1
    excel.save_new(wb, tmp_path / "x.xlsx")
    with pytest.raises(GeniiError):
        excel.save_new(wb, tmp_path / "x.xlsx")


def test_external_text_cannot_become_a_formula(tmp_path: Path) -> None:
    wb, ws = excel.new_workbook("Data")
    excel.write_table(
        ws, pd.DataFrame({"Note": ["=1+1", "@SUM(A1)", "plain"], "Value": [1.0, 2.0, 3.0]}), totals=["Value"]
    )
    excel.save_new(wb, tmp_path / "x.xlsx")
    out = load_workbook(tmp_path / "x.xlsx")["Data"]
    assert out["A2"].data_type == "s" and out["A2"].value == "=1+1"
    assert out["B5"].value == "=SUM(B2:B4)" and out["B5"].data_type == "f"


@pytest.mark.libreoffice
def test_formula_totals_recalculated_by_libreoffice(tmp_path: Path) -> None:
    wb, ws = excel.new_workbook("Data")
    excel.write_table(ws, pd.DataFrame({"Item": ["a", "b"], "Value": [1.5, 2.25]}), totals=["Value"])
    path = excel.save_new(wb, tmp_path / "x.xlsx")
    assert excel.verify_totals(path, {"Data!B4": 3.75}, tmp_path / "w1")["ok"]
    assert not excel.verify_totals(path, {"Data!B4": 3.0}, tmp_path / "w2")["ok"]


def test_compare_workbooks(tmp_path: Path, sales: list[Path]) -> None:
    copy = tmp_path / "copy.xlsx"
    wb = load_workbook(sales[1])
    wb["Sales"]["E3"] = 1
    wb.save(copy)
    diff = excel.compare_workbooks(sales[1], copy)
    assert [c["cell"] for c in diff["changes"]] == ["E3"] and not diff["identical"]


# --- Word ----------------------------------------------------------------------------------------


def _report(image: Path | None = None) -> Report:
    r = Report(title="Quarterly review", subtitle="January to September 2026")
    r.metrics([("Revenue", "£1.2m"), ("Growth", "4.1%")])
    r.heading("Summary").paragraph("Revenue rose in two regions & fell in one <West>.").bullets(
        ["North up", "West down"]
    )
    r.table([["Region", "Revenue"], ["North", 1200.5], ["South", 900.0]], caption="By region")
    if image:
        r.image(str(image), "Revenue by region")
    return r


def test_report_renders_to_word_pdf_and_powerpoint(tmp_path: Path) -> None:
    image = charts.bar_chart(tmp_path / "c.png", "Revenue by region", ["North", "South"], [1200.5, 900.0], prefix="£")
    r = _report(image)
    docx = word.render_docx(r, tmp_path / "r.docx")
    text = "\n".join(p.text for p in Document(str(docx)).paragraphs)
    assert "Quarterly review" in text and "<West>" in text and len(Document(str(docx)).inline_shapes) == 1
    out = pdf.render_pdf(r, tmp_path / "r.pdf")
    with pymupdf.open(out) as d:
        joined = "".join(p.get_text() for p in d)
        assert "Quarterly review" in joined and "<West>" in joined and d[0].get_images()
    deck = powerpoint.render_pptx(r, tmp_path / "r.pptx")
    assert len(Presentation(str(deck)).slides) >= 3


def test_templates_are_completed_and_gaps_reported(sample_dir: Path, tmp_path: Path) -> None:
    assert "company_name" in word.template_fields(sample_dir / "agreement.docx")
    values = {k: str(v) for k, v in samples.CUSTOMER.items()}
    result = word.complete_template(sample_dir / "agreement.docx", tmp_path / "a.docx", values)
    assert "Ferncastle Bakery Ltd" in "\n".join(
        c.text for t in Document(str(tmp_path / "a.docx")).tables for r in t.rows for c in r.cells
    )
    assert not result.missing
    values.pop("credit_limit")
    with pytest.raises(GeniiError, match="credit_limit"):
        word.complete_template(sample_dir / "agreement.docx", tmp_path / "b.docx", values)
    assert not (tmp_path / "b.docx").exists()
    partial = word.complete_template(sample_dir / "agreement.docx", tmp_path / "b.docx", values, allow_missing=True)
    assert partial.missing == ["credit_limit"]


def test_template_batch(sample_dir: Path, tmp_path: Path) -> None:
    rows = [{"company_name": n, "contact_name": "X", "plan": "Basic", "start_date": "1 May", "customer_reference": n[0], "today": "1 May"}
            for n in ("Alpha", "Beta")]  # fmt: skip
    results = word.batch_from_template(sample_dir / "welcome.docx", tmp_path / "out", rows, name_key="company_name")
    assert len(results) == 2 and len(list((tmp_path / "out").glob("*.docx"))) == 2


def test_word_compare_and_metadata(sample_dir: Path, tmp_path: Path) -> None:
    d = Document(str(sample_dir / "agreement.docx"))
    d.add_paragraph("An extra clause.")
    d.save(str(tmp_path / "b.docx"))
    changes = word.compare_docx(sample_dir / "agreement.docx", tmp_path / "b.docx")
    assert any("extra clause" in str(c) for c in changes)
    assert "author" in word.docx_metadata(sample_dir / "agreement.docx")


@pytest.mark.libreoffice
def test_word_to_pdf(sample_dir: Path, tmp_path: Path) -> None:
    out = convert(sample_dir / "agreement.docx", "pdf", tmp_path)
    with pymupdf.open(out) as d:
        assert "Service Agreement" in d[0].get_text()


# --- PowerPoint ----------------------------------------------------------------------------------


def test_deck_charts_restructure_and_template(tmp_path: Path) -> None:
    deck = powerpoint.Deck()
    deck.cover("Review", "2026").bullets("Points", ["One", "Two"])
    deck.chart("Revenue", ["Q1", "Q2"], {"North": [1.0, 2.0], "South": [2.0, 1.0]})
    deck.table("Numbers", [["A", "B"], *[[i, i * 2] for i in range(20)]])
    path = deck.save(tmp_path / "d.pptx")
    titles = [s["title"] for s in powerpoint.outline(path)]
    assert titles[:3] == ["Review", "Points", "Revenue"] and len(titles) == 5
    powerpoint.restructure(path, tmp_path / "e.pptx", [3, 1])
    assert [s["title"] for s in powerpoint.outline(tmp_path / "e.pptx")] == ["Revenue", "Review"]
    t = Presentation()
    t.slides.add_slide(t.slide_layouts[0]).shapes.title.text = "Hello {{ name }}"
    t.save(str(tmp_path / "t.pptx"))
    powerpoint.populate_template(tmp_path / "t.pptx", tmp_path / "u.pptx", {"name": "Northgate"})
    assert powerpoint.outline(tmp_path / "u.pptx")[0]["title"] == "Hello Northgate"


# --- PDF -----------------------------------------------------------------------------------------


def test_pdf_page_operations(sample_dir: Path, tmp_path: Path) -> None:
    files = sorted((sample_dir / "invoices").glob("*.pdf"))[:3]
    merged = pdf.merge(files, tmp_path / "m.pdf")
    with pymupdf.open(merged) as d:
        assert d.page_count == 3
    assert len(pdf.split(merged, tmp_path / "parts")) == 3
    pdf.rearrange(merged, tmp_path / "r.pdf", [3, 1], rotate={1: 90})
    with pymupdf.open(tmp_path / "r.pdf") as d:
        assert d.page_count == 2 and sorted(p.rotation for p in d) == [0, 90]
    with pytest.raises(GeniiError):
        pdf.merge(files, tmp_path / "m.pdf")
    with pytest.raises(GeniiError):
        pdf.rearrange(merged, tmp_path / "z.pdf", [9])


def test_pdf_compare(sample_dir: Path) -> None:
    a, b = sample_dir / "invoices" / "kestrel-311.pdf", sample_dir / "invoices" / "kestrel-311-reminder.pdf"
    diff = pdf.compare_pdf(a, b)
    assert not diff["identical"] and "Reminder copy" in str(diff)


# --- email ---------------------------------------------------------------------------------------

TODAY = date(2026, 12, 14)


@pytest.fixture()
def mailbox(tmp_path: Path) -> email.MaildirProvider:
    provider = email.MaildirProvider(tmp_path / "mail", "ops@northgate.example")
    samples.fill_mailbox(provider, "ops@northgate.example", TODAY)
    return provider


def test_search_and_triage(mailbox: email.MaildirProvider) -> None:
    messages = mailbox.search(email.SearchQuery())
    assert len(messages) == 5
    atlas = mailbox.search(email.SearchQuery(text="project atlas"))
    assert len(atlas) == 2
    assert len(email.conversations(messages)) == 4
    t = {m.subject: email.triage(m, "ops@northgate.example") for m in messages}
    assert t["Project Atlas: revised delivery plan"].needs_reply
    assert not t["This week's offers"].needs_reply
    tasks = t["Project Atlas: revised delivery plan"].tasks
    assert any("pallet count" in x.text for x in tasks) and any(x.due for x in tasks)
    hostile = t["Account update"]
    assert hostile.warnings, "instructions aimed at an automated reader are reported"


def test_draft_is_saved_and_maildir_cannot_send(mailbox: email.MaildirProvider) -> None:
    m = mailbox.search(email.SearchQuery(text="atlas"))[0]
    draft = email.reply_skeleton(m, email.triage(m, "ops@northgate.example"), "Operations")
    assert draft.to == ["moira.tan@tideford.example"] and draft.subject.lower().startswith("re:")
    assert mailbox.save_draft(draft)
    with pytest.raises(GeniiError):
        mailbox.send(draft)


def test_header_injection_is_refused() -> None:
    draft = email.Draft(to=["a@b.example"], subject="Hello\nBcc: x@y.example", body="Hi")
    mime = email.build_mime(draft, "me@x.example")
    assert mime["Bcc"] is None and "\n" not in mime["Subject"]
    with pytest.raises(ValueError):
        email.Draft(to=["a@b.example\nBcc: x@y.example"], subject="Hello", body="")


def test_attachments_are_built(tmp_path: Path, sample_dir: Path) -> None:
    copy = tmp_path / "welcome.docx"
    shutil.copy(sample_dir / "welcome.docx", copy)
    mime = email.build_mime(
        email.Draft(to=["a@b.example"], subject="S", body="B", attachments=[str(copy)]), "me@x.example"
    )
    assert [p.get_filename() for p in mime.iter_attachments()] == ["welcome.docx"]
