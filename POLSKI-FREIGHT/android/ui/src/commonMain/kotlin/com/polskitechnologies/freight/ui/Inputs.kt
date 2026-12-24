package com.polskitechnologies.freight.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsFocusedAsState
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Checkbox
import androidx.compose.material3.CheckboxDefaults
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.LocalTextStyle
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.error
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.unit.dp
import com.polskitechnologies.freight.core.Language
import com.polskitechnologies.freight.localisation.LocalFormat
import com.polskitechnologies.freight.localisation.Res
import com.polskitechnologies.freight.localisation.any
import com.polskitechnologies.freight.localisation.choose
import com.polskitechnologies.freight.localisation.code
import com.polskitechnologies.freight.localisation.nothing_found
import com.polskitechnologies.freight.localisation.search

/** A label with its input below, and what is wrong with the input under that. */
@Composable
private fun Labelled(label: String, error: String?, hint: String?, modifier: Modifier, input: @Composable () -> Unit) = Column(modifier, Arrangement.spacedBy(4.dp)) {
    Words(label, style = Type.Small, color = Palette.Graphite)
    input()
    if (error != null) Words(error, style = Type.Small, color = Palette.Red) else if (hint != null) Words(hint, style = Type.Small)
}

private fun Modifier.frame(focused: Boolean, wrong: Boolean) =
    background(Color.White, Corner).border(if (focused) 2.dp else 1.dp, if (wrong) Palette.Red else if (focused) Palette.Blue else Palette.Outline, Corner)

@Composable
fun TextInput(
    label: String,
    value: String,
    modifier: Modifier = Modifier,
    error: String? = null,
    hint: String? = null,
    secret: Boolean = false,
    lines: Int = 1,
    keyboard: KeyboardType = KeyboardType.Text,
    onDone: (() -> Unit)? = null,
    onChange: (String) -> Unit,
) {
    val pointer = remember { MutableInteractionSource() }
    val focused by pointer.collectIsFocusedAsState()
    Labelled(label, error, hint, modifier) {
        BasicTextField(
            value, onChange,
            Modifier.fillMaxWidth().semantics {
                contentDescription = label
                if (error != null) error(error)
            },
            textStyle = LocalTextStyle.current.merge(Type.Body),
            singleLine = lines == 1,
            minLines = lines,
            visualTransformation = if (secret) PasswordVisualTransformation() else VisualTransformation.None,
            keyboardOptions = KeyboardOptions(keyboardType = if (secret) KeyboardType.Password else keyboard, imeAction = if (onDone != null) ImeAction.Done else ImeAction.Default),
            keyboardActions = KeyboardActions(onDone = { onDone?.invoke() }),
            interactionSource = pointer,
            cursorBrush = SolidColor(Palette.Navy),
            decorationBox = { field -> Box(Modifier.frame(focused, error != null).heightIn(min = 40.dp).padding(horizontal = 11.dp, vertical = 9.dp), Alignment.CenterStart) { field() } },
        )
    }
}

class Option(val value: String, val label: String)

/** The codes of a group as choices, in the reader's language. */
@Composable
fun options(group: String, codes: Iterable<String>) = codes.map { Option(it, code(group, it)) }

@Composable
fun Select(label: String, options: List<Option>, value: String, modifier: Modifier = Modifier, error: String? = null, optional: Boolean = false, onChange: (String) -> Unit) {
    var open by remember { mutableStateOf(false) }
    var query by remember { mutableStateOf("") }
    val chosen = options.firstOrNull { it.value == value }
    Labelled(label, error, null, modifier) {
        Box {
            Row(
                Modifier.fillMaxWidth().frame(open, error != null).clickable(role = Role.DropdownList) { open = true }
                    .semantics(mergeDescendants = true) { contentDescription = label }.heightIn(min = 40.dp).padding(horizontal = 11.dp, vertical = 9.dp),
                Arrangement.SpaceBetween, Alignment.CenterVertically,
            ) {
                Words(chosen?.label ?: tr(if (optional) Res.string.any else Res.string.choose), Modifier.weight(1f), color = if (chosen == null) Palette.Steel else Palette.Graphite, maxLines = 1)
                GlyphIcon(Glyph.Down, Palette.Steel)
            }
            DropdownMenu(open, { open = false; query = "" }, Modifier.widthIn(min = 220.dp, max = 420.dp), containerColor = Color.White, shape = Corner, border = BorderStroke(1.dp, Palette.Line)) {
                val long = options.size > 12
                if (long) TextInput(tr(Res.string.search), query, Modifier.padding(horizontal = 12.dp, vertical = 6.dp)) { query = it }
                val found = options.filter { query.isBlank() || it.label.contains(query.trim(), ignoreCase = true) }.take(if (long) 40 else options.size)
                val pick = { picked: String ->
                    onChange(picked)
                    open = false
                    query = ""
                }
                if (optional && query.isBlank()) DropdownMenuItem({ Words(tr(Res.string.any), color = Palette.Steel) }, { pick("") })
                for (option in found) DropdownMenuItem({ Words(option.label, style = if (option.value == value) Type.Strong else Type.Body) }, { pick(option.value) })
                if (found.isEmpty()) Words(tr(Res.string.nothing_found), Modifier.padding(12.dp), color = Palette.Steel)
            }
        }
    }
}

@Composable
fun Check(label: String, value: Boolean, modifier: Modifier = Modifier, onChange: (Boolean) -> Unit) =
    Row(modifier.toggleable(value, role = Role.Checkbox, onValueChange = onChange).padding(vertical = 6.dp, horizontal = 2.dp), Arrangement.spacedBy(9.dp), Alignment.CenterVertically) {
        Checkbox(value, null, colors = CheckboxDefaults.colors(checkedColor = Palette.Navy, uncheckedColor = Palette.Outline))
        Words(label)
    }

/** Several of a few choices. */
@Composable
fun Many(label: String, options: List<Option>, chosen: Set<String>, modifier: Modifier = Modifier, onChange: (Set<String>) -> Unit) = Labelled(label, null, null, modifier) {
    FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        for (option in options) {
            val on = option.value in chosen
            Words(
                option.label,
                Modifier.background(if (on) Palette.Navy else Color.White, Corner).border(1.dp, if (on) Palette.Navy else Palette.Outline, Corner)
                    .toggleable(on, role = Role.Checkbox) { onChange(if (it) chosen + option.value else chosen - option.value) }.padding(horizontal = 10.dp, vertical = 7.dp),
                color = if (on) Color.White else Palette.Graphite,
            )
        }
    }
}

/** One of two or three choices, all visible. */
@Composable
fun Switcher(options: List<Option>, value: String, modifier: Modifier = Modifier, onChange: (String) -> Unit) = Row(modifier.border(1.dp, Palette.Outline, Corner)) {
    for (option in options) {
        val on = option.value == value
        Words(
            option.label,
            Modifier.background(if (on) Palette.Navy else Color.Transparent, Corner).selectable(on, role = Role.RadioButton) { onChange(option.value) }.padding(horizontal = 13.dp, vertical = 8.dp),
            if (on) Type.Strong else Type.Body, if (on) Color.White else Palette.Graphite,
        )
    }
}

/** Every place on the platform, named in the reader's language. */
@Composable
fun placeOptions(): List<Option> {
    val language = LocalFormat.current.language
    val places = LocalApp.current.places
    return remember(places, language) {
        places.map { Option(it.id, (if (language == Language.Polish) it.namePl else it.nameEn) + ", " + it.country) }
    }
}
