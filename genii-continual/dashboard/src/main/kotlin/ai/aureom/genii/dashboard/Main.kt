package ai.aureom.genii.dashboard

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.ExperimentalComposeUiApi
import androidx.compose.ui.ImageComposeScene
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.DpSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Window
import androidx.compose.ui.window.application
import androidx.compose.ui.window.rememberWindowState
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonElement
import org.jetbrains.skia.EncodedImageFormat
import java.io.File
import java.time.Instant

data class Options(
    val url: String,
    val token: String?,
    val intervalSeconds: Long,
    val snapshot: String?,
    val section: Int,
    val width: Int,
    val height: Int,
)

fun parseArgs(args: Array<String>): Options {
    var url = System.getenv("GENII_CONTINUAL_API") ?: "http://127.0.0.1:8470"
    var token = System.getenv("GENII_CONTINUAL_TOKEN") ?: System.getenv("GENII_CONTINUAL_VIEW_TOKEN")
    var interval = 5L
    var snapshot: String? = null
    var section = 0
    var width = 1600
    var height = 1000
    var i = 0
    while (i < args.size) {
        when (args[i]) {
            "--url" -> url = args[++i]
            "--token" -> token = args[++i]
            "--interval" -> interval = args[++i].toLong().coerceAtLeast(1)
            "--snapshot" -> snapshot = args[++i]
            "--section" -> section = args[++i].let { if (it == "all") -1 else it.toInt().coerceIn(0, SECTIONS.size - 1) }
            "--size" -> args[++i].split("x").let { width = it[0].toInt(); height = it[1].toInt() }
            "-h", "--help" -> {
                println(
                    """
                    GENII-CONTINUAL dashboard
                      --url URL          API base (default ${'$'}GENII_CONTINUAL_API or http://127.0.0.1:8470)
                      --token TOKEN      bearer token (default ${'$'}GENII_CONTINUAL_TOKEN / ${'$'}GENII_CONTINUAL_VIEW_TOKEN)
                      --interval SEC     polling interval (default 5)
                      --snapshot FILE    render one section to a PNG from live data and exit (headless)
                      --section N        section for --snapshot (0-9, or "all") or to open first
                      --size WxH         window / snapshot size (default 1600x1000)
                    """.trimIndent(),
                )
                kotlin.system.exitProcess(0)
            }
        }
        i++
    }
    return Options(url, token, interval, snapshot, section, width, height)
}

/** Live actions: run against the API on the IO dispatcher and report back on the UI thread. */
class LiveActions(private val fetcher: Fetcher, private val scope: CoroutineScope, private val refresh: () -> Unit) : Actions {
    override var message by mutableStateOf<String?>(null)
        private set

    private fun run(label: String, block: () -> Unit) {
        scope.launch {
            val err = withContext(Dispatchers.IO) { runCatching(block).exceptionOrNull() }
            message = if (err == null) "$label: done" else "$label failed: ${err.message}"
            refresh()
        }
    }

    override fun pause() = run("pause") { fetcher.pause("dashboard") }
    override fun resume() = run("resume") { fetcher.resume() }
    override fun approve(id: String) = run("approve ${Fmt.shortId(id)}") { fetcher.approve(id, "approved from the dashboard") }
    override fun reject(id: String) = run("reject ${Fmt.shortId(id)}") { fetcher.reject(id, "rejected from the dashboard") }

    private fun <T> load(block: () -> T, onResult: (T?, String?) -> Unit) {
        scope.launch {
            val r = withContext(Dispatchers.IO) { runCatching(block) }
            onResult(r.getOrNull(), r.exceptionOrNull()?.message)
        }
    }

    override fun search(query: String, onResult: (JsonElement?, String?) -> Unit) = load({ fetcher.search(query) }, onResult)
    override fun node(id: String, onResult: (JsonElement?, String?) -> Unit) = load({ fetcher.nodeDetail(id) }, onResult)
    override fun report(cycle: Long, onResult: (String?, String?) -> Unit) = load({ fetcher.report(cycle) }, onResult)
}

/** Offline actions for the headless snapshot: nothing to click. */
object NoActions : Actions {
    override val message: String? = null
    override fun pause() {}
    override fun resume() {}
    override fun approve(id: String) {}
    override fun reject(id: String) {}
    override fun search(query: String, onResult: (JsonElement?, String?) -> Unit) {}
    override fun node(id: String, onResult: (JsonElement?, String?) -> Unit) {}
    override fun report(cycle: Long, onResult: (String?, String?) -> Unit) {}
}

@Composable
fun Dashboard(snap: Snapshot, section: Int, onSection: (Int) -> Unit, actions: Actions, baseUrl: String, now: Instant = Instant.now()) {
    GeniiTheme {
        Column(Modifier.fillMaxSize().background(Palette.navy)) {
            TopBar(snap, baseUrl, now)
            Headline(snap)
            Row(Modifier.fillMaxSize()) {
                Sidebar(section, onSection)
                Box(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(14.dp)) {
                    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                        Text("${section + 1}  ${SECTIONS[section]}", style = Type.section)
                        when (section) {
                            0 -> EngineSection(snap, actions)
                            1 -> IngestionSection(snap)
                            2 -> CompressionSection(snap)
                            3 -> SynthesisSection(snap)
                            4 -> RelearningSection(snap)
                            5 -> SyntheticSection(snap)
                            6 -> MemorySection(snap, actions)
                            7 -> GraphSection(snap, actions)
                            8 -> AnalyticsSection(snap)
                            else -> ReportSection(snap, actions)
                        }
                    }
                }
            }
        }
    }
}

@Composable
fun TopBar(snap: Snapshot, baseUrl: String, now: Instant) {
    Row(Modifier.fillMaxWidth().background(Palette.navyDeep).padding(horizontal = 14.dp, vertical = 8.dp)) {
        Text("AUREOM.AI", style = Type.section.copy(color = Palette.amber))
        Spacer(Modifier.width(10.dp))
        Text("GENII-CONTINUAL  ·  continual compression, synthesis & relearning", style = Type.small)
        Spacer(Modifier.weight(1f))
        val stale = snap.updatedAt?.let { java.time.Duration.between(it, now).seconds > 30 } ?: true
        val state = when {
            snap.updatedAt == null && snap.errors.isNotEmpty() -> "DISCONNECTED"
            snap.updatedAt == null -> "CONNECTING"
            !snap.connected || stale -> "STALE"
            else -> "LIVE"
        }
        Box(Modifier.size(8.dp).background(if (state == "LIVE") Palette.blueLight else Palette.amber))
        Spacer(Modifier.width(6.dp))
        Text("$state  $baseUrl  ·  updated ${Fmt.ago(snap.updatedAt, now)}", style = Type.small)
        if (snap.errors.isNotEmpty()) {
            Spacer(Modifier.width(10.dp))
            Text("${snap.errors.size} endpoint error(s): ${snap.errors.entries.first().let { "${it.key}: ${it.value.take(60)}" }}",
                style = Type.small.copy(color = Palette.alert))
        }
    }
}

/** The headline metrics, always visible. Each is exactly what the backend reports; "—" when not measured. */
@Composable
fun Headline(snap: Snapshot) {
    val hd = snap["status"]["headline"]
    val cyc = snap["status"]["cycle"]
    Column(Modifier.fillMaxWidth().padding(horizontal = 14.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        TileRow(
            { Tile("records processed", Fmt.count(hd["total_records_processed"].lng), Modifier.weight(1f)) },
            { Tile("dataset size", Fmt.bytes(hd["total_dataset_bytes"].lng), Modifier.weight(1f)) },
            { Tile("compressed size", Fmt.bytes(hd["compressed_bytes"].lng), Modifier.weight(1f)) },
            { Tile("compression ratio", Fmt.ratio(hd["compression_ratio"].dbl), Modifier.weight(1f), accent = Palette.blueLight) },
            { Tile("unique concepts", Fmt.count(hd["unique_concepts"].lng), Modifier.weight(1f)) },
            { Tile("knowledge graph", hd["kg_nodes"].lng?.let { "${Fmt.count(it)} / ${Fmt.count(hd["kg_edges"].lng)}" } ?: Fmt.NONE, Modifier.weight(1f), "nodes / edges") },
            { Tile("training examples", Fmt.count(hd["training_examples"].lng), Modifier.weight(1f), "+${Fmt.count(hd["synthetic_examples_approved"].lng)} synthetic") },
        )
        TileRow(
            { Tile("params updated", Fmt.count(hd["model_parameters_updated"].lng), Modifier.weight(1f), "of ${Fmt.count(hd["model_parameters"].lng)}") },
            { Tile("throughput", Fmt.rate(hd["training_tokens_per_second"].dbl, "tok/s"), Modifier.weight(1f)) },
            { Tile("GPU", gpuText(hd), Modifier.weight(1f), gpuCaption(hd)) },
            { Tile("memory", Fmt.bytes(hd["process_rss_bytes"].lng), Modifier.weight(1f), "system ${Fmt.pct(hd["system_memory_fraction"].dbl, 0)}") },
            { Tile("knowledge retention", Fmt.num(hd["knowledge_retention"].dbl), Modifier.weight(1f), "forgetting ${Fmt.num(hd["forgetting"].dbl, 3)}") },
            { Tile("validation", Fmt.num(hd["validation_performance"].dbl), Modifier.weight(1f), "holdout, production model") },
            { Tile("cycle progress", Fmt.pct(cyc["time_fraction"].dbl, 0), Modifier.weight(1f),
                cyc["number"].lng?.let { "cycle $it · ${Fmt.stageTitle(cyc["current_stage"].str ?: cyc["status"].str)}" }, Palette.amber) },
        )
    }
}

@Composable
fun Sidebar(section: Int, onSection: (Int) -> Unit) {
    Column(Modifier.width(220.dp).fillMaxHeight().background(Palette.navyDeep).padding(vertical = 8.dp)) {
        SECTIONS.forEachIndexed { i, name ->
            val active = i == section
            Row(
                Modifier.fillMaxWidth().background(if (active) Palette.graphite else Color.Transparent).clickable { onSection(i) }
                    .padding(horizontal = 12.dp, vertical = 9.dp),
            ) {
                Box(Modifier.width(3.dp).height(14.dp).background(if (active) Palette.amber else Color.Transparent))
                Spacer(Modifier.width(8.dp))
                Text("%02d  %s".format(i + 1, name), style = Type.label.copy(color = if (active) Palette.white else Palette.dim,
                    fontWeight = if (active) FontWeight.Bold else FontWeight.Normal))
            }
        }
    }
}

@OptIn(ExperimentalComposeUiApi::class)
fun renderSnapshot(opts: Options) {
    val fetcher = Fetcher(ApiClient(opts.url, opts.token))
    var snap = runBlocking { fetcher.fetch(Snapshot(), full = true) }
    // preselect the best-connected node so the snapshot of the graph section shows provenance
    val top = snap["graph"]["nodes"].items.maxByOrNull { it["degree"].lng ?: 0 }?.get("id").str
    if (top != null) runCatching { fetcher.nodeDetail(top) }.onSuccess { snap = snap.copy(data = snap.data + ("node_detail" to it)) }
    if (snap.updatedAt == null) {
        System.err.println("no data from ${opts.url}: ${snap.errors}")
        kotlin.system.exitProcess(2)
    }
    val sections = if (opts.section < 0) SECTIONS.indices.toList() else listOf(opts.section)
    for (section in sections) {
        val out = if (opts.section < 0) opts.snapshot!!.removeSuffix(".png") + "-%02d.png".format(section + 1) else opts.snapshot!!
        val scene = ImageComposeScene(opts.width, opts.height, Density(1f)) {
            Dashboard(snap, section, {}, NoActions, opts.url, snap.updatedAt ?: Instant.now())
        }
        scene.render(0)
        val image = scene.render(1_000_000_000L)
        val png = image.encodeToData(EncodedImageFormat.PNG) ?: error("PNG encoding failed")
        File(out).writeBytes(png.bytes)
        scene.close()
        println("wrote $out (${SECTIONS[section]}, ${opts.width}x${opts.height})")
    }
}

fun main(args: Array<String>) {
    val opts = parseArgs(args)
    if (opts.snapshot != null) {
        System.setProperty("java.awt.headless", "true")
        renderSnapshot(opts)
        return
    }
    val fetcher = Fetcher(ApiClient(opts.url, opts.token))
    application {
        val state = rememberWindowState(size = DpSize(opts.width.dp, opts.height.dp))
        Window(onCloseRequest = ::exitApplication, title = "GENII-CONTINUAL — AUREOM.AI", state = state) {
            var snap by remember { mutableStateOf(Snapshot()) }
            var section by remember { mutableStateOf(opts.section) }
            var now by remember { mutableStateOf(Instant.now()) }
            var refreshRequested by remember { mutableStateOf(0) }
            val scope = rememberCoroutineScope()
            val actions = remember { LiveActions(fetcher, scope) { refreshRequested++ } }
            LaunchedEffect(refreshRequested) {
                var tick = 0
                var lastStage: String? = null
                while (true) {
                    val stage = snap["status"]["cycle"]["current_stage"].str
                    val full = tick % 3 == 0 || stage != lastStage
                    lastStage = stage
                    snap = fetcher.fetch(snap, full)
                    now = Instant.now()
                    tick++
                    delay(opts.intervalSeconds * 1000)
                }
            }
            Dashboard(snap, section, { section = it }, actions, opts.url, now)
        }
    }
}
