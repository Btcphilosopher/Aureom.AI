package com.polskitechnologies.freight.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.Composable
import androidx.compose.runtime.Stable
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import com.polskitechnologies.freight.core.Format
import com.polskitechnologies.freight.localisation.LocalFormat
import com.polskitechnologies.freight.localisation.Res
import com.polskitechnologies.freight.localisation.cancel
import com.polskitechnologies.freight.localisation.date_hint
import com.polskitechnologies.freight.localisation.fix_fields
import com.polskitechnologies.freight.localisation.not_a_date
import com.polskitechnologies.freight.localisation.not_a_number
import com.polskitechnologies.freight.localisation.not_a_time
import com.polskitechnologies.freight.localisation.optional
import com.polskitechnologies.freight.localisation.required
import com.polskitechnologies.freight.localisation.time_hint
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import org.jetbrains.compose.resources.StringResource

enum class Input { Line, Block, Secret, Whole, Decimal, Moment, Day, List, Pick, Many, Flag }

/**
 * One question of a form. [name] is the field's name in the API, so that the server's objections
 * appear next to the right input.
 */
class Field(
    val name: String,
    val label: StringResource,
    val input: Input = Input.Line,
    val initial: String = "",
    val options: List<Option> = emptyList(),
    val required: Boolean = true,
    val hint: String? = null,
    val shownWhen: (Map<String, String>) -> Boolean = { true },
)

/** What has been entered so far. Values are kept as typed and turned into JSON when the form is sent. */
@Stable
class FormState(private val fields: List<Field>, private val format: () -> Format) {
    val values = mutableStateMapOf<String, String>().apply { fields.forEach { put(it.name, if (it.input == Input.Day && it.initial.isNotEmpty()) format().dayInput(it.initial) else it.initial) } }
    val errors = mutableStateMapOf<String, StringResource>()

    fun visible() = fields.filter { it.shownWhen(values) }

    operator fun set(name: String, value: String) {
        values[name] = value
        errors.remove(name)
    }

    /** The request body, or null when something is missing or unreadable. [clearing] sends emptied fields as null. */
    fun json(clearing: Boolean = false): JsonObject? {
        errors.clear()
        val body = mutableMapOf<String, JsonElement>()
        for (field in visible()) {
            val text = values.getValue(field.name).trim()
            if (text.isEmpty() && field.input !in setOf(Input.Many, Input.List, Input.Flag)) {
                if (field.required) errors[field.name] = Res.string.required else if (clearing) body[field.name] = JsonNull
                continue
            }
            val number = if (field.input == Input.Whole || field.input == Input.Decimal) format().parse(text) else null
            body[field.name] = when (field.input) {
                Input.Whole -> if (number != null && number % 1 == 0.0) JsonPrimitive(number.toLong()) else null
                Input.Decimal -> number?.let { JsonPrimitive(it) }
                Input.Moment -> format().instantFromInput(text)?.let { JsonPrimitive(it) }
                Input.Day -> format().dayFromInput(text)?.let { JsonPrimitive(it) }
                Input.Many, Input.List -> JsonArray(text.split(',').map { it.trim() }.filter { it.isNotEmpty() }.map { JsonPrimitive(it) })
                Input.Flag -> JsonPrimitive(text == "true")
                Input.Secret -> JsonPrimitive(values.getValue(field.name))
                Input.Line, Input.Block, Input.Pick -> JsonPrimitive(text)
            } ?: run {
                errors[field.name] = when (field.input) {
                    Input.Moment -> Res.string.not_a_time
                    Input.Day -> Res.string.not_a_date
                    else -> Res.string.not_a_number
                }
                continue
            }
        }
        return if (errors.isEmpty()) JsonObject(body) else null
    }
}

@Composable
fun rememberForm(vararg keys: Any?, fields: List<Field>): FormState {
    val format = rememberUpdatedState(LocalFormat.current)
    return remember(*keys) { FormState(fields) { format.value } }
}

private val Wide = setOf(Input.Block, Input.Many, Input.Flag)

@Composable
fun FormFields(form: FormState, action: Action? = null, columns: Int = if (LocalCompact.current) 1 else 2) {
    val rows = mutableListOf<List<Field>>()
    for (field in form.visible()) {
        val last = rows.lastOrNull()
        if (field.input !in Wide && last != null && last.size < columns && last.none { it.input in Wide }) rows[rows.lastIndex] = last + field else rows += listOf(field)
    }
    Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
        for (row in rows) Row(horizontalArrangement = Arrangement.spacedBy(14.dp)) {
            for (field in row) FormField(form, field, action?.problem?.fields?.get(field.name), Modifier.weight(1f))
            if (row.first().input !in Wide) repeat(columns - row.size) { Spacer(Modifier.weight(1f)) }
        }
    }
}

@Composable
private fun FormField(form: FormState, field: Field, refused: String?, modifier: Modifier) {
    val label = tr(field.label) + if (field.required || field.input in setOf(Input.Flag, Input.Many)) "" else " (${tr(Res.string.optional)})"
    val value = form.values.getValue(field.name)
    val error = form.errors[field.name]?.let { tr(it) } ?: refused
    when (field.input) {
        Input.Pick -> Select(label, field.options, value, modifier, error, optional = !field.required) { form[field.name] = it }
        Input.Many -> Many(label, field.options, value.split(',').filter { it.isNotEmpty() }.toSet(), modifier) { form[field.name] = it.joinToString(",") }
        Input.Flag -> Check(label, value == "true", modifier) { form[field.name] = it.toString() }
        else -> TextInput(
            label, value, modifier, error,
            hint = field.hint ?: when (field.input) {
                Input.Moment -> tr(Res.string.time_hint)
                Input.Day -> tr(Res.string.date_hint)
                else -> null
            },
            secret = field.input == Input.Secret,
            lines = if (field.input == Input.Block) 3 else 1,
            keyboard = if (field.input == Input.Whole || field.input == Input.Decimal) KeyboardType.Decimal else KeyboardType.Text,
        ) { form[field.name] = it }
    }
}

@Composable
fun Popup(title: String, onDismiss: () -> Unit, wide: Boolean = true, content: @Composable () -> Unit) {
    Dialog(onDismiss, DialogProperties(usePlatformDefaultWidth = false)) {
        Column(
            Modifier.padding(if (LocalCompact.current) 10.dp else 32.dp).widthIn(max = if (wide) 760.dp else 460.dp).fillMaxWidth().background(Color.White, Corner)
                .verticalScroll(rememberScrollState()).padding(if (LocalCompact.current) 18.dp else 26.dp),
            Arrangement.spacedBy(16.dp),
        ) {
            Words(title, style = Type.Title)
            content()
        }
    }
}

/** A form in a dialog. It closes itself once [onSubmit] succeeds. */
@Composable
fun FormDialog(
    title: String,
    submit: String,
    fields: List<Field>,
    onDismiss: () -> Unit,
    note: String? = null,
    clearing: Boolean = false,
    danger: Boolean = false,
    onSubmit: suspend (JsonObject) -> Unit,
) {
    val form = rememberForm(fields = fields)
    val action = rememberAction()
    Popup(title, { if (!action.busy) onDismiss() }, wide = fields.size > 4) {
        if (note != null) Words(note, color = Palette.Steel)
        FormFields(form, action, columns = if (LocalCompact.current || fields.size <= 4) 1 else 2)
        // The field in question may have scrolled out of sight.
        if (form.errors.isNotEmpty()) Remark(tr(Res.string.fix_fields, form.visible().filter { it.name in form.errors }.map { tr(it.label) }.joinToString()), alert = true)
        Refusal(action)
        Row(Modifier.fillMaxWidth(), Arrangement.spacedBy(8.dp)) {
            ActionButton(submit, if (danger) Look.Danger else Look.Primary, action.busy) {
                form.json(clearing)?.let { body ->
                    action.run {
                        onSubmit(body)
                        onDismiss()
                    }
                }
            }
            ActionButton(tr(Res.string.cancel), enabled = !action.busy, onClick = onDismiss)
        }
    }
}
