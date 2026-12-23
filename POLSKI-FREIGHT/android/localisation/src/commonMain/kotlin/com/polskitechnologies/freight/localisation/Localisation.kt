package com.polskitechnologies.freight.localisation

import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.ProvidedValue
import androidx.compose.runtime.key
import androidx.compose.runtime.remember
import androidx.compose.runtime.staticCompositionLocalOf
import com.polskitechnologies.freight.core.Format
import com.polskitechnologies.freight.core.Language
import org.jetbrains.compose.resources.stringResource

/** Makes the platform look strings up in the language chosen in the application instead of the system's. */
@Composable
internal expect fun provideLocale(tag: String): ProvidedValue<*>

val LocalFormat = staticCompositionLocalOf<Format> { error("No language chosen") }

@Composable
fun Localised(language: Language, content: @Composable () -> Unit) {
    CompositionLocalProvider(provideLocale(language.tag), LocalFormat provides remember(language) { Format(language) }) {
        key(language) { content() }
    }
}

/** The name of a code the server uses, e.g. `code("status", "in_transit")`. Codes newer than this version show as they are. */
@Composable
fun code(group: String, value: String?): String {
    if (value == null) return ""
    return Res.allStringResources["code_${group}_$value"]?.let { stringResource(it) } ?: value
}
