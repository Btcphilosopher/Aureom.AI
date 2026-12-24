package com.polskitechnologies.freight.ui

import androidx.compose.foundation.layout.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.polskitechnologies.freight.core.Language
import com.polskitechnologies.freight.data.fields
import com.polskitechnologies.freight.domain.*
import com.polskitechnologies.freight.localisation.*
import com.polskitechnologies.freight.localisation.Res
import kotlinx.serialization.json.*

private enum class Insight { Assistant, Demand, Regions, Carriers }

@Composable
fun AnalyticsScreen() {
    var tab by rememberSaveable { mutableStateOf(Insight.Assistant) }
    Page(tr(Res.string.area_Analytics)) {
        Tabs(listOf(Insight.Assistant to tr(Res.string.assistant), Insight.Demand to tr(Res.string.demand), Insight.Regions to tr(Res.string.regions), Insight.Carriers to tr(Res.string.carriers)), tab) { tab = it }
        when (tab) {
            Insight.Assistant -> Assistant()
            Insight.Demand -> Demand()
            Insight.Regions -> Regions()
            Insight.Carriers -> Carriers()
        }
    }
}

@Composable
private fun Assistant() {
    val app = LocalApp.current
    var question by rememberSaveable { mutableStateOf("") }
    var answer by remember { mutableStateOf<Answer?>(null) }
    val action = rememberAction()
    val ask = { text: String ->
        question = text
        if (text.isNotBlank()) action.run { answer = app.api.post<Answer>("/analytics/assistant", fields("question" to text.trim())) }
    }
    Column(Modifier.widthIn(max = 900.dp), Arrangement.spacedBy(12.dp)) {
        TextInput(tr(Res.string.ask_hint), question, onDone = { ask(question) }) { question = it }
        ActionButton(tr(Res.string.ask), Look.Primary, action.busy, question.isNotBlank()) { ask(question) }
        Words(tr(Res.string.assistant_note), style = Type.Small)
        Refusal(action)
    }
    when (val said = answer) {
        null -> Column {
            for (i in 1..6) {
                val example = tr(Res.allStringResources.getValue("question_$i"))
                LinkText(example) { ask(example) }
            }
        }
        else -> Result(said) { answer = null; question = "" }
    }
}

@Composable
private fun Result(said: Answer, onClear: () -> Unit) {
    Words(said.text, Modifier.widthIn(max = 900.dp), Type.Heading)
    if (said.columns.isNotEmpty()) Table(
        said.rows,
        *said.columns.mapIndexed { i, name ->
            val numeric = said.rows.all { (it[i] as? JsonPrimitive)?.let { cell -> !cell.isString } ?: true }
            textCol<List<JsonElement>>(code("column", name), end = numeric) { cellText(name, it[i]) }
        }.toTypedArray(),
    )
    Split(left = { if (said.assumptions.isNotEmpty()) Section(tr(Res.string.assumptions)) { for (line in said.assumptions) Words(line, color = Palette.Steel) } },
        right = { if (said.sources.isNotEmpty()) Section(tr(Res.string.sources)) { for (line in said.sources) Words(line, color = Palette.Steel) } })
    LinkText(tr(Res.string.clear), onClick = onClear)
}

@Composable
private fun cellText(column: String, cell: JsonElement): String {
    val f = LocalFormat.current
    val value = cell as? JsonPrimitive ?: return "–"
    val number = if (value.isString) null else value.doubleOrNull
    return when {
        value is JsonNull -> "–"
        number != null && column == "on_time" -> f.percent(number)
        number != null -> f.number(number, if (number % 1 == 0.0) 0 else 2)
        column == "item" -> code("item", value.content)
        column == "vehicle_type" -> code("vehicle", value.content)
        column.endsWith("_at") || column == "available_from" -> runCatching { f.dateTime(value.content) }.getOrDefault(value.content)
        else -> value.content
    }
}

/** Statistics name places in Polish. */
@Composable
private fun placeName(polish: String) = LocalApp.current.places.firstOrNull { it.namePl == polish }?.name ?: polish

@Composable
private fun sourceNote(sources: List<String>) = tr(Res.string.quality_note, sources.map { code("data_source", it) }.joinToString())

@Composable
private fun Demand() {
    val f = LocalFormat.current
    Loaded(load { saved<Forecast>("/analytics/forecast", "weeks" to 8) }) { forecast ->
        val past = forecast.history.takeLast(26)
        val gap = List<Double?>(past.size - 1) { null }
        LineChart(
            tr(Res.string.forecast), (past + forecast.forecast).map { f.date(it.week).let { d -> if (f.language == Language.Polish) d.take(5) else d.substringBeforeLast(' ') } }, tr(Res.string.date),
            listOf(
                Series(tr(Res.string.forecast_history), Palette.SeriesA, past.map { it.orders } + List(forecast.forecast.size) { null }),
                // The forecast starts at the last observed week, so that the line does not break.
                Series(tr(Res.string.forecast_next), Palette.SeriesB, gap + past.last().orders + forecast.forecast.map { it.orders }, dashed = true),
            ),
            value = { f.number(it) }, axis = { f.number(it) },
        )
        Words(tr(Res.string.forecast_quality, f.number(forecast.quality.error, 1), f.number(forecast.quality.baselineError, 1)), style = Type.Small)
    }
    Loaded(load { saved<Lanes>("/analytics/lanes") }) { lanes ->
        Section(tr(Res.string.demand)) {
            Table(
                lanes.lanes,
                textCol(tr(Res.string.route), 2f) { "${placeName(it.origin)} → ${placeName(it.destination)}" },
                Col(tr(Res.string.orders), 1.4f) { lane -> Column { Words(f.number(lane.orders)); Meter(lane.orders.toDouble() / lanes.lanes.first().orders) } },
                textCol(tr(Res.string.tonnes), .8f, end = true) { f.number(it.tonnes) },
                textCol(tr(Res.string.rate_km), end = true) { f.money(it.rate, "EUR") },
            )
            Words(sourceNote(lanes.sources), style = Type.Small)
        }
    }
}

@Composable
private fun Regions() {
    val f = LocalFormat.current
    Split(left = {
        Section(tr(Res.string.regions)) {
            Loaded(load { saved<List<RegionBalance>>("/analytics/regions") }) { rows ->
                Table(
                    rows,
                    Col(tr(Res.string.region), 1.6f) { Stacked(it.region, code("country", it.country)) },
                    textCol(tr(Res.string.open_cargo), end = true) { f.number(it.cargo) },
                    textCol(tr(Res.string.vehicles), .8f, end = true) { f.number(it.vehicles) },
                    textCol(tr(Res.string.ratio), end = true) { f.number(it.ratio, 1) },
                )
            }
        }
    }, right = {
        Section(tr(Res.string.balance)) {
            Loaded(load { saved<List<PlaceBalance>>("/analytics/imbalance") }) { rows ->
                Table(
                    rows.take(20),
                    Col(tr(Res.string.place), 1.6f) { Stacked(placeName(it.place), code("country", it.country)) },
                    textCol(tr(Res.string.inbound), end = true) { f.number(it.inbound) },
                    textCol(tr(Res.string.outbound), end = true) { f.number(it.outbound) },
                )
            }
        }
    })
}

@Composable
private fun Carriers() {
    val f = LocalFormat.current
    Loaded(load { saved<List<RankedCarrier>>("/analytics/carriers") }) { rows ->
        Table(
            rows,
            textCol(tr(Res.string.carrier), 1.8f) { it.name },
            Col(tr(Res.string.rating), 1.2f) { Column { Words(f.number(it.score, 1)); Meter(it.score / 100) } },
            textCol(tr(Res.string.on_time), end = true) { f.percent(it.onTime) },
            textCol(tr(Res.string.area_Shipments), end = true) { f.number(it.shipments) },
        )
    }
}
