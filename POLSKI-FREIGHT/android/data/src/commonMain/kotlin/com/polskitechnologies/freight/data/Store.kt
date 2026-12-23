package com.polskitechnologies.freight.data

import androidx.room.ConstructedBy
import androidx.room.Dao
import androidx.room.Database
import androidx.room.Entity
import androidx.room.Insert
import androidx.room.OnConflictStrategy
import androidx.room.PrimaryKey
import androidx.room.Query
import androidx.room.RoomDatabase
import androidx.room.RoomDatabaseConstructor
import kotlinx.coroutines.flow.Flow

/** The last answer to a read, so that lists open without a connection. */
@Entity(tableName = "answers")
data class SavedAnswer(@PrimaryKey val request: String, val body: String, val savedAt: Long)

/** A status report made without a connection, waiting to be sent in order. */
@Entity(tableName = "reports")
data class PendingReport(@PrimaryKey(autoGenerate = true) val id: Long = 0, val shipmentId: String, val status: String, val reportedAt: String)

@Dao
interface FreightDao {
    @Query("SELECT * FROM answers WHERE request = :request")
    suspend fun answer(request: String): SavedAnswer?

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun keep(answer: SavedAnswer)

    @Insert
    suspend fun queue(report: PendingReport)

    @Query("SELECT * FROM reports ORDER BY id")
    fun waiting(): Flow<List<PendingReport>>

    @Query("SELECT * FROM reports ORDER BY id")
    suspend fun reports(): List<PendingReport>

    @Query("DELETE FROM reports WHERE id = :id")
    suspend fun sent(id: Long)

    @Query("DELETE FROM answers")
    suspend fun forgetAnswers()

    @Query("DELETE FROM reports")
    suspend fun forgetReports()
}

@Database(entities = [SavedAnswer::class, PendingReport::class], version = 1)
@ConstructedBy(FreightDatabaseConstructor::class)
abstract class FreightDatabase : RoomDatabase() {
    abstract fun dao(): FreightDao
}

@Suppress("NO_ACTUAL_FOR_EXPECT") // Room's compiler writes the actual objects.
expect object FreightDatabaseConstructor : RoomDatabaseConstructor<FreightDatabase> {
    override fun initialize(): FreightDatabase
}
