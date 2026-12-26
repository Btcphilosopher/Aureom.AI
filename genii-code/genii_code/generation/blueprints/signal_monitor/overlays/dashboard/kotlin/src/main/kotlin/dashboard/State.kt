package dashboard

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.launch
import java.io.IOException
import java.nio.file.Path

/** Everything one period of the history shows. */
data class Data(
    val series: Series,
    val summary: Summary,
    val events: List<Event>,
#% if fft
    val spectrum: Spectrum,
#% endif
#% if reporting
    val report: String,
#% endif
)

/** What the screens draw. They hold no state of their own beyond the pointer position. */
data class View(
    val address: String,
    val status: Status? = null,
    val data: Data? = null,
    val period: Period? = null,
    val loading: Boolean = false,
    val message: String? = null,
)

/** Loads data from the engine and publishes it as a [View]. */
class Dashboard(private val client: Client, private val scope: CoroutineScope) {
    var view by mutableStateOf(View(client.base))
        private set
    private var job: Job? = null

    fun show(period: Period?) = load(period, null)

    fun refresh() = load(view.period, null)

    fun import(file: Path) = scope.launch {
        attempt {
            val stored = client.import(file).stored
            load(null, "${stored.grouped()} readings imported from ${file.fileName}")
        }
    }

    /** A new request replaces one that is still running, so an old answer never overwrites a newer one. */
    private fun load(period: Period?, message: String?) {
        job?.cancel()
        view = view.copy(period = period, loading = true, message = message)
        job = scope.launch {
            attempt {
                val status = client.status()
                val data = if (status.readings == 0L) null else fetch(period)
                view = view.copy(status = status, data = data)
            }
            view = view.copy(loading = false)
        }
    }

    private suspend fun fetch(period: Period?): Data = coroutineScope {
        val series = async { client.series(period) }
        val summary = async { client.summary(period) }
        val events = async { client.events(period) }
#% if fft
        val spectrum = async { client.spectrum(period) }
#% endif
#% if reporting
        val report = async { client.report(period, "markdown") }
#% endif
        Data(
            series.await(),
            summary.await(),
            events.await(),
#% if fft
            spectrum.await(),
#% endif
#% if reporting
            report.await(),
#% endif
        )
    }

    private suspend fun attempt(block: suspend () -> Unit) {
        try {
            block()
        } catch (error: CancellationException) {
            throw error
        } catch (error: IOException) {
            view = view.copy(loading = false, message = error.message ?: "The engine could not be reached.")
        }
    }
}
