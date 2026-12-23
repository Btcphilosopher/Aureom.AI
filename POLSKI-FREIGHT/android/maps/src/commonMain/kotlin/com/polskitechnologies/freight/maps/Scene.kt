package com.polskitechnologies.freight.maps

import androidx.compose.runtime.Composable
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily

@Immutable
data class GeoPoint(val lat: Double, val lon: Double)

/** Every kind of place has its own shape, so that the map reads without colour as well. */
enum class Symbol { VehicleAvailable, VehicleInTransit, Collection, Delivery, Warehouse, DistributionCentre, Port, RailTerminal }

/** [count] above one means several items at the same point. */
@Immutable
data class Mark(val id: String, val at: GeoPoint, val symbol: Symbol, val count: Int = 1)

enum class PathStyle(val color: Color, val width: Float, val dashed: Boolean) {
    Corridor(Color(0xFF8FA3B8), 1.5f, false),
    Planned(Color(0xFF0F2238), 2.5f, true),
    Travelled(Color(0xFFB3202E), 3f, false),
    Route(Color(0xFF0F2238), 3f, false),
}

@Immutable
data class MapPath(val points: List<GeoPoint>, val style: PathStyle)

@Immutable
data class PlaceName(val text: String, val at: GeoPoint)

@Immutable
data class Scene(val marks: List<Mark>, val paths: List<MapPath> = emptyList(), val names: List<PlaceName> = emptyList())

/** Optional raster background supplied by the server's configuration, for example an OpenStreetMap-based tile service. */
@Immutable
data class Tiles(val url: String, val attribution: String)

/**
 * The map. Country outlines are part of the application, so it works without any map service.
 *
 * [focus] is brought into view when it changes; with an empty list the map shows Poland and its
 * neighbours, and marks in the same town are drawn next to each other instead of on their exact place.
 */
@Composable
expect fun FreightMap(
    scene: Scene,
    selected: String?,
    onSelect: (String?) -> Unit,
    focus: List<GeoPoint>,
    tiles: Tiles?,
    modifier: Modifier = Modifier,
)

internal val CentralEurope = listOf(GeoPoint(46.5, 3.5), GeoPoint(56.0, 25.0))

/** On a tall screen Europe would shrink to a strip, so it starts closer to Poland. */
internal val Poland = listOf(GeoPoint(48.6, 12.4), GeoPoint(55.2, 24.6))

/** The application's typeface for names on the map. */
val LocalMapFont = staticCompositionLocalOf<FontFamily?> { null }

internal object MapColors {
    val Sea = Color(0xFFDFE6EC)
    val Land = Color(0xFFF7F8FA)
    val Border = Color(0xFFB4BFCA)
    val Navy = Color(0xFF0F2238)
    val Red = Color(0xFFB3202E)
    val Blue = Color(0xFF44698C)
    val Steel = Color(0xFF5C6875)
}
