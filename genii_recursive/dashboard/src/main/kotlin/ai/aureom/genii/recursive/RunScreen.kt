package ai.aureom.genii.recursive

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonPrimitive
import java.util.Locale

/** The ways to solve a problem, from the simplest to the whole system, with what each of them does. */
val PROFILES = listOf(
    "full" to "Full system: decomposes, explores, criticises, improves, remembers",
    "recursive" to "Recursive: one approach, criticised and improved",
    "parallel" to "Parallel: several approaches, ranked, not improved",
    "single" to "Single pass: one answer from the model",
)

@Composable
fun RunsScreen(store: Store) {
    Row(Modifier.fillMaxSize().padding(12.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        Column(Modifier.width(280.dp).fillMaxHeight(), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            NewProblem(store)
            RunList(store, Modifier.weight(1f))
        }
        val record = store.record
        if (record == null) {
            Panel(Modifier.weight(1f).fillMaxHeight()) {
                Quiet(if (store.selected == null) "Enter a problem or choose an example to start the first run." else "Reading the run…")
            }
        } else {
            Column(Modifier.weight(1f).fillMaxHeight(), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                Heading(store, record)
                store.graph?.let { graph ->
                    Panel(Modifier.weight(1f).fillMaxWidth()) {
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                            Text("Recursive intelligence graph", style = MaterialTheme.typography.titleSmall)
                            GraphKey()
                        }
                        GraphView(graph, record.root.bestId, store.focus, { store.focus = it }, Modifier.weight(1f).fillMaxWidth())
                    }
                }
                Progress(store, record, Modifier.height(252.dp))
            }
            Inspector(store, record, Modifier.width(400.dp).fillMaxHeight())
        }
    }
}

@Composable
private fun NewProblem(store: Store) {
    var text by remember { mutableStateOf("") }
    var example by remember { mutableStateOf<Example?>(null) }
    var profile by remember { mutableStateOf(PROFILES[0]) }
    Panel(Modifier.fillMaxWidth(), "New problem") {
        OutlinedTextField(
            text, { text = it }, Modifier.fillMaxWidth().height(112.dp).testTag("problem"),
            textStyle = MaterialTheme.typography.bodyMedium, placeholder = { Quiet("A problem with a checkable answer") },
        )
        Gap(8)
        Choice(example?.title ?: "Examples", store.examples, { it.title }) {
            example = it
            text = it.text
        }
        Gap(6)
        Choice(profile.second, PROFILES, { it.second }) { profile = it }
        Gap(10)
        Button({ store.start(text.trim(), profile.first, example) }, Modifier.fillMaxWidth(), enabled = text.isNotBlank() && store.offline == null) {
            Text("Solve")
        }
    }
}

@Composable
fun <T> Choice(shown: String, choices: List<T>, name: (T) -> String, onChoose: (T) -> Unit) {
    var open by remember { mutableStateOf(false) }
    Box {
        Row(
            Modifier.fillMaxWidth().clip(RoundedCornerShape(6.dp)).background(palette.raised).clickable { open = true }.padding(horizontal = 10.dp, vertical = 7.dp),
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            Text(shown, Modifier.weight(1f), style = MaterialTheme.typography.bodySmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Quiet("▾")
        }
        DropdownMenu(open, { open = false }) {
            for (choice in choices) {
                DropdownMenuItem({ Text(name(choice), style = MaterialTheme.typography.bodySmall) }, {
                    open = false
                    onChoose(choice)
                })
            }
        }
    }
}

@Composable
private fun RunList(store: Store, modifier: Modifier) {
    Panel(modifier.fillMaxWidth(), "Runs") {
        LazyColumn(verticalArrangement = Arrangement.spacedBy(2.dp)) {
            items(store.runs, { it.id }) { run ->
                val chosen = run.id == store.selected
                Row(
                    Modifier.fillMaxWidth().clip(RoundedCornerShape(6.dp)).background(if (chosen) palette.raised else Color.Transparent)
                        .clickable { store.select(run.id) }.padding(horizontal = 8.dp, vertical = 6.dp),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    StateMark(if (run.status == "finished") run.verdict ?: "failed" else run.status, withWord = false)
                    Column {
                        Text(run.problem, style = MaterialTheme.typography.bodySmall, maxLines = 2, overflow = TextOverflow.Ellipsis)
                        val answer = run.answer?.lineSequence()?.first()
                        Quiet(listOfNotNull(run.profile, answer ?: if (run.isOver) "no answer" else run.status).joinToString(", "), maxLines = 1)
                    }
                }
            }
        }
    }
}

@Composable
private fun Heading(store: Store, record: RunRecord) {
    val summary = store.runs.find { it.id == record.id }
    val candidates = record.nodes.values.sumOf { it.candidates.size }
    val working = record.nodes.values.sumOf { n -> n.branches.count { it.active } }
    Panel(Modifier.fillMaxWidth()) {
        Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            Text(record.problem.text, Modifier.weight(1f), style = MaterialTheme.typography.titleMedium, maxLines = 2, overflow = TextOverflow.Ellipsis)
            if (record.isRunning) OutlinedButton({ store.cancel(record.id) }) { Text("Cancel") }
        }
        Gap(10)
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.Top) {
            Column {
                Quiet("Status")
                Gap(4)
                StateMark(record.synthesis?.verdict ?: record.status)
            }
            Figure("Cycles", "${maxOf(0, record.root.cycles.size - 1)}")
            Figure("Branches", "$working", "of ${record.nodes.values.sumOf { it.branches.size }} active")
            Figure("Candidates", "$candidates")
            val tokens = record.usage.tokens
            Figure("Tokens", compact(tokens), "of ${compact(record.budget.maxTokens)}", tokens.toDouble() / record.budget.maxTokens)
            val calls = record.usage.modelCalls
            Figure("Model calls", "$calls", "of ${record.budget.maxModelCalls}", calls.toDouble() / record.budget.maxModelCalls)
            Figure("Tool runs", "${record.usage.toolRuns}")
            val seconds = summary?.seconds ?: record.seconds
            val clock = String.format(Locale.ROOT, "%d:%02d", seconds.toInt() / 60, seconds.toInt() % 60)
            Figure("Time", clock, "min", seconds / record.budget.maxSeconds)
        }
    }
}

@Composable
private fun Progress(store: Store, record: RunRecord, modifier: Modifier) {
    val node = store.focus?.let { id -> record.nodes[id] ?: record.nodeOf(id) ?: record.nodes.values.find { n -> n.branches.any { it.id == id } } } ?: record.root
    var tab by remember { mutableStateOf(0) }
    Panel(modifier.fillMaxWidth()) {
        Tabs(listOf("Quality", "Iterations", "Activity"), tab) { tab = it }
        Gap(8)
        when (tab) {
            0 -> QualityProgress(node, over = record.status != "running")
            1 -> Iterations(node) { store.focus = it }
            else -> Activity(store.events)
        }
    }
}

@Composable
private fun QualityProgress(node: NodeRecord, over: Boolean) {
    if (node.cycles.isEmpty()) return Quiet(if (over) "No attempt was finished." else "The first attempts are not finished yet.")
    val refused = node.iterations.filter { !it.accepted }.map { Mark(it.index, it.quality.total, "") }
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
        Quiet("Quality of the best answer after each cycle")
        SeriesKey(listOf("best so far" to palette.accent, "refused revision" to palette.line))
    }
    CycleChart(listOf(Series("best", node.cycles.map { it.quality }, palette.accent)), refused, Modifier.fillMaxSize()) { cycle ->
        val at = node.cycles.getOrNull(cycle)
        listOfNotNull(
            at?.let { "quality ${decimals(it.quality, 3)}${it.delta?.let { d -> ", change ${signed(d)}" } ?: ""}" },
            at?.answer?.let { "answer ${it.lineSequence().first()}" },
        ) + node.iterations.filter { it.index == cycle }.map { step ->
            val strategy = node.branches.find { it.id == step.branchId }?.strategy?.replace('_', ' ')
            "$strategy: ${decimals(step.quality.total)}, ${step.report.verdict}${if (step.accepted) "" else ", refused"}"
        }
    }
}

@Composable
private fun Iterations(node: NodeRecord, onChoose: (String) -> Unit) {
    LazyColumn {
        item {
            Table(
                listOf("Cycle", "Approach", "Answer", "Verdict", "Quality", "Change", "Decision"),
                listOf(0.6f, 1.6f, 1.4f, 1.5f, 0.8f, 0.8f, 2.9f),
                node.iterations.map { step ->
                    val candidate = node.candidates.find { it.id == step.candidateId }
                    listOf(
                        cell("${step.index}"),
                        cell(node.branches.find { it.id == step.branchId }?.strategy?.replace('_', ' ') ?: ""),
                        cell(candidate?.answer?.lineSequence()?.first() ?: "none"),
                        { StateMark(step.report.verdict) },
                        cell(decimals(step.quality.total)),
                        cell(signed(step.delta)),
                        cell((if (step.accepted) "kept: " else "refused: ") + step.reason),
                    )
                },
                onClick = { onChoose(node.iterations[it].candidateId) },
            )
        }
    }
}

private val CLOCK = DateTimeFormatter.ofPattern("HH:mm:ss").withZone(ZoneId.systemDefault())

/** What the engine reported, newest last. */
@Composable
private fun Activity(events: List<Event>) {
    if (events.isEmpty()) return Quiet("The events of this run were not kept. Its record is complete.")
    val list = rememberLazyListState()
    LaunchedEffect(events.size) { list.scrollToItem(events.size - 1) }
    LazyColumn(state = list) {
        items(events, { it.sequence }) { event ->
            Row(Modifier.padding(vertical = 1.dp)) {
                Quiet(CLOCK.format(Instant.ofEpochMilli((event.at * 1000).toLong())), Modifier.width(64.dp))
                Text(event.kind.replace('_', ' '), Modifier.width(150.dp), style = MaterialTheme.typography.bodySmall, fontWeight = FontWeight.Medium)
                Quiet(describe(event), maxLines = 1)
            }
        }
    }
}

/** The simple values of an event, in the order the engine wrote them. */
fun describe(event: Event): String = event.data.entries.mapNotNull { (key, value) ->
    when (value) {
        is JsonObject -> null
        is JsonArray -> if (value.isEmpty() || value[0] is JsonObject) "${value.size} $key" else "$key ${value.joinToString(", ") { it.jsonPrimitive.content }}"
        else -> value.jsonPrimitive.content.takeIf { it != "null" && it.isNotBlank() }?.let { "$key ${it.lineSequence().first().take(120)}" }
    }
}.joinToString("  ·  ")
