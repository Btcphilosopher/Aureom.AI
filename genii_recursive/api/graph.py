"""The recursive intelligence graph, derived from the record of a run and nothing else."""

from __future__ import annotations

from collections import Counter

from ..core.answers import same_answer
from ..core.recursive_controller import NodeRecord, RunRecord
from ..infrastructure.events import Event
from .schemas import Graph, GraphEdge, GraphNode


def _short(text: str | None, length: int = 60) -> str:
    line = " ".join((text or "").split())
    return line if len(line) <= length else line[: length - 1] + "…"


def running_calls(events: list[Event]) -> dict[str, Counter[str]]:
    """Model calls that have started and not ended, by branch or, without one, by problem node."""
    active: dict[str, Counter[str]] = {}
    for event in events:
        if event.kind in ("model_call_started", "model_call_finished"):
            count = active.setdefault(event.branch_id or event.node_id or "", Counter())
            count[f"{event.data['role']}: {event.data['purpose']}"] += 1 if event.kind == "model_call_started" else -1
        elif event.kind in ("run_finished", "run_failed"):
            active.clear()
    return active


def graph_of(record: RunRecord, events: list[Event] | None = None) -> Graph:
    events = events or []
    active = running_calls(events) if record.status == "running" else {}

    def activity(key: str) -> list[str]:
        return sorted(f"{name} ×{n}" if n > 1 else name for name, n in active.get(key, Counter()).items() if n > 0)

    nodes: list[GraphNode] = []
    edges: list[GraphEdge] = []
    for node_record in record.nodes.values():
        node = node_record.node
        nodes.append(
            GraphNode(id=node.id, kind="problem", label=node.title if node.parent_id else _short(node.text), state=node.state.value,
                      problem_id=node.id, accuracy=node.confidence, detail=node.detail, activity=activity(node.id))
        )  # fmt: skip
        edges += [GraphEdge(source=node.id, target=child, kind="part") for child in node.children]
        edges += [GraphEdge(source=needed, target=node.id, kind="needs") for needed in node.needs]
        _memories(node_record, nodes, edges)
        for branch in node_record.branches:
            nodes.append(
                GraphNode(id=branch.id, kind="branch", label=branch.strategy.replace("_", " "), state=branch.state.value,
                          problem_id=node.id, branch_id=branch.id, detail=branch.note, activity=activity(branch.id))
            )  # fmt: skip
            edges.append(GraphEdge(source=node.id, target=branch.id, kind="explores"))
        _versions(node_record, nodes, edges)
    synthesis, best = record.synthesis, record.root.best_id
    if synthesis and synthesis.answer is not None and best:
        nodes.append(
            GraphNode(id=f"{record.id}:synthesis", kind="synthesis", label=_short(synthesis.answer), state=synthesis.verdict.value,
                      problem_id=record.root_id, accuracy=synthesis.confidence, detail=f"{len(synthesis.uncertainties)} uncertainties")
        )  # fmt: skip
        edges.append(GraphEdge(source=best, target=f"{record.id}:synthesis", kind="chosen"))
    return Graph(run_id=record.id, status=record.status, sequence=events[-1].sequence if events else 0, nodes=nodes, edges=edges)


def _memories(record: NodeRecord, nodes: list[GraphNode], edges: list[GraphEdge]) -> None:
    for index, source in enumerate(record.recall.sources if record.recall else []):
        key = f"{record.node.id}:memory:{index}"
        nodes.append(
            GraphNode(id=key, kind="memory", label=_short(source.get("problem"), 40), state=source["kind"], problem_id=record.node.id,
                      detail=f"similarity {source['similarity']}")
        )  # fmt: skip
        edges.append(GraphEdge(source=key, target=record.node.id, kind="recalled"))


def _versions(record: NodeRecord, nodes: list[GraphNode], edges: list[GraphEdge]) -> None:
    """Every version of every branch, and the critique that led from one to the next."""
    answers = {c.id: c for c in record.candidates}
    for step in record.iterations:
        candidate = answers[step.candidate_id]
        quality = record.quality.get(candidate.id, step.quality)
        nodes.append(
            GraphNode(id=candidate.id, kind="candidate", label=_short(candidate.answer) or "no answer", state=step.report.verdict.value,
                      cycle=step.index, problem_id=record.node.id, branch_id=step.branch_id, quality=quality.total,
                      accuracy=quality.accuracy, detail=step.reason)
        )  # fmt: skip
        if step.base_id is None:
            edges.append(GraphEdge(source=step.branch_id, target=candidate.id, kind="produces"))
        elif step.critique:
            key = f"{candidate.id}:critique"
            found = len([i for i in step.critique.issues if i.status != "dismissed"])
            nodes.append(
                GraphNode(id=key, kind="critique", label=f"{found} finding{'s' if found != 1 else ''}", state="done", cycle=step.index,
                          problem_id=record.node.id, branch_id=step.branch_id,
                          detail="; ".join(i.statement for i in step.critique.issues if i.status != "dismissed"))
            )  # fmt: skip
            edges.append(GraphEdge(source=step.base_id, target=key, kind="criticised"))
            edges.append(GraphEdge(source=key, target=candidate.id, kind="revised" if step.accepted else "refused"))
    if record.state is None:
        return
    standing = [answers[b.current_id] for b in record.branches if b.current_id]
    for i, a in enumerate(standing):
        for b in standing[i + 1 :]:
            if a.answer is None or b.answer is None:
                continue
            same = a.answer_key == b.answer_key
            if record.state.entry_point is None:
                same = same_answer(a.answer, b.answer, record.state.answer_kind, record.state.tolerance, record.state.choices)
            if not same:
                edges.append(GraphEdge(source=a.id, target=b.id, kind="disagrees"))
