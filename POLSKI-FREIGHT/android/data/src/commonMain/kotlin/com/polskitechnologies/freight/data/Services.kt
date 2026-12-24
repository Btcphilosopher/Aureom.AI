package com.polskitechnologies.freight.data

import androidx.room.RoomDatabase
import androidx.sqlite.driver.bundled.BundledSQLiteDriver
import com.polskitechnologies.freight.core.Problem
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.IO
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.launch

/** What the application needs for its whole life. Created once by the platform's entry point. */
class Services(store: SessionStore, database: RoomDatabase.Builder<FreightDatabase>, defaultServer: String) {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    val api = Api(store, defaultServer)
    val repository = Repository(
        api,
        database
            .setDriver(BundledSQLiteDriver())
            .setQueryCoroutineContext(Dispatchers.IO)
            // Everything stored can be fetched again, except queued reports, which live for hours at most.
            .fallbackToDestructiveMigration(dropAllTables = true)
            .build()
            .dao(),
    )
    val realtime = Realtime(api, scope)

    init {
        // Reports made offline go out as soon as the server answers again.
        scope.launch {
            repository.waiting.collectLatest { waiting ->
                while (waiting.isNotEmpty() && api.session.value.tokens != null) {
                    try {
                        repository.flush()
                    } catch (_: Problem) {
                        // Tried again below.
                    }
                    delay(20_000)
                }
            }
        }
    }
}
