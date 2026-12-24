package ai.aureom.genii.recursive

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp

val SYSTEMS = linkedMapOf(
    "single" to "A single pass", "multi_pass" to "B self-revision", "vote" to "V majority vote",
    "recursive" to "C recursive", "parallel" to "D parallel", "full" to "E full system",
)

@Composable
fun BenchmarksScreen(store: Store) {
    LaunchedEffect(Unit) { store.loadBenchmarks() }
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(12.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        val all = store.benchmarks
        if (all == null) Quiet("Reading the results…")
        else if (all.isEmpty()) Panel(Modifier.fillMaxWidth(), "Benchmarks") { Quiet("There are no results yet. Run: genii-recursive bench NAME") }
        all.orEmpty().forEach { Benchmark(it) }
    }
}

@Composable
private fun Benchmark(result: BenchmarkSummary) {
    Panel(Modifier.fillMaxWidth(), result.name, "${result.problems} problems, the same for every system") {
        Table(
            listOf("System", "Right", "Accuracy", "95% interval", "Repaired", "Lost", "p against A", "Accepted answers right", "Calibration error", "Tokens each"),
            listOf(1.5f, 0.8f, 0.8f, 1.2f, 0.8f, 0.6f, 0.9f, 1.6f, 1.2f, 0.9f),
            result.systems.map { s ->
                listOf(
                    cell(SYSTEMS[s.system] ?: s.system), cell("${s.right} of ${s.problems}"), cell(percent(s.accuracy)), cell("${percent(s.low)} to ${percent(s.high)}"),
                    cell("${s.repaired}"), cell("${s.lost}"), cell(s.pValue?.let { decimals(it, 3) } ?: "–"),
                    cell(s.accepted?.let { "${s.acceptedRight} of $it" } ?: "–"), cell(s.calibrationError?.let { decimals(it) } ?: "–"), cell(count(s.tokens.toInt())),
                )
            },
        )
        Gap(4)
        Quiet("Repaired and lost count problems on which the system and the single pass differ. Calibration error is the mean gap between confidence and accuracy.")
        // The three systems that go on for several cycles.
        val lines = listOf("multi_pass", "recursive", "full").mapIndexedNotNull { i, name ->
            result.cycles.filter { it.system == name }.sortedBy { it.cycle }.takeIf { it.isNotEmpty() }?.let { Series(SYSTEMS.getValue(name), it.map { c -> c.accuracy }, palette.series[i]) }
        }
        if (lines.isNotEmpty()) {
            Gap(16)
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                Text("Problems solved, by the number of cycles allowed", style = MaterialTheme.typography.titleSmall)
                SeriesKey(lines.map { it.name to it.color })
            }
            CycleChart(lines, emptyList(), Modifier.fillMaxWidth().height(220.dp), asPercent = true) { cycle ->
                result.cycles.filter { it.cycle == cycle }.map { "${SYSTEMS[it.system]}: ${percent(it.accuracy)}, ${it.repaired} repaired, ${it.broken} broken" }
            }
        }
    }
}

@Composable
fun MemoryScreen(store: Store) {
    var query by remember { mutableStateOf("") }
    Column(Modifier.fillMaxSize().padding(12.dp)) {
        Panel(Modifier.fillMaxSize(), "Memory", "verified results are kept apart from hypotheses") {
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                OutlinedTextField(query, { query = it }, Modifier.weight(1f), singleLine = true, placeholder = { Quiet("Describe a problem") }, textStyle = MaterialTheme.typography.bodyMedium)
                Button({ store.searchMemory(query.trim()) }, enabled = query.trim().length > 1) { Text("Search") }
            }
            Gap(12)
            val found = store.memories
            if (found == null) Quiet("Finds problems the engine has solved or failed to solve before.")
            else if (found.isEmpty()) Quiet("Nothing similar.")
            else Found(found)
        }
    }
}

@Composable
private fun Found(memories: List<Memory>) {
    Column(Modifier.verticalScroll(rememberScrollState())) {
        Table(
            listOf("Kind", "Similarity", "Problem", "Approach", "Answer", "Evidence or outcome"), listOf(1f, 0.7f, 3.4f, 1.2f, 1f, 2.4f),
            memories.map { m ->
                listOf(
                    { StateMark(m.kind) }, cell(decimals(m.similarity)), cell(m.problem), cell(m.strategy.replace('_', ' ')),
                    cell(m.answer?.lineSequence()?.first() ?: "–"), cell(listOfNotNull(m.evidence, m.outcome, m.reason).filter { it.isNotBlank() }.joinToString(", ")),
                )
            },
        )
    }
}

@Composable
fun SystemScreen(store: Store) {
    val status = store.status
    if (status == null) Quiet("The engine did not answer yet.", Modifier.padding(12.dp)) else System(status)
}

// Leaving a block of Column or Panel early, with return@Column, breaks Compose 1.5 as soon as the block runs again.
@Composable
private fun System(status: Status) {
    Column(Modifier.fillMaxSize().padding(12.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Panel(Modifier.fillMaxWidth(), "Models") {
            for ((role, model) in status.models) {
                val fault = status.modelProblems[model]
                Row(Modifier.padding(vertical = 3.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    StateMark(if (fault == null) "pass" else "fail", withWord = false)
                    Text("$role: $model", style = MaterialTheme.typography.bodySmall)
                    if (fault != null) Quiet(fault)
                }
            }
            Gap(4)
            Quiet(if (status.separateVerifier) "The verifier is another model than the generator." else "The verifier is the same model as the generator, so its agreement counts for less.")
        }
        Panel(Modifier.fillMaxWidth(), "Engine") {
            Entry("version", status.version)
            Entry("sandbox", status.sandboxProblem ?: status.sandbox)
            Entry("scheduler", status.scheduler)
            Entry("memory", status.memory ?: "off")
            Entry("runs", "${status.running} running, ${status.queued} waiting")
            Entry("confidence", status.calibration)
            Entry("strategies", if (status.policyActive) "chosen by measured success" else "fixed order, ${status.observations} observations so far")
        }
    }
}
