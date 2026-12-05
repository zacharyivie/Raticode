package dev.raticode.mobile.ui

import android.content.SharedPreferences
import dev.raticode.mobile.live.BoardFilters
import dev.raticode.mobile.live.GlobalBoardFilters
import dev.raticode.mobile.live.Kanban
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Test

/** What the board pages save and read back: a new page, or the app after a restart, reads the same preferences. */
class BoardFilterPrefsTest {
    /** Stands in for the phone's SharedPreferences file, which outlives the page and the app. */
    private class MemoryPrefs : SharedPreferences {
        val values = mutableMapOf<String, Any?>()
        override fun getAll(): Map<String, *> = values.toMap()
        override fun getString(key: String, defValue: String?) = values[key] as? String ?: defValue
        override fun getStringSet(key: String, defValues: Set<String>?) = defValues
        override fun getInt(key: String, defValue: Int) = defValue
        override fun getLong(key: String, defValue: Long) = defValue
        override fun getFloat(key: String, defValue: Float) = defValue
        override fun getBoolean(key: String, defValue: Boolean) = defValue
        override fun contains(key: String) = key in values
        override fun edit(): SharedPreferences.Editor = Editor()
        override fun registerOnSharedPreferenceChangeListener(listener: SharedPreferences.OnSharedPreferenceChangeListener) {}
        override fun unregisterOnSharedPreferenceChangeListener(listener: SharedPreferences.OnSharedPreferenceChangeListener) {}
        inner class Editor : SharedPreferences.Editor {
            private val puts = mutableMapOf<String, Any?>(); private val removes = mutableSetOf<String>()
            override fun putString(key: String, value: String?) = apply { puts[key] = value }
            override fun putStringSet(key: String, values: Set<String>?) = apply { puts[key] = values }
            override fun putInt(key: String, value: Int) = apply { puts[key] = value }
            override fun putLong(key: String, value: Long) = apply { puts[key] = value }
            override fun putFloat(key: String, value: Float) = apply { puts[key] = value }
            override fun putBoolean(key: String, value: Boolean) = apply { puts[key] = value }
            override fun remove(key: String) = apply { removes += key }
            override fun clear() = apply { removes += values.keys }
            override fun commit(): Boolean { apply(); return true }
            override fun apply() { removes.forEach { values.remove(it) }; values.putAll(puts) }
        }
    }

    @Test fun theGlobalBoardOpensWithItsLastFiltersAndTab() {
        val prefs = MemoryPrefs()
        assertEquals(GlobalBoardFilters(), BoardFilterPrefs.global(prefs))
        assertEquals("board", BoardFilterPrefs.tab(prefs))
        val rem = GlobalBoardFilters(assignee = Kanban.REM, column = "running")
        BoardFilterPrefs.save(prefs, rem)
        BoardFilterPrefs.saveTab(prefs, KanbanTabs.PROPOSED)
        // Leaving the board and coming back, or reopening the app, reads the same file.
        assertEquals(rem, BoardFilterPrefs.global(prefs))
        assertEquals(KanbanTabs.PROPOSED, BoardFilterPrefs.tab(prefs))
        // Clearing everything leaves nothing behind.
        BoardFilterPrefs.save(prefs, GlobalBoardFilters())
        assertFalse(prefs.contains(BoardFilters.GLOBAL))
        assertEquals(GlobalBoardFilters(), BoardFilterPrefs.global(prefs))
    }

    @Test fun theRemovedOrganizationsSavedFiltersGoWithTheNextSave() {
        val prefs = MemoryPrefs()
        prefs.values["organization:acme"] = "{\"needs_me\":true}"
        prefs.values["organization:beta"] = "{}"
        BoardFilterPrefs.save(prefs, GlobalBoardFilters(project = "Site"))
        assertEquals(setOf(BoardFilters.GLOBAL), prefs.values.keys)
        assertEquals(GlobalBoardFilters(project = "Site"), BoardFilterPrefs.global(prefs))
    }
}
