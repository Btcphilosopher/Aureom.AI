package ai.aureom.genii.recursive

import java.io.IOException
import java.net.URI
import java.net.URLEncoder
import java.net.http.HttpClient
import java.net.http.HttpRequest
import java.net.http.HttpResponse
import java.time.Duration
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.flow.flowOn
import kotlinx.coroutines.future.await
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray

class ApiError(message: String) : IOException(message)

val json = Json { ignoreUnknownKeys = true }

/** Speaks to the engine. Everything the dashboard shows comes through here. */
class Client(address: String, private val token: String? = null) {
    val address = address.trimEnd('/')
    private val http = HttpClient.newBuilder()
        .version(HttpClient.Version.HTTP_1_1)
        .connectTimeout(Duration.ofSeconds(5))
        .build()

    private fun request(path: String): HttpRequest.Builder {
        val builder = HttpRequest.newBuilder(URI.create(address + path))
        if (!token.isNullOrBlank()) builder.header("Authorization", "Bearer $token")
        return builder
    }

    private suspend fun send(request: HttpRequest): String {
        val response = http.sendAsync(request, HttpResponse.BodyHandlers.ofString()).await()
        if (response.statusCode() / 100 == 2) return response.body()
        val detail = runCatching { json.parseToJsonElement(response.body()).jsonObject["detail"] }.getOrNull()
        throw ApiError((detail as? JsonPrimitive)?.content ?: detail?.toString() ?: "The engine answered ${response.statusCode()}")
    }

    private suspend inline fun <reified T> get(path: String): T =
        json.decodeFromString(send(request(path).timeout(Duration.ofSeconds(60)).GET().build()))

    private suspend fun post(path: String, body: String): String = send(
        request(path).timeout(Duration.ofSeconds(60)).header("Content-Type", "application/json")
            .POST(HttpRequest.BodyPublishers.ofString(body)).build(),
    )

    suspend fun status(): Status = get("/v1/status")

    suspend fun runs(): List<RunSummary> = get("/v1/runs?limit=100")

    suspend fun record(id: String): RunRecord = get("/v1/runs/$id")

    suspend fun graph(id: String): Graph = get("/v1/runs/$id/graph")

    suspend fun compare(id: String, a: String, b: String): Comparison = get("/v1/runs/$id/compare?a=$a&b=$b")

    suspend fun memory(query: String): List<Memory> = get("/v1/memory?q=${URLEncoder.encode(query, Charsets.UTF_8)}&limit=20")

    suspend fun examples(): List<Example> = get("/v1/examples")

    suspend fun benchmarks(): List<BenchmarkSummary> = get("/v1/benchmarks")

    suspend fun cancel(id: String) {
        post("/v1/runs/$id/cancel", "{}")
    }

    suspend fun start(text: String, profile: String, example: Example?): RunSummary {
        val body = buildJsonObject {
            put("text", text)
            put("profile", profile)
            // An example that was edited is a new problem. Only its text is sent then.
            if (example != null && example.text == text) {
                put("domain", example.domain)
                example.answerKind?.let { put("answer_kind", it) }
                example.unit?.let { put("unit", it) }
                example.dataset?.let { put("dataset", it) }
                example.choices?.let { all -> putJsonArray("choices") { all.forEach { add(JsonPrimitive(it)) } } }
            }
        }
        return json.decodeFromString(post("/v1/runs", body.toString()))
    }

    /** The events of a run after a given one, as they happen. Ends when the run is over. */
    fun events(id: String, after: Int): Flow<Event> = flow {
        val request = request("/v1/runs/$id/events?after=$after").header("Accept", "text/event-stream").GET().build()
        val response = http.sendAsync(request, HttpResponse.BodyHandlers.ofInputStream()).await()
        response.body().bufferedReader().use { reader ->
            if (response.statusCode() != 200) throw ApiError("The events of this run are not available")
            var kind = ""
            while (true) {
                currentCoroutineContext().ensureActive()
                val line = reader.readLine() ?: throw ApiError("The connection to the engine was lost")
                when {
                    line.startsWith("event: ") -> kind = line.removePrefix("event: ")
                    line.startsWith("data: ") -> {
                        if (kind == "end") return@flow
                        emit(json.decodeFromString<Event>(line.removePrefix("data: ")))
                    }
                }
            }
        }
    }.flowOn(Dispatchers.IO)
}

fun JsonObject.text(key: String): String? = (this[key] as? JsonPrimitive)?.takeIf { it.content != "null" }?.content
