package dashboard

import com.sun.net.httpserver.HttpServer
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.nio.file.Files
import java.util.concurrent.CopyOnWriteArrayList
import kotlin.test.AfterTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The dashboard against a real HTTP server that answers with the contract examples. */
class DashboardTest {
    private val requests = CopyOnWriteArrayList<String>()
    private val server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0).apply {
        createContext("/api/v1/") { exchange ->
            val name = exchange.requestURI.path.substringAfterLast('/')
            val body = exchange.requestBody.readBytes()
            requests += "${exchange.requestMethod} ${exchange.requestURI}"
            val (status, answer) = when (name) {
                "import" -> if (body.isEmpty()) 422 to """{"detail": "The file is empty."}""" else 200 to """{"stored": 3, "report": {}}"""
                "report" -> 200 to "# Report"
                else -> 200 to example(name)
            }
            exchange.sendResponseHeaders(status, answer.toByteArray().size.toLong())
            exchange.responseBody.use { it.write(answer.toByteArray()) }
        }
        start()
    }
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private val dashboard = Dashboard(Client("http://127.0.0.1:${server.address.port}/"), scope)

    @AfterTest
    fun stop() = server.stop(0)

    private fun settled() = runBlocking {
        withTimeout(10_000) { do delay(20) while (dashboard.view.loading) }
        dashboard.view
    }

    @Test
    fun `loads the whole history first`() {
        dashboard.refresh()
        val view = settled()
        assertNull(view.message)
        assertEquals(120, assertNotNull(view.data).series.timeNs.size)
        assertTrue(requests.none { "start_ns" in it })
    }

    @Test
    fun `asks the engine for the selected period`() {
        dashboard.show(Period(10, 20))
        assertEquals(Period(10, 20), settled().period)
        assertTrue(requests.any { it == "GET /api/v1/summary?start_ns=10&end_ns=20" }, requests.toString())
    }

    @Test
    fun `passes on what the engine says is wrong with a file`() = runBlocking {
        dashboard.import(Files.createTempFile("readings", ".csv")).join()
        assertEquals("The file is empty.", dashboard.view.message)
    }

    @Test
    fun `says how to start an engine that is not running`() {
        val unused = ServerSocket(0).use { it.localPort }
        val offline = Dashboard(Client("http://127.0.0.1:$unused"), scope)
        offline.refresh()
        runBlocking { withTimeout(10_000) { do delay(20) while (offline.view.loading) } }
        assertTrue("gridfreq serve" in offline.view.message.orEmpty())
    }
}
