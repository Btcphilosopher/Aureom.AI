package com.polskitechnologies.freight.data

import com.polskitechnologies.freight.domain.Tokens
import io.ktor.client.HttpClient
import io.ktor.client.plugins.websocket.webSocket
import io.ktor.websocket.Frame
import io.ktor.websocket.readText
import kotlin.math.min
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.channelFlow
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.flow.shareIn
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive

/** A push from the server. Screens use it as a signal to reload; the API stays the source of truth. */
class LiveEvent(private val fields: JsonObject) {
    val type: String get() = this["type"].orEmpty()

    operator fun get(name: String): String? = fields[name]?.jsonPrimitive?.contentOrNull
}

/** Follows the company feed while someone is signed in, reconnecting with growing pauses. */
class Realtime(private val api: Api, scope: CoroutineScope, private val client: HttpClient = httpClient()) {
    val events: Flow<LiveEvent> = channelFlow {
        api.session.collectLatest { session ->
            var pause = FIRST_PAUSE
            while (session.tokens != null) {
                try {
                    listen(session.server, session.tokens) {
                        pause = FIRST_PAUSE
                        send(it)
                    }
                } catch (e: CancellationException) {
                    throw e
                } catch (_: Exception) {
                    // Offline or restarting server; polling by the screens goes on meanwhile.
                }
                delay(pause)
                pause = min(pause * 2, LONGEST_PAUSE)
            }
        }
    }.shareIn(scope, SharingStarted.WhileSubscribed(5_000))

    private suspend fun listen(server: String, tokens: Tokens, onEvent: suspend (LiveEvent) -> Unit) {
        client.webSocket(server.replaceFirst("http", "ws") + "/ws") {
            send(Frame.Text(tokens.access))
            for (frame in incoming) if (frame is Frame.Text) onEvent(LiveEvent(PlatformJson.parseToJsonElement(frame.readText()).jsonObject))
        }
    }

    private companion object {
        const val FIRST_PAUSE = 2_000L
        const val LONGEST_PAUSE = 60_000L
    }
}
