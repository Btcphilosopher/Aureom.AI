package com.polskitechnologies.freight.data

import com.polskitechnologies.freight.core.Problem
import com.polskitechnologies.freight.domain.*
import kotlin.time.Clock
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

fun fields(vararg values: Pair<String, Any?>) = JsonObject(values.filter { it.second != null }.associate { (key, value) ->
    key to when (value) {
        is JsonElement -> value
        is Boolean -> JsonPrimitive(value)
        is Number -> JsonPrimitive(value)
        else -> JsonPrimitive(value.toString())
    }
})

/** A result that may come from the device because the network is down. */
class Fetched<out T>(val value: T, val savedAt: Long? = null)

/** Business operations over the API, with offline reading and queued driver reports. */
class Repository(@PublishedApi internal val api: Api, @PublishedApi internal val dao: FreightDao) {
    private val sending = Mutex()
    val waiting: Flow<List<PendingReport>> = dao.waiting()

    // -- session

    suspend fun signIn(email: String, password: String, code: String?): Profile {
        api.signIn(api.post("/auth/login", fields("email" to email.trim(), "password" to password, "mfa_code" to code?.ifBlank { null }), signed = false))
        return profile()
    }

    suspend fun register(body: JsonObject): Profile {
        api.signIn(api.post("/auth/register", body, signed = false))
        return profile()
    }

    suspend fun switchCompany(companyId: String): Profile {
        val refresh = api.session.value.tokens?.refresh ?: throw Problem("session_expired")
        api.signIn(api.post("/auth/refresh", fields("refresh_token" to refresh, "company_id" to companyId), signed = false))
        dao.forgetAnswers()
        return profile()
    }

    suspend fun signOut() {
        api.session.value.tokens?.let { tokens ->
            // Signing out must work without a connection too; the token then simply expires.
            runCatching { api.post<Unit>("/auth/logout", fields("refresh_token" to tokens.refresh), signed = false) }
        }
        api.signOut()
        dao.forgetAnswers()
        dao.forgetReports()
    }

    suspend fun profile(): Profile = saved<Profile>("/auth/me").value

    // -- reading

    /** Asks the server; when it cannot be reached, returns the last answer kept on the device. */
    suspend inline fun <reified T> saved(path: String, vararg query: Pair<String, Any?>): Fetched<T> {
        val key = path + query.filter { it.second != null && it.second != "" }.joinToString("&", "?") { "${it.first}=${it.second}" }
        return try {
            val fresh = api.get<T>(path, *query)
            dao.keep(SavedAnswer(key, PlatformJson.encodeToString(fresh), Clock.System.now().toEpochMilliseconds()))
            Fetched(fresh)
        } catch (problem: Problem) {
            val kept = if (problem.offline) dao.answer(key) else null
            if (kept == null) throw problem
            Fetched(PlatformJson.decodeFromString(kept.body), kept.savedAt)
        }
    }

    // -- driver reports

    /**
     * Reports a status. Without a connection the report is queued and sent later, in order.
     * Returns the updated shipment, or null when queued.
     */
    suspend fun report(shipmentId: String, status: String): Shipment? {
        if (dao.reports().any { it.shipmentId == shipmentId }) flush()
        val body = fields("status" to status)
        return try {
            api.post<Shipment>("/shipments/$shipmentId/status", body)
        } catch (problem: Problem) {
            if (!problem.offline) throw problem
            dao.queue(PendingReport(shipmentId = shipmentId, status = status, reportedAt = Clock.System.now().toString()))
            null
        }
    }

    /**
     * Sends queued reports. The note states when the driver really reported, because the server
     * stamps the event with the time of arrival. A report the server refuses is dropped: the shipment moved on.
     */
    suspend fun flush(): Int = sending.withLock {
        var sent = 0
        for (report in dao.reports()) {
            try {
                api.post<Shipment>("/shipments/${report.shipmentId}/status", fields("status" to report.status, "note" to "offline ${report.reportedAt}"))
                sent++
            } catch (problem: Problem) {
                if (problem.offline || problem.code == "session_expired" || problem.code == "internal_error") return@withLock sent
            }
            dao.sent(report.id)
        }
        sent
    }
}
