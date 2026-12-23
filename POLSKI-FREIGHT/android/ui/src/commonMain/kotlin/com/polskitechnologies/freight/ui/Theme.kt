package com.polskitechnologies.freight.ui

import androidx.compose.material3.LocalContentColor
import androidx.compose.material3.LocalTextStyle
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Typography
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.sp
import com.polskitechnologies.freight.maps.LocalMapFont
import com.polskitechnologies.freight.ui.resources.Res
import com.polskitechnologies.freight.ui.resources.plex_regular
import com.polskitechnologies.freight.ui.resources.plex_semibold
import org.jetbrains.compose.resources.Font

/** Navy carries the brand, red only what needs attention: delays, moving vehicles, irreversible actions. */
object Palette {
    val Navy = Color(0xFF0F2238)
    val NavyRaised = Color(0xFF1C3857)
    val OnNavy = Color(0xFFC3CEDB)
    val Graphite = Color(0xFF2B333D)
    val Steel = Color(0xFF5C6875)
    val Outline = Color(0xFF8D99A6)
    val Line = Color(0xFFCFD6DD)
    val Surface = Color(0xFFEEF1F4)
    val Blue = Color(0xFF44698C)
    val BlueWash = Color(0xFFE3EBF3)
    val Red = Color(0xFFB3202E)
    val RedWash = Color(0xFFF8E6E8)

    // Chart series: checked for colour-blind separation and contrast on white.
    val SeriesA = Color(0xFF3A6EA5)
    val SeriesB = Red
}

object Type {
    val Title = TextStyle(fontSize = 22.sp, lineHeight = 28.sp, fontWeight = FontWeight.SemiBold, color = Palette.Navy)
    val Heading = TextStyle(fontSize = 16.sp, lineHeight = 22.sp, fontWeight = FontWeight.SemiBold, color = Palette.Navy)
    val Body = TextStyle(fontSize = 14.sp, lineHeight = 20.sp, color = Palette.Graphite)
    val Strong = Body.copy(fontWeight = FontWeight.SemiBold)
    val Small = TextStyle(fontSize = 12.5.sp, lineHeight = 17.sp, color = Palette.Steel)
    val Figure = TextStyle(fontSize = 26.sp, lineHeight = 32.sp, fontWeight = FontWeight.SemiBold, color = Palette.Navy)
}

@Composable
fun FreightTheme(content: @Composable () -> Unit) {
    val plex = FontFamily(Font(Res.font.plex_regular, FontWeight.Normal), Font(Res.font.plex_semibold, FontWeight.SemiBold))
    val base = Typography()
    MaterialTheme(
        colorScheme = lightColorScheme(
            primary = Palette.Navy, onPrimary = Color.White,
            secondary = Palette.Blue, onSecondary = Color.White,
            error = Palette.Red, onError = Color.White,
            background = Color.White, onBackground = Palette.Graphite,
            surface = Color.White, onSurface = Palette.Graphite, onSurfaceVariant = Palette.Steel,
            surfaceContainer = Color.White, surfaceContainerHigh = Color.White, surfaceContainerLow = Color.White,
            outline = Palette.Outline, outlineVariant = Palette.Line,
        ),
        typography = base.copy(
            bodyLarge = base.bodyLarge.copy(fontFamily = plex),
            bodyMedium = base.bodyMedium.copy(fontFamily = plex),
            labelLarge = base.labelLarge.copy(fontFamily = plex),
        ),
    ) {
        CompositionLocalProvider(LocalTextStyle provides Type.Body.copy(fontFamily = plex), LocalContentColor provides Palette.Graphite, LocalMapFont provides plex, content = content)
    }
}
