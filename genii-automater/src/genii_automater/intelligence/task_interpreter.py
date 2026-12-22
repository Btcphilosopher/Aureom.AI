"""Reads an instruction with rules: what kind of work it is, when it should happen, and what it mentions.

This is what plans when no language model is connected. It recognises the kinds of work listed in
``INTENTS`` and says so plainly when an instruction is something else.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal, cast

from .validation import _squash

FileKind = Literal["pdf", "docx", "xlsx", "pptx"]

_DAYS = {"sunday": 0, "monday": 1, "tuesday": 2, "wednesday": 3, "thursday": 4, "friday": 5, "saturday": 6}
_DAY = "|".join(_DAYS)

#: kind -> (what it covers, patterns that must all be present)
INTENTS: dict[str, tuple[str, list[str]]] = {
    "email_replies": ("find emails that need a reply and prepare drafts", [r"e-?mails?|messages|inbox|mailbox", r"repl(y|ies)|respon(se|d)|draft|answer"]),
    "invoices": ("extract and check invoices into a workbook and report", [r"\binvoices?\b"]),
    "forms": ("complete forms from approved information", [r"\bforms?\b|\bregistration\b(?! numbers?)|\bquestionnaires?\b|\bapplications?\b", r"complete|fill|populate|prepare|submit"]),
    "complete_records": ("fill gaps in database records from approved files", [r"\bdatabases?\b|\brecords?\b|\btables?\b", r"\bincomplete\b|\bmissing\b|\bgaps?\b|\bblanks?\b"]),
    "crm_update": ("update customer records from an approved file", [r"\bcrm\b|customer (records?|information|data|details)", r"update|sync|enter|correct"]),
    "onboarding": ("onboard a new customer", [r"onboard"]),
    "report": ("consolidate workbooks into a performance report", [r"\breport(s|ing)?\b|\bsummary\b", r"sales|management|operation(al|s)?|performance|weekly|monthly|quarterly|workbooks?|spreadsheets?"]),
    "compare": ("compare two documents or workbooks", [r"compare|differences? between"]),
    "merge_pdf": ("join PDF files", [r"\b(merge|join|combine)\b", r"\bpdfs?\b"]),
    "convert": ("convert files to PDF or an Office format", [r"\bconvert\b|\bexport\b|\bturn\b", r"\b(to|into|as) (an? )?(pdf|word|docx|excel|xlsx|powerpoint|pptx)"]),
    "batch_documents": (
        "complete a Word template for every row of a spreadsheet",
        [r"\btemplate\b|mail merge|\b(letters?|contracts?|certificates?)\b.*\b(each|every)\b|\b(each|every) (row|customer|supplier|employee|person|record)"],
    ),
    "read_documents": ("read, classify and summarise documents", [r"documents?|files?|folder|contracts?", r"summar|classif|sort|read|categor|list"]),
}  # fmt: skip


@dataclass
class Schedule:
    cron: str
    words: str


@dataclass
class Interpretation:
    kind: str | None
    schedule: Schedule | None = None
    urls: list[str] = field(default_factory=list)
    emails: list[str] = field(default_factory=list)
    submit: bool = False
    review: bool = False
    convert_to: FileKind = "pdf"
    subject: str = ""
    period: str = ""
    #: What messages or documents are about, in the person's own words: "Project Atlas".
    topic: str = ""
    summarise: bool = False


def interpret(instruction: str) -> Interpretation:
    text = _squash(instruction)
    # "every Friday" says when, not what, so it takes no part in recognising the work.
    work = re.sub(
        rf"\b(every|each) (other )?({_DAY}|weekday|working day|business day|day|morning|evening|week|month|quarter)\b",
        " ",
        text,
    )
    kind = next((k for k, (_, patterns) in INTENTS.items() if all(re.search(p, work) for p in patterns)), None)
    out = Interpretation(kind=kind, schedule=schedule_in(text))
    out.urls = [u.rstrip(".,;)") for u in re.findall(r"https?://[^\s'\"<>]+", instruction)]
    out.emails = [e.lower().rstrip(".") for e in re.findall(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", instruction)]
    negated = re.search(r"(do not|don't|without|not) (submit|send)", text)
    out.submit = bool(re.search(r"\bsubmit\b", text)) and not negated
    out.review = bool(
        re.search(r"for (my )?(approval|review)|let me (check|review|approve)|before (it|they) (is|are) sent", text)
    )
    if m := re.search(r"\b(?:to|into|as) (?:an? )?(pdf|word|docx|excel|xlsx|powerpoint|pptx)\b", text):
        kinds: dict[str, FileKind] = {"word": "docx", "excel": "xlsx", "powerpoint": "pptx", "pdf": "pdf"}
        out.convert_to = kinds.get(m[1], cast(FileKind, m[1]))
    if m := re.search(
        r"\b(?:relating to|related to|regarding|concerning|about) (?:the )?[\"'“]?(.+?)[\"'”]?(?=[,.;:]|$| (?:and|then) (?:summar|prepare|draft|reply|answer|write))",
        " ".join(instruction.split()),
        re.I,
    ):
        out.topic = m[1].strip()
    out.summarise = bool(re.search(r"\bsummar", text))
    if m := re.search(r"\b(daily|weekly|monthly|quarterly|annual)\b", text):
        out.period = m[1]
    if m := re.search(r"\b(sales|management|operational|operations|performance|financial|expense)\b", text):
        out.subject = m[1]
    return out


def _time(text: str) -> tuple[int, int]:
    if m := re.search(r"\bat (\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)?\b", text):
        hour, minute = int(m[1]) % 24, int(m[2] or 0)
        if m[3] == "pm" and hour < 12:
            hour += 12
        elif m[3] == "am" and hour == 12:
            hour = 0
        return hour, min(minute, 59)
    return 9, 0


def schedule_in(text: str) -> Schedule | None:
    """A schedule, only when the words ask for repetition. "A weekly report" alone describes the report."""
    hour, minute = _time(text)
    at, clock = f"{minute} {hour}", f"{hour:02d}:{minute:02d}"
    if m := re.search(rf"\b(?:every|each) (other )?({_DAY})\b|\bon ({_DAY})s\b|\b({_DAY})s at\b", text):
        if m[1]:
            return None  # cron cannot say "every other week"; the planner reports it
        day = m[2] or m[3] or m[4]
        return Schedule(f"{at} * * {_DAYS[day]}", f"every {day.capitalize()} at {clock}")
    if re.search(r"\b(every|each) (weekday|working day|business day)\b", text):
        return Schedule(f"{at} * * 1-5", f"every weekday at {clock}")
    if re.search(r"\b(every|each) (day|morning|evening)\b|\bdaily at\b|\brecurring daily\b", text):
        if "evening" in text and not re.search(r"\bat \d", text):
            at, clock = "0 18", "18:00"
        return Schedule(f"{at} * * *", f"every day at {clock}")
    if re.search(r"\b(every|each) week\b|\bweekly (at|on)\b|\brecurring weekly\b", text):
        return Schedule(f"{at} * * 1", f"every Monday at {clock}")
    if m := re.search(r"\b(?:on the )?(\d{1,2})(?:st|nd|rd|th) of (?:every|each) month\b", text):
        if 1 <= int(m[1]) <= 28:
            return Schedule(f"{at} {int(m[1])} * *", f"on day {int(m[1])} of every month at {clock}")
    if re.search(
        r"\b(every|each) month\b|\bmonthly (at|on)\b|\brecurring monthly\b|\bfirst (day )?of (every|each|the) month\b",
        text,
    ):
        return Schedule(f"{at} 1 * *", f"on the first of every month at {clock}")
    if re.search(r"\b(every|each) quarter\b|\brecurring quarterly\b", text):
        return Schedule(f"{at} 1 1,4,7,10 *", f"on the first day of every quarter at {clock}")
    return None


def unsupported_schedule(text: str) -> bool:
    return bool(
        re.search(
            rf"\bevery other (week|day|month|{_DAY})\b|\bfortnight|\bevery (two|three|\d+) (weeks|days|months)\b",
            _squash(text),
        )
    )
