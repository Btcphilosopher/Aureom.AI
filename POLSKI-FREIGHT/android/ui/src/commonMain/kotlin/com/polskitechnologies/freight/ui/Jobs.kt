package com.polskitechnologies.freight.ui

import androidx.compose.foundation.border
import androidx.compose.foundation.layout.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.polskitechnologies.freight.domain.*
import com.polskitechnologies.freight.localisation.*
import com.polskitechnologies.freight.localisation.Res
import com.polskitechnologies.freight.navigation.Route

/** A driver's work: what to do next, in large buttons, also without a connection. */
@Composable
fun JobsScreen() {
    val app = LocalApp.current
    val jobs = load(live = setOf("shipment_status")) { saved<List<Shipment>>("/shipments", "limit" to 50) }
    val waiting by app.services.repository.waiting.collectAsState(emptyList())
    Page(tr(Res.string.area_Jobs)) {
        if (waiting.isNotEmpty()) Remark(tr(Res.string.queued_count, waiting.size))
        Loaded(jobs) { all ->
            val (finished, current) = all.partition { it.status in setOf("completed", "cancelled") }
            if (current.isEmpty()) Words(tr(Res.string.no_jobs), color = Palette.Steel)
            // An own queued report counts as done here, so that the next step is offered while still offline.
            for (job in current.sortedBy { it.collection }) Job(job, waiting.lastOrNull { it.shipmentId == job.id }?.status) { jobs.reload() }
            if (finished.isNotEmpty()) Section(tr(Res.string.finished_jobs)) {
                Table(
                    finished,
                    Col(tr(Res.string.shipment), 1.6f) { Stacked(it.lane(), it.reference) },
                    Col(tr(Res.string.status)) { ShipmentStatus(it.status) },
                    textCol(tr(Res.string.date)) { row -> LocalFormat.current.dateTime(row.deliveredAt ?: row.delivery) },
                ) { app.navigator.open(Route.ShipmentDetails(it.id, Area.Jobs)) }
            }
        }
    }
}

/** What a driver reports next in the normal course of a job. */
fun nextReport(status: String, international: Boolean): List<String> = when (status) {
    "awaiting_collection" -> listOf("collected")
    "collected" -> listOf("in_transit")
    "in_transit" -> if (international) listOf("at_destination", "at_border") else listOf("at_destination")
    "at_border" -> listOf("in_transit")
    "at_destination" -> listOf("delivered")
    else -> emptyList()
}

@Composable
private fun Job(job: Shipment, queued: String?, reload: () -> Unit) {
    val app = LocalApp.current
    val f = LocalFormat.current
    val action = rememberAction()
    var proving by remember { mutableStateOf(false) }
    val status = queued ?: job.status
    val offline = tr(Res.string.queued)
    val target = if (status in setOf("contract_accepted", "awaiting_collection")) job.origin else job.destination
    Column(Modifier.fillMaxWidth().widthIn(max = 720.dp).border(1.dp, Palette.Outline, Corner).padding(18.dp), Arrangement.spacedBy(12.dp)) {
        ShipmentStatus(status, job.delayed)
        Words(job.lane(), style = Type.Title)
        Facts(
            tr(Res.string.collect_at) to f.dateTime(job.collection),
            tr(Res.string.deliver_by) to f.dateTime(job.delivery),
            tr(Res.string.cargo) to "${job.cargo}, ${f.kilograms(job.weightKg)}",
            tr(Res.string.vehicle) to job.registration,
            tr(Res.string.reference) to job.reference,
        )
        Refusal(action)
        nextReport(status, job.origin.country != job.destination.country).forEachIndexed { i, next ->
            ActionButton(tr(Res.string.set_status, code("status", next)), if (i == 0) Look.Primary else Look.Plain, action.busy, modifier = Modifier.fillMaxWidth().heightIn(min = 52.dp)) {
                action.run {
                    if (app.services.repository.report(job.id, next) == null) app.say(offline)
                    reload()
                }
            }
        }
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            // The papers are all that is left to do after unloading.
            val unloaded = status in setOf("delivered", "awaiting_documentation")
            if (unloaded) ActionButton(tr(Res.string.photo_pod), Look.Primary) { proving = true }
            else ActionButton(tr(Res.string.open_navigation)) { app.platform.navigateTo(target.lat, target.lon) }
            if (!unloaded) ActionButton(tr(Res.string.photo_pod)) { proving = true }
            ActionButton(tr(Res.string.details)) { app.navigator.open(Route.ShipmentDetails(job.id, Area.Jobs)) }
        }
    }
    if (proving) UploadDialog(job, { proving = false }, reload, "pod")
}
