package com.polskitechnologies.freight.maps

import android.graphics.Bitmap
import android.graphics.PointF
import android.graphics.RectF
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Canvas
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.asAndroidBitmap
import androidx.compose.ui.graphics.drawscope.CanvasDrawScope
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Fill
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.drawText
import androidx.compose.ui.text.rememberTextMeasurer
import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.LayoutDirection
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import org.maplibre.android.MapLibre
import org.maplibre.android.camera.CameraUpdateFactory
import org.maplibre.android.geometry.LatLng
import org.maplibre.android.geometry.LatLngBounds
import org.maplibre.android.maps.MapLibreMap
import org.maplibre.android.maps.MapLibreMapOptions
import org.maplibre.android.maps.MapView
import org.maplibre.android.maps.Style
import org.maplibre.android.style.expressions.Expression.get
import org.maplibre.android.style.layers.BackgroundLayer
import org.maplibre.android.style.layers.FillLayer
import org.maplibre.android.style.layers.LineLayer
import org.maplibre.android.style.layers.Property
import org.maplibre.android.style.layers.PropertyFactory.backgroundColor
import org.maplibre.android.style.layers.PropertyFactory.fillColor
import org.maplibre.android.style.layers.PropertyFactory.iconAllowOverlap
import org.maplibre.android.style.layers.PropertyFactory.iconAnchor
import org.maplibre.android.style.layers.PropertyFactory.iconIgnorePlacement
import org.maplibre.android.style.layers.PropertyFactory.iconImage
import org.maplibre.android.style.layers.PropertyFactory.iconPadding
import org.maplibre.android.style.layers.PropertyFactory.lineCap
import org.maplibre.android.style.layers.PropertyFactory.lineColor
import org.maplibre.android.style.layers.PropertyFactory.lineDasharray
import org.maplibre.android.style.layers.PropertyFactory.lineJoin
import org.maplibre.android.style.layers.PropertyFactory.lineWidth
import org.maplibre.android.style.layers.PropertyFactory.rasterSaturation
import org.maplibre.android.style.layers.PropertyFactory.symbolSortKey
import org.maplibre.android.style.layers.RasterLayer
import org.maplibre.android.style.layers.SymbolLayer
import org.maplibre.android.style.sources.GeoJsonSource
import org.maplibre.android.style.sources.RasterSource
import org.maplibre.android.style.sources.TileSet
import org.maplibre.geojson.Feature
import org.maplibre.geojson.FeatureCollection
import org.maplibre.geojson.LineString
import org.maplibre.geojson.Point

private const val MARKS = "marks"
private const val NAMES = "names"

@Composable
actual fun FreightMap(
    scene: Scene,
    selected: String?,
    onSelect: (String?) -> Unit,
    focus: List<GeoPoint>,
    tiles: Tiles?,
    modifier: Modifier,
) {
    val context = LocalContext.current
    val density = LocalDensity.current
    val measurer = rememberTextMeasurer(256)
    val font = LocalMapFont.current
    val spread = focus.isEmpty()
    val select by rememberUpdatedState(onSelect)
    var map by remember { mutableStateOf<MapLibreMap?>(null) }
    var style by remember { mutableStateOf<Style?>(null) }

    val view = remember {
        MapLibre.getInstance(context)
        // A texture takes part in Compose's clipping and layering; a surface would cover menus and dialogs.
        MapView(context, MapLibreMapOptions.createFromAttributes(context).textureMode(true).foregroundLoadColor(MapColors.Land.toArgb()).logoEnabled(false).rotateGesturesEnabled(false).tiltGesturesEnabled(false).compassEnabled(false))
    }
    FollowLifecycle(view)
    LaunchedEffect(tiles) {
        val outlines = Outlines.geoJson()
        view.getMapAsync { ready ->
            ready.uiSettings.isAttributionEnabled = tiles != null
            ready.setStyle(baseStyle(outlines, tiles)) { loaded ->
                map = ready
                style = loaded
            }
        }
    }
    DisposableEffect(map) {
        val listener = MapLibreMap.OnMapClickListener { point ->
            val at = map!!.projection.toScreenLocation(point)
            select(map!!.markAt(at, with(density) { 12.dp.toPx() }))
            true
        }
        map?.addOnMapClickListener(listener)
        onDispose { map?.removeOnMapClickListener(listener) }
    }
    LaunchedEffect(style, scene, selected) {
        val target = style?.takeIf { it.isFullyLoaded } ?: return@LaunchedEffect
        for (mark in scene.marks) for (name in listOf(mark.image(mark.id == selected))) if (target.getImage(name) == null) {
            target.addImage(name, bitmap(density, with(density) { Size(SymbolBox.toPx(), SymbolBox.toPx()) }) {
                drawSymbol(mark.symbol, mark.count, mark.id == selected, if (spread) center + mark.symbol.shift * density.density else center, measurer, font)
            })
        }
        for (name in scene.names) if (target.getImage(name.text) == null) {
            val text = measurer.measure(name.text, NameStyle.copy(fontFamily = font))
            val drop = with(density) { 14.dp.toPx() }
            target.addImage(name.text, bitmap(density, Size(text.size.width + 8f, text.size.height + drop)) {
                val corner = Offset(4f, drop)
                drawText(text, Color.White, corner, drawStyle = Stroke(3.dp.toPx(), join = StrokeJoin.Round))
                // Said outright: on Android the outline style would otherwise carry over from the line above.
                drawText(text, MapColors.Steel, corner, drawStyle = Fill)
            })
        }
        target.fill(MARKS, scene.marks.map { mark ->
            Feature.fromGeometry(mark.at.point()).apply {
                addStringProperty("id", mark.id)
                addStringProperty("image", mark.image(mark.id == selected))
                addNumberProperty("order", if (mark.id == selected) 9 else mark.symbol.layer)
            }
        })
        target.fill(NAMES, scene.names.mapIndexed { i, name ->
            Feature.fromGeometry(name.at.point()).apply {
                addStringProperty("image", name.text)
                addNumberProperty("order", i)
            }
        })
        for (kind in PathStyle.entries) target.fill(kind.name, scene.paths.filter { it.style == kind && it.points.size > 1 }.map { path ->
            Feature.fromGeometry(LineString.fromLngLats(path.points.map { it.point() }))
        })
    }
    LaunchedEffect(map, focus) {
        val target = map ?: return@LaunchedEffect
        val margin = with(density) { if (focus.isEmpty()) 0 else 48.dp.roundToPx() }
        view.post {
            val points = focus.ifEmpty { if (view.height > view.width) Poland else CentralEurope }
            target.moveCamera(
                if (points.distinct().size == 1) CameraUpdateFactory.newLatLngZoom(LatLng(points[0].lat, points[0].lon), 7.0)
                else CameraUpdateFactory.newLatLngBounds(LatLngBounds.fromLatLngs(points.map { LatLng(it.lat, it.lon) }), margin),
            )
        }
    }
    AndroidView({ view }, modifier)
}

@Composable
private fun FollowLifecycle(view: MapView) {
    val lifecycle = LocalLifecycleOwner.current.lifecycle
    DisposableEffect(lifecycle, view) {
        view.onCreate(null)
        // The observer is told every state reached so far, so a map opened on a running screen starts too.
        val observer = LifecycleEventObserver { _, event ->
            when (event) {
                Lifecycle.Event.ON_START -> view.onStart()
                Lifecycle.Event.ON_RESUME -> view.onResume()
                Lifecycle.Event.ON_PAUSE -> view.onPause()
                Lifecycle.Event.ON_STOP -> view.onStop()
                else -> Unit
            }
        }
        lifecycle.addObserver(observer)
        onDispose {
            lifecycle.removeObserver(observer)
            if (lifecycle.currentState.isAtLeast(Lifecycle.State.RESUMED)) view.onPause()
            if (lifecycle.currentState.isAtLeast(Lifecycle.State.STARTED)) view.onStop()
            view.onDestroy()
        }
    }
}

private fun baseStyle(outlines: String, tiles: Tiles?) = Style.Builder()
    .withLayer(BackgroundLayer("sea").withProperties(backgroundColor(MapColors.Sea.toArgb())))
    .withSource(GeoJsonSource("land", outlines))
    .withLayer(FillLayer("land", "land").withProperties(fillColor(MapColors.Land.toArgb())))
    .run {
        if (tiles == null) this else withSource(RasterSource("tiles", TileSet("2.1.0", tiles.url).apply { attribution = tiles.attribution }, 256))
            .withLayer(RasterLayer("tiles", "tiles").withProperties(rasterSaturation(-.7f)))
    }
    .withLayer(LineLayer("borders", "land").withProperties(lineColor(MapColors.Border.toArgb()), lineWidth(1f)))
    .run {
        PathStyle.entries.fold(this) { style, kind ->
            val line = LineLayer(kind.name, kind.name).withProperties(lineColor(kind.color.toArgb()), lineWidth(kind.width), lineJoin(Property.LINE_JOIN_ROUND))
            line.setProperties(if (kind.dashed) lineDasharray(arrayOf(3f, 2f)) else lineCap(Property.LINE_CAP_ROUND))
            style.withSource(GeoJsonSource(kind.name)).withLayer(line)
        }
    }
    .withSource(GeoJsonSource(NAMES))
    .withLayer(SymbolLayer(NAMES, NAMES).withProperties(iconImage(get("image")), iconAnchor(Property.ICON_ANCHOR_TOP), symbolSortKey(get("order")), iconPadding(arrayOf(4f, 4f, 4f, 4f))))
    .withSource(GeoJsonSource(MARKS))
    .withLayer(SymbolLayer(MARKS, MARKS).withProperties(iconImage(get("image")), iconAllowOverlap(true), iconIgnorePlacement(true), symbolSortKey(get("order"))))

private fun Style.fill(source: String, features: List<Feature>) = getSourceAs<GeoJsonSource>(source)?.setGeoJson(FeatureCollection.fromFeatures(features))

private fun Mark.image(selected: Boolean) = "$symbol-$count-$selected"

private fun GeoPoint.point() = Point.fromLngLat(lon, lat)

private fun MapLibreMap.markAt(at: PointF, reach: Float): String? =
    queryRenderedFeatures(RectF(at.x - reach, at.y - reach, at.x + reach, at.y + reach), MARKS)
        .firstOrNull()?.getStringProperty("id")

private fun bitmap(density: Density, size: Size, draw: DrawScope.() -> Unit): Bitmap {
    val image = ImageBitmap(size.width.toInt(), size.height.toInt())
    CanvasDrawScope().draw(density, LayoutDirection.Ltr, Canvas(image), size, draw)
    return image.asAndroidBitmap().apply { setDensity(density.density.times(160).toInt()) }
}
