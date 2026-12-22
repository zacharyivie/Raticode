package dev.raticode.mobile.browser

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/** The page an app link falls back to when no app opens it. [BrowserAppLinkIntentTest] checks the intents on a device. */
class BrowserAppLinksTest {
    @Test fun anHttpsPageIsKept() {
        assertEquals("https://example.com/app?id=7", BrowserAppLinks.fallbackAddress("https://example.com/app?id=7"))
        assertEquals("https://example.com:8443/", BrowserAppLinks.fallbackAddress("https://example.com:8443/"))
        assertEquals("https://[::1]/", BrowserAppLinks.fallbackAddress("https://[::1]/"))
    }

    @Test fun nothingButHttpsIsKept() {
        listOf(
            null, "", "   ",
            "http://example.com/",
            "javascript:alert(1)",
            "intent://example.com#Intent;scheme=https;end",
            "data:text/html,<p>hi</p>",
            "file:///sdcard/Download/page.html",
            "content://dev.raticode.mobile.files/page",
            "ftp://example.com/",
            "//example.com/",
            "example.com",
        ).forEach { assertNull(it, BrowserAppLinks.fallbackAddress(it)) }
    }

    @Test fun anHttpsAddressTheBrowserRefusesIsNotKept() {
        listOf(
            "https://",
            "https:///path",
            "https://user@example.com/",
            "https://user:pass@example.com/",
            "https://example.com:0/",
            "https://example.com:65536/",
            "https://example.com:/",
            "https://example.com:80a/",
            "https://[]/",
            "https://exa mple.com/",
            "https://example.com/\npath",
            "https://example.com/\u007f",
            "https://example.com/" + "a".repeat(2048),
        ).forEach { assertNull(it, BrowserAppLinks.fallbackAddress(it)) }
    }
}
