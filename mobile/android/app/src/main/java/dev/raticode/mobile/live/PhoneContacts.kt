package dev.raticode.mobile.live

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.provider.ContactsContract.CommonDataKinds.Phone
import androidx.core.content.ContextCompat
import java.text.Normalizer

/** Only the match status crosses the connection. A suggestion always needs a local choice. */
internal object PhoneContacts {
    private val families = listOf(
        setOf("bro", "brother"), setOf("sis", "sister"), setOf("mom", "mother", "mum", "mama"),
        setOf("dad", "father", "papa"), setOf("grandmother", "grandma"), setOf("grandfather", "grandpa")
    )

    private fun prefs(context: Context) = context.getSharedPreferences("phone-contacts", Context.MODE_PRIVATE)
    fun enable(context: Context, enabled: Boolean) { prefs(context).edit().putBoolean("search", enabled).apply() }
    fun permitted(context: Context) = prefs(context).getBoolean("search", false) &&
        ContextCompat.checkSelfPermission(context, Manifest.permission.READ_CONTACTS) == PackageManager.PERMISSION_GRANTED

    private fun key(s: String) = PhonePeople.key(Normalizer.normalize(s, Normalizer.Form.NFD).replace(Regex("\\p{M}+"), ""))
    private fun terms(word: String) = families.find { word in it } ?: setOf(word)

    /** Rank exact aliases first, then complete words, family names and prefixes. Never auto-select a suggestion. */
    fun matches(words: String, people: List<SavedPerson>): List<SavedPerson> {
        val query = key(words)
        if (query.isBlank()) return emptyList()
        val wanted = query.split(' ')
        fun rank(name: String): Int {
            val full = key(name)
            if (full == query) return 0
            val parts = full.split(' ')
            return wanted.maxOf { word ->
                when {
                    word in parts -> 1
                    parts.any { it in terms(word) } -> 2
                    word.length >= 3 && parts.any { it.startsWith(word) } -> 3
                    else -> 4
                }
            }
        }
        return people.mapNotNull { person ->
            val score = (person.names + person.contactName).minOf(::rank)
            if (score < 4 && PhonePeople.usableNumber(person.number) != null) score to person else null
        }.sortedBy { it.first }.map { it.second }.distinctBy { it.number.filter(Char::isDigit) }.take(PhonePeople.MAX_CHOICES)
    }

    data class Search(val people: List<SavedPerson>, val searchedContacts: Boolean) {
        val status get() = when (people.size) {
            0 -> if (searchedContacts) "none" else "saved_only"
            1 -> "one"
            else -> "several"
        }
    }

    /** Off the UI thread. The provider filters by name before returning any rows. No export or local index. */
    fun search(context: Context, words: String): Search {
        PeopleStore.load(context)
        val saved = PeopleStore.people
        val longest = PhonePeople.key(words).split(' ').maxBy { it.length }
        if (!permitted(context) || longest.length !in 2..PhonePeople.MAX_NAME || longest.any(Char::isDigit)) {
            return Search(matches(words, saved), false)
        }
        val filters = terms(longest).map { "%$it%" }
        val found = mutableListOf<SavedPerson>()
        val read = try {
            context.contentResolver.query(Phone.CONTENT_URI, arrayOf(Phone.DISPLAY_NAME, Phone.NUMBER, Phone.TYPE),
                filters.joinToString(" OR ") { "${Phone.DISPLAY_NAME} LIKE ?" }, filters.toTypedArray(), Phone.DISPLAY_NAME)?.use { rows ->
                while (rows.position < 99 && rows.moveToNext()) {
                    val name = rows.getString(0)?.take(120)?.takeIf { it.isNotBlank() } ?: continue
                    val number = PhonePeople.usableNumber(rows.getString(1).orEmpty()) ?: continue
                    val label = Phone.getTypeLabel(context.resources, rows.getInt(2), null).toString()
                    found.add(SavedPerson("match-${rows.position}", name, number, label, "", emptyList(), 0))
                }
                true
            } ?: false
        } catch (_: RuntimeException) { false }
        return Search(matches(words, if (read) saved + found else saved), read)
    }
}
