package com.polskitechnologies.freight.ui

import androidx.compose.foundation.layout.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import com.polskitechnologies.freight.data.Fetched
import com.polskitechnologies.freight.data.fields
import com.polskitechnologies.freight.domain.*
import com.polskitechnologies.freight.localisation.*
import com.polskitechnologies.freight.localisation.Res
import com.polskitechnologies.freight.navigation.Route

@Composable
fun CargoScreen(id: String) {
    val app = LocalApp.current
    val f = LocalFormat.current
    val cargo = load(id, live = setOf("offer")) { saved<Cargo>("/cargo/$id") }
    Loaded(cargo) { c ->
        val mine = c.company.id == app.me.companyId
        var asking by remember { mutableStateOf(false) }
        val action = rememberAction()
        Page(lane(c.origin, c.destination), "${c.reference} · ${code("listing", c.status)}", actions = {
            if (mine && c.status == "draft") ActionButton(tr(Res.string.publish_cargo), Look.Primary, action.busy) { action.run { app.api.post<Cargo>("/cargo/$id/publish"); cargo.reload() } }
            if (mine && c.status in setOf("draft", "open") && app.me.can("cargo:write")) ActionButton(tr(Res.string.withdraw_listing), Look.Danger) { asking = true }
        }) {
            Refusal(action)
            Split(1f, 1.4f, left = {
                Facts(
                    tr(Res.string.price) to c.priceText(),
                    tr(Res.string.pricing_model) to code("pricing", c.pricingModel),
                    tr(Res.string.distance) to c.distanceKm?.let { f.kilometres(it) },
                    tr(Res.string.collect_at) to f.dateTime(c.collectAt),
                    tr(Res.string.deliver_by) to f.dateTime(c.deliverBy),
                    tr(Res.string.description) to c.description,
                    tr(Res.string.weight) to f.kilograms(c.weightKg),
                    tr(Res.string.volume) to f.number(c.volume, 1) + "\u00a0m³",
                    tr(Res.string.pallets) to c.pallets.takeIf { it > 0 }?.let { f.number(it) },
                    tr(Res.string.vehicle_types) to c.vehicleTypes.map { code("vehicle", it) }.joinToString(),
                    tr(Res.string.equipment) to c.equipment.map { code("equipment", it) }.joinToString(),
                    tr(Res.string.temperature) to listOfNotNull(c.tempMin, c.tempMax).takeIf { it.isNotEmpty() }?.joinToString(" – ") { f.number(it, 1) + "\u00a0°C" },
                    tr(Res.string.adr_class) to c.adrClass,
                    tr(Res.string.loading_requirements) to c.loading.map { code("handling", it) }.joinToString(),
                    tr(Res.string.unloading_requirements) to c.unloading.map { code("handling", it) }.joinToString(),
                    tr(Res.string.payment_terms) to tr(Res.string.payment_days, c.paymentDays),
                    tr(Res.string.shipper) to c.company.name,
                )
                c.instructions?.let { Section(tr(Res.string.instructions)) { Words(it) } }
            }, right = {
                Offers(c, mine) { cargo.reload() }
                if (mine && c.status == "open") Section(tr(Res.string.find_vehicles)) { Matches("/matching/cargo/$id", cargoSide = false) }
            })
        }
        if (asking) Confirm(tr(Res.string.withdraw_listing) + "?", null, tr(Res.string.withdraw_listing), action, danger = true, onDismiss = { asking = false }) {
            action.run {
                app.api.post<Unit>("/cargo/$id/withdraw")
                asking = false
                cargo.reload()
            }
        }
    }
}

/** Quotes for one cargo: the shipper compares and awards, a carrier quotes and negotiates. */
@Composable
private fun Offers(cargo: Cargo, mine: Boolean, onChanged: () -> Unit) {
    val app = LocalApp.current
    val f = LocalFormat.current
    val offers = load(cargo.id, live = setOf("offer")) { saved<List<Offer>>("/cargo/${cargo.id}/offers") }
    var order by rememberSaveable { mutableStateOf(OfferOrder.Price) }
    var quoting by remember { mutableStateOf(false) }
    var booking by remember { mutableStateOf(false) }
    var accepting by remember { mutableStateOf<Offer?>(null) }
    var countering by remember { mutableStateOf<Offer?>(null) }
    var history by remember { mutableStateOf<Offer?>(null) }
    val action = rememberAction()
    val changed = { offers.reload(); onChanged() }
    val sent = tr(Res.string.offer_sent)
    val quotes = app.me.can("offers:submit") && !mine && cargo.status == "open"
    val none = offers.value.orEmpty().none { it.open && it.carrier.id == app.me.companyId }

    Section(tr(Res.string.offers), actions = {
        if (mine && offers.value.orEmpty().size > 1) Switcher(OfferOrder.entries.map { Option(it.name, tr(Res.allStringResources.getValue("sort_$it"))) }, order.name) { order = OfferOrder.valueOf(it) }
        if (quotes && none) {
            if (cargo.instantBooking && cargo.price != null) ActionButton(tr(Res.string.accept_price), Look.Primary) { booking = true }
            ActionButton(tr(Res.string.make_offer), if (cargo.instantBooking) Look.Plain else Look.Primary) { quoting = true }
        }
    }) {
        if (accepting == null && !booking) Refusal(action)
        Loaded(offers) { list ->
            if (list.isEmpty()) Words(tr(Res.string.no_offers), color = Palette.Steel)
            for (offer in list.ranked(order)) {
                Column(Modifier.fillMaxWidth().padding(vertical = 8.dp), Arrangement.spacedBy(8.dp)) {
                    Row(Modifier.fillMaxWidth(), Arrangement.spacedBy(16.dp)) {
                        Column(Modifier.weight(1f)) {
                            Words(offer.carrier.name, style = Type.Strong)
                            Words(listOfNotNull(
                                offer.carrierScore?.let { tr(Res.string.rating) + ": " + tr(Res.string.rating_from, f.number(it, 1), offer.carrierShipments ?: 0) },
                                offer.insuranceAmount?.let { tr(Res.string.insurance) + ": " + f.money(it, offer.insuranceCurrency.orEmpty(), 0) },
                            ).joinToString(" · "), style = Type.Small)
                            Words("${tr(Res.string.collect_at)}: ${f.dateTime(offer.collectAt)} · ${tr(Res.string.delivery)}: ${f.dateTime(offer.deliverAt)}", style = Type.Small)
                            offer.conditions?.let { Words(it) }
                        }
                        Column(horizontalAlignment = Alignment.End) {
                            Words(f.money(offer.price, offer.currency), style = Type.Heading)
                            offer.pricePerKmEur?.let { Words(f.money(it, "EUR") + "/km", style = Type.Small) }
                            OfferState(offer, Alignment.End)
                        }
                    }
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(6.dp), itemVerticalAlignment = Alignment.CenterVertically) {
                        if (offer.awaits(app.me.companyId)) {
                            ActionButton(tr(Res.string.accept_offer), Look.Primary) { action.problem = null; accepting = offer }
                            ActionButton(tr(Res.string.counter_offer)) { countering = offer }
                            if (mine) ActionButton(tr(Res.string.reject_offer), Look.Danger, action.busy) { action.run { app.api.post<Unit>("/offers/${offer.id}/reject"); changed() } }
                        }
                        if (offer.open && offer.carrier.id == app.me.companyId) ActionButton(tr(Res.string.withdraw_offer), busy = action.busy) { action.run { app.api.post<Unit>("/offers/${offer.id}/withdraw"); changed() } }
                        LinkText(tr(Res.string.offer_history)) { history = offer }
                    }
                }
                Rule()
            }
        }
    }

    val terms = listOf(
        Field("price", Res.string.price, Input.Decimal, (countering?.price ?: cargo.price)?.let { f.number(it, 2) }.orEmpty()),
        Field("collect_at", Res.string.collect_at, Input.Moment, f.inputOf(countering?.collectAt ?: cargo.collectAt)),
        Field("deliver_at", Res.string.delivery, Input.Moment, f.inputOf(countering?.deliverAt ?: cargo.deliverBy)),
        Field("conditions", Res.string.conditions, Input.Block, countering?.conditions.orEmpty(), required = false),
    )
    if (quoting) FormDialog(
        tr(Res.string.make_offer), tr(Res.string.send),
        terms + Field("currency", Res.string.currency, Input.Pick, cargo.currency, Codes.Currencies) + Field("valid_hours", Res.string.valid_hours, Input.Whole, "24"),
        { quoting = false },
    ) {
        app.api.post<Offer>("/cargo/${cargo.id}/offers", it)
        app.say(sent)
        changed()
    }
    countering?.let { offer ->
        FormDialog(tr(Res.string.counter_offer), tr(Res.string.send), terms, { countering = null }) {
            app.api.post<Offer>("/offers/${offer.id}/counter", it)
            app.say(sent)
            changed()
        }
    }
    accepting?.let { offer ->
        val done = tr(Res.string.contract_done, "%c", "%s")
        Confirm(
            tr(Res.string.accept_question), tr(Res.string.accept_warning, if (mine) offer.carrier.name else cargo.company.name, f.money(offer.price, offer.currency)),
            tr(Res.string.accept_offer), action, onDismiss = { accepting = null },
        ) {
            action.run {
                val contract = app.api.post<Contract>("/offers/${offer.id}/accept")
                accepting = null
                app.say(done.replace("%c", contract.reference).replace("%s", contract.shipmentReference.orEmpty()))
                contract.shipmentId?.let { app.navigator.open(Route.ShipmentDetails(it)) } ?: changed()
            }
        }
    }
    if (booking) Confirm(
        tr(Res.string.book_question), tr(Res.string.accept_warning, cargo.company.name, cargo.priceText()), tr(Res.string.accept_price), action, onDismiss = { booking = false },
    ) {
        // A quote without a price of its own accepts the listed one; instant booking then concludes the contract at once.
        action.run {
            app.api.post<Offer>("/cargo/${cargo.id}/offers")
            booking = false
            changed()
        }
    }
    history?.let { offer ->
        Popup(tr(Res.string.offer_history), { history = null }) {
            Loaded(load(offer.id) { saved<List<OfferEvent>>("/offers/${offer.id}/history") }) { events ->
                Table(
                    events,
                    textCol(tr(Res.string.date)) { f.dateTime(it.at) },
                    textCol(tr(Res.string.event)) { code("offer_action", it.action) },
                    textCol(tr(Res.string.company), 1.3f) { if (it.actor == offer.carrier.id) offer.carrier.name else cargo.company.name },
                    textCol(tr(Res.string.price), end = true) { f.money(it.price, it.currency) },
                )
            }
        }
    }
}

/** Results of the matching engine with the reasons behind every score. */
@Composable
fun Matches(path: String, cargoSide: Boolean) {
    val app = LocalApp.current
    val f = LocalFormat.current
    val action = rememberAction()
    val said = tr(Res.string.match_proposed)
    val proposed = remember { mutableStateListOf<String>() }
    var open by remember { mutableStateOf<String?>(null) }
    Loaded(load(path) { Fetched(app.api.get<Matches>(path, "limit" to 10)) }) { result ->
        Words(tr(Res.string.considered, result.considered, result.matches.size), color = Palette.Steel)
        Refusal(action)
        if (result.matches.isEmpty()) {
            Words(tr(Res.string.no_matches))
            Words(result.excluded.filterValues { it > 0 }.map { (reason, n) -> "${code("exclusion", reason)}: $n" }.joinToString(" · "), style = Type.Small)
        }
        for (match in result.matches) {
            val id = if (cargoSide) match.cargo.id else match.vehicle.id
            Column(Modifier.fillMaxWidth().padding(vertical = 8.dp), Arrangement.spacedBy(8.dp)) {
                Row(Modifier.fillMaxWidth(), Arrangement.spacedBy(16.dp), Alignment.CenterVertically) {
                    Column(Modifier.width(56.dp)) {
                        Words(f.number(match.score), style = Type.Figure)
                        Meter(match.score / 100)
                    }
                    Column(Modifier.weight(1f)) {
                        if (cargoSide) Stacked(lane(match.cargo.origin, match.cargo.destination), "${match.cargo.company.name} · ${match.cargo.description}")
                        else Stacked("${code("vehicle", match.vehicle.vehicle.type)} · ${match.vehicle.company.name}", "${match.vehicle.current.name} · ${f.dateTime(match.vehicle.from)}")
                        Words("${tr(Res.string.empty_running)}: ${f.kilometres(match.emptyKm)} · ${tr(Res.string.transit_time)}: ${f.duration(match.transitMinutes)}", style = Type.Small)
                    }
                    Column(horizontalAlignment = Alignment.End) {
                        Words(f.money(match.price, "EUR", 0), style = Type.Strong)
                        Words("${tr(Res.string.estimated_margin)}: ${f.money(match.margin, "EUR", 0)}", style = Type.Small)
                    }
                }
                FlowRow(horizontalArrangement = Arrangement.spacedBy(14.dp), itemVerticalAlignment = Alignment.CenterVertically) {
                    if (app.me.can("cargo:write", "capacity:write")) ActionButton(tr(Res.string.match_propose), busy = action.busy, enabled = id !in proposed) {
                        action.run {
                            app.api.post<Proposal>("/matching/proposals", fields("listing_id" to match.cargo.id, "availability_id" to match.vehicle.id))
                            proposed += id
                            app.say(said)
                        }
                    }
                    LinkText(tr(Res.string.why)) { open = if (open == id) null else id }
                }
                if (open == id) Split(left = {
                    Column(verticalArrangement = Arrangement.spacedBy(7.dp)) {
                        for (part in match.components) Column {
                            Row(Modifier.fillMaxWidth(), Arrangement.SpaceBetween) {
                                Words(code("component", part.name), style = Type.Small)
                                Words("${f.number(part.points, 1)} / ${f.number(part.max)}", style = Type.Small)
                            }
                            Meter(part.points / part.max)
                        }
                    }
                }, right = {
                    Facts(
                        tr(Res.string.cost_fuel) to f.money(match.fuel, "EUR"),
                        tr(Res.string.cost_toll) to f.money(match.toll, "EUR"),
                        tr(Res.string.cost_driver) to f.money(match.driver, "EUR"),
                        tr(Res.string.cost_vehicle) to f.money(match.vehicleCost, "EUR"),
                        tr(Res.string.transport_cost) to f.money(match.operatingCost, "EUR"),
                    )
                })
            }
            Rule()
        }
    }
}
