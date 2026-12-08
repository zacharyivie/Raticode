package dev.raticode.mobile

import android.os.ParcelFileDescriptor
import androidx.test.platform.app.InstrumentationRegistry

/**
 * Screenshots for a person checking a layout by eye, saved on the device as /data/local/tmp/[file]. No test reads
 * them, so they cost nothing unless the run asks for them: pass `-e screenshots true` to `am instrument`, or
 * `-Pandroid.testInstrumentationRunnerArguments.screenshots=true` to Gradle.
 */
object Screenshots {
    private val wanted = InstrumentationRegistry.getArguments().getString("screenshots") == "true"

    fun take(file: String) {
        if (!wanted) return
        // screencap reads what the display shows, which can be a frame behind an idle Compose tree.
        Thread.sleep(600)
        InstrumentationRegistry.getInstrumentation().uiAutomation.executeShellCommand("screencap -p /data/local/tmp/$file")
            .use { ParcelFileDescriptor.AutoCloseInputStream(it).readBytes() }
    }
}
