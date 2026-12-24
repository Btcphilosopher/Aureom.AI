package com.polskitechnologies.freight.localisation

import androidx.compose.runtime.Composable
import androidx.compose.runtime.ProvidedValue
import androidx.compose.runtime.staticCompositionLocalOf
import java.util.Locale

private val LocalTag = staticCompositionLocalOf { "pl" }

@Composable
internal actual fun provideLocale(tag: String): ProvidedValue<*> {
    if (Locale.getDefault().language != tag) Locale.setDefault(Locale.forLanguageTag(tag))
    return LocalTag provides tag
}
