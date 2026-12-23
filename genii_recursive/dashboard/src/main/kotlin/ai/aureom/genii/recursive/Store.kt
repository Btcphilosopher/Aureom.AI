package ai.aureom.genii.recursive

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

/**
 * What the dashboard knows. All of it was read from the engine; nothing is made up in between two replies.
 */
class Store(private val client: Client, private val scope: CoroutineScope) {
    val address get() = client.address

    var status by mutableStateOf<Status?>(null)
        private set
    var runs by mutableStateOf<List<RunSummary>>(emptyList())
        private set
    var examples by mutableStateOf<List<Example>>(emptyList())
        private set
    var benchmarks by mutableStateOf<List<BenchmarkSummary>?>(null)
        private set
    var memories by mutableStateOf<List<Memory>?>(null)
        private set

    /** Why the engine cannot be reached, or null. */
    var offline by mutableStateOf<String?>(null)
        private set

    /** What went wrong with the last thing the user asked for. */
    var problem by mutableStateOf<String?>(null)

    var selected by mutableStateOf<String?>(null)
        private set
    var record by mutableStateOf<RunRecord?>(null)
        private set
    var graph by mutableStateOf<Graph?>(null)
        private set
    val events = mutableStateListOf<Event>()

    /** The node of the graph that is inspected. */
    var focus by mutableStateOf<String?>(null)
    var comparison by mutableStateOf<Comparison?>(null)
        private set

    private var following: Job? = null

    /** Keeps the list of runs and the state of the engine current. */
    fun watch(): Job = scope.launch {
        while (isActive) {
            try {
                status = client.status()
                runs = client.runs()
                if (examples.isEmpty()) examples = client.examples()
                if (offline != null || selected == null) {
                    offline = null
                    if (selected == null) runs.firstOrNull()?.let { select(it.id) }
                }
            } catch (error: CancellationException) {
                throw error
            } catch (error: Exception) {
                offline = error.message ?: error.toString()
            }
            delay(if (runs.any { !it.isOver }) 1_000 else 3_000)
        }
    }

    fun select(id: String) {
        if (id == selected) return
        selected = id
        record = null
        graph = null
        focus = null
        comparison = null
        events.clear()
        following?.cancel()
        following = scope.launch { follow(id) }
    }

    /** Each event of the run leads to a fresh look at its record. Several events close together share one. */
    private suspend fun follow(id: String) = coroutineScope {
        val changed = Channel<Unit>(Channel.CONFLATED)
        changed.trySend(Unit)
        val refresher = launch {
            for (signal in changed) {
                refresh(id)
                delay(250)
            }
        }
        while (isActive) {
            try {
                client.events(id, events.lastOrNull()?.sequence ?: 0).collect {
                    events += it
                    changed.trySend(Unit)
                }
                break
            } catch (error: CancellationException) {
                throw error
            } catch (error: Exception) {
                // Runs from an earlier start of the engine have a record, but no events.
                if (runs.none { it.id == id && it.live }) break
                delay(2_000)
            }
        }
        changed.close()
        refresher.join()
        refresh(id)
    }

    private suspend fun refresh(id: String) {
        try {
            val newRecord = client.record(id)
            val newGraph = client.graph(id)
            record = newRecord
            graph = newGraph
        } catch (error: CancellationException) {
            throw error
        } catch (error: Exception) {
            problem = "The run could not be read: ${error.message}"
        }
    }

    /** Does something for the user and tells them if it fails. */
    private fun attempt(work: suspend () -> Unit) {
        scope.launch {
            problem = null
            try {
                work()
            } catch (error: CancellationException) {
                throw error
            } catch (error: Exception) {
                problem = error.message ?: error.toString()
            }
        }
    }

    fun start(text: String, profile: String, example: Example?) = attempt {
        val run = client.start(text, profile, example)
        runs = listOf(run) + runs
        select(run.id)
    }

    fun cancel(id: String) = attempt { client.cancel(id) }

    fun compare(a: String, b: String) = attempt {
        val id = selected ?: return@attempt
        comparison = client.compare(id, a, b)
    }

    fun searchMemory(query: String) = attempt { memories = client.memory(query) }

    fun loadBenchmarks() = attempt { benchmarks = client.benchmarks() }
}
