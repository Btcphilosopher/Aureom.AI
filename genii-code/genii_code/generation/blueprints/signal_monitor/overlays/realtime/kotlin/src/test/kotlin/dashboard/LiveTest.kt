#% if dashboard
package dashboard

import com.sun.net.httpserver.HttpServer
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import java.net.InetSocketAddress
import java.time.Duration
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

class LiveTest {
    private val update = json.decodeFromString<LiveUpdate>(example("live_update"))

    @Test
    fun `an update of the engine is understood`() {
        assertEquals(80, update.readings.size)
        assertEquals("limit_excursion", update.alarms.single().kind)
    }

    @Test
    fun `only the last two minutes are kept, and nothing twice`() {
        val state = LiveState().after(update).after(update)
        assertEquals(80, state.recent.size)
        val later = Reading(update.readings.last().timeNs + LiveState.WINDOW_NS, 50.0)
        assertEquals(2, state.after(update.copy(readings = listOf(later))).recent.size)
    }

    @Test
    fun `a pause is drawn as a gap`() {
        val series = seriesOf(listOf(Reading(0, 50.0), Reading(100_000_000, 50.0), Reading(5_000_000_000, 50.1)))
        assertEquals(listOf(50.0, 50.0, null, 50.1), series.mean)
    }

    /** The first connection is cut after one update; the second one delivers the next. */
    @Test
    fun `reconnects after the stream breaks`() {
        var connections = 0
        val server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0).apply {
            createContext("/api/v1/live/stream") { exchange ->
                connections++
                exchange.sendResponseHeaders(200, 0)
                val line = """{"sequence": $connections, "time_ns": $connections, "frequency": 50.0, "rocof": null}"""
                exchange.responseBody.use { it.write("data: $line\n\n".toByteArray()) }
            }
            start()
        }
        try {
            val state = runBlocking {
                withTimeout(10_000) { Client("http://127.0.0.1:${server.address.port}").live(Duration.ofMillis(20)).first { it.latest?.sequence == 2L } }
            }
            assertTrue(state.connected)
        } finally {
            server.stop(0)
        }
    }
}
#% endif
