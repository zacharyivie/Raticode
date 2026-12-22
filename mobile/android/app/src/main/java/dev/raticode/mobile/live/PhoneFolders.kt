package dev.raticode.mobile.live

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.DocumentsContract
import android.provider.DocumentsContract.Document
import androidx.annotation.RequiresApi
import dev.raticode.mobile.open.OpenedFile
import dev.raticode.mobile.open.readOpened

/** A folder the user added to Files on this phone; [tree] is the address Android's folder picker granted. */
data class PhoneFolder(val tree: String, val name: String)

/** A file or folder inside a [PhoneFolder]. [id] is its document ID there; [size] is null for folders or when unknown. */
data class PhoneEntry(val id: String, val name: String, val mime: String, val size: Long?, val modified: Long) {
    val folder get() = mime == Document.MIME_TYPE_DIR
}

/**
 * The folders on this phone that Files can open: only those the user picked in Android's folder picker, read-only. The
 * phone needs no storage permission, and Raticode sees nothing outside them. Removing a folder gives up Android's grant.
 */
internal interface PhoneFileSource {
    fun folders(): List<PhoneFolder>
    /** Keeps the grant for a folder the picker returned. Null when Android didn't allow it. */
    fun add(tree: Uri): PhoneFolder?
    fun remove(folder: PhoneFolder)
    /** What [document] holds (the folder itself for null), or throws when it can't be read. Call off the main thread. */
    fun list(folder: PhoneFolder, document: String?): List<PhoneEntry>
    /** The file's address, for another app. */
    fun uri(folder: PhoneFolder, entry: PhoneEntry): Uri
    /** The file read for the viewer, or why it can't be shown. */
    suspend fun open(folder: PhoneFolder, entry: PhoneEntry): OpenedFile
}

/** Pure rules for Files on this phone, unit tested. */
object PhoneFolders {
    /** The most entries one folder shows; the rest are counted. */
    const val MAX_ENTRIES = 1000
    const val READ_FAILED = "This folder couldn't be read. It may have been moved or deleted. Remove it and add it again."
    const val NOT_ALLOWED = "Android didn't let Raticode keep this folder. Choose another folder."
    const val ADD_NOTE = "Raticode opens only the folders you add here, read-only. Files stay on this phone and nothing is sent to your computer or Rem."

    /** Folders first, then files, each by name as people read it. */
    fun sorted(entries: List<PhoneEntry>): List<PhoneEntry> = entries.sortedWith(
        compareBy<PhoneEntry> { !it.folder }.thenBy(String.CASE_INSENSITIVE_ORDER) { it.name }.thenBy { it.name })

    /** Entries whose names are safe to show: no blank names or path separators, as the desktop's explorer rules. */
    fun shown(entries: List<PhoneEntry>) = entries.filter { it.name.isNotBlank() && '/' !in it.name && it.name != "." && it.name != ".." }

    /** Changed time in the explorer's words, from milliseconds; blank when unknown. */
    fun modified(millis: Long, now: Long = System.currentTimeMillis()): String =
        if (millis <= 0) "" else FileExplorer.modified(java.time.Instant.ofEpochMilli(millis).toString(), now)

    fun detail(entry: PhoneEntry, now: Long = System.currentTimeMillis()): String {
        val changed = modified(entry.modified, now)
        val parts = if (entry.folder) listOf("Folder", changed) else listOf(entry.size?.let(FileExplorer::size).orEmpty(), changed)
        return parts.filter { it.isNotBlank() }.joinToString(" · ")
    }
}

/** [PhoneFileSource] over Android's storage access framework. */
@RequiresApi(29)
internal class AndroidPhoneFiles(context: Context) : PhoneFileSource {
    private val app = context.applicationContext
    private val resolver get() = app.contentResolver

    override fun folders(): List<PhoneFolder> = resolver.persistedUriPermissions
        .filter { it.isReadPermission && DocumentsContract.isTreeUri(it.uri) }
        .sortedBy { it.persistedTime }
        .map { PhoneFolder(it.uri.toString(), name(it.uri)) }

    override fun add(tree: Uri): PhoneFolder? = try {
        resolver.takePersistableUriPermission(tree, Intent.FLAG_GRANT_READ_URI_PERMISSION)
        PhoneFolder(tree.toString(), name(tree))
    } catch (_: SecurityException) { null }

    override fun remove(folder: PhoneFolder) {
        runCatching { resolver.releasePersistableUriPermission(Uri.parse(folder.tree), Intent.FLAG_GRANT_READ_URI_PERMISSION) }
    }

    override fun list(folder: PhoneFolder, document: String?): List<PhoneEntry> {
        val tree = Uri.parse(folder.tree)
        val parent = document ?: DocumentsContract.getTreeDocumentId(tree)
        val children = DocumentsContract.buildChildDocumentsUriUsingTree(tree, parent)
        val columns = arrayOf(Document.COLUMN_DOCUMENT_ID, Document.COLUMN_DISPLAY_NAME, Document.COLUMN_MIME_TYPE, Document.COLUMN_SIZE,
            Document.COLUMN_LAST_MODIFIED)
        val out = ArrayList<PhoneEntry>()
        requireNotNull(resolver.query(children, columns, null, null, null)).use { c ->
            while (c.moveToNext()) {
                val id = c.getString(0) ?: continue
                out += PhoneEntry(id, c.getString(1).orEmpty().take(255), c.getString(2).orEmpty(), if (c.isNull(3)) null else c.getLong(3),
                    if (c.isNull(4)) 0 else c.getLong(4))
            }
        }
        return out
    }

    override fun uri(folder: PhoneFolder, entry: PhoneEntry): Uri = DocumentsContract.buildDocumentUriUsingTree(Uri.parse(folder.tree), entry.id)

    override suspend fun open(folder: PhoneFolder, entry: PhoneEntry): OpenedFile =
        readOpened(app, uri(folder, entry), entry.mime.ifBlank { null }, ownFile = false, locked = false)

    private fun name(tree: Uri): String = runCatching {
        val root = DocumentsContract.buildDocumentUriUsingTree(tree, DocumentsContract.getTreeDocumentId(tree))
        resolver.query(root, arrayOf(Document.COLUMN_DISPLAY_NAME), null, null, null)?.use { if (it.moveToFirst()) it.getString(0) else null }
    }.getOrNull()?.takeIf { it.isNotBlank() }?.take(160) ?: tree.lastPathSegment?.substringAfterLast(':')?.ifBlank { null } ?: "Folder"
}
