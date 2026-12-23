"""Which subproblem has to wait for which. A model can propose a circle; the graph never contains one."""

from __future__ import annotations

from collections.abc import Iterable

import networkx as nx


class DependencyGraph:
    def __init__(self, nodes: Iterable[str], edges: Iterable[tuple[str, str]] = ()) -> None:
        self.graph: nx.DiGraph = nx.DiGraph()
        self.graph.add_nodes_from(nodes)
        self.refused: list[tuple[str, str]] = []
        for first, then in edges:
            self.require(first, then)

    def require(self, first: str, then: str) -> bool:
        """`then` needs the result of `first`. False, and no change, if that would close a circle."""
        for node in (first, then):
            if node not in self.graph:
                raise KeyError(node)
        if first == then or nx.has_path(self.graph, then, first):
            self.refused.append((first, then))
            return False
        self.graph.add_edge(first, then)
        return True

    def needs(self, node: str) -> list[str]:
        return list(self.graph.predecessors(node))

    def order(self) -> list[str]:
        return list(nx.lexicographical_topological_sort(self.graph, key=list(self.graph).index))

    def levels(self) -> list[list[str]]:
        """Groups that can be solved at the same time, one after the other."""
        return [list(level) for level in nx.topological_generations(self.graph)]

    def critical_path(self) -> list[str]:
        """The longest chain, which sets the least time the whole can take."""
        return nx.dag_longest_path(self.graph) if self.graph else []
