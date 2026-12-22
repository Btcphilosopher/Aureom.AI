"""Wording that marks a button or menu item as consequential."""

from __future__ import annotations

import re

NAVIGATE = re.compile(
    r"^\s*(save (and|&) )?(next|continue|proceed|back|previous|forward|start( now)?|begin|search|find|filter|apply filters?|"
    r"sort|clear|reset|show|view|open|menu|sign in|log ?in|load more|download|export|refresh|browse|add another)\b"
    r"|^\s*(cancel|close|go|ok)\s*$",
    re.I,
)
COMMIT = re.compile(
    r"\b(submit|register|send|pay|purchase|buy|place (an? )?order|order now|checkout|confirm|approve|accept|agree|sign( and|$)|"
    r"publish|post|delete|remove|transfer|book|enrol|enroll|apply now|finish|complete|finali[sz]e|lodge|file return|deploy|"
    r"save|update|create|issue|process|release|archive|cancel|close)\b",
    re.I,
)


def commits(text: str) -> bool:
    """True when the words describe an action that may create a commitment or change records."""
    return not NAVIGATE.search(text) and bool(COMMIT.search(text))
