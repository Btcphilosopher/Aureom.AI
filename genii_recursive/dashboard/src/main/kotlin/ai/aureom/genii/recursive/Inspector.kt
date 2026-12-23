package ai.aureom.genii.recursive

import androidx.compose.foundation.VerticalScrollbar
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.rememberScrollbarAdapter
import androidx.compose.foundation.verticalScroll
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
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp

@Composable
fun Inspector(store: Store, record: RunRecord, modifier: Modifier) {
    var tab by remember { mutableStateOf(0) }
    LaunchedEffect(store.focus) { if (store.focus != null) tab = 1 }
    Panel(modifier) {
        Tabs(listOf("Result", "Details", "Critic", "Compare", "Memory"), tab) { tab = it }
        Gap(12)
        // Every tab and every node starts at its top.
        val scroll = remember(tab, store.focus, record.id) { androidx.compose.foundation.ScrollState(0) }
        Box(Modifier.fillMaxSize()) {
            Column(Modifier.fillMaxSize().verticalScroll(scroll).padding(end = 10.dp)) {
                when (tab) {
                    0 -> Result(record)
                    1 -> Details(record, store.graph?.nodes?.find { it.id == store.focus })
                    2 -> Findings(record)
                    3 -> Compare(store, record)
                    else -> Recalled(record)
                }
            }
            VerticalScrollbar(rememberScrollbarAdapter(scroll), Modifier.align(Alignment.CenterEnd).fillMaxHeight())
        }
    }
}

@Composable
private fun Result(record: RunRecord) {
    val synthesis = record.synthesis
    if (synthesis == null) {
        Quiet(if (record.isRunning) "The run is not finished. This will show the answer and what it rests on." else record.detail.ifBlank { "This run has no result." })
        return
    }
    Section("Answer") {
        if (synthesis.answer != null) Written(synthesis.answer, code = synthesis.answer.contains('\n')) else Quiet("No answer was found.")
        Gap(8)
        StateMark(synthesis.verdict)
        Gap(4)
        val basis = if (synthesis.calibrated) "calibrated on measured results" else "an estimate that was not calibrated yet"
        Quiet("Chance to be right: ${percent(synthesis.confidence)}, $basis")
    }
    record.stop?.let { stop -> Section("Why it stopped") { Text("${stop.replace('_', ' ')}: ${record.detail.ifBlank { record.root.node.detail }}", style = MaterialTheme.typography.bodySmall) } }
    for ((status, title) in listOf("verified" to "Verified", "refuted" to "Refuted", "uncertain" to "Uncertain", "assumed" to "Assumed")) {
        val claims = synthesis.claims.filter { it.status == status }
        val open = if (status == "uncertain") synthesis.uncertainties else emptyList()
        if (claims.isEmpty() && open.isEmpty()) continue
        Section(title) {
            for (claim in claims) {
                Row(Modifier.padding(vertical = 3.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    StateMark(claim.status, withWord = false)
                    Column {
                        Text(claim.statement, style = MaterialTheme.typography.bodySmall)
                        if (claim.evidence.isNotBlank()) Quiet(claim.evidence)
                    }
                }
            }
            Bullets(open)
        }
    }
    if (synthesis.explanation.isNotBlank()) Section("Explanation") { Written(synthesis.explanation) }
    Section("Compute") {
        val total = record.usage.byPurpose.values.sum().coerceAtLeast(1)
        for ((purpose, tokens) in record.usage.byPurpose.entries.sortedByDescending { it.value }) {
            Entry(purpose.replace('_', ' '), "${count(tokens)} tokens, ${percent(tokens.toDouble() / total)}")
        }
        Entry("model time", duration(record.usage.modelSeconds))
        record.models.forEach { (role, model) -> Entry(role, model) }
    }
}

@Composable
private fun Details(record: RunRecord, node: GraphNode?) {
    when (node?.kind) {
        null -> Quiet("Choose a node of the graph.")
        "problem" -> record.nodes[node.id]?.let { AboutProblem(it) }
        "branch" -> record.nodes.values.flatMap { it.branches }.find { it.id == node.id }?.let { AboutBranch(it) }
        "candidate", "critique" -> {
            val id = node.id.removeSuffix(":critique")
            val step = record.iterationOf(id)
            if (node.kind == "critique") Issues(step?.critique) else record.nodeOf(id)?.let { AboutCandidate(it, id) }
        }
        "synthesis" -> Result(record)
        "memory" -> Recalled(record)
    }
}

@Composable
private fun AboutProblem(record: NodeRecord) {
    Section(record.node.title) {
        StateMark(record.node.state)
        Gap(6)
        Written(record.node.text)
    }
    record.state?.let { state ->
        Section("Problem state") {
            Entry("domain", state.domain)
            Entry("answer", state.answerKind)
            if (state.desiredOutcome.isNotBlank()) Entry("wanted", state.desiredOutcome)
            if (state.methods.isNotEmpty()) Entry("methods", state.methods.joinToString(", ") { it.replace('_', ' ') })
        }
        for ((title, lines) in listOf(
            "Known" to state.known, "Unknown" to state.unknown, "Constraints" to state.constraints,
            "Variables" to state.variables.map { "${it.name}: ${it.meaning}" }, "Missing" to state.missing,
            "Left out, because the text does not support it" to state.discarded,
        )) if (lines.isNotEmpty()) Section(title) { Bullets(lines) }
    }
    val findings = (record.plan?.findings.orEmpty() + record.findings).distinct()
    if (findings.isNotEmpty()) {
        Section("GENII-META") {
            for (finding in findings) {
                Column(Modifier.padding(vertical = 4.dp)) {
                    Quiet(finding.question)
                    Text(finding.answer, style = MaterialTheme.typography.bodySmall)
                    Quiet(finding.because)
                }
            }
        }
    }
}

@Composable
private fun AboutBranch(branch: Branch) {
    val hypothesis = branch.hypothesis
    Section(branch.strategy.replace('_', ' ').replaceFirstChar { it.uppercase() }) {
        StateMark(branch.state)
        if (branch.note.isNotBlank()) Quiet(branch.note, Modifier.padding(top = 4.dp))
    }
    if (hypothesis.proposedSolution.isNotBlank()) Section("Proposed solution") { Text(hypothesis.proposedSolution, style = MaterialTheme.typography.bodySmall) }
    if (hypothesis.assumptions.isNotEmpty()) Section("Assumptions") { Bullets(hypothesis.assumptions) }
    if (hypothesis.requiredEvidence.isNotEmpty()) Section("Evidence it needs") { Bullets(hypothesis.requiredEvidence) }
    if (hypothesis.expectedOutcome.isNotBlank()) Section("Expected outcome") { Text(hypothesis.expectedOutcome, style = MaterialTheme.typography.bodySmall) }
    if (hypothesis.weaknesses.isNotEmpty()) Section("Possible weaknesses") { Bullets(hypothesis.weaknesses) }
    if (hypothesis.verificationProcedure.isNotBlank()) {
        Section("How it is verified") { Text(hypothesis.verificationProcedure, style = MaterialTheme.typography.bodySmall) }
    }
}

@Composable
private fun AboutCandidate(record: NodeRecord, id: String) {
    val candidate = record.candidates.find { it.id == id } ?: return
    val step = record.iterations.find { it.candidateId == id }
    Section(if (id == record.bestId) "Best answer" else "Answer") {
        if (candidate.code != null) Written(candidate.code, code = true) else Written(candidate.answer ?: candidate.problem ?: "none")
    }
    if (step != null) {
        Section(if (step.accepted) "Why it was kept" else "Why it was refused") {
            StateMark(step.report.verdict)
            Gap(4)
            Text(step.reason, style = MaterialTheme.typography.bodySmall)
            if (step.report.reason !in step.reason) Quiet(step.report.reason)
        }
        Section("Quality") { Shares(record.quality[id] ?: step.quality) }
        Section("Checks") { Checks(step.report.checks) }
        step.critique?.let { Section("The critique it answers") { Issues(it) } }
    }
    if (candidate.reasoning.isNotBlank()) Section("Reasoning") { Written(candidate.reasoning) }
    Section("Origin") {
        Entry("approach", candidate.strategy.replace('_', ' '))
        Entry("model", candidate.model)
        Entry("cycle", "${candidate.iteration}")
        step?.let { Entry("cost", "${count(it.tokens)} tokens, ${duration(it.seconds)}") }
    }
}

@Composable
private fun Shares(quality: Quality) {
    ShareBar("Chance to be right", quality.accuracy)
    ShareBar("Consistency", quality.consistency)
    ShareBar("Verification", quality.verification)
    ShareBar("Completeness", quality.completeness)
    ShareBar("Knowledge used", quality.knowledge)
    Entry("together", decimals(quality.total, 3))
}

@Composable
private fun Checks(checks: List<Check>) {
    if (checks.isEmpty()) return Quiet("No check could be applied.")
    for (check in checks) {
        Row(Modifier.padding(vertical = 3.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            StateMark(check.outcome, withWord = false)
            Column {
                Text(check.name.replace('_', ' ') + if (check.conclusive) ", conclusive" else "", style = MaterialTheme.typography.bodySmall)
                if (check.detail.isNotBlank()) Quiet(check.detail, maxLines = 8)
            }
        }
    }
}

@Composable
private fun Issues(critique: Critique?) {
    if (critique == null || critique.issues.isEmpty()) return Quiet("The critic found nothing.")
    for (issue in critique.issues) {
        Column(Modifier.fillMaxWidth().padding(vertical = 6.dp)) {
            Text(issue.statement, style = MaterialTheme.typography.bodySmall)
            val basis = if (issue.grounded) "confirmed by a check" else "an opinion of a model"
            Quiet("${issue.severity}, ${issue.kind.replace('_', ' ')}, $basis, ${issue.status}")
            if (issue.evidence.isNotBlank()) Entry("evidence", issue.evidence)
            if (issue.correction.isNotBlank()) Entry("correction", issue.correction)
            Entry("found by", issue.source)
        }
    }
}

@Composable
private fun Findings(record: RunRecord) {
    val steps = record.nodes.values.flatMap { node -> node.iterations.filter { it.critique != null }.map { node to it } }
    if (steps.isEmpty()) return Quiet("No critique yet. A run without improvement cycles has none.")
    for ((node, step) in steps) {
        val branch = node.branches.find { it.id == step.branchId }?.strategy?.replace('_', ' ')
        Section("Cycle ${step.index}, $branch") { Issues(step.critique) }
    }
}

@Composable
private fun Compare(store: Store, record: RunRecord) {
    val all = record.nodes.values.flatMap { node -> node.candidates.map { node to it } }
    if (all.size < 2) return Quiet("There is only one candidate so far.")
    fun name(pair: Pair<NodeRecord, Candidate>): String {
        val (node, c) = pair
        return "${c.strategy.replace('_', ' ')}, cycle ${c.iteration}: ${c.answer?.lineSequence()?.first()?.take(24) ?: "none"}${if (c.id == node.bestId) " (best)" else ""}"
    }
    var a by remember(record.id) { mutableStateOf(all.first().second.id) }
    var b by remember(record.id) { mutableStateOf(record.root.bestId?.takeIf { it != a } ?: all.last().second.id) }
    LaunchedEffect(record.id, a, b) { store.compare(a, b) }
    Choice(name(all.first { it.second.id == a }), all, ::name) { a = it.second.id }
    Gap(6)
    Choice(name(all.first { it.second.id == b }), all, ::name) { b = it.second.id }
    Gap(12)
    val both = store.comparison ?: return
    val sides = listOf(both.a, both.b)
    Section(if (both.sameAnswer) "The same answer" else "Different answers") {
        val row: (String, (CandidateView) -> @Composable () -> Unit) -> List<@Composable () -> Unit> = { title, of -> listOf<@Composable () -> Unit>({ Quiet(title) }) + sides.map(of) }
        Table(
            listOf("", "first", "second"), listOf(1f, 1.2f, 1.2f),
            listOf(
                row("answer") { cell(it.candidate.answer?.lineSequence()?.first() ?: "none") },
                row("verdict") { view -> { StateMark(view.report.verdict) } },
                row("quality") { cell(decimals(it.quality.total, 3)) },
                row("chance") { cell(percent(it.quality.accuracy)) },
                row("decision") { cell(if (it.accepted) "kept" else "refused") },
            ),
        )
    }
    for (view in sides) Section(if (view === both.a) "First" else "Second") { Text(view.reason, style = MaterialTheme.typography.bodySmall) }
    if (both.checks.isNotEmpty()) {
        Section("Checks with different results") {
            Table(listOf("", "first", "second"), listOf(1f, 1.2f, 1.2f), both.checks.map { row -> listOf<@Composable () -> Unit>({ Quiet(row[0].replace('_', ' ')) }, { StateMark(row[1]) }, { StateMark(row[2]) }) })
        }
    }
    if (both.difference.isNotEmpty()) {
        Section("What changed") {
            for (line in both.difference) {
                val mark = line.take(1)
                Row {
                    Text(if (mark in setOf("+", "-")) mark else " ", Modifier.width(14.dp), fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall)
                    Text(line.drop(1), fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall, color = if (mark in setOf("+", "-")) palette.text else palette.quiet)
                }
            }
        }
    }
}

@Composable
private fun Recalled(record: RunRecord) {
    val sources = record.nodes.values.flatMap { it.recall?.sources.orEmpty() }
    if (sources.isEmpty()) return Quiet("Memory held nothing similar enough, or was not used in this run.")
    for (source in sources) {
        Section(source.text("kind")?.replaceFirstChar { it.uppercase() } ?: "Memory") {
            for (key in source.keys) if (key !in setOf("kind", "id")) source.text(key)?.let { Entry(key.replace('_', ' '), it) }
        }
    }
}
