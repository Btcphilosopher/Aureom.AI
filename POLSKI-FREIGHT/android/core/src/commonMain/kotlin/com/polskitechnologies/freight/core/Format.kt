package com.polskitechnologies.freight.core

import kotlin.math.abs
import kotlin.math.pow
import kotlin.math.roundToLong
import kotlin.time.Clock
import kotlin.time.Duration.Companion.hours
import kotlin.time.Instant
import kotlinx.datetime.DateTimeUnit
import kotlinx.datetime.LocalDate
import kotlinx.datetime.LocalDateTime
import kotlinx.datetime.TimeZone
import kotlinx.datetime.number
import kotlinx.datetime.plus
import kotlinx.datetime.toInstant
import kotlinx.datetime.toLocalDateTime

enum class Language(val tag: String) {
    Polish("pl"),
    English("en");

    companion object {
        fun of(tag: String?): Language = entries.firstOrNull { it.tag == tag } ?: Polish
    }
}

/**
 * Numbers, money and dates as Polish and English readers expect them.
 *
 * Polish: 12 450,50 zł and 23.12.2026, 14:05. English: PLN 12,450.50 and 23 Dec 2026, 14:05.
 */
class Format(val language: Language, private val zone: TimeZone = TimeZone.of("Europe/Warsaw")) {
    private val polish get() = language == Language.Polish

    fun number(value: Double, decimals: Int = 0): String {
        val scale = 10.0.pow(decimals)
        val scaled = (abs(value) * scale).roundToLong()
        val whole = scaled / scale.toLong()
        val grouped = whole.toString().reversed().chunked(3).joinToString(if (polish) NBSP else ",").reversed()
        val fraction = if (decimals == 0) "" else
            (if (polish) "," else ".") + (scaled % scale.toLong()).toString().padStart(decimals, '0')
        return (if (value < 0 && scaled != 0L) "\u2212" else "") + grouped + fraction
    }

    fun number(value: Int): String = number(value.toDouble())

    fun money(value: Double, currency: String, decimals: Int = 2): String {
        val amount = number(value, decimals)
        if (polish) return amount + NBSP + if (currency == "PLN") "zł" else SYMBOLS[currency] ?: currency
        val sign = if (amount.startsWith('\u2212')) "\u2212" else ""
        return sign + (SYMBOLS[currency] ?: (currency + NBSP)) + amount.removePrefix(sign)
    }

    fun percent(share: Double, decimals: Int = 0): String = number(share * 100, decimals) + if (polish) "$NBSP%" else "%"

    fun kilometres(value: Double): String = number(value) + "${NBSP}km"

    fun kilograms(value: Int): String = number(value) + "${NBSP}kg"

    fun duration(minutes: Double): String {
        val total = minutes.roundToLong()
        return if (total < 60) "$total${NBSP}min" else "${total / 60}${NBSP}h ${(total % 60).toString().padStart(2, '0')}${NBSP}min"
    }

    fun dateTime(iso: String): String = Instant.parse(iso).toLocalDateTime(zone).let { "${date(it.date)}, ${time(it)}" }

    fun date(iso: String): String =
        date(if ('T' in iso) Instant.parse(iso).toLocalDateTime(zone).date else LocalDate.parse(iso))

    fun date(day: LocalDate): String {
        val (d, m) = day.day to day.month.number
        return if (polish) "${two(d)}.${two(m)}.${day.year}" else "$d ${ENGLISH_MONTHS[m - 1]} ${day.year}"
    }

    /** "2026-09" as "09.2026" or "Sep 2026". */
    fun month(iso: String): String = date(LocalDate.parse("$iso-01")).drop(if (polish) 3 else 2)

    private fun time(at: LocalDateTime) = "${two(at.hour)}:${two(at.minute)}"

    /** Reads what a person typed: "1 250,50", "1,250.50" and "1250.5" are the same number. */
    fun parse(text: String): Double? {
        val digits = text.filterNot { it.isWhitespace() || it == '\u00a0' }.replace('\u2212', '-')
        val normal = when {
            ',' in digits && '.' in digits -> if (digits.lastIndexOf(',') > digits.lastIndexOf('.')) digits.replace(".", "").replace(',', '.') else digits.replace(",", "")
            ',' in digits && !polish && Regex("""-?\d{1,3}(,\d{3})+""").matches(digits) -> digits.replace(",", "")
            else -> digits.replace(',', '.')
        }
        return normal.toDoubleOrNull()?.takeIf { it.isFinite() }
    }

    /** A date as people enter it: "24.12.2026" in Polish, "2026-12-24" in English. Both are read in both. */
    fun dayInput(iso: String): String = if (polish) date(LocalDate.parse(iso)) else iso

    /** The date for the API, or null when [text] is not one. */
    fun dayFromInput(text: String): String? = runCatching {
        val parts = text.trim().split('.')
        if (parts.size == 3) LocalDate(parts[2].toInt().also { require(it > 1900) }, parts[1].toInt(), parts[0].toInt()) else LocalDate.parse(text.trim())
    }.getOrNull()?.toString()

    /** Turns a typed date and time, read in the platform's time zone, into the instant the API expects. */
    fun instantFromInput(text: String): String? = runCatching {
        val (day, time) = text.trim().split(Regex("[ T]+"), limit = 2)
        LocalDateTime.parse("${dayFromInput(day)}T${time.padStart(5, '0')}").toInstant(zone).toString()
    }.getOrNull()

    fun inputIn(hours: Int): String {
        val at = (Clock.System.now() + hours.hours).toLocalDateTime(zone)
        return "${dayInput(at.date.toString())} ${two(at.hour)}:00"
    }

    fun inputOf(iso: String): String = Instant.parse(iso).toLocalDateTime(zone).let { "${dayInput(it.date.toString())} ${time(it)}" }

    fun today(plusDays: Int = 0): String = Clock.System.now().toLocalDateTime(zone).date.plus(plusDays, DateTimeUnit.DAY).toString()

    private fun two(n: Int) = n.toString().padStart(2, '0')

    private companion object {
        const val NBSP = "\u00a0"
        val SYMBOLS = mapOf("EUR" to "€", "GBP" to "£", "USD" to "$")
        val ENGLISH_MONTHS = listOf("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
    }
}
