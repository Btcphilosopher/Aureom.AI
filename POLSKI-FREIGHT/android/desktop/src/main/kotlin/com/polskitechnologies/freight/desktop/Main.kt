package com.polskitechnologies.freight.desktop

import androidx.compose.ui.unit.DpSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Window
import androidx.compose.ui.window.application
import androidx.compose.ui.window.rememberWindowState
import com.polskitechnologies.freight.data.FileSession
import com.polskitechnologies.freight.data.Services
import com.polskitechnologies.freight.data.freightDatabase
import com.polskitechnologies.freight.ui.FreightApp
import java.awt.Dimension
import java.nio.file.Path

/** Where programs of this operating system keep their data. */
private fun dataFolder(): Path {
    val home = System.getProperty("user.home")
    val system = System.getProperty("os.name").lowercase()
    val base = when {
        "win" in system -> Path.of(System.getenv("LOCALAPPDATA") ?: home)
        "mac" in system -> Path.of(home, "Library", "Application Support")
        else -> Path.of(System.getenv("XDG_DATA_HOME") ?: "$home/.local/share")
    }
    return base.resolve("polski-freight")
}

fun main() {
    val folder = System.getenv("POLSKI_FREIGHT_HOME")?.let(Path::of) ?: dataFolder()
    val services = Services(FileSession(folder), freightDatabase(folder), System.getenv("POLSKI_FREIGHT_SERVER") ?: "http://localhost:8000")
    application {
        Window(::exitApplication, rememberWindowState(size = DpSize(1440.dp, 900.dp)), title = "POLSKI FREIGHT") {
            window.minimumSize = Dimension(420, 560)
            FreightApp(services, DesktopPlatform(window, folder))
        }
    }
}
