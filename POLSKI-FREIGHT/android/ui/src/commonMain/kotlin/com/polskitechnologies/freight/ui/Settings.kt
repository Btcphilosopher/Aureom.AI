package com.polskitechnologies.freight.ui

import androidx.compose.foundation.layout.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.polskitechnologies.freight.domain.*
import com.polskitechnologies.freight.localisation.*
import com.polskitechnologies.freight.localisation.Res

@Composable
fun SettingsScreen() {
    val app = LocalApp.current
    val f = LocalFormat.current
    val me = app.me
    val action = rememberAction()
    Page(tr(Res.string.area_Settings)) {
        Refusal(action)
        Split(left = {
            Section(tr(Res.string.profile)) {
                Facts(
                    tr(Res.string.full_name) to me.fullName,
                    tr(Res.string.email) to me.email,
                    tr(Res.string.company) to me.companyName,
                    tr(Res.string.member_role) to code("role", me.role),
                    tr(Res.string.status) to code("verification", me.verification),
                )
                if (me.memberships.size > 1) Select(tr(Res.string.switch_company), me.memberships.map { Option(it.companyId, "${it.companyName} · ${code("role", it.role)}") }, me.companyId) {
                    action.run {
                        app.services.repository.switchCompany(it)
                        app.reloadProfile()
                    }
                }
            }
            Mfa()
            PersonalData(action)
        }, right = {
            if (me.can("company:read")) CompanySection()
            if (me.can("company:write")) Members()
        })
    }
}

@Composable
private fun Mfa() {
    val app = LocalApp.current
    var setup by remember { mutableStateOf<MfaSetup?>(null) }
    var turningOff by remember { mutableStateOf(false) }
    val action = rememberAction()
    val code = listOf(Field("code", Res.string.mfa_code))
    Section(tr(Res.string.security)) {
        Words(tr(if (app.me.mfaEnabled) Res.string.mfa_on else Res.string.mfa_off))
        Refusal(action)
        ActionButton(tr(if (app.me.mfaEnabled) Res.string.mfa_disable else Res.string.mfa_enable), if (app.me.mfaEnabled) Look.Plain else Look.Primary, action.busy) {
            if (app.me.mfaEnabled) turningOff = true else action.run { setup = app.api.post<MfaSetup>("/auth/mfa/setup") }
        }
    }
    setup?.let {
        FormDialog(tr(Res.string.mfa_enable), tr(Res.string.mfa_enable), code, { setup = null }, tr(Res.string.mfa_steps) + "\n\n" + it.secret.chunked(4).joinToString(" ")) { body ->
            app.api.post<Unit>("/auth/mfa/enable", body)
            app.reloadProfile()
        }
    }
    if (turningOff) FormDialog(tr(Res.string.mfa_disable), tr(Res.string.mfa_disable), code, { turningOff = false }, danger = true) {
        app.api.post<Unit>("/auth/mfa/disable", it)
        app.reloadProfile()
    }
}

@Composable
private fun PersonalData(action: Action) {
    val app = LocalApp.current
    var erasing by remember { mutableStateOf(false) }
    Section(tr(Res.string.personal_data)) {
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            ActionButton(tr(Res.string.export_data), busy = action.busy) { action.run { app.platform.open("polski-freight-data.json", "application/json", app.api.download("/auth/me/export")) } }
            ActionButton(tr(Res.string.erase_account), Look.Danger) { erasing = true }
        }
    }
    if (erasing) FormDialog(tr(Res.string.erase_account), tr(Res.string.erase_account), listOf(Field("password", Res.string.password, Input.Secret)), { erasing = false }, tr(Res.string.erase_warning), danger = true) {
        app.api.post<Unit>("/auth/me/erase", it)
        app.services.repository.signOut()
    }
}

@Composable
private fun CompanySection() {
    val app = LocalApp.current
    val f = LocalFormat.current
    var editing by remember { mutableStateOf(false) }
    val company = load { saved<Company>("/companies/me") }
    Section(tr(Res.string.company_settings), actions = { if (app.me.can("company:write")) ActionButton(tr(Res.string.edit)) { editing = true } }) {
        Loaded(company) { c ->
            Facts(
                tr(Res.string.vat_id) to c.vatId,
                tr(Res.string.currency) to c.currency,
                tr(Res.string.licence_until) to c.carrier?.let { f.date(it.licenceUntil) },
                tr(Res.string.insurance_until) to c.carrier?.let { "${f.date(it.insuredUntil)}, ${f.money(it.insurance, it.currency, 0)}" },
                tr(Res.string.credit_limit) to c.shipper?.let { f.money(it.limit, it.currency, 0) },
                tr(Res.string.location_sharing) to code("sharing", c.sharing).takeIf { c.carrier != null },
                tr(Res.string.gps_retention) to f.number(c.gpsDays),
                tr(Res.string.document_retention) to f.number(c.documentDays),
            )
            c.performance?.let { p ->
                Section(tr(Res.string.performance)) {
                    Figure(tr(Res.string.performance_from, p.shipments, p.reviews), f.number(p.score, 1))
                    for ((name, share) in p.components) Column {
                        Row(Modifier.fillMaxWidth(), Arrangement.SpaceBetween) {
                            Words(code("metric", name))
                            Words(f.percent(share), style = Type.Strong)
                        }
                        Meter(share)
                    }
                }
            }
            if (editing) FormDialog(
                tr(Res.string.company_settings), tr(Res.string.save),
                listOfNotNull(
                    if (c.carrier == null) null else Field("location_sharing", Res.string.location_sharing, Input.Pick, c.sharing, options("sharing", listOf("none", "approximate", "exact"))),
                    Field("gps_retention_days", Res.string.gps_retention, Input.Whole, "${c.gpsDays}"),
                    Field("document_retention_days", Res.string.document_retention, Input.Whole, "${c.documentDays}"),
                    Field("currency", Res.string.currency, Input.Pick, c.currency, Codes.Currencies),
                ), { editing = false },
            ) {
                app.api.patch<Company>("/companies/me", it)
                company.reload()
                app.reloadProfile()
            }
        }
    }
}

/** Roles each kind of company can hand out; the server checks the same list. */
private val Assignable = mapOf(
    "shipper" to listOf("shipper_manager", "finance", "warehouse_manager"),
    "carrier" to listOf("carrier_manager", "dispatcher", "driver", "finance"),
    "forwarder" to listOf("forwarder_manager", "dispatcher", "driver", "finance", "warehouse_manager"),
    "warehouse" to listOf("warehouse_manager", "finance"),
    "port" to listOf("warehouse_manager", "finance"),
    "rail_operator" to listOf("carrier_manager", "dispatcher", "driver", "finance"),
)

@Composable
private fun Members() {
    val app = LocalApp.current
    val members = load { saved<List<Member>>("/companies/me/members") }
    var adding by remember { mutableStateOf(false) }
    var removing by remember { mutableStateOf<Member?>(null) }
    val action = rememberAction()
    Section(tr(Res.string.members), actions = { ActionButton(tr(Res.string.add_member)) { adding = true } }) {
        Loaded(members) { rows ->
            Table(
                rows,
                Col(tr(Res.string.full_name), 1.6f) { Stacked(it.name, it.email) },
                textCol(tr(Res.string.member_role), 1.2f) { code("role", it.role) },
                Col("", .6f, end = true) { if (it.id != app.me.userId) LinkText(tr(Res.string.remove), color = Palette.Red) { action.problem = null; removing = it } },
            )
        }
    }
    if (adding) FormDialog(
        tr(Res.string.add_member), tr(Res.string.save),
        listOf(
            Field("full_name", Res.string.full_name),
            Field("email", Res.string.email),
            Field("role", Res.string.member_role, Input.Pick, options = options("role", Assignable[app.me.companyKind].orEmpty())),
            Field("initial_password", Res.string.initial_password, Input.Secret, hint = tr(Res.string.password_rule)),
        ), { adding = false },
    ) {
        app.api.post<Member>("/companies/me/members", it)
        members.reload()
    }
    removing?.let { member ->
        Confirm(tr(Res.string.remove_member_question, member.name), null, tr(Res.string.remove), action, danger = true, onDismiss = { removing = null }) {
            action.run {
                app.api.delete("/companies/me/members/${member.id}")
                removing = null
                members.reload()
            }
        }
    }
}
