package com.polskitechnologies.freight.ui

import androidx.compose.foundation.layout.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.polskitechnologies.freight.domain.*
import com.polskitechnologies.freight.localisation.*
import com.polskitechnologies.freight.localisation.Res
import com.polskitechnologies.freight.navigation.Route
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

@Composable
fun FleetScreen() {
    val app = LocalApp.current
    val f = LocalFormat.current
    var usage by rememberSaveable { mutableStateOf(false) }
    var adding by remember { mutableStateOf(false) }
    val fleet = load(live = setOf("shipment_status")) { saved<List<Vehicle>>("/fleet/vehicles") }
    Page(tr(Res.string.area_Fleet), actions = { if (app.me.can("fleet:write")) ActionButton(tr(Res.string.add_vehicle), Look.Primary) { adding = true } }) {
        Tabs(listOf(false to tr(Res.string.vehicles), true to tr(Res.string.utilisation)), usage) { usage = it }
        if (usage) UtilisationView() else Loaded(fleet) { rows ->
            Table(
                rows,
                Col(tr(Res.string.registration), 1.1f) { Stacked(it.registration, "${it.manufacturer} ${it.model}, ${it.year}") },
                textCol(tr(Res.string.type)) { code("vehicle", it.type) },
                Col(tr(Res.string.status), 1.2f) { Stacked(code("vehicle_status", it.status), it.shipment) },
                textCol(tr(Res.string.capacity), .9f, end = true) { f.kilograms(it.capacityKg) },
                textCol(tr(Res.string.assigned_driver), 1.1f) { it.driverName ?: "–" },
                textCol(tr(Res.string.inspected_until), .9f) { f.date(it.inspectedUntil) },
                Col("", 1.3f) { v -> FlowRow(horizontalArrangement = Arrangement.spacedBy(4.dp), verticalArrangement = Arrangement.spacedBy(3.dp)) { for (alert in v.alerts) Tag(code("vehicle_alert", alert), Tone.Alert) } },
                empty = tr(Res.string.no_fleet),
            ) { app.navigator.open(Route.VehicleDetails(it.id)) }
        }
    }
    if (adding) VehicleForm(null, { adding = false }) { fleet.reload() }
}

@Composable
private fun UtilisationView() {
    val f = LocalFormat.current
    var days by rememberSaveable { mutableStateOf("30") }
    Switcher(listOf("7", "30", "90").map { Option(it, tr(Res.string.period_days, it)) }, days) { days = it }
    Loaded(load(days) { saved<UtilisationReport>("/fleet/utilisation", "days" to days) }) { report ->
        val revenue = report.vehicles.sumOf { it.revenue }
        Figures(
            tr(Res.string.fleet_utilisation) to f.percent(report.fleet),
            tr(Res.string.revenue) to f.money(revenue, report.currency, 0),
            tr(Res.string.contribution) to f.money(report.vehicles.sumOf { it.contribution }, report.currency, 0),
        )
        Table(
            report.vehicles.sortedByDescending { it.revenue },
            Col(tr(Res.string.vehicle), 1.2f) { Stacked(it.registration, code("vehicle", it.type)) },
            Col(tr(Res.string.utilisation), 1.1f) { Column { Words(f.percent(it.utilisation)); Meter(it.utilisation) } },
            textCol(tr(Res.string.weight_utilisation), end = true) { v -> v.weightUtilisation?.let { f.percent(it) } ?: "–" },
            textCol(tr(Res.string.trips), .5f, end = true) { f.number(it.trips) },
            textCol(tr(Res.string.loaded_km), .9f, end = true) { f.kilometres(it.loadedKm) },
            textCol(tr(Res.string.revenue), end = true) { f.money(it.revenue, report.currency, 0) },
            textCol(tr(Res.string.direct_costs), end = true) { f.money(it.directCosts, report.currency, 0) },
            textCol(tr(Res.string.running_costs), end = true) { f.money(it.estimatedCosts, report.currency, 0) },
            textCol(tr(Res.string.contribution), end = true) { f.money(it.contribution, report.currency, 0) },
        )
        Words(tr(Res.string.contribution_note), style = Type.Small)
    }
}

@Composable
fun VehicleScreen(id: String) {
    val app = LocalApp.current
    val f = LocalFormat.current
    val fleet = load(id) { saved<List<Vehicle>>("/fleet/vehicles") }
    val service = load(id, "service") { saved<List<Maintenance>>("/fleet/vehicles/$id/maintenance") }
    var editing by remember { mutableStateOf(false) }
    var planning by remember { mutableStateOf(false) }
    var finishing by remember { mutableStateOf<Maintenance?>(null) }
    val writes = app.me.can("fleet:write")
    Loaded(fleet) { all ->
        val v = all.firstOrNull { it.id == id } ?: return@Loaded
        Page(v.registration, "${v.manufacturer} ${v.model} · ${code("vehicle_status", v.status)}", actions = { if (writes) ActionButton(tr(Res.string.edit)) { editing = true } }) {
            for (alert in v.alerts) Remark(code("vehicle_alert", alert), alert = true)
            Split(left = {
                Section(tr(Res.string.technical_data)) {
                    Facts(
                        tr(Res.string.type) to code("vehicle", v.type),
                        tr(Res.string.vin) to v.vin,
                        tr(Res.string.capacity) to f.kilograms(v.capacityKg),
                        tr(Res.string.volume) to f.number(v.volume, 1) + "\u00a0m³",
                        tr(Res.string.pallet_places) to f.number(v.palletPlaces),
                        tr(Res.string.gross_weight) to f.number(v.grossWeight, 1),
                        tr(Res.string.height_m) to f.number(v.height, 2),
                        tr(Res.string.euro_class) to "Euro ${v.euroClass}",
                        tr(Res.string.fuel) to code("fuel_type", v.fuel),
                        tr(Res.string.consumption) to f.number(v.consumption, 1),
                        tr(Res.string.mileage) to f.number(v.mileage),
                        tr(Res.string.running_cost) to f.number(v.runningCost, 2),
                        tr(Res.string.equipment) to v.equipment.map { code("equipment", it) }.joinToString(),
                    )
                }
            }, right = {
                Facts(
                    tr(Res.string.assigned_driver) to v.driverName,
                    tr(Res.string.current_shipment) to v.shipment,
                    tr(Res.string.vehicle_policy) to v.insurancePolicy,
                    tr(Res.string.insured_until) to f.date(v.insuredUntil),
                    tr(Res.string.inspected_until) to f.date(v.inspectedUntil),
                    tr(Res.string.gps_device) to v.gpsDevice,
                )
                Section(tr(Res.string.maintenance), actions = { if (writes) ActionButton(tr(Res.string.add_maintenance)) { planning = true } }) {
                    Loaded(service) { rows ->
                        Table(
                            rows,
                            Col(tr(Res.string.maintenance_kind), 1.4f) { Stacked(it.kind, f.date(it.scheduledOn)) },
                            Col(tr(Res.string.completed_on), 1.3f) { m -> if (m.completedOn != null) Words(f.date(m.completedOn!!)) else if (writes) ActionButton(tr(Res.string.mark_done)) { finishing = m } },
                            textCol(tr(Res.string.cost), .8f, end = true) { m -> m.cost?.let { f.money(it, m.currency) } ?: "–" },
                        )
                    }
                }
            })
        }
        if (editing) VehicleForm(v, { editing = false }) { fleet.reload() }
        if (planning) FormDialog(
            tr(Res.string.add_maintenance), tr(Res.string.save),
            listOf(Field("kind", Res.string.maintenance_kind), Field("scheduled_on", Res.string.scheduled_on, Input.Day, f.today(14))), { planning = false },
        ) {
            app.api.post<Maintenance>("/fleet/vehicles/$id/maintenance", it)
            service.reload()
            fleet.reload()
        }
        finishing?.let { m ->
            FormDialog(
                tr(Res.string.mark_done), tr(Res.string.save),
                listOf(
                    Field("completed_on", Res.string.completed_on, Input.Day, f.today()),
                    Field("cost", Res.string.cost, Input.Decimal, required = false, hint = m.currency),
                    Field("mileage_km", Res.string.mileage, Input.Whole, f.number(v.mileage), required = false),
                ), { finishing = null },
            ) {
                app.api.post<Maintenance>("/fleet/maintenance/${m.id}/complete", it)
                service.reload()
                fleet.reload()
            }
        }
    }
}

@Composable
private fun VehicleForm(v: Vehicle?, onDismiss: () -> Unit, onDone: () -> Unit) {
    val app = LocalApp.current
    val f = LocalFormat.current
    val drivers = load { saved<List<DriverProfile>>("/drivers") }.value ?: return
    val chilled = { values: Map<String, String> -> values["type"] == "refrigerated" }
    FormDialog(
        v?.registration ?: tr(Res.string.add_vehicle), tr(Res.string.save),
        listOf(
            Field("registration", Res.string.registration, initial = v?.registration.orEmpty()),
            Field("country", Res.string.country, Input.Pick, v?.country ?: "PL", options("country", Codes.Countries)),
            Field("type", Res.string.type, Input.Pick, v?.type.orEmpty(), options("vehicle", Codes.Vehicles)),
            Field("vin", Res.string.vin, initial = v?.vin.orEmpty()),
            Field("manufacturer", Res.string.manufacturer, initial = v?.manufacturer.orEmpty()),
            Field("model", Res.string.model, initial = v?.model.orEmpty()),
            Field("year", Res.string.year, Input.Whole, v?.year?.toString().orEmpty()),
            Field("capacity_kg", Res.string.capacity_kg, Input.Whole, v?.capacityKg?.let { f.number(it) }.orEmpty()),
            Field("volume_m3", Res.string.volume_m3, Input.Decimal, v?.volume?.let { f.number(it, 1) }.orEmpty()),
            Field("pallet_places", Res.string.pallet_places, Input.Whole, "${v?.palletPlaces ?: 0}"),
            Field("gross_weight_t", Res.string.gross_weight, Input.Decimal, f.number(v?.grossWeight ?: 40.0, 1)),
            Field("height_m", Res.string.height_m, Input.Decimal, f.number(v?.height ?: 4.0, 2)),
            Field("euro_class", Res.string.euro_class, Input.Pick, "${v?.euroClass ?: 6}", (0..7).map { Option("$it", "Euro $it") }),
            Field("fuel", Res.string.fuel, Input.Pick, v?.fuel ?: "diesel", options("fuel_type", listOf("diesel", "lng", "cng", "electric", "hvo"))),
            Field("consumption_l_100km", Res.string.consumption, Input.Decimal, v?.consumption?.let { f.number(it, 1) }.orEmpty()),
            Field("mileage_km", Res.string.mileage, Input.Whole, v?.mileage?.let { f.number(it) } ?: "0"),
            Field("running_cost_eur_km", Res.string.running_cost, Input.Decimal, f.number(v?.runningCost ?: 0.28, 2)),
            Field("temp_min_c", Res.string.temp_min, Input.Decimal, v?.tempMin?.let { f.number(it, 1) }.orEmpty(), required = false, shownWhen = chilled),
            Field("temp_max_c", Res.string.temp_max, Input.Decimal, v?.tempMax?.let { f.number(it, 1) }.orEmpty(), required = false, shownWhen = chilled),
            Field("equipment", Res.string.equipment, Input.Many, v?.equipment?.joinToString(",").orEmpty(), options("equipment", Codes.Equipment)),
            Field("insurance_policy", Res.string.vehicle_policy, initial = v?.insurancePolicy.orEmpty()),
            Field("insurance_valid_until", Res.string.insured_until, Input.Day, v?.insuredUntil.orEmpty()),
            Field("inspection_valid_until", Res.string.inspected_until, Input.Day, v?.inspectedUntil.orEmpty()),
            Field("gps_device_ref", Res.string.gps_device, initial = v?.gpsDevice.orEmpty(), required = false),
            Field("driver_id", Res.string.assigned_driver, Input.Pick, v?.driverId.orEmpty(), drivers.map { Option(it.id, it.name) }, required = false),
            Field("status", Res.string.status, Input.Pick, v?.status?.takeIf { it != "in_transit" } ?: "available", options("vehicle_status", listOf("available", "maintenance", "inactive")), shownWhen = { v?.status != "in_transit" }),
        ),
        onDismiss, clearing = true,
    ) {
        if (v == null) app.api.post<Vehicle>("/fleet/vehicles", it) else app.api.put<Vehicle>("/fleet/vehicles/${v.id}", it)
        onDone()
    }
}

@Composable
fun DriversScreen() {
    val app = LocalApp.current
    val f = LocalFormat.current
    var adding by remember { mutableStateOf(false) }
    val drivers = load(live = setOf("shipment_status")) { saved<List<DriverProfile>>("/drivers") }
    Page(tr(Res.string.area_Drivers), actions = { if (app.me.can("drivers:write")) ActionButton(tr(Res.string.add_driver), Look.Primary) { adding = true } }) {
        Loaded(drivers) { rows ->
            Table(
                rows,
                Col(tr(Res.string.driver), 1.3f) { Stacked(it.name, it.phone) },
                Col(tr(Res.string.status), 1.1f) { Stacked(tr(if (it.available) Res.string.available else Res.string.busy), it.shipment) },
                textCol(tr(Res.string.vehicle), .9f) { it.registration ?: "–" },
                textCol(tr(Res.string.licence_categories), .8f) { it.categories.joinToString() },
                Col(tr(Res.string.left_today), .9f) { row -> row.compliance?.let { Column { Words(tr(Res.string.hours, f.number(it.leftToday, 1))); Meter(it.leftToday / 9) } } },
                textCol(tr(Res.string.on_time), .8f, end = true) { row -> row.onTime?.let { f.percent(it) } ?: "–" },
                Col("", 1.1f) { row -> row.compliance?.findings?.lastOrNull()?.let { Tag(code("finding", it.code), if (it.severity == "infringement") Tone.Alert else Tone.Neutral) } },
            ) { app.navigator.open(Route.DriverDetails(it.id)) }
        }
        Words(tr(Res.string.duty_note), style = Type.Small)
    }
    if (adding) DriverForm(null, { adding = false }) { drivers.reload() }
}

@Composable
fun DriverScreen(id: String) {
    val app = LocalApp.current
    val f = LocalFormat.current
    val drivers = load(id) { saved<List<DriverProfile>>("/drivers") }
    val duty = load(id, "duty") { saved<List<Duty>>("/drivers/$id/duty") }
    var editing by remember { mutableStateOf(false) }
    var certifying by remember { mutableStateOf(false) }
    var recording by remember { mutableStateOf(false) }
    var correcting by remember { mutableStateOf<Duty?>(null) }
    val writes = app.me.can("drivers:write")
    Loaded(drivers) { all ->
        val d = all.firstOrNull { it.id == id } ?: return@Loaded
        Page(d.name, "${code("employment", d.employment)} · ${tr(if (d.available) Res.string.available else Res.string.busy)}", actions = { if (writes) ActionButton(tr(Res.string.edit)) { editing = true } }) {
            Split(left = {
                Facts(
                    tr(Res.string.phone) to d.phone,
                    tr(Res.string.vehicle) to d.registration,
                    tr(Res.string.current_shipment) to d.shipment,
                    tr(Res.string.driver_licence_no) to d.licenceNo,
                    tr(Res.string.licence_categories) to d.categories.joinToString(),
                    tr(Res.string.driver_licence_until) to f.date(d.licenceUntil),
                    tr(Res.string.languages) to d.languages.joinToString(),
                    tr(Res.string.delivered_count) to f.number(d.delivered),
                    tr(Res.string.on_time) to d.onTime?.let { f.percent(it) },
                )
                Section(tr(Res.string.qualifications), actions = { if (writes) ActionButton(tr(Res.string.add_qualification)) { certifying = true } }) {
                    Facts(*d.documents.map { "${code("paper", it.kind)} ${it.number.orEmpty()}" to (it.validUntil?.let { day -> f.date(day) } ?: "–") }.toTypedArray())
                }
            }, right = {
                d.compliance?.let { c ->
                    Section(tr(Res.string.driving_time)) {
                        for ((label, used, limit) in listOf(Triple(tr(Res.string.driving_today), c.today, 9.0), Triple(tr(Res.string.driving_week), c.week, 56.0), Triple(tr(Res.string.driving_fortnight), c.fortnight, 90.0))) Column {
                            Row(Modifier.fillMaxWidth(), Arrangement.SpaceBetween) {
                                Words(label)
                                Words("${f.number(used, 1)} / ${f.number(limit)}\u00a0h", style = Type.Strong)
                            }
                            Meter(used / limit, color = if (used > limit) Palette.Red else Palette.SeriesA)
                        }
                        if (c.findings.isEmpty()) Words(tr(Res.string.no_findings), color = Palette.Steel)
                        for (finding in c.findings) Remark("${code("finding", finding.code)}: ${f.dateTime(finding.at)}, ${f.number(finding.hours, 1)}\u00a0h", alert = finding.severity == "infringement")
                        Words(tr(Res.string.duty_note), style = Type.Small)
                    }
                }
                Section(tr(Res.string.duty_records), actions = { if (writes) ActionButton(tr(Res.string.add_duty)) { recording = true } }) {
                    Loaded(duty) { rows ->
                        val replaced = rows.mapNotNull { it.supersedes }.toSet()
                        Table(
                            rows.sortedByDescending { it.start }.take(30),
                            Col(tr(Res.string.activity), 1.1f) { Stacked(code("duty", it.kind) + if (it.id in replaced) " (${tr(Res.string.corrected)})" else "", it.reason) },
                            Col(tr(Res.string.starts_at), 1.3f) { Stacked(f.dateTime(it.start), "– ${f.dateTime(it.end)}") },
                            textCol(tr(Res.string.source), .9f) { code("duty_source", it.source) },
                            Col("", .7f, end = true) { if (writes && it.id !in replaced) LinkText(tr(Res.string.correct_duty)) { correcting = it } },
                        )
                    }
                }
            })
        }
        if (editing) DriverForm(d, { editing = false }) { drivers.reload() }
        if (certifying) FormDialog(
            tr(Res.string.add_qualification), tr(Res.string.save),
            listOf(
                Field("kind", Res.string.type, Input.Pick, options = options("paper", listOf("tachograph_card", "code_95", "adr", "medical", "psychological", "training", "a1_certificate"))),
                Field("number", Res.string.document_number, required = false),
                Field("valid_until", Res.string.valid_until, Input.Day, required = false),
            ), { certifying = false },
        ) {
            app.api.post<DriverPaper>("/drivers/$id/documents", it)
            drivers.reload()
        }
        val old = correcting
        if (recording || old != null) FormDialog(
            tr(if (old == null) Res.string.add_duty else Res.string.correct_duty), tr(Res.string.save),
            listOfNotNull(
                Field("kind", Res.string.activity, Input.Pick, old?.kind ?: "driving", options("duty", listOf("driving", "other_work", "availability", "rest"))),
                Field("starts_at", Res.string.starts_at, Input.Moment, old?.let { f.inputOf(it.start) } ?: f.inputIn(-4)),
                Field("ends_at", Res.string.ends_at, Input.Moment, old?.let { f.inputOf(it.end) } ?: f.inputIn(0)),
                if (old == null) null else Field("reason", Res.string.reason, Input.Block),
            ), { recording = false; correcting = null }, if (old == null) null else tr(Res.string.correction_note),
        ) {
            app.api.post<Duty>("/drivers/$id/duty", if (old == null) it else JsonObject(it + ("supersedes_id" to JsonPrimitive(old.id))))
            duty.reload()
            drivers.reload()
        }
    }
}

@Composable
private fun DriverForm(d: DriverProfile?, onDismiss: () -> Unit, onDone: () -> Unit) {
    val app = LocalApp.current
    val f = LocalFormat.current
    FormDialog(
        d?.name ?: tr(Res.string.add_driver), tr(Res.string.save),
        listOf(
            Field("full_name", Res.string.full_name, initial = d?.name.orEmpty()),
            Field("phone", Res.string.phone, initial = d?.phone.orEmpty(), required = false),
            Field("employment", Res.string.employment, Input.Pick, d?.employment ?: "employee", options("employment", listOf("employee", "contractor", "agency"))),
            Field("hourly_cost_eur", Res.string.hourly_cost, Input.Decimal, f.number(d?.hourlyCost ?: 15.0, 2)),
            Field("licence_no", Res.string.driver_licence_no, initial = d?.licenceNo.orEmpty()),
            Field("licence_valid_until", Res.string.driver_licence_until, Input.Day, d?.licenceUntil.orEmpty()),
            Field("licence_categories", Res.string.licence_categories, Input.Many, d?.categories?.joinToString(",") ?: "C,CE", listOf("B", "BE", "C1", "C1E", "C", "CE").map { Option(it, it) }),
            Field("languages", Res.string.languages, Input.List, d?.languages?.joinToString() ?: "pl", hint = tr(Res.string.languages_hint)),
        ), onDismiss, clearing = true,
    ) {
        if (d == null) app.api.post<DriverProfile>("/drivers", it) else app.api.put<DriverProfile>("/drivers/${d.id}", it)
        onDone()
    }
}
