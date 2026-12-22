from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from genii_automater.testenv import samples


@pytest.fixture(scope="session")
def sample_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Every sample file, generated once. Tests must treat this folder as read-only."""
    root = tmp_path_factory.mktemp("samples")
    samples.company_workbook(root / "company.xlsx")
    samples.supplier_form_pdf(root / "supplier-form.pdf")
    samples.flat_form_pdf(root / "flat-form.pdf")
    samples.supplier_form_xlsx(root / "supplier-form.xlsx")
    samples.supplier_form_docx(root / "supplier-form.docx")
    samples.welcome_template(root / "welcome.docx")
    samples.agreement_template(root / "agreement.docx")
    samples.invoices(root / "invoices")
    samples.sales_workbooks(root / "sales")
    return root


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    missing = {
        "libreoffice": shutil.which("soffice") is None,
        "desktop": shutil.which("Xvfb") is None or shutil.which("xdotool") is None,
    }
    for item in items:
        for mark, absent in missing.items():
            if absent and item.get_closest_marker(mark):
                item.add_marker(pytest.mark.skip(reason=f"{mark} tools are not installed"))
