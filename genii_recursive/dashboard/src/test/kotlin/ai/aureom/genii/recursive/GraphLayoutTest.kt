package ai.aureom.genii.recursive

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

class GraphLayoutTest {
    private fun node(id: String, kind: String, problem: String, branch: String? = null, cycle: Int? = null) =
        GraphNode(id, kind, id, "accepted", cycle, problem, branch)

    private fun sample(cycles: Int): Graph {
        val nodes = mutableListOf(node("root", "problem", "root"), node("part", "problem", "part"), node("m", "memory", "root"))
        val edges = mutableListOf(GraphEdge("root", "part", "part"), GraphEdge("m", "root", "recalled"))
        for (problem in listOf("root", "part")) for (b in 1..3) {
            val branch = "$problem-b$b"
            nodes += node(branch, "branch", problem, branch)
            edges += GraphEdge(problem, branch, "explores")
            for (cycle in 0..cycles) {
                nodes += node("$branch-v$cycle", "candidate", problem, branch, cycle)
                if (cycle > 0) nodes += node("$branch-v$cycle:critique", "critique", problem, branch, cycle)
            }
        }
        nodes += node("s", "synthesis", "root")
        edges += GraphEdge("root-b2-v$cycles", "s", "chosen")
        return Graph("run", "running", 0, nodes, edges)
    }

    @Test
    fun `every node has a place and none covers another`() {
        val graph = sample(3)
        val placed = layoutOf(graph).nodes.values.toList()
        assertEquals(graph.nodes.map { it.id }.toSet(), placed.map { it.node.id }.toSet())
        for ((i, a) in placed.withIndex()) for (b in placed.drop(i + 1)) {
            val apart = a.right <= b.x || b.right <= a.x || a.bottom <= b.y || b.bottom <= a.y
            assertTrue(apart, "${a.node.id} covers ${b.node.id}")
        }
    }

    @Test
    fun `nodes keep their place when a cycle is added`() {
        val before = layoutOf(sample(1)).nodes
        val after = layoutOf(sample(2)).nodes
        for ((id, place) in before) if (id != "s") assertEquals(place, after[id])
    }

    @Test
    fun `cycles run to the right and the result is next to what it was chosen from`() {
        val nodes = layoutOf(sample(2)).nodes
        assertTrue(nodes.getValue("root-b1-v0").right < nodes.getValue("root-b1-v1:critique").x)
        assertTrue(nodes.getValue("root-b1-v1:critique").right < nodes.getValue("root-b1-v1").x)
        assertEquals(nodes.getValue("root-b2-v2").y, nodes.getValue("s").y)
        assertTrue(nodes.getValue("root-b2-v2").right < nodes.getValue("s").x)
    }

    @Test
    fun `an empty graph has no size`() = assertEquals(Layout(emptyMap(), 0f, 0f), layoutOf(Graph("run", "running", 0, emptyList(), emptyList())))
}
