package com.polskitechnologies.freight.ui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.Stable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.runtime.staticCompositionLocalOf
import com.polskitechnologies.freight.core.Language
import com.polskitechnologies.freight.core.Problem
import com.polskitechnologies.freight.data.Fetched
import com.polskitechnologies.freight.data.Repository
import com.polskitechnologies.freight.data.Services
import com.polskitechnologies.freight.domain.Place
import com.polskitechnologies.freight.domain.Profile
import com.polskitechnologies.freight.localisation.LocalFormat
import com.polskitechnologies.freight.localisation.Res
import com.polskitechnologies.freight.localisation.error_internal
import com.polskitechnologies.freight.localisation.offline_title
import com.polskitechnologies.freight.maps.Tiles
import com.polskitechnologies.freight.navigation.Navigator
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.stringResource

class PickedFile(val name: String, val content: ByteArray)

/** What only the operating system can do. */
interface Platform {
    /** The language chosen on this device, or null before the first choice. */
    var language: Language?

    /** Hands a file to the system's viewer. */
    fun open(name: String, mediaType: String, content: ByteArray)

    suspend fun pickFile(): PickedFile?

    /** Shows a place in the person's navigation application. */
    fun navigateTo(lat: Double, lon: Double)
}

/** The signed-in application, available to every screen. */
@Stable
class App(
    val services: Services,
    val platform: Platform,
    val me: Profile,
    val places: List<Place>,
    val tiles: Tiles?,
    val navigator: Navigator,
    val say: (String) -> Unit,
    val reloadProfile: suspend () -> Unit,
) {
    val api get() = services.api
}

val LocalApp = staticCompositionLocalOf<App> { error("Not signed in") }

/** True on phones: tables turn into lists and the side menu into a drawer. */
val LocalCompact = staticCompositionLocalOf { false }

val Place.name: String
    @Composable get() = if (LocalFormat.current.language == Language.Polish) namePl else nameEn

@Composable
fun inLanguage(polish: String, english: String) = if (LocalFormat.current.language == Language.Polish) polish else english

@Composable
fun Problem.text(): String = when {
    offline -> stringResource(Res.string.offline_title)
    code == "internal_error" -> stringResource(Res.string.error_internal)
    else -> listOfNotNull(message, details).joinToString(" ")
}

/** The state of something read from the server. While it reloads, the previous [value] stays visible. */
@Stable
class Load<T>(private val again: () -> Unit) {
    var value by mutableStateOf<T?>(null)
        internal set
    var problem by mutableStateOf<Problem?>(null)
        internal set
    var savedAt by mutableStateOf<Long?>(null)
        internal set

    fun reload() = again()
}

/**
 * Reads from the server now, whenever a key changes, and whenever the company feed reports one of the
 * [live] event types.
 */
@Composable
fun <T> load(vararg keys: Any?, live: Set<String> = emptySet(), fetch: suspend Repository.() -> Fetched<T>): Load<T> {
    val app = LocalApp.current
    var turn by remember { mutableIntStateOf(0) }
    val state = remember(*keys) { Load<T> { turn++ } }
    LaunchedEffect(state, turn) {
        try {
            val fetched = app.services.repository.fetch()
            state.value = fetched.value
            state.savedAt = fetched.savedAt
            state.problem = null
        } catch (problem: Problem) {
            state.problem = problem
        }
    }
    if (live.isNotEmpty()) LaunchedEffect(live) {
        // "ready" follows every reconnection: events may have been missed in between.
        app.services.realtime.events.collect { if (it.type in live || it.type == "ready") turn++ }
    }
    return state
}

/** Something a person asked for. Runs once at a time and keeps the reason if it is refused. */
@Stable
class Action(private val scope: CoroutineScope) {
    var busy by mutableStateOf(false)
        private set
    var problem by mutableStateOf<Problem?>(null)

    fun run(block: suspend () -> Unit) {
        if (busy) return
        busy = true
        problem = null
        scope.launch {
            try {
                block()
            } catch (refused: Problem) {
                problem = refused
            } finally {
                busy = false
            }
        }
    }
}

@Composable
fun rememberAction(): Action {
    val scope = rememberCoroutineScope()
    return remember { Action(scope) }
}
