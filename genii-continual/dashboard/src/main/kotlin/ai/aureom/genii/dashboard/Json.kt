package ai.aureom.genii.dashboard

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.longOrNull

// Null-safe accessors over the API's JSON. A missing or null value stays null all the way to the screen, where it is
// shown as "—": the dashboard never substitutes a number the backend did not report.

operator fun JsonElement?.get(key: String): JsonElement? =
    (this as? JsonObject)?.get(key)?.takeUnless { it is JsonNull }

operator fun JsonElement?.get(index: Int): JsonElement? =
    (this as? JsonArray)?.getOrNull(index)?.takeUnless { it is JsonNull }

val JsonElement?.str: String?
    get() = (this as? JsonPrimitive)?.takeUnless { it is JsonNull }?.content

val JsonElement?.dbl: Double?
    get() = (this as? JsonPrimitive)?.takeUnless { it is JsonNull }?.doubleOrNull?.takeUnless { it.isNaN() }

val JsonElement?.lng: Long?
    get() = (this as? JsonPrimitive)?.takeUnless { it is JsonNull }?.let { it.longOrNull ?: it.doubleOrNull?.toLong() }

val JsonElement?.bool: Boolean?
    get() = (this as? JsonPrimitive)?.takeUnless { it is JsonNull }?.booleanOrNull

val JsonElement?.items: List<JsonElement>
    get() = (this as? JsonArray)?.toList() ?: emptyList()

val JsonElement?.fields: List<Pair<String, JsonElement>>
    get() = (this as? JsonObject)?.entries?.map { it.key to it.value } ?: emptyList()

/** A metric's history from /api/metrics: (cycle number, value) pairs in cycle order. */
fun JsonElement?.series(name: String): List<Pair<Int, Double>> =
    this[name].items.mapNotNull { p -> p["value"].dbl?.let { v -> (p["number"].lng?.toInt() ?: 0) to v } }
        .sortedBy { it.first }
