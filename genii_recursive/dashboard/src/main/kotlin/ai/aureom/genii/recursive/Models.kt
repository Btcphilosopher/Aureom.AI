package ai.aureom.genii.recursive

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject

/** The parts of the API's replies that are shown. Fields that are not listed here are ignored. */

@Serializable
data class RunSummary(
    val id: String,
    val status: String,
    val problem: String,
    val profile: String,
    val answer: String? = null,
    val verdict: String? = null,
    val confidence: Double? = null,
    val cycles: Int = 0,
    val tokens: Int = 0,
    val seconds: Double = 0.0,
    @SerialName("started_at") val startedAt: Double = 0.0,
    val stop: String? = null,
    val live: Boolean = false,
) {
    val isOver get() = status !in setOf("queued", "running")
}

@Serializable
data class GraphNode(
    val id: String,
    val kind: String,
    val label: String,
    val state: String,
    val cycle: Int? = null,
    @SerialName("problem_id") val problemId: String? = null,
    @SerialName("branch_id") val branchId: String? = null,
    val quality: Double? = null,
    val accuracy: Double? = null,
    val detail: String = "",
    val activity: List<String> = emptyList(),
)

@Serializable
data class GraphEdge(val source: String, val target: String, val kind: String)

@Serializable
data class Graph(
    @SerialName("run_id") val runId: String,
    val status: String,
    val sequence: Int = 0,
    val nodes: List<GraphNode>,
    val edges: List<GraphEdge>,
)

@Serializable
data class Hypothesis(
    val strategy: String,
    @SerialName("proposed_solution") val proposedSolution: String = "",
    val assumptions: List<String> = emptyList(),
    @SerialName("required_evidence") val requiredEvidence: List<String> = emptyList(),
    @SerialName("expected_outcome") val expectedOutcome: String = "",
    val weaknesses: List<String> = emptyList(),
    @SerialName("verification_procedure") val verificationProcedure: String = "",
)

@Serializable
data class Branch(
    val id: String,
    val strategy: String,
    val hypothesis: Hypothesis,
    val state: String,
    @SerialName("current_id") val currentId: String? = null,
    val note: String = "",
) {
    val active get() = state in setOf("reasoning", "criticising", "improving", "verifying", "waiting")
}

@Serializable
data class Candidate(
    val id: String,
    @SerialName("branch_id") val branchId: String,
    val iteration: Int,
    val strategy: String,
    val method: String,
    val model: String,
    val reasoning: String = "",
    val code: String? = null,
    val answer: String? = null,
    val problem: String? = null,
    val assumptions: List<String> = emptyList(),
)

@Serializable
data class Check(
    val name: String,
    val outcome: String,
    val detail: String = "",
    val conclusive: Boolean = false,
    val basis: String = "",
)

@Serializable
data class Report(val verdict: String, val checks: List<Check> = emptyList(), val reason: String = "")

@Serializable
data class Quality(
    val accuracy: Double,
    val consistency: Double,
    val verification: Double,
    val completeness: Double,
    val knowledge: Double,
    val total: Double,
)

@Serializable
data class Issue(
    val kind: String,
    val severity: String,
    val statement: String,
    val evidence: String = "",
    val correction: String = "",
    val source: String = "",
    val grounded: Boolean = false,
    val status: String = "open",
)

@Serializable
data class Critique(val issues: List<Issue> = emptyList(), val critics: List<String> = emptyList())

@Serializable
data class Iteration(
    val index: Int,
    @SerialName("branch_id") val branchId: String,
    @SerialName("base_id") val baseId: String? = null,
    @SerialName("candidate_id") val candidateId: String,
    val critique: Critique? = null,
    val report: Report,
    val quality: Quality,
    val delta: Double? = null,
    val accepted: Boolean,
    val reason: String = "",
    val tokens: Int = 0,
    val seconds: Double = 0.0,
)

@Serializable
data class Cycle(
    val index: Int,
    val answer: String? = null,
    val quality: Double,
    val delta: Double? = null,
    val conflicts: List<String> = emptyList(),
    val tokens: Int = 0,
    val seconds: Double = 0.0,
)

@Serializable
data class ProblemNode(
    val id: String,
    val title: String,
    val text: String,
    val state: String,
    @SerialName("parent_id") val parentId: String? = null,
    val answer: String? = null,
    val stop: String? = null,
    val detail: String = "",
)

@Serializable
data class Variable(val name: String, val meaning: String = "")

@Serializable
data class ProblemState(
    val domain: String,
    @SerialName("answer_kind") val answerKind: String,
    @SerialName("desired_outcome") val desiredOutcome: String = "",
    val variables: List<Variable> = emptyList(),
    val known: List<String> = emptyList(),
    val unknown: List<String> = emptyList(),
    val constraints: List<String> = emptyList(),
    val methods: List<String> = emptyList(),
    val missing: List<String> = emptyList(),
    val discarded: List<String> = emptyList(),
)

@Serializable
data class Finding(val question: String, val answer: String, val because: String)

@Serializable
data class Plan(val strategies: List<String> = emptyList(), val findings: List<Finding> = emptyList())

@Serializable
data class Recall(val sources: List<JsonObject> = emptyList())

@Serializable
data class NodeRecord(
    val node: ProblemNode,
    val state: ProblemState? = null,
    val plan: Plan? = null,
    val findings: List<Finding> = emptyList(),
    val recall: Recall? = null,
    val branches: List<Branch> = emptyList(),
    val candidates: List<Candidate> = emptyList(),
    val quality: Map<String, Quality> = emptyMap(),
    val iterations: List<Iteration> = emptyList(),
    val cycles: List<Cycle> = emptyList(),
    @SerialName("best_id") val bestId: String? = null,
)

@Serializable
data class Claim(val statement: String, val status: String, val evidence: String = "")

@Serializable
data class Synthesis(
    val answer: String? = null,
    val explanation: String = "",
    val verdict: String,
    val confidence: Double = 0.0,
    val calibrated: Boolean = false,
    val claims: List<Claim> = emptyList(),
    val uncertainties: List<String> = emptyList(),
)

@Serializable
data class Usage(
    @SerialName("model_calls") val modelCalls: Int = 0,
    @SerialName("prompt_tokens") val promptTokens: Int = 0,
    @SerialName("completion_tokens") val completionTokens: Int = 0,
    @SerialName("tool_runs") val toolRuns: Int = 0,
    @SerialName("model_seconds") val modelSeconds: Double = 0.0,
    @SerialName("by_purpose") val byPurpose: Map<String, Int> = emptyMap(),
) {
    val tokens get() = promptTokens + completionTokens
}

@Serializable
data class Budget(
    @SerialName("max_model_calls") val maxModelCalls: Int,
    @SerialName("max_tokens") val maxTokens: Int,
    @SerialName("max_seconds") val maxSeconds: Double,
)

@Serializable
data class Problem(val text: String)

@Serializable
data class RunRecord(
    val id: String,
    val status: String,
    val problem: Problem,
    val profile: String,
    @SerialName("root_id") val rootId: String,
    val nodes: Map<String, NodeRecord>,
    val synthesis: Synthesis? = null,
    val stop: String? = null,
    val detail: String = "",
    val usage: Usage,
    val budget: Budget,
    val seconds: Double = 0.0,
    val models: Map<String, String> = emptyMap(),
) {
    val root get() = nodes.getValue(rootId)
    val isRunning get() = status == "running"

    fun nodeOf(candidateId: String): NodeRecord? = nodes.values.find { n -> n.candidates.any { it.id == candidateId } }

    fun iterationOf(candidateId: String): Iteration? = nodes.values.flatMap { it.iterations }.find { it.candidateId == candidateId }
}

@Serializable
data class CandidateView(
    val candidate: Candidate,
    val report: Report,
    val quality: Quality,
    val critique: Critique? = null,
    val accepted: Boolean,
    val reason: String,
    @SerialName("is_best") val isBest: Boolean,
)

@Serializable
data class Comparison(
    val a: CandidateView,
    val b: CandidateView,
    @SerialName("same_answer") val sameAnswer: Boolean,
    val difference: List<String>,
    val checks: List<List<String>>,
)

@Serializable
data class Event(
    val sequence: Int,
    val at: Double,
    val kind: String,
    @SerialName("node_id") val nodeId: String? = null,
    @SerialName("branch_id") val branchId: String? = null,
    val data: JsonObject = JsonObject(emptyMap()),
)

@Serializable
data class Status(
    val version: String,
    val models: Map<String, String>,
    @SerialName("model_problems") val modelProblems: Map<String, String?>,
    @SerialName("separate_verifier") val separateVerifier: Boolean,
    val sandbox: String,
    @SerialName("sandbox_problem") val sandboxProblem: String? = null,
    val scheduler: String,
    val memory: String? = null,
    val calibrated: Boolean,
    val calibration: String,
    @SerialName("policy_active") val policyActive: Boolean,
    val observations: Int,
    val running: Int,
    val queued: Int,
)

@Serializable
data class Memory(
    val kind: String,
    val similarity: Double,
    val problem: String,
    val strategy: String,
    val answer: String? = null,
    val evidence: String? = null,
    val status: String? = null,
    val outcome: String? = null,
    val reason: String? = null,
    val support: Int? = null,
    val used: Int? = null,
    @SerialName("run_id") val runId: String,
)

@Serializable
data class SystemResult(
    val system: String,
    val problems: Int,
    val right: Int,
    val accuracy: Double,
    @SerialName("accuracy_low") val low: Double,
    @SerialName("accuracy_high") val high: Double,
    val repaired: Int,
    val lost: Int,
    @SerialName("p_value") val pValue: Double? = null,
    val accepted: Int? = null,
    @SerialName("accepted_right") val acceptedRight: Int? = null,
    @SerialName("calibration_error") val calibrationError: Double? = null,
    val tokens: Double,
)

@Serializable
data class CycleResult(
    val system: String,
    val cycle: Int,
    val active: Int,
    val accuracy: Double,
    val gain: Double,
    val repaired: Int,
    val broken: Int,
    @SerialName("extra_tokens") val extraTokens: Double,
)

@Serializable
data class BenchmarkSummary(
    val name: String,
    val problems: Int,
    val systems: List<SystemResult>,
    val cycles: List<CycleResult> = emptyList(),
    val meta: JsonObject = JsonObject(emptyMap()),
)

/** An example is sent back as the request it is, without the fields meant for people. */
@Serializable
data class Example(
    val name: String,
    val title: String,
    val text: String,
    val domain: String,
    @SerialName("answer_kind") val answerKind: String? = null,
    val choices: List<String>? = null,
    val unit: String? = null,
    val dataset: JsonElement? = null,
)
