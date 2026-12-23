package com.polskitechnologies.freight.ui

import androidx.compose.runtime.Composable

/** Desktops have no system-wide back gesture; the button in the page header does the same. */
@Composable
actual fun OnBack(enabled: Boolean, action: () -> Unit) = Unit
