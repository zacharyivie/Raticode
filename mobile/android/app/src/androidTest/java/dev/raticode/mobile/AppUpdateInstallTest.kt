package dev.raticode.mobile

import android.app.Application
import android.app.Instrumentation
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageInstaller
import android.os.Build
import android.os.ParcelFileDescriptor
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.applock.AppLock
import dev.raticode.mobile.applock.AppLockDelay
import dev.raticode.mobile.applock.AppLockRuntime
import dev.raticode.mobile.childlock.ChildLock
import dev.raticode.mobile.childlock.ChildLockRuntime
import dev.raticode.mobile.childlock.UnlockOutcome
import dev.raticode.mobile.update.AppUpdateRules
import dev.raticode.mobile.update.AppUpdates
import java.io.File
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Before
import org.junit.Test

/**
 * The installer's answers for Update Raticode, as [dev.raticode.mobile.update.UpdateInstallReceiver] passes them on.
 * Its confirmation never opens over Child lock or App lock. Uses the same test PIN as the lock tests, so run it only
 * on a disposable emulator. No activity is started: a blocking monitor catches the confirmation when it is handed on.
 */
class AppUpdateInstallTest {
    private val instrumentation = InstrumentationRegistry.getInstrumentation()
    private val app get() = instrumentation.targetContext.applicationContext as Application
    private val childLock: ChildLock get() = ChildLockRuntime.get(app)
    private val appLock: AppLock get() = AppLockRuntime.get(app)
    private val updates get() = File(app.noBackupFilesDir, "updates")
    private var monitor: Instrumentation.ActivityMonitor? = null

    private fun shell(command: String) = instrumentation.uiAutomation.executeShellCommand(command).use {
        ParcelFileDescriptor.AutoCloseInputStream(it).readBytes().decodeToString()
    }
    private fun <T> main(block: () -> T): T {
        var result: Result<T>? = null
        instrumentation.runOnMainSync { result = runCatching(block) }
        return result!!.getOrThrow()
    }
    private fun installerSays(status: Int, extras: Intent.() -> Unit = {}) = main {
        AppUpdates.onInstallStatus(app, Intent().putExtra(PackageInstaller.EXTRA_STATUS, status).apply(extras))
    }
    private fun unlockBoth() = main {
        childLock.finishUnlock(UnlockOutcome.CONFIRMED)
        appLock.finishUnlock(UnlockOutcome.CONFIRMED)
        appLock.change(false, AppLockDelay.DEFAULT)
    }

    @Before fun setUp() {
        assumeTrue("Needs Android 11's BiometricPrompt, like the lock tests", Build.VERSION.SDK_INT >= 30)
        shell("locksettings set-pin 1111")
        unlockBoth()
        monitor = instrumentation.addMonitor(IntentFilter(CONFIRM), null, true)
    }

    @After fun tearDown() {
        unlockBoth()
        // Leaves no confirmation waiting for the next test or the app.
        main { AppUpdates.showConfirmation(app) }
        monitor?.let(instrumentation::removeMonitor)
        updates.deleteRecursively()
        shell("locksettings clear --old 1111")
    }

    @Test fun theConfirmationWaitsWhileChildLockOrAppLockIsOn() {
        val confirm = Intent(CONFIRM).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        installerSays(PackageInstaller.STATUS_PENDING_USER_ACTION) { putExtra(Intent.EXTRA_INTENT, confirm) }
        assertEquals(CONFIRM, AppUpdates.confirmation?.action)

        // Child lock on: the confirmation stays put and nothing opens.
        assertEquals(ChildLock.TurnOn.LOCKED, main { childLock.turnOn(ChildLockRuntime.hasScreenLock(app)) })
        assertTrue(ChildLockRuntime.locked(app))
        assertFalse(main { AppUpdates.showConfirmation(app) })
        assertNotNull(AppUpdates.confirmation)
        assertEquals(0, monitor!!.hits)
        main { childLock.finishUnlock(UnlockOutcome.CONFIRMED) }
        assertFalse(ChildLockRuntime.locked(app))

        // App lock locked: the same. Turning it on and coming into Raticode locks it, as a first launch would.
        main {
            assertTrue(appLock.change(true, AppLockDelay.IMMEDIATELY))
            appLock.activityStarted()
            appLock.activityStopped(changingConfigurations = false)
        }
        assertTrue(AppLockRuntime.locked(app))
        assertFalse(main { AppUpdates.showConfirmation(app) })
        assertNotNull(AppUpdates.confirmation)
        assertEquals(0, monitor!!.hits)

        // Unlocked: the confirmation opens once and is gone.
        main { appLock.finishUnlock(UnlockOutcome.CONFIRMED) }
        assertFalse(AppLockRuntime.locked(app))
        assertTrue(main { AppUpdates.showConfirmation(app) })
        assertNull(AppUpdates.confirmation)
        assertEquals(1, monitor!!.hits)
    }

    @Test fun aFinishedUpdateSaysSoAndRemovesTheDownloads() {
        updates.mkdirs()
        File(updates, AppUpdateRules.apkName(AppUpdateRules.Version.parse("99.0.0")!!)).writeText("apk")
        File(updates, "leftover.apk.part").writeText("part")
        assertEquals(2, updates.listFiles()!!.size)

        installerSays(PackageInstaller.STATUS_SUCCESS)

        assertEquals("Raticode Mobile is updated.", AppUpdates.installNotice)
        assertTrue("downloads left: ${updates.list()?.toList()}", updates.listFiles().isNullOrEmpty())
    }

    @Test fun aCancelledInstallSaysWhatHappened() {
        installerSays(PackageInstaller.STATUS_FAILURE_ABORTED) { putExtra(PackageInstaller.EXTRA_STATUS_MESSAGE, "INSTALL_FAILED_ABORTED: User rejected permissions") }

        assertEquals(AppUpdateRules.installProblem(PackageInstaller.STATUS_FAILURE_ABORTED, "INSTALL_FAILED_ABORTED: User rejected permissions"), AppUpdates.installError)
        assertEquals("The update was cancelled. Nothing was installed.", AppUpdates.installError)
        assertNull(AppUpdates.installNotice)
    }

    private companion object { const val CONFIRM = "dev.raticode.mobile.test.CONFIRM_UPDATE" }
}
