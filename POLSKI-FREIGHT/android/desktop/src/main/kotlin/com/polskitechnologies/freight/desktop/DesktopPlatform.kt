package com.polskitechnologies.freight.desktop

import com.polskitechnologies.freight.core.Language
import com.polskitechnologies.freight.ui.PickedFile
import com.polskitechnologies.freight.ui.Platform
import java.awt.Desktop
import java.awt.FileDialog
import java.awt.Frame
import java.io.File
import java.net.URI
import java.nio.file.Path
import kotlin.io.path.exists
import kotlin.io.path.readText
import kotlin.io.path.writeText
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

class DesktopPlatform(private val window: Frame, folder: Path) : Platform {
    private val choice = folder.resolve("language")

    override var language: Language?
        get() = if (choice.exists()) Language.entries.firstOrNull { it.name == choice.readText() } else null
        set(value) = choice.writeText(value?.name.orEmpty())

    /** Asks where to keep the file and shows it from there. */
    override fun open(name: String, mediaType: String, content: ByteArray) {
        val dialog = FileDialog(window, name, FileDialog.SAVE).apply { file = File(name).name }
        dialog.isVisible = true
        val file = dialog.files.firstOrNull() ?: return
        file.writeBytes(content)
        if (supports(Desktop.Action.OPEN)) Desktop.getDesktop().open(file)
    }

    override suspend fun pickFile(): PickedFile? {
        val dialog = FileDialog(window, "", FileDialog.LOAD)
        dialog.isVisible = true
        val file = dialog.files.firstOrNull() ?: return null
        return withContext(Dispatchers.IO) { PickedFile(file.name, file.readBytes()) }
    }

    override fun navigateTo(lat: Double, lon: Double) {
        if (supports(Desktop.Action.BROWSE)) Desktop.getDesktop().browse(URI("https://www.openstreetmap.org/?mlat=$lat&mlon=$lon#map=14/$lat/$lon"))
    }

    private fun supports(action: Desktop.Action) = Desktop.isDesktopSupported() && Desktop.getDesktop().isSupported(action)
}
