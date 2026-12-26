"""What each table accepts. The database enforces the same rules again, for every other way in."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
#% for t in tables


class @{t.cls}(Record):
#% for c in t.fields
    @{c.name}: @{c.annotation}
#% endfor
#% endfor


#: Table name to model, in an order in which rows can be created.
TABLES: dict[str, type[Record]] = {
#% for t in tables
    "@{t.name}": @{t.cls},
#% endfor
}
#: Foreign keys as {column: table}.
LINKS: dict[str, dict[str, str]] = {
#% for t in tables
    "@{t.name}": {@{t.links_text}},
#% endfor
}
