package dev.raticode.mobile.browser

import android.content.ActivityNotFoundException
import android.content.ContextWrapper
import android.content.Intent
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The intents [BrowserAppLinks.appIntent] builds for links to other apps, checked as real Android [Intent]s. Nothing is
 * started, so no other app and no desktop is needed. BrowserOtherAppsTest taps the links in both browsers.
 */
class BrowserAppLinkIntentTest {
    private val grants = Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION or
        Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION or Intent.FLAG_GRANT_PREFIX_URI_PERMISSION

    /** The link as Android reads it with nothing removed: without URI_ALLOW_UNSAFE, parseUri drops grants itself. */
    private fun parsed(url: String) = Intent.parseUri(url, Intent.URI_INTENT_SCHEME or Intent.URI_ALLOW_UNSAFE)

    private fun assertOnlyBrowsable(intent: Intent) {
        assertNull(intent.component)
        assertNull(intent.selector)
        assertEquals(0, intent.flags and grants)
        assertTrue(intent.hasCategory(Intent.CATEGORY_BROWSABLE))
    }

    @Test fun aNamedComponentIsDropped() {
        val url = "intent://example.com/open#Intent;scheme=https;component=dev.raticode.mobile/.MainActivity;" +
            "S.browser_fallback_url=https%3A%2F%2Fexample.com%2F;end"
        assertEquals("dev.raticode.mobile.MainActivity", parsed(url).component?.className)

        val intent = requireNotNull(BrowserAppLinks.appIntent(url))
        assertOnlyBrowsable(intent)
        assertEquals(Intent.ACTION_VIEW, intent.action)
        assertEquals("https://example.com/open", intent.dataString)
        assertEquals("https://example.com/", intent.getStringExtra(BrowserAppLinks.FALLBACK_EXTRA))
        assertEquals(Intent.FLAG_ACTIVITY_NEW_TASK, intent.flags)
    }

    @Test fun aSelectorIsDropped() {
        val url = "intent://example.com#Intent;scheme=https;SEL;component=dev.raticode.mobile/.MainActivity;end"
        assertEquals("dev.raticode.mobile.MainActivity", parsed(url).selector?.component?.className)

        val intent = requireNotNull(BrowserAppLinks.appIntent(url))
        assertOnlyBrowsable(intent)
    }

    @Test fun uriGrantsAreDroppedAndOtherFlagsKept() {
        // 0xC3 is read, write, persistable and prefix grants together.
        val url = "intent://example.com#Intent;scheme=https;launchFlags=0xC3;end"
        assertEquals(0xC3, parsed(url).flags and grants)

        val intent = requireNotNull(BrowserAppLinks.appIntent(url))
        assertOnlyBrowsable(intent)
        assertEquals(Intent.FLAG_ACTIVITY_NEW_TASK, intent.flags)

        val withTop = requireNotNull(BrowserAppLinks.appIntent("intent://example.com#Intent;scheme=https;launchFlags=0x200000C3;end"))
        assertOnlyBrowsable(withTop)
        assertEquals(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_NEW_TASK, withTop.flags)
    }

    @Test fun anotherAppsAddressIsViewed() {
        val intent = requireNotNull(BrowserAppLinks.appIntent("mailto:someone@example.com?subject=Hi"))
        assertOnlyBrowsable(intent)
        assertEquals(Intent.ACTION_VIEW, intent.action)
        assertEquals("mailto:someone@example.com?subject=Hi", intent.dataString)
        assertEquals(Intent.FLAG_ACTIVITY_NEW_TASK, intent.flags)
    }

    @Test fun aMalformedIntentLinkGivesNothing() {
        assertNull(BrowserAppLinks.appIntent("intent://example.com#Intent;scheme=https;launchFlags=many;end"))
        // Android throws in the app that passes a file address on, and none of these is another app's page.
        for (scheme in listOf("file", "FILE", "content", "javascript", "data"))
            assertNull(scheme, BrowserAppLinks.appIntent("intent:///sdcard/Download/x.html#Intent;scheme=$scheme;end"))
        assertNull(BrowserAppLinks.appIntent("intent://example.com#Intent;scheme=https;i.count=many;end"))
    }

    @Test fun aPhoneNumberInAnIntentLinkIsShownNotCalled() {
        val url = "intent:+15550100#Intent;scheme=tel;action=android.intent.action.CALL;end"
        assertEquals(Intent.ACTION_CALL, parsed(url).action)
        assertEquals(Intent.ACTION_VIEW, requireNotNull(BrowserAppLinks.appIntent(url)).action)
        assertNull("Codes ask first", BrowserAppLinks.plainAddress("intent:*21*5550100%23#Intent;scheme=tel;end"))
    }

    @Test fun anIntentLinkThatIsOnlyAPlaceOrNumberOpensAsThatAddress() {
        assertEquals("geo:0,0?q=1+Main+St", BrowserAppLinks.plainAddress("intent:0,0?q=1+Main+St#Intent;scheme=geo;package=com.google.android.apps.maps;end"))
        assertEquals("https://www.google.com/maps/place/x", BrowserAppLinks.plainAddress(
            "intent://www.google.com/maps/place/x#Intent;scheme=https;package=com.google.android.apps.maps;S.browser_fallback_url=https%3A%2F%2Fexample.com%2F;end"))
        assertEquals("tel:+15550100", BrowserAppLinks.plainAddress("tel:+15550100"))
        for (asks in listOf("intent://scan/#Intent;scheme=zxing;end", "slack://open", "market://details?id=x", "not a link",
                // Anything more than the address asks: extras, another action, a type.
                "intent:0,0?q=x#Intent;scheme=geo;S.extra=1;end", "intent:0,0?q=x#Intent;scheme=geo;action=dev.example.DO;end",
                "intent:0,0?q=x#Intent;scheme=geo;type=text/plain;end", "intent://example.com/#Intent;scheme=https;end", "intent://x#Intent;scheme=file;end"))
            assertNull(asks, BrowserAppLinks.plainAddress(asks))
    }

    /** What a link starts, without starting it. */
    private class Recorder(private val takes: Boolean) : ContextWrapper(InstrumentationRegistry.getInstrumentation().targetContext) {
        val started = mutableListOf<Intent>()
        override fun startActivity(intent: Intent) { started += intent; if (!takes) throw ActivityNotFoundException() }
    }

    @Test fun onlyThePlainAddressReachesTheAppAndWebPagesNeverGoToABrowser() {
        val phone = Recorder(takes = true)
        val url = "intent://www.google.com/maps/place/x#Intent;scheme=https;package=com.google.android.apps.maps;launchFlags=0x200000C3;component=dev.raticode.mobile/.MainActivity;end"
        assertEquals(BrowserAppLinks.Opened.App, BrowserAppLinks.open(phone, url, BrowserAppLinks.plainAddress(url)))
        val sent = phone.started.single()
        assertOnlyBrowsable(sent)
        assertNull(sent.`package`); assertNull(sent.extras)
        assertEquals("https://www.google.com/maps/place/x", sent.dataString)
        assertEquals(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_REQUIRE_NON_BROWSER, sent.flags)
    }

    @Test fun aLinkNoAppTakesShowsItsPageOrSaysSo() {
        val phone = Recorder(takes = false)
        assertEquals(BrowserAppLinks.Opened.Page("https://example.com/"),
            BrowserAppLinks.open(phone, "intent://scan/#Intent;scheme=zxing;S.browser_fallback_url=https%3A%2F%2Fexample.com%2F;end"))
        assertEquals("The link's own page, securely", BrowserAppLinks.Opened.Page("https://example.com/a"), BrowserAppLinks.open(phone, "intent://example.com/a#Intent;scheme=http;end"))
        assertTrue(BrowserAppLinks.open(phone, "tel:5550100") is BrowserAppLinks.Opened.Nothing)
        assertTrue(BrowserAppLinks.open(phone, "intent://x#Intent;scheme=file;end") is BrowserAppLinks.Opened.Nothing)
        assertFalse(BrowserAppLinks.openMap(phone, "https://maps.google.com/?q=x"))
    }
}
