package dev.raticode.mobile.live

import java.util.Locale

/**
 * Measures the journal's saves ([DeviceStore.save]) for this phone's own log (Settings › Developer log). Each save
 * rewrites the whole encrypted state on the sync thread, so a large one could hold up a tap queued behind it; these
 * lines show whether it does before the state is split.
 */
internal class SaveTimes(private val slowMillis: Long = SLOW_MILLIS, private val quietMillis: Long = QUIET_MILLIS,
                         private val summaryMillis: Long = SUMMARY_MILLIS) {
    private var count = 0
    private var totalMillis = 0L
    private var largest = 0
    private var slowest = 0L
    private var lastSlowNote = Long.MIN_VALUE / 2
    private var lastSummary = Long.MIN_VALUE / 2

    /** Notes one save of [bytes] that took [millis]; returns a line for a slow one, at most once per [quietMillis]. */
    @Synchronized fun note(bytes: Int, millis: Long, now: Long): String? {
        count += 1; totalMillis += millis
        largest = maxOf(largest, bytes); slowest = maxOf(slowest, millis)
        if (millis < slowMillis || now - lastSlowNote < quietMillis) return null
        lastSlowNote = now
        return "Saving this phone's state took $millis ms for ${size(bytes)}."
    }

    /** The saves since the last summary, at most once per [summaryMillis]; null when there were none or it's too soon. */
    @Synchronized fun summary(now: Long): String? {
        if (count == 0 || now - lastSummary < summaryMillis) return null
        lastSummary = now
        val line = "This phone saved its state $count ${if (count == 1) "time" else "times"}: ${totalMillis / count} ms on average, " +
            "slowest $slowest ms, largest ${size(largest)}."
        count = 0; totalMillis = 0; largest = 0; slowest = 0
        return line
    }

    companion object {
        const val SLOW_MILLIS = 100L
        const val QUIET_MILLIS = 60_000L
        const val SUMMARY_MILLIS = 3_600_000L

        fun size(bytes: Int): String = when {
            bytes >= 1024 * 1024 -> String.format(Locale.US, "%.1f MB", bytes / (1024.0 * 1024))
            bytes >= 1024 -> "${bytes / 1024} KB"
            else -> "$bytes bytes"
        }
    }
}
