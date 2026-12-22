package dev.raticode.mobile.ui

import androidx.compose.ui.graphics.Color
import dev.raticode.mobile.live.UsageBucket
import dev.raticode.mobile.live.UsageSeriesProvider
import dev.raticode.mobile.live.UsageSeriesStyle
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Before
import org.junit.Test
import java.util.Locale

/** The usage chart's bucket names and provider looks, matching the desktop's usageHistory.test.mjs. */
class UsageChartTest {
    private lateinit var saved: Locale

    @Before fun useUsEnglish() { saved = Locale.getDefault(); Locale.setDefault(Locale.US) }
    @After fun restoreLocale() = Locale.setDefault(saved)

    private fun label(start: String, kind: String, long: Boolean = false) =
        bucketLabel(UsageBucket(start, start, 0, 0, 0, emptyMap()), kind, long)

    @Test fun aWeekIsNamedByItsFirstDay() = assertEquals("Week of Nov 2, 2026", label("2026-11-02T00:00:00-05:00", "week", long = true))

    @Test fun aMonthKeepsItsOwnOffsetInsteadOfShiftingIntoThePhonesZone() =
        assertEquals("November 2026", label("2026-11-01T00:00:00+14:00", "month", long = true))

    @Test fun aYearIsJustItsNumber() = assertEquals("2026", label("2026-01-01T00:00:00+00:00", "year"))

    @Test fun anHourOnTheScaleIsItsClockTime() = assertEquals("3 PM", label("2026-11-16T15:00:00-05:00", "hour"))

    @Test fun aSelectedDayNamesItsWeekday() = assertEquals("Mon, Nov 16, 2026", label("2026-11-16T00:00:00-05:00", "day", long = true))

    @Test fun anUnreadableStartHasNoName() {
        assertEquals("", label("not a date", "day", long = true))
        assertEquals("", label("", "hour"))
    }

    @Test fun aStyledProviderUsesItsColorForTheThemeAndItsPattern() {
        val claude = UsageSeriesProvider("claude", 10, 1, UsageSeriesStyle(0xFFD97757, 0xFFB4532F, "dots"))
        assertEquals(SeriesLook(Color(0xFFD97757), "dots"), seriesLook(claude, 4, dark = true))
        assertEquals(SeriesLook(Color(0xFFB4532F), "dots"), seriesLook(claude, 4, dark = false))
    }

    @Test fun anUnstyledProviderIsGrayAndCyclesThroughTheFallbackPatterns() {
        val other = UsageSeriesProvider("other", 10, 1)
        assertEquals(SeriesLook(Color(0xFF8C8C8C), "stripes"), seriesLook(other, 0, dark = true))
        assertEquals(SeriesLook(Color(0xFF6E6E6E), "dots"), seriesLook(other, 1, dark = false))
        FALLBACK_PATTERNS.forEachIndexed { n, pattern -> assertEquals(pattern, seriesLook(other, n, dark = true).pattern) }
        assertEquals("stripes", seriesLook(other, 10, dark = true).pattern)
        assertEquals(10, FALLBACK_PATTERNS.size)
    }
}
