package dev.raticode.mobile

import android.graphics.Bitmap
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.asAndroidBitmap
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.captureToImage
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.unit.dp
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.UsageBucket
import dev.raticode.mobile.live.UsageSeries
import dev.raticode.mobile.live.UsageSeriesProvider
import dev.raticode.mobile.live.UsageSeriesStyle
import dev.raticode.mobile.ui.RaticodeTheme
import dev.raticode.mobile.ui.TokenChart
import dev.raticode.mobile.ui.bucketLabel
import org.junit.Rule
import org.junit.Test
import java.io.File

/** The usage chart on its own: day names under the bars, and no raw text when a bucket start won't parse. */
class UsageChartUiTest {
    @get:Rule val compose = createComposeRule()

    /** Saves the screen as evidence where `adb pull` reaches it: /data/local/tmp/raticode-[name]. */
    private fun screenshot(name: String) {
        compose.waitForIdle()
        val app = InstrumentationRegistry.getInstrumentation().targetContext
        val file = File(app.getExternalFilesDir(null), name)
        file.outputStream().use { compose.onRoot().captureToImage().asAndroidBitmap().compress(Bitmap.CompressFormat.PNG, 100, it) }
        InstrumentationRegistry.getInstrumentation().uiAutomation.executeShellCommand("cp ${file.absolutePath} /data/local/tmp/raticode-$name").close()
    }

    private val providers = listOf(
        UsageSeriesProvider("claude_code", 9_000, 6, UsageSeriesStyle(0xFFD97757, 0xFFB4532F, "dots")),
        UsageSeriesProvider("mystery", 3_000, 2),
    )

    private fun day(start: String, claude: Long, other: Long) =
        UsageBucket(start, start, 2, 0, claude + other, mapOf("claude_code" to claude, "mystery" to other).filterValues { it > 0 })

    private fun show(series: UsageSeries) = compose.setContent {
        RaticodeTheme(darkTheme = true) {
            Surface(color = MaterialTheme.colorScheme.background, modifier = Modifier.fillMaxSize()) {
                Box(Modifier.padding(16.dp)) { TokenChart(series) }
            }
        }
    }

    @Test
    fun dayNamesShowUnderTheBarsAndOnTheSelectedBar() {
        val buckets = listOf(
            day("2026-11-14T00:00:00-05:00", 2_000, 500),
            day("2026-11-15T00:00:00-05:00", 3_000, 1_000),
            day("2026-11-16T00:00:00-05:00", 4_000, 1_500),
        )
        show(UsageSeries("day", providers, buckets))
        compose.onNodeWithText(bucketLabel(buckets.first(), "day", false)).assertIsDisplayed()
        compose.onNodeWithText(bucketLabel(buckets.last(), "day", true)).assertIsDisplayed()
        screenshot("usage-chart-days.png")
    }

    @Test
    fun anUnreadableStartShowsNoNameInsteadOfTheRawText() {
        val buckets = listOf(
            day("2026-11-15T00:00:00-05:00", 3_000, 1_000),
            day("not-a-date", 4_000, 1_500),
        )
        show(UsageSeries("day", providers, buckets))
        compose.onNodeWithText("not-a-date", substring = true).assertDoesNotExist()
        compose.onNodeWithText(bucketLabel(buckets.first(), "day", false)).assertIsDisplayed()
        compose.onNodeWithText("5,500 tokens").assertIsDisplayed()
        screenshot("usage-chart-unreadable-start.png")
    }
}
