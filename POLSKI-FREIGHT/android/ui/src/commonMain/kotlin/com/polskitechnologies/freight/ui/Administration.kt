package com.polskitechnologies.freight.ui

import androidx.compose.foundation.layout.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.polskitechnologies.freight.data.fields
import com.polskitechnologies.freight.domain.*
import com.polskitechnologies.freight.localisation.*
import com.polskitechnologies.freight.localisation.Res
import com.polskitechnologies.freight.navigation.Route
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

private enum class Desk { Companies, Disputes, Revenue, Tax, Audit }

@Composable
fun AdministrationScreen() {
    var tab by rememberSaveable { mutableStateOf(Desk.Companies) }
    Page(tr(Res.string.area_Administration)) {
        Tabs(
            listOf(
                Desk.Companies to tr(Res.string.companies), Desk.Disputes to tr(Res.string.disputes), Desk.Revenue to tr(Res.string.platform_revenue),
                Desk.Tax to tr(Res.string.tax_rules), Desk.Audit to tr(Res.string.audit_log),
            ), tab,
        ) { tab = it }
        when (tab) {
            Desk.Companies -> Companies()
            Desk.Disputes -> DisputeDesk()
            Desk.Revenue -> Revenue()
            Desk.Tax -> TaxRules()
            Desk.Audit -> AuditLog()
        }
    }
}

@Composable
private fun Companies() {
    val app = LocalApp.current
    val f = LocalFormat.current
    var query by rememberSaveable { mutableStateOf("") }
    var state by rememberSaveable { mutableStateOf("") }
    var judging by remember { mutableStateOf<Pair<Company, String>?>(null) }
    var crediting by remember { mutableStateOf<Company?>(null) }
    val pending = load { saved<List<Company>>("/companies", "verification" to "pending", "limit" to 100) }
    val companies = load(query, state) { saved<List<Company>>("/companies", "q" to query.trim(), "verification" to state, "limit" to 100) }
    pending.value?.takeIf { it.isNotEmpty() }?.let { Remark(tr(Res.string.waiting_verification, it.size)) }
    FlowRow(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        TextInput(tr(Res.string.search), query, Modifier.width(240.dp)) { query = it }
        Select(tr(Res.string.status), options("verification", listOf("pending", "verified", "rejected", "suspended")), state, Modifier.width(220.dp), optional = true) { state = it }
    }
    Loaded(companies) { rows ->
        Table(
            rows,
            Col(tr(Res.string.company), 1.6f) { Stacked(it.name, "${it.city}, ${it.country} · ${it.vatId}") },
            textCol(tr(Res.string.type)) { code("kind", it.kind) },
            Col(tr(Res.string.licence_no), 1.4f) { c -> c.carrier?.let { Stacked("${it.licence} (${f.date(it.licenceUntil)})", "${tr(Res.string.insurance)} ${f.money(it.insurance, it.currency, 0)}, ${f.date(it.insuredUntil)}") } },
            textCol(tr(Res.string.rating), .6f, end = true) { c -> c.performance?.let { f.number(it.score, 1) } ?: "–" },
            Col(tr(Res.string.status), 1.1f) { Tag(code("verification", it.verification), when (it.verification) { "verified" -> Tone.Neutral; "pending" -> Tone.Active; else -> Tone.Alert }) },
            Col("", 1.7f, end = true) { c ->
                if (c.kind != "platform") FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    if (c.verification != "verified") ActionButton(tr(Res.string.verify), Look.Primary) { judging = c to "verified" }
                    if (c.verification == "pending") ActionButton(tr(Res.string.reject)) { judging = c to "rejected" }
                    if (c.verification == "verified") ActionButton(tr(Res.string.suspend)) { judging = c to "suspended" }
                    if (c.shipper != null) ActionButton(tr(Res.string.set_credit)) { crediting = c }
                }
            },
        )
    }
    judging?.let { (company, verdict) ->
        FormDialog(
            "${company.name}: ${code("verification", verdict)}", tr(Res.string.save),
            listOf(Field("evidence", Res.string.verification_evidence, Input.Block)), { judging = null }, tr(Res.string.verification_note), danger = verdict != "verified",
        ) {
            app.api.post<Company>("/companies/${company.id}/verification", JsonObject(it + ("verification" to JsonPrimitive(verdict))))
            companies.reload()
            pending.reload()
        }
    }
    crediting?.let { company ->
        FormDialog(
            "${tr(Res.string.credit_limit)}: ${company.name}", tr(Res.string.save),
            listOf(
                Field("credit_limit", Res.string.credit_limit, Input.Decimal, f.number(company.shipper!!.limit)),
                Field("credit_currency", Res.string.currency, Input.Pick, company.shipper!!.currency, Codes.Currencies),
                Field("payment_terms_days", Res.string.payment_terms, Input.Whole, "${company.shipper!!.days}"),
            ), { crediting = null },
        ) {
            app.api.put<Company>("/companies/${company.id}/credit", it)
            companies.reload()
        }
    }
}

@Composable
private fun DisputeDesk() {
    val app = LocalApp.current
    val f = LocalFormat.current
    var resolving by remember { mutableStateOf<Dispute?>(null) }
    val disputes = load(live = setOf("shipment_status")) { saved<List<Dispute>>("/disputes") }
    Loaded(disputes) { rows ->
        Table(
            rows,
            Col(tr(Res.string.category), 1f) { Stacked(code("dispute", it.category), f.dateTime(it.at)) },
            Col(tr(Res.string.description), 2f) { Stacked(it.description, it.resolution) },
            textCol(tr(Res.string.claimed_amount), end = true) { d -> d.amount?.let { f.money(it, d.currency) } ?: "–" },
            Col(tr(Res.string.status), 1f) { Tag(code("dispute_status", it.status), if (it.status == "resolved") Tone.Done else Tone.Alert) },
            Col("", 1.3f, end = true) { d ->
                FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    ActionButton(tr(Res.string.shipment)) { app.navigator.open(Route.ShipmentDetails(d.shipmentId)) }
                    if (d.status != "resolved") ActionButton(tr(Res.string.resolve_dispute), Look.Primary) { resolving = d }
                }
            },
            empty = tr(Res.string.no_disputes),
        )
    }
    resolving?.let { dispute ->
        FormDialog(
            tr(Res.string.resolve_dispute), tr(Res.string.save),
            listOf(
                Field("outcome", Res.string.outcome, Input.Pick, options = options("dispute_outcome", listOf("resume", "completed", "cancelled"))),
                Field("resolution", Res.string.resolution, Input.Block),
            ), { resolving = null },
        ) {
            app.api.post<Dispute>("/disputes/${dispute.id}/resolve", it)
            disputes.reload()
        }
    }
}

@Composable
private fun Revenue() {
    val app = LocalApp.current
    val f = LocalFormat.current
    var editing by remember { mutableStateOf<FeeRule?>(null) }
    val rules = load { saved<List<FeeRule>>("/admin/fee-rules") }
    Loaded(load { saved<PlatformRevenue>("/admin/revenue", "days" to 365) }) { r ->
        Figures(
            tr(Res.string.earned) to f.money(r.total, r.currency),
            tr(Res.string.accrued) to f.money(r.accrued, r.currency),
            tr(Res.string.contract_volume) to f.money(r.volume, r.currency, 0),
            tr(Res.string.effective_rate) to (r.rate?.let { f.percent(it, 2) } ?: "–"),
        )
        if (r.monthly.size > 1) LineChart(tr(Res.string.platform_revenue), r.monthly.map { f.month(it.month) }, tr(Res.string.date), listOf(Series(tr(Res.string.earned), Palette.SeriesA, r.monthly.map { it.amount })), { f.money(it, r.currency) }, { f.number(it) })
    }
    Section(tr(Res.string.fees)) {
        // The example from the revenue model: 3 % of 1500 € is 45 €.
        rules.value?.firstOrNull { it.stream == "booking_commission" && it.account == null && it.category == null }?.let {
            Words(tr(Res.string.flat_fee_example, f.money(1500.0, "EUR", 0), f.money(1500 * it.percent / 100 + if (it.currency == "EUR") it.flat else 0.0, "EUR")), color = Palette.Steel)
        }
        Loaded(rules) { rows ->
            Table(
                rows,
                Col(tr(Res.string.type), 1.6f) { Stacked(code("stream", it.stream), listOfNotNull(it.account?.let { a -> code("account", a) }, it.category?.let { c -> code("market", c) }).joinToString(" · ")) },
                textCol(tr(Res.string.fee_percent_short), .8f, end = true) { f.percent(it.percent / 100, 2) },
                textCol(tr(Res.string.fee_flat), end = true) { f.money(it.flat, it.currency) },
                Col("", .7f, end = true) { LinkText(tr(Res.string.edit)) { editing = it } },
            )
        }
    }
    editing?.let { rule ->
        FormDialog(
            code("stream", rule.stream), tr(Res.string.save),
            listOf(
                Field("percent", Res.string.fee_percent_short, Input.Decimal, f.number(rule.percent, 2)),
                Field("flat_amount", Res.string.fee_flat, Input.Decimal, f.number(rule.flat, 2)),
                Field("currency", Res.string.currency, Input.Pick, rule.currency, Codes.Currencies),
            ), { editing = null },
        ) {
            app.api.put<FeeRule>("/admin/fee-rules", JsonObject(it + fields("stream" to rule.stream, "account_type" to rule.account, "category" to rule.category)))
            rules.reload()
        }
    }
}

@Composable
private fun TaxRules() {
    val app = LocalApp.current
    val f = LocalFormat.current
    var editing by remember { mutableStateOf<TaxRule?>(null) }
    val rules = load { saved<List<TaxRule>>("/tax-rules") }
    Remark(tr(Res.string.vat_note))
    Loaded(rules) { rows ->
        Table(
            rows,
            textCol(tr(Res.string.tax_code), 1.2f) { it.code },
            textCol(tr(Res.string.vat_rate), .6f, end = true) { f.percent(it.rate / 100) },
            textCol(tr(Res.string.note), 3f) { inLanguage(it.notePl, it.noteEn) },
            Col("", .6f, end = true) { LinkText(tr(Res.string.edit)) { editing = it } },
        )
    }
    editing?.let { rule ->
        FormDialog(
            rule.code, tr(Res.string.save),
            listOf(Field("rate", Res.string.vat_rate, Input.Decimal, f.number(rule.rate, 2)), Field("note_pl", Res.string.note_polish, Input.Block, rule.notePl), Field("note_en", Res.string.note_english, Input.Block, rule.noteEn)),
            { editing = null },
        ) {
            app.api.put<TaxRule>("/admin/tax-rules/${rule.code}", it)
            rules.reload()
        }
    }
}

@Composable
private fun AuditLog() {
    val f = LocalFormat.current
    var action by rememberSaveable { mutableStateOf("") }
    TextInput(tr(Res.string.event), action, Modifier.width(260.dp)) { action = it }
    Loaded(load(action) { saved<List<AuditEntry>>("/audit", "action" to action.trim(), "limit" to 100) }) { rows ->
        Table(
            rows,
            textCol(tr(Res.string.date), 1f) { f.dateTime(it.at) },
            textCol(tr(Res.string.event), 1f) { it.action },
            Col(tr(Res.string.`object`), 1.4f) { Stacked(it.entity, it.entityId) },
            textCol(tr(Res.string.details), 2f) { row -> row.data.entries.joinToString(" · ") { (key, value) -> "$key: ${(value as? JsonPrimitive)?.content ?: value}" } },
        )
    }
}
