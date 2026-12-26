package dashboard

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonObject
import java.io.IOException
import java.net.ConnectException
import java.net.URI
import java.net.http.HttpClient
import java.net.http.HttpRequest
import java.net.http.HttpResponse.BodyHandlers
import java.nio.file.Path
import java.time.Duration

/** A failure worded for the person using the dashboard. */
class EngineException(message: String, cause: Throwable? = null) : IOException(message, cause)

/** HTTP client of the Python engine. */
class Client(address: String) {
    val base = address.trimEnd('/')
    internal val http: HttpClient = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(5)).build()

    suspend fun status(): Status = json.decodeFromString(get("status"))

    suspend fun series(period: Period?, points: Int = 1200): Series = json.decodeFromString(get("series", period, "points" to "$points"))

    suspend fun summary(period: Period?): Summary = json.decodeFromString(get("summary", period))

    suspend fun spectrum(period: Period?): Spectrum = json.decodeFromString(get("spectrum", period))

    suspend fun events(period: Period?): List<Event> = json.decodeFromString(get("events", period))

    suspend fun report(period: Period?, format: String): String = get("report", period, "format" to format)

    suspend fun import(file: Path): ImportResult =
        json.decodeFromString(send(request("import").POST(HttpRequest.BodyPublishers.ofFile(file)).build()))

    private suspend fun get(path: String, period: Period? = null, vararg query: Pair<String, String>): String {
        val range = period?.let { listOf("start_ns" to "${it.startNs}", "end_ns" to "${it.endNs}") }.orEmpty()
        val parameters = (range + query).joinToString("&") { (name, value) -> "$name=$value" }
        return send(request(if (parameters.isEmpty()) path else "$path?$parameters").GET().build())
    }

    internal fun request(path: String): HttpRequest.Builder =
        HttpRequest.newBuilder(URI.create("$base/api/v1/$path")).timeout(Duration.ofSeconds(120))

    private suspend fun send(request: HttpRequest): String = withContext(Dispatchers.IO) {
        val response = try {
            http.send(request, BodyHandlers.ofString())
        } catch (error: ConnectException) {
            throw EngineException("No engine is answering at $base. Start it with: gridfreq serve", error)
        }
        if (response.statusCode() !in 200..299) throw EngineException(explain(response.statusCode(), response.body()))
        response.body()
    }

    private fun explain(status: Int, body: String): String {
        val detail = runCatching { (json.parseToJsonElement(body).jsonObject["detail"] as? JsonPrimitive)?.content }.getOrNull()
        return detail ?: "The engine answered with HTTP $status."
    }
}
