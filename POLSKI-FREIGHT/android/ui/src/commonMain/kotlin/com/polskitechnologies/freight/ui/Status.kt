package com.polskitechnologies.freight.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.runtime.Composable
import androidx.compose.ui.unit.dp
import com.polskitechnologies.freight.domain.CompanyRef
import com.polskitechnologies.freight.domain.Place
import com.polskitechnologies.freight.domain.Shipment
import com.polskitechnologies.freight.localisation.Res
import com.polskitechnologies.freight.localisation.code
import com.polskitechnologies.freight.localisation.delayed
import com.polskitechnologies.freight.maps.GeoPoint

/** The codes the server knows, in the order they are offered. */
object Codes {
    val Statuses = listOf("contract_accepted", "awaiting_collection", "collected", "in_transit", "at_border", "at_destination", "delivered", "awaiting_documentation", "completed", "disputed", "cancelled")
    val Vehicles = listOf("curtainsider", "refrigerated", "flatbed", "tanker", "box_truck", "van", "container", "specialised")
    val Equipment = listOf("tail_lift", "adr", "gps", "coil_well", "straps", "pallet_exchange", "forklift", "gdp", "atp")
    val Handling = listOf("tail_lift", "side_loading", "rear_loading", "crane", "forklift_on_site", "ramp", "straps", "time_slot", "driver_assist")
    val AdrClasses = listOf("1", "2", "3", "4.1", "4.2", "4.3", "5.1", "5.2", "6.1", "6.2", "7", "8", "9")
    val Pricing = listOf("fixed", "per_km", "per_tonne", "per_pallet", "per_cbm", "contract", "spot", "negotiated")
    val UnitPricing = setOf("per_km", "per_tonne", "per_pallet", "per_cbm")
    val Countries = listOf("PL", "DE", "CZ", "SK", "NL", "BE", "FR", "IT", "AT", "LT", "LV", "EE", "SE", "DK", "GB", "UA")
    val Currencies = listOf("PLN", "EUR", "GBP", "USD", "CZK", "SEK").map { Option(it, it) }
}

@Composable
fun ShipmentStatus(status: String, late: Boolean = false) = FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
    Tag(
        code("status", status),
        when (status) {
            "collected", "in_transit", "at_border", "at_destination" -> Tone.Active
            "delivered", "completed" -> Tone.Done
            "disputed", "cancelled" -> Tone.Alert
            else -> Tone.Neutral
        },
    )
    if (late) Tag(tr(Res.string.delayed), Tone.Alert)
}

@Composable
fun lane(from: Place, to: Place) = "${from.name} → ${to.name}"

@Composable
fun Shipment.lane() = lane(origin, destination)

fun countries(from: Place, to: Place) = "${from.country} → ${to.country}"

val Place.point get() = GeoPoint(lat, lon)

@Composable
fun CompanyRef.standing(): String = listOf(city, code("verification", verification)).joinToString(" · ")

/** The API writes points as [latitude, longitude]. */
val List<Double>.point get() = GeoPoint(this[0], this[1])
