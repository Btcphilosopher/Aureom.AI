@file:OptIn(ExperimentalTestApi::class)

package com.polskitechnologies.freight.ui

import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.asSkiaBitmap
import androidx.compose.ui.semantics.SemanticsNode
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.ExperimentalTestApi
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.SemanticsNodeInteraction
import androidx.compose.ui.test.SkikoComposeUiTest
import androidx.compose.ui.test.hasClickAction
import androidx.compose.ui.test.hasContentDescription
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.isEnabled
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTextReplacement
import androidx.compose.ui.test.v2.runSkikoComposeUiTest
import androidx.compose.ui.unit.Density
import com.polskitechnologies.freight.core.Language
import com.polskitechnologies.freight.data.FileSession
import com.polskitechnologies.freight.data.Services
import com.polskitechnologies.freight.data.freightDatabase
import java.io.File
import java.nio.file.Files
import kotlin.time.Duration.Companion.minutes
import kotlinx.coroutines.runBlocking
import org.jetbrains.skia.EncodedImageFormat
import org.jetbrains.skia.Image

/** The address of a server with demo data. Tests that need one are skipped without it. */
val LiveServer: String? = System.getenv("PF_LIVE_SERVER")

const val DemoPassword = "Demo-Freight-2026"

class TestPlatform(override var language: Language? = Language.Polish) : Platform {
    val opened = mutableListOf<Pair<String, ByteArray>>()
    var picked: PickedFile? = null

    override fun open(name: String, mediaType: String, content: ByteArray) {
        opened += name to content
    }

    override suspend fun pickFile() = picked

    override fun navigateTo(lat: Double, lon: Double) = Unit
}

/** The complete application with its real client, database and session storage, against a running server. */
class Stage(server: String, account: String?, language: Language = Language.Polish) {
    private val folder = Files.createTempDirectory("freight")
    val platform = TestPlatform(language)
    val services = Services(FileSession(folder), freightDatabase(folder), server)

    init {
        services.api.language = language
        if (account != null) runBlocking { services.repository.signIn("$account@demo.example", DemoPassword, null) }
    }
}

/** Twice the pixels for pictures meant for people. */
private val Sharpness = System.getenv("PF_SHARPNESS")?.toFloat() ?: 1f

fun onStage(phone: Boolean = false, block: suspend SkikoComposeUiTest.() -> Unit) =
    runSkikoComposeUiTest(if (phone) Size(824f, 1800f) else Size(1440 * Sharpness, 900 * Sharpness), Density(if (phone) 2f else Sharpness), testTimeout = 5.minutes) {
        try {
            block()
        } catch (failure: Throwable) {
            // What the screen showed when it went wrong.
            shoot(File("build/failure.png"))
            throw failure
        }
    }

/** Text on the screen; the fixed spaces inside numbers and units count as ordinary ones. */
fun says(text: String, substring: Boolean = false) = SemanticsMatcher("says \"$text\"") { node ->
    (if (SemanticsProperties.Text in node.config) node.config[SemanticsProperties.Text] else emptyList()).map { it.text.replace('\u00a0', ' ') }.any { if (substring) text in it else text == it }
}

fun SkikoComposeUiTest.await(text: String, substring: Boolean = false, seconds: Int = 15): SemanticsNodeInteraction {
    waitUntil("\"$text\" on screen", seconds * 1000L) { onAllNodes(says(text, substring)).fetchSemanticsNodes().isNotEmpty() }
    return onAllNodes(says(text, substring))[0]
}

fun SkikoComposeUiTest.shoot(file: File) {
    file.parentFile.mkdirs()
    file.writeBytes(Image.makeFromBitmap(captureToImage().asSkiaBitmap()).encodeToData(EncodedImageFormat.PNG)!!.bytes)
}

fun SkikoComposeUiTest.gone(text: String) = waitUntil("\"$text\" to go", 15_000) { onAllNodes(says(text)).fetchSemanticsNodes().isEmpty() }

/** A button or link with this text; headings and labels of the same name do not count. */
fun SkikoComposeUiTest.press(text: String, substring: Boolean = false) {
    val button = says(text, substring) and hasClickAction()
    waitUntil("\"$text\" to press", 15_000) { onAllNodes(button and isEnabled()).fetchSemanticsNodes().isNotEmpty() }
    val nodes = onAllNodes(button and isEnabled())
    nodes[nodes.fetchSemanticsNodes().size - 1].run {
        // Menus and dialogs may not scroll.
        runCatching { performScrollTo() }
        performClick()
    }
    waitForIdle()
}

/** The nearest such button below a text, for lists where every card has the same buttons. */
fun SkikoComposeUiTest.pressUnder(anchor: String, text: String) {
    fun top(node: SemanticsNode) = node.positionInRoot.y
    val buttons = onAllNodes(says(text) and hasClickAction() and isEnabled())
    fun index(): Int {
        val from = onAllNodes(says(anchor)).fetchSemanticsNodes().firstOrNull()?.let(::top) ?: return -1
        val next = onAllNodes(says(anchor.take(5), substring = true)).fetchSemanticsNodes().map(::top).filter { it > from }.minOrNull() ?: Float.MAX_VALUE
        return buttons.fetchSemanticsNodes().indexOfFirst { top(it) in from..next }
    }
    waitUntil("\"$text\" under \"$anchor\"", 15_000) { index() >= 0 }
    buttons[index()].performScrollTo().performClick()
    waitForIdle()
}

fun SkikoComposeUiTest.type(label: String, text: String) {
    val inputs = onAllNodes(hasContentDescription(label) and hasSetTextAction())
    waitUntil("input \"$label\"", 15_000) { inputs.fetchSemanticsNodes().isNotEmpty() }
    inputs[inputs.fetchSemanticsNodes().size - 1].run {
        runCatching { performScrollTo() }
        performTextReplacement(text)
    }
    waitForIdle()
}

/** Chooses from a drop-down list, using its search when the list is long. */
fun SkikoComposeUiTest.pick(label: String, option: String) {
    val list = onAllNodes(hasContentDescription(label) and hasClickAction() and !hasSetTextAction())
    waitUntil("list \"$label\"", 15_000) { list.fetchSemanticsNodes().isNotEmpty() }
    list[list.fetchSemanticsNodes().size - 1].run {
        runCatching { performScrollTo() }
        performClick()
    }
    waitForIdle()
    if (onAllNodes(says(option, substring = true) and hasClickAction()).fetchSemanticsNodes().isEmpty()) type("Szukaj", option)
    press(option, substring = true)
}
