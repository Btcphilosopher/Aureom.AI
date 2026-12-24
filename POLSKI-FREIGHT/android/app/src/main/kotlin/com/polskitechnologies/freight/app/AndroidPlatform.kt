package com.polskitechnologies.freight.app

import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.MediaStore
import android.provider.OpenableColumns
import android.webkit.MimeTypeMap
import androidx.activity.ComponentActivity
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.content.FileProvider
import com.polskitechnologies.freight.core.Language
import com.polskitechnologies.freight.ui.PickedFile
import com.polskitechnologies.freight.ui.Platform
import java.io.File
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

class AndroidPlatform(private val activity: ComponentActivity) : Platform {
    private val preferences = activity.getSharedPreferences("settings", Context.MODE_PRIVATE)
    private var choosing: CompletableDeferred<Uri?>? = null
    private var photo: File? = null

    private val chooser = activity.registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { result ->
        // A chosen document comes back in the result; the camera writes to the file it was given.
        val taken = photo?.takeIf { it.length() > 0 }
        val uri = if (result.resultCode == Activity.RESULT_OK) result.data?.data ?: taken?.let(Uri::fromFile) else null
        choosing?.complete(uri)
        choosing = null
    }

    override var language: Language?
        get() = preferences.getString("language", null)?.let { saved -> Language.entries.firstOrNull { it.name == saved } }
        set(value) = preferences.edit().putString("language", value?.name).apply()

    override fun open(name: String, mediaType: String, content: ByteArray) {
        // Only the file being looked at stays on the device outside the encrypted server store.
        val file = File(emptied("opened"), File(name).name)
        file.writeBytes(content)
        val type = mediaType.ifEmpty { MimeTypeMap.getSingleton().getMimeTypeFromExtension(file.extension.lowercase()) ?: "application/octet-stream" }
        val uri = share(file)
        try {
            activity.startActivity(Intent(Intent.ACTION_VIEW).setDataAndType(uri, type).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION))
        } catch (_: ActivityNotFoundException) {
            val send = Intent(Intent.ACTION_SEND).setType(type).putExtra(Intent.EXTRA_STREAM, uri).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            activity.startActivity(Intent.createChooser(send, name))
        }
    }

    override suspend fun pickFile(): PickedFile? {
        choosing?.cancel()
        val shot = File(emptied("photos"), "photo-${System.currentTimeMillis()}.jpg").also { photo = it }
        val documents = Intent(Intent.ACTION_GET_CONTENT).setType("*/*").addCategory(Intent.CATEGORY_OPENABLE)
        val camera = Intent(MediaStore.ACTION_IMAGE_CAPTURE)
            .putExtra(MediaStore.EXTRA_OUTPUT, share(shot))
            .addFlags(Intent.FLAG_GRANT_WRITE_URI_PERMISSION)
        val answer = CompletableDeferred<Uri?>().also { choosing = it }
        chooser.launch(Intent.createChooser(documents, null).putExtra(Intent.EXTRA_INITIAL_INTENTS, arrayOf(camera)))
        val uri = answer.await() ?: return null
        return withContext(Dispatchers.IO) {
            activity.contentResolver.openInputStream(uri)?.use { PickedFile(nameOf(uri), it.readBytes()) }
        }
    }

    override fun navigateTo(lat: Double, lon: Double) {
        try {
            activity.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse("geo:$lat,$lon?q=$lat,$lon")))
        } catch (_: ActivityNotFoundException) {
            activity.startActivity(Intent.createChooser(Intent(Intent.ACTION_VIEW, Uri.parse("https://www.openstreetmap.org/?mlat=$lat&mlon=$lon#map=14/$lat/$lon")), null))
        }
    }

    private fun nameOf(uri: Uri): String {
        if (uri.scheme == "file") return uri.lastPathSegment ?: "file"
        val named = activity.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { if (it.moveToFirst()) it.getString(0) else null }
        return named ?: "file.${MimeTypeMap.getSingleton().getExtensionFromMimeType(activity.contentResolver.getType(uri)) ?: "bin"}"
    }

    private fun share(file: File) = FileProvider.getUriForFile(activity, "${activity.packageName}.files", file)

    private fun emptied(folder: String) = File(activity.cacheDir, folder).apply {
        deleteRecursively()
        mkdirs()
    }
}
