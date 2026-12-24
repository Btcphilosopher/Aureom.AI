package com.polskitechnologies.freight.ui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.hoverable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsHoveredAsState
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.LocalTextStyle
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.compositionLocalOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.layout.Layout
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Constraints
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import com.polskitechnologies.freight.localisation.LocalFormat
import com.polskitechnologies.freight.localisation.Res
import com.polskitechnologies.freight.localisation.cancel
import com.polskitechnologies.freight.localisation.nothing_found
import com.polskitechnologies.freight.localisation.offline_kept
import com.polskitechnologies.freight.localisation.retry
import kotlin.time.Instant
import org.jetbrains.compose.resources.StringResource
import org.jetbrains.compose.resources.stringResource

val Corner = RoundedCornerShape(3.dp)

@Composable
fun tr(text: StringResource, vararg values: Any) = stringResource(text, *values)

@Composable
fun Words(text: String, modifier: Modifier = Modifier, style: TextStyle = Type.Body, color: Color = style.color, align: TextAlign? = null, maxLines: Int = Int.MAX_VALUE) =
    Text(text, modifier, style = LocalTextStyle.current.merge(style), color = color, textAlign = align, maxLines = maxLines, overflow = TextOverflow.Ellipsis)

/** A screen that scrolls as a whole, with its title and main actions on top. */
@Composable
fun Page(title: String, note: String? = null, actions: @Composable RowScope.() -> Unit = {}, content: @Composable ColumnScope.() -> Unit) {
    val edge = if (LocalCompact.current) 16.dp else 28.dp
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = edge, vertical = 20.dp), Arrangement.spacedBy(20.dp)) {
        PageTitle(title, note, actions)
        content()
    }
}

@Composable
fun PageTitle(title: String, note: String? = null, actions: @Composable RowScope.() -> Unit = {}) {
    FlowRow(Modifier.fillMaxWidth(), Arrangement.SpaceBetween, Arrangement.spacedBy(8.dp)) {
        Column(Modifier.padding(end = 16.dp)) {
            Words(title, Modifier.semantics { heading() }, Type.Title)
            if (note != null) Words(note, style = Type.Small)
        }
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), content = { actions() })
    }
}

@Composable
fun Section(title: String, modifier: Modifier = Modifier, actions: @Composable RowScope.() -> Unit = {}, content: @Composable ColumnScope.() -> Unit) {
    Column(modifier.fillMaxWidth(), Arrangement.spacedBy(10.dp)) {
        FlowRow(Modifier.fillMaxWidth(), Arrangement.SpaceBetween, Arrangement.spacedBy(6.dp), itemVerticalAlignment = Alignment.CenterVertically) {
            Words(title, Modifier.semantics { heading() }.padding(end = 12.dp), Type.Heading)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), content = { actions() })
        }
        content()
    }
}

/** Two columns on wide screens, one below the other on phones. */
@Composable
fun Split(first: Float = 1f, second: Float = 1f, left: @Composable ColumnScope.() -> Unit, right: @Composable ColumnScope.() -> Unit) {
    if (LocalCompact.current) Column(Modifier.fillMaxWidth(), Arrangement.spacedBy(24.dp)) {
        left()
        right()
    } else Row(Modifier.fillMaxWidth(), Arrangement.spacedBy(36.dp)) {
        Column(Modifier.weight(first), Arrangement.spacedBy(24.dp), content = left)
        Column(Modifier.weight(second), Arrangement.spacedBy(24.dp), content = right)
    }
}

enum class Look { Primary, Plain, Danger }

@Composable
fun ActionButton(text: String, look: Look = Look.Plain, busy: Boolean = false, enabled: Boolean = true, modifier: Modifier = Modifier, onClick: () -> Unit) {
    val (background, ink) = when (look) {
        Look.Primary -> Palette.Navy to Color.White
        Look.Plain -> Palette.Surface to Palette.Navy
        Look.Danger -> Palette.RedWash to Palette.Red
    }
    Button(
        onClick, modifier.heightIn(min = 38.dp), enabled && !busy, Corner,
        ButtonDefaults.buttonColors(background, ink, Palette.Surface, Palette.Outline),
        contentPadding = PaddingValues(horizontal = 14.dp, vertical = 8.dp),
    ) {
        if (busy) {
            CircularProgressIndicator(Modifier.size(14.dp), ink, 2.dp)
            Spacer(Modifier.width(8.dp))
        }
        Words(text, style = Type.Strong, color = if (enabled && !busy) ink else Palette.Outline)
    }
}

@Composable
fun LinkText(text: String, modifier: Modifier = Modifier, color: Color = Palette.Blue, onClick: () -> Unit) =
    Words(text, modifier.clip(Corner).clickable(role = Role.Button, onClick = onClick).padding(vertical = 6.dp), Type.Strong, color)

enum class Tone(val ink: Color, val wash: Color) {
    Neutral(Palette.Graphite, Palette.Surface),
    Active(Color(0xFF2C5073), Palette.BlueWash),
    Done(Color.White, Palette.Steel),
    Alert(Palette.Red, Palette.RedWash),
}

@Composable
fun Tag(text: String, tone: Tone = Tone.Neutral) =
    Words(text, Modifier.background(tone.wash, Corner).padding(horizontal = 7.dp, vertical = 2.dp), Type.Small, tone.ink, maxLines = 1)

/** A remark the reader needs, set apart from the content. */
@Composable
fun Remark(text: String, alert: Boolean = false) =
    Words(text, Modifier.fillMaxWidth().background(if (alert) Palette.RedWash else Palette.Surface, Corner).padding(12.dp, 9.dp), color = if (alert) Palette.Red else Palette.Graphite)

@Composable
fun Rule() = HorizontalDivider(color = Palette.Line)

@Composable
fun Facts(vararg facts: Pair<String, String?>) {
    Column {
        for ((label, value) in facts) if (!value.isNullOrBlank()) Fact(label) { Words(value, style = Type.Strong, align = TextAlign.End) }
    }
}

@Composable
fun Fact(label: String, value: @Composable () -> Unit) {
    // The value takes what it needs, up to two thirds; the label has the rest.
    Layout({
        Words(label, color = Palette.Steel)
        Box { value() }
    }, Modifier.fillMaxWidth().padding(vertical = 6.dp)) { (name, content), limits ->
        val gap = 16.dp.roundToPx()
        val right = content.measure(Constraints(maxWidth = limits.maxWidth * 2 / 3))
        val left = name.measure(Constraints(maxWidth = (limits.maxWidth - right.width - gap).coerceAtLeast(0)))
        layout(limits.maxWidth, maxOf(left.height, right.height)) {
            left.place(0, 0)
            right.place(limits.maxWidth - right.width, 0)
        }
    }
    Rule()
}

/** A headline number with its label. */
@Composable
fun Figure(label: String, value: String, modifier: Modifier = Modifier, alert: Boolean = false) = Column(modifier) {
    Words(label, style = Type.Small)
    Words(value, style = Type.Figure, color = if (alert) Palette.Red else Palette.Navy)
}

@Composable
fun Figures(vararg figures: Pair<String, String>) = FlowRow(Modifier.fillMaxWidth(), Arrangement.spacedBy(36.dp), Arrangement.spacedBy(14.dp)) {
    for ((label, value) in figures) Figure(label, value)
}

class Col<T>(val title: String, val weight: Float = 1f, val end: Boolean = false, val cell: @Composable (T) -> Unit)

fun <T> textCol(title: String, weight: Float = 1f, end: Boolean = false, value: @Composable (T) -> String) =
    Col<T>(title, weight, end) { Words(value(it), align = if (end) TextAlign.End else null) }

/** Two lines in a cell: what it is, and what else to know about it. */
@Composable
fun Stacked(main: String, more: String?) = Column(horizontalAlignment = if (LocalValueCell.current) Alignment.End else Alignment.Start) {
    Words(main, style = Type.Strong)
    if (!more.isNullOrBlank()) Words(more, style = Type.Small)
}

/** Inside the right-hand side of a labelled line, where values line up at the end. */
private val LocalValueCell = compositionLocalOf { false }

/** Rows and columns; on a phone every row becomes a block with labelled lines. */
@Composable
fun <T> Table(rows: List<T>, vararg columns: Col<T>, empty: String = tr(Res.string.nothing_found), onClick: ((T) -> Unit)? = null) {
    if (rows.isEmpty()) {
        Words(empty, Modifier.padding(vertical = 12.dp), color = Palette.Steel)
        return
    }
    val compact = LocalCompact.current
    Column(Modifier.fillMaxWidth()) {
        if (!compact) {
            Row(Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 7.dp), Arrangement.spacedBy(20.dp)) {
                for (column in columns) Words(column.title, Modifier.weight(column.weight), Type.Small, align = if (column.end) TextAlign.End else null)
            }
            HorizontalDivider(color = Palette.Outline)
        }
        for (row in rows) {
            val pointer = remember { MutableInteractionSource() }
            val hovered by pointer.collectIsHoveredAsState()
            val base = if (onClick == null) Modifier else Modifier.hoverable(pointer).background(if (hovered) Palette.Surface else Color.Transparent).clickable { onClick(row) }
            if (compact) Column(base.fillMaxWidth().padding(vertical = 10.dp), Arrangement.spacedBy(4.dp)) {
                columns.first().cell(row)
                for (column in columns.drop(1)) Row(Modifier.fillMaxWidth(), Arrangement.SpaceBetween) {
                    Words(column.title, Modifier.padding(end = 16.dp), Type.Small)
                    CompositionLocalProvider(LocalValueCell provides true) { column.cell(row) }
                }
            } else Row(base.fillMaxWidth().heightIn(min = 42.dp).padding(horizontal = 8.dp, vertical = 8.dp), Arrangement.spacedBy(20.dp), Alignment.CenterVertically) {
                for (column in columns) Box(Modifier.weight(column.weight), if (column.end) Alignment.CenterEnd else Alignment.CenterStart) { column.cell(row) }
            }
            Rule()
        }
    }
}

@Composable
fun <T> Tabs(options: List<Pair<T, String>>, selected: T, onSelect: (T) -> Unit) {
    Column {
        Row(Modifier.horizontalScroll(rememberScrollState()).selectableGroup(), Arrangement.spacedBy(8.dp)) {
            for ((value, label) in options) {
                val chosen = value == selected
                Column(Modifier.width(IntrinsicSize.Max).selectable(chosen, role = Role.Tab) { onSelect(value) }) {
                    Words(label, Modifier.padding(horizontal = 8.dp, vertical = 10.dp), if (chosen) Type.Strong else Type.Body, if (chosen) Palette.Navy else Palette.Steel, maxLines = 1)
                    Box(Modifier.fillMaxWidth().height(3.dp).background(if (chosen) Palette.Navy else Color.Transparent))
                }
            }
        }
        Rule()
    }
}

/** Shows [load]'s value, its failure, or that it is on its way, and says when the data is not current. */
@Composable
fun <T> Loaded(load: Load<T>, content: @Composable (T) -> Unit) {
    val value = load.value
    val problem = load.problem
    val savedAt = load.savedAt
    if (problem != null) Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Remark(problem.text(), alert = true)
        ActionButton(tr(Res.string.retry), onClick = load::reload)
    } else if (savedAt != null) {
        Remark(tr(Res.string.offline_kept, LocalFormat.current.dateTime(Instant.fromEpochMilliseconds(savedAt).toString())), alert = true)
    }
    if (value != null) content(value) else if (problem == null) Box(Modifier.fillMaxWidth().padding(32.dp), Alignment.Center) {
        CircularProgressIndicator(Modifier.size(26.dp), Palette.Navy, 2.5.dp)
    }
}

@Composable
fun Refusal(action: Action) {
    action.problem?.let { Remark(it.text(), alert = true) }
}

/** Asks before something that cannot simply be undone. */
@Composable
fun Confirm(question: String, explanation: String?, answer: String, action: Action, danger: Boolean = false, onDismiss: () -> Unit, onConfirm: () -> Unit) {
    AlertDialog(
        onDismissRequest = { if (!action.busy) onDismiss() },
        confirmButton = { ActionButton(answer, if (danger) Look.Danger else Look.Primary, action.busy, onClick = onConfirm) },
        dismissButton = { ActionButton(tr(Res.string.cancel), enabled = !action.busy, onClick = onDismiss) },
        title = { Words(question, style = Type.Heading) },
        text = {
            Column(Modifier.widthIn(max = 420.dp), Arrangement.spacedBy(10.dp)) {
                if (explanation != null) Words(explanation)
                Refusal(action)
            }
        },
        shape = Corner,
        containerColor = Color.White,
    )
}

/** A share between 0 and 1 as a bar. */
@Composable
fun Meter(share: Double, modifier: Modifier = Modifier, color: Color = Palette.SeriesA, height: Dp = 6.dp) {
    Canvas(modifier.padding(top = 3.dp).fillMaxWidth().height(height)) {
        val y = size.height / 2
        val inset = y
        drawLine(Palette.BlueWash, Offset(inset, y), Offset(size.width - inset, y), size.height, StrokeCap.Round)
        if (share > 0) drawLine(color, Offset(inset, y), Offset(inset + (size.width - 2 * inset) * share.coerceAtMost(1.0).toFloat(), y), size.height, StrokeCap.Round)
    }
}

enum class Glyph { Menu, Back, Close, Down }

@Composable
fun GlyphIcon(glyph: Glyph, color: Color, modifier: Modifier = Modifier) = Canvas(modifier.size(18.dp)) {
    val u = size.width / 18
    fun line(x1: Float, y1: Float, x2: Float, y2: Float) = drawLine(color, Offset(x1 * u, y1 * u), Offset(x2 * u, y2 * u), 1.8f * u, StrokeCap.Round)
    when (glyph) {
        Glyph.Menu -> for (y in listOf(4f, 9f, 14f)) line(2f, y, 16f, y)
        Glyph.Back -> { line(3f, 9f, 15f, 9f); line(3f, 9f, 8f, 4f); line(3f, 9f, 8f, 14f) }
        Glyph.Close -> { line(4f, 4f, 14f, 14f); line(14f, 4f, 4f, 14f) }
        Glyph.Down -> { line(4f, 7f, 9f, 12f); line(9f, 12f, 14f, 7f) }
    }
}
