package dev.raticode.mobile

import android.Manifest
import android.app.Activity
import android.app.ActivityOptions
import android.app.Application
import android.app.Notification
import android.app.NotificationManager
import android.os.Build
import android.os.ParcelFileDescriptor
import android.os.SystemClock
import androidx.compose.ui.test.junit4.createEmptyComposeRule
import androidx.compose.ui.test.onAllNodesWithTag
import androidx.compose.ui.test.onAllNodesWithText
import androidx.test.platform.app.InstrumentationRegistry
import androidx.test.runner.lifecycle.ActivityLifecycleMonitorRegistry
import androidx.test.runner.lifecycle.Stage
import dev.raticode.mobile.live.PhoneFeatures
import dev.raticode.mobile.live.RemAlertRules
import dev.raticode.mobile.live.RemNoticeText
import dev.raticode.mobile.live.RemNotifications
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test

/**
 * A Posts alert from the desktop (source `social`) shows as a workflow message with its title and the account, and its own
 * tap opens Raticode on the Posts page instead of the workflow list. The alert posts with no Raticode screen open, as on a
 * phone in a pocket; the tap starts the main screen from the alert.
 */
class PostsAlertTest {
    @get:Rule val compose = createEmptyComposeRule()
    private val instrumentation = InstrumentationRegistry.getInstrumentation()
    private val app get() = instrumentation.targetContext.applicationContext as Application
    private val manager get() = app.getSystemService(NotificationManager::class.java)

    private fun shell(command: String) = instrumentation.uiAutomation.executeShellCommand(command).use {
        String(ParcelFileDescriptor.AutoCloseInputStream(it).readBytes())
    }

    private fun waitFor(what: String, timeout: Long = 10_000, detail: () -> String = { "" }, done: () -> Boolean) {
        val deadline = SystemClock.elapsedRealtime() + timeout
        while (!done()) {
            if (SystemClock.elapsedRealtime() > deadline) throw AssertionError("timed out: $what ${detail()}")
            Thread.sleep(50)
        }
    }

    /** The Posts message's own alert: a workflow message alert keyed by its notice ID. */
    private fun postsAlert() = manager.activeNotifications.firstOrNull {
        it.tag == RemNotifications.WORKFLOW_TAG && it.notification.extras.getString(RemNotifications.KEY_EXTRA) == NOTICE
    }?.notification

    private fun listed() = manager.activeNotifications.joinToString { n ->
        "${n.tag}/${n.id}/${n.notification.extras.getCharSequence(Notification.EXTRA_TITLE)}/${n.notification.extras.getString(RemNotifications.KEY_EXTRA)}"
    }

    /** What Android holds and why an alert might not post, for a failure message. */
    private fun shown() = "active=${RemNotifications.active(app)} state=${RemNotifications.state(app)} " +
        "channel=${manager.getNotificationChannel(RemNotifications.CHANNEL)?.importance} notifications=[${listed()}]"

    private fun mainScreen(): Activity? {
        var found: Activity? = null
        instrumentation.runOnMainSync {
            found = ActivityLifecycleMonitorRegistry.getInstance().getActivitiesInStage(Stage.RESUMED).firstOrNull { it is MainActivity }
        }
        return found
    }

    private companion object { const val NOTICE = "workflow-12" }

    @Test fun aPostsAlertShowsTheAccountAndOpensPosts() {
        if (Build.VERSION.SDK_INT >= 33) instrumentation.uiAutomation.grantRuntimePermission(app.packageName, Manifest.permission.POST_NOTIFICATIONS)
        // The desktop's answer, as its Posts publisher leaves the notice.
        val read = RemNoticeText.parse(JSONObject("""{"cursor": 1, "notices": [{"id": "$NOTICE", "kind": "workflow",
            "reason": "workflow", "source": "social", "title": "LinkedIn post due: Publish", "body": "Zed's profile",
            "workflow_id": "", "workflow_name": "Posts", "run_id": "", "more_from_run": 0,
            "created_at": "2026-11-20T16:00:00+00:00", "needs_user": false}]}"""))
        val notice = read.notices.single()
        assertEquals(RemAlertRules.WORKFLOW to RemAlertRules.SOCIAL, notice.kind to notice.source)
        try {
            // Off first, as the alerts settings do, so the switch and the Rem channel start from a known state.
            RemNotifications.setEnabled(app, false)
            RemNotifications.setEnabled(app, true)
            RemNotifications.setShowText(app, true)
            RemNotifications.setQuietHours(app, RemAlertRules.QuietHours())
            assertTrue("alerts can't post: ${shown()}", RemNotifications.active(app))
            RemNotifications.post(app, read.notices, 0)
            waitFor("the Posts alert", detail = ::shown) { postsAlert() != null }
            val alert = postsAlert()!!
            // The notice is 23 days old; Android 16 drops an alert whose time is over 14 days old, so it shows as 13 days old.
            assertTrue("alert time ${alert.`when`}", System.currentTimeMillis() - alert.`when` < 14L * 24 * 60 * 60 * 1000)
            assertEquals("LinkedIn post due: Publish", alert.extras.getCharSequence(Notification.EXTRA_TITLE)?.toString())
            assertEquals("Zed's profile", alert.extras.getCharSequence(Notification.EXTRA_TEXT)?.toString())
            assertEquals(RemAlertRules.POSTS_GENERIC, alert.publicVersion.extras.getCharSequence(Notification.EXTRA_TEXT)?.toString())
            shell("cmd statusbar expand-notifications")
            Thread.sleep(1500)
            Screenshots.take("posts-alert-shade.png")
            shell("cmd statusbar collapse")
            Thread.sleep(500)

            // Its own tap, through the private opener every alert uses, starts Raticode on the Posts page.
            assertNotNull(alert.contentIntent)
            @Suppress("DEPRECATION")
            val options = if (Build.VERSION.SDK_INT >= 34) ActivityOptions.makeBasic()
                .setPendingIntentBackgroundActivityStartMode(ActivityOptions.MODE_BACKGROUND_ACTIVITY_START_ALLOWED).toBundle() else null
            alert.contentIntent.send(app, 0, null, null, null, null, options)
            waitFor("the main screen", timeout = 20_000) { mainScreen() != null }
            val reason = PhoneFeatures.reason("Posts")
            compose.waitUntil(20_000) {
                compose.onAllNodesWithText(reason).fetchSemanticsNodes().isNotEmpty() ||
                    compose.onAllNodesWithTag("postsExperimental").fetchSemanticsNodes().isNotEmpty()
            }
            Screenshots.take("posts-alert-opened.png")
        } finally {
            shell("cmd statusbar collapse")
            RemNotifications.setShowText(app, false)
            RemNotifications.setEnabled(app, false)
            manager.cancelAll()
            mainScreen()?.let { screen -> instrumentation.runOnMainSync { screen.finish() } }
        }
    }
}
