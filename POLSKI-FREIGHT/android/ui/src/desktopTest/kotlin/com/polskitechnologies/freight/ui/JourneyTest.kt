@file:OptIn(ExperimentalTestApi::class)

package com.polskitechnologies.freight.ui

import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.ExperimentalTestApi
import androidx.compose.ui.test.SkikoComposeUiTest
import com.polskitechnologies.freight.domain.Invoice
import java.time.LocalDate
import kotlinx.coroutines.runBlocking
import kotlin.random.Random
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/**
 * One consignment through the whole application, every step on the screen of the person who does it:
 * publish, quote, accept, assign, carry, deliver, track, invoice, reconcile.
 */
class JourneyTest {
    private val number = Random.nextInt(100_000, 999_999)
    private val goods = "Okna drewniane $number"
    private val scan = PickedFile("skan-$number.pdf", "%PDF-1.4\n1 0 obj<</Type/Catalog>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF".encodeToByteArray())

    @Test
    fun fromPublicationToPayment() {
        val server = LiveServer ?: return

        // The manufacturer signs in and publishes.
        val shipper = Stage(server, account = null)
        onStage {
            setContent { FreightApp(shipper.services, shipper.platform) }
            type("E-mail", "zaladowca@demo.example")
            type("Hasło", "wrong-password")
            press("Zaloguj się")
            await("Nieprawidłowy", substring = true)
            type("Hasło", DemoPassword)
            press("Zaloguj się")
            press("Giełda transportowa")
            press("Opublikuj ładunek")
            pick("Miejsce załadunku", "Warszawa, PL")
            pick("Miejsce rozładunku", "Berlin, DE")
            press("Opublikuj ładunek")
            // Nothing is sent before the form is complete.
            await("Uzupełnij to pole.")
            type("Opis towaru", goods)
            type("Masa, kg", "12 000")
            type("Objętość, m³", "55,5")
            type("Palety", "20")
            press("Firanka")
            type("Cena (opcjonalnie)", "1 150,00")
            press("Opublikuj ładunek")
            await("Warszawa → Berlin")
            await(goods)
            await("55,5 m³", substring = true)
            await("1 150 €", substring = true)
        }

        // A carrier finds it and quotes.
        val carrier = Stage(server, "przewoznik")
        onStage {
            setContent { FreightApp(carrier.services, carrier.platform) }
            press("Giełda transportowa")
            type("Szukaj", goods)
            press(goods, substring = true)
            press("Złóż ofertę")
            type("Cena", "1 120")
            press("Wyślij")
            await("1 120,00 €")
        }

        // The shipper concludes the contract.
        var reference = ""
        onStage {
            setContent { FreightApp(shipper.services, shipper.platform) }
            press("Giełda transportowa")
            press("Moje ładunki")
            press(goods, substring = true)
            press("Przyjmij ofertę")
            await("Zawrzesz wiążącą umowę", substring = true)
            press("Przyjmij ofertę")
            await("Umowa zaakceptowana")
            reference = onReference()
        }

        // The dispatcher assigns a vehicle and a driver.
        val dispatcher = Stage(server, "dyspozytor")
        onStage {
            setContent { FreightApp(dispatcher.services, dispatcher.platform) }
            type("Numer, miasto lub towar", reference)
            press(reference, substring = true)
            press("Przydziel pojazd i kierowcę")
            pick("Pojazd", "XC 0002D")
            pick("Kierowca", "Marek Fikcyjny")
            press("Przydziel")
            await("Oczekuje na odbiór")
        }

        // The driver reports from the phone and photographs the documents.
        val driver = Stage(server, "kierowca")
        driver.platform.picked = scan
        onStage(phone = true) {
            setContent { FreightApp(driver.services, driver.platform) }
            pressUnder(reference, "Oznacz: Odebrano")
            pressUnder(reference, "Oznacz: W transporcie")
            await(reference)
        }

        // The customer follows it by its number, without an account.
        val customer = Stage(server, account = null)
        onStage(phone = true) {
            setContent { FreightApp(customer.services, customer.platform) }
            track(reference)
            await("W transporcie")
            await("Warszawa → Berlin")
            // Neither the price nor the goods are the business of whoever holds the number.
            assertTrue(onAllNodes(says("1 120", substring = true) or says(goods, substring = true)).fetchSemanticsNodes().isEmpty())
        }

        // Delivery stays open until its proof is in.
        onStage(phone = true) {
            setContent { FreightApp(driver.services, driver.platform) }
            pressUnder(reference, "Oznacz: W miejscu dostawy")
            pressUnder(reference, "Oznacz: Dostarczono")
            await("Oczekuje na dokumenty")
            pressUnder(reference, "Dodaj potwierdzenie dostawy")
            press("Wybierz plik")
            await(scan.name, substring = true)
            press("Wyślij")
            gone("Oczekuje na dokumenty")
        }
        onStage(phone = true) {
            setContent { FreightApp(customer.services, customer.platform) }
            track(reference)
            await("Zakończono")
        }

        // The carrier's accountant invoices, and the bank statement settles the invoice.
        val accountant = Stage(server, "ksiegowosc")
        onStage {
            setContent { FreightApp(accountant.services, accountant.platform) }
            press("Przesyłki")
            type("Numer, miasto lub towar", reference)
            press(reference, substring = true)
            press("Wystaw fakturę")
            await("Wystaw fakturę?")
            press("Wystaw fakturę")
            gone("Wystaw fakturę?")
        }
        val invoice = runBlocking { accountant.services.api.get<List<Invoice>>("/finance/invoices", "direction" to "issued", "limit" to 100) }.single { reference in it.lines.joinToString { line -> line.description } }
        assertEquals(1120.0, invoice.net)
        val gross = "%.2f".format(java.util.Locale.ROOT, invoice.gross)
        accountant.platform.picked = PickedFile("wyciag.csv", "date;amount;currency;title;reference\n${LocalDate.now()};$gross;${invoice.currency};Zapłata ${invoice.number};BANK-$number\n".encodeToByteArray())
        onStage {
            setContent { FreightApp(accountant.services, accountant.platform) }
            press("Finanse")
            press("Płatności")
            press("Importuj wyciąg CSV")
            await("Zaimportowano 1, dopasowano 1", substring = true)
            press("Faktury")
            press(invoice.number, substring = true)
            await("Faktura ${invoice.number}")
            await(reference, substring = true)
            await("Opłacona")
        }
    }

    private fun SkikoComposeUiTest.track(reference: String) {
        press("Śledź przesyłkę")
        type("Numer przesyłki, np. PF-S-AB12CD34", reference)
        press("Szukaj")
    }

    private fun SkikoComposeUiTest.onReference(): String {
        val texts = onAllNodes(says("PF-S-", substring = true)).fetchSemanticsNodes().flatMap { it.config[SemanticsProperties.Text] }
        return texts.firstNotNullOf { Regex("PF-S-[A-Z0-9]+").find(it.text)?.value }
    }
}
