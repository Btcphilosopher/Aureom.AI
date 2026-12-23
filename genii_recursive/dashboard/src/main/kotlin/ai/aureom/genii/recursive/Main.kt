package ai.aureom.genii.recursive

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.DpSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Window
import androidx.compose.ui.window.application
import androidx.compose.ui.window.rememberWindowState

/**
 * Settings: GENII_RECURSIVE_URL (default http://127.0.0.1:8430), GENII_RECURSIVE_TOKEN if the engine asks for one,
 * GENII_RECURSIVE_THEME light or dark instead of the system's.
 */
fun main() {
    val address = System.getenv("GENII_RECURSIVE_URL") ?: "http://127.0.0.1:8430"
    val dark = when (System.getenv("GENII_RECURSIVE_THEME")) {
        "dark" -> true
        "light" -> false
        else -> null
    }
    application {
        Window(::exitApplication, rememberWindowState(size = DpSize(1520.dp, 940.dp)), title = "GENII Recursive") {
            val scope = rememberCoroutineScope()
            val store = remember { Store(Client(address, System.getenv("GENII_RECURSIVE_TOKEN")), scope) }
            DisposableEffect(store) {
                val watching = store.watch()
                onDispose { watching.cancel() }
            }
            GeniiTheme(dark) { App(store) }
        }
    }
}

@Composable
fun App(store: Store) {
    var screen by remember { mutableStateOf(0) }
    Surface(color = palette.page) {
        Column(Modifier.fillMaxSize()) {
            Row(
                Modifier.fillMaxWidth().background(palette.surface).padding(horizontal = 16.dp, vertical = 8.dp),
                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(24.dp),
            ) {
                Text("GENII Recursive", style = MaterialTheme.typography.titleLarge)
                Box(Modifier.weight(1f)) { Tabs(listOf("Runs", "Benchmarks", "Memory", "System"), screen) { screen = it } }
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                    StateMark(if (store.offline == null && store.status != null) "pass" else "fail", withWord = false)
                    Quiet(if (store.offline == null) store.address else "${store.address} does not answer", maxLines = 1)
                }
            }
            Box(Modifier.fillMaxWidth().height(1.dp).background(palette.grid))
            store.problem?.let { message ->
                Row(
                    Modifier.fillMaxWidth().background(palette.raised).clickable { store.problem = null }.padding(horizontal = 16.dp, vertical = 8.dp),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    StateMark("fail", withWord = false)
                    Text(message, Modifier.weight(1f), style = MaterialTheme.typography.bodySmall)
                    Quiet("Dismiss")
                }
            }
            when (screen) {
                0 -> RunsScreen(store)
                1 -> BenchmarksScreen(store)
                2 -> MemoryScreen(store)
                else -> SystemScreen(store)
            }
        }
    }
}
