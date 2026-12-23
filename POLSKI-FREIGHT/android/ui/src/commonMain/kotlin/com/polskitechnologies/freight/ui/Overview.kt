package com.polskitechnologies.freight.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import com.polskitechnologies.freight.core.Language
import com.polskitechnologies.freight.domain.*
import com.polskitechnologies.freight.localisation.*
import com.polskitechnologies.freight.localisation.Res
import com.polskitechnologies.freight.maps.*
import com.polskitechnologies.freight.navigation.Route

/** Marks at the same point with the same meaning are drawn once, with their number. */
private class Spot(val mark: Mark, val items: List<MapMarker>)

private val Symbols = mapOf(
    "vehicle_available" to Symbol.VehicleAvailable, "vehicle_in_transit" to Symbol.VehicleInTransit,
    "collection" to Symbol.Collection, "delivery" to Symbol.Delivery, "warehouse" to Symbol.Warehouse,
    "distribution_centre" to Symbol.DistributionCentre, "port" to Symbol.Port, "rail_terminal" to Symbol.RailTerminal,
)

private fun spots(markers: List<MapMarker>, shown: Set<Symbol>): List<Spot> = markers
    .mapNotNull { marker -> Symbols[marker.kind]?.takeIf { it in shown }?.let { it to marker } }
    .groupBy { (symbol, marker) -> Triple(symbol, marker.lat, marker.lon) }
    .map { (key, items) -> Spot(Mark("${key.first}:${key.second}:${key.third}", GeoPoint(key.second, key.third), key.first, items.size), items.map { it.second }) }

@Composable
fun Symbol.title() = tr(Res.allStringResources.getValue("mark_$name"))

@Composable
fun OverviewScreen() {
    val app = LocalApp.current
    var country by rememberSaveable { mutableStateOf("") }
    var vehicle by rememberSaveable { mutableStateOf("") }
    var status by rememberSaveable { mutableStateOf("") }
    var company by rememberSaveable { mutableStateOf("") }
    val figures = load(live = setOf("shipment_status", "offer")) { saved<Dashboard>("/dashboard") }
    val map = load(country, vehicle, status, company, live = setOf("shipment_status", "position")) {
        saved<MapData>("/map", "country" to country, "vehicle_type" to vehicle, "status" to status, "company_id" to company)
    }
    val filters: @Composable () -> Unit = {
        val width = Modifier.width(168.dp)
        FlowRow(Modifier.fillMaxWidth().padding(12.dp), Arrangement.spacedBy(10.dp), Arrangement.spacedBy(8.dp)) {
            Select(tr(Res.string.filter_country), options("country", Codes.Countries), country, width, optional = true) { country = it }
            Select(tr(Res.string.filter_vehicle), options("vehicle", Codes.Vehicles), vehicle, width, optional = true) { vehicle = it }
            Select(tr(Res.string.filter_status), options("status", Codes.Statuses), status, width, optional = true) { status = it }
            if (app.me.can("company:read")) {
                val companies = load { saved<List<Company>>("/companies", "limit" to 100) }
                Select(tr(Res.string.filter_company), companies.value.orEmpty().map { Option(it.id, it.name) }, company, width, optional = true) { company = it }
            }
        }
    }
    if (LocalCompact.current) {
        var tab by rememberSaveable { mutableStateOf(0) }
        Column {
            Box(Modifier.padding(horizontal = 16.dp)) { Tabs(listOf(0 to tr(Res.string.map), 1 to tr(Res.string.figures)), tab) { tab = it } }
            if (tab == 0) FreightMapPanel(map) else Column(Modifier.verticalScroll(rememberScrollState()).padding(16.dp)) { Loaded(figures) { FigureList(it) } }
        }
    } else Row {
        Column(Modifier.width(330.dp).fillMaxHeight().verticalScroll(rememberScrollState()).padding(start = 28.dp, end = 20.dp, top = 16.dp, bottom = 20.dp)) {
            Loaded(figures) { FigureList(it) }
        }
        Column(Modifier.weight(1f)) {
            filters()
            FreightMapPanel(map)
        }
    }
}

@Composable
private fun FigureList(d: Dashboard) {
    val app = LocalApp.current
    val f = LocalFormat.current
    val group: @Composable (String, List<Triple<String, String, Boolean>>) -> Unit = { title, rows ->
        Words(title, Modifier.padding(top = 14.dp, bottom = 4.dp), Type.Heading)
        for ((label, value, alert) in rows) {
            Row(Modifier.fillMaxWidth().padding(vertical = 5.dp), Arrangement.SpaceBetween, Alignment.CenterVertically) {
                Words(label, Modifier.weight(1f).padding(end = 10.dp))
                Words(value, style = Type.Strong, color = if (alert) Palette.Red else Palette.Navy)
            }
            Rule()
        }
    }
    Column {
        group(tr(Res.string.figures_transport), listOf(
            Triple(tr(Res.string.kpi_active), f.number(d.active), false),
            Triple(tr(Res.string.kpi_transit), f.number(d.trucksInTransit), false),
            Triple(tr(Res.string.kpi_delayed), f.number(d.delayed), d.delayed > 0),
            Triple(tr(Res.string.kpi_completed), f.number(d.completed), false),
            Triple(tr(Res.string.kpi_orders, d.days), f.number(d.orders), false),
        ))
        group(tr(Res.string.figures_market), listOf(
            Triple(tr(Res.string.kpi_trucks), f.number(d.trucksAvailable), false),
            Triple(tr(Res.string.kpi_unallocated), f.number(d.unallocated), false),
            Triple(tr(Res.string.kpi_capacity), f.number(d.capacityKg / 1000.0) + "\u00a0t", false),
            Triple(tr(Res.string.kpi_rate), d.pricePerKm?.let { f.money(it, d.currency) } ?: "–", false),
            Triple(tr(Res.string.kpi_carriers), f.number(d.carriers), false),
        ))
        if (app.me.can("finance:read")) group(tr(Res.string.figures_money, d.days), listOf(
            Triple(tr(Res.string.kpi_revenue), f.money(d.revenue, d.currency, 0), false),
            Triple(tr(Res.string.kpi_expenditure), f.money(d.expenditure, d.currency, 0), false),
            Triple(tr(Res.string.kpi_margin), f.money(d.margin, d.currency, 0), d.margin < 0),
            Triple(tr(Res.string.kpi_invoices), f.number(d.invoices), false),
            Triple(tr(Res.string.kpi_outstanding), f.money(d.outstanding, d.currency, 0), false),
        ))
        group(tr(Res.string.figures_storage), listOf(Triple(tr(Res.string.kpi_pallets), "${f.number(d.palletsFree)} / ${f.number(d.palletsTotal)}", false)))
        if (d.synthetic) Words(tr(Res.string.synthetic_note), Modifier.padding(top = 14.dp), Type.Small)
    }
}

/** Large towns first: the map leaves out names that would overlap an earlier one. */
private val Landmarks = listOf("Warszawa", "Berlin", "Praga", "Amsterdam", "Gdańsk", "Kraków", "Wrocław", "Poznań", "Katowice", "Łódź", "Szczecin", "Rzeszów", "Lublin", "Wiedeń", "Hamburg", "Bruksela", "Paryż", "Wilno", "Ryga", "Tallinn", "Sztokholm", "Kopenhaga", "Mediolan", "Bratysława", "Monachium")

@Composable
fun placeNames(): List<PlaceName> {
    val app = LocalApp.current
    val polish = LocalFormat.current.language == Language.Polish
    return remember(app.places, polish) {
        app.places.filter { it.kind == "city" }.sortedBy { place -> Landmarks.indexOf(place.namePl).let { if (it < 0) Landmarks.size else it } }
            .map { PlaceName(if (polish) it.namePl else it.nameEn, it.point) }
    }
}

@Composable
private fun FreightMapPanel(map: Load<MapData>) {
    val app = LocalApp.current
    var shown by remember { mutableStateOf(Symbol.entries.toSet()) }
    var selected by remember { mutableStateOf<String?>(null) }
    val data = map.value
    val spots = remember(data, shown) { spots(data?.markers.orEmpty(), shown) }
    val corridors = remember(data) { data?.lines.orEmpty().map { line -> MapPath(line.points.map { it.point }, PathStyle.Corridor) } }
    val names = placeNames()
    val scene = remember(spots, corridors, names) { Scene(spots.map { it.mark }, corridors, names) }
    Column(Modifier.fillMaxSize()) {
        map.problem?.let { Remark(it.text(), alert = true) }
        Box(Modifier.weight(1f)) {
            FreightMap(scene, selected, { selected = it }, emptyList(), app.tiles, Modifier.fillMaxSize())
            spots.firstOrNull { it.mark.id == selected }?.let { spot -> SpotCard(spot, Modifier.align(Alignment.BottomStart)) { selected = null } }
        }
        FlowRow(Modifier.fillMaxWidth().background(Color.White).padding(horizontal = 12.dp, vertical = 8.dp), Arrangement.spacedBy(14.dp), Arrangement.spacedBy(2.dp)) {
            for (symbol in Symbol.entries) {
                val on = symbol in shown
                Row(Modifier.clickable { shown = if (on) shown - symbol else shown + symbol }.padding(vertical = 5.dp), Arrangement.spacedBy(6.dp), Alignment.CenterVertically) {
                    SymbolIcon(symbol)
                    Words(symbol.title(), style = Type.Small, color = if (on) Palette.Graphite else Palette.Outline.copy(alpha = .8f))
                }
            }
        }
        if (!LocalCompact.current) Words(tr(Res.string.map_note), Modifier.padding(start = 12.dp, bottom = 8.dp), Type.Small)
    }
}

@Composable
private fun SpotCard(spot: Spot, modifier: Modifier, onClose: () -> Unit) {
    val app = LocalApp.current
    val english = LocalFormat.current.language == Language.English
    Column(modifier.padding(12.dp).widthIn(max = 330.dp).background(Color.White, Corner).padding(start = 14.dp, bottom = 12.dp)) {
        Row(Modifier.fillMaxWidth(), Arrangement.SpaceBetween, Alignment.CenterVertically) {
            Words(spot.mark.symbol.title(), style = Type.Heading)
            IconButton(Glyph.Close, tr(Res.string.close), onClick = onClose)
        }
        for (item in spot.items.take(6)) {
            val target = item.refId?.let { id ->
                when (spot.mark.symbol) {
                    Symbol.Collection -> Route.CargoDetails(id)
                    Symbol.Delivery, Symbol.VehicleInTransit -> Route.ShipmentDetails(id)
                    Symbol.Warehouse -> Route.WarehouseDetails(id)
                    else -> null
                }
            }
            Column((if (target == null) Modifier else Modifier.clickable { app.navigator.open(target) }).fillMaxWidth().padding(vertical = 5.dp)) {
                Words(if (english) item.labelEn else item.label, style = Type.Strong, color = if (target == null) Palette.Graphite else Palette.Blue)
                val more = listOfNotNull(
                    item.detail?.let { code("vehicle", it) },
                    if (item.simulated) tr(Res.string.position_simulated) else null,
                    if (item.approximate) tr(Res.string.position_approximate) else null,
                )
                if (more.isNotEmpty()) Words(more.joinToString(" · "), style = Type.Small)
            }
        }
        if (spot.items.size > 6) Words(tr(Res.string.more_here, spot.items.size - 6), style = Type.Small)
    }
}
