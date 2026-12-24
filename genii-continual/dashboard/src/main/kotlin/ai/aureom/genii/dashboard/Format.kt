package ai.aureom.genii.dashboard

import java.time.Duration
import java.time.Instant
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale
import kotlin.math.abs

object Fmt {
    const val NONE = "—"

    fun bytes(v: Number?): String {
        val b = v?.toDouble() ?: return NONE
        val units = listOf("B", "KiB", "MiB", "GiB", "TiB", "PiB")
        var x = b
        var i = 0
        while (abs(x) >= 1024 && i < units.size - 1) {
            x /= 1024
            i++
        }
        return if (i == 0) "${b.toLong()} B" else String.format(Locale.ROOT, if (x >= 100) "%.0f %s" else "%.1f %s", x, units[i])
    }

    fun count(v: Number?): String {
        val x = v?.toDouble() ?: return NONE
        return when {
            abs(x) >= 1e9 -> String.format(Locale.ROOT, "%.2f B", x / 1e9)
            abs(x) >= 1e6 -> String.format(Locale.ROOT, "%.2f M", x / 1e6)
            x == Math.rint(x) -> String.format(Locale.ROOT, "%,d", x.toLong())
            else -> String.format(Locale.ROOT, "%,.1f", x)
        }
    }

    fun ratio(v: Number?): String = v?.toDouble()?.let { String.format(Locale.ROOT, "%.2f×", it) } ?: NONE

    fun pct(v: Number?, digits: Int = 1): String =
        v?.toDouble()?.let { String.format(Locale.ROOT, "%.${digits}f %%", it * 100) } ?: NONE

    fun num(v: Number?, digits: Int = 4): String {
        val x = v?.toDouble() ?: return NONE
        if (x == Math.rint(x) && abs(x) < 1e15) return String.format(Locale.ROOT, "%,d", x.toLong())
        return String.format(Locale.ROOT, "%.${digits}f", x)
    }

    fun signed(v: Number?, digits: Int = 4): String =
        v?.toDouble()?.let { String.format(Locale.ROOT, "%+.${digits}f", it) } ?: NONE

    fun rate(v: Number?, unit: String): String =
        v?.toDouble()?.let { String.format(Locale.ROOT, if (it >= 100) "%,.0f %s" else "%.2f %s", it, unit) } ?: NONE

    fun duration(seconds: Number?): String {
        val s = seconds?.toDouble() ?: return NONE
        return when {
            s < 1 -> String.format(Locale.ROOT, "%.0f ms", s * 1000)
            s < 60 -> String.format(Locale.ROOT, "%.1f s", s)
            s < 3600 -> String.format(Locale.ROOT, "%d min %02d s", (s / 60).toInt(), (s % 60).toInt())
            else -> String.format(Locale.ROOT, "%d h %02d min", (s / 3600).toInt(), ((s % 3600) / 60).toInt())
        }
    }

    fun instant(iso: String?): Instant? = iso?.let {
        runCatching { OffsetDateTime.parse(it).toInstant() }.getOrNull() ?: runCatching { Instant.parse(it) }.getOrNull()
    }

    private val hm = DateTimeFormatter.ofPattern("HH:mm").withZone(ZoneId.of("UTC"))
    private val ymdhm = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm").withZone(ZoneId.of("UTC"))

    fun hhmm(t: Instant?): String = t?.let { hm.format(it) } ?: NONE
    fun stamp(t: Instant?): String = t?.let { ymdhm.format(it) + " UTC" } ?: NONE

    /** Offset of t from the cycle start, as "+HH:MM" on the 24 h axis. */
    fun cycleOffset(t: Instant?, start: Instant?): String {
        if (t == null || start == null) return NONE
        val m = Duration.between(start, t).toMinutes()
        return String.format(Locale.ROOT, "%s%02d:%02d", if (m < 0) "-" else "+", abs(m) / 60, abs(m) % 60)
    }

    fun ago(t: Instant?, now: Instant = Instant.now()): String {
        if (t == null) return NONE
        val s = Duration.between(t, now).seconds
        return when {
            s < 2 -> "just now"
            s < 120 -> "$s s ago"
            s < 7200 -> "${s / 60} min ago"
            else -> "${s / 3600} h ago"
        }
    }

    fun shortId(id: String?): String = id?.let { if (it.length > 14) it.take(6) + "…" + it.takeLast(6) else it } ?: NONE

    fun stageTitle(stage: String?): String = stage?.replace('_', ' ')?.uppercase() ?: NONE
}
