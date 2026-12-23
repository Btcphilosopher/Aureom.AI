package ai.aureom.genii.dashboard

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.sp

/** Research-terminal palette: dark navy, graphite, white, muted blue and restrained amber. */
object Palette {
    val navy = Color(0xFF0A1020)
    val navyDeep = Color(0xFF070B16)
    val panel = Color(0xFF0F1729)
    val graphite = Color(0xFF1C2433)
    val graphiteLine = Color(0xFF2A3344)
    val white = Color(0xFFE7EBF2)
    val dim = Color(0xFF8C96A8)
    val faint = Color(0xFF566073)
    val blue = Color(0xFF6F8FBF)
    val blueLight = Color(0xFF9DB5DA)
    val blueDeep = Color(0xFF3E5A86)
    val amber = Color(0xFFD5A247)
    val amberDim = Color(0xFF8A6A30)
    val alert = Color(0xFFC06B5C) // failures and contradictions only

    fun status(s: String?): Color = when (s) {
        "completed", "production", "verified", "pass", "approved", "corroborated" -> blueLight
        "source_asserted", "accepted", "compressed", "baseline" -> white
        "running", "awaiting_approval", "paused", "hypothesis", "warn", "open", "statistical_association" -> amber
        "failed", "rejected", "contested", "fail", "error" -> alert
        "superseded", "skipped", "pending", "synthetic", "rolled_back" -> dim
        else -> dim
    }
}

val Mono = FontFamily.Monospace

object Type {
    val label = TextStyle(fontFamily = Mono, fontSize = 10.sp, letterSpacing = 1.2.sp, color = Palette.dim)
    val value = TextStyle(fontFamily = Mono, fontSize = 18.sp, fontWeight = FontWeight.SemiBold, color = Palette.white)
    val body = TextStyle(fontFamily = Mono, fontSize = 12.sp, color = Palette.white)
    val small = TextStyle(fontFamily = Mono, fontSize = 11.sp, color = Palette.dim)
    val section = TextStyle(fontFamily = Mono, fontSize = 13.sp, fontWeight = FontWeight.Bold, letterSpacing = 2.sp, color = Palette.white)
    val heading = TextStyle(fontFamily = Mono, fontSize = 11.sp, fontWeight = FontWeight.Bold, letterSpacing = 1.5.sp, color = Palette.blueLight)
}

@Composable
fun GeniiTheme(content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = darkColorScheme(
            primary = Palette.blue, onPrimary = Palette.navyDeep, secondary = Palette.amber,
            background = Palette.navy, surface = Palette.panel, onSurface = Palette.white, onBackground = Palette.white,
            outline = Palette.graphiteLine, error = Palette.alert,
        ),
        typography = Typography(bodyMedium = Type.body, bodySmall = Type.small, labelSmall = Type.label),
        content = content,
    )
}
