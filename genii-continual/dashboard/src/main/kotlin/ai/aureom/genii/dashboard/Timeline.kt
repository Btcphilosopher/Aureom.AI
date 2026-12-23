package ai.aureom.genii.dashboard

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.pointer.PointerEventType
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.drawText
import androidx.compose.ui.text.rememberTextMeasurer
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.serialization.json.JsonElement
import java.time.Duration
import java.time.Instant

/** One stage of a cycle on the 24 h axis. All times are on the cycle's clock (accelerated when the run is). */
data class StageSpan(
    val stage: String,
    val status: String,
    val plannedStart: Instant?,
    val plannedEnd: Instant?,
    val actualStart: Instant?,
    val actualEnd: Instant?,
    val computeSeconds: Double,
    val workDone: Long,
    val workTotal: Long,
    val error: String?,
)

object TimelineGeometry {
    const val LABEL_WIDTH = 150f
    const val AXIS_HEIGHT = 18f
    const val ROW_HEIGHT = 20f

    /** Position of t within [start, end] as a fraction (clamped to [0, 1]). */
    fun fraction(t: Instant?, start: Instant?, end: Instant?): Float? {
        if (t == null || start == null || end == null) return null
        val total = Duration.between(start, end).toMillis().toDouble()
        if (total <= 0) return null
        return (Duration.between(start, t).toMillis() / total).coerceIn(0.0, 1.0).toFloat()
    }

    fun rowAt(y: Float, rows: Int): Int? {
        val r = ((y - AXIS_HEIGHT) / ROW_HEIGHT).toInt()
        return if (y >= AXIS_HEIGHT && r in 0 until rows) r else null
    }

    fun spans(cycle: JsonElement?): List<StageSpan> = cycle["timeline"].items.map { r ->
        StageSpan(
            stage = r["stage"].str ?: "?", status = r["status"].str ?: "pending",
            plannedStart = Fmt.instant(r["planned_start"].str), plannedEnd = Fmt.instant(r["planned_end"].str),
            actualStart = Fmt.instant(r["cycle_time_start"].str), actualEnd = Fmt.instant(r["cycle_time_end"].str),
            computeSeconds = r["compute_seconds"].dbl ?: 0.0, workDone = r["work_done"].lng ?: 0,
            workTotal = r["work_total"].lng ?: 0, error = r["error"].str,
        )
    }
}

/**
 * The interactive 24-hour timeline: one row per stage; the outline is the planned window (re-planned dynamically by
 * the scheduler), the filled bar is when the stage actually ran, the amber line is the cycle clock now. Hover shows the
 * stage's numbers; clicking selects it.
 */
@Composable
fun Timeline24h(cycle: JsonElement?, selected: String?, onSelect: (String?) -> Unit) {
    val spans = TimelineGeometry.spans(cycle)
    val start = Fmt.instant(cycle["cycle_start"].str)
    val end = Fmt.instant(cycle["cycle_end"].str)
    val now = Fmt.instant(cycle["virtual_now"].str)
    val measurer = rememberTextMeasurer()
    var hover by remember { mutableStateOf<Pair<Int, Offset>?>(null) }
    val rows = spans.size.coerceAtLeast(STAGES.size)
    val h = (TimelineGeometry.AXIS_HEIGHT + rows * TimelineGeometry.ROW_HEIGHT + 8).dp
    Column {
        Canvas(
            Modifier.fillMaxWidth().height(h)
                .pointerInput(spans) {
                    awaitPointerEventScope {
                        while (true) {
                            val e = awaitPointerEvent()
                            val p = e.changes.first().position
                            hover = when (e.type) {
                                PointerEventType.Exit -> null
                                else -> TimelineGeometry.rowAt(p.y / density, spans.size)?.let { it to p }
                            }
                        }
                    }
                }
                .pointerInput(spans) {
                    detectTapGestures { p ->
                        val r = TimelineGeometry.rowAt(p.y / density, spans.size)
                        onSelect(r?.let { spans[it].stage }?.takeIf { it != selected })
                    }
                },
        ) {
            val d = density
            val left = TimelineGeometry.LABEL_WIDTH * d
            val width = size.width - left - 8 * d
            val axisH = TimelineGeometry.AXIS_HEIGHT * d
            val rowH = TimelineGeometry.ROW_HEIGHT * d
            val small = TextStyle(fontFamily = Mono, fontSize = 9.sp, color = Palette.dim)
            // axis: hours from the cycle start
            for (hour in 0..24 step 3) {
                val x = left + width * hour / 24f
                drawLine(Palette.graphiteLine, Offset(x, axisH - 4 * d), Offset(x, size.height), 1f)
                val label = measurer.measure("+%02dh".format(hour), small)
                drawText(label, topLeft = Offset((x - label.size.width / 2f).coerceAtMost(size.width - label.size.width), 0f))
            }
            spans.forEachIndexed { i, s ->
                val y = axisH + i * rowH
                if (s.stage == selected) drawRect(Palette.graphite, Offset(0f, y), Size(size.width, rowH))
                drawText(measurer, Fmt.stageTitle(s.stage), Offset(4 * d, y + 4 * d),
                    TextStyle(fontFamily = Mono, fontSize = 10.sp, color = if (s.stage == selected) Palette.white else Palette.dim))
                val ps = TimelineGeometry.fraction(s.plannedStart, start, end)
                val pe = TimelineGeometry.fraction(s.plannedEnd, start, end)
                if (ps != null && pe != null) {
                    drawRect(Palette.blueDeep, Offset(left + width * ps, y + 3 * d), Size((width * (pe - ps)).coerceAtLeast(1f), rowH - 6 * d),
                        style = Stroke(1.2f, pathEffect = PathEffect.dashPathEffect(floatArrayOf(5f, 4f))))
                }
                val asx = TimelineGeometry.fraction(s.actualStart, start, end)
                val aex = TimelineGeometry.fraction(s.actualEnd ?: if (s.status == "running") now else null, start, end)
                if (asx != null && aex != null) {
                    val color = when (s.status) {
                        "running" -> Palette.amber
                        "failed" -> Palette.alert
                        "paused" -> Palette.amberDim
                        else -> Palette.blue
                    }
                    drawRect(color, Offset(left + width * asx, y + 6 * d), Size((width * (aex - asx)).coerceAtLeast(2f), rowH - 12 * d))
                }
            }
            TimelineGeometry.fraction(now, start, end)?.let { f ->
                if (cycle["status"].str in setOf("running", "paused")) {
                    val x = left + width * f
                    drawLine(Palette.amber, Offset(x, axisH - 2 * d), Offset(x, size.height), 1.5f)
                }
            }
            hover?.let { (row, p) ->
                val s = spans.getOrNull(row) ?: return@let
                val lines = listOf(
                    "${Fmt.stageTitle(s.stage)}  ${s.status.uppercase()}",
                    "planned ${Fmt.cycleOffset(s.plannedStart, start)} → ${Fmt.cycleOffset(s.plannedEnd, start)}",
                    "actual  ${Fmt.cycleOffset(s.actualStart, start)} → ${Fmt.cycleOffset(s.actualEnd, start)}",
                    "compute ${Fmt.duration(s.computeSeconds)}   work ${s.workDone}/${s.workTotal}",
                ) + listOfNotNull(s.error?.let { "error: ${it.take(60)}" })
                val text = lines.joinToString("\n")
                val layout = measurer.measure(text, TextStyle(fontFamily = Mono, fontSize = 10.sp, color = Palette.white))
                val bw = layout.size.width + 12 * d
                val bh = layout.size.height + 10 * d
                val bx = (p.x + 12 * d).coerceAtMost(size.width - bw)
                val by = (p.y + 8 * d).coerceAtMost(size.height - bh).coerceAtLeast(0f)
                drawRect(Palette.navyDeep, Offset(bx, by), Size(bw, bh))
                drawRect(Palette.graphiteLine, Offset(bx, by), Size(bw, bh), style = Stroke(1f))
                drawText(layout, topLeft = Offset(bx + 6 * d, by + 5 * d))
            }
        }
        Legend(listOf("planned window" to Palette.blueDeep, "ran" to Palette.blue, "running" to Palette.amber, "failed" to Palette.alert))
    }
}
