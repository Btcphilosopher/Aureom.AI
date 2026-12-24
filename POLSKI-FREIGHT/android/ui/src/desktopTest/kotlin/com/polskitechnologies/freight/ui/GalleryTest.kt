@file:OptIn(ExperimentalTestApi::class)

package com.polskitechnologies.freight.ui

import androidx.compose.ui.test.ExperimentalTestApi
import androidx.compose.ui.test.SkikoComposeUiTest
import androidx.compose.ui.test.onAllNodesWithContentDescription
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.performClick
import com.polskitechnologies.freight.core.Language
import java.io.File
import kotlin.test.Test
import kotlin.test.assertEquals

/**
 * Pictures of every screen for documentation and visual review.
 * PF_LIVE_SERVER names the server, PF_GALLERY the folder. PF_SCENES limits the run to scenes whose name contains one of its words.
 */
class GalleryTest {
    private class Scene(val name: String, val account: String, val steps: List<String>, val language: Language = Language.Polish, val phone: Boolean = false)

    private val scenes = listOf(
        Scene("pl-overview", "przewoznik", listOf("Pulpit")),
        Scene("pl-exchange", "przewoznik", listOf("Giełda transportowa")),
        Scene("pl-shipments", "przewoznik", listOf("Przesyłki")),
        Scene("pl-fleet", "przewoznik", listOf("Flota")),
        Scene("pl-utilisation", "przewoznik", listOf("Flota", "Wykorzystanie")),
        Scene("pl-drivers", "przewoznik", listOf("Kierowcy")),
        Scene("pl-routes", "przewoznik", listOf("Trasy", "Wyznacz trasę")),
        Scene("pl-pricing", "przewoznik", listOf("Kalkulator stawek")),
        Scene("pl-finance", "ksiegowosc", listOf("Finanse")),
        Scene("pl-warehouses", "magazyn", listOf("Magazyny")),
        Scene("pl-analytics", "admin", listOf("Analizy")),
        Scene("pl-administration", "admin", listOf("Administracja")),
        Scene("pl-settings", "przewoznik", listOf("Ustawienia")),
        Scene("en-overview", "zaladowca", listOf("Overview"), Language.English),
        Scene("en-exchange", "zaladowca", listOf("Freight Exchange"), Language.English),
        Scene("en-shipments", "zaladowca", listOf("Shipments"), Language.English),
        Scene("en-demand", "admin", listOf("Analytics", "Demand"), Language.English),
        Scene("en-revenue", "admin", listOf("Administration", "Platform revenue"), Language.English),
        // An open listing, a consignment on its way and one that waits for a vehicle.
        Scene("pl-cargo", "zaladowca", listOf("Giełda transportowa", "Moje ładunki", "Warszawa → Berlin")),
        Scene("pl-matches", "zaladowca", listOf("Giełda transportowa", "Moje ładunki", "Warszawa → Berlin", "Uzasadnienie")),
        Scene("pl-shipment", "przewoznik", listOf("Przesyłki", "W transporcie")),
        Scene("en-shipment", "zaladowca", listOf("Shipments", "In Transit"), Language.English),
        Scene("pl-assign", "dyspozytor", listOf("Przesyłki", "Umowa zaakceptowana", "Przydziel pojazd i kierowcę")),
        Scene("pl-vehicle", "przewoznik", listOf("Flota", "XC 0002D")),
        Scene("pl-driver", "przewoznik", listOf("Kierowcy", "Marek Fikcyjny")),
        Scene("pl-warehouse", "magazyn", listOf("Magazyny", "Magazyn Demo Łódź")),
        Scene("pl-invoices", "ksiegowosc", listOf("Finanse", "Faktury")),
        Scene("pl-costs", "ksiegowosc", listOf("Finanse", "Rentowność")),
        Scene("pl-publish", "zaladowca", listOf("Giełda transportowa", "Opublikuj ładunek")),
        Scene("pl-answer", "admin", listOf("Analizy", "Gdzie są ładunki powrotne do Polski?")),
        Scene("en-answer", "admin", listOf("Analytics", "Calculate the profitability of a Gdańsk to Berlin shipment"), Language.English),
        Scene("phone-exchange", "przewoznik", listOf("menu", "Giełda transportowa"), phone = true),
        Scene("phone-shipment", "kierowca", listOf("Szczegóły"), phone = true),
        Scene("phone-jobs", "kierowca", listOf(), phone = true),
        Scene("phone-overview", "przewoznik", listOf(), phone = true),
    )

    @Test
    fun screens() {
        val server = LiveServer ?: return
        val folder = File(System.getenv("PF_GALLERY") ?: return)
        val words = System.getenv("PF_SCENES")?.split(',').orEmpty()
        val missed = mutableListOf<String>()
        for (scene in scenes) if (words.isEmpty() || words.any { it in scene.name }) {
            val stage = Stage(server, scene.account, scene.language)
            onStage(scene.phone) {
                try {
                    setContent { FreightApp(stage.services, stage.platform) }
                    await("POLSKI FREIGHT")
                    for (step in scene.steps) {
                        if (step == "menu") {
                            waitUntil(timeoutMillis = 15_000) { onAllNodesWithContentDescription("Menu").fetchSemanticsNodes().isNotEmpty() }
                            onNodeWithContentDescription("Menu").performClick()
                        } else await(step, substring = true).performClick()
                        waitForIdle()
                    }
                    settle()
                } catch (failure: Throwable) {
                    missed += "${scene.name}: ${failure.message?.take(160)}"
                }
                shoot(File(folder, "${scene.name}.png"))
            }
        }
        assertEquals(emptyList(), missed)
    }

    private fun SkikoComposeUiTest.settle() {
        val until = System.currentTimeMillis() + 2500
        while (System.currentTimeMillis() < until) {
            waitForIdle()
            Thread.sleep(100)
        }
    }
}
