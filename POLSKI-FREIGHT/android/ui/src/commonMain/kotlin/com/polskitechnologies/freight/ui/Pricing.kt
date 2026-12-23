package com.polskitechnologies.freight.ui

import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import com.polskitechnologies.freight.domain.*
import com.polskitechnologies.freight.localisation.*
import com.polskitechnologies.freight.localisation.Res
import kotlinx.serialization.json.*

@Composable
fun PricingScreen() {
    val app = LocalApp.current
    val f = LocalFormat.current
    val places = placeOptions()
    val byName = { polish: String -> app.places.firstOrNull { it.namePl == polish }?.id.orEmpty() }
    // The worked example from the product description: 575 km, a price of 1150 and costs of 850 leave 300.
    val form = rememberForm(
        fields = listOf(
            Field("origin_id", Res.string.loading_place, Input.Pick, byName("Warszawa"), places, required = false),
            Field("destination_id", Res.string.unloading_place, Input.Pick, byName("Berlin"), places, required = false),
            Field("distance_km", Res.string.distance_km, Input.Decimal, "575", required = false),
            Field("empty_km", Res.string.empty_km, Input.Decimal, "0"),
            Field("price_eur", Res.string.own_price, Input.Decimal, f.number(1150.0), required = false),
            Field("operating_cost_eur", Res.string.operating_cost_input, Input.Decimal, "850", required = false),
            Field("vehicle_type", Res.string.type, Input.Pick, "curtainsider", options("vehicle", Codes.Vehicles)),
            Field("weight_kg", Res.string.weight_kg, Input.Decimal, f.number(18000.0)),
            Field("volume_m3", Res.string.volume_m3, Input.Decimal, "60"),
            Field("pallets", Res.string.pallets, Input.Whole, "24"),
            Field("fuel_eur_l", Res.string.fuel_price, Input.Decimal, required = false),
            Field("consumption_l_100km", Res.string.consumption, Input.Decimal, required = false),
            Field("toll_eur", Res.string.toll_eur, Input.Decimal, "105"),
            Field("driver_eur_h", Res.string.driver_cost_h, Input.Decimal, "15"),
            Field("running_eur_km", Res.string.running_cost, Input.Decimal, required = false),
            Field("loading_minutes", Res.string.loading_minutes, Input.Decimal, "60"),
            Field("unloading_minutes", Res.string.unloading_minutes, Input.Decimal, "60"),
            Field("waiting_minutes", Res.string.waiting_minutes, Input.Decimal, "0"),
            Field("urgency", Res.string.urgency, Input.Pick, "standard", options("urgency", listOf("standard", "express", "critical"))),
            Field("return_load_probability", Res.string.return_probability, Input.Decimal, "70"),
            Field("target_margin", Res.string.target_margin, Input.Decimal, "15"),
            Field("overhead_percent", Res.string.overhead_percent, Input.Decimal, "8"),
            Field("marketplace_fee_percent", Res.string.fee_percent, Input.Decimal, required = false),
            Field("currency", Res.string.currency, Input.Pick, "EUR", Codes.Currencies),
        ),
    )
    val action = rememberAction()
    var quote by remember { mutableStateOf<Quote?>(null) }
    var curves by remember { mutableStateOf<Map<String, List<CurvePoint>>>(emptyMap()) }
    var market by remember { mutableStateOf<PriceEstimate?>(null) }
    val calculate = {
        form.json()?.let { typed ->
            // People enter percentages; the API takes shares.
            val body = JsonObject(typed + listOf("return_load_probability", "target_margin").associateWith { JsonPrimitive(typed.getValue(it).jsonPrimitive.double / 100) })
            action.run {
                quote = app.api.post<Quote>("/pricing/quote", body)
                curves = app.api.post<Map<String, List<CurvePoint>>>("/pricing/simulate", body)
                val from = form.values["origin_id"].orEmpty()
                val to = form.values["destination_id"].orEmpty()
                market = if (from.isEmpty() || to.isEmpty() || from == to || !app.me.can("analytics:read")) null
                else app.api.get<PriceEstimate>("/analytics/price", "origin_id" to from, "destination_id" to to, "vehicle_type" to form.values["vehicle_type"], "weight_kg" to (f.parse(form.values["weight_kg"].orEmpty()) ?: 0.0).toInt().coerceAtLeast(1))
            }
        }
        Unit
    }
    LaunchedEffect(Unit) { calculate() }
    Page(tr(Res.string.area_Pricing), tr(Res.string.example_note)) {
        Split(1f, 1.2f, left = {
            Section(tr(Res.string.inputs)) {
                FormFields(form, action)
                ActionButton(tr(Res.string.calculate), Look.Primary, action.busy, onClick = calculate)
                Refusal(action)
            }
        }, right = {
            quote?.let { Result(it) }
            market?.let { estimate ->
                Section(tr(Res.string.market_price)) {
                    Facts(
                        tr(Res.string.market_price) to "${f.money(estimate.price, "EUR", 0)} (${f.money(estimate.rate, "EUR")}/km)",
                        tr(Res.string.price_range) to "${f.money(estimate.low, "EUR", 0)} – ${f.money(estimate.high, "EUR", 0)}",
                    )
                    Words(tr(Res.string.market_price_note, f.number(estimate.quality.error, 2)) + " " + tr(Res.string.synthetic_rates), style = Type.Small)
                }
            }
            if (curves.isNotEmpty()) Simulator(curves)
        })
    }
}

@Composable
private fun Result(quote: Quote) {
    val f = LocalFormat.current
    val r = quote.result
    val eur = { value: Double -> f.money(value, "EUR") }
    Section(tr(Res.string.result)) {
        Figures(
            tr(Res.string.price) to eur(r.price),
            tr(Res.string.rate_km) to eur(r.perKm),
            tr(Res.string.transport_cost) to eur(r.cost.total),
            tr(Res.string.contribution) to eur(r.contribution),
        )
        Split(left = {
            Facts(
                tr(Res.string.cost_fuel) to eur(r.cost.fuel),
                tr(Res.string.cost_toll) to eur(r.cost.toll),
                tr(Res.string.cost_driver) to eur(r.cost.driver),
                tr(Res.string.cost_vehicle) to eur(r.cost.vehicle),
                tr(Res.string.cost_adjustment) to eur(r.cost.adjustment).takeIf { r.cost.adjustment != 0.0 },
                tr(Res.string.transport_cost) to eur(r.cost.total),
            )
        }, right = {
            Facts(
                tr(Res.string.contribution) to eur(r.contribution),
                tr(Res.string.overheads) to eur(-r.overheads),
                tr(Res.string.marketplace_fee) to eur(-r.fee),
                tr(Res.string.net_profit) to eur(r.netProfit),
                tr(Res.string.margin) to f.percent(r.margin, 1),
                tr(Res.string.suggested_price) to eur(r.suggested),
            )
        })
        Facts(
            quote.currency to f.money(quote.converted, quote.currency).takeIf { quote.currency != "EUR" },
            tr(Res.string.per_tonne) to r.perTonne?.let(eur),
            tr(Res.string.per_pallet) to r.perPallet?.let(eur),
            tr(Res.string.per_cbm) to r.perCbm?.let(eur),
        )
        Words(tr(Res.string.contribution_note), style = Type.Small)
    }
}

/** How price, cost and contribution react when one input changes and the others stay. */
@Composable
private fun Simulator(curves: Map<String, List<CurvePoint>>) {
    val f = LocalFormat.current
    var curve by rememberSaveable { mutableStateOf("fuel_price") }
    val points = curves[curve].orEmpty()
    val names = listOf("fuel_price", "distance", "utilisation").map { Option(it, tr(Res.allStringResources.getValue("curve_$it"))) }
    Switcher(names, curve) { curve = it }
    val xs = points.map { p ->
        when (curve) {
            "fuel_price" -> f.number(p.x, 2)
            "distance" -> f.number(p.x)
            else -> f.percent(p.x)
        }
    }
    LineChart(
        tr(Res.string.simulator), xs, names.first { it.value == curve }.label,
        listOf(Series(tr(Res.string.revenue), Palette.SeriesA, points.map { it.revenue }), Series(tr(Res.string.transport_cost), Palette.SeriesB, points.map { it.cost })),
        value = { f.money(it, "EUR", 0) }, axis = { f.number(it) },
    )
}
