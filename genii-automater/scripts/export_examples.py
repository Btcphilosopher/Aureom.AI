#!/usr/bin/env python3
"""Writes the workflow files in ``examples`` from the templates in the package. A test keeps the two in step."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from genii_automater.workflows import templates
from genii_automater.workflows.definition import ScheduleSpec, WorkflowDefinition

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def monthly_report() -> WorkflowDefinition:
    d = templates.performance_reporting(
        title="Monthly management report", formats=["docx", "pdf"], review=True, from_folder=True
    )
    d.schedule = ScheduleSpec(cron="13 8 1 * *", timezone="Europe/London")
    return d


def workflows() -> dict[str, WorkflowDefinition]:
    return {
        "invoice_processing": templates.invoice_processing(),
        "supplier_onboarding": templates.file_forms(name="Complete supplier registration forms"),
        "monthly_reporting": monthly_report(),
        "email_management": templates.email_replies(),
        "customer_onboarding": templates.customer_onboarding(),
    }


def text(d: WorkflowDefinition) -> str:
    return json.dumps(d.model_dump(mode="json", exclude_defaults=True), indent=2, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    for name, d in workflows().items():
        target = EXAMPLES / name / "workflow.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text(d), encoding="utf-8")
        print(target)
    sys.exit(0)
