package com.polskitechnologies.freight.tracking

import com.polskitechnologies.freight.core.Problem
import com.polskitechnologies.freight.data.LiveEvent
import com.polskitechnologies.freight.data.fields
import com.polskitechnologies.freight.domain.CompanyRef
import com.polskitechnologies.freight.domain.Place
import com.polskitechnologies.freight.domain.Shipment
import com.polskitechnologies.freight.domain.Tracking
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.toList
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest

@OptIn(ExperimentalCoroutinesApi::class)
class ShipmentTrackerTest {
    private val events = MutableSharedFlow<LiveEvent>()
    private val refresh = MutableSharedFlow<Unit>()
    private var loads = 0
    private var problem: Problem? = null

    private val tracker = ShipmentTracker(
        load = {
            problem?.let { p -> throw p }
            loads++
            TrackedShipment(shipment("in_transit"), Tracking(planned = emptyList(), actual = emptyList(), offRoute = false, stops = emptyList()))
        },
        events = events,
    )

    private fun shipment(status: String): Shipment {
        val place = Place("p", "Łódź", "Lodz", "PL", kind = "city", lat = 51.7, lon = 19.4)
        return Shipment("s1", "PF-S-1", status, CompanyRef("c", "C", "PL", "Łódź", "verified", true), origin = place, destination = place,
            cargo = "x", weightKg = 1, pallets = 1, collection = "", delivery = "", delayed = false)
    }

    private fun position(shipment: String, lat: Double) = LiveEvent(
        fields("type" to "position", "shipment_id" to shipment, "lat" to lat, "lon" to 19.0, "recorded_at" to "2026-01-01T00:00:00Z", "source" to "simulated"),
    )

    @Test
    fun aPushedPositionMovesTheMarkerWithoutLoading() = runTest {
        val seen = mutableListOf<TrackedShipment>()
        backgroundScope.launch { tracker.follow("s1", refresh).toList(seen) }
        runCurrent()
        events.emit(position("s1", 52.0))
        events.emit(position("other", 50.0))
        runCurrent()
        assertEquals(1, loads)
        assertEquals(listOf(null, 52.0), seen.map { it.tracking?.position?.lat })
        assertEquals("simulated", seen.last().tracking?.position?.source)
    }

    @Test
    fun aStatusEventOrTheClockLoadsAgain() = runTest {
        backgroundScope.launch { tracker.follow("s1", refresh).toList() }
        runCurrent()
        events.emit(LiveEvent(fields("type" to "shipment_status", "shipment_id" to "s1", "status" to "delivered")))
        runCurrent()
        assertEquals(2, loads)
        advanceTimeBy(ShipmentTracker.POLL * 1.5)
        assertEquals(3, loads)
    }

    @Test
    fun aLostConnectionKeepsTheLastState() = runTest {
        val seen = mutableListOf<TrackedShipment>()
        val job = backgroundScope.launch { tracker.follow("s1", refresh).toList(seen) }
        runCurrent()
        problem = Problem(Problem.OFFLINE)
        advanceTimeBy(ShipmentTracker.POLL * 3)
        assertEquals(1, seen.size)
        assertEquals(true, job.isActive)
        problem = null
        advanceTimeBy(ShipmentTracker.POLL * 1.5)
        assertEquals(true, seen.size > 1)
    }

    @Test
    fun anUnknownShipmentIsReported() = runTest {
        problem = Problem("not_found")
        assertEquals("not_found", assertFailsWith<Problem> { tracker.follow("s1", refresh).first() }.code)
    }
}
