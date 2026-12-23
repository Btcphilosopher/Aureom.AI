package com.polskitechnologies.freight.core

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

class FormatTest {
    private val pl = Format(Language.Polish)
    private val en = Format(Language.English)

    @Test
    fun moneyFollowsTheLanguage() {
        assertEquals("12\u00a0450,50\u00a0zł", pl.money(12450.5, "PLN"))
        assertEquals("1\u00a0150,00\u00a0€", pl.money(1150.0, "EUR"))
        assertEquals("€1,150.00", en.money(1150.0, "EUR"))
        assertEquals("PLN\u00a012,450.50", en.money(12450.5, "PLN"))
        assertEquals("\u2212€20.00", en.money(-20.0, "EUR"))
        assertEquals("250\u00a0CZK", pl.money(250.0, "CZK", 0))
    }

    @Test
    fun roundingCarriesOver() {
        assertEquals("1\u00a0000,00", pl.number(999.999, 2))
        assertEquals("0", pl.number(-0.2))
        assertEquals("0,05", pl.number(0.05, 2))
    }

    @Test
    fun datesUseWarsawTime() {
        assertEquals("24.03.2026, 00:30", pl.dateTime("2026-03-23T23:30:00Z"))
        assertEquals("24 Mar 2026, 00:30", en.dateTime("2026-03-23T23:30:00Z"))
        // Summer time starts on 29 March 2026.
        assertEquals("30.03.2026, 01:30", pl.dateTime("2026-03-29T23:30:00Z"))
        assertEquals("23.12.2026", pl.date("2026-12-23"))
    }

    @Test
    fun typedNumbersAreUnderstood() {
        for (text in listOf("1250,50", "1 250,50", "1.250,50", "1,250.50", "1250.5")) assertEquals(1250.5, pl.parse(text), text)
        assertEquals(1250.0, en.parse("1,250"))
        assertEquals(1.25, pl.parse("1,250"))
        for (text in listOf("", "abc", "1,2,3", "NaN", "Infinity")) assertNull(pl.parse(text), text)
    }

    @Test
    fun typedTimesAreLocal() {
        assertEquals("2026-12-24T07:00:00Z", pl.instantFromInput("2026-12-24 08:00"))
        assertEquals("2026-12-24T07:00:00Z", pl.instantFromInput("24.12.2026 8:00"))
        assertEquals("24.12.2026 08:00", pl.inputOf("2026-12-24T07:00:00Z"))
        assertEquals("2026-12-24 08:00", en.inputOf("2026-12-24T07:00:00Z"))
        assertEquals("2026-02-28", pl.dayFromInput("28.2.2026"))
        assertNull(pl.dayFromInput("30.02.2026"))
        assertEquals("09.2026" to "Sep 2026", pl.month("2026-09") to en.month("2026-09"))
        assertNull(pl.instantFromInput("24.12.2026"))
    }

    @Test
    fun shares() {
        assertEquals("26,1\u00a0%", pl.percent(0.2609, 1))
        assertEquals("26.1%", en.percent(0.2609, 1))
        assertEquals("8\u00a0h 05\u00a0min", pl.duration(485.0))
    }
}
