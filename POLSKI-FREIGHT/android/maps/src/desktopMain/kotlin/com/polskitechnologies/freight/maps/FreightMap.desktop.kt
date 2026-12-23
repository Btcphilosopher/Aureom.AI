package com.polskitechnologies.freight.maps

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.gestures.detectTransformGestures
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.ExperimentalComposeUiApi
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.PathFillType
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.withTransform
import androidx.compose.ui.input.pointer.PointerEventType
import androidx.compose.ui.input.pointer.onPointerEvent
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.TextMeasurer
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.drawText
import androidx.compose.ui.text.rememberTextMeasurer
import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import kotlin.math.pow
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/** Paths are kept in these units per world: large enough for float precision, small enough to stay exact. */
private const val UNITS = 65_536f

/** MapLibre has no Compose component for desktop Java, so the desktop draws the same scene itself, without tiles. */
@OptIn(ExperimentalComposeUiApi::class)
@Composable
actual fun FreightMap(
    scene: Scene,
    selected: String?,
    onSelect: (String?) -> Unit,
    focus: List<GeoPoint>,
    tiles: Tiles?,
    modifier: Modifier,
) {
    val density = LocalDensity.current
    val measurer = rememberTextMeasurer(256)
    val font = LocalMapFont.current
    val spread = focus.isEmpty()
    val land by produceState<Path?>(null) {
        value = withContext(Dispatchers.Default) { path(Outlines.rings(Outlines.geoJson()), closed = true) }
    }
    val lines = remember(scene.paths) { scene.paths.map { it.style to path(listOf(it.points), closed = false) } }
    val marks = remember(scene.marks) { scene.marks.sortedBy { it.symbol.layer } }
    var size by remember { mutableStateOf(IntSize.Zero) }
    var view by remember { mutableStateOf<Viewport?>(null) }
    var shown by remember { mutableStateOf<List<GeoPoint>?>(null) }

    LaunchedEffect(focus, size) {
        if (size == IntSize.Zero) return@LaunchedEffect
        val (width, height) = size.width.toFloat() to size.height.toFloat()
        // Resizing the window keeps the place a person has moved to; a new focus does not.
        view = view?.takeIf { shown == focus }?.copy(width = width, height = height)
            ?: Viewport.showing(focus.ifEmpty { if (height > width) Poland else CentralEurope }, width, height, with(density) { if (focus.isEmpty()) 0f else 56.dp.toPx() })
        shown = focus
    }

    val currentMarks by rememberUpdatedState(marks)
    val select by rememberUpdatedState(onSelect)
    Canvas(
        modifier
            .clipToBounds()
            .background(MapColors.Sea)
            .onSizeChanged { size = it }
            .onPointerEvent(PointerEventType.Scroll) { event ->
                val change = event.changes.first()
                view = view?.zoomed(1.2.pow(-change.scrollDelta.y.toDouble()), change.position.x, change.position.y)
                change.consume()
            }
            .pointerInput(Unit) {
                detectTransformGestures { centroid, pan, zoom, _ -> view = view?.moved(pan.x, pan.y)?.zoomed(zoom.toDouble(), centroid.x, centroid.y) }
            }
            .pointerInput(spread) {
                detectTapGestures(onDoubleTap = { view = view?.zoomed(2.0, it.x, it.y) }) { tap ->
                    val v = view ?: return@detectTapGestures
                    val nearest = currentMarks.asReversed().minByOrNull { (position(v, it, spread) - tap).getDistanceSquared() }
                    select(nearest?.takeIf { (position(v, it, spread) - tap).getDistance() < 16.dp.toPx() }?.id)
                }
            },
    ) {
        val v = view ?: return@Canvas
        val scale = (v.scale / UNITS).toFloat()
        withTransform({
            translate((v.width / 2 - v.x * v.scale).toFloat(), (v.height / 2 - v.y * v.scale).toFloat())
            scale(scale, scale, Offset.Zero)
        }) {
            land?.let {
                drawPath(it, MapColors.Land)
                drawPath(it, MapColors.Border, style = Stroke(1.dp.toPx() / scale, join = StrokeJoin.Round))
            }
            for ((style, line) in lines) drawPath(
                line,
                style.color,
                style = Stroke(
                    style.width.dp.toPx() / scale,
                    cap = if (style.dashed) StrokeCap.Butt else StrokeCap.Round,
                    join = StrokeJoin.Round,
                    pathEffect = if (style.dashed) PathEffect.dashPathEffect(floatArrayOf(8.dp.toPx() / scale, 5.dp.toPx() / scale)) else null,
                ),
            )
        }
        drawNames(scene.names, v, measurer, NameStyle.copy(fontFamily = font))
        for (mark in marks.filter { it.id != selected } + marks.filter { it.id == selected }) {
            drawSymbol(mark.symbol, mark.count, mark.id == selected, position(v, mark, spread), measurer, font)
        }
    }
}

private fun Density.position(view: Viewport, mark: Mark, spread: Boolean) =
    Offset(view.toScreenX(mark.at.lon), view.toScreenY(mark.at.lat)) + if (spread) mark.symbol.shift * density else Offset.Zero

/** Names in order of importance; one that would touch an earlier name is left out. */
private fun DrawScope.drawNames(names: List<PlaceName>, view: Viewport, measurer: TextMeasurer, style: TextStyle) {
    val taken = mutableListOf<Rect>()
    for (name in names) {
        val x = view.toScreenX(name.at.lon)
        val y = view.toScreenY(name.at.lat)
        if (x < 0 || y < 0 || x > size.width || y > size.height) continue
        val text = measurer.measure(name.text, style)
        val corner = Offset(x - text.size.width / 2, y + 14.dp.toPx())
        val area = Rect(corner, Size(text.size.width.toFloat(), text.size.height.toFloat())).inflate(6.dp.toPx())
        if (taken.any { it.overlaps(area) }) continue
        taken += area
        drawText(text, Color.White, corner, drawStyle = Stroke(3.dp.toPx(), join = StrokeJoin.Round))
        drawText(text, MapColors.Steel, corner)
    }
}

private fun path(lines: List<List<GeoPoint>>, closed: Boolean) = Path().apply {
    fillType = PathFillType.EvenOdd
    for (line in lines) {
        line.forEachIndexed { i, point ->
            val x = (Mercator.x(point.lon) * UNITS).toFloat()
            val y = (Mercator.y(point.lat) * UNITS).toFloat()
            if (i == 0) moveTo(x, y) else lineTo(x, y)
        }
        if (closed) close()
    }
}
