package ai.aureom.genii.recursive

import androidx.compose.runtime.Composable
import androidx.compose.ui.ImageComposeScene
import androidx.compose.ui.unit.Density
import androidx.compose.ui.use
import java.io.File
import kotlin.test.Test
import kotlin.test.assertTrue
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import org.jetbrains.skia.Bitmap
import org.jetbrains.skia.EncodedImageFormat

/** Draws the screens without a window. The pictures are in build/screens, for a look at them. */
class ScreenTest {
    private fun draw(name: String, dark: Boolean, content: @Composable () -> Unit): Bitmap {
        val scene = ImageComposeScene(1520, 940, Density(1f)) { GeniiTheme(dark, content) }
        return scene.use {
            // The second picture is taken after effects have run and fonts are loaded.
            it.render()
            val image = it.render(500_000_000)
            File("build/screens").mkdirs()
            File("build/screens/$name.png").writeBytes(image.encodeToData(EncodedImageFormat.PNG)!!.bytes)
            Bitmap.makeFromImage(image)
        }
    }

    private fun Bitmap.colors() = (0 until width step 3).flatMap { x -> (0 until height step 3).map { y -> getColor(x, y) } }.toSet()

    @Test
    fun `a run can be drawn in both themes`() = StoredEngine().use { engine ->
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
        val store = Store(Client(engine.address), scope)
        store.watch()
        runBlocking { withTimeout(15_000) { while (store.graph == null || store.record == null) delay(50) } }
        store.focus = store.record!!.root.bestId
        val light = draw("run-light", dark = false) { App(store) }
        val dark = draw("run-dark", dark = true) { App(store) }
        // The accent marks what is chosen, so it has to be on the picture of a finished run.
        assertTrue(0xFF257DE0.toInt() in light.colors())
        assertTrue(0xFF338CED.toInt() in dark.colors())
        scope.cancel()
    }

    @Test
    fun `a graph with work going on can be drawn`() {
        val nodes = Replies.graph.nodes.map { if (it.kind == "branch") it.copy(activity = listOf("generator: improvement")) else it }
        val picture = draw("working", dark = false) { GraphView(Replies.graph.copy(nodes = nodes), null, null, {}) }
        assertTrue(picture.colors().size > 10)
    }

    @Test
    fun `an engine that does not answer is no crash`() {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
        val store = Store(Client("http://127.0.0.1:1"), scope)
        store.watch()
        runBlocking { withTimeout(10_000) { while (store.offline == null) delay(50) } }
        draw("offline", dark = false) { App(store) }
        scope.cancel()
    }
}
