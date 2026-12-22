package dev.raticode.mobile.live

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/** The phone's own log measures each journal save, to show whether big saves hold up taps. */
class SaveTimesTest {
    @Test fun aSlowSaveIsLoggedWithItsSizeAtMostOnceAMinute() {
        val times = SaveTimes()
        assertNull("fast", times.note(2_000, 12, now = 0))
        assertEquals("Saving this phone's state took 140 ms for 5.2 MB.", times.note(5_452_595, 140, now = 1_000))
        assertNull("too soon after the last line", times.note(5_452_595, 300, now = 30_000))
        assertEquals("Saving this phone's state took 120 ms for 900 KB.", times.note(921_600, 120, now = 61_000))
    }

    @Test fun theSummaryCountsTheSavesSinceTheLastOne() {
        val times = SaveTimes()
        assertNull("no saves yet", times.summary(now = 0))
        times.note(1_000, 10, now = 0); times.note(3_000_000, 30, now = 0)
        assertEquals("This phone saved its state 2 times: 20 ms on average, slowest 30 ms, largest 2.9 MB.", times.summary(now = 0))
        times.note(500, 4, now = 0)
        assertNull("at most once an hour", times.summary(now = 1_000))
        assertEquals("This phone saved its state 1 time: 4 ms on average, slowest 4 ms, largest 500 bytes.", times.summary(now = SaveTimes.SUMMARY_MILLIS))
    }
}
