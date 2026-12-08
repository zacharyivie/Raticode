package dev.raticode.mobile

import android.app.Application
import android.os.Handler
import android.os.Looper
import androidx.lifecycle.ViewModelStore
import dev.raticode.mobile.live.LiveClient
import org.junit.runner.Description
import org.junit.runner.notification.RunListener
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/**
 * [LiveClient]s that tests make themselves, cleared once each test ends, as the app's own screen clears its client.
 * Every client holds two Android network callbacks and an app may hold at most 100, so clients left behind make every
 * later test in the run fail with TooManyRequestsException. [ClearTestClients] does the clearing.
 */
object TestClients {
    private val owners = ViewModelStore()
    private var made = 0

    fun make(app: Application): LiveClient = LiveClient(app).also { client -> synchronized(owners) { owners.put("client-${made++}", client) } }

    internal fun clear() {
        val done = CountDownLatch(1)
        Handler(Looper.getMainLooper()).post { try { synchronized(owners) { owners.clear() } } finally { done.countDown() } }
        // A test that wedged the main thread has already failed; don't let it hang the rest of the run too.
        done.await(10, TimeUnit.SECONDS)
    }
}

/** Registered for every run in build.gradle.kts as the runner's `listener`. */
class ClearTestClients : RunListener() {
    override fun testFinished(description: Description) = TestClients.clear()
}
