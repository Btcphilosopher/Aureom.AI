package ai.aureom.genii.recursive

import androidx.compose.foundation.LocalScrollbarStyle
import androidx.compose.foundation.defaultScrollbarStyle
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.sp

/** Colours by the job they do. Series and states never share one without a symbol or a word beside it. */
@Immutable
data class Palette(
    val page: Color,
    val surface: Color,
    val raised: Color,
    val text: Color,
    val quiet: Color,
    val grid: Color,
    val line: Color,
    val accent: Color,
    val track: Color,
    val good: Color,
    val warning: Color,
    val critical: Color,
    val series: List<Color>,
    val dark: Boolean,
)

private val Light = Palette(
    page = Color(0xFFF9F9F9), surface = Color.White, raised = Color(0xFFF3F4F6), text = Color(0xFF191919), quiet = Color(0xFF666666),
    grid = Color(0xFFE7E7E7), line = Color(0xFFC2C2C2), accent = Color(0xFF257DE0), track = Color(0xFFCCE3FD), good = Color(0xFF0AAC23),
    warning = Color(0xFFFBB315), critical = Color(0xFFDC3C3D),
    series = listOf(Color(0xFF257DE0), Color(0xFFF47230), Color(0xFF00B894)), dark = false,
)

private val Dark = Palette(
    page = Color(0xFF0B0B0B), surface = Color(0xFF191919), raised = Color(0xFF242424), text = Color(0xFFEFEFEF), quiet = Color(0xFF9C9C9C),
    grid = Color(0xFF303030), line = Color(0xFF474747), accent = Color(0xFF338CED), track = Color(0xFF0E3D7E), good = Color(0xFF0AAC23),
    warning = Color(0xFFFBB315), critical = Color(0xFFDC3C3D),
    series = listOf(Color(0xFF338CED), Color(0xFFE76624), Color(0xFF00A888)), dark = true,
)

val LocalPalette = staticCompositionLocalOf { Light }

val palette: Palette
    @Composable get() = LocalPalette.current

private val Type = Typography(
    titleLarge = TextStyle(fontSize = 17.sp, lineHeight = 23.sp, fontWeight = FontWeight.SemiBold),
    titleMedium = TextStyle(fontSize = 14.sp, lineHeight = 19.sp, fontWeight = FontWeight.SemiBold),
    titleSmall = TextStyle(fontSize = 13.sp, lineHeight = 18.sp, fontWeight = FontWeight.SemiBold),
    bodyLarge = TextStyle(fontSize = 14.sp, lineHeight = 20.sp),
    bodyMedium = TextStyle(fontSize = 13.sp, lineHeight = 18.sp),
    bodySmall = TextStyle(fontSize = 12.sp, lineHeight = 16.sp),
    labelLarge = TextStyle(fontSize = 13.sp, lineHeight = 18.sp, fontWeight = FontWeight.Medium),
    labelMedium = TextStyle(fontSize = 12.sp, lineHeight = 16.sp),
    labelSmall = TextStyle(fontSize = 11.sp, lineHeight = 14.sp),
)

@Composable
fun GeniiTheme(dark: Boolean? = null, content: @Composable () -> Unit) {
    val colors = if (dark ?: isSystemInDarkTheme()) Dark else Light
    val base = if (colors.dark) darkColorScheme() else lightColorScheme()
    val scheme = base.copy(
        primary = colors.accent, onPrimary = Color.White, background = colors.page, onBackground = colors.text, surface = colors.surface,
        onSurface = colors.text, onSurfaceVariant = colors.quiet, outline = colors.line, outlineVariant = colors.grid, error = colors.critical,
        secondaryContainer = colors.raised, onSecondaryContainer = colors.text, surfaceVariant = colors.raised,
        surfaceTint = colors.surface,
    )
    val bars = defaultScrollbarStyle().copy(unhoverColor = colors.line.copy(alpha = 0.6f), hoverColor = colors.quiet)
    CompositionLocalProvider(LocalPalette provides colors, LocalScrollbarStyle provides bars) { MaterialTheme(scheme, typography = Type, content = content) }
}
