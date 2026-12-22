package dev.raticode.mobile

import android.app.Application
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.DeviceStore
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

/**
 * The kept desktop screens' file ([DeviceStore.writeViews]) against the real Android Keystore. Screens are written on
 * their own thread a few seconds after they change, so a write can still be on its way when the pairing is reset or
 * desktop control goes off; one copied before that must not bring the old desktop's screens back.
 */
class DeviceStoreViewsTest {
    private val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
    private lateinit var store: DeviceStore
    private val screens = """{"version":1,"views":{}}""".toByteArray()

    @Before fun fresh() { store = DeviceStore(app); store.reset(); store.save(store.load()) }
    @After fun clean() { store.reset(); store.close() }

    @Test fun keptScreensReadBack() {
        assertTrue(store.writeViews(screens, store.viewsEpoch()))
        assertArrayEquals(screens, store.readViews())
    }

    @Test fun aWriteCopiedBeforeAResetIsDropped() {
        val epoch = store.viewsEpoch()
        // The pairing is reset while the write is on its way.
        store.reset(); store.save(store.load())
        assertFalse(store.writeViews(screens, epoch))
        assertNull(store.readViews())
        // A copy made after the reset is written as usual.
        assertTrue(store.writeViews(screens, store.viewsEpoch()))
        assertArrayEquals(screens, store.readViews())
    }

    @Test fun aWriteCopiedBeforeDesktopControlWentOffIsDropped() {
        assertTrue(store.writeViews(screens, store.viewsEpoch()))
        val epoch = store.viewsEpoch()
        store.clearViews()
        assertFalse(store.writeViews(screens, epoch))
        assertNull(store.readViews())
    }
}
