package com.polskitechnologies.freight.tracking

import com.polskitechnologies.freight.core.Problem
import com.polskitechnologies.freight.data.LiveEvent
import com.polskitechnologies.freight.data.Repository
import com.polskitechnologies.freight.data.Realtime
import com.polskitechnologies.freight.domain.Position
import com.polskitechnologies.freight.domain.Shipment
import com.polskitechnologies.freight.domain.Tracking
import kotlin.time.Duration.Companion.seconds
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.channelFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull

/**
 * A shipment as it moves. [savedAt] is set when the server could not be reached and the data comes from
 * the device; positions are never extrapolated.
 */
data class TrackedShipment(val shipment: Shipment, val tracking: Tracking?, val savedAt: Long? = null)

class ShipmentTracker(
    private val load: suspend (String) -> TrackedShipment,
    private val events: Flow<LiveEvent>,
) {
    constructor(repository: Repository, realtime: Realtime) : this(
        load = { id ->
            val shipment = repository.saved<Shipment>("/shipments/$id")
            val tracking = repository.saved<Tracking>("/shipments/$id/tracking")
            TrackedShipment(shipment.value, tracking.value, listOfNotNull(shipment.savedAt, tracking.savedAt).minOrNull())
        },
        events = realtime.events,
    )

    /**
     * Follows one shipment. A pushed position moves the marker at once. A pushed status, [refresh] or
     * [POLL] without either loads everything again. Ends with a [Problem] only if the first load fails.
     */
    fun follow(id: String, refresh: Flow<Unit>): Flow<TrackedShipment> = channelFlow {
        var latest = load(id)
        send(latest)
        val stale = Channel<Unit>(Channel.CONFLATED)
        launch { refresh.collect { stale.trySend(Unit) } }
        launch {
            events.collect { event ->
                if (event["shipment_id"] != id) return@collect
                val position = event.position()
                if (position == null) stale.trySend(Unit) else {
                    latest = latest.copy(tracking = latest.tracking?.copy(position = position))
                    send(latest)
                }
            }
        }
        while (true) {
            withTimeoutOrNull(POLL) { stale.receive() }
            try {
                latest = load(id)
                send(latest)
            } catch (problem: Problem) {
                // Keep showing what is known while the server cannot answer; anything else is final.
                if (!problem.offline && problem.code != "internal_error") throw problem
            }
        }
    }

    private fun LiveEvent.position(): Position? {
        if (type != "position") return null
        return Position(
            lat = this["lat"]?.toDoubleOrNull() ?: return null,
            lon = this["lon"]?.toDoubleOrNull() ?: return null,
            heading = this["heading"]?.toIntOrNull(),
            speed = this["speed_kmh"]?.toIntOrNull(),
            at = this["recorded_at"] ?: return null,
            source = this["source"] ?: return null,
        )
    }

    companion object {
        val POLL = 60.seconds
    }
}
