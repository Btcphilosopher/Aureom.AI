package dashboard

import androidx.compose.ui.ImageComposeScene
import androidx.compose.ui.unit.Density
import org.jetbrains.skia.EncodedImageFormat
import java.nio.file.Path
import kotlin.io.path.createDirectories
import kotlin.io.path.readText
import kotlin.io.path.writeBytes

/** The view the contract examples describe; used by the tests and by the `snapshot` task. */
fun exampleView(contract: Path): View {
    fun example(name: String) = contract.resolve("$name.json").readText()
    val series: Series = json.decodeFromString(example("series"))
    val events: List<Event> = json.decodeFromString(example("events"))
    val data = Data(
        series,
        json.decodeFromString(example("summary")),
        events,
#% if fft
        json.decodeFromString(example("spectrum")),
#% endif
#% if reporting
        "# Network frequency report\n\n" + events.joinToString("\n") { "| ${time(it.startNs)} | ${it.title} | ${it.description} |" },
#% endif
    )
    return View("http://127.0.0.1:8100", json.decodeFromString(example("status")), data)
}

/** Draws one screen without a display, as PNG. */
#% if realtime
fun snapshot(view: View, tab: Tab, dark: Boolean = false, scale: Float = 1f, live: LiveState = LiveState()): ByteArray {
#% else
fun snapshot(view: View, tab: Tab, dark: Boolean = false, scale: Float = 1f): ByteArray {
#% endif
    val scene = ImageComposeScene((1280 * scale).toInt(), (860 * scale).toInt(), Density(scale)) {
#% if realtime
        DashboardTheme(dark) { Root(view, Actions(), live, tab) }
#% else
        DashboardTheme(dark) { Root(view, Actions(), tab) }
#% endif
    }
    try {
        return scene.render().encodeToData(EncodedImageFormat.PNG)!!.bytes
    } finally {
        scene.close()
    }
}

fun main(args: Array<String>) {
    val contract = Path.of(args[0])
    val target = Path.of(args[1]).createDirectories()
    val view = exampleView(contract)
#% if realtime
    val live = LiveState().after(json.decodeFromString(contract.resolve("live_update.json").readText()))
#% endif
    for (tab in Tab.entries) {
        for (dark in listOf(false, true)) {
            val file = target.resolve("${tab.name.lowercase()}-${if (dark) "dark" else "light"}.png")
#% if realtime
            file.writeBytes(snapshot(view, tab, dark, 2f, live))
#% else
            file.writeBytes(snapshot(view, tab, dark, 2f))
#% endif
            println(file)
        }
    }
}
