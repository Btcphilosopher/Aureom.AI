package dashboard

import java.time.Instant
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter
import java.util.Locale
import kotlin.math.abs
import kotlin.math.ceil
import kotlin.math.floor
import kotlin.math.log10
import kotlin.math.max
import kotlin.math.pow

/** A linear mapping from data to pixels. */
data class Scale(val from: Double, val to: Double, val start: Float, val end: Float) {
    operator fun invoke(value: Double): Float = (start + (value - from) / (to - from) * (end - start)).toFloat()

    fun invert(pixel: Float): Double = from + (pixel - start) / (end - start) * (to - from)
}

/** Round values (1, 2 or 5 times a power of ten) covering the range. */
fun ticks(from: Double, to: Double, about: Int): List<Double> {
    val raw = (to - from) / max(1, about)
    if (!(raw > 0) || raw.isInfinite()) return emptyList()
    val magnitude = 10.0.pow(floor(log10(raw)))
    val step = magnitude * listOf(1.0, 2.0, 5.0, 10.0).first { it * magnitude >= raw * 0.999 }
    val first = ceil(from / step - 1e-9).toLong()
    val last = floor(to / step + 1e-9).toLong()
    return (first..last).map { it * step }
}

private val timeSteps = longArrayOf(1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, 86400, 172800, 604800)

/** Whole seconds, minutes, hours or days, in nanoseconds since 1970. */
fun timeTicks(startNs: Long, endNs: Long, about: Int): List<Long> {
    val seconds = (endNs - startNs) / 1e9
    val step = (timeSteps.firstOrNull { it >= seconds / max(1, about) } ?: (ceil(seconds / about / 604800).toLong() * 604800)) * 1_000_000_000
    val first = Math.ceilDiv(startNs, step)
    return (first..Math.floorDiv(endNs, step)).map { it * step }
}

/** The vertical range of a frequency chart: the data, nominal, and any limit the data comes near. */
fun frequencyRange(values: Sequence<Double>, limits: Thresholds): Pair<Double, Double> {
    val reach = values.maxOfOrNull { abs(it - limits.nominal) } ?: 0.0
    val shown = listOf(limits.operational, limits.statutory).filter { reach > it * 0.6 }.maxOrNull() ?: 0.0
    val half = maxOf(reach, shown, 0.02) * 1.12
    return limits.nominal - half to limits.nominal + half
}

/** The longest run-free description of a gap: indices grouped where neighbours both hold values. */
fun runs(values: List<Double?>): List<IntRange> {
    val found = mutableListOf<IntRange>()
    var first = -1
    values.forEachIndexed { index, value ->
        if (value != null && first < 0) first = index
        if (value == null && first >= 0) {
            found += first until index
            first = -1
        }
    }
    if (first >= 0) found += first..values.lastIndex
    return found
}

private val clock = DateTimeFormatter.ofPattern("HH:mm:ss", Locale.ROOT).withZone(ZoneOffset.UTC)
private val shortClock = DateTimeFormatter.ofPattern("HH:mm", Locale.ROOT).withZone(ZoneOffset.UTC)
private val day = DateTimeFormatter.ofPattern("d MMM yyyy", Locale.ENGLISH).withZone(ZoneOffset.UTC)

private fun instant(ns: Long) = Instant.ofEpochSecond(Math.floorDiv(ns, 1_000_000_000L), Math.floorMod(ns, 1_000_000_000L))

fun time(ns: Long): String = clock.format(instant(ns))

fun date(ns: Long): String = day.format(instant(ns))

/** Tick label: the date at midnight, seconds only when the ticks are finer than a minute. */
fun tickLabel(ns: Long, stepNs: Long): String = when {
    stepNs >= 86_400_000_000_000 || Math.floorMod(ns, 86_400_000_000_000L) == 0L -> date(ns)
    stepNs >= 60_000_000_000 -> shortClock.format(instant(ns))
    else -> time(ns)
}

fun Double.fixed(digits: Int): String = String.format(Locale.ROOT, "%.${digits}f", this)

fun Long.grouped(): String = String.format(Locale.ROOT, "%,d", this)

fun duration(seconds: Double): String = when {
    seconds < 60 -> "${if (seconds < 10) seconds.fixed(1) else seconds.fixed(0)} s"
    seconds < 3600 -> "${(seconds / 60).toLong()} min ${(seconds % 60).toLong()} s"
    seconds < 86400 -> "${(seconds / 3600).toLong()} h ${(seconds % 3600 / 60).toLong()} min"
    else -> "${(seconds / 86400).toLong()} d ${(seconds % 86400 / 3600).toLong()} h"
}
