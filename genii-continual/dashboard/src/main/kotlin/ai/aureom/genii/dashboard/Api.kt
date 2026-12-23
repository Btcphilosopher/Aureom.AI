package ai.aureom.genii.dashboard

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.net.URI
import java.net.URLEncoder
import java.net.http.HttpClient
import java.net.http.HttpRequest
import java.net.http.HttpResponse
import java.nio.charset.StandardCharsets
import java.time.Duration
import java.time.Instant

class ApiException(val status: Int, message: String) : Exception(message)

/** HTTP client for the GENII-CONTINUAL API. The token (operator or viewer) is sent as a bearer token. */
class ApiClient(baseUrl: String, private val token: String?) {
    val base = baseUrl.trimEnd('/')
    private val http = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(3)).build()

    private fun request(path: String): HttpRequest.Builder {
        val b = HttpRequest.newBuilder(URI.create(base + path)).timeout(Duration.ofSeconds(20))
        if (!token.isNullOrBlank()) b.header("Authorization", "Bearer $token")
        return b
    }

    fun text(path: String): String {
        val r = http.send(request(path).GET().build(), HttpResponse.BodyHandlers.ofString())
        if (r.statusCode() !in 200..299) throw ApiException(r.statusCode(), "${r.statusCode()} on $path: ${r.body().take(200)}")
        return r.body()
    }

    fun json(path: String): JsonElement = Json.parseToJsonElement(text(path))

    fun post(path: String, body: JsonElement): JsonElement {
        val r = http.send(
            request(path).header("Content-Type", "application/json")
                .POST(HttpRequest.BodyPublishers.ofString(body.toString())).build(),
            HttpResponse.BodyHandlers.ofString(),
        )
        if (r.statusCode() !in 200..299) {
            val detail = runCatching { Json.parseToJsonElement(r.body())["detail"].str }.getOrNull() ?: r.body().take(200)
            throw ApiException(r.statusCode(), "${r.statusCode()}: $detail")
        }
        return Json.parseToJsonElement(r.body())
    }

    companion object {
        fun enc(s: String): String = URLEncoder.encode(s, StandardCharsets.UTF_8)
    }
}

val STAGES = listOf(
    "ingestion", "compression", "synthesis", "training", "relearning", "synthetic_expansion", "evaluation", "consolidation",
)

/** Metrics plotted in the analytics views (names as the engine records them). */
val METRICS = listOf(
    "objective.J", "objective.I", "objective.G", "objective.R", "objective.E", "objective.F", "objective.C",
    "objective.J_candidate", "objective.J_production",
    "learning.average_accuracy", "learning.backward_transfer", "learning.forward_transfer", "learning.forgetting",
    "ingestion.records_new", "ingestion.bytes", "ingestion.duplicates_removed",
    "compression.ratio_lossless", "compression.original_bytes", "compression.concepts",
    "kg.nodes", "kg.edges", "kg.claims", "kg.contested", "synthesis.hypotheses_created",
    "training.tokens", "training.seconds", "training.steps", "training.loss_last", "training.skipped_fraction",
    "relearning.steps", "relearning.mean_gain", "synthetic.generated", "synthetic.approved",
    "synthetic.rejected_batches", "memory.vectors", "memory.raw_stored_bytes", "memory.raw_logical_bytes",
    "resources.process_rss_mb", "resources.cpu_percent", "resources.memory_fraction",
) + STAGES.map { "stage.$it.seconds" }

/** Everything the dashboard shows, as fetched. Keys are endpoint names; values the JSON the backend returned. */
data class Snapshot(
    val data: Map<String, JsonElement> = emptyMap(),
    val errors: Map<String, String> = emptyMap(),
    val updatedAt: Instant? = null,
    val connected: Boolean = false,
) {
    operator fun get(key: String): JsonElement? = data[key]
}

object Endpoints {
    val fast = mapOf("status" to "/api/status", "resources" to "/api/resources")
    val slow = mapOf(
        "cycles" to "/api/cycles",
        "datasets" to "/api/datasets",
        "compression" to "/api/compression",
        "knowledge" to "/api/knowledge",
        "graph" to "/api/knowledge/graph?limit=300",
        "learning" to "/api/learning",
        "synthetic" to "/api/synthetic",
        "memory" to "/api/memory",
        "models" to "/api/models",
        "reports" to "/api/reports",
        "audit" to "/api/audit?limit=40",
        "metrics" to "/api/metrics?names=" + ApiClient.enc(METRICS.joinToString(",")),
    )
}

/** Fetches endpoints in parallel. Failures are kept per endpoint; earlier data for a failed endpoint is kept and the
 *  dashboard marks it stale rather than inventing a replacement. */
class Fetcher(val api: ApiClient) {
    suspend fun fetch(previous: Snapshot, full: Boolean): Snapshot = withContext(Dispatchers.IO) {
        val targets = if (full) Endpoints.fast + Endpoints.slow else Endpoints.fast
        val results = coroutineScope {
            targets.map { (key, path) -> async { key to runCatching { api.json(path) } } }.awaitAll()
        }
        val data = previous.data.toMutableMap()
        val errors = previous.errors.toMutableMap()
        for ((key, r) in results) {
            r.onSuccess { data[key] = it; errors.remove(key) }
                .onFailure { errors[key] = it.message ?: it.javaClass.simpleName }
        }
        if (full) {
            // the latest report's text, for the 24-HOUR REPORT section
            val latest = data["reports"][0]["cycle"].lng
            if (latest != null) {
                runCatching { api.text("/api/reports/$latest?format=markdown") }
                    .onSuccess { data["report_markdown"] = JsonPrimitive(it); data["report_cycle"] = JsonPrimitive(latest) }
            }
        }
        val ok = results.any { it.second.isSuccess }
        Snapshot(data, errors, if (ok) Instant.now() else previous.updatedAt, ok)
    }

    fun nodeDetail(id: String): JsonElement = api.json("/api/knowledge/node/${ApiClient.enc(id)}")
    fun report(cycle: Long): String = api.text("/api/reports/$cycle?format=markdown")
    fun search(query: String, k: Int = 8): JsonElement =
        api.post("/api/memory/search", buildJsonObject { put("query", query); put("k", k) })

    fun pause(reason: String): JsonElement = api.post("/api/control/pause", buildJsonObject { put("reason", reason) })
    fun resume(): JsonElement = api.post("/api/control/resume", buildJsonObject { })
    fun approve(id: String, reason: String): JsonElement =
        api.post("/api/models/${ApiClient.enc(id)}/approve", buildJsonObject { put("reason", reason) })

    fun reject(id: String, reason: String): JsonElement =
        api.post("/api/models/${ApiClient.enc(id)}/reject", buildJsonObject { put("reason", reason) })
}
