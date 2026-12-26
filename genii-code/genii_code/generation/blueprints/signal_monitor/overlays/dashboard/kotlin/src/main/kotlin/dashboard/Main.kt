package dashboard

import androidx.compose.runtime.LaunchedEffect
#% if realtime
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
#% endif
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.unit.DpSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Window
import androidx.compose.ui.window.WindowState
import androidx.compose.ui.window.application
#% if reporting
import kotlinx.coroutines.launch
#% endif
import java.awt.FileDialog
import java.awt.Frame
import java.nio.file.Path
#% if reporting
import kotlin.io.path.writeText
#% endif

private const val DEFAULT_ADDRESS = "http://127.0.0.1:8100"

/** Starts the dashboard. The address of the engine is the first argument, or GRIDFREQ_URL. */
fun main(args: Array<String>) {
    val address = args.firstOrNull() ?: System.getenv("GRIDFREQ_URL") ?: DEFAULT_ADDRESS
    application {
        val scope = rememberCoroutineScope()
        val client = remember { Client(address) }
        val dashboard = remember { Dashboard(client, scope) }
        LaunchedEffect(Unit) { dashboard.refresh() }
#% if realtime
        val live by remember { client.live() }.collectAsState(LiveState())
#% endif
        Window(::exitApplication, WindowState(size = DpSize(1280.dp, 860.dp)), title = "@{title}") {
            val actions = Actions(
                show = { dashboard.show(it) },
                refresh = { dashboard.refresh() },
                import = { choose(window, "Import readings", FileDialog.LOAD, "*.csv")?.let(dashboard::import) },
#% if reporting
                saveReport = {
                    choose(window, "Save report", FileDialog.SAVE, "report.html")?.let { file ->
                        scope.launch { file.writeText(client.report(dashboard.view.period, "html")) }
                    }
                },
#% endif
            )
#% if realtime
            DashboardTheme { Root(dashboard.view, actions, live) }
#% else
            DashboardTheme { Root(dashboard.view, actions) }
#% endif
        }
    }
}

private fun choose(owner: Frame, title: String, mode: Int, name: String): Path? {
    val dialog = FileDialog(owner, title, mode).apply { file = name }
    dialog.isVisible = true
    return dialog.file?.let { Path.of(dialog.directory, it) }
}
