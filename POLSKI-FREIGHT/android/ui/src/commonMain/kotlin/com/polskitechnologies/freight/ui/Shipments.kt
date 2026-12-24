package com.polskitechnologies.freight.ui

import androidx.compose.foundation.layout.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.polskitechnologies.freight.core.Language
import com.polskitechnologies.freight.data.fields
import com.polskitechnologies.freight.domain.*
import com.polskitechnologies.freight.localisation.*
import com.polskitechnologies.freight.localisation.Res
import com.polskitechnologies.freight.maps.*
import com.polskitechnologies.freight.navigation.Route
import com.polskitechnologies.freight.tracking.ShipmentTracker
import com.polskitechnologies.freight.tracking.TrackedShipment
import kotlin.time.Instant
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.serialization.json.*

@Composable
fun ShipmentsScreen() {
    val app = LocalApp.current
    val f = LocalFormat.current
    var query by rememberSaveable { mutableStateOf("") }
    var status by rememberSaveable { mutableStateOf("") }
    var late by rememberSaveable { mutableStateOf(false) }
    Page(tr(Res.string.area_Shipments)) {
        FlowRow(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalArrangement = Arrangement.spacedBy(10.dp), itemVerticalAlignment = Alignment.Bottom) {
            TextInput(tr(Res.string.search_shipments), query, Modifier.width(280.dp)) { query = it }
            Select(tr(Res.string.status), options("status", Codes.Statuses), status, Modifier.width(210.dp), optional = true) { status = it }
            Check(tr(Res.string.only_delayed), late) { late = it }
        }
        val shipments = load(query, status, late, live = setOf("shipment_status")) {
            saved<List<Shipment>>("/shipments", "q" to query.trim(), "status" to status, "delayed" to late.takeIf { it }, "limit" to 100)
        }
        Loaded(shipments) { rows ->
            Table(
                rows,
                Col(tr(Res.string.shipment), 1.5f) { Stacked(it.lane(), it.reference) },
                Col(tr(Res.string.status), 1.2f) { ShipmentStatus(it.status, it.delayed) },
                textCol(tr(Res.string.cargo), 1.2f) { it.cargo },
                Col(tr(Res.string.vehicle), 1.2f) { Stacked(it.registration ?: tr(Res.string.unassigned), it.driverName) },
                textCol(tr(Res.string.collect_at)) { f.dateTime(it.collection) },
                textCol(tr(Res.string.delivery)) { f.dateTime(it.deliveredAt ?: it.eta ?: it.delivery) },
                textCol(tr(Res.string.price), .8f, end = true) { row -> row.price?.let { f.money(it, row.currency.orEmpty(), 0) } ?: "–" },
                empty = tr(Res.string.no_shipments),
            ) { app.navigator.open(Route.ShipmentDetails(it.id)) }
        }
    }
}

private enum class Step { Assign, Cancel, Upload, Customs, Dispute, Review, Invoice }

@Composable
fun ShipmentScreen(id: String) {
    val app = LocalApp.current
    val f = LocalFormat.current
    val refresh = remember { MutableSharedFlow<Unit>(extraBufferCapacity = 1) }
    val tracker = remember { ShipmentTracker(app.services.repository, app.services.realtime) }
    var tracked by remember(id) { mutableStateOf<TrackedShipment?>(null) }
    val first = rememberAction()
    var attempt by remember { mutableStateOf(0) }
    LaunchedEffect(id, attempt) { first.run { tracker.follow(id, refresh).collect { tracked = it } } }
    val reload: () -> Unit = { refresh.tryEmit(Unit) }

    val state = tracked
    if (state == null) {
        Page(tr(Res.string.shipment)) {
            Refusal(first)
            if (first.problem != null) ActionButton(tr(Res.string.retry)) { attempt++ }
        }
        return
    }
    val s = state.shipment
    val action = rememberAction()
    var step by remember { mutableStateOf<Step?>(null) }
    var next by remember { mutableStateOf<String?>(null) }
    val operates = app.me.can("shipments:status", "shipments:dispatch") && s.carrier?.id == app.me.companyId
    val over = s.status in setOf("completed", "cancelled")

    Page(s.lane(), s.reference, actions = {
        if (app.me.can("shipments:dispatch") && s.status in setOf("contract_accepted", "awaiting_collection") && s.carrier?.id == app.me.companyId)
            ActionButton(tr(if (s.vehicleId == null) Res.string.assign else Res.string.assign_short), if (s.vehicleId == null) Look.Primary else Look.Plain) { step = Step.Assign }
        if (operates) for ((i, status) in s.nextStatuses.sortedByDescending { Codes.Statuses.indexOf(it) }.withIndex()) ActionButton(tr(Res.string.set_status, code("status", status)), if (i == 0 && s.vehicleId != null) Look.Primary else Look.Plain) { action.problem = null; next = status }
    }) {
        state.savedAt?.let { Remark(tr(Res.string.offline_kept, f.dateTime(Instant.fromEpochMilliseconds(it).toString())), alert = true) }
        if (step == null && next == null) Refusal(action)
        Split(1.5f, 1f, left = {
            TrackingMap(s, state.tracking)
            Timeline(s)
        }, right = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                ShipmentStatus(s.status, s.delayed)
                Facts(
                    tr(if (s.deliveredAt == null) Res.string.eta else Res.string.delivered_on) to f.dateTime(s.deliveredAt ?: s.eta ?: s.delivery),
                    tr(Res.string.deliver_by) to f.dateTime(s.delivery),
                    tr(Res.string.collect_at) to f.dateTime(s.collection),
                    tr(Res.string.cargo) to "${s.cargo}, ${f.kilograms(s.weightKg)}",
                    tr(Res.string.vehicle) to (s.registration ?: tr(Res.string.unassigned)),
                    tr(Res.string.driver) to s.driverName,
                    tr(Res.string.shipper) to s.customer.name,
                    tr(Res.string.carrier) to s.carrier?.name,
                    tr(Res.string.price) to s.price?.let { f.money(it, s.currency.orEmpty()) },
                )
                Words(tr(Res.string.share_reference, s.reference), style = Type.Small)
            }
            Documents(s, action, reload) { step = Step.Upload }
            if (s.customsRequired || s.customs.isNotEmpty()) CustomsRecords(s, action, reload) { step = Step.Customs }
            Disputes(s, reload) { step = Step.Dispute }
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                if (app.me.can("finance:write") && s.carrier?.id == app.me.companyId && s.deliveredAt != null) ActionButton(tr(Res.string.issue_invoice)) { step = Step.Invoice }
                if (app.me.can("reviews:write") && s.status == "completed") if (s.reviewed) Tag(tr(Res.string.rated)) else ActionButton(tr(Res.string.rate_partner)) { step = Step.Review }
                if (!over && s.status in setOf("contract_accepted", "awaiting_collection") && app.me.can("offers:award", "shipments:dispatch")) ActionButton(tr(Res.string.cancel_shipment), Look.Danger) { step = Step.Cancel }
            }
        })
    }

    val path = "/shipments/$id"
    val close = { step = null }
    val submit: suspend (JsonObject, suspend (JsonObject) -> Unit) -> Unit = { body, send -> send(body); reload() }
    when (step) {
        Step.Assign -> AssignDialog(s, close, reload)
        Step.Upload -> UploadDialog(s, close, reload)
        Step.Cancel -> FormDialog(tr(Res.string.cancel_shipment), tr(Res.string.cancel_shipment), listOf(Field("reason", Res.string.reason, Input.Block)), close, danger = true) { submit(it) { b -> app.api.post<Shipment>("$path/cancel", b) } }
        Step.Customs -> FormDialog(
            tr(Res.string.add_customs), tr(Res.string.save),
            listOf(
                Field("procedure", Res.string.type, Input.Pick, "export", options("procedure", listOf("export", "import", "transit"))),
                Field("broker_name", Res.string.broker, required = false),
                Field("hs_code", Res.string.hs_code, required = false),
                Field("goods_value", Res.string.goods_value, Input.Decimal, required = false),
                Field("currency", Res.string.currency, Input.Pick, "EUR", Codes.Currencies),
                Field("office_of_departure", Res.string.office_from, required = false),
                Field("office_of_destination", Res.string.office_to, required = false),
            ), close,
        ) { submit(it) { b -> app.api.post<Customs>("$path/customs", b) } }
        Step.Dispute -> FormDialog(
            tr(Res.string.open_dispute), tr(Res.string.send),
            listOf(
                Field("category", Res.string.category, Input.Pick, options = options("dispute", listOf("damage", "loss", "delay", "payment", "documentation", "other"))),
                Field("description", Res.string.dispute_description, Input.Block),
                Field("claimed_amount", Res.string.claimed_amount, Input.Decimal, required = false),
                Field("currency", Res.string.currency, Input.Pick, s.currency ?: "EUR", Codes.Currencies),
            ), close,
        ) { submit(it) { b -> app.api.post<Dispute>("$path/disputes", b) } }
        Step.Review -> {
            val marks = (5 downTo 1).map { Option("$it", "$it") }
            FormDialog(
                tr(Res.string.rate_partner), tr(Res.string.send),
                listOf(
                    Field("reliability", Res.string.rate_reliability, Input.Pick, options = marks),
                    Field("punctuality", Res.string.rate_punctuality, Input.Pick, options = marks),
                    Field("communication", Res.string.rate_communication, Input.Pick, options = marks),
                    Field("documentation", Res.string.rate_documentation, Input.Pick, options = marks),
                    Field("payment", Res.string.rate_payment, Input.Pick, options = marks, required = false),
                    Field("damage_reported", Res.string.rate_damage, Input.Flag),
                    Field("comment", Res.string.comment, Input.Block, required = false),
                ), close, tr(Res.string.rate_note),
            ) { submit(it) { b -> app.api.post<Unit>("$path/review", b) } }
        }
        Step.Invoice -> {
            val done = tr(Res.string.saved_toast)
            Confirm(tr(Res.string.issue_invoice) + "?", "${s.customer.name}, ${s.price?.let { f.money(it, s.currency.orEmpty()) }.orEmpty()}. ${tr(Res.string.vat_note)}", tr(Res.string.issue_invoice), action, onDismiss = close) {
                action.run {
                    app.api.post<Invoice>("/finance/invoices", fields("shipment_id" to id))
                    app.say(done)
                    close()
                }
            }
        }
        null -> Unit
    }
    next?.let { status ->
        Confirm(tr(Res.string.status_question), tr(Res.string.set_status, code("status", status)), tr(Res.string.change_status), action, onDismiss = { next = null }) {
            action.run {
                app.services.repository.report(id, status)
                next = null
                reload()
            }
        }
    }
}

@Composable
private fun TrackingMap(s: Shipment, tracking: Tracking?) {
    val app = LocalApp.current
    val f = LocalFormat.current
    val names = placeNames()
    val position = tracking?.position
    val planned = remember(tracking?.planned) { tracking?.planned.orEmpty().map { it.point } }
    val scene = remember(tracking, names) {
        Scene(
            listOfNotNull(
                Mark("origin", s.origin.point, Symbol.Collection), Mark("destination", s.destination.point, Symbol.Delivery),
                position?.let { Mark("vehicle", GeoPoint(it.lat, it.lon), Symbol.VehicleInTransit) },
            ),
            listOf(MapPath(planned, PathStyle.Planned), MapPath(tracking?.actual.orEmpty().map { it.point }, PathStyle.Travelled)),
            names,
        )
    }
    val ends = remember(s.id) { listOf(s.origin.point, s.destination.point) }
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        FreightMap(scene, null, {}, ends, app.tiles, Modifier.fillMaxWidth().height(if (LocalCompact.current) 260.dp else 360.dp))
        if (tracking == null) return@Column
        tracking.progress?.let { Meter(it) }
        if (position == null) Words(tr(Res.string.no_position), color = Palette.Steel)
        else Facts(
            tr(Res.string.last_position) to "${f.dateTime(position.at)} (${code("gps_source", position.source)})",
            tr(Res.string.position_approximate) to tr(Res.string.yes).takeIf { position.precision != "exact" },
            tr(Res.string.speed) to position.speed?.let { "$it\u00a0km/h" },
            tr(Res.string.remaining) to tracking.remainingKm?.let { f.kilometres(it) },
            tr(Res.string.progress) to tracking.progress?.let { f.percent(it) },
            tr(Res.string.delay_by) to tracking.delayMinutes?.takeIf { it > 0 }?.let { f.duration(it.toDouble()) },
        )
        if (tracking.offRoute) Remark(tr(Res.string.off_route, f.kilometres(tracking.deviationKm ?: 0.0)), alert = true)
        for (stop in tracking.stops) Remark("${tr(Res.string.stopped)}: ${f.dateTime(stop.from)}, ${f.duration(stop.minutes.toDouble())}", alert = true)
    }
}

@Composable
private fun Timeline(s: Shipment) = Section(tr(Res.string.timeline)) {
    val f = LocalFormat.current
    Column {
        for (event in s.events.asReversed()) {
            Row(Modifier.fillMaxWidth().padding(vertical = 7.dp), Arrangement.spacedBy(16.dp)) {
                Words(f.dateTime(event.at), Modifier.width(134.dp), Type.Small)
                Column {
                    Words(if (event.kind == "status") code("status", event.status) else code("event_kind", event.kind), style = Type.Strong)
                    event.data["kind"]?.jsonPrimitive?.contentOrNull?.let { Words(code("document", it), style = Type.Small) }
                    event.note?.let { Words(it, style = Type.Small) }
                }
            }
            Rule()
        }
    }
}

@Composable
private fun Documents(s: Shipment, action: Action, reload: () -> Unit, onUpload: () -> Unit) {
    val app = LocalApp.current
    val f = LocalFormat.current
    val writes = app.me.can("documents:write")
    Section(tr(Res.string.documents), actions = { if (writes) ActionButton(tr(Res.string.upload_document), onClick = onUpload) }) {
        val missing = s.documentsRequired - s.documents.filterNot { it.draft }.map { it.kind }.toSet()
        if (missing.isNotEmpty()) Words(tr(Res.string.documents_missing, missing.map { code("document", it) }.joinToString()), color = Palette.Steel)
        if (s.documents.isEmpty()) Words(tr(Res.string.no_documents), color = Palette.Steel)
        val opened = tr(Res.string.opened, "%f")
        for (document in s.documents) Row(Modifier.fillMaxWidth(), Arrangement.SpaceBetween, Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                LinkText(code("document", document.kind)) {
                    action.run {
                        app.platform.open(document.filename, "", app.api.download("/documents/${document.id}"))
                        app.say(opened.replace("%f", document.filename))
                    }
                }
                Words("${f.dateTime(document.at)} · ${f.number(document.size / 1024.0)}\u00a0kB", style = Type.Small)
            }
            if (document.draft) Tag(tr(Res.string.draft))
        }
        if (s.documents.any { it.draft }) Words(tr(Res.string.draft_note), style = Type.Small)
        if (writes) FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            ActionButton(tr(Res.string.draft_cmr), busy = action.busy) { action.run { app.api.post<TransportDocument>("/shipments/${s.id}/documents/cmr"); reload() } }
            val send = receiptAction(action, reload)
            ActionButton(tr(Res.string.send_ecmr), busy = action.busy) { send("/shipments/${s.id}/documents/ecmr") }
        }
    }
}

/** Calls an integration and reports its answer. Simulated integrations say so themselves. */
@Composable
fun receiptAction(action: Action, onDone: () -> Unit): (String) -> Unit {
    val app = LocalApp.current
    val polish = LocalFormat.current.language == Language.Polish
    return { path ->
        action.run {
            val receipt = app.api.post<Receipt>(path)
            app.say("${receipt.reference}: ${if (polish) receipt.messagePl else receipt.messageEn}")
            onDone()
        }
    }
}

@Composable
private fun CustomsRecords(s: Shipment, action: Action, reload: () -> Unit, onAdd: () -> Unit) {
    val app = LocalApp.current
    val writes = app.me.can("customs:write")
    var numbering by remember { mutableStateOf<Customs?>(null) }
    Section(tr(Res.string.customs), actions = { if (writes) ActionButton(tr(Res.string.add_customs), onClick = onAdd) }) {
        if (s.customs.isEmpty()) Words(tr(Res.string.customs_needed), color = Palette.Steel)
        val send = receiptAction(action, reload)
        for (record in s.customs) {
            Stacked("${code("procedure", record.procedure)} · ${code("customs_status", record.status)}", listOfNotNull(record.mrn?.let { "MRN $it" }, record.simulatedRef, record.hsCode?.let { "HS $it" }, record.broker).joinToString(" · "))
            if (writes && record.status != "released") FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                if (record.status in setOf("draft", "ready")) ActionButton(tr(Res.string.submit_customs), busy = action.busy) { send("/customs/${record.id}/submit") }
                if (record.mrn == null) ActionButton(tr(Res.string.enter_mrn)) { numbering = record }
            }
        }
    }
    numbering?.let { record ->
        FormDialog(tr(Res.string.enter_mrn), tr(Res.string.save), listOf(Field("mrn", Res.string.reference)), { numbering = null }) {
            app.api.post<Customs>("/customs/${record.id}/mrn", it)
            reload()
        }
    }
}

@Composable
private fun Disputes(s: Shipment, reload: () -> Unit, onOpen: () -> Unit) {
    val app = LocalApp.current
    val f = LocalFormat.current
    var proving by remember { mutableStateOf<Dispute?>(null) }
    val may = app.me.can("disputes:open") && s.status in setOf("collected", "in_transit", "at_border", "at_destination", "delivered", "awaiting_documentation", "completed")
    if (s.disputes.isEmpty() && !may) return
    Section(tr(Res.string.disputes), actions = { if (may) ActionButton(tr(Res.string.open_dispute), onClick = onOpen) }) {
        for (dispute in s.disputes) {
            Stacked(
                "${code("dispute", dispute.category)} · ${code("dispute_status", dispute.status)}",
                listOfNotNull(dispute.amount?.let { f.money(it, dispute.currency) }, f.dateTime(dispute.at)).joinToString(" · "),
            )
            Words(dispute.resolution ?: dispute.description)
            if (dispute.status != "resolved" && s.documents.isNotEmpty()) ActionButton(tr(Res.string.add_evidence)) { proving = dispute }
        }
    }
    proving?.let { dispute ->
        FormDialog(
            tr(Res.string.add_evidence), tr(Res.string.send),
            listOf(
                Field("document_id", Res.string.document_kind, Input.Pick, options = s.documents.map { Option(it.id, "${code("document", it.kind)} · ${it.filename}") }),
                Field("note", Res.string.note, Input.Block, required = false),
            ), { proving = null },
        ) {
            app.api.post<Unit>("/disputes/${dispute.id}/evidence", it)
            reload()
        }
    }
}

@Composable
private fun AssignDialog(s: Shipment, onDismiss: () -> Unit, reload: () -> Unit) {
    val app = LocalApp.current
    val fleet = load { saved<List<Vehicle>>("/fleet/vehicles") }.value ?: return
    val drivers = load { saved<List<DriverProfile>>("/drivers") }.value ?: return
    val f = LocalFormat.current
    FormDialog(
        tr(Res.string.assign), tr(Res.string.assign_short),
        listOf(
            Field("vehicle_id", Res.string.vehicle, Input.Pick, s.vehicleId.orEmpty(), fleet.filter { it.status !in setOf("maintenance", "inactive") }.map { v ->
                Option(v.id, "${v.registration} · ${code("vehicle", v.type)}" + (v.shipment?.let { " · $it" } ?: ""))
            }),
            Field("driver_id", Res.string.driver, Input.Pick, options = drivers.filter { it.active }.map { d ->
                Option(d.id, d.name + (d.compliance?.let { " · ${tr(Res.string.left_today)} ${f.number(it.leftToday, 1)}\u00a0h" } ?: ""))
            }),
        ), onDismiss,
    ) {
        app.api.post<Shipment>("/shipments/${s.id}/assign", it)
        reload()
    }
}

@Composable
fun UploadDialog(s: Shipment, onDismiss: () -> Unit, reload: () -> Unit, preset: String = "") {
    val app = LocalApp.current
    var kind by remember { mutableStateOf(preset) }
    var file by remember { mutableStateOf<PickedFile?>(null) }
    val action = rememberAction()
    Popup(tr(Res.string.upload_document), onDismiss, wide = false) {
        Select(tr(Res.string.document_kind), options("document", listOf("cmr", "pod", "commercial_invoice", "packing_list", "certificate_of_origin", "export_declaration", "import_declaration", "transit_declaration", "adr_document", "insurance", "carrier_invoice", "evidence", "other")), kind) { kind = it }
        Row(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.CenterVertically) {
            ActionButton(tr(Res.string.choose_file), busy = action.busy && file == null) { action.run { app.platform.pickFile()?.let { file = it } } }
            Words(file?.name ?: "PDF, JPG, PNG", Modifier.weight(1f), color = Palette.Steel, maxLines = 1)
        }
        Refusal(action)
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            ActionButton(tr(Res.string.send), Look.Primary, action.busy && file != null, kind.isNotEmpty() && file != null) {
                action.run {
                    app.api.upload<TransportDocument>("/shipments/${s.id}/documents", file!!.name, file!!.content, mapOf("kind" to kind))
                    reload()
                    onDismiss()
                }
            }
            ActionButton(tr(Res.string.cancel), onClick = onDismiss)
        }
    }
}
