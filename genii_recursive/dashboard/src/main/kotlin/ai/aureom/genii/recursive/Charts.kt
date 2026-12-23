package ai.aureom.genii.recursive

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.ExperimentalComposeUiApi
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.pointer.PointerEventType
import androidx.compose.ui.input.pointer.onPointerEvent
import androidx.compose.ui.text.TextMeasurer
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.drawText
import androidx.compose.ui.text.rememberTextMeasurer
import androidx.compose.ui.unit.dp
import kotlin.math.roundToInt

data class Series(val name: String, val values: List<Double>, val color: Color)

/** Points that belong to a cycle without being on the line, such as versions that were refused. */
data class Mark(val cycle: Int, val value: Double, val text: String)

/** Something measured from 0 to 1 after every cycle. */
@OptIn(ExperimentalComposeUiApi::class)
@Composable
fun CycleChart(series: List<Series>, marks: List<Mark>, modifier: Modifier = Modifier, asPercent: Boolean = false, tip: (Int) -> List<String>) {
    val measurer = rememberTextMeasurer()
    val colors = palette
    val axis = MaterialTheme.typography.labelSmall.copy(color = colors.quiet)
    val value = MaterialTheme.typography.labelMedium.copy(color = colors.text)
    val last = maxOf(1, series.maxOf { it.values.size } - 1, marks.maxOfOrNull { it.cycle } ?: 0)
    var hover by remember { mutableStateOf<Int?>(null) }
    val name: (Double) -> String = { if (asPercent) percent(it) else decimals(it) }
    BoxWithConstraints(modifier) {
        val left = 40f
        val right = 44f
        val step = (maxWidth.value - left - right) / last
        Canvas(
            Modifier.fillMaxSize()
                .onPointerEvent(PointerEventType.Move) { event ->
                    val x = event.changes.first().position.x / density
                    hover = ((x - left) / step).roundToInt().coerceIn(0, last)
                }
                .onPointerEvent(PointerEventType.Exit) { hover = null },
        ) {
            val bottom = size.height - 20.dp.toPx()
            val top = 8.dp.toPx()
            fun at(cycle: Int, v: Double) = Offset((left + cycle * step).dp.toPx(), (bottom - (bottom - top) * v.coerceIn(0.0, 1.0)).toFloat())
            for (v in listOf(0.0, 0.25, 0.5, 0.75, 1.0)) {
                val y = at(0, v).y
                drawLine(if (v == 0.0) colors.line else colors.grid, Offset(left.dp.toPx(), y), Offset(at(last, v).x, y), 1f)
                if (v != 0.25 && v != 0.75) label(measurer, name(v), axis, Offset((left - 8).dp.toPx(), y), right = true)
            }
            for (cycle in 0..last) label(measurer, "$cycle", axis, Offset(at(cycle, 0.0).x, bottom + 11.dp.toPx()))
            hover?.let { drawLine(colors.line, Offset(at(it, 0.0).x, top), Offset(at(it, 0.0).x, bottom), 1f) }
            for (one in series) {
                val path = Path()
                one.values.forEachIndexed { i, v -> at(i, v).let { if (i == 0) path.moveTo(it.x, it.y) else path.lineTo(it.x, it.y) } }
                drawPath(path, one.color, style = Stroke(2.dp.toPx(), cap = StrokeCap.Round, join = StrokeJoin.Round))
                one.values.forEachIndexed { i, v -> dot(at(i, v), one.color, colors.surface) }
            }
            for (mark in marks) at(mark.cycle, mark.value).let {
                drawCircle(colors.surface, 5.dp.toPx(), it)
                drawCircle(colors.quiet, 4.dp.toPx(), it, style = Stroke(1.5.dp.toPx()))
            }
            if (series.size == 1) series[0].values.lastOrNull()?.let {
                val end = at(series[0].values.size - 1, it)
                label(measurer, name(it), value, Offset(end.x + 8.dp.toPx(), end.y), start = true)
            }
        }
        hover?.let { cycle ->
            val lines = tip(cycle)
            val x = left + cycle * step
            // The box is on the side of the line that has room for it.
            val place = if (x > maxWidth.value / 2) x - 252 else x + 12
            if (lines.isNotEmpty()) Box(Modifier.offset(place.dp, 4.dp).width(240.dp), contentAlignment = if (place < x) Alignment.TopEnd else Alignment.TopStart) {
                Tip {
                    Text(if (cycle == 0) "First attempt" else "Cycle $cycle", style = MaterialTheme.typography.titleSmall)
                    lines.forEach { Quiet(it) }
                }
            }
        }
    }
}

private fun DrawScope.dot(at: Offset, color: Color, ring: Color) {
    drawCircle(ring, 6.dp.toPx(), at)
    drawCircle(color, 4.dp.toPx(), at)
}

private fun DrawScope.label(measurer: TextMeasurer, text: String, style: TextStyle, at: Offset, right: Boolean = false, start: Boolean = false) {
    val drawn = measurer.measure(text, style)
    val x = if (right) at.x - drawn.size.width else if (start) at.x else at.x - drawn.size.width / 2
    drawText(drawn, topLeft = Offset(x, at.y - drawn.size.height / 2))
}

@Composable
fun SeriesKey(names: List<Pair<String, Color>>) {
    Row(horizontalArrangement = Arrangement.spacedBy(16.dp), verticalAlignment = Alignment.CenterVertically) {
        for ((name, color) in names) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                Box(Modifier.size(8.dp).clip(CircleShape).background(color))
                Quiet(name, maxLines = 1)
            }
        }
    }
}

/** A share of 1 with its name in front and its value behind. */
@Composable
fun ShareBar(name: String, value: Double, note: String = "", nameWidth: Int = 128) {
    Row(Modifier.fillMaxWidth().padding(vertical = 3.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(name, Modifier.width(nameWidth.dp), style = MaterialTheme.typography.bodySmall, maxLines = 1)
        Box(Modifier.weight(1f).height(10.dp)) {
            Box(Modifier.fillMaxSize().background(palette.raised))
            val shape = RoundedCornerShape(topEnd = 4.dp, bottomEnd = 4.dp)
            Box(Modifier.fillMaxWidth(value.coerceIn(0.0, 1.0).toFloat()).height(10.dp).clip(shape).background(palette.accent))
        }
        Text(decimals(value), Modifier.width(44.dp).padding(start = 8.dp), style = MaterialTheme.typography.bodySmall, maxLines = 1)
        if (note.isNotEmpty()) Quiet(note, Modifier.width(76.dp), maxLines = 1)
    }
}
