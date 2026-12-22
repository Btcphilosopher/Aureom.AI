"""Ready-made workflows. The planner starts from these, the control centre offers them, and the demonstrations run them.

Each function returns an ordinary definition that can be opened and changed in the builder.
"""

from __future__ import annotations

from typing import Any, Literal

from .builder import Builder
from .definition import WorkflowDefinition


def invoice_processing(
    *, known_suppliers: list[str] | None = None, archive: bool = False, entry: dict[str, Any] | None = None, name: str = "Invoice processing",
) -> WorkflowDefinition:  # fmt: skip
    """``entry`` names where checked invoices are entered: {"connector", "operation", "fields"}."""
    b = Builder(name, "Reads every invoice in a folder, checks it, and writes a consolidated workbook and a report")
    b.input("folder", "folder", "Folder of invoices")
    b.step("find", "files.list", "Find the invoices", params={"folder": "{{ inputs.folder }}"})
    b.step(
        "read",
        "invoice.extract",
        "Read and check each invoice",
        params={"files": "{{ steps.find.files }}", "known_suppliers": known_suppliers or []},
    )
    b.step(
        "write",
        "invoice.register",
        "Write the workbook and report",
        params={"invoices": "{{ steps.read.invoices }}", "name": "Invoice register"},
    )
    if archive:
        b.step(
            "archive",
            "archive",
            "Archive the originals",
            params={"files": "{{ steps.find.files }}", "folder": "archive/invoices"},
        )
    if entry:
        b.step("any", "condition", "Did any pass every check?", after="write", params={"when": {"all": [{"left": "{{ steps.read.passed }}", "op": "not_empty"}]}})  # fmt: skip
        body = Builder("One invoice").step(
            "map",
            "record.prepare",
            "Match the fields",
            params={"record": "{{ item }}", "fields": entry["fields"], "name": "Invoice"},
        )
        b.step("prepare", "loop", "Prepare each entry", port="true", body=body,
               params={"items": "{{ steps.read.passed }}", "collect": "{{ steps.map.record }}"})  # fmt: skip
        b.step("new", "connector.new", "Leave out what is already entered", params={
            "connector": entry["connector"], "operation": entry["operation"], "items": "{{ steps.prepare.results }}",
        })  # fmt: skip
        b.step("some", "condition", "Is anything new?", params={"when": {"all": [{"left": "{{ steps.new.items }}", "op": "not_empty"}]}})  # fmt: skip
        b.step("approve", "approval", "Approve the entries", port="true", params={
            "title": "Enter the checked invoices", "message": f"Each invoice below is entered in '{entry['connector']}'. Those that need attention are left out; the workbook lists them.",
            "files": ["{{ steps.write.workbook }}"], "covers": ["enter"],
        })  # fmt: skip
        body = Builder("One entry").step(
            "save",
            "connector.write",
            "Enter the invoice",
            params={"connector": entry["connector"], "operation": entry["operation"], "params": "{{ item }}"},
        )
        b.step("enter", "loop", "Enter each invoice", body=body,
               params={"items": "{{ steps.new.items }}", "collect": "{{ steps.save.result }}", "on_item_error": "continue"})  # fmt: skip
        b.output(
            entered="{{ steps.enter.results? }}",
            entered_before="{{ steps.new.done? }}",
            not_entered="{{ steps.enter.errors? }}",
        )
        b.complete_when("every approved invoice was entered", "{{ steps.enter.errors? }}", "empty")
    b.output(
        workbook="{{ steps.write.workbook }}",
        reports="{{ steps.write.reports }}",
        anomalies="{{ steps.read.anomalies }}",
    )
    b.complete_when("every file in the folder has a record", "{{ steps.read.count }}", "eq", "{{ steps.find.count }}")
    b.complete_when("the workbook was written", "{{ steps.write.workbook }}", "not_empty")
    return b.build()


def performance_reporting(
    *, title: str = "Performance report", formats: list[str] | None = None, review: bool = False, from_folder: bool = False, email_to: list[str] | None = None, account: str = "",
) -> WorkflowDefinition:  # fmt: skip
    b = Builder(title, "Consolidates workbooks, calculates performance against target and writes a report")
    if from_folder:
        b.input("folder", "folder", "Folder with the workbooks")
        b.step(
            "find", "files.list", "Find the workbooks", params={"folder": "{{ inputs.folder }}", "pattern": "*.xls*"}
        )
        files = "{{ steps.find.files }}"
    else:
        b.input("workbooks", "files", "Workbooks")
        files = "{{ inputs.workbooks }}"
    b.step("report", "report.performance", "Consolidate and write the report",
           params={"files": files, "title": f"{title} {{{{ today }}}}", "formats": formats or ["docx", "pdf"]})  # fmt: skip
    if review:
        b.step("review", "approval", "Review the report", params={
            "title": f"Review: {title}", "message": "Check the figures before the report is used.", "show": "{{ steps.report.totals }}",
            "files": "{{ steps.report.reports }}",
        })  # fmt: skip
    if email_to:
        b.step("send", "email.send", "Send the report", params={
            "to": email_to, "subject": f"{title} {{{{ today }}}}", "body": "Hello,\n\nThe latest report is attached.\n", "attachments": "{{ steps.report.reports }}", "account": account,
        })  # fmt: skip
    b.output(
        workbook="{{ steps.report.workbook }}", reports="{{ steps.report.reports }}", totals="{{ steps.report.totals }}"
    )
    b.complete_when("the report files were written", "{{ steps.report.reports }}", "not_empty")
    b.complete_when(
        "consolidated totals agree with the source files",
        "{{ steps.report.totals }}",
        "eq",
        "{{ steps.report.control_totals }}",
    )
    if review:
        b.complete_when("a person approved the report", "{{ steps.review.approved }}", "is_true")
    return b.build()


def form_for_each_record(*, name: str = "Complete a form for each record") -> WorkflowDefinition:
    b = Builder(name, "Completes one copy of a form for every record in a file. Nothing is submitted")
    b.input("form", "file", "Blank form").input("source", "file", "Approved information, one record per row")
    b.step("read", "record.read", "Read the records", params={"file": "{{ inputs.source }}"})
    body = Builder("One record").step(
        "fill",
        "form.fill",
        "Complete the form",
        params={"form": "{{ inputs.form }}", "sources": ["{{ inputs.source }}"], "number": "{{ item }}"},
    )
    b.step("each", "loop", "For each record", body=body,
           params={"items": "{{ steps.read.numbers }}", "collect": "{{ steps.fill }}", "on_item_error": "continue"})  # fmt: skip
    b.step("check", "approval", "Review the completed forms", params={
        "title": "Review the completed forms", "message": "Check every value and its source. Declarations and signatures are still open.", "show": "{{ steps.each.results }}",
    })  # fmt: skip
    b.output(forms="{{ steps.each.results }}", problems="{{ steps.each.errors }}")
    b.complete_when("there is a form for every record", "{{ steps.each.succeeded }}", "eq", "{{ steps.read.count }}")
    b.complete_when("a person checked them", "{{ steps.check.approved }}", "is_true")
    return b.build()


def file_forms(*, name: str = "Complete forms") -> WorkflowDefinition:
    b = Builder(name, "Completes forms from approved information and leaves them for signature. Nothing is submitted")
    b.input("forms", "files", "Blank forms").input("source", "file", "Approved information")
    b.input(
        "subject",
        "text",
        "Whose record to use",
        required=False,
        default="",
        description="Needed when the source holds several records",
    )
    body = Builder("One form").step(
        "fill",
        "form.fill",
        "Complete the form",
        params={"form": "{{ item }}", "sources": ["{{ inputs.source }}"], "subject": "{{ inputs.subject }}"},
    )
    b.step(
        "each",
        "loop",
        "For each form",
        params={"items": "{{ inputs.forms }}", "collect": "{{ steps.fill }}"},
        body=body,
    )
    b.step("check", "approval", "Review the completed forms", params={
        "title": "Review the completed forms", "message": "Check every value and its source. Declarations and signatures are still open.", "show": "{{ steps.each.results }}",
    })  # fmt: skip
    b.output(forms="{{ steps.each.results }}")
    b.complete_when("every form was completed", "{{ steps.each.succeeded }}", "eq", "{{ inputs.forms.count }}")
    b.complete_when("a person checked them", "{{ steps.check.approved }}", "is_true")
    return b.build()


def web_form(
    *,
    url: str,
    domains: list[str],
    submit: bool = False,
    name: str = "Complete a web form",
    attachments: dict[str, str] | None = None,
) -> WorkflowDefinition:
    b = Builder(
        name,
        "Fills a form on a website from approved information"
        + (" and submits it after approval" if submit else ", stopping before it is submitted"),
    )
    b.input("source", "file", "Approved information")
    b.input("subject", "text", "Whose record to use", required=False, default="")
    params: dict[str, Any] = {
        "url": url,
        "allowed_domains": domains,
        "sources": ["{{ inputs.source }}"],
        "subject": "{{ inputs.subject }}",
    }
    if attachments:
        params["attachments"] = attachments
    b.step(
        "prepare",
        "browser.prepare_form",
        "Fill the form without submitting",
        params=params,
        retry={"attempts": 2, "delay": 3},
    )
    b.output(
        review="{{ steps.prepare.review }}",
        ready="{{ steps.prepare.ready }}",
        screenshots="{{ steps.prepare.screenshots }}",
    )
    b.complete_when("every field is complete and valid", "{{ steps.prepare.ready }}", "is_true")
    if submit:
        b.step(
            "submit",
            "browser.submit_form",
            "Submit the form",
            params={"prepared": "{{ steps.prepare.prepared }}", "allowed_domains": domains},
        )
        b.output(reference="{{ steps.submit.reference }}")
        b.complete_when("the website confirmed the submission", "{{ steps.submit.confirmed }}", "is_true")
    return b.build()


def email_replies(
    *, account: str = "", about: str = "", summary: bool = False, name: str = "Prepare email replies"
) -> WorkflowDefinition:
    b = Builder(name, "Finds messages that need a reply and prepares drafts. Nothing is sent")
    b.input("about", "text", "Only messages about", required=False, default=about, description="Every word must occur in the message")  # fmt: skip
    b.step("search", "email.search", "Find the messages" if about or summary else "Find messages that need a reply",
           params={"text": "{{ inputs.about }}", "limit": 100, "account": account})  # fmt: skip
    if summary:
        row = {
            "From": "{{ item.sender }}", "Subject": "{{ item.subject }}", "What it says": "{{ item.summary }}",
            "By when": "{{ item.deadlines }}", "Needs a reply": "{{ item.needs_reply }}",
        }  # fmt: skip
        b.step("points", "transform", "Keep the main points", params={"items": "{{ steps.search.triage }}", "map": row})
        b.step("found", "condition", "Was anything found?", params={"when": {"all": [{"left": "{{ steps.points.items }}", "op": "not_empty"}]}})  # fmt: skip
        b.step("list", "spreadsheet.write", "Write the summary", port="true",
               params={"rows": "{{ steps.points.items }}", "name": "Message summary", "columns": list(row)})  # fmt: skip
        b.output(summary="{{ steps.list.workbook? }}")
    b.step(
        "any",
        "condition",
        "Is anything waiting?",
        after="search",
        params={"when": {"all": [{"left": "{{ steps.search.needs_reply }}", "op": "not_empty"}]}},
    )
    b.step(
        "draft",
        "email.replies",
        "Prepare the drafts",
        port="true",
        params={"messages": "{{ steps.search.needs_reply }}", "account": account},
    )
    b.step(
        "tell",
        "notify",
        "Tell me",
        after=["draft"],
        params={
            "title": "Replies are ready to check",
            "message": "{{ steps.draft.count }} drafts are in your Drafts folder.",
        },
    )
    b.output(drafts="{{ steps.draft.drafts? }}", triage="{{ steps.search.triage }}")
    b.complete_when("messages were searched", "{{ steps.search.count }}", "exists")
    return b.build()


def crm_update(
    *,
    connector: str,
    update: str,
    find: str | None,
    key: str,
    fields: list[dict[str, Any]],
    id_field: str = "id",
    name: str = "Update customer records",
) -> WorkflowDefinition:
    b = Builder(name, "Updates customer records from an approved file. Each change is shown before it is made")
    b.input("source", "file", "Approved customer information")
    b.step("read", "record.read", "Read the records", params={"file": "{{ inputs.source }}"})
    body = Builder("One customer")
    body.step(
        "map",
        "record.prepare",
        "Match and check the values",
        params={"record": "{{ item }}", "fields": fields, "name": "Customer record"},
    )
    if find:
        body.step(
            "find",
            "connector.read",
            "Find the customer",
            params={"connector": connector, "operation": find, "params": {key: f"{{{{ steps.map.record.{key} }}}}"}},
        )
        body.step("one", "verify", "Exactly one match", params={"checks": [
            {"description": "exactly one existing customer matches", "check": {"left": "{{ steps.find.items.count }}", "op": "eq", "right": 1}}]})  # fmt: skip
        ident = f"{{{{ steps.find.items[0].{id_field} }}}}"
    else:
        ident = f"{{{{ item.{id_field} }}}}"
    values = {f["name"]: f"{{{{ steps.map.record.{f['name']}? }}}}" for f in fields if f["name"] != id_field}
    body.step(
        "save",
        "connector.write",
        "Update the customer",
        params={"connector": connector, "operation": update, "params": {id_field: ident, **values}},
    )
    b.step(
        "each",
        "loop",
        "For each customer",
        params={"items": "{{ steps.read.records }}", "collect": "{{ steps.save.result }}", "on_item_error": "continue"},
        body=body,
    )
    b.output(updated="{{ steps.each.results }}", problems="{{ steps.each.errors }}")
    b.complete_when("every record was handled", "{{ steps.each.failed }}", "eq", 0)
    return b.build()


def complete_records(
    *, connector: str, table: str, fields: list[dict[str, Any]], match_on: list[str], key: list[str], name: str = "Fill gaps in records",
) -> WorkflowDefinition:  # fmt: skip
    b = Builder(name, f"Fills blank fields in '{table}' from approved files. Existing values are never replaced")
    b.input("sources", "files", "Approved source documents")
    gaps = {"connector": connector, "operation": "incomplete_records", "params": {"table": table, "columns": [f["name"] for f in fields]}}  # fmt: skip
    b.step("find", "connector.read", "Find the incomplete records", params=gaps)
    b.step("any", "condition", "Is anything missing?", params={"when": {"all": [{"left": "{{ steps.find.rows }}", "op": "not_empty"}]}})  # fmt: skip
    b.step("match", "record.complete", "Look for the missing values", port="true", params={
        "records": "{{ steps.find.rows }}", "key": key, "fields": fields, "match_on": match_on, "sources": "{{ inputs.sources }}",
    })  # fmt: skip
    b.step("list", "spreadsheet.write", "List what was found and what stays open", params={
        "rows": "{{ steps.match.review }}", "name": "Missing information", "columns": ["record", "label", "value", "source", "confidence", "status", "reason"],
    })  # fmt: skip
    b.step("some", "condition", "Was anything found?", params={"when": {"all": [{"left": "{{ steps.match.updates }}", "op": "not_empty"}]}})  # fmt: skip
    b.step("approve", "approval", "Approve the new values", port="true", params={
        "title": f"Fill gaps in '{table}'", "message": "Only blank fields are filled. Check each value and its source.", "show": "{{ steps.match.review }}", "covers": ["each"],
    })  # fmt: skip
    change = {k: f"{{{{ item.{k} }}}}" for k in ("key", "values", "expect")}
    body = Builder("One record").step("save", "connector.write", "Fill the gaps", params={
        "connector": connector, "operation": "update_record", "params": {"table": table, **change},
    })  # fmt: skip
    b.step("each", "loop", "For each record", body=body,
           params={"items": "{{ steps.match.updates }}", "collect": "{{ item.record }}", "on_item_error": "continue"})  # fmt: skip
    b.output(
        completed="{{ steps.each.results? }}",
        problems="{{ steps.each.errors? }}",
        still_open="{{ steps.match.open? }}",
        list="{{ steps.list.workbook? }}",
    )
    b.complete_when("every record was looked at", "{{ steps.find.truncated }}", "is_false")
    b.complete_when("every approved change was made", "{{ steps.each.errors? }}", "empty")
    return b.build()


CUSTOMER_FIELDS: list[dict[str, Any]] = [
    {"name": "company_name", "label": "Company name", "required": True},
    {"name": "registration_number", "label": "Company registration number", "required": True},
    {"name": "address", "label": "Registered office address", "required": True},
    {"name": "country", "label": "Country"},
    {"name": "contact_name", "label": "Contact name", "required": True},
    {"name": "email", "label": "Email address", "type": "email", "required": True},
    {"name": "phone", "label": "Telephone", "type": "phone"},
    {"name": "plan", "label": "Plan", "required": True},
    {"name": "start_date", "label": "Start date", "type": "date", "required": True},
    {"name": "credit_limit", "label": "Credit limit", "type": "currency"},
]


def customer_onboarding(
    *, crm: str = "crm", mail: str = "mail", agreement: str | None = None, letter: str | None = None, watch: str | None = None,
) -> WorkflowDefinition:  # fmt: skip
    b = Builder(
        "Customer onboarding",
        "Checks a new customer, prepares the record, documents and welcome email, and carries them out once approved",
    )
    b.input("record", "file", "New customer record")
    b.input(
        "agreement",
        "file",
        "Service agreement template",
        default=agreement,
        description="A Word document with places such as {{ company_name }}",
    )
    b.input(
        "letter",
        "file",
        "Welcome letter template",
        default=letter,
        description="A Word document. {{ customer_reference }} is the reference from the CRM",
    )
    b.step("start", "trigger", "New customer record")
    b.step(
        "check",
        "record.prepare",
        "Check the record",
        params={"sources": ["{{ inputs.record }}"], "fields": CUSTOMER_FIELDS, "name": "New customer"},
    )
    b.step("existing", "connector.read", "Look for the customer in the CRM",
           params={"connector": crm, "operation": "list_customers", "params": {"registration_number": "{{ steps.check.record.registration_number }}"}})  # fmt: skip
    b.step(
        "new",
        "condition",
        "Is the customer new?",
        params={"when": {"all": [{"left": "{{ steps.existing.items }}", "op": "empty"}]}},
    )
    who = "{{ steps.check.record.company_name }}"
    b.step("agreement", "document.generate", "Write the service agreement", after="new", port="true",
           params={"template": "{{ inputs.agreement }}", "values": "{{ steps.check.record }}", "name": f"Service agreement - {who}", "also_pdf": True})  # fmt: skip
    message = {
        "account": mail, "to": ["{{ steps.check.record.email }}"], "subject": f"Welcome, {who}", "attachments": ["{{ steps.agreement.files[1] }}"],
        "body": "Dear {{ steps.check.record.contact_name }},\n\nThank you for choosing us. Your account starts on {{ steps.check.record.start_date }} "
                "on the {{ steps.check.record.plan }} plan. Your service agreement is attached; please sign and return it.\n\nKind regards,\nCustomer Operations",
    }  # fmt: skip
    b.step("draft", "email.draft", "Prepare the welcome email", params=message)
    b.step("approve", "approval", "Approve the onboarding", params={
        "title": f"Onboard {who}", "message": "This creates the customer in the CRM and sends the welcome email with the agreement.",
        "show": "{{ steps.check.review }}", "files": "{{ steps.agreement.files }}", "covers": ["create", "send"],
    })  # fmt: skip
    b.step(
        "create",
        "connector.write",
        "Create the customer in the CRM",
        params={"connector": crm, "operation": "create_customer", "params": "{{ steps.check.record }}"},
    )
    b.step(
        "confirm",
        "connector.read",
        "Read the record back",
        params={"connector": crm, "operation": "get_customer", "params": {"id": "{{ steps.create.id }}"}},
    )
    b.step("same", "verify", "The CRM holds what was approved", params={"checks": [
        {"description": "the registration number in the CRM is the approved one",
         "check": {"left": "{{ steps.confirm.registration_number }}", "op": "eq", "right": "{{ steps.check.record.registration_number }}"}}]})  # fmt: skip
    b.step("send", "email.send", "Send the welcome email", params=message)
    b.step("letter", "document.generate", "Write the welcome letter with the reference",
           params={"template": "{{ inputs.letter }}", "values": {"customer_reference": "{{ steps.create.id }}", **{k: f"{{{{ steps.check.record.{k} }}}}" for k in ("contact_name", "company_name", "plan", "start_date")}},
                   "name": f"Welcome letter - {who}"})  # fmt: skip
    b.step("audit", "report.audit", "Write the audit report", params={"title": f"Onboarding audit - {who}"})
    b.step("already", "notify", "Customer already exists", after="new", port="false",
           params={"title": f"{who} is already a customer", "message": "Nothing was created. Existing reference: {{ steps.existing.items[0].id }}", "level": "warning"})  # fmt: skip
    b.step(
        "end",
        "complete",
        "Finished",
        after=["audit", "already"],
        params={"summary": f"Onboarding of {who}", "result": {"reference": "{{ steps.create.id? }}"}},
    )
    b.output(
        reference="{{ steps.create.id? }}",
        documents="{{ steps.agreement.files? }}",
        letter="{{ steps.letter.file? }}",
        audit="{{ steps.audit.files? }}",
    )
    b.complete_when("the customer record was checked", "{{ steps.check.ready }}", "is_true")
    b.complete_when("the run reached its end", "{{ steps.end.summary }}", "not_empty")
    d = b.definition
    if watch:
        from .definition import TriggerSpec

        d.trigger = TriggerSpec(kind="folder", config={"path": watch, "pattern": "*"}, input="record")
    return b.build()


def read_documents(*, name: str = "Read and sort documents") -> WorkflowDefinition:
    b = Builder(name, "Reads every document in a folder, works out what each one is and lists the main points")
    b.input("folder", "folder", "Folder of documents")
    b.step("find", "files.list", "Find the documents", params={"folder": "{{ inputs.folder }}"})
    body = Builder("One document").step("read", "document.read", "Read the document", params={"file": "{{ item }}"})
    row = {
        "File": "{{ item }}",
        "Type": "{{ steps.read.type }}",
        "Pages": "{{ steps.read.pages }}",
        "Main points": "{{ steps.read.summary }}",
        "Notes": "{{ steps.read.warnings }}",
    }
    b.step(
        "each",
        "loop",
        "For each document",
        params={"items": "{{ steps.find.files }}", "collect": row, "on_item_error": "continue", "parallel": 2},
        body=body,
    )
    b.step(
        "table",
        "spreadsheet.write",
        "Write the list",
        params={"rows": "{{ steps.each.results }}", "name": "Document list"},
    )
    b.output(workbook="{{ steps.table.workbook }}", unreadable="{{ steps.each.errors }}")
    b.complete_when("at least one document was read", "{{ steps.each.succeeded }}", "ge", 1)
    b.complete_when("the list was written", "{{ steps.table.workbook }}", "not_empty")
    return b.build()


def compare_files(*, name: str = "Compare two documents") -> WorkflowDefinition:
    b = Builder(name, "Lists the differences between two documents or workbooks")
    b.input("first", "file", "First document").input("second", "file", "Second document")
    b.step("compare", "document.compare", params={"first": "{{ inputs.first }}", "second": "{{ inputs.second }}"})
    b.output(identical="{{ steps.compare.identical }}", differences="{{ steps.compare.differences }}")
    b.complete_when("the comparison was made", "{{ steps.compare.identical }}", "exists")
    return b.build()


def convert_files(
    *, to: Literal["pdf", "docx", "xlsx", "pptx"] = "pdf", merge: bool = False, name: str = "Convert files"
) -> WorkflowDefinition:
    b = Builder(name, f"Converts files to {to.upper()}" + (" and joins them" if merge else ""))
    b.input("files", "files", "Files")
    body = Builder("One file").step("convert", "document.convert", "Convert", params={"file": "{{ item }}", "to": to})
    b.step(
        "each",
        "loop",
        "For each file",
        params={"items": "{{ inputs.files }}", "collect": "{{ steps.convert.file }}"},
        body=body,
    )
    if merge:
        b.step(
            "join",
            "pdf.pages",
            "Join the files",
            params={"files": "{{ steps.each.results }}", "action": "merge", "name": "Combined"},
        )
    b.output(files="{{ steps.join.files }}" if merge else "{{ steps.each.results }}")
    b.complete_when("every file was converted", "{{ steps.each.succeeded }}", "eq", "{{ inputs.files.count }}")
    return b.build()


def merge_pdfs(*, name: str = "Join PDF files") -> WorkflowDefinition:
    b = Builder(name, "Joins PDF files in the order given")
    b.input("files", "files", "PDF files").step(
        "join", "pdf.pages", "Join the files", params={"files": "{{ inputs.files }}", "action": "merge"}
    )
    b.output(files="{{ steps.join.files }}").complete_when(
        "the combined file exists", "{{ steps.join.files }}", "not_empty"
    )
    return b.build()


def batch_documents(*, name: str = "Documents from a template") -> WorkflowDefinition:
    b = Builder(name, "Completes a Word template once for every record in a spreadsheet")
    b.input("template", "file", "Word template").input("records", "file", "Spreadsheet of records")
    b.step("read", "record.read", "Read the records", params={"file": "{{ inputs.records }}"})
    body = Builder("One document").step(
        "write",
        "document.generate",
        "Complete the template",
        params={"template": "{{ inputs.template }}", "values": "{{ item }}"},
    )
    b.step(
        "each",
        "loop",
        "For each record",
        params={"items": "{{ steps.read.records }}", "collect": "{{ steps.write.file }}", "on_item_error": "continue"},
        body=body,
    )
    b.output(files="{{ steps.each.results }}", problems="{{ steps.each.errors }}")
    b.complete_when("every record has a document", "{{ steps.each.failed }}", "eq", 0)
    return b.build()


def catalogue() -> list[dict[str, Any]]:
    """Templates that need no settings of their own, for the control centre."""
    ready = {
        "invoice_processing": invoice_processing(), "performance_report": performance_reporting(), "file_forms": file_forms(), "form_for_each_record": form_for_each_record(),
        "email_replies": email_replies(), "customer_onboarding": customer_onboarding(), "read_documents": read_documents(),
        "batch_documents": batch_documents(), "compare_files": compare_files(), "merge_pdfs": merge_pdfs(),
    }  # fmt: skip
    return [
        {"id": k, "name": d.name, "description": d.description, "definition": d.model_dump(mode="json")}
        for k, d in ready.items()
    ]
