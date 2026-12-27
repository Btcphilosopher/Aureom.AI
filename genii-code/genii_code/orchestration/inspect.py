"""Instructions that look at a project without changing it: explain, review, scan, draw, export; and version control."""

from __future__ import annotations

import re
from collections import Counter
from typing import TYPE_CHECKING

from genii_code.architecture.graph import build as build_graph
from genii_code.architecture.graph import hotspots
from genii_code.core.models import Intent, Mode, now
from genii_code.core.text import count
from genii_code.editor.symbols import extract
from genii_code.export.exporter import export, rebuild
from genii_code.nlp.parser import parse
from genii_code.orchestration.run import NeedsInput
from genii_code.project.workspace import WorkspaceError
from genii_code.security.scan import audit_dependencies, scan_files
from genii_code.testing.evidence import as_of_now

if TYPE_CHECKING:
    from genii_code.orchestration.pipeline import Pipeline

SCAN_SCOPE = "Built-in rules find known dangerous patterns and credentials. They do not prove that the code is secure."


class Inspections:
    def __init__(self, pipeline: Pipeline) -> None:
        self.pipeline, self.run, self.job = pipeline, pipeline.run, pipeline.job
        self.project, self.store = pipeline.project, pipeline.store
        self.text = self.job.instruction

    def execute(self, intent: Intent) -> str:
        {
            Intent.EXPLAIN: self._explain, Intent.REVIEW: self._review, Intent.SECURITY_REVIEW: self._security, Intent.STATUS: self._status,
            Intent.DIAGRAM: self._diagram, Intent.EXPORT: self._export, Intent.GIT: self._git,
        }[intent]()  # fmt: skip
        return "completed"

    # ------------------------------------------------------------------ explain

    def _explain(self) -> None:
        with self.run.step("read", "Read the project") as step:
            graph = build_graph(self.project.workspace, self.project.manifest)
            if self.pipeline.provider:
                self.run.ask("send_to_model", "Send the project's code to the model")
                answer = self.pipeline._workers().ask("architect", self.text)
            else:
                answer = self._facts_about_subject(graph) or self._missing() + self._overview(graph)
            step["detail"] = f"{sum(n.kind == 'file' for n in graph.nodes)} source files"
        self.run.result["answer"] = answer
        self.job.summary = answer.split("\n\n")[0][:600]

    def _facts_about_subject(self, graph) -> str | None:
        """Where a named file or symbol is defined, what its author wrote about it, and what uses it."""
        workspace = self.project.workspace
        words = set(re.findall(r"[A-Za-z_][\w./-]*\w", self.text))
        for path in workspace.files():
            if path in words or ("." in path and path.rsplit("/", 1)[-1] in words):
                symbols = extract(path, workspace.read(path))
                used = sorted({e.source for e in graph.edges if e.target == path and e.kind in ("imports", "references")})
                uses = sorted({e.target for e in graph.edges if e.source == path and e.kind in ("imports", "references")})
                lines = [f"**{path}** {_first_comment(workspace.read(path)) or ''}".strip()]
                lines.append("Declares: " + ", ".join(f"`{s.qualified}` (line {s.line})" for s in symbols[:40]) if symbols else "It declares nothing the index recognises.")
                lines.append(f"Used by: {', '.join(used) or 'no other source file'}.")
                lines.append(f"Uses: {', '.join(uses) or 'no other source file'}.")
                return "\n\n".join(lines)
        common = {"the", "this", "how", "what", "explain", "does", "project", "works", "work", "code", "function", "class", "module"}
        for path in workspace.files():
            try:
                source = workspace.read(path)
            except WorkspaceError:
                continue
            for symbol in extract(path, source):
                if symbol.name in words and symbol.name.lower() not in common:
                    lines = source.splitlines()
                    around = "\n".join(lines[max(0, symbol.line - 4) : symbol.line + 14])
                    hits = [h for h in workspace.search(rf"\b{re.escape(symbol.name)}\b", regex=True, case=True, limit=60) if (h["path"], h["line"]) != (path, symbol.line)]
                    where = Counter(h["path"] for h in hits)
                    return f"**{symbol.qualified}** is a {symbol.kind} in {path}:{symbol.line}.\n\n```\n{around}\n```\n\nMentioned in: " + (", ".join(f"{p} ({n})" for p, n in where.most_common(10)) or "no other place") + "."
        return None

    def _missing(self) -> str:
        """Say so when the question names something that looks like code but does not exist here."""
        names = [w for w in re.findall(r"`([^`]+)`|\b([A-Za-z]\w*_\w+|[a-z]+[A-Z]\w+|[\w/-]+\.[a-z]{1,4})\b", self.text) for w in w if w]
        return f"Nothing named {', '.join(names)} was found in this project. This is what there is:\n\n" if names else ""

    def _overview(self, graph) -> str:
        manifest, memory = self.project.manifest, self.project.memory
        spec = memory.specification
        lines = [f"**{manifest.title}.** {spec.objective if spec else manifest.objective}"]
        rows = []
        for component in manifest.components:
            files = [n for n in graph.nodes if n.parent == f"component:{component.name}"]
            needs = "".join(f" It uses {d}{f' ({component.interface[d]})' if d in component.interface else ''}." for d in component.depends_on)
            rows.append(f"- **{component.name}** ({component.language}, `{component.path}/`, {count(len(files), 'source file')}, {sum(f.detail['lines'] for f in files)} lines): {component.role}.{needs}")
        lines.append("\n".join(rows))
        central = hotspots(graph)["central_files"]
        if central:
            lines.append("Files most others depend on: " + ", ".join(f"`{c['path']}` ({c['used_by']})" for c in central[:5]) + ".")
        if spec:
            counts = Counter(r.status.value.replace("_", " ") for r in spec.requirements)
            lines.append("Requirements: " + ", ".join(f"{n} {s}" for s, n in counts.items()) + ".")
        lines.append("This is read from the files and the manifest. For an explanation of the reasoning in the code, configure a model.")
        return "\n\n".join(lines)

    # ------------------------------------------------------------------ review

    def _review(self) -> None:
        with self.run.step("read", "Examine structure and state") as step:
            graph = build_graph(self.project.workspace, self.project.manifest)
            facts = hotspots(graph)
            findings = [f.model_dump() for f in scan_files(self.project.workspace)]
            evidence = self.run.ledger.status()
            step["detail"] = f"{len(findings)} security findings, {len(facts['cycles'])} import cycles"
        self.run.result.update(structure=facts, security={"findings": findings, "scope": SCAN_SCOPE}, evidence=evidence)
        weak = [f"{row['component']}: {level} is {info['state']}" for row in evidence for level, info in row["levels"].items() if info["state"] in ("stale", "failed", "none") and level != "benchmarked"]
        parts = [
            f"{len(facts['cycles'])} import cycles" if facts["cycles"] else "No import cycles",
            f"{count(len(facts['large_files']), 'file')} over 500 lines" if facts["large_files"] else "no file over 500 lines",
            f"components without tests: {', '.join(facts['components_without_tests'])}" if facts["components_without_tests"] else "every component has tests",
            f"{len(findings)} security findings",
        ]
        self.job.summary = "; ".join(parts) + "." + (f" Not proven at present: {'; '.join(weak)}." if weak else "")
        if self.pipeline.provider:
            self.run.ask("send_to_model", "Send the project's code to the model")
            with self.run.step("review", "Read the code critically", "architect"):
                self.run.result["answer"] = self.pipeline._workers().ask("architect", f"{self.text}\n\nReview this project. Report defects with their consequence first, then design problems. Skip matters of taste.")

    def _security(self) -> None:
        with self.run.step("scan", "Search for credentials and dangerous code", "security") as step:
            findings = [f.model_dump() for f in scan_files(self.project.workspace)]
            step["detail"] = count(len(findings), "finding")
            if findings:
                step["state"] = "warning"
        with self.run.step("audit", "Check dependencies for known vulnerabilities", "security") as step:
            audits = audit_dependencies(self.project, self.pipeline.builder)
            checked = [a for a in audits if a["status"] in ("clean", "vulnerable")]
            step["detail"] = f"{len(checked)} of {count(len(audits), 'component')} checked"
            if len(checked) < len(audits) or any(a["status"] == "vulnerable" for a in checked):
                step["state"] = "warning"
        report = {"at": now(), "findings": findings, "dependencies": audits, "scope": SCAN_SCOPE}
        self.run.result["security"] = report
        self.store.add_record("scan", self.project.slug, report)
        for finding in findings[:20]:
            self.run.bus.send("security", self._owner(finding["path"]), "finding", finding["title"], finding["advice"], [finding["path"]])
        vulnerable = sum(len(a.get("vulnerabilities", [])) for a in audits)
        ranked = Counter(f["severity"] for f in findings)
        code = ", ".join(f"{n} {s}" for s, n in ranked.items()) + f" {'finding' if len(findings) == 1 else 'findings'} in the code." if findings else "No findings in the code."
        known = f"{vulnerable or 'No'} known {'vulnerability' if vulnerable == 1 else 'vulnerabilities'} in the dependencies of {', '.join(a['component'] for a in checked)}." if checked else ""
        skipped = [a["component"] for a in audits if a not in checked]
        unknown = f"Dependencies not checked, because no audit tool is available or it failed: {', '.join(skipped)}." if skipped else ""
        self.job.summary = " ".join(filter(None, (code, known, unknown, SCAN_SCOPE)))

    def _owner(self, path: str) -> str:
        component = self.project.component_of(path)
        return component.agent if component else "architect"

    # ------------------------------------------------------------------ status, diagrams, export

    def _status(self) -> None:
        memory = self.project.memory
        with self.run.step("read", "Collect the project's state") as step:
            self.run.result["evidence"] = self.run.ledger.status()
            self.run.result["outstanding"], self.run.result["limitations"] = memory.outstanding, memory.limitations
            step["detail"] = f"{len(memory.history)} recorded jobs"
        requirements = as_of_now(memory.specification.requirements, self.run.result["evidence"]) if memory.specification else []
        counts = Counter(r.status.value.replace("_", " ") for r in requirements)
        tested = [r["component"] for r in self.run.result["evidence"] if r["levels"]["tested"]["state"] == "proven"]
        self.job.summary = f"Requirements: {', '.join(f'{n} {s}' for s, n in counts.items()) or 'none recorded'}. Tests are green for the current sources of: {', '.join(tested) or 'no component'}." + (f" Open: {'; '.join(memory.outstanding)}" if memory.outstanding else "")

    def _diagram(self) -> None:
        with self.run.step("draw", "Read the structure from the source files", "documentation") as step:
            graph = build_graph(self.project.workspace, self.project.manifest)
            self.run.result["graph"] = graph.view()
            step["detail"] = f"{len(graph.nodes)} nodes, {len(graph.edges)} connections"
            if self.job.mode is not Mode.PLAN:
                self.pipeline._diagrams(self.project.manifest.title)
        self.job.summary = f"Diagrams were drawn from {sum(n.kind == 'file' for n in graph.nodes)} source files and written to docs/diagrams.md."

    def _export(self) -> None:
        kind = "bundle" if re.search(r"\b(?:git )?bundle\b|\bgit repository\b", self.text, re.I) else "zip"
        if re.search(r"\b(docker|container|image|apk|installer|wheel|crate)\b", self.text, re.I):
            raise NeedsInput("Exports are available as a ZIP file with the complete source, or as a git bundle. Container images and installers are not built.")
        with self.run.step("export", "Write the archive", "release") as step:
            made = export(self.project, self.run.settings.home / "exports", kind)
            step["detail"] = f"{count(made.files, 'file')}, {made.size / 1024:.0f} KB"
        if kind == "zip" and re.search(r"\b(verif\w+|clean(?:ly)?|reproduc\w+|rebuild|from scratch|check(?:ed)? it)\b", self.text, re.I):
            with self.run.step("rebuild", "Build the export in an empty environment", "release") as step:
                made.rebuild = rebuild(self.run.settings.home / "exports" / f"{self.project.slug}.zip", self.project, self.run.emit, self.run.cancelled)
                self.run.check()
                counts = made.rebuild["counts"]
                step["detail"] = f"{count(counts['passed'], 'test')} passed, {counts['failed']} failed, {counts['skipped']} skipped"
                step["state"] = "done" if made.rebuild["green"] else "failed"
        self.run.result["export"] = made.model_dump()
        self.store.add_record("export", self.project.slug, made)
        parts = [f"Exported {count(made.files, 'file')} to {made.path}."]
        if made.rebuild:
            parts.append("The archive was unpacked, built and tested in an empty environment: " + ("all tests passed." if made.rebuild["green"] else "it did not pass."))
        elif kind == "zip":
            parts.append("It contains checksums, build instructions and a bill of materials. Ask for a “verified export” to have it rebuilt from scratch.")
        if made.excluded:
            parts.append(f"Left out: {', '.join(f'{p} ({why})' for p, why in list(made.excluded.items())[:8])}.")
        if made.warnings:
            parts.append(f"Warning, credentials in the source: {'; '.join(made.warnings)}.")
        self.job.summary = " ".join(parts)

    # ------------------------------------------------------------------ version control

    def _git(self) -> None:
        git, text = self.project.git, self.text
        if re.search(r"\b(push|merge|rebase|pull request)\b", text, re.I) and not re.search(r"\bcommit\b", text, re.I):
            raise NeedsInput("Pushing, merging and pull requests are not available. The project is an ordinary git repository, so you can do this with your own tools.")
        branch = re.search(r"\b(?:create|make|new|start|switch to|check ?out)\b[^.]*?\bbranch\b\s*(?:called|named)?\s*[`“\"']?(?P<name>[A-Za-z0-9][\w./-]*)?", text, re.I)
        if branch and branch["name"]:
            name = branch["name"].rstrip(".")
            exists = name in git.branches()
            self.run.ask("branch", f"{'Switch to' if exists else 'Create'} the branch {name}", branch=name)
            git.switch(name) if exists else git.create_branch(name)
            self.job.summary = f"{'Switched to' if exists else 'Created'} the branch {name}."
            return
        if re.search(r"\bcommit\b", text, re.I) and not re.search(r"\b(explain|describe|show|what|last|latest)\b", text, re.I):
            self._commit()
            return
        if git.head() is None:
            self.job.summary = f"There is no commit yet. {len(git.status())} files are waiting to be committed."
            return
        facts = git.describe()
        self.run.result["commit"] = facts
        areas = ", ".join(f"{n} in {a}" for a, n in facts["areas"].items())
        added, removed = facts["symbols"]["added"], facts["symbols"]["removed"]
        self.job.summary = f"{facts['id'][:8]} “{facts['subject']}”: {count(len(facts['files']), 'file')} ({areas})." + (f" New: {', '.join(added[:12])}." if added else "") + (f" Removed: {', '.join(removed[:12])}." if removed else "")

    def _commit(self) -> None:
        git = self.project.git
        status = git.status()
        if not status:
            raise NeedsInput("There is nothing to commit.")
        secrets = [f for f in scan_files(self.project.workspace) if f.severity == "critical" and f.path in {s.path for s in status}]
        if secrets:
            raise NeedsInput("Not committed, because credentials were found: " + "; ".join(f"{f.path}:{f.line}" for f in secrets) + ". Remove them first.")
        given = re.search(r"[“\"'](?P<message>[^”\"']{3,})[”\"']", self.text) or re.search(r"\bmessage\s*:?\s*(?P<message>.+)$", self.text, re.I)
        message = given["message"].strip() if given else self._message(status)
        self.run.ask("commit", f"Commit {count(len(status), 'file')} to {git.branch()}", message, message=message, files=[f"{s.state} {s.path}" for s in status])
        commit = git.commit(message)
        self.run.result["commit"] = git.describe()
        self.job.summary = f"Committed {count(len(status), 'file')} as {commit[:8]}: {message.splitlines()[0]}"

    def _message(self, status) -> str:
        """Built from what happened since the last commit, not from an impression of it."""
        since = (self.project.git.log(1) or [{"at": ""}])[0]["at"]
        from datetime import datetime

        start = datetime.fromisoformat(since) if since else None
        changing = {Intent.CREATE_PROJECT, Intent.ADD_FEATURE, Intent.OPTIMISE, Intent.REFACTOR, Intent.DEBUG, Intent.UNKNOWN}
        done = [h for h in self.project.memory.history if start is None or datetime.fromisoformat(h.at) > start]
        done = [h for h in done if parse(h.instruction, has_project=start is not None).intent in changing]
        titles = [h.instruction.rstrip(".") for h in done]
        wanted = [t for t in titles if parse(t, has_project=True).intent is not Intent.DEBUG]
        subject = f"Add {self.project.manifest.title}" if start is None else (wanted or [f"Update {count(len(status), 'file')}"])[-1].splitlines()[0]
        lines = [subject if len(subject) <= 72 else subject[:69] + "...", ""]
        if len(titles) > 1:
            lines += [*(f"- {t.splitlines()[0][:200]}" for t in dict.fromkeys(titles)), ""]
        evidence = [f"{row['component']}: {row['levels']['tested'].get('summary')}" for row in self.run.ledger.status() if row["levels"]["tested"]["state"] == "proven"]
        if evidence:
            lines += ["Tests of these sources: " + "; ".join(evidence)]
        return "\n".join(lines).strip()


def _first_comment(text: str) -> str | None:
    m = re.match(r'\s*(?:#![^\n]*\n)?(?:"""(.+?)(?:"""|\n\n)|((?:(?://!?|///|#\'?|--) ?[^\n]*\n)+)|/\*\*?(.+?)\*/)', text, re.S)
    if not m:
        return None
    raw = next(g for g in m.groups() if g)
    return " ".join(re.sub(r"^\s*(?://[/!]?|#'?|--|\*)\s?", "", line).strip() for line in raw.splitlines()).strip()[:400]
