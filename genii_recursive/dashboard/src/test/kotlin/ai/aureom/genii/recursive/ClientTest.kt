package ai.aureom.genii.recursive

import com.sun.net.httpserver.HttpExchange
import com.sun.net.httpserver.HttpServer
import java.net.InetSocketAddress
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.Executors
import kotlin.test.AfterTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertNull
import kotlin.test.assertTrue
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.toList
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive

/** What the API sent for a run with scripted models. `tests/test_api.py` keeps it in step with the engine. */
object Replies {
    private val all = json.parseToJsonElement(Replies::class.java.getResource("/replies.json")!!.readText()).jsonObject

    fun text(name: String): String = if (name == "events") all.getValue(name).jsonPrimitive.content else all.getValue(name).toString()

    val record: RunRecord = json.decodeFromString(text("record"))
    val graph: Graph = json.decodeFromString(text("graph"))
}

/** An engine that only knows the stored run. */
class StoredEngine : AutoCloseable {
    val asked = CopyOnWriteArrayList<Pair<String, String>>()
    @Volatile var breakEventsOnce = false
    private val server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0)
    private val workers = Executors.newCachedThreadPool()
    val address = "http://127.0.0.1:${server.address.port}"

    init {
        server.executor = workers
        server.createContext("/") { exchange -> exchange.use { answer(it) } }
        server.start()
    }

    private fun answer(exchange: HttpExchange) {
        val path = exchange.requestURI.path
        val body = exchange.requestBody.bufferedReader().readText()
        asked += "${exchange.requestMethod} ${exchange.requestURI}" to body
        val run = "/v1/runs/${Replies.record.id}"
        val reply = when {
            path == "/v1/status" -> Replies.text("status")
            path == "/v1/runs" && exchange.requestMethod == "POST" ->
                json.parseToJsonElement(Replies.text("runs")).let { (it as kotlinx.serialization.json.JsonArray)[0].toString() }
            path == "/v1/runs" -> Replies.text("runs")
            path == run -> Replies.text("record")
            path == "$run/graph" -> Replies.text("graph")
            path == "$run/compare" -> Replies.text("comparison")
            path == "/v1/memory" -> Replies.text("memory")
            path == "/v1/benchmarks" -> Replies.text("benchmarks")
            path == "/v1/examples" -> "[]"
            path == "$run/events" -> return events(exchange)
            else -> null
        }
        val bytes = (reply ?: """{"detail": "There is no such run"}""").toByteArray()
        exchange.responseHeaders["Content-Type"] = "application/json"
        exchange.sendResponseHeaders(if (reply == null) 404 else 200, bytes.size.toLong())
        exchange.responseBody.write(bytes)
    }

    private fun events(exchange: HttpExchange) {
        val after = Regex("after=(\\d+)").find(exchange.requestURI.query ?: "")?.groupValues?.get(1)?.toInt() ?: 0
        val blocks = Replies.text("events").split("\n\n").filter { it.isNotBlank() }
            .filter { block -> (Regex("id: (\\d+)").find(block)?.groupValues?.get(1)?.toInt() ?: Int.MAX_VALUE) > after }
        exchange.responseHeaders["Content-Type"] = "text/event-stream"
        exchange.sendResponseHeaders(200, 0)
        // A connection that breaks after three events, once.
        val sent = if (breakEventsOnce) blocks.take(3) else blocks
        breakEventsOnce = false
        for (block in sent) exchange.responseBody.write("$block\n\n".toByteArray())
    }

    override fun close() {
        server.stop(0)
        workers.shutdownNow()
    }
}

class ClientTest {
    private val engine = StoredEngine()
    private val client = Client(engine.address)
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)

    @AfterTest
    fun close() {
        scope.cancel()
        engine.close()
    }

    @Test
    fun `a record is read with all its parts`() = runBlocking {
        val record = client.record(Replies.record.id)
        assertEquals("100", record.synthesis?.answer)
        assertEquals(listOf("120", "100"), record.root.cycles.map { it.answer })
        val second = record.root.iterations[1]
        assertTrue(second.critique!!.issues.any { it.grounded })
        assertEquals(record.root.bestId, second.candidateId)
        assertTrue(client.status().models.isNotEmpty())
        assertEquals("verified", client.memory("theatre tickets")[0].kind)
        assertEquals(false, client.compare(record.id, "a", "b").sameAnswer)
    }

    @Test
    fun `an unknown run is reported in the words of the engine`() = runBlocking {
        val error = assertFailsWith<ApiError> { client.record("run_none") }
        assertEquals("There is no such run", error.message)
    }

    @Test
    fun `events come in order and end with the run`() = runBlocking {
        val events = withTimeout(5_000) { client.events(Replies.record.id, 0).toList() }
        assertEquals((1..events.size).toList(), events.map { it.sequence })
        assertEquals("run_finished", events.last().kind)
        assertEquals(2, client.events(Replies.record.id, events.size - 2).toList().size)
    }

    @Test
    fun `an edited example is sent as a new problem`() = runBlocking {
        val example = Example("tickets", "Tickets", "How many?", "mathematics", "number", unit = "km")
        client.start("How many?", "full", example)
        client.start("How many more?", "full", example)
        val (same, edited) = engine.asked.map { json.parseToJsonElement(it.second) as JsonObject }
        assertEquals("km", same.text("unit"))
        assertEquals("mathematics", same.text("domain"))
        assertNull(edited["domain"])
    }

    @Test
    fun `the store follows a run and resumes after a lost connection`() = runBlocking {
        engine.breakEventsOnce = true
        val store = Store(client, scope)
        val watching = store.watch()
        withTimeout(15_000) { while (store.events.lastOrNull()?.kind != "run_finished" || store.graph == null) delay(50) }
        assertEquals((1..store.events.size).toList(), store.events.map { it.sequence })
        val followed = engine.asked.map { it.first }.filter { "/events" in it }.map { it.substringAfter("after=") }
        assertEquals(listOf("0", "3"), followed)
        assertEquals(Replies.record.id, store.record?.id)
        watching.cancel()
    }
}
