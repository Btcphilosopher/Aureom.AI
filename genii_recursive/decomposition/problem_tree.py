"""Layer 2. Takes a problem apart into a tree of smaller ones, each with a state of its own."""

from __future__ import annotations

from difflib import SequenceMatcher
from enum import StrEnum

from pydantic import BaseModel, Field

from ..core.cognitive_state import RunContext, new_id
from ..core.problem_representation import ProblemState, numbers_grounded


class NodeState(StrEnum):
    PENDING = "pending"
    WAITING = "waiting"
    RUNNING = "running"
    SOLVED = "solved"
    UNVERIFIED = "unverified"
    FAILED = "failed"
    SKIPPED = "skipped"
    CANCELLED = "cancelled"


class ProblemNode(BaseModel):
    id: str = Field(default_factory=lambda: new_id("node"))
    title: str
    text: str
    parent_id: str | None = None
    children: list[str] = Field(default_factory=list)
    # Siblings whose results this one needs.
    needs: list[str] = Field(default_factory=list)
    depth: int = 0
    state: NodeState = NodeState.PENDING
    answer: str | None = None
    confidence: float | None = None
    stop: str | None = None
    detail: str = ""


class ProblemTree:
    def __init__(self, text: str, title: str = "Problem") -> None:
        root = ProblemNode(title=title, text=text)
        self.root_id = root.id
        self.nodes: dict[str, ProblemNode] = {root.id: root}

    @property
    def root(self) -> ProblemNode:
        return self.nodes[self.root_id]

    def add(self, parent_id: str, title: str, text: str) -> ProblemNode:
        parent = self.nodes[parent_id]
        node = ProblemNode(title=title, text=text, parent_id=parent_id, depth=parent.depth + 1)
        self.nodes[node.id] = node
        parent.children.append(node.id)
        return node

    def children(self, node_id: str) -> list[ProblemNode]:
        return [self.nodes[c] for c in self.nodes[node_id].children]

    def ancestors(self, node_id: str) -> list[ProblemNode]:
        found = []
        parent = self.nodes[node_id].parent_id
        while parent:
            found.append(self.nodes[parent])
            parent = self.nodes[parent].parent_id
        return found


class _Part(BaseModel):
    title: str
    question: str
    needs: list[int] = Field(max_length=4)


class _Parts(BaseModel):
    parts: list[_Part] = Field(max_length=5)


_SYSTEM = """You break a problem into smaller questions whose answers together lead to the final answer.
Reply with JSON. `parts` lists 2 to 5 questions in the order they should be solved. For each:
- title: two to five words
- question: one self-contained question that repeats every number and condition it depends on
- needs: the positions (starting at 1) of earlier parts whose answers it uses; empty if none
Do not solve anything. If the problem is a single step, reply with an empty list."""


class Decomposer:
    def __init__(self, max_children: int, max_nodes: int) -> None:
        self.max_children = max_children
        self.max_nodes = max_nodes

    async def decompose(self, tree: ProblemTree, node: ProblemNode, state: ProblemState, context: RunContext) -> list[tuple[str, str]]:
        """Add children to a node. Returns the dependencies between them as pairs (first, then)."""
        room = min(self.max_children, self.max_nodes - len(tree.nodes))
        if room < 2:
            return []
        reply = await context.ask("generator", "decomposition", _Parts, _SYSTEM, node.text, max_tokens=550, node_id=node.id)
        parts = reply.parts[:room] if reply else []
        usable = [(k, p) for k, p in enumerate(parts, 1) if self._new(p.question, tree, node, state, parts[: k - 1])]
        if len(usable) < 2:
            return []
        added = {k: tree.add(node.id, p.title, p.question) for k, p in usable}
        edges = []
        for k, part in usable:
            for needed in dict.fromkeys(part.needs):
                if needed in added and needed != k:
                    added[k].needs.append(added[needed].id)
                    edges.append((added[needed].id, added[k].id))
        return edges

    @staticmethod
    def _new(question: str, tree: ProblemTree, node: ProblemNode, state: ProblemState, earlier: list[_Part]) -> bool:
        """A part must be smaller than the whole, differ from the others and invent no numbers."""
        if len(question.split()) < 3 or not numbers_grounded(question, state.definition):
            return False
        others = [node.text, *(a.text for a in tree.ancestors(node.id)), *(p.question for p in earlier)]
        return all(SequenceMatcher(None, question.lower(), o.lower()).ratio() < 0.9 for o in others)
