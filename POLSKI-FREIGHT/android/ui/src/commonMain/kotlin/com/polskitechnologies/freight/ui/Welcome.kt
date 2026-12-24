package com.polskitechnologies.freight.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import com.polskitechnologies.freight.core.Language
import com.polskitechnologies.freight.core.Problem
import com.polskitechnologies.freight.data.Services
import com.polskitechnologies.freight.domain.PublicTracking
import com.polskitechnologies.freight.localisation.*
import com.polskitechnologies.freight.localisation.Res
import com.polskitechnologies.freight.maps.*
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

private enum class Door { SignIn, Register, Track }

/** What people see before they sign in: the door to the platform and the public tracking of a shipment. */
@Composable
fun Welcome(services: Services, onLanguage: (Language) -> Unit) {
    var door by remember { mutableStateOf(Door.SignIn) }
    val compact = LocalCompact.current
    val brand: @Composable (Modifier) -> Unit = { modifier ->
        Column(modifier.background(Palette.Navy).padding(if (compact) 20.dp else 44.dp), if (compact) Arrangement.spacedBy(6.dp) else Arrangement.SpaceBetween) {
            Words("POLSKI FREIGHT", style = Type.Heading, color = Color.White)
            Words(tr(Res.string.slogan), style = if (compact) Type.Body else Type.Figure, color = Color.White)
            if (!compact) Words("POLSKI TECHNOLOGIES", style = Type.Small, color = Palette.OnNavy)
        }
    }
    val body: @Composable () -> Unit = {
        Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(if (compact) 20.dp else 44.dp), Arrangement.spacedBy(20.dp)) {
            Row(Modifier.fillMaxWidth(), Arrangement.End) { LanguageChoice(Palette.Navy, onLanguage) }
            when (door) {
                Door.SignIn -> SignIn(services)
                Door.Register -> Register(services)
                Door.Track -> TrackPublicly(services)
            }
            Rule()
            FlowRow(horizontalArrangement = Arrangement.spacedBy(24.dp)) {
                if (door != Door.SignIn) LinkText(tr(Res.string.have_account)) { door = Door.SignIn }
                if (door != Door.Register) LinkText(tr(Res.string.create_account)) { door = Door.Register }
                if (door != Door.Track) LinkText(tr(Res.string.track_shipment)) { door = Door.Track }
            }
        }
    }
    if (compact) Column {
        brand(Modifier.fillMaxWidth())
        body()
    } else Row {
        brand(Modifier.weight(.8f).fillMaxHeight())
        Box(Modifier.weight(1.2f)) { body() }
    }
}

@Composable
private fun SignIn(services: Services) {
    var email by remember { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    var mfa by remember { mutableStateOf<String?>(null) }
    var server by remember { mutableStateOf<String?>(null) }
    val action = rememberAction()
    val enter = {
        action.run {
            server?.let { if (it != services.api.session.value.server) services.api.useServer(it) }
            try {
                services.repository.signIn(email, password, mfa)
            } catch (problem: Problem) {
                if (problem.code == "mfa_required" && mfa == null) mfa = "" else throw problem
            }
        }
    }
    Column(Modifier.widthIn(max = 420.dp), Arrangement.spacedBy(14.dp)) {
        Words(tr(Res.string.sign_in), style = Type.Title)
        TextInput(tr(Res.string.email), email, keyboard = KeyboardType.Email) { email = it }
        TextInput(tr(Res.string.password), password, secret = true, onDone = enter) { password = it }
        mfa?.let { code -> TextInput(tr(Res.string.mfa_code), code, keyboard = KeyboardType.Number, onDone = enter) { mfa = it } }
        server?.let { address -> TextInput(tr(Res.string.server_address), address, keyboard = KeyboardType.Uri) { server = it } }
        Refusal(action)
        FlowRow(horizontalArrangement = Arrangement.spacedBy(16.dp), itemVerticalAlignment = Alignment.CenterVertically) {
            ActionButton(tr(Res.string.sign_in), Look.Primary, action.busy, email.isNotBlank() && password.isNotEmpty(), onClick = enter)
            if (server == null) LinkText(tr(Res.string.server), color = Palette.Steel) { server = services.api.session.value.server }
        }
    }
}

@Composable
private fun Register(services: Services) {
    val kinds = options("kind", listOf("shipper", "carrier", "forwarder", "warehouse", "port", "rail_operator"))
    val countries = options("country", Codes.Countries)
    val carries = { values: Map<String, String> -> values["company_kind"] in setOf("carrier", "forwarder", "rail_operator") }
    val rule = tr(Res.string.password_rule)
    val language = LocalFormat.current.language
    val form = rememberForm(
        fields = listOf(
            Field("full_name", Res.string.full_name),
            Field("email", Res.string.email),
            Field("password", Res.string.password, Input.Secret, hint = rule),
            Field("company_kind", Res.string.company_kind, Input.Pick, options = kinds),
            Field("company_name", Res.string.company_name),
            Field("vat_id", Res.string.vat_id),
            Field("country", Res.string.country, Input.Pick, "PL", countries),
            Field("city", Res.string.city),
            Field("registration_no", Res.string.registration_no, required = false),
            Field("currency", Res.string.currency, Input.Pick, "PLN", Codes.Currencies),
            Field("licence_no", Res.string.licence_no, shownWhen = carries),
            Field("licence_valid_until", Res.string.licence_until, Input.Day, shownWhen = carries),
            Field("insurance_policy_no", Res.string.insurance_policy, shownWhen = carries),
            Field("insurance_amount", Res.string.insurance_amount, Input.Decimal, shownWhen = carries),
            Field("insurance_currency", Res.string.currency, Input.Pick, "EUR", Codes.Currencies, shownWhen = carries),
            Field("insurance_valid_until", Res.string.insurance_until, Input.Day, shownWhen = carries),
        ),
    )
    val action = rememberAction()
    Column(Modifier.widthIn(max = 720.dp), Arrangement.spacedBy(14.dp)) {
        Words(tr(Res.string.create_account), style = Type.Title)
        Words(tr(Res.string.register_note), color = Palette.Steel)
        FormFields(form, action)
        Refusal(action)
        ActionButton(tr(Res.string.create_account), Look.Primary, action.busy) {
            form.json()?.let { entered ->
                val (carrier, company) = entered.entries.partition { it.key.startsWith("licence") || it.key.startsWith("insurance") }
                val body = company.associate { it.key to it.value } + ("locale" to JsonPrimitive(language.tag)) +
                    if (carrier.isEmpty()) emptyMap() else mapOf("carrier" to JsonObject(carrier.associate { it.key to it.value }))
                action.run { services.repository.register(JsonObject(body)) }
            }
        }
    }
}

@Composable
private fun TrackPublicly(services: Services) {
    var reference by remember { mutableStateOf("") }
    var found by remember { mutableStateOf<PublicTracking?>(null) }
    var missing by remember { mutableStateOf(false) }
    val action = rememberAction()
    val format = LocalFormat.current
    val find = {
        action.run {
            found = null
            missing = false
            try {
                found = services.api.get<PublicTracking>("/public/track/${reference.trim().uppercase()}")
            } catch (problem: Problem) {
                if (problem.code == "not_found") missing = true else throw problem
            }
        }
    }
    Column(Modifier.widthIn(max = 720.dp), Arrangement.spacedBy(14.dp)) {
        Words(tr(Res.string.track_shipment), style = Type.Title)
        TextInput(tr(Res.string.track_hint), reference, onDone = find) { reference = it }
        ActionButton(tr(Res.string.search), Look.Primary, action.busy, reference.isNotBlank(), onClick = find)
        Refusal(action)
        if (missing) Remark(tr(Res.string.tracking_not_found), alert = true)
        found?.let { shipment ->
            Words(code("status", shipment.status), style = Type.Figure)
            Facts(
                tr(Res.string.route) to "${shipment.origin} → ${shipment.destination}",
                tr(if (shipment.deliveredAt == null) Res.string.eta else Res.string.delivered_on) to format.dateTime(shipment.deliveredAt ?: shipment.eta ?: shipment.scheduled),
                tr(Res.string.progress) to shipment.progress?.let { format.percent(it) },
            )
            if (shipment.simulated) Remark(tr(Res.string.tracking_simulated))
            val ends = listOf(shipment.originPoint, shipment.destinationPoint).map { it.point }
            FreightMap(
                Scene(
                    listOfNotNull(
                        Mark("origin", ends[0], Symbol.Collection),
                        Mark("destination", ends[1], Symbol.Delivery),
                        shipment.position?.let { Mark("vehicle", GeoPoint(it.lat, it.lon), Symbol.VehicleInTransit) },
                    ),
                    listOf(MapPath(ends, PathStyle.Planned)),
                ),
                null, {}, ends, null, Modifier.fillMaxWidth().height(320.dp),
            )
            Facts(*shipment.milestones.map { code("status", it.status) to format.dateTime(it.at) }.toTypedArray())
        }
    }
}
