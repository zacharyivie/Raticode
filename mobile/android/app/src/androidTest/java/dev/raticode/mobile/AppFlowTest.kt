package dev.raticode.mobile

import android.app.Application
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.DeviceStore
import org.junit.Rule
import org.junit.Test
import org.junit.rules.ExternalResource
import org.junit.rules.RuleChain

class AppFlowTest {
    val compose = createAndroidComposeRule<MainActivity>()
    // A phone that was never paired, whatever an earlier test on this device left, before the app's screen opens.
    private val unpaired = object : ExternalResource() {
        override fun before() {
            DeviceStore(InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application).reset()
        }
    }
    @get:Rule val rules: RuleChain = RuleChain.outerRule(unpaired).around(compose)

    @Test fun productionStartsWithRealPairingAndNoDemo() {
        compose.onNodeWithText("Scan desktop QR").performScrollTo().assertIsDisplayed()
        compose.onNodeWithText("Try local demo").assertDoesNotExist()
        compose.onNodeWithText("Conversations").assertDoesNotExist()
    }
}
