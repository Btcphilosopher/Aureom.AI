package com.polskitechnologies.freight.ui

import com.polskitechnologies.freight.core.Format
import com.polskitechnologies.freight.core.Language
import com.polskitechnologies.freight.localisation.Res
import com.polskitechnologies.freight.localisation.description
import com.polskitechnologies.freight.localisation.not_a_date
import com.polskitechnologies.freight.localisation.not_a_number
import com.polskitechnologies.freight.localisation.required
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

class RulesTest {
    private fun form(vararg fields: Field) = FormState(fields.toList()) { Format(Language.Polish) }
    private fun field(name: String, input: Input, initial: String = "", required: Boolean = true, shownWhen: (Map<String, String>) -> Boolean = { true }) =
        Field(name, Res.string.description, input, initial, required = required, shownWhen = shownWhen)

    @Test
    fun formSendsWhatWasMeant() {
        val form = form(field("price", Input.Decimal), field("pallets", Input.Whole), field("day", Input.Day, "2026-12-24"), field("kinds", Input.Many), field("premium", Input.Flag), field("note", Input.Line, required = false))
        form["price"] = "1 150,50"
        form["pallets"] = "20"
        form["kinds"] = "curtainsider,box"
        assertEquals("24.12.2026", form.values["day"])
        assertEquals("""{"price":1150.5,"pallets":20,"day":"2026-12-24","kinds":["curtainsider","box"],"premium":false}""", form.json().toString())
    }

    @Test
    fun formNamesEveryMistake() {
        val form = form(field("price", Input.Decimal, "tanio"), field("pallets", Input.Whole, "2,5"), field("day", Input.Day), field("goods", Input.Line))
        form["day"] = "31.02.2026"
        assertNull(form.json())
        assertEquals(mapOf("price" to Res.string.not_a_number, "pallets" to Res.string.not_a_number, "day" to Res.string.not_a_date, "goods" to Res.string.required), form.errors.toMap())
        form["goods"] = "meble"
        assertNull(form.errors["goods"])
    }

    @Test
    fun hiddenQuestionsAreNeitherRequiredNorSent() {
        val form = form(field("type", Input.Line, "box"), field("temp", Input.Decimal, "-18") { it["type"] == "refrigerated" })
        assertEquals("""{"type":"box"}""", form.json().toString())
        form["type"] = "refrigerated"
        assertEquals("""{"type":"refrigerated","temp":-18.0}""", form.json().toString())
    }

    @Test
    fun emptiedFieldsAreClearedOnlyWhenEditing() {
        val form = form(field("note", Input.Line, required = false))
        assertEquals("{}", form.json().toString())
        assertEquals("""{"note":null}""", form.json(clearing = true).toString())
    }

    @Test
    fun driverIsOfferedTheNextStepOnly() {
        assertEquals(listOf("collected"), nextReport("awaiting_collection", true))
        assertEquals(listOf("at_destination", "at_border"), nextReport("in_transit", true))
        assertEquals(listOf("at_destination"), nextReport("in_transit", false))
        assertEquals(listOf("delivered"), nextReport("at_destination", false))
        for (status in listOf("contract_accepted", "delivered", "awaiting_documentation", "completed", "cancelled")) assertEquals(emptyList(), nextReport(status, true))
    }

    @Test
    fun axisStepsAreRound() {
        assertEquals(listOf(0.0, 500.0, 1000.0, 1500.0, 2000.0), ticks(0.0, 1750.0))
        assertEquals(listOf(-200.0, 0.0, 200.0, 400.0), ticks(-150.0, 380.0))
        assertEquals(1, ticks(0.0, 0.0).distinct().size)
    }
}
