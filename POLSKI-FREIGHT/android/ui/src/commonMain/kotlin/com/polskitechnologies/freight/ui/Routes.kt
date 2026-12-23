package com.polskitechnologies.freight.ui

import androidx.compose.foundation.layout.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.polskitechnologies.freight.data.fields
import com.polskitechnologies.freight.domain.*
import com.polskitechnologies.freight.localisation.*
import com.polskitechnologies.freight.localisation.Res
import com.polskitechnologies.freight.maps.*
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonPrimitive

private class Visit(val place: String = "", val delivers: Boolean = true, val weight: String = "1000")

@Composable
fun RoutesScreen() {
    val app = LocalApp.current
    val f = LocalFormat.current
    val byName = { polish: String -> app.places.firstOrNull { it.namePl == polish }?.id.orEmpty() }
    var stops by remember { mutableStateOf(listOf(Visit(byName("Warszawa")), Visit(byName("Berlin")))) }
    var round by rememberSaveable { mutableStateOf(false) }
    var vehicle by rememberSaveable { mutableStateOf("") }
    var plan by remember { mutableStateOf<RoutePlan?>(null) }
    var chosen by remember { mutableStateOf("cheapest") }
    var tour by remember { mutableStateOf<Tour?>(null) }
    val action = rememberAction()
    val fleet = if (app.me.can("fleet:read")) load { saved<List<Vehicle>>("/fleet/vehicles") }.value.orEmpty() else emptyList()
    val places = placeOptions()
    val picked = stops.filter { it.place.isNotEmpty() }
    val change = { next: List<Visit> -> stops = next; plan = null; tour = null }

    val calculate = {
        action.run {
            plan = app.api.post<RoutePlan>("/routes/plan", fields("location_ids" to JsonArray(picked.map { JsonPrimitive(it.place) }), "round_trip" to round, "vehicle_id" to vehicle.ifEmpty { null }))
        }
    }
    val optimise = {
        action.run {
            val start = picked.first()
            val result = app.api.post<Tour>("/routes/optimise", fields(
                "start_id" to start.place, "round_trip" to round, "vehicle_id" to vehicle.ifEmpty { null },
                "stops" to JsonArray(picked.drop(1).map { fields("location_id" to it.place, "action" to if (it.delivers) "deliver" else "collect", "weight_kg" to (f.parse(it.weight) ?: 0.0)) }),
            ))
            stops = listOf(start) + result.visits.map { picked[it.stop + 1] }
            tour = result
            plan = app.api.post<RoutePlan>("/routes/plan", fields("location_ids" to JsonArray(stops.map { JsonPrimitive(it.place) }), "round_trip" to round, "vehicle_id" to vehicle.ifEmpty { null }))
        }
    }

    Page(tr(Res.string.area_Routes)) {
        Split(1f, 1.5f, left = {
            Section(tr(Res.string.stops)) {
                stops.forEachIndexed { i, stop ->
                    val replace = { next: Visit -> change(stops.toMutableList().also { it[i] = next }) }
                    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        Row(verticalAlignment = Alignment.Bottom, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            Select(if (i == 0) tr(Res.string.start) else "$i.", places, stop.place, Modifier.weight(1f)) { replace(Visit(it, stop.delivers, stop.weight)) }
                            if (stops.size > 2) IconButton(Glyph.Close, tr(Res.string.remove), Palette.Steel) { change(stops.filterIndexed { n, _ -> n != i }) }
                        }
                        if (i > 0 && stops.size > 2) Row(verticalAlignment = Alignment.Bottom, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                            Select(tr(Res.string.action), options("stop", listOf("deliver", "collect")), if (stop.delivers) "deliver" else "collect", Modifier.weight(1f)) { replace(Visit(stop.place, it == "deliver", stop.weight)) }
                            TextInput(tr(Res.string.weight_kg), stop.weight, Modifier.weight(1f)) { replace(Visit(stop.place, stop.delivers, it)) }
                        }
                    }
                }
                if (stops.size < 12) LinkText(tr(Res.string.add_stop)) { change(stops + Visit()) }
                Check(tr(Res.string.round_trip), round) { round = it; plan = null; tour = null }
                if (fleet.isNotEmpty()) Select(tr(Res.string.vehicle_for_route) + " (${tr(Res.string.standard_truck)})", fleet.map { Option(it.id, "${it.registration} · ${code("vehicle", it.type)}") }, vehicle, optional = true) { vehicle = it; plan = null }
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    ActionButton(tr(Res.string.plan_route), Look.Primary, action.busy, picked.size > 1, onClick = calculate)
                    if (picked.size > 3) ActionButton(tr(Res.string.optimise_order), busy = action.busy, onClick = optimise)
                }
                if (picked.size < 2) Words(tr(Res.string.stops_need), color = Palette.Steel)
                Refusal(action)
                Words(tr(Res.string.route_note), style = Type.Small)
            }
        }, right = {
            val option = plan?.options?.firstOrNull { it.objective == chosen }
            val scene = remember(option, picked) {
                val at = picked.mapNotNull { visit -> app.places.firstOrNull { it.id == visit.place } }
                Scene(
                    at.mapIndexed { i, place -> Mark("$i", place.point, if (i == 0) Symbol.Collection else Symbol.Delivery) },
                    listOfNotNull(option?.let { MapPath(it.path.map { p -> GeoPoint(p.lat, p.lon) }, PathStyle.Route) }),
                )
            }
            val names = placeNames()
            FreightMap(scene.copy(names = names), null, {}, scene.marks.map { it.at }, app.tiles, Modifier.fillMaxWidth().height(380.dp))
            tour?.let { if (it.requestedKm - it.km > 1) Remark(tr(Res.string.saved_km, f.kilometres(it.requestedKm - it.km))) }
            plan?.let { result ->
                Table(
                    result.options,
                    Col(tr(Res.string.objective), 1.1f) { Words(code("objective", it.objective), style = if (it.objective == chosen) Type.Strong else Type.Body, color = if (it.objective == chosen) Palette.Navy else Palette.Blue) },
                    textCol(tr(Res.string.distance), end = true) { f.kilometres(it.km) },
                    textCol(tr(Res.string.driving_time_total), end = true) { f.duration(it.drivingMinutes) },
                    textCol(tr(Res.string.total_time), 1.1f, end = true) { f.duration(it.totalMinutes) },
                    textCol(tr(Res.string.tolls), .9f, end = true) { f.money(it.toll, "EUR", 0) },
                    textCol(tr(Res.string.transport_cost), end = true) { f.money(it.cost, "EUR", 0) },
                ) { chosen = it.objective }
                if (result.options.map { it.km to it.roads }.distinct().size == 1) Words(tr(Res.string.same_everywhere), color = Palette.Steel)
                option?.let { Facts(tr(Res.string.roads) to it.roads.joinToString(" → ")) }
            }
        })
    }
}
