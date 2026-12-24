package com.polskitechnologies.freight.ui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.size
import androidx.compose.material3.LocalTextStyle
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.pointer.PointerEventPass
import androidx.compose.ui.input.pointer.PointerEventType
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.drawText
import androidx.compose.ui.text.rememberTextMeasurer
import androidx.compose.ui.unit.dp
import com.polskitechnologies.freight.localisation.Res
import com.polskitechnologies.freight.localisation.as_chart
import com.polskitechnologies.freight.localisation.as_table
import kotlin.math.abs
import kotlin.math.ceil
import kotlin.math.floor
import kotlin.math.log10
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow

/** [values] line up with the chart's x positions; null where the series has no value. */
class Series(val name: String, val color: Color, val values: List<Double?>, val dashed: Boolean = false)

/** Round axis steps: 0, 500, 1000 rather than 0, 437, 874. */
internal fun ticks(low: Double, high: Double, about: Int = 4): List<Double> {
    val span = max(high - low, 1e-9)
    val rough = span / about
    val magnitude = 10.0.pow(floor(log10(rough)))
    val step = listOf(1.0, 2.0, 5.0, 10.0).first { it * magnitude >= rough * .999 } * magnitude
    val from = floor(low / step).toInt()
    val to = ceil(high / step - 1e-9).toInt()
    return (from..to).map { it * step }
}

/** Lines over a shared x axis, with a crosshair that names every value at a point, and the same data as a table. */
@Composable
fun LineChart(title: String, xs: List<String>, xTitle: String, series: List<Series>, value: (Double) -> String, axis: (Double) -> String) {
    var asTable by remember { mutableStateOf(false) }
    var at by remember(xs) { mutableStateOf<Int?>(null) }
    Section(title, actions = { LinkText(tr(if (asTable) Res.string.as_chart else Res.string.as_table)) { asTable = !asTable } }) {
        if (asTable) {
            Table(xs.indices.toList(), textCol(xTitle) { xs[it] }, *series.map { s -> textCol<Int>(s.name, end = true) { i -> s.values[i]?.let(value) ?: "–" } }.toTypedArray())
            return@Section
        }
        val shown = at
        // One series needs no legend, the title names it.
        if (series.size > 1 || shown != null) FlowRow(horizontalArrangement = Arrangement.spacedBy(20.dp)) {
            if (shown != null) Words(xs[shown], style = Type.Strong)
            for (s in series) if (shown == null || s.values[shown] != null) Row(horizontalArrangement = Arrangement.spacedBy(7.dp), verticalAlignment = Alignment.CenterVertically) {
                Canvas(Modifier.size(16.dp, 3.dp)) { drawLine(s.color, Offset(0f, center.y), Offset(size.width, center.y), 2.dp.toPx(), pathEffect = if (s.dashed) PathEffect.dashPathEffect(floatArrayOf(4.dp.toPx(), 3.dp.toPx())) else null) }
                Words(s.name + if (shown != null) ": ${value(s.values[shown]!!)}" else "")
            }
        }
        val measurer = rememberTextMeasurer()
        val style = LocalTextStyle.current.merge(Type.Small)
        val all = series.flatMap { it.values }.filterNotNull()
        val steps = ticks(min(0.0, all.minOrNull() ?: 0.0), all.maxOrNull() ?: 1.0)
        Canvas(
            Modifier.fillMaxWidth().height(230.dp).semantics { contentDescription = title }.pointerInput(xs) {
                val pick = { x: Float -> at = nearest(x, xs.size, size.width.toFloat(), 56.dp.toPx(), 12.dp.toPx()) }
                awaitPointerEventScope {
                    while (true) {
                        val event = awaitPointerEvent(PointerEventPass.Main)
                        when (event.type) {
                            PointerEventType.Move, PointerEventType.Enter, PointerEventType.Press -> pick(event.changes.first().position.x)
                            PointerEventType.Exit -> at = null
                            else -> Unit
                        }
                    }
                }
            },
        ) {
            val left = 56.dp.toPx()
            val right = size.width - 12.dp.toPx()
            val top = 8.dp.toPx()
            val bottom = size.height - 24.dp.toPx()
            fun x(i: Int) = if (xs.size < 2) (left + right) / 2 else left + (right - left) * i / (xs.size - 1)
            fun y(v: Double) = (bottom - (bottom - top) * (v - steps.first()) / (steps.last() - steps.first())).toFloat()
            for (step in steps) {
                drawLine(if (abs(step) < 1e-9) Palette.Outline else Palette.Line, Offset(left, y(step)), Offset(right, y(step)), 1f)
                val text = measurer.measure(axis(step), style)
                drawText(text, topLeft = Offset(left - text.size.width - 8.dp.toPx(), y(step) - text.size.height / 2))
            }
            // As many x labels as fit without touching.
            val widest = xs.maxOfOrNull { measurer.measure(it, style).size.width } ?: 0
            val every = max(1, ceil((widest + 18.dp.toPx()) * xs.size / (right - left)).toInt())
            for (i in xs.indices step every) {
                val text = measurer.measure(xs[i], style)
                drawText(text, topLeft = Offset((x(i) - text.size.width / 2).coerceIn(0f, size.width - text.size.width), bottom + 6.dp.toPx()))
            }
            if (shown != null) drawLine(Palette.Outline, Offset(x(shown), top), Offset(x(shown), bottom), 1.dp.toPx())
            for (s in series) {
                val path = Path()
                var drawing = false
                s.values.forEachIndexed { i, v ->
                    if (v == null) drawing = false else {
                        if (drawing) path.lineTo(x(i), y(v)) else path.moveTo(x(i), y(v))
                        drawing = true
                    }
                }
                drawPath(path, s.color, style = Stroke(2.dp.toPx(), cap = StrokeCap.Round, join = StrokeJoin.Round, pathEffect = if (s.dashed) PathEffect.dashPathEffect(floatArrayOf(6.dp.toPx(), 5.dp.toPx())) else null))
                shown?.let { s.values[it] }?.let { v ->
                    drawCircle(Color.White, 6.dp.toPx(), Offset(x(shown), y(v)))
                    drawCircle(s.color, 4.dp.toPx(), Offset(x(shown), y(v)))
                }
            }
        }
    }
}

internal fun nearest(x: Float, count: Int, width: Float, left: Float, right: Float): Int? {
    if (count == 0) return null
    val share = (x - left) / (width - left - right).coerceAtLeast(1f)
    return (share * (count - 1) + .5f).toInt().coerceIn(0, count - 1)
}

/** Horizontal bars for comparing named amounts. */
@Composable
fun Bars(rows: List<Pair<String, Double>>, value: (Double) -> String) {
    val most = rows.maxOfOrNull { it.second } ?: return
    Column(verticalArrangement = Arrangement.spacedBy(9.dp)) {
        for ((label, amount) in rows) Column {
            Row(Modifier.fillMaxWidth(), Arrangement.SpaceBetween) {
                Words(label)
                Words(value(amount), style = Type.Strong)
            }
            Meter(if (most > 0) amount / most else 0.0, height = 8.dp)
        }
    }
}
