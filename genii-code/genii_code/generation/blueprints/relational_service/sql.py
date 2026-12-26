"""SQL for the two supported databases, generated from the same model."""

from __future__ import annotations

from genii_code.generation.blueprints.relational_service.model import TYPES, Column, Table

DIALECTS = ("postgresql", "sqlite")


def _check(column: Column, dialect: str) -> str:
    if column.check == "positive":
        return f" CHECK ({column.name} > 0)"
    if column.check == "not_negative":
        return f" CHECK ({column.name} >= 0)"
    if isinstance(column.check, list):
        return f" CHECK ({column.name} IN ({', '.join(repr(v) for v in column.check)}))"
    if column.type == "boolean" and dialect == "sqlite":
        return f" CHECK ({column.name} IN (0, 1))"
    return ""


def create_table(table: Table, dialect: str) -> str:
    postgres = dialect == "postgresql"
    lines = ["id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY" if postgres else "id INTEGER PRIMARY KEY"]
    for column in table.columns:
        sql_type = TYPES[column.type][0 if postgres else 1]
        lines.append(f"{column.name} {sql_type}{' NOT NULL' if column.required else ''}{' UNIQUE' if column.unique else ''}{_check(column, dialect)}")
    for link in table.links:
        kind = "bigint" if postgres else "INTEGER"
        rule = "RESTRICT" if link.required else "SET NULL"
        lines.append(f"{link.column} {kind}{' NOT NULL' if link.required else ''} REFERENCES {link.table} (id) ON DELETE {rule}")
    lines.append("created_at timestamptz NOT NULL DEFAULT now()" if postgres else "created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))")
    lines += [f"CHECK ({later} >= {earlier})" for earlier, later in table.ordered]
    strict = "" if postgres else " STRICT"
    if not postgres:
        # STRICT tables accept only INTEGER, REAL, TEXT, BLOB and ANY; exact decimals are stored as text.
        lines = [line.replace(" NUMERIC", " TEXT") for line in lines]
        for column in table.columns:
            if column.type == "decimal" and column.check:
                operator = ">" if column.check == "positive" else ">="
                lines = [line.replace(f"CHECK ({column.name} {operator} 0)", f"CHECK (CAST({column.name} AS REAL) {operator} 0)") for line in lines]
    body = ",\n".join(f"    {line}" for line in lines)
    indexes = "".join(f"\nCREATE INDEX {table.name}_{link.column}_idx ON {table.name} ({link.column});" for link in table.links)
    return f"CREATE TABLE {table.name} (\n{body}\n){strict};{indexes}\n"


def migration(tables: list[Table], dialect: str) -> str:
    return "\n".join(create_table(t, dialect) for t in tables)


def erd(tables: list[Table]) -> str:
    lines = ["erDiagram"]
    for table in tables:
        lines.append(f"    {table.name} {{")
        lines.append("        bigint id PK")
        lines += [f"        {TYPES[c.type][0].split('(')[0]} {c.name}{' UK' if c.unique else ''}" for c in table.columns]
        lines += [f"        bigint {link.column} FK" for link in table.links]
        lines.append("    }")
    for table in tables:
        lines += [f"    {link.table} {'||' if link.required else '|o'}--o{{ {table.name} : \"\"" for link in table.links]
    return "\n".join(lines)
