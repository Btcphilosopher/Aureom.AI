package com.polskitechnologies.freight.data

import androidx.room.Room
import java.nio.file.Files
import java.nio.file.Path
import java.nio.file.StandardCopyOption
import java.nio.file.attribute.PosixFilePermissions
import kotlin.io.path.createDirectories
import kotlin.io.path.deleteIfExists
import kotlin.io.path.exists
import kotlin.io.path.readText
import kotlin.io.path.writeText

/** Session tokens in a file only the signed-in system user can read. Desktop Java offers no common key store. */
class FileSession(private val folder: Path) : SessionStore {
    private val file = folder.resolve("session.json")
    private val posix = "posix" in folder.fileSystem.supportedFileAttributeViews()

    override fun read(): String? = if (file.exists()) file.readText() else null

    override fun write(value: String?) {
        if (value == null) {
            file.deleteIfExists()
            return
        }
        folder.createDirectories()
        val rights = if (posix) arrayOf(PosixFilePermissions.asFileAttribute(PosixFilePermissions.fromString("rw-------"))) else emptyArray()
        val draft = Files.createTempFile(folder, "session", null, *rights)
        draft.writeText(value)
        Files.move(draft, file, StandardCopyOption.REPLACE_EXISTING)
    }
}

fun freightDatabase(folder: Path) = Room.databaseBuilder<FreightDatabase>(folder.createDirectories().resolve("freight.db").toString())
