"""Derives a relational model from the things an instruction names.

The rules are explicit. Well-known business entities have curated columns and relationships; everything
else starts with a name and is listed as an assumption, so nobody mistakes a guess for a requirement.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

#: Logical types and what they become in each database and in Python.
TYPES = {
    "text": ("text", "TEXT", "str"), "integer": ("integer", "INTEGER", "int"), "decimal": ("numeric(14,2)", "NUMERIC", "Decimal"),
    "date": ("date", "TEXT", "date"), "timestamp": ("timestamptz", "TEXT", "datetime"), "boolean": ("boolean", "INTEGER", "bool"),
}  # fmt: skip


@dataclass
class Column:
    name: str
    type: str = "text"
    required: bool = False
    unique: bool = False
    #: "positive", "not_negative" or a list of allowed values.
    check: str | list[str] | None = None


@dataclass
class Link:
    """A foreign key: many rows of the owning table belong to one row of `table`."""

    table: str
    column: str
    required: bool = True


@dataclass
class Table:
    name: str
    singular: str
    columns: list[Column]
    links: list[Link] = field(default_factory=list)
    #: (earlier, later) pairs of columns whose order is enforced.
    ordered: list[tuple[str, str]] = field(default_factory=list)
    known: bool = True

    def as_dict(self) -> dict:
        return asdict(self)


def table_from(data: dict) -> Table:
    return Table(data["name"], data["singular"], [Column(**c) for c in data["columns"]], [Link(**link) for link in data["links"]],
                 [tuple(pair) for pair in data["ordered"]], data["known"])  # fmt: skip


def _c(spec: str) -> Column:
    """`imo_number!u` = required and unique; `amount:decimal!>0`, `status(draft|issued)`."""
    m = re.fullmatch(r"(?P<name>\w+)(?::(?P<type>\w+))?(?:\((?P<values>[^)]*)\))?(?P<required>!)?(?P<unique>u)?(?P<check>>=?0)?", spec)
    assert m, spec
    check: str | list[str] | None = {">0": "positive", ">=0": "not_negative"}.get(m["check"] or "")
    if m["values"]:
        check = m["values"].split("|")
    return Column(m["name"], m["type"] or "text", bool(m["required"]), bool(m["unique"]), check)


#: singular -> (columns, parents in order of preference; "?" marks an optional link, pairs in order of time)
KNOWN: dict[str, tuple[str, str, str]] = {
    # shipping
    "vessel": ("name! imo_number!u vessel_type! deadweight_tonnes:integer>0 built_year:integer flag_state status(active|laid_up|sold)!", "", ""),
    "voyage": ("voyage_number!u departure_port! arrival_port! departure_at:timestamp! arrival_at:timestamp status(planned|under_way|completed|cancelled)!", "vessel", "departure_at<arrival_at"),
    "cargo": ("description! cargo_type! weight_tonnes:decimal!>0 volume_m3:decimal>0 hazardous:boolean!", "voyage customer", ""),
    "port_call": ("port_name! purpose(loading|unloading|bunkering|repair|other)! arrival_at:timestamp! departure_at:timestamp", "voyage port?", "arrival_at<departure_at"),
    "port": ("name! un_locode!u country!", "", ""),
    "container": ("container_number!u size_feet:integer!>0 seal_number", "cargo? voyage?", ""),
    "crew_member": ("full_name! rank! nationality certificate_number!u", "vessel?", ""),
    "shipment": ("reference!u origin! destination! shipped_at:timestamp delivered_at:timestamp status(pending|in_transit|delivered|cancelled)!", "order? customer carrier?", "shipped_at<delivered_at"),
    "carrier": ("name! contact_email phone", "", ""),
    # commerce
    "customer": ("name! email!u phone address country", "", ""),
    "supplier": ("name! email phone address country", "", ""),
    "product": ("sku!u name! description unit_price:decimal!>=0 stock_quantity:integer!>=0", "category? supplier?", ""),
    "category": ("name!u description", "", ""),
    "order": ("order_number!u ordered_at:timestamp! status(open|paid|shipped|cancelled)!", "customer", ""),
    "order_item": ("quantity:integer!>0 unit_price:decimal!>=0", "order product", ""),
    "invoice": ("invoice_number!u issued_on:date! due_on:date! amount:decimal!>=0 currency! status(draft|issued|paid|void)!", "customer voyage? order?", "issued_on<due_on"),
    "payment": ("amount:decimal!>0 paid_at:timestamp! method(card|transfer|cash|other)! reference", "invoice? customer? order?", ""),
    "contract": ("contract_number!u starts_on:date! ends_on:date value:decimal>=0", "customer? supplier? employee?", "starts_on<ends_on"),
    "warehouse": ("name!u address! capacity:integer>0", "", ""),
    # organisations
    "department": ("name!u location", "", ""),
    "employee": ("full_name! email!u job_title! hired_on:date! salary:decimal>=0", "department?", ""),
    "user": ("username!u email!u display_name active:boolean!", "", ""),
    "project": ("name! description starts_on:date ends_on:date status(planned|active|done|cancelled)!", "customer? department?", "starts_on<ends_on"),
    "task": ("title! description due_on:date status(open|in_progress|done)!", "project? employee? user?", ""),
    # health and education
    "patient": ("full_name! date_of_birth:date! phone email", "", ""),
    "doctor": ("full_name! specialty! licence_number!u", "department?", ""),
    "appointment": ("starts_at:timestamp! ends_at:timestamp! reason status(booked|completed|cancelled|missed)!", "patient doctor", "starts_at<ends_at"),
    "prescription": ("medication! dosage! issued_on:date!", "patient doctor?", ""),
    "student": ("full_name! student_number!u email!u enrolled_on:date", "", ""),
    "teacher": ("full_name! email!u subject", "department?", ""),
    "course": ("code!u title! credits:integer>0", "teacher? department?", ""),
    "enrolment": ("enrolled_on:date! grade", "student course", ""),
    # libraries, property, vehicles
    "book": ("isbn!u title! published_year:integer", "author? category?", ""),
    "author": ("full_name! biography", "", ""),
    "member": ("full_name! email!u joined_on:date!", "", ""),
    "loan": ("loaned_on:date! due_on:date! returned_on:date", "book? member? customer?", "loaned_on<due_on"),
    "room": ("number!u capacity:integer!>0 price_per_night:decimal>=0", "hotel? building?", ""),
    "guest": ("full_name! email phone", "", ""),
    "booking": ("starts_on:date! ends_on:date! status(reserved|confirmed|cancelled)!", "room? guest? customer?", "starts_on<ends_on"),
    "vehicle": ("registration!u make! model! built_year:integer", "customer? driver?", ""),
    "driver": ("full_name! licence_number!u phone", "", ""),
}  # fmt: skip
ALIASES = {"client": "customer", "ship": "vessel", "crew": "crew_member", "staff": "employee", "item": "product", "bill": "invoice", "reservation": "booking",
           "enrollment": "enrolment", "stopover": "port_call", "lorry": "vehicle", "truck": "vehicle", "car": "vehicle"}  # fmt: skip
_RESERVED = {"order": "orders", "user": "users"}


#: Words SQL keeps for itself. Used as a name they would need quoting everywhere.
SQL_WORDS = set("all and as asc between by case check column constraint create default delete desc distinct drop else end exists from group having in index "
                "insert into is join key like limit not null offset on or order primary references select set table then to transaction union unique update "
                "user using values view when where with".split())  # fmt: skip


def singularise(word: str) -> str:
    if word in KNOWN or word in ALIASES or word.endswith(("ss", "us", "is")):
        return word
    for ending, replacement in (("ies", "y"), ("sses", "ss"), ("ches", "ch"), ("shes", "sh"), ("xes", "x"), ("oes", "o"), ("s", "")):
        if word.endswith(ending) and len(word) > len(ending) + 1:
            return word[: -len(ending)] + replacement
    return word


def pluralise(word: str) -> str:
    if word in {"cargo", "staff", "equipment", "crew"}:
        return word if word != "cargo" else "cargoes"
    if re.search(r"[^aeiou]y$", word):
        return word[:-1] + "ies"
    return word + ("es" if re.search(r"(?:s|x|ch|sh)$", word) else "s")


def identifier(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def entity_name(phrase: str) -> str | None:
    """Singular identifier of an entity phrase such as "port calls", or None when it is not one."""
    phrase = re.sub(r"\(.*", "", phrase)
    words = identifier(re.sub(r"^(?:a|an|the|their|all|each|every|new)\s+", "", phrase.strip(), flags=re.I)).split("_")
    words = [w for w in words if w not in {"table", "tables", "entity", "entities", "data", "records", "record", "information"}]
    if not words or len(words) > 3 or not words[0] or words[0] in {"a", "an", "the", "it", "this", "that"}:
        return None
    words[-1] = singularise(words[-1])
    name = "_".join(words)
    name = ALIASES.get(name, name)
    return f"{name}_record" if name in SQL_WORDS and name not in _RESERVED else name


_COLUMN_TYPES = [
    (r"(_at|_time|timestamp)$", "timestamp"), (r"(_on|date|birthday|deadline)$|^date_", "date"), (r"^(is|has)_|^(active|enabled|hazardous)$", "boolean"),
    (r"price|amount|cost|limit|budget|tax|discount|salary|total|fee|rate|balance|weight|volume|length|width|height|latitude|longitude", "decimal"),
    (r"count|quantity|number_of|year|age|capacity|size|score|credits|tonnage", "integer"),
]  # fmt: skip


def column_from(phrase: str) -> Column | None:
    name = identifier(phrase)
    if not name or name in {"id", "created_at"}:
        return None
    name = f"{name}_value" if name in SQL_WORDS else name
    kind = next((t for pattern, t in _COLUMN_TYPES if re.search(pattern, name)), "text")
    return Column(name, kind)


def _build(name: str, present: set[str], extra: list[str]) -> Table:
    table_name = _RESERVED.get(name, pluralise(name))
    if name in KNOWN:
        columns_text, parents, ordered = KNOWN[name]
        columns = [_c(part) for part in columns_text.split()]
        links = [Link(_RESERVED.get(p.rstrip("?"), pluralise(p.rstrip("?"))), f"{p.rstrip('?')}_id", not p.endswith("?")) for p in parents.split() if p.rstrip("?") in present]
        pairs = [tuple(pair.split("<")) for pair in ordered.split()]
    else:
        columns, links, pairs = [Column("name", required=True), Column("description")], [], []
    names = {c.name for c in columns}
    for phrase in extra:
        column = column_from(phrase)
        if column and column.name not in names:
            columns.append(column)
            names.add(column.name)
    return Table(table_name, name, columns, links, pairs, name in KNOWN)


_BELONGS = re.compile(r"\b(?:each|every|an?)?\s*(?P<child>[\w ]{3,30}?)\s+(?:belongs? to|is linked to|are linked to|references?|refers? to)\s+(?:an?|one|the|exactly one)?\s*(?P<parent>[\w ]{3,30}?)(?=[.,;]|\s+and\b|$)", re.I)
_HAS_MANY = re.compile(r"\b(?:each|every|an?)\s+(?P<parent>[\w ]{3,30}?)\s+(?:has|have|contains?|can have)\s+(?:many|several|multiple|one or more)\s+(?P<child>[\w ]{3,30}?)(?=[.,;]|\s+and\b|$)", re.I)


def derive(items: list[str], text: str, existing: list[Table] | None = None) -> tuple[list[Table], list[str]]:
    """New tables for the named items, in the order they can be created, and the assumptions made."""
    existing = existing or []
    details = {}
    for m in re.finditer(r"(?P<name>[\w ]+?)\s*\((?P<columns>[^)]+)\)", text):
        name = entity_name(re.split(r",|\band\b", m["name"])[-1])
        if name:
            details[name] = [c.strip() for c in re.split(r",|\band\b", m["columns"]) if c.strip()]
    names = [n for n in dict.fromkeys(entity_name(i) for i in items) if n]
    have = {t.singular for t in existing}
    new = [n for n in names if n not in have]
    present = have | set(new)
    tables = {n: _build(n, present, details.get(n, [])) for n in new}
    assumptions = []
    for pattern in (_BELONGS, _HAS_MANY):
        for m in pattern.finditer(text):
            child, parent = entity_name(m["child"]), entity_name(m["parent"])
            if child in tables and parent in present and child != parent and not any(link.column == f"{parent}_id" for link in tables[child].links):
                tables[child].links.append(Link(_RESERVED.get(parent, pluralise(parent)), f"{parent}_id"))
    for name, table in tables.items():
        if not table.known:
            assumptions.append(f"“{name.replace('_', ' ')}” is not a known entity: its table starts with a name and a description" + (f" and {', '.join(c.name for c in table.columns[2:])}" if len(table.columns) > 2 else "") + ".")
        for link in table.links:
            assumptions.append(f"Each {name.replace('_', ' ')} belongs to {'one' if link.required else 'at most one'} {link.column[:-3].replace('_', ' ')}.")
    return _creation_order(list(tables.values()), {t.name for t in existing}), assumptions


def _creation_order(tables: list[Table], done: set[str]) -> list[Table]:
    ordered, waiting = [], list(tables)
    while waiting:
        ready = [t for t in waiting if all(link.table in done or link.table == t.name for link in t.links)] or waiting[:1]
        for table in ready:
            ordered.append(table)
            done.add(table.name)
            waiting.remove(table)
    return ordered
