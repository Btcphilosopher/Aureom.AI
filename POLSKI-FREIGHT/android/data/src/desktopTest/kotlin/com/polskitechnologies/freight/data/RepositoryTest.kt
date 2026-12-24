package com.polskitechnologies.freight.data

import com.polskitechnologies.freight.core.Problem
import com.polskitechnologies.freight.domain.Tokens
import io.ktor.client.HttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.MockRequestHandleScope
import io.ktor.client.engine.mock.respond
import io.ktor.client.request.HttpRequestData
import io.ktor.client.request.HttpResponseData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpStatusCode
import io.ktor.http.content.TextContent
import io.ktor.http.encodedPath
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.test.runTest
import kotlinx.io.IOException

private class MemoryStore(var value: String? = null) : SessionStore {
    override fun read() = value

    override fun write(value: String?) {
        this.value = value
    }
}

private class MemoryDao : FreightDao {
    val answers = mutableMapOf<String, SavedAnswer>()
    override fun waiting() = queued
    val queued = MutableStateFlow(emptyList<PendingReport>())

    override suspend fun answer(request: String) = answers[request]

    override suspend fun keep(answer: SavedAnswer) {
        answers[answer.request] = answer
    }

    override suspend fun queue(report: PendingReport) {
        queued.value += report.copy(id = queued.value.size + 1L)
    }

    override suspend fun reports() = queued.value

    override suspend fun sent(id: Long) {
        queued.value = queued.value.filter { it.id != id }
    }

    override suspend fun forgetAnswers() = answers.clear()

    override suspend fun forgetReports() {
        queued.value = emptyList()
    }
}

class RepositoryTest {
    private val requests = mutableListOf<String>()
    private val store = MemoryStore()
    private val dao = MemoryDao()

    private fun repository(answer: MockRequestHandleScope.(HttpRequestData) -> HttpResponseData): Repository {
        val api = Api(store, "https://freight.test", HttpClient(MockEngine { request ->
            requests += "${request.method.value} ${request.url.encodedPath.removePrefix("/api/v1")} ${(request.body as? TextContent)?.text.orEmpty()}".trim()
            answer(request)
        }))
        if (api.session.value.tokens == null) api.signIn(Tokens("old", "refresh-1"))
        return Repository(api, dao)
    }

    private val HttpRequestData.token get() = headers[HttpHeaders.Authorization]?.removePrefix("Bearer ")

    private fun MockRequestHandleScope.renewing(request: HttpRequestData): HttpResponseData = when {
        request.url.encodedPath.endsWith("/auth/refresh") -> respond("""{"access_token":"new","refresh_token":"refresh-2"}""")
        request.token == "new" -> respond("[]")
        else -> respond("""{"code":"session_expired","message":"Sesja wygasła."}""", HttpStatusCode.Unauthorized)
    }

    @Test
    fun parallelRequestsRenewTheSessionOnce() = runTest {
        val repository = repository { renewing(it) }
        List(5) { async { repository.api.get<List<String>>("/cargo") } }.awaitAll()
        assertEquals(1, requests.count { "/auth/refresh" in it })
        // The rotated token survives a restart of the application.
        assertEquals(Tokens("new", "refresh-2"), Api(store, "https://other.test").session.value.tokens)
        assertEquals("https://freight.test", Api(store, "https://other.test").session.value.server)
    }

    @Test
    fun aRefusedRenewalSignsOut() = runTest {
        val repository = repository { respond("""{"code":"session_expired","message":"Sesja wygasła."}""", HttpStatusCode.Unauthorized) }
        assertEquals("session_expired", assertFailsWith<Problem> { repository.api.get<List<String>>("/cargo") }.code)
        assertNull(repository.api.session.value.tokens)
    }

    @Test
    fun problemsCarryTheServersWords() = runTest {
        val repository = repository {
            respond("""{"code":"validation_error","message":"Sprawdź wprowadzone dane.","detail":[{"field":"weight_kg","problem":"too small"}]}""", HttpStatusCode.UnprocessableEntity)
        }
        val problem = assertFailsWith<Problem> { repository.api.post<Unit>("/cargo", fields("weight_kg" to 0)) }
        assertEquals("Sprawdź wprowadzone dane.", problem.message)
        assertEquals(mapOf("weight_kg" to "too small"), problem.fields)
    }

    @Test
    fun listsOpenWithoutAConnection() = runTest {
        var online = true
        val repository = repository { if (online) respond("""["a","b"]""") else throw IOException("no network") }
        assertNull(repository.saved<List<String>>("/cargo", "mine" to true).savedAt)
        online = false
        val kept = repository.saved<List<String>>("/cargo", "mine" to true)
        assertEquals(listOf("a", "b"), kept.value)
        assertNotNull(kept.savedAt)
        assertEquals(true, assertFailsWith<Problem> { repository.saved<List<String>>("/cargo", "mine" to false) }.offline)
    }

    @Test
    fun offlineReportsAreSentLaterInOrder() = runTest {
        var online = false
        val repository = repository {
            if (!online) throw IOException("no network")
            respond("""{"code":"invalid_transition","message":"…"}""", HttpStatusCode.Conflict)
        }
        assertNull(repository.report("s1", "collected"))
        assertNull(repository.report("s1", "in_transit"))
        assertEquals(0, repository.flush())
        assertEquals(2, dao.reports().size)
        online = true
        requests.clear()
        repository.flush()
        assertEquals(listOf("collected", "in_transit"), requests.map { Regex(""""status":"(\w+)"""").find(it)!!.groupValues[1] })
        assertEquals(true, requests.all { "offline 20" in it })
        assertEquals(emptyList(), dao.reports()) // refused by the server: the shipment had moved on
    }

    @Test
    fun signingOutClearsTheDevice() = runTest {
        val repository = repository { if ("logout" in it.url.encodedPath) throw IOException("no network") else respond("""["a"]""") }
        repository.saved<List<String>>("/cargo")
        repository.signOut()
        assertEquals(0, dao.answers.size)
        assertNull(repository.api.session.value.tokens)
    }
}
