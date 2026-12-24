package com.polskitechnologies.freight.maps

import com.polskitechnologies.freight.maps.resources.Res
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.double
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive

/** Country outlines from Natural Earth (public domain), simplified for the scales used here. */
internal object Outlines {
    suspend fun geoJson(): String = Res.readBytes("files/europe.geojson").decodeToString()

    /** All outer rings and holes. */
    fun rings(geoJson: String): List<List<GeoPoint>> =
        Json.parseToJsonElement(geoJson).jsonObject.getValue("features").jsonArray.flatMap { feature ->
            val geometry = feature.jsonObject.getValue("geometry").jsonObject
            val coordinates = geometry.getValue("coordinates").jsonArray
            val polygons = if (geometry.getValue("type").jsonPrimitive.content == "Polygon") listOf(coordinates) else coordinates.map { it.jsonArray }
            polygons.flatMap { polygon -> polygon.map { ring(it.jsonArray) } }
        }

    private fun ring(points: JsonArray) = points.map { point ->
        GeoPoint(lat = point.jsonArray[1].jsonPrimitive.double, lon = point.jsonArray[0].jsonPrimitive.double)
    }
}
