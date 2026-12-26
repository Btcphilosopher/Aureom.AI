@file:OptIn(ExperimentalComposeUiApi::class)

package dashboard

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.ExperimentalComposeUiApi
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.clipRect
import androidx.compose.ui.input.pointer.PointerEventType
import androidx.compose.ui.input.pointer.onPointerEvent
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextMeasurer
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.drawText
import androidx.compose.ui.text.rememberTextMeasurer
import androidx.compose.ui.unit.sp
import java.util.Locale
import kotlin.math.abs
import kotlin.math.ceil
import kotlin.math.floor
import kotlin.math.log10
import kotlin.math.pow

private class Pen(val scope: DrawScope, val text: TextMeasurer, val palette: Palette) {
    fun dp(value: Float) = value * scope.density

    /** Draws a label; `ax` and `ay` say which part of it sits at (x, y): 0 = left/top, 1 = right/bottom. */
    fun label(value: String, x: Float, y: Float, ax: Float = 0f, ay: Float = 0f, colour: Color = palette.muted): Size {
        val layout = text.measure(value, TextStyle(color = colour, fontSize = 11.sp))
        val left = (x - layout.size.width * ax).coerceIn(0f, maxOf(0f, scope.size.width - layout.size.width))
        scope.drawText(layout, topLeft = Offset(left, y - layout.size.height * ay))
        return Size(layout.size.width.toFloat(), layout.size.height.toFloat())
    }

    fun horizontal(plot: Rect, y: Float) = scope.drawLine(palette.line, Offset(plot.left, y), Offset(plot.right, y), dp(1f))

    /** A limit: dashed, in text colour, ending in its name and value. */
    fun limit(plot: Rect, y: Float, name: String, above: Boolean) {
        val dashes = PathEffect.dashPathEffect(floatArrayOf(dp(6f), dp(4f)))
        scope.drawLine(palette.muted, Offset(plot.left, y), Offset(plot.right, y), dp(1.5f), pathEffect = dashes)
        label(name, plot.right, if (above) y - dp(2f) else y + dp(2f), ax = 1f, ay = if (above) 1f else 0f)
    }

    fun tooltip(plot: Rect, x: Float, lines: List<String>) {
        val layouts = lines.mapIndexed { i, line -> text.measure(line, TextStyle(color = if (i == 0) palette.muted else palette.text, fontSize = 12.sp)) }
        val width = layouts.maxOf { it.size.width } + dp(20f)
        val height = layouts.sumOf { it.size.height } + dp(14f)
        val left = if (x + dp(12f) + width > plot.right) x - dp(12f) - width else x + dp(12f)
        val corner = Offset(left.coerceAtLeast(0f), plot.top + dp(8f))
        scope.drawRoundRect(palette.surface, corner, Size(width, height), CornerRadius(dp(6f)))
        scope.drawRoundRect(palette.line, corner, Size(width, height), CornerRadius(dp(6f)), Stroke(dp(1f)))
        var y = corner.y + dp(7f)
        for (layout in layouts) {
            scope.drawText(layout, topLeft = Offset(corner.x + dp(10f), y))
            y += layout.size.height
        }
    }

    fun crosshair(plot: Rect, x: Float) = scope.drawLine(palette.muted, Offset(x, plot.top), Offset(x, plot.bottom), dp(1f))

    fun dot(x: Float, y: Float, colour: Color = palette.series) {
        scope.drawCircle(palette.surface, dp(6f), Offset(x, y))
        scope.drawCircle(colour, dp(4f), Offset(x, y))
    }

    fun line(points: List<Offset>) {
        if (points.size == 1) return dot(points[0].x, points[0].y)
        val path = Path().apply { points.forEachIndexed { i, p -> if (i == 0) moveTo(p.x, p.y) else lineTo(p.x, p.y) } }
        scope.drawPath(path, palette.series, style = Stroke(dp(2f), cap = StrokeCap.Round, join = StrokeJoin.Round))
    }
}

@Composable
private fun Chart(description: String, modifier: Modifier, draw: Pen.(plot: Rect, hover: Offset?) -> Unit) {
    var hover by remember { mutableStateOf<Offset?>(null) }
    val palette = LocalPalette.current
    val measurer = rememberTextMeasurer()
    Box(modifier) {
        Canvas(
            Modifier.fillMaxSize().semantics { contentDescription = description }
                .onPointerEvent(PointerEventType.Move) { hover = it.changes.first().position }
                .onPointerEvent(PointerEventType.Exit) { hover = null },
        ) {
            val pen = Pen(this, measurer, palette)
            val plot = Rect(pen.dp(58f), pen.dp(12f), size.width - pen.dp(12f), size.height - pen.dp(26f))
            if (plot.width > 20 && plot.height > 20) pen.draw(plot, hover?.takeIf { plot.contains(it) })
        }
    }
}

/** Frequency over time: the mean as a line inside the band between lowest and highest reading. */
@Composable
fun FrequencyChart(series: Series, limits: Thresholds, events: List<Event>, modifier: Modifier = Modifier) {
    val description = "Frequency from ${time(series.startNs)} to ${time(series.endNs)}, ${events.size} events"
    Chart(description, modifier) { plot, hover ->
        val (bottom, top) = frequencyRange(series.low.asSequence().filterNotNull() + series.high.asSequence().filterNotNull(), limits)
        val x = Scale(series.startNs.toDouble(), series.endNs.toDouble(), plot.left, plot.right)
        val y = Scale(bottom, top, plot.bottom, plot.top)
        frequencyAxis(plot, y)
        timeAxis(plot, x, series.startNs, series.endNs)
        limitLines(plot, y, limits)

        scope.clipRect(plot.left, plot.top, plot.right, plot.bottom) {
            for (run in runs(series.mean)) {
                val band = Path()
                run.forEachIndexed { i, k -> x(series.timeNs[k].toDouble()).let { px -> if (i == 0) band.moveTo(px, y(series.high[k]!!)) else band.lineTo(px, y(series.high[k]!!)) } }
                run.reversed().forEach { k -> band.lineTo(x(series.timeNs[k].toDouble()), y(series.low[k]!!)) }
                scope.drawPath(band, palette.series.copy(alpha = 0.18f))
                line(run.map { k -> Offset(x(series.timeNs[k].toDouble()), y(series.mean[k]!!)) })
            }
            // Events sit on a strip along the time axis; wide enough to see even when they last one sample.
            for (event in events) {
                val left = x(event.startNs.toDouble())
                val width = maxOf(x(event.endNs.toDouble()) - left, dp(8f))
                scope.drawRoundRect(palette.surface, Offset(left - dp(2f), plot.bottom - dp(9f)), Size(width + dp(4f), dp(9f)), CornerRadius(dp(4f)))
                scope.drawRoundRect(palette.of(event.severity), Offset(left, plot.bottom - dp(7f)), Size(width, dp(5f)), CornerRadius(dp(2.5f)))
            }
        }
        if (hover != null && series.timeNs.isNotEmpty()) {
            val at = x.invert(hover.x)
            val nearest = series.timeNs.indices.minBy { abs(series.timeNs[it] - at) }
            val px = x(series.timeNs[nearest].toDouble())
            crosshair(plot, px)
            val mean = series.mean[nearest]
            if (mean != null) dot(px, y(mean))
            val values = if (mean == null) listOf("No reading") else listOf(
                "${mean.fixed(4)} Hz",
                "${series.low[nearest]!!.fixed(3)} to ${series.high[nearest]!!.fixed(3)} Hz",
            )
            val slack = (series.endNs - series.startNs) * 4.0 / plot.width
            val here = events.filter { at >= it.startNs - slack && at <= it.endNs + slack }.take(4).map { "${it.severity.symbol} ${it.title}" }
            tooltip(plot, px, listOf(time(series.timeNs[nearest])) + values + here)
        }
    }
}

private fun Pen.frequencyAxis(plot: Rect, y: Scale) {
    val marks = ticks(minOf(y.from, y.to), maxOf(y.from, y.to), (plot.height / dp(44f)).toInt().coerceIn(2, 8))
    val digits = if (marks.size > 1) ceil(-log10(marks[1] - marks[0]) - 1e-9).toInt().coerceIn(1, 4) else 2
    for (mark in marks) {
        horizontal(plot, y(mark))
        label("${mark.fixed(digits)} Hz", plot.left - dp(6f), y(mark), ax = 1f, ay = 0.5f)
    }
}

private fun Pen.timeAxis(plot: Rect, x: Scale, startNs: Long, endNs: Long) {
    val marks = timeTicks(startNs, endNs, (plot.width / dp(110f)).toInt().coerceIn(2, 10))
    val step = if (marks.size > 1) marks[1] - marks[0] else endNs - startNs
    for (mark in marks) label(tickLabel(mark, step), x(mark.toDouble()), plot.bottom + dp(6f), ax = 0.5f)
}

private fun Pen.limitLines(plot: Rect, y: Scale, limits: Thresholds) {
    for ((name, distance) in listOf("Operational" to limits.operational, "Statutory" to limits.statutory)) {
        for (sign in listOf(1, -1)) {
            val value = limits.nominal + sign * distance
            if (value > minOf(y.from, y.to) && value < maxOf(y.from, y.to)) limit(plot, y(value), "$name ${value.fixed(2)} Hz", above = sign > 0)
        }
    }
}

/** Spectral density on a logarithmic axis, with the strongest oscillations named. */
@Composable
fun SpectrumChart(spectrum: Spectrum, modifier: Modifier = Modifier) {
    Chart("Spectral density from 0 to ${spectrum.frequency.lastOrNull()?.fixed(1)} Hz, ${spectrum.peaks.size} oscillations", modifier) { plot, hover ->
        val positive = spectrum.density.filter { it > 0 }
        if (positive.isEmpty()) return@Chart
        val top = ceil(log10(positive.max()) + 0.3)
        val bottom = maxOf(floor(log10(positive.min())), top - 9)
        val x = Scale(0.0, spectrum.frequency.last(), plot.left, plot.right)
        val y = Scale(bottom, top, plot.bottom, plot.top)
        for (power in bottom.toInt()..top.toInt()) {
            horizontal(plot, y(power.toDouble()))
            if ((power - top.toInt()) % 2 == 0) label("10${superscript(power)}", plot.left - dp(6f), y(power.toDouble()), ax = 1f, ay = 0.5f)
        }
        for (mark in ticks(0.0, spectrum.frequency.last(), 8)) label("${mark.fixed(2)} Hz", x(mark), plot.bottom + dp(6f), ax = 0.5f)
        fun height(index: Int) = y(log10(spectrum.density[index].coerceAtLeast(10.0.pow(bottom))))
        scope.clipRect(plot.left, plot.top, plot.right, plot.bottom) { line(spectrum.frequency.indices.map { Offset(x(spectrum.frequency[it]), height(it)) }) }

        fun nearest(frequency: Double) = spectrum.frequency.indices.minBy { abs(spectrum.frequency[it] - frequency) }
        for (peak in spectrum.peaks.take(3)) {
            val index = nearest(peak.frequency)
            dot(x(peak.frequency), height(index))
            label("${peak.frequency.fixed(2)} Hz, ${(peak.amplitude * 1000).fixed(0)} mHz", x(peak.frequency) + dp(9f), height(index), ay = 0.7f, colour = palette.text)
        }
        if (hover != null) {
            val index = nearest(x.invert(hover.x))
            val px = x(spectrum.frequency[index])
            crosshair(plot, px)
            dot(px, height(index))
            tooltip(plot, px, listOf("${spectrum.frequency[index].fixed(3)} Hz", "%.2e Hz²/Hz".format(Locale.ROOT, spectrum.density[index])))
        }
    }
}

private fun superscript(value: Int) = value.toString().map { if (it == '-') '⁻' else "⁰¹²³⁴⁵⁶⁷⁸⁹"[it - '0'] }.joinToString("")
