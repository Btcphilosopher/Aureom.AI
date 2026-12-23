package ai.aureom.genii.dashboard

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp

private val corner = RoundedCornerShape(2.dp)

@Composable
fun Panel(title: String? = null, modifier: Modifier = Modifier, note: String? = null, content: @Composable ColumnScope.() -> Unit) {
    Column(
        modifier.background(Palette.panel, corner).border(1.dp, Palette.graphiteLine, corner).padding(12.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        if (title != null) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(title.uppercase(), style = Type.heading)
                if (note != null) {
                    Spacer(Modifier.width(10.dp))
                    Text(note, style = Type.small, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
        }
        content()
    }
}

/** A measured value. `value` is already formatted; "—" means the backend has not measured it yet. */
@Composable
fun Tile(label: String, value: String, modifier: Modifier = Modifier, caption: String? = null, accent: Color = Palette.white) {
    Column(
        modifier.background(Palette.panel, corner).border(1.dp, Palette.graphiteLine, corner).padding(horizontal = 10.dp, vertical = 8.dp),
    ) {
        Text(label.uppercase(), style = Type.label, maxLines = 1, overflow = TextOverflow.Ellipsis)
        Text(value, style = Type.value.copy(color = if (value == Fmt.NONE) Palette.faint else accent), maxLines = 1)
        if (caption != null) Text(caption, style = Type.small, maxLines = 1, overflow = TextOverflow.Ellipsis)
    }
}

@Composable
fun TileRow(vararg tiles: @Composable RowScope.() -> Unit) {
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) { tiles.forEach { it() } }
}

@Composable
fun KeyValue(key: String, value: String, valueColor: Color = Palette.white) {
    Row(Modifier.fillMaxWidth()) {
        Text(key, style = Type.small, modifier = Modifier.width(190.dp), maxLines = 1, overflow = TextOverflow.Ellipsis)
        Text(value, style = Type.body.copy(color = valueColor), maxLines = 2, overflow = TextOverflow.Ellipsis)
    }
}

@Composable
fun StatusChip(status: String?) {
    val c = Palette.status(status)
    Text(
        (status ?: Fmt.NONE).replace('_', ' ').uppercase(),
        style = Type.label.copy(color = c),
        modifier = Modifier.border(1.dp, c.copy(alpha = 0.6f), corner).padding(horizontal = 5.dp, vertical = 1.dp),
        maxLines = 1,
    )
}

data class Col(val title: String, val weight: Float, val alignEnd: Boolean = false)

/** A plain table. Cells are strings; a cell starting with "§" is rendered as a status chip. */
@Composable
fun Table(cols: List<Col>, rows: List<List<String>>, maxRows: Int = 200, onRowClick: ((Int) -> Unit)? = null, selected: Int? = null) {
    Column(Modifier.fillMaxWidth()) {
        Row(Modifier.fillMaxWidth().padding(bottom = 4.dp)) {
            cols.forEach { c ->
                Text(c.title.uppercase(), style = Type.label, modifier = Modifier.weight(c.weight).padding(horizontal = 6.dp), maxLines = 1,
                    overflow = TextOverflow.Ellipsis, textAlign = if (c.alignEnd) androidx.compose.ui.text.style.TextAlign.End else null)
            }
        }
        Box(Modifier.fillMaxWidth().height(1.dp).background(Palette.graphiteLine))
        rows.take(maxRows).forEachIndexed { i, row ->
            val base = Modifier.fillMaxWidth()
                .background(if (i == selected) Palette.graphite else Color.Transparent)
                .let { if (onRowClick != null) it.clickable { onRowClick(i) } else it }
                .padding(vertical = 3.dp)
            Row(base, verticalAlignment = Alignment.CenterVertically) {
                row.forEachIndexed { j, cell ->
                    val c = cols.getOrNull(j) ?: return@forEachIndexed
                    Box(Modifier.weight(c.weight).padding(horizontal = 6.dp), contentAlignment = if (c.alignEnd) Alignment.CenterEnd else Alignment.CenterStart) {
                        if (cell.startsWith("§")) StatusChip(cell.drop(1))
                        else Text(cell, style = Type.body.copy(color = if (cell == Fmt.NONE) Palette.faint else Palette.white),
                            maxLines = 1, overflow = TextOverflow.Ellipsis)
                    }
                }
            }
        }
        if (rows.size > maxRows) Text("… ${rows.size - maxRows} more", style = Type.small)
        if (rows.isEmpty()) Text("no data reported yet", style = Type.small.copy(color = Palette.faint))
    }
}

/** A line over cycles. Points are (cycle number, value); fewer than two points show the single value only. */
@Composable
fun Sparkline(title: String, points: List<Pair<Int, Double>>, modifier: Modifier = Modifier, format: (Double?) -> String = { Fmt.num(it) },
              color: Color = Palette.blueLight, height: Dp = 64.dp, higherIsBetter: Boolean? = true) {
    Column(modifier.background(Palette.panel, corner).border(1.dp, Palette.graphiteLine, corner).padding(10.dp)) {
        val last = points.lastOrNull()?.second
        val prev = points.getOrNull(points.size - 2)?.second
        Row(verticalAlignment = Alignment.Bottom) {
            Text(title.uppercase(), style = Type.label, modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (last != null && prev != null) {
                val delta = last - prev
                val good = higherIsBetter?.let { if (it) delta >= 0 else delta <= 0 }
                Text((if (delta >= 0) "+" else "") + format(delta), style = Type.small.copy(color = when (good) { true -> Palette.blueLight; false -> Palette.amber; null -> Palette.dim }))
            }
        }
        Text(format(last), style = Type.value.copy(color = if (last == null) Palette.faint else Palette.white))
        Canvas(Modifier.fillMaxWidth().height(height).padding(top = 4.dp)) {
            if (points.size < 2) {
                drawLine(Palette.graphiteLine, Offset(0f, size.height / 2), Offset(size.width, size.height / 2), 1f)
                return@Canvas
            }
            val vs = points.map { it.second }
            val lo = vs.min()
            val hi = vs.max()
            val span = if (hi - lo < 1e-12) 1.0 else hi - lo
            val path = Path()
            points.forEachIndexed { i, (_, v) ->
                val x = size.width * i / (points.size - 1)
                val y = (size.height - (v - lo) / span * size.height).toFloat()
                if (i == 0) path.moveTo(x, y) else path.lineTo(x, y)
                drawCircle(color, 2.2f, Offset(x, y))
            }
            drawPath(path, color, style = Stroke(1.6f))
        }
        if (points.isNotEmpty()) {
            Text("cycles ${points.first().first}–${points.last().first}", style = Type.small.copy(color = Palette.faint))
        } else {
            Text("not measured yet", style = Type.small.copy(color = Palette.faint))
        }
    }
}

/** Horizontal bars, one per (label, value); values are drawn relative to the largest. */
@Composable
fun Bars(items: List<Pair<String, Double>>, format: (Double) -> String = { Fmt.num(it) }, color: (String) -> Color = { Palette.blue },
         labelWidth: Dp = 180.dp) {
    val max = items.maxOfOrNull { it.second }?.takeIf { it > 0 } ?: 1.0
    Column(verticalArrangement = Arrangement.spacedBy(3.dp)) {
        items.forEach { (label, v) ->
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(label, style = Type.small, modifier = Modifier.width(labelWidth), maxLines = 1, overflow = TextOverflow.Ellipsis)
                Box(Modifier.weight(1f).height(10.dp)) {
                    Canvas(Modifier.matchParentSize()) {
                        drawRect(Palette.graphite, size = size)
                        drawRect(color(label), size = Size((size.width * (v / max)).toFloat().coerceAtLeast(1f), size.height))
                    }
                }
                Text(format(v), style = Type.small.copy(color = Palette.white), modifier = Modifier.width(90.dp).padding(start = 8.dp), maxLines = 1)
            }
        }
        if (items.isEmpty()) Text("no data reported yet", style = Type.small.copy(color = Palette.faint))
    }
}

@Composable
fun ProgressBar(fraction: Double?, modifier: Modifier = Modifier, color: Color = Palette.amber) {
    Canvas(modifier.height(6.dp)) {
        drawRect(Palette.graphite, size = size)
        if (fraction != null) drawRect(color, size = Size((size.width * fraction.coerceIn(0.0, 1.0)).toFloat(), size.height))
    }
}

@Composable
fun Legend(items: List<Pair<String, Color>>) {
    Row(horizontalArrangement = Arrangement.spacedBy(14.dp), verticalAlignment = Alignment.CenterVertically) {
        items.forEach { (label, c) ->
            Row(verticalAlignment = Alignment.CenterVertically) {
                Box(Modifier.size(9.dp).background(c))
                Spacer(Modifier.width(5.dp))
                Text(label, style = Type.small)
            }
        }
    }
}

@Composable
fun Note(text: String, style: TextStyle = Type.small) = Text(text, style = style.copy(color = Palette.faint))
