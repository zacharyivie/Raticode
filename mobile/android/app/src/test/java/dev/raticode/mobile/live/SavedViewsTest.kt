package dev.raticode.mobile.live

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.ZoneOffset

/** Desktop screens kept on the phone, so they show at once after the app starts instead of a loading line. */
class SavedViewsTest {
    private val usage = JSONObject().put("days", 7).put("observed_at", "2026-12-09T09:42:00Z")
        .put("accounts", org.json.JSONArray().put(JSONObject().put("label", "Claude").put("status", "ok"))).toString()

    @Test fun keepsTheScreensOpenedMostAndNothingElse() {
        listOf("rem.home", Kanban.BOARD, Kanban.SELF_WORK, "usage.overview", "settings.get", RemDecisions.READ, Rems.READ,
            Computers.READ, Workflows.LIST, "rem.memories").forEach { assertTrue(it, SavedViews.keeps(it, "{}")) }
        // Screens of one item, or that change by the second, aren't kept.
        listOf("rem.task:t1", "rem.thread:t1", DeveloperLog.OP, "overview", "rem.draft", SourceControl.LIST).forEach {
            assertFalse(it, SavedViews.keeps(it, "{}"))
        }
        assertFalse("too big to keep", SavedViews.keeps("rem.home", "x".repeat(SavedViews.MAX_VIEW_CHARS + 1)))
    }

    @Test fun whatIsWrittenReadsBackAsTheSameScreens() {
        val entries = mapOf("usage.overview" to SavedViews.Entry(1_000, usage), "rem.home" to SavedViews.Entry(2_000, "{\"messages\":[]}"))
        val read = SavedViews.decode(SavedViews.encode(entries))
        assertEquals(entries, read)
        val shown = SavedViews.parse(read)
        assertEquals(7, (shown["usage.overview"] as DesktopUsage).days)
        assertTrue(shown["rem.home"] is RemHome)
    }

    @Test fun oldestAnswersGoFirstWhenTheyDontAllFit() {
        // Each fits on its own; all three together don't.
        val big = "{\"pad\":\"" + "x".repeat(SavedViews.MAX_TOTAL_CHARS * 3 / 8) + "\"}"
        val entries = mapOf(Kanban.BOARD to SavedViews.Entry(1_000, big), "settings.get" to SavedViews.Entry(3_000, big),
            "usage.overview" to SavedViews.Entry(2_000, big), "rem.home" to SavedViews.Entry(500, "{}"))
        val read = SavedViews.decode(SavedViews.encode(entries))
        assertEquals(setOf("settings.get", "usage.overview", "rem.home"), read.keys)
    }

    @Test fun aDamagedOrUnknownFileShowsNothingRatherThanFailing() {
        assertEquals(emptyMap<String, SavedViews.Entry>(), SavedViews.decode("not json"))
        assertEquals(emptyMap<String, SavedViews.Entry>(), SavedViews.decode("{\"version\":99,\"views\":{}}"))
        // A key a later version kept, and an entry with no time, are left out.
        val text = JSONObject().put("version", 1).put("views", JSONObject()
            .put("rem.thread:t1", JSONObject().put("at", 5).put("body", "{}"))
            .put("rem.home", JSONObject().put("body", "{}"))
            .put("usage.overview", JSONObject().put("at", 5).put("body", usage))).toString()
        assertEquals(setOf("usage.overview"), SavedViews.decode(text).keys)
        // A body this version can't read as its screen isn't shown.
        val broken = mapOf("settings.get" to SavedViews.Entry(5, "{\"settings\":[{\"options\":[[\"only one\"]]}]}"))
        assertEquals(emptyMap<String, Any>(), SavedViews.parse(broken))
    }

    @Test fun afterConnectingRemsChatAndTheBoardAreReadEvenWhenNotOnScreen() {
        assertEquals(listOf("rem.home", Kanban.BOARD), SavedViews.prefetch(kanban = true, open = "usage.overview"))
        // The open screen is read by its own polling; an older desktop without the board isn't asked for it.
        assertEquals(listOf(Kanban.BOARD), SavedViews.prefetch(kanban = true, open = "rem.home"))
        assertEquals(listOf("rem.home"), SavedViews.prefetch(kanban = false, open = null))
    }

    @Test fun theLineSaysWhenTheCopyCameAndWhatHappensNext() {
        val at = java.time.ZonedDateTime.of(2026, 12, 9, 9, 42, 0, 0, ZoneOffset.UTC).toInstant().toEpochMilli()
        val later = at + 3_600_000
        assertEquals("Showing what your computer sent at 9:42 AM. Updating…", SavedViews.note(at, later, true, null, ZoneOffset.UTC))
        assertEquals("Offline. Showing what your computer sent at 9:42 AM.", SavedViews.note(at, later, false, null, ZoneOffset.UTC))
        assertEquals("Couldn't refresh: Desktop busy. Showing what your computer sent at 9:42.",
            SavedViews.note(at, later, true, "Desktop busy.", ZoneOffset.UTC, use24Hour = true))
        assertEquals("Offline. Showing what your computer sent on Dec 9, 9:42 AM.", SavedViews.note(at, at + 86_400_000, false, null, ZoneOffset.UTC))
    }
}
