package com.polskitechnologies.freight.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import com.polskitechnologies.freight.data.Fetched
import com.polskitechnologies.freight.domain.*
import com.polskitechnologies.freight.localisation.*
import com.polskitechnologies.freight.localisation.Res
import com.polskitechnologies.freight.navigation.Route

private enum class Market { Cargo, Vehicles, MyCargo, MyVehicles, Offers, Proposals, Contracts }

@Composable
fun ExchangeScreen() {
    val app = LocalApp.current
    var tab by rememberSaveable { mutableStateOf(Market.Cargo) }
    var form by remember { mutableStateOf<Market?>(null) }
    var turn by remember { mutableStateOf(0) }
    val ships = app.me.can("cargo:write")
    val carries = app.me.can("capacity:write")
    Page(tr(Res.string.area_Exchange), actions = {
        if (ships) ActionButton(tr(Res.string.publish_cargo), Look.Primary) { form = Market.Cargo }
        if (carries) ActionButton(tr(Res.string.publish_vehicle), if (ships) Look.Plain else Look.Primary) { form = Market.Vehicles }
    }) {
        Tabs(
            buildList {
                add(Market.Cargo to tr(Res.string.available_cargo))
                add(Market.Vehicles to tr(Res.string.available_vehicles))
                if (ships) add(Market.MyCargo to tr(Res.string.my_cargo))
                if (carries) add(Market.MyVehicles to tr(Res.string.my_vehicles_listed))
                if (app.me.can("offers:submit", "offers:award")) {
                    add(Market.Offers to tr(Res.string.my_offers))
                    add(Market.Proposals to tr(Res.string.proposals))
                    add(Market.Contracts to tr(Res.string.contracts))
                }
            },
            tab,
        ) { tab = it }
        key(turn) {
            when (tab) {
                Market.Cargo -> CargoMarket()
                Market.Vehicles -> CapacityMarket()
                Market.MyCargo -> MyCargo()
                Market.MyVehicles -> MyCapacity()
                Market.Offers -> MyOffers()
                Market.Proposals -> Proposals()
                Market.Contracts -> Contracts()
            }
        }
    }
    when (form) {
        Market.Cargo -> PublishCargo({ form = null }) { app.navigator.open(Route.CargoDetails(it.id)) }
        Market.Vehicles -> PublishCapacity({ form = null }) { tab = Market.MyVehicles; turn++ }
        else -> Unit
    }
}

@Composable
private fun Filters(content: @Composable FlowRowScope.() -> Unit) = FlowRow(Modifier.fillMaxWidth(), Arrangement.spacedBy(12.dp), Arrangement.spacedBy(10.dp), content = content)

@Composable
private fun CargoMarket() {
    val app = LocalApp.current
    var from by rememberSaveable { mutableStateOf("") }
    var to by rememberSaveable { mutableStateOf("") }
    var vehicle by rememberSaveable { mutableStateOf("") }
    var near by rememberSaveable { mutableStateOf("") }
    var query by rememberSaveable { mutableStateOf("") }
    val width = Modifier.width(if (LocalCompact.current) 158.dp else 176.dp)
    Filters {
        Select(tr(Res.string.loading_place), options("country", Codes.Countries), from, width, optional = true) { from = it }
        Select(tr(Res.string.unloading_place), options("country", Codes.Countries), to, width, optional = true) { to = it }
        Select(tr(Res.string.filter_vehicle), options("vehicle", Codes.Vehicles), vehicle, width, optional = true) { vehicle = it }
        Select(tr(Res.string.place) + " (≤ 100 km)", placeOptions(), near, width, optional = true) { near = it }
        TextInput(tr(Res.string.search), query, width) { query = it }
    }
    val cargo = load(from, to, vehicle, near, query) {
        saved<List<Cargo>>("/cargo", "origin_country" to from, "destination_country" to to, "vehicle_type" to vehicle, "near_id" to near, "radius_km" to if (near.isEmpty()) null else 100, "q" to query.trim(), "limit" to 100)
    }
    Loaded(cargo) { rows -> CargoTable(rows, tr(Res.string.no_cargo)) { app.navigator.open(Route.CargoDetails(it.id)) } }
}

@Composable
private fun CargoTable(rows: List<Cargo>, empty: String, own: Boolean = false, onClick: (Cargo) -> Unit) {
    val f = LocalFormat.current
    Table(
        rows,
        Col(tr(Res.string.route), 1.6f) { Stacked(lane(it.origin, it.destination), countries(it.origin, it.destination) + (it.distanceKm?.let { km -> " · " + f.kilometres(km) } ?: "")) },
        Col(tr(Res.string.collect_at), 1.45f) { Stacked(f.dateTime(it.collectAt), tr(Res.string.deliver_by) + " " + f.dateTime(it.deliverBy)) },
        Col(tr(Res.string.cargo), 1.5f) { Stacked(it.description, listOfNotNull(f.kilograms(it.weightKg), if (it.pallets > 0) "${f.number(it.pallets)} pal." else null, f.number(it.volume, 1) + "\u00a0m³").joinToString(" · ")) },
        Col(tr(Res.string.vehicle), 1.1f) { cargo -> Words(cargo.vehicleTypes.map { code("vehicle", it) }.joinToString().ifEmpty { tr(Res.string.any) }) },
        if (own) Col(tr(Res.string.status), .9f) { Stacked(code("listing", it.status), it.activeOffers?.let { n -> tr(Res.string.offers_count, n) }) }
        else Col(tr(Res.string.shipper), 1.2f) { Words(it.company.name) },
        Col(tr(Res.string.price), 1f, end = true) { cargo ->
            Column(horizontalAlignment = Alignment.End) {
                Words(cargo.priceText(), style = Type.Strong)
                if (cargo.price != null && cargo.distanceKm != null) Words(f.money(cargo.price!! / cargo.distanceKm!!, cargo.currency) + "/km", style = Type.Small)
                if (cargo.premium || cargo.instantBooking) Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                    if (cargo.instantBooking) Tag(tr(Res.string.instant_short), Tone.Active)
                    if (cargo.premium) Tag(tr(Res.string.premium_short))
                }
            }
        },
        empty = empty, onClick = onClick,
    )
}

@Composable
fun Cargo.priceText(): String {
    val f = LocalFormat.current
    return price?.let { f.money(it, currency, 0) } ?: unitRate?.let { "${f.money(it, currency)} · ${code("pricing", pricingModel)}" } ?: tr(Res.string.price_open)
}

@Composable
private fun CapacityMarket() {
    var near by rememberSaveable { mutableStateOf("") }
    var towards by rememberSaveable { mutableStateOf("") }
    var vehicle by rememberSaveable { mutableStateOf("") }
    val width = Modifier.width(if (LocalCompact.current) 158.dp else 200.dp)
    Filters {
        Select(tr(Res.string.current_location) + " (≤ 150 km)", placeOptions(), near, width, optional = true) { near = it }
        Select(tr(Res.string.destination), options("country", Codes.Countries), towards, width, optional = true) { towards = it }
        Select(tr(Res.string.filter_vehicle), options("vehicle", Codes.Vehicles), vehicle, width, optional = true) { vehicle = it }
    }
    val vehicles = load(near, towards, vehicle) {
        saved<List<Capacity>>("/capacity", "near_id" to near, "radius_km" to if (near.isEmpty()) null else 150, "towards_country" to towards, "vehicle_type" to vehicle, "limit" to 100)
    }
    Loaded(vehicles) { CapacityTable(it) }
}

@Composable
private fun CapacityTable(rows: List<Capacity>, onClick: ((Capacity) -> Unit)? = null) {
    val f = LocalFormat.current
    Table(
        rows,
        Col(tr(Res.string.vehicle), 1.2f) { Stacked(code("vehicle", it.vehicle.type), it.reference) },
        Col(tr(Res.string.current_location), 1.2f) { Stacked("${it.current.name}, ${it.current.country}", it.destination?.let { to -> "→ ${to.name}, ${to.country}" } ?: it.countries.joinToString()) },
        Col(tr(Res.string.available_from), 1.1f) { Stacked(f.dateTime(it.from), "– " + f.dateTime(it.until)) },
        Col(tr(Res.string.capacity), 1f) { Stacked(f.kilograms(it.weightKg), "${f.number(it.volume, 1)}\u00a0m³ · ${f.number(it.vehicle.palletPlaces)} pal.") },
        Col(tr(Res.string.equipment), 1.2f) { row -> Words(row.vehicle.equipment.map { code("equipment", it) }.joinToString().ifEmpty { "–" }) },
        Col(tr(Res.string.carrier), 1.3f) { Words(it.company.name) },
        Col(tr(Res.string.rate_km), .9f, end = true) { Words(f.money(it.ratePerKm, it.currency), style = Type.Strong) },
        empty = tr(Res.string.no_vehicles), onClick = onClick,
    )
}

@Composable
private fun MyCargo() {
    val app = LocalApp.current
    var status by rememberSaveable { mutableStateOf("") }
    Select(tr(Res.string.status), options("listing", listOf("draft", "open", "awarded", "withdrawn", "expired")), status, Modifier.width(200.dp), optional = true) { status = it }
    Loaded(load(status, live = setOf("offer")) { saved<List<Cargo>>("/cargo", "mine" to true, "status" to status, "limit" to 100) }) { rows ->
        CargoTable(rows, tr(Res.string.no_cargo), own = true) { app.navigator.open(Route.CargoDetails(it.id)) }
    }
}

@Composable
private fun MyCapacity() {
    val app = LocalApp.current
    val rows = load { saved<List<Capacity>>("/capacity", "mine" to true) }
    var chosen by remember { mutableStateOf<Capacity?>(null) }
    val action = rememberAction()
    Loaded(rows) { CapacityTable(it) { row -> chosen = row } }
    chosen?.let { row ->
        Popup("${code("vehicle", row.vehicle.type)} ${row.vehicle.registration}", { chosen = null }) {
            Refusal(action)
            Matches("/matching/capacity/${row.id}", cargoSide = true)
            ActionButton(tr(Res.string.withdraw_listing), Look.Danger, action.busy) {
                action.run {
                    app.api.delete("/capacity/${row.id}")
                    chosen = null
                    rows.reload()
                }
            }
        }
    }
}

@Composable
private fun MyOffers() {
    val app = LocalApp.current
    val f = LocalFormat.current
    Loaded(load(live = setOf("offer")) { saved<List<Offer>>("/offers", "limit" to 100) }) { rows ->
        Table(
            rows,
            Col(tr(Res.string.route), 1.5f) { Stacked(it.lane, it.listingReference) },
            Col(tr(Res.string.carrier), 1.3f) { Words(it.carrier.name) },
            textCol(tr(Res.string.price), end = true) { f.money(it.price, it.currency) },
            textCol(tr(Res.string.collect_at)) { f.dateTime(it.collectAt) },
            textCol(tr(Res.string.offer_valid)) { f.dateTime(it.validUntil) },
            Col(tr(Res.string.status), 1.3f) { OfferState(it) },
            empty = tr(Res.string.no_offers),
        ) { app.navigator.open(Route.CargoDetails(it.listingId)) }
    }
}

@Composable
fun OfferState(offer: Offer, align: Alignment.Horizontal = Alignment.Start) {
    val me = LocalApp.current.me.companyId
    val waits = offer.awaits(me)
    Column(verticalArrangement = Arrangement.spacedBy(3.dp), horizontalAlignment = align) {
        Tag(code("offer", offer.status), if (offer.status == "accepted") Tone.Done else if (waits) Tone.Active else Tone.Neutral)
        if (offer.open) Words(tr(if (waits) Res.string.waiting_you else Res.string.waiting_other), style = Type.Small)
    }
}

@Composable
private fun Proposals() {
    val app = LocalApp.current
    val f = LocalFormat.current
    val action = rememberAction()
    var approving by remember { mutableStateOf<Proposal?>(null) }
    val rows = load(live = setOf("offer", "shipment_status")) { saved<List<Proposal>>("/matching/proposals") }
    if (app.me.can("matching:rules")) MatchingRules()
    Loaded(rows) { proposals ->
        Table(
            proposals,
            Col(tr(Res.string.route), 1.4f) { Stacked(lane(it.listing.origin, it.listing.destination), it.listing.reference) },
            Col(tr(Res.string.vehicle), 1.3f) { Stacked(code("vehicle", it.availability.vehicle.type), it.availability.company.name) },
            textCol(tr(Res.string.score), .7f, end = true) { f.number(it.score) },
            textCol(tr(Res.string.price), end = true) { f.money(it.price, it.currency) },
            Col(tr(Res.string.status), 1.5f) { Stacked(
                "${tr(Res.string.shipper)}: ${tr(if (it.shipperApproved) Res.string.yes else Res.string.no)}",
                "${tr(Res.string.carrier)}: ${tr(if (it.carrierApproved) Res.string.yes else Res.string.no)}",
            ) },
            Col("", 1.3f, end = true) { proposal ->
                val waits = if (proposal.listing.company.id == app.me.companyId) !proposal.shipperApproved else !proposal.carrierApproved
                if (proposal.status == "pending" && waits) FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    ActionButton(tr(Res.string.match_approve), Look.Primary) { action.problem = null; approving = proposal }
                    ActionButton(tr(Res.string.match_decline), busy = action.busy) {
                        action.run { app.api.post<Unit>("/matching/proposals/${proposal.id}/decline"); rows.reload() }
                    }
                }
            },
            empty = tr(Res.string.no_matches),
        )
    }
    approving?.let { proposal ->
        Confirm(
            tr(Res.string.match_approve_question),
            tr(Res.string.accept_warning, if (proposal.listing.company.id == app.me.companyId) proposal.availability.company.name else proposal.listing.company.name, f.money(proposal.price, proposal.currency)),
            tr(Res.string.match_approve), action, onDismiss = { approving = null },
        ) {
            action.run {
                app.api.post<Proposal>("/matching/proposals/${proposal.id}/approve")
                approving = null
                rows.reload()
            }
        }
    }
}

/** Standing instructions: a company may let matches within its own limits become contracts without a click. */
@Composable
private fun MatchingRules() {
    val app = LocalApp.current
    val f = LocalFormat.current
    val rules = load { Fetched(app.api.get<List<MatchingRule>>("/matching/rules")) }
    var editing by remember { mutableStateOf<String?>(null) }
    val sides = listOfNotNull("shipper".takeIf { app.me.can("cargo:write") }, "carrier".takeIf { app.me.can("capacity:write") })
    Section(tr(Res.string.matching_rule)) {
        Words(tr(Res.string.matching_rule_note), color = Palette.Steel)
        for (side in sides) {
            val rule = rules.value?.firstOrNull { it.side == side }
            Row(Modifier.fillMaxWidth(), Arrangement.SpaceBetween, Alignment.CenterVertically) {
                Stacked(
                    "${tr(Res.string.as_side, code("side", side))}: ${code("mode", rule?.mode ?: "manual")}",
                    if (rule == null || rule.mode == "manual") null else listOfNotNull(
                        "${tr(Res.string.rule_min_score)}: ${rule.minScore}", "${tr(Res.string.empty_running)} ≤ ${f.kilometres(rule.maxEmptyKm.toDouble())}",
                        rule.rateLimit?.let { "${tr(Res.string.rate_km)}: ${f.money(it, "EUR")}" },
                    ).joinToString(" · "),
                )
                LinkText(tr(Res.string.edit)) { editing = side }
            }
        }
    }
    editing?.let { side ->
        val rule = rules.value?.firstOrNull { it.side == side }
        FormDialog(
            tr(Res.string.matching_rule), tr(Res.string.save),
            listOf(
                Field("mode", Res.string.rule_mode, Input.Pick, rule?.mode ?: "manual", options("mode", listOf("manual", "auto_propose", "auto_contract"))),
                Field("min_score", Res.string.rule_min_score, Input.Whole, "${rule?.minScore ?: 75}"),
                Field("max_empty_km", Res.string.rule_max_empty, Input.Whole, "${rule?.maxEmptyKm ?: 100}"),
                Field("rate_limit_eur_km", Res.string.rule_rate_limit, Input.Decimal, rule?.rateLimit?.let { f.number(it, 2) }.orEmpty(), required = false),
            ),
            { editing = null }, tr(Res.string.matching_rule_note), clearing = true,
        ) {
            app.api.put<MatchingRule>("/matching/rules/$side", it)
            rules.reload()
        }
    }
}

@Composable
private fun Contracts() {
    val app = LocalApp.current
    val f = LocalFormat.current
    Loaded(load { saved<List<Contract>>("/contracts", "limit" to 100) }) { rows ->
        Table(
            rows,
            Col(tr(Res.string.contract), 1.1f) { Stacked(it.reference, f.dateTime(it.createdAt)) },
            Col(tr(Res.string.freight_order), 1.1f) { Stacked(it.orderReference ?: "–", it.shipmentReference) },
            textCol(tr(Res.string.shipper), 1.3f) { it.shipper.name },
            textCol(tr(Res.string.carrier), 1.3f) { it.carrier.name },
            textCol(tr(Res.string.basis), 1.2f) { code("contract_basis", it.basis) },
            textCol(tr(Res.string.price), end = true) { f.money(it.price, it.currency) },
        ) { contract -> contract.shipmentId?.let { app.navigator.open(Route.ShipmentDetails(it)) } }
    }
}

@Composable
private fun PublishCargo(onDismiss: () -> Unit, onDone: (Cargo) -> Unit) {
    val app = LocalApp.current
    val f = LocalFormat.current
    val said = tr(Res.string.published)
    val places = placeOptions()
    val handling = options("handling", Codes.Handling)
    val chilled = { v: Map<String, String> -> v["vehicle_types"].orEmpty().contains("refrigerated") }
    val unit = { v: Map<String, String> -> v["pricing_model"] in Codes.UnitPricing }
    FormDialog(
        tr(Res.string.publish_cargo), tr(Res.string.publish_cargo),
        listOf(
            Field("origin_id", Res.string.loading_place, Input.Pick, options = places),
            Field("destination_id", Res.string.unloading_place, Input.Pick, options = places),
            Field("collect_at", Res.string.collect_at, Input.Moment, f.inputIn(24)),
            Field("deliver_by", Res.string.deliver_by, Input.Moment, f.inputIn(72)),
            Field("description", Res.string.description),
            Field("weight_kg", Res.string.weight_kg, Input.Whole),
            Field("volume_m3", Res.string.volume_m3, Input.Decimal),
            Field("pallets", Res.string.pallets, Input.Whole, "0"),
            Field("vehicle_types", Res.string.vehicle_types, Input.Many, options = options("vehicle", Codes.Vehicles)),
            Field("temp_min_c", Res.string.temp_min, Input.Decimal, required = false, shownWhen = chilled),
            Field("temp_max_c", Res.string.temp_max, Input.Decimal, required = false, shownWhen = chilled),
            Field("equipment", Res.string.equipment, Input.Many, options = options("equipment", Codes.Equipment)),
            Field("loading_requirements", Res.string.loading_requirements, Input.Many, options = handling),
            Field("unloading_requirements", Res.string.unloading_requirements, Input.Many, options = handling),
            Field("adr_class", Res.string.adr_class, Input.Pick, options = Codes.AdrClasses.map { Option(it, it) }, required = false),
            Field("pricing_model", Res.string.pricing_model, Input.Pick, "fixed", options("pricing", Codes.Pricing)),
            Field("price", Res.string.price, Input.Decimal, required = false, shownWhen = { !unit(it) }),
            Field("unit_rate", Res.string.unit_rate, Input.Decimal, shownWhen = unit),
            Field("currency", Res.string.currency, Input.Pick, "EUR", Codes.Currencies),
            Field("payment_terms_days", Res.string.payment_terms, Input.Whole, "30"),
            Field("instructions", Res.string.instructions, Input.Block, required = false),
            Field("instant_booking", Res.string.instant_booking, Input.Flag),
            Field("premium", Res.string.premium, Input.Flag),
        ),
        onDismiss,
    ) {
        val cargo = app.api.post<Cargo>("/cargo", it)
        app.say(said)
        onDone(cargo)
    }
}

@Composable
private fun PublishCapacity(onDismiss: () -> Unit, onDone: () -> Unit) {
    val app = LocalApp.current
    val f = LocalFormat.current
    val said = tr(Res.string.published)
    val places = placeOptions()
    val fleet = load { saved<List<Vehicle>>("/fleet/vehicles", "status" to "available") }
    val vehicles = fleet.value ?: return
    FormDialog(
        tr(Res.string.publish_vehicle), tr(Res.string.publish_vehicle),
        listOf(
            Field("vehicle_id", Res.string.vehicle, Input.Pick, options = vehicles.map { Option(it.id, "${it.registration} · ${code("vehicle", it.type)}") }),
            Field("current_location_id", Res.string.current_location, Input.Pick, options = places),
            Field("next_location_id", Res.string.next_location, Input.Pick, options = places, required = false),
            Field("destination_id", Res.string.destination, Input.Pick, options = places, required = false),
            Field("available_from", Res.string.available_from, Input.Moment, f.inputIn(2)),
            Field("available_until", Res.string.available_until, Input.Moment, f.inputIn(96)),
            Field("available_weight_kg", Res.string.available_weight, Input.Whole, required = false),
            Field("available_volume_m3", Res.string.available_volume, Input.Decimal, required = false),
            Field("preferred_countries", Res.string.preferred_countries, Input.Many, options = options("country", Codes.Countries)),
            Field("rate_per_km", Res.string.rate_km, Input.Decimal),
            Field("minimum_charge", Res.string.minimum_charge, Input.Decimal, "0"),
            Field("currency", Res.string.currency, Input.Pick, "EUR", Codes.Currencies),
            Field("premium", Res.string.premium, Input.Flag),
        ),
        onDismiss,
    ) {
        app.api.post<Capacity>("/capacity", it)
        app.say(said)
        onDone()
    }
}
