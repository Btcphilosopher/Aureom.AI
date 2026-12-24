package com.polskitechnologies.freight.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.DrawerValue
import androidx.compose.material3.ModalNavigationDrawer
import androidx.compose.material3.Snackbar
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.rememberDrawerState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveableStateHolder
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import com.polskitechnologies.freight.core.Language
import com.polskitechnologies.freight.core.Problem
import com.polskitechnologies.freight.data.PlatformJson
import com.polskitechnologies.freight.data.Services
import com.polskitechnologies.freight.data.fields
import com.polskitechnologies.freight.domain.Area
import com.polskitechnologies.freight.domain.Notice
import com.polskitechnologies.freight.domain.Place
import com.polskitechnologies.freight.domain.Profile
import com.polskitechnologies.freight.domain.Workspace
import com.polskitechnologies.freight.localisation.LocalFormat
import com.polskitechnologies.freight.localisation.Localised
import com.polskitechnologies.freight.localisation.Res
import com.polskitechnologies.freight.localisation.allStringResources
import com.polskitechnologies.freight.localisation.back
import com.polskitechnologies.freight.localisation.code
import com.polskitechnologies.freight.localisation.menu
import com.polskitechnologies.freight.localisation.retry
import com.polskitechnologies.freight.localisation.no_notifications
import com.polskitechnologies.freight.localisation.notifications
import com.polskitechnologies.freight.localisation.sign_out
import com.polskitechnologies.freight.localisation.synthetic_data
import com.polskitechnologies.freight.localisation.synthetic_short
import com.polskitechnologies.freight.localisation.unverified_note
import com.polskitechnologies.freight.maps.Tiles
import com.polskitechnologies.freight.navigation.Navigator
import com.polskitechnologies.freight.navigation.Route
import kotlinx.coroutines.launch
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive

/** Handles the system's back gesture where there is one. */
@Composable
expect fun OnBack(enabled: Boolean, action: () -> Unit)

/** The whole application, the same on phones, tablets and desktops. */
@Composable
fun FreightApp(services: Services, platform: Platform) {
    var language by remember { mutableStateOf(platform.language ?: Language.Polish) }
    services.api.language = language
    val session by services.api.session.collectAsState()
    val signedIn = session.tokens != null
    // Kept outside the language scope, so that switching languages leaves people where they are.
    var profile by remember(signedIn) { mutableStateOf<Profile?>(null) }
    var context by remember(signedIn) { mutableStateOf<Context?>(null) }
    val navigator = remember(profile?.companyId, profile?.role) { profile?.let { Navigator(Workspace.areas(it).first()) } }
    val scope = rememberCoroutineScope()
    val choose = { chosen: Language ->
        platform.language = chosen
        language = chosen
        services.api.language = chosen
        // Emails follow the same choice. If this fails, only their language stays as it was.
        if (signedIn) scope.launch { runCatching { services.api.put<Unit>("/auth/me/locale", fields("locale" to chosen.tag)) } }
        Unit
    }

    Localised(language) {
        FreightTheme {
            BoxWithConstraints(Modifier.fillMaxSize().background(Palette.Navy).safeDrawingPadding().background(Color.White)) {
                CompositionLocalProvider(LocalCompact provides (maxWidth < 840.dp)) {
                    val me = profile
                    val known = context
                    if (!signedIn) Welcome(services, choose)
                    else if (me == null || known == null || navigator == null) Opening(services) { loadedProfile, loadedContext ->
                        profile = loadedProfile
                        context = loadedContext
                    } else key(me.companyId) {
                        val messages = remember { SnackbarHostState() }
                        val app = remember(me, known) {
                            App(services, platform, me, known.places, known.tiles, navigator, say = { scope.launch { messages.showSnackbar(it) } }) {
                                profile = services.repository.profile()
                            }
                        }
                        CompositionLocalProvider(LocalApp provides app) {
                            Box {
                                Frame(choose)
                                SnackbarHost(messages, Modifier.align(Alignment.BottomCenter).padding(16.dp)) { Snackbar(it, shape = Corner, containerColor = Palette.Navy, contentColor = Color.White) }
                            }
                        }
                    }
                }
            }
        }
    }
}

private class Context(val places: List<Place>, val tiles: Tiles?)

/** Loads what every screen needs. Works offline once it has been loaded before. */
@Composable
private fun Opening(services: Services, onReady: (Profile, Context) -> Unit) {
    val action = rememberAction()
    val start = {
        action.run {
            val me = services.repository.profile()
            val places = services.repository.saved<List<Place>>("/locations").value
            onReady(me, Context(places.sortedBy { it.namePl }, tiles(services)))
        }
    }
    LaunchedEffect(Unit) { start() }
    Column(Modifier.fillMaxSize().padding(24.dp), Arrangement.spacedBy(12.dp, Alignment.CenterVertically), Alignment.CenterHorizontally) {
        Words("POLSKI FREIGHT", style = Type.Title)
        Refusal(action)
        if (action.problem != null) Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            ActionButton(tr(Res.string.retry), Look.Primary, onClick = start)
            ActionButton(tr(Res.string.sign_out)) { action.run { services.repository.signOut() } }
        }
    }
}

/** The operator may configure a background map; without one the built-in outlines are used. */
private suspend fun tiles(services: Services): Tiles? = try {
    val config = PlatformJson.parseToJsonElement(services.api.page("/track/config.json")).jsonObject
    val url = config["tiles"]?.jsonPrimitive?.contentOrNull.orEmpty()
    if (url.isEmpty()) null else Tiles(url, config["attribution"]?.jsonPrimitive?.contentOrNull.orEmpty())
} catch (_: Problem) {
    null
}

@Composable
private fun Frame(onLanguage: (Language) -> Unit) {
    val app = LocalApp.current
    val drawer = rememberDrawerState(DrawerValue.Closed)
    val scope = rememberCoroutineScope()
    var showNotices by remember { mutableStateOf(false) }
    val notices = load(live = setOf("offer", "shipment_status", "contract", "match")) { saved<List<Notice>>("/notifications") }
    val leave = { scope.launch { app.services.repository.signOut() }; Unit }

    OnBack(app.navigator.canGoBack || drawer.isOpen) { if (drawer.isOpen) scope.launch { drawer.close() } else app.navigator.back() }

    val content: @Composable () -> Unit = {
        Column(Modifier.fillMaxSize()) {
            TopBar(notices.value.orEmpty().count { it.readAt == null }, { scope.launch { drawer.open() } }, { showNotices = true }, onLanguage)
            if (app.me.verification == "pending") Remark(tr(Res.string.unverified_note), alert = true)
            Box(Modifier.weight(1f)) { Screen(app.navigator.current) }
        }
    }
    if (LocalCompact.current) ModalNavigationDrawer({ SideMenu(leave) { scope.launch { drawer.close() } } }, drawerState = drawer, gesturesEnabled = drawer.isOpen, content = content)
    else Row {
        SideMenu(leave) {}
        content()
    }

    if (showNotices) {
        Notices(notices.value.orEmpty()) { showNotices = false }
        LaunchedEffect(Unit) {
            try {
                app.api.post<Unit>("/notifications/read")
                notices.reload()
            } catch (_: Problem) {
                // They stay marked as new and can be read again.
            }
        }
    }
}

@Composable
private fun TopBar(unread: Int, onMenu: () -> Unit, onNotices: () -> Unit, onLanguage: (Language) -> Unit) {
    val app = LocalApp.current
    val compact = LocalCompact.current
    Row(Modifier.fillMaxWidth().background(if (compact) Palette.Navy else Color.White).heightIn(min = 54.dp).padding(horizontal = if (compact) 6.dp else 28.dp), Arrangement.spacedBy(8.dp), Alignment.CenterVertically) {
        val ink = if (compact) Color.White else Palette.Navy
        if (app.navigator.canGoBack && app.navigator.current !is Route.Section) IconButton(Glyph.Back, tr(Res.string.back), ink) { app.navigator.back() }
        else if (compact) IconButton(Glyph.Menu, tr(Res.string.menu), ink, onMenu)
        if (!compact) Words(app.me.companyName, style = Type.Strong, color = ink)
        if (app.me.synthetic) Tag(tr(if (compact) Res.string.synthetic_short else Res.string.synthetic_data))
        Spacer(Modifier.weight(1f))
        Words(tr(Res.string.notifications) + if (unread > 0) " ($unread)" else "", Modifier.clickable(role = Role.Button, onClick = onNotices).padding(8.dp), if (unread > 0) Type.Strong else Type.Body, ink, maxLines = 1)
        LanguageChoice(ink, onLanguage)
    }
    if (!compact) Rule()
}

@Composable
fun LanguageChoice(ink: Color, onChange: (Language) -> Unit) = Row {
    val current = LocalFormat.current.language
    for (language in Language.entries) Words(
        language.tag.uppercase(),
        Modifier.selectable(language == current, role = Role.RadioButton) { onChange(language) }.padding(8.dp),
        if (language == current) Type.Strong else Type.Body, if (language == current) ink else ink.copy(alpha = .65f), maxLines = 1,
    )
}

@Composable
fun IconButton(glyph: Glyph, label: String, color: Color = Palette.Navy, onClick: () -> Unit) =
    Box(Modifier.clickable(role = Role.Button, onClick = onClick).semantics { contentDescription = label }.padding(12.dp)) { GlyphIcon(glyph, color) }

@Composable
private fun SideMenu(onLeave: () -> Unit, onChosen: () -> Unit) {
    val app = LocalApp.current
    Column(Modifier.width(232.dp).fillMaxHeight().background(Palette.Navy).verticalScroll(rememberScrollState()).padding(vertical = 20.dp)) {
        Words("POLSKI FREIGHT", Modifier.padding(horizontal = 22.dp), Type.Heading, Color.White)
        Words(code("role", app.me.role), Modifier.padding(horizontal = 22.dp), Type.Small, Palette.OnNavy)
        Spacer(Modifier.height(22.dp))
        for (area in Workspace.areas(app.me)) {
            val chosen = area == app.navigator.current.area
            Row(
                Modifier.fillMaxWidth().background(if (chosen) Palette.NavyRaised else Color.Transparent)
                    .selectable(chosen, role = Role.Tab) { app.navigator.select(area); onChosen() }.heightIn(min = 44.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Box(Modifier.width(4.dp).height(44.dp).background(if (chosen) Palette.Red else Color.Transparent))
                Words(area.title(), Modifier.padding(start = 18.dp), if (chosen) Type.Strong else Type.Body, if (chosen) Color.White else Palette.OnNavy)
            }
        }
        Spacer(Modifier.height(28.dp))
        Words(app.me.fullName, Modifier.padding(horizontal = 22.dp), Type.Small, Palette.OnNavy)
        Words(tr(Res.string.sign_out), Modifier.clickable(role = Role.Button, onClick = onLeave).padding(horizontal = 22.dp, vertical = 10.dp), Type.Body, Color.White)
    }
}

@Composable
fun Area.title() = tr(Res.allStringResources.getValue("area_$name"))

@Composable
private fun Notices(notices: List<Notice>, onDismiss: () -> Unit) = Popup(tr(Res.string.notifications), onDismiss, wide = false) {
    if (notices.isEmpty()) Words(tr(Res.string.no_notifications), color = Palette.Steel)
    Column {
        for (notice in notices.take(40)) {
            Column(Modifier.padding(vertical = 9.dp)) {
                Words(notice.text(), style = if (notice.readAt == null) Type.Strong else Type.Body)
                Words(LocalFormat.current.dateTime(notice.at), style = Type.Small)
            }
            Rule()
        }
    }
}

@Composable
private fun Notice.text(): String {
    val text = Res.allStringResources["notice_$code"] ?: return code
    val price = (data["price"] ?: data["gross"])?.toDoubleOrNull()
    val value = if (price != null) LocalFormat.current.money(price, data["currency"].orEmpty()) else code("status", data["status"])
    return tr(text, value, data["listing"] ?: data["contract"] ?: data["shipment"] ?: data["number"] ?: "")
}

@Composable
private fun Screen(route: Route) = rememberSaveableStateHolder().SaveableStateProvider(route.toString()) {
    when (route) {
        is Route.CargoDetails -> CargoScreen(route.id)
        is Route.ShipmentDetails -> ShipmentScreen(route.id)
        is Route.VehicleDetails -> VehicleScreen(route.id)
        is Route.DriverDetails -> DriverScreen(route.id)
        is Route.WarehouseDetails -> WarehouseScreen(route.id)
        is Route.Section -> when (route.area) {
            Area.Overview -> OverviewScreen()
            Area.Jobs -> JobsScreen()
            Area.Exchange -> ExchangeScreen()
            Area.Shipments -> ShipmentsScreen()
            Area.Fleet -> FleetScreen()
            Area.Drivers -> DriversScreen()
            Area.Routes -> RoutesScreen()
            Area.Pricing -> PricingScreen()
            Area.Warehouses -> WarehousesScreen()
            Area.Finance -> FinanceScreen()
            Area.Analytics -> AnalyticsScreen()
            Area.Administration -> AdministrationScreen()
            Area.Settings -> SettingsScreen()
        }
    }
}
