package ai.aureom.genii.dashboard

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlinx.serialization.json.JsonElement

val SECTIONS = listOf(
    "CONTINUAL ENGINE", "DATA INGESTION", "COMPRESSION ENGINE", "KNOWLEDGE SYNTHESIS", "NEURAL RELEARNING",
    "SYNTHETIC DATA", "MEMORY CONSOLIDATION", "KNOWLEDGE GRAPH", "PERFORMANCE ANALYTICS", "24-HOUR REPORT",
)

/** What the sections can ask the backend to do. Implementations run on a background dispatcher. */
interface Actions {
    fun pause()
    fun resume()
    fun approve(id: String)
    fun reject(id: String)
    fun search(query: String, onResult: (JsonElement?, String?) -> Unit)
    fun node(id: String, onResult: (JsonElement?, String?) -> Unit)
    fun report(cycle: Long, onResult: (String?, String?) -> Unit)
    val message: String?
}

@Composable
fun Button(text: String, enabled: Boolean = true, color: Color = Palette.blue, onClick: () -> Unit) {
    Text(
        text.uppercase(),
        style = Type.label.copy(color = if (enabled) color else Palette.faint, fontWeight = FontWeight.Bold),
        modifier = Modifier.border(1.dp, if (enabled) color else Palette.graphiteLine)
            .let { if (enabled) it.clickable(onClick = onClick) else it }.padding(horizontal = 10.dp, vertical = 5.dp),
    )
}

private fun h(snap: Snapshot): JsonElement? = snap["status"]["headline"]

// --------------------------------------------------------------------------------------------- 1 CONTINUAL ENGINE

@Composable
fun EngineSection(snap: Snapshot, actions: Actions) {
    val st = snap["status"]
    val cyc = st["cycle"]
    var selected by remember { mutableStateOf<String?>(null) }
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        TileRow(
            { Tile("cycle", cyc["number"].lng?.toString() ?: Fmt.NONE, Modifier.weight(1f), cyc["status"].str?.uppercase(), Palette.white) },
            { Tile("stage", Fmt.stageTitle(cyc["current_stage"].str ?: if (cyc["status"].str == "completed") "complete" else null), Modifier.weight(1.4f),
                "${cyc["stages_completed"].lng ?: 0}/${cyc["stages_total"].lng ?: 8} stages done", Palette.amber) },
            { Tile("cycle progress", Fmt.pct(cyc["time_fraction"].dbl), Modifier.weight(1f), "of the 24 h window") },
            { Tile("mode", cyc["mode"].str?.uppercase() ?: Fmt.NONE, Modifier.weight(1f), cyc["time_scale"].dbl?.let { "×${Fmt.num(it, 0)} time scale" }) },
            { Tile("cycle clock", Fmt.hhmm(Fmt.instant(cyc["virtual_now"].str)), Modifier.weight(1f), "UTC, cycle time") },
            { Tile("heartbeat", Fmt.duration(cyc["heartbeat_age_seconds"].dbl), Modifier.weight(1f), "since the scheduler's last beat",
                if ((cyc["heartbeat_age_seconds"].dbl ?: 0.0) > 30) Palette.amber else Palette.white) },
        )
        Panel("24-hour cycle", note = "hover a stage for its numbers · click to select") {
            ProgressBar(cyc["time_fraction"].dbl, Modifier.fillMaxWidth())
            Timeline24h(cyc, selected) { selected = it }
            val span = TimelineGeometry.spans(cyc).firstOrNull { it.stage == selected }
            if (span != null) {
                val start = Fmt.instant(cyc["cycle_start"].str)
                Row(horizontalArrangement = Arrangement.spacedBy(24.dp)) {
                    Column(Modifier.weight(1f)) {
                        KeyValue("stage", Fmt.stageTitle(span.stage))
                        KeyValue("status", span.status.uppercase(), Palette.status(span.status))
                        KeyValue("planned window", "${Fmt.cycleOffset(span.plannedStart, start)} → ${Fmt.cycleOffset(span.plannedEnd, start)}")
                        KeyValue("actual", "${Fmt.cycleOffset(span.actualStart, start)} → ${Fmt.cycleOffset(span.actualEnd, start)}")
                    }
                    Column(Modifier.weight(1f)) {
                        KeyValue("compute (wall)", Fmt.duration(span.computeSeconds))
                        KeyValue("work units", "${span.workDone} / ${span.workTotal}")
                        KeyValue("error", span.error ?: "none", if (span.error != null) Palette.alert else Palette.dim)
                    }
                }
            }
        }
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Panel("control", Modifier.weight(1f)) {
                val paused = cyc["paused"].bool == true
                KeyValue("scheduler", if (paused) "PAUSED" else (cyc["status"].str ?: "idle").uppercase(), if (paused) Palette.amber else Palette.white)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button("pause", enabled = !paused, color = Palette.amber) { actions.pause() }
                    Button("resume", enabled = paused) { actions.resume() }
                }
                actions.message?.let { Text(it, style = Type.small.copy(color = Palette.amber)) }
                val pm = st["production_model"]
                KeyValue("production model", Fmt.shortId(pm["id"].str))
                KeyValue("objective J", Fmt.num(pm["objective"].dbl))
                KeyValue("parameters", Fmt.count(pm["parameters"].lng))
                val waiting = st["awaiting_approval"].items
                if (waiting.isNotEmpty()) {
                    Text("AWAITING APPROVAL", style = Type.heading.copy(color = Palette.amber))
                    waiting.forEach { m ->
                        val id = m["id"].str ?: return@forEach
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            Text("${Fmt.shortId(id)}  J ${Fmt.num(m["objective"].dbl)}", style = Type.body, modifier = Modifier.weight(1f))
                            Button("approve") { actions.approve(id) }
                            Button("reject", color = Palette.alert) { actions.reject(id) }
                        }
                    }
                }
            }
            Panel("engine", Modifier.weight(1f)) {
                val e = st["engine"]
                KeyValue("database", e["database"].str ?: Fmt.NONE)
                KeyValue("object store", e["object_store"].str ?: Fmt.NONE)
                KeyValue("statistics engine", e["stats_engine"].str?.uppercase() ?: Fmt.NONE)
                KeyValue("native backend", "${e["native"]["backend"].str ?: Fmt.NONE} ${e["native"]["version"].str ?: ""}")
                KeyValue("vector index", e["vector_backend"].str ?: Fmt.NONE)
                KeyValue("graph store", e["graph_backend"].str ?: Fmt.NONE)
                KeyValue("embedder", e["embedder"].str ?: Fmt.NONE)
                KeyValue("config hash", e["config_hash"].str ?: Fmt.NONE)
                val audit = snap["audit"]
                KeyValue("audit chain", audit["chain_ok"].bool?.let { if (it) "intact (${audit["events"].lng} events)" else "BROKEN" } ?: Fmt.NONE,
                    if (audit["chain_ok"].bool == false) Palette.alert else Palette.white)
            }
        }
        Panel("cycles") {
            Table(
                listOf(Col("cycle", 0.6f), Col("status", 1.2f), Col("mode", 1f), Col("planned start", 1.6f), Col("ended", 1.6f),
                    Col("objective J", 1f, true), Col("decision", 1.2f)),
                snap["cycles"].items.reversed().map { c ->
                    listOf(c["number"].str ?: "", "§" + (c["status"].str ?: ""), c["mode"].str ?: Fmt.NONE,
                        Fmt.stamp(Fmt.instant(c["planned_start"].str)), Fmt.stamp(Fmt.instant(c["ended_at"].str)),
                        Fmt.num(c["objective"].dbl), c["decision"].str?.let { "§$it" } ?: Fmt.NONE)
                },
            )
        }
    }
}

// --------------------------------------------------------------------------------------------- 2 DATA INGESTION

@Composable
fun IngestionSection(snap: Snapshot) {
    val hd = h(snap)
    val m = snap["metrics"]
    val datasets = snap["datasets"]["datasets"].items
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        TileRow(
            { Tile("records processed", Fmt.count(hd["total_records_processed"].lng), Modifier.weight(1f), "all versions, all cycles") },
            { Tile("current records", Fmt.count(hd["current_records"].lng), Modifier.weight(1f), "latest versions") },
            { Tile("dataset size", Fmt.bytes(hd["total_dataset_bytes"].lng), Modifier.weight(1f), "original bytes") },
            { Tile("datasets", Fmt.count(datasets.size), Modifier.weight(1f), "${datasets.map { it["domain"].str }.toSet().size} domains") },
            { Tile("validation", "${datasets.count { it["validation"].str == "pass" }}/${datasets.size}", Modifier.weight(1f), "datasets passing") },
        )
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Sparkline("new records per cycle", m.series("ingestion.records_new"), Modifier.weight(1f), { Fmt.count(it) })
            Sparkline("bytes ingested per cycle", m.series("ingestion.bytes"), Modifier.weight(1f), { Fmt.bytes(it) })
            Sparkline("duplicates removed", m.series("ingestion.duplicates_removed"), Modifier.weight(1f), { Fmt.count(it) }, higherIsBetter = null)
        }
        Panel("datasets", note = "every version is archived losslessly with its origin record") {
            Table(
                listOf(Col("dataset", 1.6f), Col("domain", 1.1f), Col("modality", 1f), Col("ver", 0.5f, true), Col("records", 0.9f, true),
                    Col("bytes", 0.9f, true), Col("validation", 1f), Col("status", 1.1f), Col("source", 2.2f)),
                datasets.map { d ->
                    listOf(d["name"].str ?: "", d["domain"].str ?: Fmt.NONE, d["modality"].str ?: Fmt.NONE, d["version"].str ?: "",
                        Fmt.count(d["records"].lng), Fmt.bytes(d["bytes"].lng), "§" + (d["validation"].str ?: "unknown"),
                        "§" + (d["status"].str ?: ""), d["uri"].str?.substringAfterLast("/inbox/") ?: Fmt.NONE)
                },
            )
        }
    }
}

// --------------------------------------------------------------------------------------------- 3 COMPRESSION ENGINE

@Composable
fun CompressionSection(snap: Snapshot) {
    val hd = h(snap)
    val methods = snap["compression"]["by_method"].items
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        TileRow(
            { Tile("dataset size", Fmt.bytes(hd["total_dataset_bytes"].lng), Modifier.weight(1f)) },
            { Tile("compressed size", Fmt.bytes(hd["compressed_bytes"].lng), Modifier.weight(1f), "lossless, byte-exact") },
            { Tile("compression ratio", Fmt.ratio(hd["compression_ratio"].dbl), Modifier.weight(1f), "lossless archive", Palette.blueLight) },
            { Tile("representation ratio", Fmt.ratio(hd["representation_ratio"].dbl), Modifier.weight(1f), "selected representations") },
            { Tile("unique concepts", Fmt.count(hd["unique_concepts"].lng), Modifier.weight(1f), "semantic compression") },
        )
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Panel("ratio by method", Modifier.weight(1f), note = "lossless in blue, lossy in amber") {
                Bars(methods.mapNotNull { mm -> mm["ratio"].dbl?.let { (mm["method"].str ?: "?") to it } }.sortedByDescending { it.second },
                    { Fmt.ratio(it) }, color = { name ->
                        val row = methods.firstOrNull { it["method"].str == name }
                        if ((row["reconstruction_error"].dbl ?: 1.0) == 0.0) Palette.blue else Palette.amberDim
                    })
            }
            Sparkline("lossless ratio per cycle", snap["metrics"].series("compression.ratio_lossless"), Modifier.width(300.dp), { Fmt.ratio(it) })
        }
        Panel("compression methods", note = "smaller is not assumed better: each method is shown with the fidelity it keeps") {
            Table(
                listOf(Col("method", 1.6f), Col("versions", 0.7f, true), Col("original", 0.9f, true), Col("compressed", 0.9f, true),
                    Col("ratio", 0.7f, true), Col("recon. error", 0.9f, true), Col("semantic ret.", 0.9f, true),
                    Col("retrieval", 0.8f, true), Col("downstream", 0.8f, true)),
                methods.map { mm ->
                    listOf(mm["method"].str ?: "", Fmt.count(mm["versions"].lng), Fmt.bytes(mm["original_bytes"].lng), Fmt.bytes(mm["compressed_bytes"].lng),
                        Fmt.ratio(mm["ratio"].dbl), Fmt.num(mm["reconstruction_error"].dbl), Fmt.num(mm["semantic_retention"].dbl),
                        Fmt.num(mm["retrieval_accuracy"].dbl), Fmt.num(mm["downstream_score"].dbl))
                },
            )
        }
    }
}

// --------------------------------------------------------------------------------------------- 4 KNOWLEDGE SYNTHESIS

@Composable
fun SynthesisSection(snap: Snapshot) {
    val k = snap["knowledge"]
    val st = k["stats"]
    val hyps = k["hypotheses"].items
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        TileRow(
            { Tile("entities", Fmt.count(st["nodes"].lng), Modifier.weight(1f)) },
            { Tile("relationships", Fmt.count(st["edges"].lng), Modifier.weight(1f)) },
            { Tile("claims", Fmt.count(st["claims"].lng), Modifier.weight(1f), "${Fmt.count(st["evidence"].lng)} evidence links") },
            { Tile("contested", Fmt.count(st["contested"].lng), Modifier.weight(1f), "contradictions kept, not overwritten",
                if ((st["contested"].lng ?: 0) > 0) Palette.alert else Palette.white) },
            { Tile("open hypotheses", Fmt.count(hyps.count { it["status"].str == "open" }), Modifier.weight(1f), "never used as training facts", Palette.amber) },
        )
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Panel("relationships by epistemic status", Modifier.weight(1f)) {
                Bars(st["edge_status"].fields.mapNotNull { (s, v) -> v.dbl?.let { s to it } }.sortedByDescending { it.second },
                    { Fmt.count(it) }, color = { edgeColor(it) })
                Note("established facts (source asserted, corroborated, verified) are trainable; statistical associations and hypotheses are not")
            }
            Panel("claims by status", Modifier.weight(1f)) {
                Bars(st["claim_status"].fields.mapNotNull { (s, v) -> v.dbl?.let { s to it } }.sortedByDescending { it.second },
                    { Fmt.count(it) }, color = { Palette.status(it) })
            }
            Panel("concepts", Modifier.weight(1f)) {
                Bars(st["concepts"].fields.mapNotNull { (s, v) -> v.dbl?.let { s to it } }.sortedByDescending { it.second }, { Fmt.count(it) }, labelWidth = 120.dp)
            }
        }
        Panel("hypotheses", note = "generated from statistics and gaps; resolved only by new evidence") {
            Table(
                listOf(Col("kind", 0.8f), Col("status", 0.9f), Col("statement", 6f)),
                hyps.map { listOf(it["kind"].str ?: "", "§" + (it["status"].str ?: ""), it["statement"].str ?: "") },
                maxRows = 40,
            )
        }
    }
}

// --------------------------------------------------------------------------------------------- 5 NEURAL RELEARNING

@Composable
fun RelearningSection(snap: Snapshot) {
    val hd = h(snap)
    val l = snap["learning"]
    val mx = l["matrix"]
    val metrics = mx["metrics"]
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        TileRow(
            { Tile("model parameters", Fmt.count(hd["model_parameters"].lng), Modifier.weight(1f)) },
            { Tile("parameters updated", Fmt.count(hd["model_parameters_updated"].lng), Modifier.weight(1f), "latest candidate") },
            { Tile("training throughput", Fmt.rate(hd["training_tokens_per_second"].dbl, "tok/s"), Modifier.weight(1f),
                Fmt.rate(hd["training_steps_per_second"].dbl, "steps/s")) },
            { Tile("training examples", Fmt.count(hd["training_examples"].lng), Modifier.weight(1f), "train split only") },
            { Tile("tasks learned", Fmt.count(l["trained"].items.size), Modifier.weight(1f), "of ${l["tasks"].items.size}") },
        )
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Tile("average accuracy", Fmt.num(metrics["average_accuracy"].dbl), Modifier.weight(1f))
            Tile("backward transfer", Fmt.signed(metrics["backward_transfer"].dbl), Modifier.weight(1f), "< 0 means forgetting")
            Tile("forward transfer", Fmt.signed(metrics["forward_transfer"].dbl), Modifier.weight(1f), "before learning a task")
            Tile("forgetting", Fmt.num(metrics["forgetting"].dbl), Modifier.weight(1f), "mean drop from best",
                if ((metrics["forgetting"].dbl ?: 0.0) > 0.03) Palette.amber else Palette.white)
        }
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Panel("accuracy matrix R[i, j]", Modifier.weight(1.3f), note = "row: after learning task i · column: score on task j") {
                Heatmap(mx)
            }
            Panel("forgetting by task", Modifier.weight(1f)) {
                Bars(metrics["forgetting_by_task"].fields.mapNotNull { (t, v) -> v.dbl?.let { taskName(snap, t) to it } }.sortedByDescending { it.second },
                    { Fmt.num(it, 3) }, color = { Palette.amberDim }, labelWidth = 150.dp)
            }
        }
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Panel("strategies & promotion", Modifier.weight(1f)) {
                KeyValue("strategies", l["strategies"].items.mapNotNull { it.str }.joinToString(" + "))
                val p = l["promotion"]
                KeyValue("promotion mode", p["mode"].str?.uppercase() ?: Fmt.NONE)
                KeyValue("max task regression", Fmt.num(p["max_task_regression"].dbl))
                KeyValue("min objective gain", Fmt.num(p["min_objective_gain"].dbl))
                KeyValue("validation alpha", Fmt.num(p["validation_alpha"].dbl))
            }
            Panel("model lineage", Modifier.weight(2f)) {
                Table(
                    listOf(Col("version", 1.3f), Col("kind", 0.9f), Col("status", 1.1f), Col("parent", 1.3f), Col("J", 0.7f, true), Col("gates", 2.4f)),
                    snap["models"].items.map { mv ->
                        val gates = mv["decision"]["gates"].fields.joinToString(" ") { (g, ok) -> (if (ok.bool == true) "✓" else "✗") + g.replace("_", " ") }
                        listOf(Fmt.shortId(mv["id"].str), mv["kind"].str ?: Fmt.NONE, "§" + (mv["status"].str ?: ""), Fmt.shortId(mv["parent"].str),
                            Fmt.num(mv["objective"].dbl), gates.ifEmpty { Fmt.NONE })
                    },
                )
            }
        }
    }
}

fun taskName(snap: Snapshot, id: String): String {
    val t = snap["learning"]["tasks"].items.firstOrNull { it["id"].str == id }
    val cycle = snap["cycles"].items.firstOrNull { it["id"].str == t["cycle"].str }["number"].str
    return if (t == null) id else "${t["domain"].str} · ${t["kind"].str} · c${cycle ?: "?"}"
}

@Composable
fun Heatmap(matrix: JsonElement?) {
    val rows = matrix["rows"].items
    val n = matrix["tasks"].items.size
    if (rows.isEmpty() || n == 0) {
        Note("no rows yet: the matrix fills as tasks are learned")
        return
    }
    Column(verticalArrangement = Arrangement.spacedBy(1.dp)) {
        rows.forEach { r ->
            Row(horizontalArrangement = Arrangement.spacedBy(1.dp)) {
                for (j in 0 until n) {
                    val v = r[j].dbl
                    val c = if (v == null) Palette.navyDeep else lerpColor(Palette.graphite, Palette.blueLight, v.coerceIn(0.0, 1.0).toFloat())
                    Box(Modifier.weight(1f).height(14.dp).background(c))
                }
            }
        }
        Note("${rows.size} rows × $n tasks · darker = lower score · blank = not yet seen")
    }
}

fun lerpColor(a: Color, b: Color, t: Float): Color =
    Color(a.red + (b.red - a.red) * t, a.green + (b.green - a.green) * t, a.blue + (b.blue - a.blue) * t, 1f)

// --------------------------------------------------------------------------------------------- 6 SYNTHETIC DATA

@Composable
fun SyntheticSection(snap: Snapshot) {
    val batches = snap["synthetic"].items
    val m = snap["metrics"]
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        TileRow(
            { Tile("approved (total)", Fmt.count(batches.sumOf { it["approved"].lng ?: 0 }), Modifier.weight(1f), "labelled synthetic") },
            { Tile("generated (total)", Fmt.count(batches.sumOf { it["generated"].lng ?: 0 }), Modifier.weight(1f)) },
            { Tile("rejected batches", Fmt.count(batches.count { it["qc"]["batch_rejected"].str != null || (it["approved"].lng ?: 0) == 0L }),
                Modifier.weight(1f), "failed quality control", Palette.amber) },
            { Tile("used in training", Fmt.count(batches.sumOf { it["used_in_training"].lng ?: 0 }), Modifier.weight(1f), "capped share of each batch") },
            { Tile("generators", Fmt.count(batches.map { it["generator"].str }.toSet().size), Modifier.weight(1f)) },
        )
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Sparkline("approved per cycle", m.series("synthetic.approved"), Modifier.weight(1f), { Fmt.count(it) })
            Sparkline("generated per cycle", m.series("synthetic.generated"), Modifier.weight(1f), { Fmt.count(it) }, higherIsBetter = null)
            Sparkline("rejected batches per cycle", m.series("synthetic.rejected_batches"), Modifier.weight(1f), { Fmt.count(it) }, higherIsBetter = false)
        }
        Panel("batches", note = "synthetic data is stored apart from real data and never becomes a factual training source") {
            Table(
                listOf(Col("generator", 1.1f), Col("generated", 0.8f, true), Col("approved", 0.8f, true), Col("unique", 0.7f, true),
                    Col("fabricated", 0.8f, true), Col("contradict.", 0.8f, true), Col("drifted", 1.6f), Col("reasons", 2f), Col("verdict", 0.9f)),
                batches.map { b ->
                    val q = b["qc"]
                    val mm = q["metrics"]
                    val reasons = q["reasons"].fields.joinToString(", ") { (r, c) -> "$r ${c.str}" }.ifEmpty { q["batch_rejected"].str ?: Fmt.NONE }
                    val verdict = if (q["batch_rejected"].str != null || (b["approved"].lng ?: 0) == 0L) "§rejected" else "§approved"
                    listOf(b["generator"].str ?: "", Fmt.count(b["generated"].lng), Fmt.count(b["approved"].lng), Fmt.pct(mm["unique_fraction"].dbl, 0),
                        Fmt.count(mm["fabricated_rows"].lng), Fmt.count(mm["contradictions"].lng),
                        mm["drift"]["drifted"].items.mapNotNull { it.str }.joinToString(", ").ifEmpty { Fmt.NONE }, reasons, verdict)
                },
                maxRows = 60,
            )
        }
    }
}

// --------------------------------------------------------------------------------------------- 7 MEMORY CONSOLIDATION

@Composable
fun MemorySection(snap: Snapshot, actions: Actions) {
    val hd = h(snap)
    val mem = snap["memory"]
    val res = snap["resources"]
    var query by remember { mutableStateOf("") }
    var hits by remember { mutableStateOf<JsonElement?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        TileRow(
            { Tile("semantic index", Fmt.count(mem["semantic"]["count"].lng), Modifier.weight(1f), "${mem["semantic"]["backend"].str ?: ""} · dim ${mem["semantic"]["dim"].str ?: "?"}") },
            { Tile("memory (RSS)", Fmt.bytes(hd["process_rss_bytes"].lng), Modifier.weight(1f), "engine process") },
            { Tile("system memory", Fmt.pct(hd["system_memory_fraction"].dbl), Modifier.weight(1f), Fmt.bytes(res["memory_total_bytes"].lng) + " total") },
            { Tile("GPU", gpuText(hd), Modifier.weight(1f), gpuCaption(hd)) },
            { Tile("retrieval recall@5", Fmt.num(hd["retrieval_recall"].dbl), Modifier.weight(1f), "facts by subject + relation") },
        )
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Panel("memory tiers", Modifier.weight(1f), note = "items consolidated in the latest cycle") {
                Bars(mem["tiers"].fields.mapNotNull { (t, v) -> v.dbl?.let { t to it } }, { Fmt.count(it) }, labelWidth = 110.dp)
                Note("raw: lossless archive · compressed: selected representations · semantic: vectors and concepts · procedural: learned procedures · neural: checkpoints")
            }
            Panel("semantic index by kind", Modifier.weight(1f)) {
                Bars(mem["semantic"]["by_kind"].fields.mapNotNull { (t, v) -> v.dbl?.let { kindName(t) to it } }, { Fmt.count(it) }, labelWidth = 110.dp)
            }
            Sparkline("raw archive stored bytes", snap["metrics"].series("memory.raw_stored_bytes"), Modifier.weight(1f), { Fmt.bytes(it) }, higherIsBetter = null)
        }
        Panel("procedural memory", note = "what has worked before, reused by later cycles") {
            Table(
                listOf(Col("kind", 1f), Col("context", 1f), Col("parameters", 2.4f), Col("uses", 0.6f, true), Col("mean gain", 0.8f, true)),
                mem["procedural"].items.map { p ->
                    listOf(p["kind"].str ?: "", p["context"].str ?: "", p["params"].toString().take(80), Fmt.count(p["uses"].lng), Fmt.num(p["mean_gain"].dbl, 3))
                },
            )
        }
        Panel("traceable retrieval", note = "every hit carries its source datasets and epistemic status") {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                BasicTextField(query, { query = it }, textStyle = Type.body, cursorBrush = SolidColor(Palette.amber), singleLine = true,
                    modifier = Modifier.weight(1f).border(1.dp, Palette.graphiteLine).padding(8.dp))
                Button("search", enabled = query.isNotBlank()) { actions.search(query) { r, e -> hits = r; error = e } }
            }
            error?.let { Text(it, style = Type.small.copy(color = Palette.alert)) }
            hits?.let { r ->
                Table(
                    listOf(Col("score", 0.6f, true), Col("kind", 0.6f), Col("status", 1.1f), Col("text", 4f), Col("sources", 1.6f)),
                    r["hits"].items.map { hit ->
                        val p = hit["payload"]
                        listOf(Fmt.num(hit["score"].dbl, 3), p["kind"].str ?: "", p["status"].str?.let { "§$it" } ?: Fmt.NONE,
                            p["text"].str ?: hit["id"].str ?: "", p["datasets"].items.mapNotNull { it.str }.joinToString(", ") { Fmt.shortId(it) }.ifEmpty { p["dataset_id"].str ?: Fmt.NONE })
                    },
                )
            }
        }
    }
}

fun kindName(k: String) = when (k) { "rec" -> "records"; "con" -> "concepts"; "fact" -> "facts"; else -> k }

fun gpuText(hd: JsonElement?): String {
    val gpus = hd["gpu"].items
    if (hd == null) return Fmt.NONE
    if (gpus.isEmpty()) return "none"
    val g = gpus[0]
    return g["utilisation_percent"].dbl?.let { Fmt.num(it, 0) + " %" } ?: Fmt.pct(g["memory_fraction"].dbl, 0)
}

fun gpuCaption(hd: JsonElement?): String {
    val gpus = hd["gpu"].items
    if (hd == null) return "not reported"
    if (gpus.isEmpty()) return "no CUDA device detected (CPU)"
    val g = gpus[0]
    return if (g["utilisation_percent"].dbl != null) "utilisation · ${g["name"].str}" else "memory used · ${g["name"].str}"
}

// --------------------------------------------------------------------------------------------- 8 KNOWLEDGE GRAPH

@Composable
fun GraphSection(snap: Snapshot, actions: Actions) {
    val g = snap["graph"]
    var selected by remember { mutableStateOf<String?>(null) }
    var detail by remember { mutableStateOf<JsonElement?>(null) }
    var filter by remember { mutableStateOf(setOf<String>()) }
    val statuses = listOf("source_asserted", "corroborated", "verified", "statistical_association", "hypothesis", "contested")
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        TileRow(
            { Tile("nodes", Fmt.count(g["total_nodes"].lng), Modifier.weight(1f), "showing ${g["nodes"].items.size} by degree") },
            { Tile("edges", Fmt.count(g["total_edges"].lng), Modifier.weight(1f), "showing ${g["edges"].items.size}") },
            { Tile("claims", Fmt.count(h(snap)["kg_claims"].lng), Modifier.weight(1f)) },
            { Tile("contested", Fmt.count(h(snap)["kg_contested"].lng), Modifier.weight(1f), null, Palette.alert) },
        )
        Row(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
            Text("EDGES:", style = Type.label)
            statuses.forEach { s ->
                val on = filter.isEmpty() || s in filter
                Text(s.replace('_', ' '), style = Type.small.copy(color = if (on) edgeColor(s) else Palette.faint),
                    modifier = Modifier.border(1.dp, if (on) edgeColor(s) else Palette.graphiteLine)
                        .clickable { filter = if (s in filter) filter - s else filter + s }.padding(horizontal = 6.dp, vertical = 2.dp))
            }
            if (filter.isNotEmpty()) Button("all") { filter = emptySet() }
        }
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Box(Modifier.weight(2.2f).height(560.dp).background(Palette.navyDeep).border(1.dp, Palette.graphiteLine)) {
                GraphCanvas(g, filter, selected, { id ->
                    selected = id
                    detail = null
                    if (id != null) actions.node(id) { r, _ -> detail = r }
                }, Modifier.fillMaxSize())
            }
            Panel("node", Modifier.weight(1f).height(560.dp)) {
                val d = detail ?: snap["node_detail"].takeIf { selected == null }
                if (d == null) Note("click a node to inspect it") else NodeDetail(d)
            }
        }
    }
}

@Composable
fun NodeDetail(d: JsonElement) {
    Text(d["label"].str ?: "", style = Type.value)
    KeyValue("concept", d["concept"].str ?: Fmt.NONE)
    KeyValue("status", d["status"].str?.uppercase() ?: Fmt.NONE, Palette.status(d["status"].str))
    KeyValue("confidence", Fmt.num(d["confidence"].dbl))
    KeyValue("datasets", d["datasets"].items.size.toString())
    KeyValue("sources", d["sources"].items.size.toString())
    val rels = d["relationships"].items
    if (rels.isNotEmpty()) {
        Text("RELATIONSHIPS (${rels.size})", style = Type.heading)
        rels.take(12).forEach { e ->
            val arrow = if (e["direction"].str == "in") "←" else "→"
            Text("$arrow ${e["type"].str} ${e["other"].str}  [${e["status"].str?.replace('_', ' ')}${e["support"].lng?.let { " ×$it" } ?: ""}]",
                style = Type.small.copy(color = edgeColor(e["status"].str ?: "")), maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
    }
    val claims = d["claims"].items
    if (claims.isNotEmpty()) {
        Text("CLAIMS (${claims.size})", style = Type.heading)
        claims.take(10).forEach { c ->
            val canon = c["canonical_value"].dbl?.let { v -> " (= ${Fmt.num(v, 4)} ${c["canonical_unit"].str ?: ""})".takeIf { c["canonical_unit"].str != null } } ?: ""
            Text("${c["attribute"].str} = ${c["value"].str}$canon  [${c["status"].str?.replace('_', ' ')} ×${c["support"].lng ?: 0}]",
                style = Type.small.copy(color = Palette.status(c["status"].str)), maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
    }
    val history = d["history"].items
    if (history.isNotEmpty()) {
        Text("VERSION HISTORY (${history.size})", style = Type.heading)
        history.takeLast(4).forEach { v ->
            Text("v${v["version"].str} ${v["change"].str} · ${v["at"].str?.take(16)?.replace('T', ' ')}", style = Type.small, maxLines = 1)
        }
    }
    Text("PROVENANCE", style = Type.heading)
    d["sources"].items.take(6).forEach { s ->
        Text("${s["uri"].str?.substringAfterLast('/') ?: ""} · record ${Fmt.shortId(s["record_id"].str)}", style = Type.small, maxLines = 1)
    }
}

// --------------------------------------------------------------------------------------------- 9 PERFORMANCE ANALYTICS

@Composable
fun AnalyticsSection(snap: Snapshot) {
    val m = snap["metrics"]
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Panel("objective  J = αI + βG + γR + δE − λF − μC", note = "computed by the engine each cycle") {
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                Sparkline("J production model", m.series("objective.J"), Modifier.weight(1f))
                Sparkline("J candidate", m.series("objective.J_candidate"), Modifier.weight(1f))
                Sparkline("I  retention", m.series("objective.I"), Modifier.weight(1f))
                Sparkline("G  generalisation", m.series("objective.G"), Modifier.weight(1f))
            }
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                Sparkline("R  retrieval", m.series("objective.R"), Modifier.weight(1f))
                Sparkline("E  benchmarks", m.series("objective.E"), Modifier.weight(1f))
                Sparkline("F  forgetting", m.series("objective.F"), Modifier.weight(1f), higherIsBetter = false)
                Sparkline("C  compute cost", m.series("objective.C"), Modifier.weight(1f), higherIsBetter = false)
            }
        }
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Sparkline("average accuracy", m.series("learning.average_accuracy"), Modifier.weight(1f))
            Sparkline("backward transfer", m.series("learning.backward_transfer"), Modifier.weight(1f))
            Sparkline("forward transfer", m.series("learning.forward_transfer"), Modifier.weight(1f))
            Sparkline("forgetting", m.series("learning.forgetting"), Modifier.weight(1f), higherIsBetter = false)
        }
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            val tokens = m.series("training.tokens").toMap()
            val tps = m.series("training.seconds").mapNotNull { (c, s) -> tokens[c]?.takeIf { s > 0 }?.let { c to it / s } }
            Sparkline("training throughput tok/s", tps, Modifier.weight(1f), { Fmt.rate(it, "") })
            Sparkline("final training loss", m.series("training.loss_last"), Modifier.weight(1f), higherIsBetter = false)
            Sparkline("skipped (well represented)", m.series("training.skipped_fraction"), Modifier.weight(1f), { Fmt.pct(it) }, higherIsBetter = null)
            Sparkline("relearning gain", m.series("relearning.mean_gain"), Modifier.weight(1f))
        }
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Panel("stage wall time, latest cycle", Modifier.weight(1f)) {
                Bars(STAGES.mapNotNull { s -> m.series("stage.$s.seconds").lastOrNull()?.let { Fmt.stageTitle(s) to it.second } }, { Fmt.duration(it) })
            }
            Sparkline("process memory (MB)", m.series("resources.process_rss_mb"), Modifier.weight(1f), { Fmt.num(it, 0) }, higherIsBetter = null)
            Sparkline("knowledge graph nodes", m.series("kg.nodes"), Modifier.weight(1f), { Fmt.count(it) })
        }
        val curve = snap["learning"]["learning_curve"]
        if (curve != null && curve.fields.isNotEmpty()) {
            Panel("learning curve fit (statistics engine)") {
                curve.fields.take(8).forEach { (k, v) -> KeyValue(k, v.dbl?.let { Fmt.num(it) } ?: v.str ?: v.toString().take(100)) }
            }
        }
    }
}

// --------------------------------------------------------------------------------------------- 10 24-HOUR REPORT

@Composable
fun ReportSection(snap: Snapshot, actions: Actions) {
    val reports = snap["reports"].items
    var chosen by remember { mutableStateOf<Long?>(null) }
    var text by remember { mutableStateOf<String?>(null) }
    Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        Panel("reports", Modifier.width(300.dp)) {
            reports.forEach { r ->
                val n = r["cycle"].lng ?: return@forEach
                val s = r["summary"]
                val active = (chosen ?: snap["report_cycle"].lng) == n
                Column(
                    Modifier.fillMaxWidth().background(if (active) Palette.graphite else Color.Transparent)
                        .clickable { chosen = n; text = null; actions.report(n) { t, _ -> text = t } }.padding(6.dp),
                ) {
                    Text("CYCLE $n", style = Type.heading.copy(color = if (active) Palette.amber else Palette.blueLight))
                    Text("${s["decision"].str ?: Fmt.NONE} · J ${Fmt.num(s["J"].dbl, 3)}", style = Type.small)
                    Text("+${Fmt.count(s["records_added"].lng)} records · ${Fmt.count(s["relationships"].lng)} relationships", style = Type.small)
                    Text("${Fmt.count(s["synthetic_approved"].lng)} synthetic · ${Fmt.count(s["degraded"].lng)} degraded", style = Type.small)
                }
            }
            if (reports.isEmpty()) Note("the first report is written at the end of the first cycle")
        }
        Panel("daily intelligence report", Modifier.weight(1f)) {
            val body = text ?: snap["report_markdown"].str.takeIf { chosen == null }
            if (body == null) Note("loading…") else MarkdownText(body)
        }
    }
}

/** Minimal Markdown rendering for the report: headings, tables and lists in the terminal style. */
@Composable
fun MarkdownText(md: String) {
    Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
        md.lines().forEach { line ->
            when {
                line.startsWith("# ") -> Text(line.drop(2).uppercase(), style = Type.section.copy(color = Palette.amber), modifier = Modifier.padding(top = 6.dp))
                line.startsWith("## ") -> Text(line.drop(3).uppercase(), style = Type.heading, modifier = Modifier.padding(top = 8.dp))
                line.startsWith("### ") -> Text(line.drop(4), style = Type.body.copy(fontWeight = FontWeight.Bold))
                line.startsWith("|---") || line.startsWith("| ---") -> Box(Modifier.fillMaxWidth().height(1.dp).background(Palette.graphiteLine))
                line.startsWith("|") -> Row(Modifier.fillMaxWidth()) {
                    line.trim('|').split("|").forEach { cell ->
                        Text(cell.trim().replace("**", ""), style = Type.small.copy(color = Palette.white), modifier = Modifier.weight(1f),
                            maxLines = 1, overflow = TextOverflow.Ellipsis)
                    }
                }
                line.startsWith("- ") || line.startsWith("* ") -> Row {
                    Text("▸ ", style = Type.body.copy(color = Palette.blue))
                    Text(line.drop(2).replace("**", "").replace("`", ""), style = Type.body)
                }
                line.isBlank() -> Box(Modifier.size(4.dp))
                else -> Text(line.replace("**", "").replace("`", ""), style = Type.body.copy(color = Palette.dim))
            }
        }
    }
}
