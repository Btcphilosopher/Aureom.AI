package ai.aureom.genii.dashboard

import kotlinx.serialization.json.Json
import java.time.Instant
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

class FormatTest {
    @Test
    fun missingValuesAreNeverInvented() {
        assertEquals(Fmt.NONE, Fmt.bytes(null))
        assertEquals(Fmt.NONE, Fmt.count(null))
        assertEquals(Fmt.NONE, Fmt.ratio(null))
        assertEquals(Fmt.NONE, Fmt.pct(null))
        assertEquals(Fmt.NONE, Fmt.duration(null))
    }

    @Test
    fun formats() {
        assertEquals("512 B", Fmt.bytes(512))
        assertEquals("1.5 KiB", Fmt.bytes(1536))
        assertEquals("4,017", Fmt.count(4017))
        assertEquals("2.50 M", Fmt.count(2_500_000))
        assertEquals("6.49×", Fmt.ratio(6.4912))
        assertEquals("57.6 %", Fmt.pct(0.5755))
        assertEquals("0", Fmt.num(0.0))
        assertEquals("+0.0764", Fmt.signed(0.07642))
        assertEquals("1 min 08 s", Fmt.duration(68.7))
        assertEquals("+06:30", Fmt.cycleOffset(Instant.parse("2026-12-24T06:30:00Z"), Instant.parse("2026-12-24T00:00:00Z")))
    }
}

class JsonTest {
    private val doc = Json.parseToJsonElement(
        """{"a": {"b": [1, null, 2.5]}, "n": null, "s": "x", "m": {"objective.J": [{"number": 2, "value": 2.3}, {"number": 1, "value": 2.1}]}}""",
    )

    @Test
    fun nullSafeAccess() {
        assertEquals(1L, doc["a"]["b"][0].lng)
        assertNull(doc["a"]["b"][1])
        assertEquals(2.5, doc["a"]["b"][2].dbl)
        assertNull(doc["n"].str)
        assertNull(doc["missing"]["deeper"][3].dbl)
        assertEquals("x", doc["s"].str)
    }

    @Test
    fun seriesAreOrderedByCycle() {
        assertEquals(listOf(1 to 2.1, 2 to 2.3), doc["m"].series("objective.J"))
        assertTrue(doc["m"].series("absent").isEmpty())
    }
}

class TimelineTest {
    private val start = Instant.parse("2026-12-24T00:00:00Z")
    private val end = Instant.parse("2026-12-25T00:00:00Z")

    @Test
    fun fractionOnTheCycleAxis() {
        assertEquals(0.125f, TimelineGeometry.fraction(Instant.parse("2026-12-24T03:00:00Z"), start, end))
        assertEquals(1f, TimelineGeometry.fraction(Instant.parse("2026-12-26T00:00:00Z"), start, end))
        assertNull(TimelineGeometry.fraction(null, start, end))
    }

    @Test
    fun rowsAndSpans() {
        assertNull(TimelineGeometry.rowAt(5f, 8))
        assertEquals(0, TimelineGeometry.rowAt(TimelineGeometry.AXIS_HEIGHT + 1, 8))
        assertNull(TimelineGeometry.rowAt(TimelineGeometry.AXIS_HEIGHT + 9 * TimelineGeometry.ROW_HEIGHT, 8))
        val cycle = Json.parseToJsonElement(
            """{"timeline": [{"stage": "training", "status": "completed", "planned_start": "2026-12-24T09:00:00+00:00",
               "planned_end": "2026-12-24T13:00:00+00:00", "cycle_time_start": "2026-12-24T09:05:00+00:00",
               "cycle_time_end": "2026-12-24T12:00:00+00:00", "compute_seconds": 41.5, "work_done": 6, "work_total": 7, "error": null}]}""",
        )
        val s = TimelineGeometry.spans(cycle).single()
        assertEquals("training", s.stage)
        assertEquals(Instant.parse("2026-12-24T12:00:00Z"), s.actualEnd)
        assertEquals(6, s.workDone)
        assertNull(s.error)
    }
}

class LayoutTest {
    @Test
    fun deterministicAndInsideTheUnitSquare() {
        val nodes = (0 until 40).map { GNode("n$it", "n$it", "c", "corroborated", 1) }
        val edges = (1 until 40).map { GEdge("n${it / 2}", "n$it", "r", "corroborated", 1.0) }
        val a = ForceLayout.layout(nodes, edges)
        val b = ForceLayout.layout(nodes, edges)
        assertEquals(a, b)
        assertTrue(a.values.all { (x, y) -> x in 0f..1f && y in 0f..1f })
        // linked nodes end up closer on average than unlinked ones
        fun dist(p: String, q: String) = a.getValue(p).let { (x1, y1) -> a.getValue(q).let { (x2, y2) -> (x1 - x2) * (x1 - x2) + (y1 - y2) * (y1 - y2) } }
        val linked = edges.map { dist(it.src, it.dst) }.average()
        val random = (1 until 40).map { dist("n0", "n${40 - it}") }.average()
        assertTrue(linked < random, "linked $linked vs other $random")
    }
}
