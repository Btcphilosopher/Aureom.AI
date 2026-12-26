#% if dashboard
package dashboard

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.channelFlow
import kotlinx.coroutines.flow.flowOn
import kotlinx.coroutines.isActive
import kotlinx.serialization.Serializable
import java.io.IOException
import java.net.http.HttpResponse.BodyHandlers
import java.time.Duration

@Serializable
data class Reading(val timeNs: Long, val hz: Double)

@Serializable
data class Alarm(val kind: String, val severity: Severity, val sinceNs: Long, val peak: Double)

/** State after a batch of readings, as pushed by the engine. */
@Serializable
data class LiveUpdate(
    val sequence: Long,
    val timeNs: Long?,
    val frequency: Double?,
    val rocof: Double?,
    val alarms: List<Alarm> = emptyList(),
    val cleared: List<Alarm> = emptyList(),
    val readings: List<Reading> = emptyList(),
)

/** The last minutes of the live signal, and the alarms seen since the dashboard was started. */
data class LiveState(
    val connected: Boolean = false,
    val latest: LiveUpdate? = null,
    val recent: List<Reading> = emptyList(),
    val cleared: List<Alarm> = emptyList(),
) {
    fun after(update: LiveUpdate): LiveState {
        val all = recent + update.readings.filter { recent.isEmpty() || it.timeNs > recent.last().timeNs }
        val from = (all.lastOrNull()?.timeNs ?: 0) - WINDOW_NS
        return LiveState(true, update, all.dropWhile { it.timeNs < from }, (update.cleared + cleared).take(50))
    }

    companion object {
        const val WINDOW_NS = 120_000_000_000
    }
}

/** Follows the live stream and reconnects when it breaks. */
fun Client.live(retry: Duration = Duration.ofSeconds(3)): Flow<LiveState> = channelFlow {
    var state = LiveState()
    while (isActive) {
        try {
            val response = http.send(request("live/stream").timeout(Duration.ofDays(3650)).build(), BodyHandlers.ofLines())
            if (response.statusCode() != 200) throw IOException("HTTP ${response.statusCode()}")
            response.body().use { lines ->
                for (line in lines) {
                    if (!line.startsWith("data:")) continue
                    state = state.after(json.decodeFromString(line.removePrefix("data:")))
                    send(state)
                }
            }
        } catch (error: IOException) {
            // The state below tells the user; the next round tries again.
        } catch (error: java.io.UncheckedIOException) {
            // A stream that breaks while it is read.
        }
        state = state.copy(connected = false)
        send(state)
        delay(retry.toMillis())
    }
}.flowOn(Dispatchers.IO)
#% endif
