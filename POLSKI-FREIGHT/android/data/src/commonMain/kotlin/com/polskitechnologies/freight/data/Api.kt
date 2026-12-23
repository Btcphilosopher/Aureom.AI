package com.polskitechnologies.freight.data

import com.polskitechnologies.freight.core.Language
import com.polskitechnologies.freight.core.Problem
import com.polskitechnologies.freight.domain.Tokens
import io.ktor.client.HttpClient
import io.ktor.client.call.body
import io.ktor.client.plugins.HttpTimeout
import io.ktor.client.plugins.contentnegotiation.ContentNegotiation
import io.ktor.client.plugins.websocket.WebSockets
import io.ktor.client.request.HttpRequestBuilder
import io.ktor.client.request.forms.formData
import io.ktor.client.request.forms.MultiPartFormDataContent
import io.ktor.client.request.header
import io.ktor.client.request.parameter
import io.ktor.client.request.request
import io.ktor.client.request.setBody
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsBytes
import io.ktor.client.statement.bodyAsText
import io.ktor.http.ContentType
import io.ktor.http.Headers
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpMethod
import io.ktor.http.contentType
import io.ktor.http.encodeURLPathPart
import io.ktor.http.isSuccess
import io.ktor.serialization.kotlinx.json.json
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.io.IOException
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive

val PlatformJson = Json { ignoreUnknownKeys = true; explicitNulls = false }

/** Keeps the session between starts. Implementations encrypt it at rest where the platform offers a key store. */
interface SessionStore {
    fun read(): String?

    fun write(value: String?)
}

/** Who is signed in, and where. */
data class Session(val server: String, val tokens: Tokens?)

/**
 * The platform's REST API. Signs requests, renews an expired session once, and turns every failure
 * into a [Problem] a screen can show.
 */
class Api(private val store: SessionStore, defaultServer: String, private val client: HttpClient = httpClient()) {
    @PublishedApi internal val json = PlatformJson
    private val renewal = Mutex()
    private val current = MutableStateFlow(restore(defaultServer))
    val session: StateFlow<Session> = current
    var language: Language = Language.Polish

    private fun restore(defaultServer: String): Session = store.read()?.let { saved ->
        runCatching {
            val o = PlatformJson.parseToJsonElement(saved).jsonObject
            val text = { key: String -> o[key]?.jsonPrimitive?.contentOrNull }
            val tokens = text("access")?.let { access -> Tokens(access, text("refresh")!!) }
            Session(text("server")!!, tokens)
        }.getOrNull()
    } ?: Session(defaultServer, null)

    private fun save(session: Session) {
        current.value = session
        val fields = mapOf("server" to session.server, "access" to session.tokens?.access, "refresh" to session.tokens?.refresh)
        store.write(JsonObject(fields.filterValues { it != null }.mapValues { JsonPrimitive(it.value) }).toString())
    }

    fun useServer(address: String) = save(Session(address.trim().trimEnd('/'), null))

    fun signIn(tokens: Tokens) = save(current.value.copy(tokens = tokens))

    fun signOut() = save(current.value.copy(tokens = null))

    suspend inline fun <reified T> get(path: String, vararg query: Pair<String, Any?>): T = decode(send(HttpMethod.Get, path, query = query.toList()))

    suspend inline fun <reified T> post(path: String, body: JsonElement = EMPTY, signed: Boolean = true): T =
        decode(send(HttpMethod.Post, path, body, signed = signed))

    suspend inline fun <reified T> put(path: String, body: JsonElement): T = decode(send(HttpMethod.Put, path, body))

    suspend inline fun <reified T> patch(path: String, body: JsonElement): T = decode(send(HttpMethod.Patch, path, body))

    suspend fun delete(path: String) {
        send(HttpMethod.Delete, path)
    }

    suspend fun download(path: String): ByteArray = send(HttpMethod.Get, path).bodyAsBytes()

    /** A file the server publishes outside the API. */
    suspend fun page(path: String): String = attempt(current.value.server + path, HttpMethod.Get, null, emptyList(), null).orProblem().bodyAsText()

    suspend inline fun <reified T> upload(path: String, name: String, content: ByteArray, fields: Map<String, String> = emptyMap()): T =
        decode(send(HttpMethod.Post, path, UploadFile(name, content, fields)))

    @PublishedApi
    internal suspend inline fun <reified T> decode(response: HttpResponse): T =
        if (T::class == Unit::class) Unit as T else json.decodeFromString(response.bodyAsText())

    @PublishedApi
    internal suspend fun send(
        method: HttpMethod,
        path: String,
        body: Any? = null,
        query: List<Pair<String, Any?>> = emptyList(),
        signed: Boolean = true,
    ): HttpResponse {
        val used = current.value.tokens
        val first = attempt(url(path), method, body, query, used.takeIf { signed })
        if (first.status.value != 401 || !signed || used == null) return first.orProblem()
        return attempt(url(path), method, body, query, renew(used)).orProblem()
    }

    /** Several requests may find the session expired at once; only the first of them renews it. */
    private suspend fun renew(used: Tokens): Tokens = renewal.withLock {
        val now = current.value.tokens ?: throw Problem("session_expired")
        if (now != used) return now
        val response = attempt(url("/auth/refresh"), HttpMethod.Post, JsonObject(mapOf("refresh_token" to JsonPrimitive(used.refresh))), emptyList(), null)
        if (response.status.value == 401) signOut()
        val fresh = json.decodeFromString<Tokens>(response.orProblem().bodyAsText())
        signIn(fresh)
        fresh
    }

    private fun url(path: String) = current.value.server + "/api/v1" + path

    private suspend fun attempt(url: String, method: HttpMethod, body: Any?, query: List<Pair<String, Any?>>, tokens: Tokens?): HttpResponse = try {
        client.request(url) {
            this.method = method
            header(HttpHeaders.AcceptLanguage, language.tag)
            tokens?.let { header(HttpHeaders.Authorization, "Bearer ${it.access}") }
            for ((name, value) in query) when (value) {
                null, "" -> Unit
                is Iterable<*> -> value.forEach { parameter(name, it) }
                else -> parameter(name, value)
            }
            content(body)
        }
    } catch (e: CancellationException) {
        throw e
    } catch (e: IOException) {
        throw Problem(Problem.OFFLINE)
    }

    private fun HttpRequestBuilder.content(body: Any?) = when (body) {
        null -> Unit
        is UploadFile -> setBody(MultiPartFormDataContent(formData {
            body.fields.forEach { (key, value) -> append(key, value) }
            append("file", body.content, Headers.build { append(HttpHeaders.ContentDisposition, "filename=\"${body.name.encodeURLPathPart()}\"") })
        }))
        else -> {
            contentType(ContentType.Application.Json)
            setBody(body.toString())
        }
    }

    private suspend fun HttpResponse.orProblem(): HttpResponse {
        if (status.isSuccess()) return this
        val error = runCatching { PlatformJson.parseToJsonElement(bodyAsText()).jsonObject }.getOrNull()
        val detail = error?.get("detail")
        throw Problem(
            code = error?.get("code")?.jsonPrimitive?.contentOrNull ?: "internal_error",
            message = error?.get("message")?.jsonPrimitive?.contentOrNull ?: "HTTP ${status.value}",
            fields = (detail as? JsonArray).orEmpty().filterIsInstance<JsonObject>().associate {
                it["field"]?.jsonPrimitive?.contentOrNull.orEmpty() to it["problem"]?.jsonPrimitive?.contentOrNull.orEmpty()
            },
            details = when (detail) {
                null, JsonNull -> null
                is JsonPrimitive -> detail.content
                is JsonArray -> detail.filterIsInstance<JsonPrimitive>().joinToString { it.content }.ifEmpty { null }
                is JsonObject -> null
            },
        )
    }

    companion object {
        @PublishedApi internal val EMPTY = JsonObject(emptyMap())
    }
}

@PublishedApi
internal class UploadFile(val name: String, val content: ByteArray, val fields: Map<String, String>)

fun httpClient(): HttpClient = HttpClient {
    expectSuccess = false
    followRedirects = false
    install(ContentNegotiation) { json(PlatformJson) }
    install(WebSockets) { pingIntervalMillis = 25_000 }
    install(HttpTimeout) {
        connectTimeoutMillis = 10_000
        requestTimeoutMillis = 60_000
    }
}
