package dashboard

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

enum class Tab(val title: String) {
    HISTORY("History"),
#% if fft
    SPECTRUM("Spectrum"),
#% endif
    EVENTS("Events"),
#% if reporting
    REPORT("Report"),
#% endif
#% if realtime
    LIVE("Live"),
#% endif
}

/** What the screens can ask for. */
class Actions(
    val show: (Period?) -> Unit = {},
    val refresh: () -> Unit = {},
    val import: () -> Unit = {},
#% if reporting
    val saveReport: () -> Unit = {},
#% endif
)

@Composable
fun Root(
    view: View,
    actions: Actions,
#% if realtime
    live: LiveState = LiveState(),
#% endif
    start: Tab = Tab.HISTORY,
) {
    var tab by remember { mutableStateOf(start) }
    val palette = LocalPalette.current
    Column(Modifier.fillMaxSize().background(palette.page).padding(20.dp), Arrangement.spacedBy(14.dp)) {
        Header(view, actions)
        Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) { Tab.entries.forEach { entry -> TabButton(entry, entry == tab) { tab = entry } } }
        view.message?.let { Text(it, color = palette.text, fontSize = 13.sp, modifier = Modifier.panel().padding(12.dp).fillMaxWidth()) }
#% if realtime
        if (tab == Tab.LIVE) return@Column LivePanel(live, view.status?.thresholds)
#% endif
        val status = view.status
        val data = view.data
        when {
            status == null -> Notice(if (view.loading) "Connecting to ${view.address}" else "Not connected", "Start the engine with: gridfreq serve --db history.db")
            data == null -> Notice("No readings yet", "Import a CSV file with a time and a frequency column, or send readings to the engine.")
            tab == Tab.HISTORY -> History(data, status.thresholds, view.period, actions)
#% if fft
            tab == Tab.SPECTRUM -> SpectrumScreen(data.spectrum)
#% endif
#% if reporting
            tab == Tab.REPORT -> Report(data.report, actions)
#% endif
            else -> Panel("Events (${data.events.size})") { Events(data.events, actions.show) }
        }
    }
}

@Composable
private fun Header(view: View, actions: Actions) {
    val palette = LocalPalette.current
    Row(Modifier.fillMaxWidth(), Arrangement.spacedBy(10.dp), Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text("@{title}", fontSize = 20.sp, fontWeight = FontWeight.SemiBold, color = palette.text)
            val status = view.status
            Text(
                if (status == null) view.address else "${status.readings.grouped()} readings · ${view.address} · ${status.backend} kernel",
                fontSize = 12.sp, color = palette.muted,
            )
        }
        if (view.loading) Text("Loading", fontSize = 12.sp, color = palette.muted)
        OutlinedButton(actions.refresh) { Text("Refresh") }
        Button(actions.import) { Text("Import CSV") }
    }
}

@Composable
private fun TabButton(tab: Tab, selected: Boolean, select: () -> Unit) {
    val palette = LocalPalette.current
    Text(
        tab.title,
        color = if (selected) palette.text else palette.muted,
        fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Normal,
        fontSize = 14.sp,
        modifier = Modifier.clip(RoundedCornerShape(6.dp)).background(if (selected) palette.surface else palette.page)
            .clickable(onClick = select).padding(horizontal = 14.dp, vertical = 8.dp),
    )
}

@Composable
private fun ColumnScope.History(data: Data, limits: Thresholds, period: Period?, actions: Actions) {
    val summary = data.summary
    Row(Modifier.fillMaxWidth(), Arrangement.spacedBy(12.dp)) {
        Tile("Mean", "${summary.mean.fixed(4)} Hz", "standard deviation ${(summary.standardDeviation * 1000).fixed(1)} mHz")
        Tile("Range", "${summary.minimum.fixed(3)} to ${summary.maximum.fixed(3)} Hz", "nominal ${limits.nominal.fixed(1)} Hz")
        Tile("Outside ±${limits.operational} Hz", "${summary.outsideOperationalPercent.fixed(2)} %", "outside ±${limits.statutory} Hz ${summary.outsideStatutoryPercent.fixed(2)} %")
        Tile("Recorded", duration(summary.seconds), "${summary.rate} Hz, ${summary.missingPercent.fixed(2)} % missing")
    }
    Panel("Frequency", Modifier.weight(1.3f), trailing = { PeriodControl(data.series, period, actions.show) }) {
        FrequencyChart(data.series, limits, data.events, Modifier.fillMaxSize())
    }
    Panel("Events (${data.events.size})", Modifier.weight(1f)) { Events(data.events, actions.show) }
}

@Composable
private fun PeriodControl(series: Series, period: Period?, show: (Period?) -> Unit) {
    val palette = LocalPalette.current
    Row(verticalAlignment = Alignment.CenterVertically) {
        Text("${date(series.startNs)}, ${time(series.startNs)} to ${time(series.endNs)} UTC", fontSize = 12.sp, color = palette.muted)
        if (period != null) TextButton({ show(null) }) { Text("Whole history", fontSize = 12.sp) }
    }
}

@Composable
private fun Events(events: List<Event>, show: (Period?) -> Unit) {
    val palette = LocalPalette.current
    if (events.isEmpty()) return Text("No events in this period.", color = palette.muted, fontSize = 13.sp)
    LazyColumn(Modifier.fillMaxSize()) {
        items(events) { event ->
            Row(
                Modifier.fillMaxWidth().clickable { show(periodAround(event)) }.padding(vertical = 7.dp),
                Arrangement.spacedBy(12.dp), Alignment.CenterVertically,
            ) {
                SeverityLabel(event.severity)
                Cell(event.title, 130)
                Cell(time(event.startNs), 76)
                Cell(duration(event.seconds), 90)
                Text(event.description, Modifier.weight(1f), fontSize = 13.sp, color = palette.muted, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
            HorizontalDivider(color = palette.line)
        }
    }
}

@Composable
fun SeverityLabel(severity: Severity) {
    val palette = LocalPalette.current
    Row(Modifier.width(84.dp), Arrangement.spacedBy(6.dp), Alignment.CenterVertically) {
        Text(severity.symbol, color = palette.of(severity), fontSize = 12.sp)
        Text(severity.label, color = palette.text, fontSize = 13.sp)
    }
}

@Composable
fun Cell(text: String, width: Int) = Text(text, Modifier.width(width.dp), fontSize = 13.sp, color = LocalPalette.current.text, maxLines = 1)
#% if fft

@Composable
private fun ColumnScope.SpectrumScreen(spectrum: Spectrum) {
    val palette = LocalPalette.current
    Panel("Spectral density, Hz²/Hz", Modifier.weight(2f), trailing = { Text("resolution ${(spectrum.resolution * 1000).fixed(1)} mHz", fontSize = 12.sp, color = palette.muted) }) {
        SpectrumChart(spectrum, Modifier.fillMaxSize())
    }
    Panel("Oscillations (${spectrum.peaks.size})", Modifier.weight(1f)) {
        if (spectrum.peaks.isEmpty()) return@Panel Text("Nothing stands out from the background in this period.", color = palette.muted, fontSize = 13.sp)
        LazyColumn {
            items(spectrum.peaks) { peak ->
                Row(Modifier.padding(vertical = 6.dp), Arrangement.spacedBy(12.dp)) {
                    Cell("${peak.frequency.fixed(3)} Hz", 110)
                    Cell("${(peak.amplitude * 1000).fixed(1)} mHz amplitude", 170)
                    Cell("${peak.prominence.fixed(0)} times the background", 220)
                }
                HorizontalDivider(color = palette.line)
            }
        }
    }
}
#% endif
#% if reporting

@Composable
private fun ColumnScope.Report(report: String, actions: Actions) {
    Panel("Report", Modifier.weight(1f), trailing = { TextButton(actions.saveReport) { Text("Save as HTML", fontSize = 12.sp) } }) {
        SelectionContainer(Modifier.fillMaxSize().verticalScroll(rememberScrollState())) {
            Text(report, fontFamily = FontFamily.Monospace, fontSize = 12.sp, color = LocalPalette.current.text)
        }
    }
}
#% endif

@Composable
private fun RowScope.Tile(name: String, value: String, note: String) {
    val palette = LocalPalette.current
    Column(Modifier.weight(1f).panel().padding(14.dp), Arrangement.spacedBy(2.dp)) {
        Text(name, fontSize = 12.sp, color = palette.muted)
        Text(value, fontSize = 18.sp, fontWeight = FontWeight.SemiBold, color = palette.text, maxLines = 1)
        Text(note, fontSize = 12.sp, color = palette.muted, maxLines = 1, overflow = TextOverflow.Ellipsis)
    }
}

@Composable
fun Panel(title: String, modifier: Modifier = Modifier, trailing: @Composable () -> Unit = {}, content: @Composable () -> Unit) {
    Column(modifier.fillMaxWidth().panel().padding(14.dp)) {
        Row(Modifier.fillMaxWidth().height(28.dp), Arrangement.SpaceBetween, Alignment.CenterVertically) {
            Text(title, style = MaterialTheme.typography.titleSmall, color = LocalPalette.current.text)
            trailing()
        }
        Spacer(Modifier.height(6.dp))
        Box(Modifier.fillMaxWidth()) { content() }
    }
}

@Composable
private fun Notice(title: String, advice: String) {
    val palette = LocalPalette.current
    Box(Modifier.fillMaxSize().panel(), Alignment.Center) {
        Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(title, fontSize = 18.sp, color = palette.text)
            Text(advice, fontSize = 13.sp, color = palette.muted)
        }
    }
}

@Composable
fun Modifier.panel(): Modifier {
    val palette = LocalPalette.current
    val shape = RoundedCornerShape(8.dp)
    return clip(shape).background(palette.surface).border(1.dp, palette.line, shape)
}
