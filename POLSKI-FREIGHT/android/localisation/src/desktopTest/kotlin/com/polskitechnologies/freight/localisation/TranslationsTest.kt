package com.polskitechnologies.freight.localisation

import java.io.File
import javax.xml.parsers.DocumentBuilderFactory
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

class TranslationsTest {
    private fun strings(folder: String): Map<String, String> {
        val file = File("src/commonMain/composeResources/$folder/strings.xml")
        val nodes = DocumentBuilderFactory.newInstance().newDocumentBuilder().parse(file).getElementsByTagName("string")
        return (0 until nodes.length).associate { nodes.item(it).attributes.getNamedItem("name").nodeValue to nodes.item(it).textContent }
    }

    private val polish = strings("values")
    private val english = strings("values-en")

    @Test
    fun bothLanguagesAreComplete() {
        assertTrue(polish.size > 800)
        assertEquals(polish.keys, english.keys)
        assertEquals(emptySet(), (polish + english).filterValues { it.isBlank() }.keys)
    }

    @Test
    fun placeholdersAgree() {
        val placeholder = Regex("""%\d\${'$'}s""")
        for ((name, text) in polish) {
            assertEquals(placeholder.findAll(text).map { it.value }.toSet(), placeholder.findAll(english.getValue(name)).map { it.value }.toSet(), name)
        }
    }

    /** The terms the platform's owner has fixed. */
    @Test
    fun agreedTermsAreUsed() {
        val terms = mapOf(
            "area_Exchange" to ("Giełda transportowa" to "Freight Exchange"),
            "available_cargo" to ("Dostępne ładunki" to "Available Cargo"),
            "available_vehicles" to ("Dostępne pojazdy" to "Available Vehicles"),
            "kpi_trucks" to ("Pojazdy dostępne" to "Available Vehicles"),
            "freight_order" to ("Zlecenie transportowe" to "Freight Order"),
            "workspace_Carrier" to ("Przewoźnik" to "Carrier"),
            "workspace_Shipper" to ("Załadowca" to "Shipper"),
            "workspace_Forwarder" to ("Spedytor" to "Freight Forwarder"),
            "workspace_Driver" to ("Kierowca" to "Driver"),
            "loading_place" to ("Miejsce załadunku" to "Loading Location"),
            "unloading_place" to ("Miejsce rozładunku" to "Unloading Location"),
            "eta" to ("Przewidywany czas dostawy" to "Estimated Delivery Time"),
            "route" to ("Trasa" to "Route"),
            "transport_cost" to ("Koszt transportu" to "Transport Cost"),
            "rate_km" to ("Stawka za kilometr" to "Rate per Kilometre"),
            "transport_document" to ("Dokument przewozowy" to "Transport Document"),
            "invoice" to ("Faktura" to "Invoice"),
            "code_status_delivered" to ("Dostarczono" to "Delivered"),
            "code_status_in_transit" to ("W transporcie" to "In Transit"),
            "settlement" to ("Rozliczenie" to "Settlement"),
        )
        for ((name, term) in terms) assertEquals(term, polish[name] to english[name], name)
    }
}
