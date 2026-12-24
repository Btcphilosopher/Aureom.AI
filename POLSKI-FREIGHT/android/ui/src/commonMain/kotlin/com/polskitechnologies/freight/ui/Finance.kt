package com.polskitechnologies.freight.ui

import androidx.compose.foundation.layout.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.polskitechnologies.freight.domain.*
import com.polskitechnologies.freight.localisation.*
import com.polskitechnologies.freight.localisation.Res
import com.polskitechnologies.freight.navigation.Route
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

private enum class Books { Overview, Invoices, Payments, Costs, Vat }

@Composable
fun FinanceScreen() {
    var tab by rememberSaveable { mutableStateOf(Books.Overview) }
    Page(tr(Res.string.area_Finance)) {
        Tabs(
            listOf(
                Books.Overview to tr(Res.string.settlement), Books.Invoices to tr(Res.string.invoices), Books.Payments to tr(Res.string.payments),
                Books.Costs to tr(Res.string.profitability), Books.Vat to tr(Res.string.vat_register),
            ), tab,
        ) { tab = it }
        when (tab) {
            Books.Overview -> Balance()
            Books.Invoices -> Invoices()
            Books.Payments -> Payments()
            Books.Costs -> Costs()
            Books.Vat -> VatRegister()
        }
    }
}

@Composable
private fun Balance() {
    val f = LocalFormat.current
    val app = LocalApp.current
    var currency by rememberSaveable { mutableStateOf(app.me.currency) }
    var days by rememberSaveable { mutableStateOf("90") }
    FlowRow(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp), itemVerticalAlignment = Alignment.Bottom) {
        Switcher(listOf("30", "90", "365").map { Option(it, tr(Res.string.period_days, it)) }, days) { days = it }
        Select(tr(Res.string.currency), Codes.Currencies, currency, Modifier.width(110.dp)) { currency = it }
    }
    Loaded(load(days, currency) { saved<FinanceOverview>("/finance/overview", "days" to days, "currency" to currency) }) { o ->
        val money = { value: Double -> f.money(value, o.currency) }
        Figures(tr(Res.string.revenue) to money(o.revenue), tr(Res.string.expenses_total) to money(o.expensesTotal), tr(Res.string.contribution) to money(o.contribution))
        Words(tr(Res.string.contribution_note), style = Type.Small)
        Split(left = {
            for ((title, side) in listOf(tr(Res.string.receivable) to o.receivable, tr(Res.string.payable) to o.payable)) Section(title) {
                Facts(
                    tr(Res.string.not_due) to money(side.notDue),
                    tr(Res.string.overdue_30) to money(side.upTo30),
                    tr(Res.string.overdue_60) to money(side.upTo60),
                    tr(Res.string.overdue_more) to money(side.over60),
                    tr(Res.string.total) to money(side.total),
                )
            }
            if (o.creditLimit != null && o.creditUsed != null) Section(tr(Res.string.credit_limit)) {
                Words("${tr(Res.string.credit_used)}: ${f.money(o.creditUsed!!, o.creditCurrency.orEmpty())} / ${f.money(o.creditLimit!!, o.creditCurrency.orEmpty())}")
                Meter(if (o.creditLimit!! > 0) o.creditUsed!! / o.creditLimit!! else 1.0)
            }
        }, right = {
            Section(tr(Res.string.expenses)) { Bars(o.expenses.map { (category, sum) -> code("expense", category) to sum }.sortedByDescending { it.second }, money) }
            val schedule = load { saved<List<ScheduledPayment>>("/finance/payment-schedule") }
            if (!schedule.value.isNullOrEmpty()) Section(tr(Res.string.payment_schedule)) {
                Table(
                    schedule.value!!,
                    textCol(tr(Res.string.due_on)) { f.date(it.dueOn) },
                    Col(tr(Res.string.carrier), 1.6f) { Stacked(it.carrier, it.reference + if (it.expected) " (${tr(Res.string.expected_invoice)})" else "") },
                    textCol(tr(Res.string.amount), end = true) { f.money(it.amount, it.currency) },
                )
            }
        })
    }
}

@Composable
private fun Invoices() {
    val app = LocalApp.current
    val f = LocalFormat.current
    val writes = app.me.can("finance:write")
    var direction by rememberSaveable { mutableStateOf("issued") }
    var openOnly by rememberSaveable { mutableStateOf(false) }
    var chosen by remember { mutableStateOf<Invoice?>(null) }
    val invoices = load(direction, openOnly) { saved<List<Invoice>>("/finance/invoices", "direction" to direction, "open_only" to openOnly, "limit" to 100) }
    FlowRow(horizontalArrangement = Arrangement.spacedBy(16.dp), itemVerticalAlignment = Alignment.CenterVertically) {
        Switcher(listOf(Option("issued", tr(Res.string.issued)), Option("received", tr(Res.string.received))), direction) { direction = it }
        Check(tr(Res.string.to_pay), openOnly) { openOnly = it }
    }
    Loaded(invoices) { rows ->
        Table(
            rows,
            Col(tr(Res.string.invoice), 1.2f) { Stacked(it.number, f.date(it.issuedOn)) },
            textCol(tr(Res.string.counterparty), 1.6f) { if (direction == "issued") it.recipient.name else it.issuer.name },
            Col(tr(Res.string.due_on), 1.1f) { Column { Words(f.date(it.dueOn)); if (it.overdue) Tag(tr(Res.string.overdue), Tone.Alert) } },
            textCol(tr(Res.string.net), end = true) { f.money(it.net, it.currency) },
            textCol(tr(Res.string.vat), .8f, end = true) { f.money(it.vat, it.currency) },
            textCol(tr(Res.string.gross), end = true) { f.money(it.gross, it.currency) },
            textCol(tr(Res.string.to_pay), end = true) { f.money(it.outstanding, it.currency) },
            Col(tr(Res.string.status), 1f) { Tag(code("invoice_status", it.status), if (it.status == "paid") Tone.Done else Tone.Neutral) },
            empty = tr(Res.string.no_invoices),
        ) { chosen = it }
    }
    chosen?.let { invoice -> InvoiceDialog(invoice, writes, { chosen = null }) { chosen = null; invoices.reload() } }
}

@Composable
private fun InvoiceDialog(invoice: Invoice, writes: Boolean, onDismiss: () -> Unit, onDone: () -> Unit) {
    val app = LocalApp.current
    val f = LocalFormat.current
    val action = rememberAction()
    var paying by remember { mutableStateOf(false) }
    var cancelling by remember { mutableStateOf(false) }
    val mine = invoice.issuer.id == app.me.companyId
    val open = invoice.status in setOf("issued", "partially_paid")
    Popup("${tr(Res.string.invoice)} ${invoice.number}", onDismiss, wide = false) {
        Tag(code("invoice_status", invoice.status), if (invoice.status == "paid") Tone.Done else Tone.Neutral)
        for (line in invoice.lines) Words(line.description)
        Facts(
            tr(Res.string.counterparty) to if (mine) invoice.recipient.name else invoice.issuer.name,
            tr(Res.string.issued_on) to f.date(invoice.issuedOn),
            tr(Res.string.due_on) to f.date(invoice.dueOn),
            tr(Res.string.net) to f.money(invoice.net, invoice.currency),
            tr(Res.string.vat) to f.money(invoice.vat, invoice.currency),
            tr(Res.string.gross) to f.money(invoice.gross, invoice.currency),
            tr(Res.string.to_pay) to f.money(invoice.outstanding, invoice.currency),
            tr(Res.string.tax_code) to invoice.taxCode,
            tr(Res.string.factored) to invoice.factoring,
        )
        Refusal(action)
        val send = receiptAction(action, onDone)
        if (writes && open) FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            if (mine) {
                ActionButton(tr(Res.string.record_payment), Look.Primary) { paying = true }
                ActionButton(tr(Res.string.payment_request), busy = action.busy) { send("/finance/invoices/${invoice.id}/payment-request") }
                if (invoice.factoring == null) ActionButton(tr(Res.string.factoring), busy = action.busy) { send("/finance/invoices/${invoice.id}/factoring") }
                if (invoice.status == "issued") ActionButton(tr(Res.string.cancel_invoice), Look.Danger) { action.problem = null; cancelling = true }
            }
        }
    }
    if (paying) FormDialog(
        tr(Res.string.record_payment), tr(Res.string.save),
        listOf(
            Field("amount", Res.string.amount, Input.Decimal, f.number(invoice.outstanding, 2), hint = invoice.currency),
            Field("received_on", Res.string.date, Input.Day, f.today()),
            Field("external_ref", Res.string.payment_ref),
            Field("title", Res.string.payment_title, initial = invoice.number, required = false),
        ), { paying = false },
    ) {
        app.api.post<Payment>("/finance/payments", JsonObject(it + ("invoice_id" to JsonPrimitive(invoice.id))))
        onDone()
    }
    if (cancelling) Confirm(tr(Res.string.cancel_invoice_question, invoice.number), null, tr(Res.string.cancel_invoice), action, danger = true, onDismiss = { cancelling = false }) {
        action.run {
            app.api.post<Invoice>("/finance/invoices/${invoice.id}/cancel")
            onDone()
        }
    }
}

@Composable
private fun Payments() {
    val app = LocalApp.current
    val f = LocalFormat.current
    val writes = app.me.can("finance:write")
    val payments = load { saved<List<Payment>>("/finance/payments", "limit" to 100) }
    val invoices = load { saved<List<Invoice>>("/finance/invoices", "direction" to "issued", "open_only" to true, "limit" to 100) }
    var matching by remember { mutableStateOf<Payment?>(null) }
    var result by remember { mutableStateOf<Reconciliation?>(null) }
    val action = rememberAction()
    if (writes) Row(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.CenterVertically) {
        ActionButton(tr(Res.string.import_statement), Look.Primary, action.busy) {
            action.run {
                app.platform.pickFile()?.let { file ->
                    result = app.api.upload<Reconciliation>("/finance/statements", file.name, file.content)
                    payments.reload()
                    invoices.reload()
                }
            }
        }
        Words(tr(Res.string.statement_note), style = Type.Small)
    }
    Refusal(action)
    result?.let {
        Remark(tr(Res.string.import_result, it.imported, it.matched, it.unmatched, it.duplicates))
        for (error in it.errors.take(5)) Words(error, color = Palette.Red)
    }
    Loaded(payments) { rows ->
        Table(
            rows,
            textCol(tr(Res.string.date), .8f) { f.date(it.receivedOn) },
            Col(tr(Res.string.payment_title), 1.8f) { Stacked(it.title ?: "–", it.reference) },
            textCol(tr(Res.string.amount), end = true) { f.money(it.amount, it.currency) },
            Col(tr(Res.string.status), 1.2f) { Tag(code("payment_status", it.status), if (it.status == "matched") Tone.Neutral else Tone.Alert) },
            Col("", 1.2f, end = true) { if (writes && it.status == "unmatched") ActionButton(tr(Res.string.match_payment)) { matching = it } },
            empty = tr(Res.string.no_payments),
        )
    }
    matching?.let { payment ->
        val candidates = invoices.value.orEmpty().filter { it.currency == payment.currency }
        FormDialog(
            tr(Res.string.match_payment), tr(Res.string.save),
            listOf(Field("invoice_id", Res.string.invoice, Input.Pick, options = candidates.map { Option(it.id, "${it.number} · ${it.recipient.name} · ${f.money(it.outstanding, it.currency)}") })),
            { matching = null },
        ) {
            app.api.post<Payment>("/finance/payments/${payment.id}/match", it)
            payments.reload()
            invoices.reload()
        }
    }
}

@Composable
private fun Costs() {
    val app = LocalApp.current
    val f = LocalFormat.current
    var adding by remember { mutableStateOf(false) }
    val shipments = load { saved<List<Profitability>>("/finance/profitability", "limit" to 50) }
    val expenses = load { saved<List<Expense>>("/finance/expenses", "limit" to 30) }
    Section(tr(Res.string.profitability)) {
        Words(tr(Res.string.contribution_note), style = Type.Small)
        Loaded(shipments) { rows ->
            Table(
                rows,
                Col(tr(Res.string.shipment), 1.2f) { Stacked(it.reference, code("revenue_basis", it.basis)) },
                textCol(tr(Res.string.revenue), end = true) { f.money(it.revenue, it.currency) },
                textCol(tr(Res.string.expenses), 2f) { row -> row.costs.map { (category, sum) -> "${code("expense", category)} ${f.money(sum, row.currency, 0)}" }.joinToString(" · ") },
                textCol(tr(Res.string.expenses_total), end = true) { f.money(it.costsTotal, it.currency) },
                textCol(tr(Res.string.contribution), 1.1f, end = true) { f.money(it.contribution, it.currency) },
                textCol(tr(Res.string.margin), .7f, end = true) { row -> row.margin?.takeIf { row.basis != "contracted" }?.let { f.percent(it, 1) } ?: "–" },
            ) { app.navigator.open(Route.ShipmentDetails(it.shipmentId)) }
        }
    }
    Section(tr(Res.string.expenses), actions = { if (app.me.can("finance:write")) ActionButton(tr(Res.string.expense_add)) { adding = true } }) {
        Loaded(expenses) { rows ->
            Table(
                rows,
                textCol(tr(Res.string.date), .8f) { f.date(it.on) },
                Col(tr(Res.string.category), 1.6f) { Stacked(code("expense", it.category), it.description) },
                textCol(tr(Res.string.amount), end = true) { f.money(it.amount, it.currency) },
            )
        }
    }
    if (adding) FormDialog(
        tr(Res.string.expense_add), tr(Res.string.save),
        listOf(
            Field("category", Res.string.category, Input.Pick, options = options("expense", listOf("carrier_payment", "fuel", "toll", "driver", "vehicle", "insurance", "warehouse", "loading", "unloading", "customs", "administration", "other"))),
            Field("amount", Res.string.amount, Input.Decimal),
            Field("currency", Res.string.currency, Input.Pick, app.me.currency, Codes.Currencies),
            Field("incurred_on", Res.string.date, Input.Day, f.today()),
            Field("shipment_id", Res.string.shipment, Input.Pick, options = shipments.value.orEmpty().map { Option(it.shipmentId, it.reference) }, required = false),
            Field("litres", Res.string.litres, Input.Decimal, required = false, shownWhen = { it["category"] == "fuel" }),
            Field("description", Res.string.note, required = false),
        ), { adding = false },
    ) {
        app.api.post<Expense>("/finance/expenses", it)
        expenses.reload()
        shipments.reload()
    }
}

@Composable
private fun VatRegister() {
    val f = LocalFormat.current
    var since by rememberSaveable { mutableStateOf(f.dayInput(f.today().take(8) + "01")) }
    var until by rememberSaveable { mutableStateOf(f.dayInput(f.today())) }
    val from = f.dayFromInput(since)
    val to = f.dayFromInput(until)
    Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        TextInput(tr(Res.string.starts_at), since, Modifier.width(150.dp), if (from == null) tr(Res.string.not_a_date) else null) { since = it }
        TextInput(tr(Res.string.ends_at), until, Modifier.width(150.dp), if (to == null) tr(Res.string.not_a_date) else null) { until = it }
    }
    if (from != null && to != null) Loaded(load(from, to) { saved<List<VatLine>>("/finance/vat", "since" to from, "until" to to) }) { rows ->
        Table(
            rows,
            Col(tr(Res.string.direction), 1f) { Stacked(code("direction", it.direction), it.code) },
            textCol(tr(Res.string.vat_rate), .5f, end = true) { f.percent(it.rate / 100) },
            textCol(tr(Res.string.net), end = true) { f.money(it.net, it.currency) },
            textCol(tr(Res.string.vat), end = true) { f.money(it.vat, it.currency) },
            textCol(tr(Res.string.vat) + " PLN", end = true) { f.money(it.vatPln, "PLN") },
            textCol(tr(Res.string.note), 2f) { inLanguage(it.notePl, it.noteEn) },
            empty = tr(Res.string.no_invoices),
        )
    }
    Remark(tr(Res.string.vat_note))
}
