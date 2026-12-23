package ai.aureom.genii.dashboard

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.drawText
import androidx.compose.ui.text.rememberTextMeasurer
import androidx.compose.ui.unit.sp
import kotlinx.serialization.json.JsonElement
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sqrt
import kotlin.random.Random

data class GNode(val id: String, val label: String, val concept: String, val status: String, val degree: Int)
data class GEdge(val src: String, val dst: String, val rel: String, val status: String, val confidence: Double?)

/** Fruchterman–Reingold layout in the unit square; deterministic for a given graph and seed. */
object ForceLayout {
    fun layout(nodes: List<GNode>, edges: List<GEdge>, iterations: Int = 250, seed: Int = 7): Map<String, Pair<Float, Float>> {
        val n = nodes.size
        if (n == 0) return emptyMap()
        val index = nodes.withIndex().associate { it.value.id to it.index }
        val rnd = Random(seed)
        val x = FloatArray(n) { rnd.nextFloat() }
        val y = FloatArray(n) { rnd.nextFloat() }
        val k = sqrt(1f / n)
        val links = edges.mapNotNull { e -> val a = index[e.src]; val b = index[e.dst]; if (a != null && b != null && a != b) a to b else null }
        var temp = 0.1f
        val dx = FloatArray(n)
        val dy = FloatArray(n)
        repeat(iterations) {
            dx.fill(0f); dy.fill(0f)
            for (i in 0 until n) for (j in i + 1 until n) {
                val ddx = x[i] - x[j]
                val ddy = y[i] - y[j]
                val d2 = max(ddx * ddx + ddy * ddy, 1e-6f)
                val f = k * k / d2
                dx[i] += ddx * f; dy[i] += ddy * f
                dx[j] -= ddx * f; dy[j] -= ddy * f
            }
            for ((a, b) in links) {
                val ddx = x[a] - x[b]
                val ddy = y[a] - y[b]
                val d = max(sqrt(ddx * ddx + ddy * ddy), 1e-4f)
                val f = d / k
                dx[a] -= ddx * f; dy[a] -= ddy * f
                dx[b] += ddx * f; dy[b] += ddy * f
            }
            for (i in 0 until n) {
                // gentle pull to the centre keeps disconnected components on screen
                dx[i] += (0.5f - x[i]) * 0.05f / k
                dy[i] += (0.5f - y[i]) * 0.05f / k
                val d = max(sqrt(dx[i] * dx[i] + dy[i] * dy[i]), 1e-6f)
                x[i] += dx[i] / d * min(d, temp)
                y[i] += dy[i] / d * min(d, temp)
            }
            temp = max(temp * 0.985f, 0.002f)
        }
        // normalise into [0, 1]
        val minX = x.min(); val maxX = x.max(); val minY = y.min(); val maxY = y.max()
        val sx = max(maxX - minX, 1e-6f); val sy = max(maxY - minY, 1e-6f)
        return nodes.withIndex().associate { (i, node) -> node.id to (((x[i] - minX) / sx) to ((y[i] - minY) / sy)) }
    }

    fun parse(graph: JsonElement?): Pair<List<GNode>, List<GEdge>> {
        val nodes = graph["nodes"].items.map {
            GNode(it["id"].str ?: "", it["label"].str ?: "", it["concept"].str ?: "", it["status"].str ?: "", it["degree"].lng?.toInt() ?: 0)
        }
        val edges = graph["edges"].items.map {
            GEdge(it["src"].str ?: "", it["dst"].str ?: "", it["rel"].str ?: "", it["status"].str ?: "", it["confidence"].dbl)
        }
        return nodes to edges
    }
}

fun edgeColor(status: String): Color = when (status) {
    "verified", "corroborated" -> Palette.blueLight
    "source_asserted" -> Palette.blue
    "statistical_association" -> Palette.amberDim
    "hypothesis" -> Palette.amber
    "contested" -> Palette.alert
    "synthetic" -> Palette.faint
    else -> Palette.graphiteLine
}

/** The knowledge graph. Edge colour encodes epistemic status, so facts, associations and hypotheses stay distinct. */
@Composable
fun GraphCanvas(graph: JsonElement?, statusFilter: Set<String>, selected: String?, onSelect: (String?) -> Unit, modifier: Modifier) {
    val (nodes, allEdges) = remember(graph) { ForceLayout.parse(graph) }
    val pos = remember(graph) { ForceLayout.layout(nodes, allEdges) }
    val edges = allEdges.filter { statusFilter.isEmpty() || it.status in statusFilter }
    val measurer = rememberTextMeasurer()
    val maxDeg = nodes.maxOfOrNull { it.degree }?.coerceAtLeast(1) ?: 1
    Canvas(
        modifier.pointerInput(graph) {
            detectTapGestures { p ->
                val w = size.width.toFloat(); val h = size.height.toFloat(); val pad = 30f
                val hit = nodes.minByOrNull { nd ->
                    val (nx, ny) = pos[nd.id] ?: return@minByOrNull Float.MAX_VALUE
                    val dx = pad + nx * (w - 2 * pad) - p.x; val dy = pad + ny * (h - 2 * pad) - p.y
                    dx * dx + dy * dy
                }
                val hp = hit?.let { pos[it.id] }
                val near = hp != null && run {
                    val dx = pad + hp.first * (w - 2 * pad) - p.x; val dy = pad + hp.second * (h - 2 * pad) - p.y
                    dx * dx + dy * dy < 400f
                }
                onSelect(if (near) hit?.id else null)
            }
        },
    ) {
        val pad = 30f
        fun at(id: String): Offset? = pos[id]?.let { (nx, ny) -> Offset(pad + nx * (size.width - 2 * pad), pad + ny * (size.height - 2 * pad)) }
        for (e in edges) {
            val a = at(e.src) ?: continue
            val b = at(e.dst) ?: continue
            val dashed = e.status in setOf("statistical_association", "hypothesis")
            val highlight = selected != null && (e.src == selected || e.dst == selected)
            drawLine(edgeColor(e.status).copy(alpha = if (highlight) 1f else 0.55f), a, b, if (highlight) 2f else 1f,
                pathEffect = if (dashed) PathEffect.dashPathEffect(floatArrayOf(6f, 4f)) else null)
        }
        for (nd in nodes) {
            val p = at(nd.id) ?: continue
            val r = 3f + 7f * sqrt(nd.degree.toFloat() / maxDeg)
            val c = if (nd.id == selected) Palette.amber else Palette.status(nd.status).copy(alpha = 0.9f)
            drawCircle(c, r, p)
            if (nd.degree >= maxDeg / 3 || nd.id == selected) {
                drawText(measurer, nd.label.take(22), p + Offset(r + 3f, -6f),
                    TextStyle(fontFamily = Mono, fontSize = 9.sp, color = if (nd.id == selected) Palette.amber else Palette.dim))
            }
        }
    }
}
