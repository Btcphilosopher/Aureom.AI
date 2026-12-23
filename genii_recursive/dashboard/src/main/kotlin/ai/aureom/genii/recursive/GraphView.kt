@file:OptIn(ExperimentalFoundationApi::class)

package ai.aureom.genii.recursive

import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.HorizontalScrollbar
import androidx.compose.foundation.TooltipArea
import androidx.compose.foundation.VerticalScrollbar
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectDragGestures
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.rememberScrollbarAdapter
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.dp
import kotlin.math.abs
import kotlinx.coroutines.launch

private const val MARGIN = 16

/** The recursive intelligence graph: the problems, branches, versions and critiques of a run, as the engine reports them. */
@Composable
fun GraphView(graph: Graph, bestId: String?, focus: String?, onFocus: (String) -> Unit, modifier: Modifier = Modifier) {
    val layout = remember(graph) { layoutOf(graph) }
    val across = rememberScrollState()
    val down = rememberScrollState()
    val scope = rememberCoroutineScope()
    BoxWithConstraints(modifier) {
        // A wide graph is drawn smaller, as long as it can still be read. Beyond that it is scrolled.
        val fit = (maxWidth.value / (layout.width + 2 * MARGIN)).coerceIn(0.72f, 1f)
        val density = LocalDensity.current
        Box(
            Modifier.fillMaxSize().pointerInput(Unit) {
                detectDragGestures { _, by ->
                    scope.launch {
                        across.scrollTo((across.value - by.x).toInt())
                        down.scrollTo((down.value - by.y).toInt())
                    }
                }
            }.verticalScroll(down).horizontalScroll(across),
        ) {
            CompositionLocalProvider(LocalDensity provides Density(density.density * fit, density.fontScale)) {
                Box(Modifier.size((layout.width + 2 * MARGIN).dp, (layout.height + 2 * MARGIN).dp)) {
                    Edges(graph.edges, layout)
                    for (placed in layout.nodes.values) {
                        Node(placed, placed.node.id == bestId, placed.node.id == focus) { onFocus(placed.node.id) }
                    }
                }
            }
        }
        VerticalScrollbar(rememberScrollbarAdapter(down), Modifier.align(Alignment.CenterEnd).fillMaxHeight())
        HorizontalScrollbar(rememberScrollbarAdapter(across), Modifier.align(Alignment.BottomCenter).fillMaxWidth())
    }
}

@Composable
private fun Edges(edges: List<GraphEdge>, layout: Layout) {
    val colors = palette
    Canvas(Modifier.fillMaxSize()) {
        for (edge in edges) {
            val from = layout.nodes[edge.source] ?: continue
            val to = layout.nodes[edge.target] ?: continue
            drawEdge(edge.kind, from, to, colors)
        }
    }
}

private fun DrawScope.drawEdge(kind: String, from: Placed, to: Placed, colors: Palette) {
    fun at(x: Float, y: Float) = Offset((x + MARGIN).dp.toPx(), (y + MARGIN).dp.toPx())
    val dashes = PathEffect.dashPathEffect(floatArrayOf(5.dp.toPx(), 4.dp.toPx()))
    val path = Path()
    when {
        // From a problem down to a part of it, or from a part to the one that needs its result.
        kind == "part" || kind == "needs" || kind == "recalled" -> {
            val x = if (kind == "needs") maxOf(from.x, to.x) + 28 else minOf(from.x, to.x) + 18
            val downward = to.y > from.y
            val start = at(x, if (downward) from.bottom else from.y)
            val end = if (kind == "part") at(to.x, to.middle) else at(x, if (downward) to.y else to.bottom)
            path.moveTo(start.x, start.y)
            if (kind == "part") path.lineTo(start.x, end.y)
            path.lineTo(end.x, end.y)
        }
        // Two branches that stand by different answers: drawn along their right-hand side.
        kind == "disagrees" -> {
            val start = at(from.right, from.middle)
            val end = at(to.right, to.middle)
            val bend = maxOf(start.x, end.x) + (18 + abs(from.y - to.y) / 14).dp.toPx()
            path.moveTo(start.x, start.y)
            path.cubicTo(bend, start.y, bend, end.y, end.x, end.y)
        }
        // A critique of a version that later attempts did not replace: over the top of those attempts.
        from.y == to.y && to.x - from.right > 60 && kind == "criticised" -> {
            val start = at(from.right - 24, from.y)
            val end = at(to.x + 24, to.y)
            path.moveTo(start.x, start.y)
            path.cubicTo(start.x + 20, start.y - 16.dp.toPx(), end.x - 20, end.y - 16.dp.toPx(), end.x, end.y)
        }
        else -> {
            val start = at(from.right, from.middle)
            val end = at(to.x, to.middle)
            val middle = (start.x + end.x) / 2
            path.moveTo(start.x, start.y)
            path.cubicTo(middle, start.y, middle, end.y, end.x, end.y)
        }
    }
    val color = when (kind) {
        "disagrees" -> colors.critical
        "chosen" -> colors.accent
        else -> colors.line
    }
    val width = (if (kind == "chosen") 2.5f else 1.5f).dp.toPx()
    drawPath(path, color, style = Stroke(width, cap = StrokeCap.Round, pathEffect = if (kind in setOf("disagrees", "refused", "needs")) dashes else null))
}

@Composable
private fun Node(placed: Placed, best: Boolean, focused: Boolean, onClick: () -> Unit) {
    val node = placed.node
    val shape = RoundedCornerShape(
        when (node.kind) {
            "branch" -> 29.dp
            "critique" -> 3.dp
            else -> 8.dp
        },
    )
    // Only a node with a model call that has started and not ended is shown as working.
    val working = node.activity.isNotEmpty()
    val border = when {
        focused -> palette.text
        working || best || node.kind == "synthesis" -> palette.accent
        else -> palette.line
    }
    val pulse = if (working) pulse() else 1f
    TooltipArea(
        tooltip = { NodeTip(node) },
        modifier = Modifier.offset((placed.x + MARGIN).dp, (placed.y + MARGIN).dp).size(placed.width.dp, placed.height.dp),
        delayMillis = 350,
    ) {
        Column(
            Modifier.fillMaxSize().clip(shape).background(if (node.kind == "memory") palette.raised else palette.surface)
                .border(if (focused || working || best) 2.dp else 1.dp, border.copy(alpha = pulse), shape)
                .clickable(onClick = onClick).testTag("node:${node.id}")
                .padding(horizontal = if (node.kind == "branch") 16.dp else 10.dp),
            verticalArrangement = Arrangement.Center,
        ) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                if (node.kind != "critique" && node.kind != "memory") StateMark(node.state, withWord = false)
                Text(
                    node.label, style = MaterialTheme.typography.bodySmall, maxLines = 1, overflow = TextOverflow.Ellipsis,
                    fontWeight = if (node.kind in setOf("synthesis", "problem")) FontWeight.SemiBold else FontWeight.Normal,
                )
            }
            Text(
                if (working) node.activity.first() else caption(node, best), color = palette.quiet,
                style = MaterialTheme.typography.labelSmall, maxLines = 1, overflow = TextOverflow.Ellipsis,
            )
        }
    }
}

private fun caption(node: GraphNode, best: Boolean): String = when (node.kind) {
    "candidate" -> "quality ${node.quality?.let { decimals(it) } ?: "–"}${if (best) ", best" else ""}"
    "synthesis" -> "result, ${node.state}"
    "critique" -> "cycle ${node.cycle}"
    "memory" -> "memory, ${node.state}"
    else -> node.state.replace('_', ' ')
}

@Composable
private fun pulse(): Float {
    val alpha by rememberInfiniteTransition().animateFloat(1f, 0.35f, infiniteRepeatable(tween(800), RepeatMode.Reverse))
    return alpha
}

@Composable
private fun NodeTip(node: GraphNode) = Tip {
    Text(node.label, style = MaterialTheme.typography.titleSmall)
    Quiet("${node.kind}, ${node.state.replace('_', ' ')}${node.cycle?.let { ", cycle $it" } ?: ""}")
    node.quality?.let { Quiet("quality ${decimals(it)}, estimated chance to be right ${percent(node.accuracy)}") }
    if (node.detail.isNotBlank()) Quiet(node.detail, maxLines = 6)
    node.activity.forEach { Quiet("working: $it") }
}

@Composable
fun Tip(content: @Composable () -> Unit) {
    val shape = RoundedCornerShape(6.dp)
    Column(Modifier.widthIn(max = 360.dp).clip(shape).background(palette.surface).border(1.dp, palette.line, shape).padding(10.dp)) { content() }
}

/** What the lines of the graph mean. */
@Composable
fun GraphKey() {
    Row(horizontalArrangement = Arrangement.spacedBy(16.dp), verticalAlignment = Alignment.CenterVertically) {
        KeyLine("kept or led to", palette.line, dashed = false)
        KeyLine("revision refused", palette.line, dashed = true)
        KeyLine("answers disagree", palette.critical, dashed = true)
        KeyLine("chosen", palette.accent, dashed = false)
    }
}

@Composable
private fun KeyLine(name: String, color: Color, dashed: Boolean) {
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        Canvas(Modifier.size(22.dp, 8.dp)) {
            val effect = if (dashed) PathEffect.dashPathEffect(floatArrayOf(5.dp.toPx(), 4.dp.toPx())) else null
            drawLine(color, Offset(0f, size.height / 2), Offset(size.width, size.height / 2), 2.dp.toPx(), pathEffect = effect)
        }
        Quiet(name, maxLines = 1)
    }
}
