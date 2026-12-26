package dashboard

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

class ScaleTest {
    private val limits = Thresholds(nominal = 50.0, operational = 0.2, statutory = 0.5, rocofWarning = 0.125, rocofCritical = 1.0)

    @Test
    fun `scale maps both ways, also when pixels run downwards`() {
        val y = Scale(49.0, 51.0, start = 200f, end = 0f)
        assertEquals(100f, y(50.0))
        assertEquals(50.5, y.invert(50f), 1e-6)
    }

    @Test
    fun `ticks are round and inside the range`() {
        assertEquals(listOf(49.8, 49.9, 50.0, 50.1, 50.2), ticks(49.77, 50.23, 5).map { Math.round(it * 1e6) / 1e6 })
        assertEquals(emptyList(), ticks(1.0, 1.0, 5))
    }

    @Test
    fun `time ticks fall on whole units`() {
        val start = 1_736_942_437_000_000_000 // 12:00:37
        val marks = timeTicks(start, start + 1_800_000_000_000, 6)
        assertEquals(listOf("12:05", "12:10", "12:15", "12:20", "12:25", "12:30"), marks.map { tickLabel(it, marks[1] - marks[0]) })
    }

    @Test
    fun `a limit is shown only when the data comes near it`() {
        val (_, calm) = frequencyRange(sequenceOf(49.98, 50.02), limits)
        val (_, excursion) = frequencyRange(sequenceOf(49.85, 50.02), limits)
        assertTrue(calm < 50.2)
        assertTrue(excursion > 50.2 && excursion < 50.5)
    }

    @Test
    fun `gaps split a line into runs`() {
        assertEquals(listOf(0..1, 3..3), runs(listOf(1.0, 2.0, null, 4.0)))
        assertEquals(emptyList(), runs(listOf(null, null)))
    }

    @Test
    fun `durations read naturally`() {
        assertEquals(listOf("2.1 s", "42 s", "1 min 30 s", "2 h 5 min", "3 d 0 h"), listOf(2.1, 42.0, 90.0, 7500.0, 259_200.0).map(::duration))
    }

    @Test
    fun `selecting an event shows its surroundings`() {
        val event = Event("rocof", Severity.WARNING, 1_000_000_000_000, 1_002_000_000_000, 2.0, "")
        assertEquals(122.0, periodAround(event).seconds)
    }
}
