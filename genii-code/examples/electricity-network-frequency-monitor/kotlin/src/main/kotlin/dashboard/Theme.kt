package dashboard

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color

/** Colours by the job they do. Status colours always come with a symbol and a word. */
data class Palette(
    val page: Color,
    val surface: Color,
    val text: Color,
    val muted: Color,
    val line: Color,
    val series: Color,
    val warning: Color = Color(0xFFFBB315),
    val critical: Color = Color(0xFFDC3C3D),
)

val Light = Palette(Color(0xFFF5F5F4), Color.White, Color(0xFF191919), Color(0xFF666666), Color(0xFFE4E4E2), Color(0xFF257DE0))
val Dark = Palette(Color(0xFF101010), Color(0xFF191919), Color(0xFFEFEFEF), Color(0xFF9C9C9C), Color(0xFF303030), Color(0xFF338CED))

val LocalPalette = staticCompositionLocalOf { Light }

fun Palette.of(severity: Severity) = when (severity) {
    Severity.INFO -> muted
    Severity.WARNING -> warning
    Severity.CRITICAL -> critical
}

@Composable
fun DashboardTheme(dark: Boolean = isSystemInDarkTheme(), content: @Composable () -> Unit) {
    val palette = if (dark) Dark else Light
    val base = if (dark) darkColorScheme() else lightColorScheme()
    val colours = base.copy(
        primary = palette.series,
        onPrimary = Color.White,
        background = palette.page,
        surface = palette.surface,
        onSurface = palette.text,
        onBackground = palette.text,
        onSurfaceVariant = palette.muted,
        outline = palette.line,
        outlineVariant = palette.line,
    )
    CompositionLocalProvider(LocalPalette provides palette) { MaterialTheme(colours, content = content) }
}
