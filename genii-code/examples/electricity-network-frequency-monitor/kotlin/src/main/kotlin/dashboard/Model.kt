@file:OptIn(ExperimentalSerializationApi::class)

package dashboard

import kotlinx.serialization.ExperimentalSerializationApi
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonNamingStrategy

/** Responses of the Python engine. `ContractTest` checks them against the examples in `contract/`. */
val json = Json {
    ignoreUnknownKeys = true
    namingStrategy = JsonNamingStrategy.SnakeCase
}

@Serializable
data class Thresholds(
    val nominal: Double,
    val operational: Double,
    val statutory: Double,
    val rocofWarning: Double,
    val rocofCritical: Double,
)

@Serializable
data class Status(
    val version: String,
    val backend: String,
    val readings: Long,
    val firstNs: Long?,
    val lastNs: Long?,
    val thresholds: Thresholds,
)

/** One entry per bucket, null where the bucket holds no reading. */
@Serializable
data class Series(
    val startNs: Long,
    val endNs: Long,
    val rate: Double,
    val timeNs: List<Long>,
    val low: List<Double?>,
    val high: List<Double?>,
    val mean: List<Double?>,
)

@Serializable
data class Peak(val frequency: Double, val amplitude: Double, val prominence: Double)

@Serializable
data class Spectrum(val frequency: List<Double>, val density: List<Double>, val resolution: Double, val peaks: List<Peak>)

@Serializable
enum class Severity(val label: String, val symbol: String) {
    @SerialName("info") INFO("Info", "●"),
    @SerialName("warning") WARNING("Warning", "▲"),
    @SerialName("critical") CRITICAL("Critical", "◆"),
}

@Serializable
data class Event(
    val kind: String,
    val severity: Severity,
    val startNs: Long,
    val endNs: Long,
    val seconds: Double,
    val description: String,
) {
    val title get() = kindTitle(kind)
}

fun kindTitle(kind: String) = when (kind) {
    "limit_excursion" -> "Limit excursion"
    "rocof" -> "Rate of change"
    else -> kind.replace('_', ' ').replaceFirstChar(Char::uppercase)
}

@Serializable
data class Summary(
    val samples: Long,
    val rate: Double,
    val seconds: Double,
    val missingPercent: Double,
    val mean: Double,
    val standardDeviation: Double,
    val minimum: Double,
    val maximum: Double,
    val outsideOperationalPercent: Double,
    val outsideStatutoryPercent: Double,
)

@Serializable
data class ImportResult(val stored: Long)

/** A half-open time range; null means the whole history. */
data class Period(val startNs: Long, val endNs: Long) {
    val seconds get() = (endNs - startNs) / 1e9
}

/** The part of the history around an event, wide enough to see what led to it. */
fun periodAround(event: Event): Period {
    val margin = maxOf((event.endNs - event.startNs) / 2, 60_000_000_000)
    return Period(event.startNs - margin, event.endNs + margin)
}
