package com.polskitechnologies.freight.maps

import kotlin.math.PI
import kotlin.math.asinh
import kotlin.math.atan
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sinh
import kotlin.math.tan

/** Web Mercator with the world as a square of side 1. */
internal object Mercator {
    private const val LIMIT = 85.0511

    fun x(lon: Double) = (lon + 180) / 360

    fun y(lat: Double) = (1 - asinh(tan(lat.coerceIn(-LIMIT, LIMIT) * PI / 180)) / PI) / 2

    fun point(x: Double, y: Double) = GeoPoint(atan(sinh(PI * (1 - 2 * y))) * 180 / PI, x * 360 - 180)
}

/** What a canvas of [width] × [height] pixels shows: the centre in Mercator units and pixels per world. */
internal data class Viewport(val x: Double, val y: Double, val scale: Double, val width: Float, val height: Float) {
    fun toScreenX(lon: Double) = ((Mercator.x(lon) - x) * scale + width / 2).toFloat()

    fun toScreenY(lat: Double) = ((Mercator.y(lat) - y) * scale + height / 2).toFloat()

    fun moved(dx: Float, dy: Float) = copy(x = (x - dx / scale).coerceIn(0.0, 1.0), y = (y - dy / scale).coerceIn(0.0, 1.0))

    /** Zooms while the point under ([px], [py]) stays where it is. */
    fun zoomed(factor: Double, px: Float, py: Float): Viewport {
        val next = (scale * factor).coerceIn(MIN_SCALE, MAX_SCALE)
        return copy(
            x = x + (px - width / 2) * (1 / scale - 1 / next),
            y = y + (py - height / 2) * (1 / scale - 1 / next),
            scale = next,
        )
    }

    companion object {
        const val MIN_SCALE = 1_500.0
        const val MAX_SCALE = 2_000_000.0

        fun showing(points: List<GeoPoint>, width: Float, height: Float, margin: Float): Viewport {
            val xs = points.map { Mercator.x(it.lon) }
            val ys = points.map { Mercator.y(it.lat) }
            val scale = min(
                (width - 2 * margin).coerceAtLeast(1f) / max(xs.max() - xs.min(), 1e-3),
                (height - 2 * margin).coerceAtLeast(1f) / max(ys.max() - ys.min(), 1e-3),
            )
            return Viewport((xs.max() + xs.min()) / 2, (ys.max() + ys.min()) / 2, scale.coerceIn(MIN_SCALE, MAX_SCALE), width, height)
        }
    }
}
