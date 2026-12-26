package dashboard

import java.nio.file.Path
import kotlin.io.path.readText
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

val contract: Path = Path.of("../contract")

fun example(name: String) = contract.resolve("$name.json").readText()

/** The examples are written by the Python engine, so these fail when the two sides drift apart. */
class ContractTest {
    @Test
    fun `status is understood`() {
        val status = json.decodeFromString<Status>(example("status"))
        assertEquals(@{nominal}, status.thresholds.nominal)
        assertTrue(status.readings > 0 && status.firstNs!! < status.lastNs!!)
    }

    @Test
    fun `series columns line up`() {
        val series = json.decodeFromString<Series>(example("series"))
        assertEquals(120, series.timeNs.size)
        assertEquals(setOf(series.timeNs.size), setOf(series.low.size, series.high.size, series.mean.size))
        assertEquals(series.timeNs.sorted(), series.timeNs)
        for ((low, mean, high) in series.low.indices.map { Triple(series.low[it], series.mean[it], series.high[it]) }) {
            if (mean != null) assertTrue(low!! <= mean && mean <= high!!)
        }
    }

    @Test
    fun `summary is understood`() {
        val summary = json.decodeFromString<Summary>(example("summary"))
        assertTrue(summary.minimum <= summary.mean && summary.mean <= summary.maximum)
    }

    @Test
    fun `events have readable titles`() {
        val events = json.decodeFromString<List<Event>>(example("events"))
        assertTrue(events.isNotEmpty())
        assertTrue(events.none { '_' in it.title || it.endNs < it.startNs })
    }
#% if fft

    @Test
    fun `spectrum columns line up`() {
        val spectrum = json.decodeFromString<Spectrum>(example("spectrum"))
        assertEquals(spectrum.frequency.size, spectrum.density.size)
        assertTrue(spectrum.peaks.all { it.amplitude > 0 })
    }
#% endif
}
