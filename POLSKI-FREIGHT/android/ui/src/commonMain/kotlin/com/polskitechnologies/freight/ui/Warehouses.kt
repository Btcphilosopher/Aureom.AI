package com.polskitechnologies.freight.ui

import androidx.compose.foundation.layout.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.unit.dp
import com.polskitechnologies.freight.data.fields
import com.polskitechnologies.freight.domain.*
import com.polskitechnologies.freight.localisation.*
import com.polskitechnologies.freight.localisation.Res
import com.polskitechnologies.freight.navigation.Route
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

@Composable
fun WarehousesScreen() {
    val app = LocalApp.current
    val f = LocalFormat.current
    val keeps = app.me.can("warehouse:write")
    var adding by remember { mutableStateOf(false) }
    val warehouses = load { saved<List<Warehouse>>("/warehouses", "mine" to true.takeIf { keeps }) }
    Page(tr(Res.string.area_Warehouses), actions = { if (keeps) ActionButton(tr(Res.string.add_warehouse), Look.Primary) { adding = true } }) {
        Loaded(warehouses) { rows ->
            Table(
                rows,
                Col(tr(Res.string.warehouse), 1.4f) { Stacked(it.name, "${it.location.name}, ${it.location.country}") },
                Col(tr(Res.string.occupancy), 1.2f) { w -> Column { Words("${f.number(w.stored)} / ${f.number(w.capacity)}"); Meter(w.stored.toDouble() / w.capacity) } },
                textCol(tr(Res.string.free_places), .8f, end = true) { f.number(it.free) },
                textCol(tr(Res.string.docks), .5f, end = true) { f.number(it.docks) },
                Col(tr(Res.string.equipment), 1.3f) { w -> FlowRow(horizontalArrangement = Arrangement.spacedBy(5.dp), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                    if (w.cooled) Tag(tr(Res.string.cooled))
                    if (w.customs) Tag(tr(Res.string.customs_store))
                } },
                textCol(tr(Res.string.storage_rate), end = true) { f.money(it.rate, it.currency) },
            ) { app.navigator.open(Route.WarehouseDetails(it.id)) }
        }
    }
    val places = placeOptions()
    if (adding) FormDialog(
        tr(Res.string.add_warehouse), tr(Res.string.save),
        listOf(
            Field("name", Res.string.name),
            Field("location_id", Res.string.place, Input.Pick, options = places),
            Field("pallet_capacity", Res.string.pallet_capacity, Input.Whole),
            Field("docks", Res.string.docks, Input.Whole),
            Field("storage_rate_pallet_day", Res.string.storage_rate, Input.Decimal, "0"),
            Field("currency", Res.string.currency, Input.Pick, "PLN", Codes.Currencies),
            Field("temperature_controlled", Res.string.cooled, Input.Flag),
            Field("customs_warehouse", Res.string.customs_store, Input.Flag),
        ), { adding = false },
    ) {
        app.api.post<Warehouse>("/warehouses", it)
        warehouses.reload()
    }
}

@Composable
fun WarehouseScreen(id: String) {
    val app = LocalApp.current
    val f = LocalFormat.current
    val all = load(id) { saved<List<Warehouse>>("/warehouses") }
    Loaded(all) { warehouses ->
        val w = warehouses.firstOrNull { it.id == id } ?: return@Loaded
        Page(w.name, "${w.location.name}, ${w.location.country} · ${w.companyName}") {
            Figures(
                tr(Res.string.free_places) to f.number(w.free),
                tr(Res.string.occupancy) to f.percent(w.stored.toDouble() / w.capacity),
                tr(Res.string.docks) to f.number(w.docks),
                tr(Res.string.storage_rate) to f.money(w.rate, w.currency),
            )
            if (app.me.can("warehouse:read") && w.companyId == app.me.companyId) Split(left = { Bookings(w) }, right = { Stock(w) { all.reload() } })
        }
    }
}

@Composable
private fun Bookings(w: Warehouse) {
    val app = LocalApp.current
    val f = LocalFormat.current
    val writes = app.me.can("warehouse:write")
    val bookings = load(w.id, "bookings") { saved<List<DockBooking>>("/warehouses/${w.id}/bookings", "days" to 7) }
    var booking by remember { mutableStateOf(false) }
    val action = rememberAction()
    val set = { b: DockBooking, status: String -> action.run { app.api.post<DockBooking>("/warehouses/bookings/${b.id}/status", fields("status" to status)); bookings.reload() } }
    Section(tr(Res.string.bookings), actions = { if (writes) ActionButton(tr(Res.string.book_dock)) { booking = true } }) {
        Words(tr(Res.string.next_days), color = Palette.Steel)
        Refusal(action)
        Loaded(bookings) { rows ->
            Table(
                rows.sortedBy { it.start },
                Col(tr(Res.string.starts_at), 1.3f) { Stacked(f.dateTime(it.start), it.shipment) },
                Col(tr(Res.string.direction), 1.1f) { Stacked(code("direction", it.direction), "${tr(Res.string.dock)} ${it.dock}") },
                textCol(tr(Res.string.pallets), .7f, end = true) { f.number(it.pallets) },
                Col(tr(Res.string.status), 1.6f) { b ->
                    Column(verticalArrangement = Arrangement.spacedBy(3.dp)) {
                        Tag(code("booking", b.status), if (b.status == "arrived") Tone.Active else Tone.Neutral)
                        if (writes) when (b.status) {
                            "planned" -> LinkText(tr(Res.string.set_status, code("booking", "arrived"))) { set(b, "arrived") }
                            "arrived" -> LinkText(tr(Res.string.set_status, code("booking", "completed"))) { set(b, "completed") }
                        }
                    }
                },
                empty = tr(Res.string.no_bookings),
            )
        }
    }
    if (booking) FormDialog(
        tr(Res.string.book_dock), tr(Res.string.save),
        listOf(
            Field("direction", Res.string.direction, Input.Pick, "inbound", options("direction", listOf("inbound", "outbound"))),
            Field("dock", Res.string.dock, Input.Whole, required = false),
            Field("starts_at", Res.string.starts_at, Input.Moment, f.inputIn(3)),
            Field("ends_at", Res.string.ends_at, Input.Moment, f.inputIn(4)),
            Field("pallets", Res.string.pallets, Input.Whole),
            Field("shipment_reference", Res.string.shipment_ref, required = false),
            Field("notes", Res.string.note, Input.Block, required = false),
        ), { booking = false },
    ) {
        app.api.post<DockBooking>("/warehouses/${w.id}/bookings", it)
        bookings.reload()
    }
}

@Composable
private fun Stock(w: Warehouse, onChanged: () -> Unit) {
    val app = LocalApp.current
    val f = LocalFormat.current
    val writes = app.me.can("warehouse:write")
    val stock = load(w.id, "stock") { saved<List<StockUnit>>("/warehouses/${w.id}/stock") }
    var chosen by remember { mutableStateOf(emptySet<String>()) }
    var receiving by remember { mutableStateOf(false) }
    var sending by remember { mutableStateOf(false) }
    val action = rememberAction()
    val ids = JsonArray(chosen.map { JsonPrimitive(it) })
    val changed = {
        chosen = emptySet()
        stock.reload()
        onChanged()
    }
    Section(tr(Res.string.stock), actions = { if (writes) ActionButton(tr(Res.string.receive_goods)) { receiving = true } }) {
        if (chosen.isNotEmpty()) FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            ActionButton(tr(Res.string.dispatch_goods), Look.Primary) { sending = true }
            if (chosen.size > 1) ActionButton(tr(Res.string.consolidate), busy = action.busy) { action.run { app.api.post<JsonObject>("/warehouses/${w.id}/consolidate", fields("unit_ids" to ids)); changed() } }
        }
        Refusal(action)
        Loaded(stock) { rows ->
            Table(
                rows.filter { it.status != "dispatched" },
                Col(tr(Res.string.handling_unit), 1.6f) { unit ->
                    if (writes) Check(unit.code, unit.id in chosen) { on -> chosen = if (on) chosen + unit.id else chosen - unit.id } else Words(unit.code, style = Type.Strong)
                },
                Col(tr(Res.string.description), 1.4f) { Stacked(it.description, it.group) },
                Col(tr(Res.string.pallets), 1f, end = true) { Column(horizontalAlignment = Alignment.End) { Words(f.number(it.pallets)); Words(f.kilograms(it.weightKg), style = Type.Small) } },
                Col(tr(Res.string.status), 1.2f) { u -> Stacked(code("stock", u.status), u.receivedAt?.let { f.date(it) }) },
                empty = tr(Res.string.no_stock),
            )
        }
    }
    if (receiving) FormDialog(
        tr(Res.string.receive_goods), tr(Res.string.save),
        listOf(
            Field("description", Res.string.description),
            Field("inbound_shipment", Res.string.shipment_ref, required = false),
            Field("pallets", Res.string.pallets, Input.Whole),
            Field("weight_kg", Res.string.weight_kg, Input.Whole),
            Field("cross_dock", Res.string.cross_dock, Input.Flag),
        ), { receiving = false },
    ) {
        app.api.post<StockUnit>("/warehouses/${w.id}/stock", it)
        changed()
    }
    if (sending) FormDialog(tr(Res.string.dispatch_goods), tr(Res.string.dispatch_goods), listOf(Field("outbound_shipment", Res.string.shipment_ref, required = false)), { sending = false }) {
        app.api.post<List<StockUnit>>("/warehouses/${w.id}/dispatch", JsonObject(it + ("unit_ids" to ids)))
        changed()
    }
}
