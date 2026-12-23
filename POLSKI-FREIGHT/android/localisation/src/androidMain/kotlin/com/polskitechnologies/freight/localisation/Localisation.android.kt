package com.polskitechnologies.freight.localisation

import android.content.res.Configuration
import androidx.compose.runtime.Composable
import androidx.compose.runtime.ProvidedValue
import androidx.compose.runtime.remember
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import java.util.Locale

@Composable
@Suppress("DEPRECATION") // The resource library reads the locale from the context's configuration.
internal actual fun provideLocale(tag: String): ProvidedValue<*> {
    val current = LocalConfiguration.current
    val resources = LocalContext.current.resources
    val configuration = remember(tag, current) {
        val locale = Locale.forLanguageTag(tag)
        Locale.setDefault(locale)
        Configuration(current).apply { setLocale(locale) }.also { resources.updateConfiguration(it, resources.displayMetrics) }
    }
    return LocalConfiguration provides configuration
}
