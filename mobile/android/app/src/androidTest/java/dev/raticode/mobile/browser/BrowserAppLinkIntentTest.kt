package dev.raticode.mobile.browser

import android.content.Intent
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The intents [BrowserAppLinks.appIntent] builds for links to other apps, checked as real Android [Intent]s. Nothing is
 * started, so no other app and no desktop is needed.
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

        val intent = requireNotNull(BrowserAppLinks.appIntent(url, fromActivity = true))
        assertOnlyBrowsable(intent)
        assertEquals(Intent.ACTION_VIEW, intent.action)
        assertEquals("https://example.com/open", intent.dataString)
        assertEquals("https://example.com/", intent.getStringExtra(BrowserAppLinks.FALLBACK_EXTRA))
        assertEquals(0, intent.flags and Intent.FLAG_ACTIVITY_NEW_TASK)
    }

    @Test fun aSelectorIsDropped() {
        val url = "intent://example.com#Intent;scheme=https;SEL;component=dev.raticode.mobile/.MainActivity;end"
        assertEquals("dev.raticode.mobile.MainActivity", parsed(url).selector?.component?.className)

        val intent = requireNotNull(BrowserAppLinks.appIntent(url, fromActivity = true))
        assertOnlyBrowsable(intent)
    }

    @Test fun uriGrantsAreDroppedAndOtherFlagsKept() {
        // 0xC3 is read, write, persistable and prefix grants together.
        val url = "intent://example.com#Intent;scheme=https;launchFlags=0xC3;end"
        assertEquals(0xC3, parsed(url).flags and grants)

        val intent = requireNotNull(BrowserAppLinks.appIntent(url, fromActivity = true))
        assertOnlyBrowsable(intent)
        assertEquals(0, intent.flags)

        val withTop = requireNotNull(BrowserAppLinks.appIntent("intent://example.com#Intent;scheme=https;launchFlags=0x200000C3;end", fromActivity = true))
        assertOnlyBrowsable(withTop)
        assertEquals(Intent.FLAG_ACTIVITY_SINGLE_TOP, withTop.flags)
    }

    @Test fun anotherAppsAddressIsViewed() {
        val intent = requireNotNull(BrowserAppLinks.appIntent("mailto:someone@example.com?subject=Hi", fromActivity = true))
        assertOnlyBrowsable(intent)
        assertEquals(Intent.ACTION_VIEW, intent.action)
        assertEquals("mailto:someone@example.com?subject=Hi", intent.dataString)
        assertEquals(0, intent.flags)

        val fromService = requireNotNull(BrowserAppLinks.appIntent("mailto:someone@example.com", fromActivity = false))
        assertOnlyBrowsable(fromService)
        assertEquals(Intent.FLAG_ACTIVITY_NEW_TASK, fromService.flags)
    }

    @Test fun aMalformedIntentLinkGivesNothing() {
        assertNull(BrowserAppLinks.appIntent("intent://example.com#Intent;scheme=https;launchFlags=many;end", fromActivity = true))
        assertNull(BrowserAppLinks.appIntent("intent://example.com#Intent;scheme=https;i.count=many;end", fromActivity = false))
    }
}
