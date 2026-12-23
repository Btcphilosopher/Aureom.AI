package com.polskitechnologies.freight.maps

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

class MercatorTest {
    private val warsaw = GeoPoint(52.2297, 21.0122)
    private val berlin = GeoPoint(52.52, 13.405)

    @Test
    fun projectionIsReversible() {
        val back = Mercator.point(Mercator.x(warsaw.lon), Mercator.y(warsaw.lat))
        assertEquals(warsaw.lat, back.lat, 1e-9)
        assertEquals(warsaw.lon, back.lon, 1e-9)
    }

    @Test
    fun focusFitsInsideTheMargin() {
        val view = Viewport.showing(listOf(warsaw, berlin), 800f, 400f, 50f)
        for (p in listOf(warsaw, berlin)) {
            assertTrue(view.toScreenX(p.lon) in 49.9f..750.1f)
            assertTrue(view.toScreenY(p.lat) in 49.9f..350.1f)
        }
        assertTrue(view.toScreenX(berlin.lon) < view.toScreenX(warsaw.lon))
    }

    @Test
    fun zoomKeepsThePointUnderTheCursor() {
        val before = Viewport.showing(listOf(warsaw, berlin), 800f, 400f, 50f)
        val x = before.toScreenX(warsaw.lon)
        val y = before.toScreenY(warsaw.lat)
        val after = before.zoomed(3.0, x, y)
        assertEquals(x, after.toScreenX(warsaw.lon), .5f)
        assertEquals(y, after.toScreenY(warsaw.lat), .5f)
        assertEquals(before.scale * 3, after.scale, 1e-6)
    }
}
