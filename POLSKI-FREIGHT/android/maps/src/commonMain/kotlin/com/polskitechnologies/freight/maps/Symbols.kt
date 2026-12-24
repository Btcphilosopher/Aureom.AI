package com.polskitechnologies.freight.maps

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.size
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Fill
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.text.TextMeasurer
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.drawText
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

/** Side of the square a symbol is drawn in, including room for the count and the selection ring. */
internal val SymbolBox = 40.dp

/**
 * Moves symbols that share a town apart. Cargo waiting in Łódź, a vehicle and a warehouse there would
 * otherwise cover each other.
 */
internal val Symbol.shift: Offset
    get() = when (this) {
        Symbol.Collection -> Offset(-11f, 0f)
        Symbol.VehicleAvailable -> Offset(11f, 0f)
        Symbol.Delivery -> Offset(0f, 13f)
        Symbol.Warehouse -> Offset(0f, -14f)
        else -> Offset.Zero
    }

/** Drawing order: what moves lies above what stands. */
internal val Symbol.layer: Int
    get() = when (this) {
        Symbol.VehicleInTransit -> 3
        Symbol.Collection, Symbol.Delivery, Symbol.VehicleAvailable -> 2
        else -> 1
    }

/** The symbol as the legend shows it. */
@Composable
fun SymbolIcon(symbol: Symbol, modifier: Modifier = Modifier) {
    Canvas(modifier.size(18.dp)) { drawShape(symbol, center) }
}

internal fun DrawScope.drawSymbol(symbol: Symbol, count: Int, selected: Boolean, at: Offset, measurer: TextMeasurer, font: FontFamily?) {
    if (selected) {
        drawCircle(MapColors.Navy.copy(alpha = .18f), 15.dp.toPx(), at)
        drawCircle(MapColors.Navy, 15.dp.toPx(), at, style = Stroke(1.5.dp.toPx()))
    }
    drawShape(symbol, at)
    if (count > 1) {
        val text = measurer.measure(if (count > 99) "99+" else "$count", CountStyle.copy(fontFamily = font))
        val size = Size(text.size.width + 6.dp.toPx(), text.size.height + 0f)
        val corner = at + Offset(3.dp.toPx(), -13.dp.toPx())
        drawRoundRect(Color.White, corner - Offset(1f, 1f), Size(size.width + 2, size.height + 2), CornerRadius(size.height / 2))
        drawRoundRect(MapColors.Navy, corner, size, CornerRadius(size.height / 2))
        drawText(text, Color.White, corner + Offset(3.dp.toPx(), 0f))
    }
}

private fun DrawScope.drawShape(symbol: Symbol, at: Offset) {
    val u = 1.dp.toPx()
    fun path(vararg points: Pair<Float, Float>) = Path().apply {
        points.forEachIndexed { i, (x, y) -> if (i == 0) moveTo(at.x + x * u, at.y + y * u) else lineTo(at.x + x * u, at.y + y * u) }
        close()
    }
    fun shape(shape: Path, fill: Color, line: Color) {
        drawPath(shape, fill, style = Fill)
        drawPath(shape, line, style = Stroke(1.6f * u))
    }
    when (symbol) {
        Symbol.VehicleAvailable -> {
            drawCircle(Color.White, 6.5f * u, at)
            drawCircle(MapColors.Blue, 6.5f * u, at, style = Stroke(3 * u))
        }
        Symbol.VehicleInTransit -> {
            drawCircle(Color.White, 8.5f * u, at)
            drawCircle(MapColors.Red, 7 * u, at)
        }
        Symbol.Collection -> shape(path(-5f to -5f, 5f to -5f, 5f to 5f, -5f to 5f), Color.White, MapColors.Navy)
        Symbol.Delivery -> shape(path(-5f to -5f, 5f to -5f, 5f to 5f, -5f to 5f), MapColors.Navy, Color.White)
        Symbol.Warehouse -> shape(path(0f to -7f, 7f to -1.5f, 7f to 6f, -7f to 6f, -7f to -1.5f), MapColors.Steel, Color.White)
        Symbol.DistributionCentre -> shape(path(0f to -7f, 7f to 0f, 0f to 7f, -7f to 0f), MapColors.Steel, Color.White)
        Symbol.Port -> shape(path(-8f to -3f, 8f to -3f, 5f to 5f, -5f to 5f), MapColors.Blue, Color.White)
        Symbol.RailTerminal -> {
            shape(path(-8f to -5f, 8f to -5f, 8f to 5f, -8f to 5f), Color.White, MapColors.Steel)
            for (x in listOf(-4f, 0f, 4f)) drawLine(MapColors.Steel, at + Offset(x * u, -5 * u), at + Offset(x * u, 5 * u), 1.6f * u)
        }
    }
}

internal val CountStyle = TextStyle(fontSize = 9.sp, lineHeight = 12.sp, fontWeight = FontWeight.SemiBold)
internal val NameStyle = TextStyle(fontSize = 11.sp, lineHeight = 14.sp, color = MapColors.Steel)
