package ai.aureom.genii.recursive

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import java.util.Locale

fun percent(value: Double?): String = if (value == null) "–" else String.format(Locale.ROOT, "%.0f%%", 100 * value)

fun decimals(value: Double, digits: Int = 2): String = String.format(Locale.ROOT, "%.${digits}f", value)

fun signed(value: Double?): String = if (value == null) "–" else String.format(Locale.ROOT, "%+.3f", value)

fun count(value: Int): String = String.format(Locale.ROOT, "%,d", value)

fun compact(value: Int): String = if (value < 10_000) count(value) else String.format(Locale.ROOT, "%.1fK", value / 1000.0).replace(".0K", "K")

fun duration(seconds: Double): String = when {
    seconds < 60 -> String.format(Locale.ROOT, "%.0f s", seconds)
    seconds < 3600 -> "${(seconds / 60).toInt()} min ${(seconds % 60).toInt()} s"
    else -> "${(seconds / 3600).toInt()} h ${(seconds % 3600 / 60).toInt()} min"
}

/** A state as a symbol, a word and a colour, in this order of importance. */
data class Look(val symbol: String, val word: String, val color: Color)

@Composable
fun lookOf(state: String): Look = when (state) {
    "accepted", "solved", "verified", "pass", "finished", "resolved" -> Look("✓", state, palette.good)
    "rejected", "failed", "refuted", "fail", "failed approach" -> Look("✕", state, palette.critical)
    "uncertain", "unverified", "assumed", "inconclusive", "hypothesis", "open" -> Look("?", state, palette.warning)
    "running", "reasoning", "criticising", "improving", "verifying" -> Look("●", state, palette.accent)
    "pruned", "cancelled", "skipped", "stopped", "dismissed" -> Look("–", state, palette.quiet)
    else -> Look("○", state.replace('_', ' '), palette.quiet)
}

@Composable
fun StateMark(state: String, withWord: Boolean = true) {
    val look = lookOf(state)
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        Box(Modifier.size(16.dp).clip(CircleShape).background(look.color), contentAlignment = Alignment.Center) {
            val ink = if (look.color == palette.warning) Color(0xFF0B0B0B) else Color.White
            Text(look.symbol, color = ink, fontSize = 10.sp, lineHeight = 12.sp, fontWeight = FontWeight.Bold)
        }
        if (withWord) Text(look.word, style = MaterialTheme.typography.bodySmall, color = palette.text, maxLines = 1)
    }
}

@Composable
fun Panel(modifier: Modifier = Modifier, title: String? = null, note: String? = null, content: @Composable ColumnScope.() -> Unit) {
    val shape = RoundedCornerShape(8.dp)
    Column(modifier.clip(shape).background(palette.surface).border(1.dp, palette.grid, shape).padding(14.dp)) {
        if (title != null) {
            Row(verticalAlignment = Alignment.Bottom, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(title, style = MaterialTheme.typography.titleSmall)
                if (note != null) Quiet(note, maxLines = 1)
            }
            Gap(10)
        }
        content()
    }
}

@Composable
fun Gap(size: Int) = Box(Modifier.size(size.dp))

@Composable
fun Quiet(text: String, modifier: Modifier = Modifier, maxLines: Int = Int.MAX_VALUE) =
    Text(text, modifier, color = palette.quiet, style = MaterialTheme.typography.bodySmall, maxLines = maxLines, overflow = TextOverflow.Ellipsis)

@Composable
fun Section(title: String, content: @Composable ColumnScope.() -> Unit) {
    Column(Modifier.fillMaxWidth().padding(bottom = 16.dp)) {
        Text(title, style = MaterialTheme.typography.titleSmall)
        Gap(6)
        content()
    }
}

/** A name on the left, what is known about it on the right. */
@Composable
fun Entry(name: String, value: String, mono: Boolean = false) {
    Row(Modifier.fillMaxWidth().padding(vertical = 2.dp)) {
        Quiet(name, Modifier.width(112.dp))
        SelectionContainer(Modifier.weight(1f)) {
            Text(value, style = MaterialTheme.typography.bodySmall, fontFamily = if (mono) FontFamily.Monospace else null)
        }
    }
}

@Composable
fun Bullets(lines: List<String>) = lines.forEach { line ->
    Row(Modifier.padding(vertical = 2.dp)) {
        Quiet("•", Modifier.width(12.dp))
        SelectionContainer { Text(line, style = MaterialTheme.typography.bodySmall) }
    }
}

/** Text that a model or a program wrote. */
@Composable
fun Written(text: String, code: Boolean = false) {
    SelectionContainer {
        Text(
            text.trim(),
            Modifier.fillMaxWidth().clip(RoundedCornerShape(6.dp)).background(palette.raised).padding(10.dp),
            style = MaterialTheme.typography.bodySmall,
            fontFamily = if (code) FontFamily.Monospace else null,
        )
    }
}

@Composable
fun Figure(label: String, value: String, note: String? = null, share: Double? = null) {
    Column(Modifier.width(IntrinsicSize.Max)) {
        Quiet(label, maxLines = 1)
        Row(verticalAlignment = Alignment.Bottom, horizontalArrangement = Arrangement.spacedBy(5.dp)) {
            Text(value, fontSize = 20.sp, lineHeight = 26.sp, fontWeight = FontWeight.SemiBold, maxLines = 1)
            if (note != null) Quiet(note, Modifier.padding(bottom = 3.dp), maxLines = 1)
        }
        if (share != null) Meter(share, Modifier.padding(top = 3.dp))
    }
}

/** How much of a limit is used. The fill changes colour when little is left. */
@Composable
fun Meter(share: Double, modifier: Modifier = Modifier) {
    val color = if (share >= 1) palette.critical else if (share >= 0.8) palette.warning else palette.accent
    Box(modifier.fillMaxWidth().height(4.dp).clip(CircleShape).background(if (share >= 0.8) palette.grid else palette.track)) {
        Box(Modifier.fillMaxWidth(share.coerceIn(0.0, 1.0).toFloat()).height(4.dp).clip(CircleShape).background(color))
    }
}

@Composable
fun Tabs(names: List<String>, selected: Int, onSelect: (Int) -> Unit) {
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(2.dp)) {
        names.forEachIndexed { i, name ->
            val shape = RoundedCornerShape(6.dp)
            Text(
                name,
                Modifier.clip(shape).background(if (i == selected) palette.raised else Color.Transparent).clickable { onSelect(i) }
                    .padding(horizontal = 10.dp, vertical = 6.dp),
                color = if (i == selected) palette.text else palette.quiet,
                style = MaterialTheme.typography.labelLarge,
                maxLines = 1,
            )
        }
    }
}

/** Cells in columns of given shares. The first row is the head. */
@Composable
fun Table(head: List<String>, shares: List<Float>, rows: List<List<@Composable () -> Unit>>, onClick: ((Int) -> Unit)? = null, marked: Int? = null) {
    Column(Modifier.fillMaxWidth()) {
        Row(Modifier.padding(horizontal = 6.dp, vertical = 4.dp)) {
            head.forEachIndexed { i, name -> Quiet(name, Modifier.weight(shares[i]).padding(end = 6.dp), maxLines = 1) }
        }
        rows.forEachIndexed { r, cells ->
            Box(Modifier.fillMaxWidth().height(1.dp).background(palette.grid))
            Row(
                Modifier.fillMaxWidth().background(if (r == marked) palette.raised else Color.Transparent)
                    .then(if (onClick != null) Modifier.clickable { onClick(r) } else Modifier).padding(horizontal = 6.dp, vertical = 5.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                cells.forEachIndexed { i, cell -> Box(Modifier.weight(shares[i]).padding(end = 6.dp)) { cell() } }
            }
        }
    }
}

fun cell(text: String): @Composable () -> Unit =
    { Text(text, style = MaterialTheme.typography.bodySmall, maxLines = 1, overflow = TextOverflow.Ellipsis) }
