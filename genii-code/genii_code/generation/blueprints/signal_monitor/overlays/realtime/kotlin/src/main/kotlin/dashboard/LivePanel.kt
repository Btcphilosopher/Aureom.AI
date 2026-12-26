#% if dashboard
package dashboard

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

/** Current value, open alarms and the last two minutes. */
@Composable
fun LivePanel(live: LiveState, limits: Thresholds?) {
    val palette = LocalPalette.current
    val latest = live.latest
    Column(Modifier.fillMaxSize(), Arrangement.spacedBy(12.dp)) {
        Row(Modifier.fillMaxWidth().panel().padding(16.dp), Arrangement.spacedBy(36.dp), Alignment.CenterVertically) {
            Text(latest?.frequency?.let { "${it.fixed(3)} Hz" } ?: "No readings", fontSize = 34.sp, fontWeight = FontWeight.SemiBold, color = palette.text)
            Column {
                Text("Rate of change", fontSize = 12.sp, color = palette.muted)
                Text(latest?.rocof?.let { "${it.fixed(3)} Hz/s" } ?: "not enough readings", fontSize = 15.sp, color = palette.text)
            }
            Column {
                Text("Last reading", fontSize = 12.sp, color = palette.muted)
                Text(latest?.timeNs?.let { "${time(it)} UTC" } ?: "none", fontSize = 15.sp, color = palette.text)
            }
            Column {
                Text("Stream", fontSize = 12.sp, color = palette.muted)
                Text(if (live.connected) "● Connected" else "○ Reconnecting", fontSize = 15.sp, color = palette.text)
            }
        }
        Panel("Last two minutes", Modifier.weight(1.4f)) {
            if (limits != null && live.recent.size > 1) FrequencyChart(seriesOf(live.recent), limits, emptyList(), Modifier.fillMaxSize())
            else Text("Waiting for readings. Send them to POST /api/v1/live/readings, or run: gridfreq replay readings.csv", color = palette.muted, fontSize = 13.sp)
        }
        val alarms = latest?.alarms.orEmpty()
        Panel("Alarms (${alarms.size} open)", Modifier.weight(1f)) {
            LazyColumn(Modifier.fillMaxSize()) {
                items(alarms.map { it to true } + live.cleared.map { it to false }) { (alarm, open) ->
                    Row(Modifier.fillMaxWidth().padding(vertical = 7.dp), Arrangement.spacedBy(12.dp), Alignment.CenterVertically) {
                        SeverityLabel(alarm.severity)
                        Cell(kindTitle(alarm.kind), 130)
                        Cell(if (open) "Open" else "Cleared", 76)
                        Cell("since ${time(alarm.sinceNs)}", 120)
                        Cell("peak ${alarm.peak.fixed(3)} ${if (alarm.kind == "rocof") "Hz/s" else "Hz"}", 180)
                    }
                    HorizontalDivider(color = palette.line)
                }
            }
        }
    }
}

/** Live readings as a chart series. A pause of more than a second is a gap, not a straight line. */
fun seriesOf(readings: List<Reading>): Series {
    val times = mutableListOf<Long>()
    val values = mutableListOf<Double?>()
    for (reading in readings) {
        if (times.isNotEmpty() && reading.timeNs - times.last() > 1_000_000_000) {
            times += times.last() + 1
            values += null
        }
        times += reading.timeNs
        values += reading.hz
    }
    return Series(times.first(), times.last(), 0.0, times, values, values, values)
}
#% endif
