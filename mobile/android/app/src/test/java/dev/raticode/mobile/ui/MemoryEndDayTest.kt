package dev.raticode.mobile.ui

import dev.raticode.mobile.live.DesktopViews
import dev.raticode.mobile.live.RemHome
import dev.raticode.mobile.live.RemMemories
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.ZoneOffset
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assert.assertNull
import org.junit.Test

class MemoryEndDayTest {
    private val midnight = Instant.parse("2026-12-16T06:00:00Z") // Dec 15 in LA, Dec 16 in New York.
    private val dec15 = Instant.parse("2026-12-15T00:00:00Z").toEpochMilli()
    private val dec16 = Instant.parse("2026-12-16T00:00:00Z").toEpochMilli()

    @Test fun phoneAheadCanStillPickTodayInLosAngeles() {
        val until = "2026-12-16T07:59:59Z"
        val view = DesktopViews.parse("rem.memories", JSONObject("""{"timezone":"America/Los_Angeles",
            "memories":[{"until":"$until"}]}""")) as RemMemories
        val zone = requireNotNull(view.timezone)
        val dates = MemoryEndDates(view.memories.single().until, zone, midnight)
        assertEquals(LocalDate.of(2026, 12, 16), endLocalDay(until, ZoneId.of("America/New_York")))
        assertEquals(dec15, dates.initialMillis)
        assertTrue(dates.isSelectableDate(dec15))
        assertFalse(dates.isSelectableDate(dec15 - 86400000))
        assertEquals("Dec 15 (America/Los_Angeles)", endDay(until, zone, dates.today))
        val home = DesktopViews.parse("rem.home", JSONObject("""{"messages":[{"id":"r","role":"rem","memory":{
            "timezone":"America/Los_Angeles","saved":[{"text":"In New York","until":"$until"}]}}]}""")) as RemHome
        val line = memoryNoteLines(home.messages.single().memory!!).single()
        assertTrue(line.startsWith("Saved to memory until Dec 15"))
        assertTrue(line.contains("(America/Los_Angeles)"))
    }

    @Test fun phoneBehindCannotPickYesterdayInNewYork() {
        val until = "2026-12-15T23:30:00-08:00"
        val zone = ZoneId.of("America/New_York")
        val dates = MemoryEndDates(until, zone, midnight)
        assertEquals(LocalDate.of(2026, 12, 15), endLocalDay(until, ZoneId.of("America/Los_Angeles")))
        assertEquals(dec16, dates.initialMillis)
        assertFalse(dates.isSelectableDate(dec15))
        assertTrue(dates.isSelectableDate(dec16))
        assertEquals("Dec 16 (America/New_York)", endDay(until, zone, dates.today))
    }

    @Test fun olderComputerOrUnknownZoneFallsBackToPhoneTime() {
        val until = "2026-12-15T23:59:59-08:00"
        for (json in listOf(JSONObject(), JSONObject().put("timezone", "Invalid/Zone"))) {
            val view = DesktopViews.parse("rem.memories", json) as RemMemories
            assertNull(view.timezone)
            assertEquals(endDay(until), endDay(until, view.timezone))
        }
    }

    @Test fun aMemoryEndingInAFarOffYearOpensThePickerWithoutAnEndDay() {
        assertEquals(LocalDate.of(2026, 12, 1), endLocalDay("2026-12-01T10:00:00Z", ZoneOffset.UTC))
        // The picker turns the day into epoch milliseconds, which overflow for this year and ended the app.
        assertNull(endLocalDay("+999999999-12-31T00:00:00Z", ZoneOffset.UTC))
        assertNull(endLocalDay("-999999999-01-01T00:00:00Z", ZoneOffset.UTC))
        assertNull(endLocalDay("not a date", ZoneOffset.UTC))
    }
}
