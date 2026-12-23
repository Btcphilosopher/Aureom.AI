package ai.aureom.genii.recursive

/** Where a node of the graph is drawn, in dp. */
data class Placed(val node: GraphNode, val x: Float, val y: Float, val width: Float, val height: Float) {
    val right get() = x + width
    val bottom get() = y + height
    val middle get() = y + height / 2
}

data class Layout(val nodes: Map<String, Placed>, val width: Float, val height: Float)

private const val GAP = 34f
private const val ROW = 78f
private const val HEIGHT = 58f
private const val INDENT = 36f
private val WIDTHS = mapOf("problem" to 210f, "memory" to 210f, "branch" to 158f, "candidate" to 158f, "critique" to 104f, "synthesis" to 170f)

/**
 * Time runs to the right and the branches lie below each other. Every problem has its own block, with the parts of a problem
 * below it. A node keeps its place when others are added in later cycles, so the picture does not jump while a run goes on.
 */
fun layoutOf(graph: Graph): Layout {
    val children = graph.edges.filter { it.kind == "part" }.groupBy({ it.source }, { it.target })
    val problems = graph.nodes.filter { it.kind == "problem" }.associateBy { it.id }
    val parts = children.values.flatten().toSet()
    val placed = LinkedHashMap<String, Placed>()
    var top = 0f

    fun put(node: GraphNode, x: Float, y: Float) {
        placed[node.id] = Placed(node, x, y, WIDTHS.getValue(node.kind), HEIGHT)
    }

    fun block(problem: GraphNode, depth: Int) {
        if (problem.id in placed) return
        val mine = graph.nodes.filter { it.problemId == problem.id && it.id != problem.id }
        val left = depth * INDENT
        val branches = mine.filter { it.kind == "branch" }
        val memories = mine.filter { it.kind == "memory" }
        put(problem, left, top)
        memories.forEachIndexed { i, node -> put(node, left, top + (i + 1) * ROW) }

        val branchX = left + WIDTHS.getValue("problem") + GAP
        val firstX = branchX + WIDTHS.getValue("branch") + GAP
        val cycleWidth = WIDTHS.getValue("critique") + WIDTHS.getValue("candidate") + 2 * GAP
        branches.forEachIndexed { row, branch ->
            val y = top + row * ROW
            put(branch, branchX, y)
            for (node in mine.filter { it.branchId == branch.id }) {
                val x = firstX + (node.cycle ?: 0) * cycleWidth
                when (node.kind) {
                    "candidate" -> put(node, x, y)
                    "critique" -> put(node, x - GAP - WIDTHS.getValue("critique"), y)
                }
            }
        }
        mine.find { it.kind == "synthesis" }?.let { node ->
            val last = placed.values.filter { it.node.problemId == problem.id && it.node.kind == "candidate" }.maxOfOrNull { it.right }
            val from = placed[graph.edges.find { it.target == node.id }?.source]
            put(node, (last ?: firstX) + GAP * 1.5f, from?.y ?: top)
        }
        top += maxOf(1, branches.size, 1 + memories.size) * ROW + 14f
        children[problem.id].orEmpty().mapNotNull { problems[it] }.forEach { block(it, depth + 1) }
    }

    problems.values.filter { it.id !in parts }.forEach { block(it, 0) }
    return Layout(placed, placed.values.maxOfOrNull { it.right } ?: 0f, placed.values.maxOfOrNull { it.bottom } ?: 0f)
}
