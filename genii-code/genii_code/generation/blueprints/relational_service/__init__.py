"""Relational database with migrations, a repository layer and an HTTP API, derived from named entities."""

from __future__ import annotations

import re
from pathlib import Path

from genii_code.core.models import Intent, Manifest, Requirement, Specification
from genii_code.generation.blueprints.base import Amendment, Blueprint, base_specification, component, component_specs, gap, next_number
from genii_code.generation.blueprints.relational_service.model import KNOWN, TYPES, Table, column_from, derive, entity_name, identifier, table_from
from genii_code.generation.blueprints.relational_service.sql import DIALECTS, create_table, erd
from genii_code.generation.render import render_tree
from genii_code.nlp.parser import Parsed, title_from

_NOT_A_SCHEMA = r"distributed database|database (?:engine|kernel)|key.?value|storage engine|query (?:optimi[sz]er|planner)|in.memory database"
_FIELDS = re.compile(r"\badd\s+(?:an?|the|some)?\s*(?P<columns>[\w ,-]+?)\s+(?:fields?|columns?|attributes?)\s+to\s+(?:the\s+|each\s+)?(?P<table>[\w ]+?)(?:\s+table)?\s*[.]?$", re.I)
_TABLES = [
    re.compile(r"\b(?:tables?|entit(?:y|ies))\s+(?:for|called|named|to store)\s+(?P<names>[^.;]+)", re.I),
    re.compile(r"\badd\s+(?:an?\s+|the\s+)?(?P<names>[\w ,]+?)\s+(?:tables?|entit(?:y|ies))\b", re.I),
]


class RelationalService(Blueprint):
    id = "relational_service"
    title = "Relational database service"
    root = Path(__file__).parent

    def score(self, parsed: Parsed) -> float:
        if parsed.mentions(_NOT_A_SCHEMA):
            return 0.0
        entities = [n for n in (entity_name(i) for i in parsed.items) if n]
        known = sum(n in KNOWN for n in entities)
        if parsed.mentions(r"\bdatabase\b|\bschema\b|\bdata model\b|\bcrud\b") and len(entities) >= 2 and known >= 1:
            return 0.9
        if known >= 3 and known >= 0.6 * len(entities) and parsed.mentions(r"system|management|application|platform|\bapi\b|backend"):
            return 0.75
        return 0.0

    def specify(self, parsed: Parsed) -> Specification:
        spec = base_specification(parsed, self, self._title(parsed))
        tables, assumptions = derive(parsed.items, parsed.text)
        pkg = re.sub(r"^(?=\d)", "db_", identifier(spec.title))[:30].strip("_")
        spec.parameters = {"pkg": pkg, "tables": [t.as_dict() for t in tables],
                           "migrations": [{"name": "initial", "create": [t.as_dict() for t in tables], "add": []}]}  # fmt: skip
        spec.requirements = [self._requirement(i + 1, t) for i, t in enumerate(tables)]
        spec.requirements.append(Requirement(id=f"R{len(tables) + 1}", text="Versioned migrations for PostgreSQL and SQLite", feature="migrations", tests=["service:test_schema"]))
        spec.requirements.append(Requirement(id=f"R{len(tables) + 2}", text="HTTP API for every table", feature="api", tests=["service:test_api"]))
        for language in parsed.languages:
            if language not in ("python", "sql"):
                role = parsed.role_phrases.get(language, "a part of the application")
                spec.requirements.append(gap(next_number(spec), f"Use {language} for {role}", "The built-in database service is written in Python and SQL."))
        for database in parsed.databases:
            if database not in DIALECTS:
                spec.requirements.append(gap(next_number(spec), f"Use {database}", "The built-in database service supports PostgreSQL and SQLite."))
        spec.assumptions = assumptions
        spec.databases = list(DIALECTS)
        self._finish(spec)
        return spec

    @staticmethod
    def _title(parsed: Parsed) -> str:
        m = re.search(r"\bfor\s+(?:an?|the|our|my)\s+(?P<who>[\w ]+?)(?=\s+(?:with|that|which|including|containing|to)\b|[.,;:]|$)", parsed.text, re.I)
        return f"{m['who'].strip().capitalize()} database" if m else title_from(parsed)

    @staticmethod
    def _requirement(number: int, table: Table) -> Requirement:
        links = ", ".join(link.column[:-3].replace("_", " ") for link in table.links)
        text = f"Store {table.name.replace('_', ' ')}" + (f", linked to {links}" if links else "")
        return Requirement(id=f"R{number}", text=text, feature=table.name, tests=[f"service:[sqlite-{table.name}]", f"service:[postgresql-{table.name}]", f"service:[{table.name}-"])

    def amend(self, spec: Specification, parsed: Parsed) -> Amendment | None:
        if parsed.intent not in {Intent.ADD_FEATURE, Intent.CREATE_PROJECT, Intent.UNKNOWN}:
            return None
        tables = [table_from(t) for t in spec.parameters["tables"]]
        fields = _FIELDS.search(parsed.text.strip())
        if fields:
            return self._add_columns(spec, tables, fields)
        named = next((m for m in (pattern.search(parsed.text) for pattern in _TABLES) if m), None)
        phrases = re.split(r",|\band\b", named["names"]) if named else [*parsed.items, parsed.subject]
        candidates = [p.strip() for p in phrases if named or (entity_name(p) in KNOWN)]
        candidates = [p for p in candidates if entity_name(p) and entity_name(p) not in {t.singular for t in tables}]
        if not candidates:
            return None
        new, assumptions = derive(candidates, parsed.text, tables)
        changed = spec.model_copy(deep=True)
        changed.version += 1
        changed.parameters["tables"] += [t.as_dict() for t in new]
        changed.parameters["migrations"].append({"name": f"add_{new[0].name}" if len(new) == 1 else "add_tables", "create": [t.as_dict() for t in new], "add": []})
        for table in new:
            changed.requirements.append(self._requirement(next_number(changed), table))
        changed.assumptions += assumptions
        self._finish(changed)
        return Amendment(changed, f"New tables: {', '.join(t.name for t in new)}")

    def _add_columns(self, spec: Specification, tables: list[Table], match: re.Match) -> Amendment | None:
        name = entity_name(match["table"])
        table = next((t for t in tables if t.singular == name), None)
        if table is None:
            return None
        have = {c.name for c in table.columns} | {link.column for link in table.links}
        columns = [c for c in map(column_from, re.split(r",|\band\b", match["columns"])) if c and c.name not in have]
        if not columns:
            return None
        table.columns += columns
        changed = spec.model_copy(deep=True)
        changed.version += 1
        changed.parameters["tables"] = [t.as_dict() for t in tables]
        added = [{"name": c.name, "type": c.type} for c in columns]
        changed.parameters["migrations"].append({"name": f"extend_{table.name}", "create": [], "add": [{"table": table.name, "columns": added}]})
        listed = ", ".join(c.name.replace("_", " ") for c in columns)
        changed.requirements.append(Requirement(id=f"R{next_number(spec)}", text=f"Store {listed} of each {table.singular.replace('_', ' ')}", feature=table.name, tests=[f"service:-{table.name}]"]))
        changed.assumptions.append(f"{listed} of {table.name} {'is' if len(columns) == 1 else 'are'} optional, because existing rows have no value.")
        self._finish(changed)
        return Amendment(changed, f"New columns in {table.name}: {listed}")

    def _finish(self, spec: Specification) -> None:
        spec.components = component_specs(self.manifest(spec))
        spec.languages = ["python", "sql"]

    def manifest(self, spec: Specification) -> Manifest:
        service = component("python", "python", "service", "Database service", lint=["ruff check python"])
        return Manifest(name=spec.slug, title=spec.title, objective=spec.objective, components=[service], blueprint=self.describe())

    def owner(self, path: str, manifest: Manifest) -> str:
        return "database" if path.endswith(".sql") or path == "docs/schema.md" else super().owner(path, manifest)

    def render(self, spec: Specification) -> dict[str, str]:
        pkg = spec.parameters["pkg"]
        tables = [table_from(t) for t in spec.parameters["tables"]]
        views = [_view(t) for t in tables]
        example = next((link.column for t in tables for link in t.links), tables[0].columns[0].name)
        files = render_tree(
            self.root / "files",
            {"title": spec.title, "pkg": pkg, "dist": pkg.replace("_", "-"), "tables": views, "erd": erd(tables), "assumptions": spec.assumptions, "example_filter": example},
        )  # fmt: skip
        for number, step in enumerate(spec.parameters["migrations"], 1):
            for dialect in DIALECTS:
                text = "\n".join(create_table(table_from(t), dialect) for t in step["create"])
                for change in step["add"]:
                    kind = 0 if dialect == "postgresql" else 1
                    text += "".join(f"ALTER TABLE {change['table']} ADD COLUMN {c['name']} {TYPES[c['type']][kind].replace('NUMERIC', 'TEXT')};\n" for c in change["columns"])
                files[f"python/src/{pkg}/migrations/{dialect}/{number:04d}_{step['name']}.sql"] = text
        return files


def _view(table: Table) -> dict:
    fields = []
    for c in table.columns:
        python = TYPES[c.type][2]
        rules = ["required"] if c.required else []
        if isinstance(c.check, list):
            python = f"Literal[{', '.join(f'"{v}"' for v in c.check)}]"
            rules.append("one of " + ", ".join(c.check))
        constraint = {"positive": "gt=0", "not_negative": "ge=0"}.get(c.check if isinstance(c.check, str) else "")
        if constraint:
            rules.append({"gt=0": "greater than 0", "ge=0": "0 or more"}[constraint])
        if c.type == "text" and c.required and not isinstance(c.check, list):
            constraint = "min_length=1"
        if c.type == "decimal":
            constraint = ", ".join(filter(None, [constraint, "max_digits=14, decimal_places=2"]))
        if c.unique:
            rules.append("unique")
        annotation = python if c.required else f"{python} | None"
        if constraint:
            annotation += f" = Field({constraint})" if c.required else f" = Field(None, {constraint})"
        elif not c.required:
            annotation += " = None"
        fields.append({"name": c.name, "annotation": annotation, "sql": TYPES[c.type][0], "rules": ", ".join(rules) or "optional"})
    for earlier, later in table.ordered:
        for item in fields:
            if item["name"] == later:
                item["rules"] += f", not before `{earlier}`"
    for link in table.links:
        fields.append({"name": link.column, "annotation": "int" if link.required else "int | None = None", "sql": "bigint", "rules": f"{'required' if link.required else 'optional'}, refers to `{link.table}`"})
    return {"name": table.name, "cls": "".join(w.capitalize() for w in table.singular.split("_")), "fields": fields, "links_text": ", ".join(f'"{link.column}": "{link.table}"' for link in table.links)}


__all__ = ["RelationalService"]
