package dev.raticode.mobile

import android.app.Application
import android.graphics.Bitmap
import android.os.SystemClock
import android.util.Log
import android.view.View
import android.view.ViewGroup
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.test.hasScrollToNodeAction
import androidx.compose.ui.test.hasTestTag
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.performScrollToNode
import androidx.compose.ui.test.onAllNodesWithTag
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performImeAction
import androidx.compose.ui.test.performTextInput
import androidx.compose.ui.unit.dp
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.browser.BrowserRules
import dev.raticode.mobile.browser.BrowserRuntime
import dev.raticode.mobile.browser.GeckoBrowser
import dev.raticode.mobile.browser.GeckoRules
import dev.raticode.mobile.ui.BrowserPage
import dev.raticode.mobile.ui.RaticodeTheme
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Rule
import org.junit.Test
import org.mozilla.geckoview.GeckoView
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/**
 * Raticode's Gecko browser with the real engine, above a stand-in for Raticode's bottom bar (the real one needs a paired
 * computer). Needs the emulator's internet; extension checks install real extensions from addons.mozilla.org and remove
 * them afterwards. The results for each extension go to logcat under `GeckoExtensions`.
 */
class GeckoBrowserTest {
    @get:Rule val compose = createAndroidComposeRule<MainActivity>()
    @get:Rule val keepControls = KeepBrowserControls()
    private val instrumentation get() = InstrumentationRegistry.getInstrumentation()
    private val app get() = instrumentation.targetContext.applicationContext as Application

    private fun waitFor(what: String, timeout: Long = 30000, condition: () -> Boolean) {
        val deadline = SystemClock.uptimeMillis() + timeout
        while (!condition()) {
            if (SystemClock.uptimeMillis() > deadline) throw AssertionError(what)
            SystemClock.sleep(150)
        }
    }
    /** Like [waitFor], but a timeout also says what [state] showed then, such as the page that loaded instead. */
    private fun waitShowing(what: String, timeout: Long, state: () -> String, condition: () -> Boolean) {
        val deadline = SystemClock.uptimeMillis() + timeout
        while (!condition()) {
            if (SystemClock.uptimeMillis() > deadline) throw AssertionError("$what; ${state()}")
            SystemClock.sleep(150)
        }
    }
    private fun bounds(tag: String): Rect = compose.onNodeWithTag(tag).fetchSemanticsNode().boundsInRoot
    private fun shown(tag: String) = compose.onAllNodesWithTag(tag).fetchSemanticsNodes().isNotEmpty()

    private fun start(): GeckoBrowser {
        lateinit var gecko: GeckoBrowser
        compose.runOnUiThread {
            val browser = BrowserRuntime.get(app)
            browser.setEngine(BrowserRules.ENGINE_GECKO)
            gecko = GeckoBrowser.get(app)
            gecko.saved.profiles.filter { it.id != GeckoRules.DEFAULT_PROFILE }.forEach { gecko.deleteProfile(it.id) }
            gecko.tabs.map { it.id }.forEach(gecko::close)
            gecko.setColors(GeckoRules.COLORS_LIGHT)
            val client = TestClients.make(app)
            // The same insets as the real app, so real taps at the top of the page land on Raticode and not the status bar.
            compose.activity.setContent { RaticodeTheme { Column(Modifier.fillMaxSize().safeDrawingPadding()) {
                Box(Modifier.weight(1f)) { BrowserPage(client, null) {} }
                Box(Modifier.fillMaxWidth().height(80.dp).testTag("raticodeBar"))
            } } }
        }
        waitFor("the Gecko page", 10000) { shown("geckoPage") }
        return gecko
    }
    private fun end() = compose.runOnUiThread { BrowserRuntime.get(app).setEngine(BrowserRules.ENGINE_RATICODE) }
    private fun online(gecko: GeckoBrowser): Boolean =
        load(gecko, "https://example.com/") { gecko.page.title.contains("Example", ignoreCase = true) && !gecko.page.loading }
    /**
     * Opens [url] and waits for [loaded]. On the emulator a fresh Gecko content process now and then never finishes its
     * first load; asking again gets it going, where one long wait would only time out. False means no internet.
     */
    private fun load(gecko: GeckoBrowser, url: String, loaded: () -> Boolean): Boolean {
        repeat(3) {
            compose.runOnUiThread { gecko.go(url) }
            if (runCatching { waitFor(url, 15000, loaded) }.isSuccess) return true
        }
        return false
    }

    @Test fun controlsFoldWhileReadingAndComeBack() {
        val gecko = start()
        try {
            val online = load(gecko, "https://addons.mozilla.org/en-US/android/") { gecko.page.url.contains("addons.mozilla.org") && !gecko.page.loading }
            assumeTrue("Needs the emulator's internet", online)
            waitFor("Gecko's view") { shown("geckoView") && shown("geckoBack") }
            SystemClock.sleep(3000)
            val tall = bounds("geckoContent").height
            fun swipe(fromY: Float, toY: Float) {
                val origin = IntArray(2).also { compose.activity.window.decorView.getLocationOnScreen(it) }
                val x = origin[0] + bounds("geckoContent").center.x.toInt()
                instrumentation.uiAutomation.executeShellCommand("input swipe $x ${origin[1] + fromY.toInt()} $x ${origin[1] + toY.toInt()} 400").close()
            }
            fun middle() = bounds("geckoContent").center.y
            // Each swipe is given time to finish coasting, and a retry in case the busy emulator dropped it.
            fun swipeUntil(what: String, fromOffset: Float, toOffset: Float, condition: () -> Boolean) {
                var done = false
                repeat(4) {
                    if (done) return@repeat
                    SystemClock.sleep(1800)
                    swipe(middle() + fromOffset, middle() + toOffset)
                    done = runCatching { waitFor(what, 4000, condition) }.isSuccess
                }
                assertTrue(what, done)
            }
            swipeUntil("the strip", 300f, -300f) { shown("geckoControlsStrip") && !shown("geckoBack") }
            assertTrue("Gecko's page got the room", bounds("geckoContent").height > tall)
            assertEquals("The bar below hasn't moved", bounds("raticodeBar").top, bounds("geckoContent").bottom, 1f)
            swipeUntil("the toolbar", -150f, 150f) { shown("geckoBack") && !shown("geckoControlsStrip") }
            swipeUntil("the strip again", 300f, -300f) { shown("geckoControlsStrip") }
            // A real tap, as a user makes it, on the same screen the real swipes went to.
            // Compose's test clock runs the crossfade only while the test waits on it; a tap before it ends hits the outgoing row.
            val settled = SystemClock.uptimeMillis() + 1000
            compose.waitUntil(5000) { SystemClock.uptimeMillis() > settled }
            val strip = bounds("geckoControlsStrip")
            val origin = IntArray(2).also { compose.activity.window.decorView.getLocationOnScreen(it) }
            instrumentation.uiAutomation.executeShellCommand("input tap ${origin[0] + strip.center.x.toInt()} ${origin[1] + strip.center.y.toInt()}").close()
            waitFor("the toolbar after a tap", 5000) { shown("geckoBack") }
            assertTrue("The toolbar stays while the page finishes coasting", runCatching { waitFor("folded", 1000) { !shown("geckoBack") } }.isFailure)
            assertTrue("Still on the page", gecko.page.url.contains("addons.mozilla.org"))
        } finally { end() }
    }

    @Test fun browsesInsideRaticodeWithTabsProfilesFavoritesAndRules() {
        val gecko = start()
        try {
            // Layout: the controls and the address on one row, Gecko's page down to Raticode's bar.
            val address = bounds("geckoAddress"); val content = bounds("geckoContent"); val bar = bounds("raticodeBar")
            val touch = with(compose.density) { 48.dp.toPx() }
            for (tag in listOf("geckoBack", "geckoTabs", "geckoReload", "geckoMenu")) {
                val control = bounds(tag)
                assertEquals("$tag beside the address", address.center.y, control.center.y, 1f)
                assertTrue("$tag above the page", control.bottom <= content.top + 1)
                assertTrue("$tag is a full target", control.width >= touch - 1 && control.height >= touch - 1)
            }
            assertEquals("Nothing between the page and Raticode's bar", bar.top, content.bottom, 1f)

            assumeTrue("Needs the emulator's internet", online(gecko))
            assertTrue("Gecko reports the page as secure", gecko.page.secure)
            waitFor("Gecko's view is on screen") { shown("geckoView") }
            assertEquals("Gecko's page is laid out above Raticode's bar", bar.top, bounds("geckoView").bottom, 1f)

            // Back, forward and reload.
            compose.runOnUiThread { gecko.go("https://example.com/?second") }
            waitFor("second page") { gecko.page.url.endsWith("?second") && !gecko.page.loading && gecko.page.canBack }
            compose.onNodeWithTag("geckoBack").performClick()
            waitFor("back") { gecko.page.url == "https://example.com/" && gecko.page.canForward }
            compose.onNodeWithTag("geckoForward").performClick()
            waitFor("forward") { gecko.page.url.endsWith("?second") }
            compose.onNodeWithTag("geckoReload").performClick()
            waitFor("reload") { !gecko.page.loading }

            // Tabs keep their own pages.
            val first = gecko.active!!
            compose.onNodeWithTag("geckoTabs").performClick()
            waitFor("tab sheet") { shown("geckoNewTab") }
            compose.onNodeWithTag("geckoNewTab").performClick()
            waitFor("second tab") { gecko.tabs.size == 2 && gecko.active != first }
            compose.runOnUiThread { gecko.go("https://www.iana.org/help/example-domains") }
            waitFor("second tab's page", 45000) { gecko.page.url.contains("iana.org") && !gecko.page.loading }
            compose.runOnUiThread { gecko.select(first) }
            waitFor("first tab again") { gecko.page.url.endsWith("?second") }
            assertEquals(2, gecko.tabs.size)

            // Favorites and history belong to a profile.
            compose.runOnUiThread { gecko.toggleBookmark() }
            assertTrue(gecko.isBookmarked(gecko.page.url))
            assertTrue(gecko.history.any { it.url.contains("example.com") })
            val personal = gecko.bookmarks.size
            compose.runOnUiThread { assertTrue(gecko.addProfile("Work")) }
            waitFor("the new profile") { gecko.profile.name == "Work" && gecko.tabs.size == 1 }
            assertEquals("A new profile starts empty", 0, gecko.bookmarks.size)
            assertTrue(gecko.page.url == BrowserRules.HOME)
            compose.runOnUiThread { gecko.switchProfile(GeckoRules.DEFAULT_PROFILE) }
            waitFor("back to Personal") { gecko.tabs.size == 2 && gecko.bookmarks.size == personal }

            // Rules: internal and local addresses never load, and a bad certificate can't be passed.
            val before = gecko.page.url
            // go() refuses these on the spot, with a notice, and never hands them to Gecko.
            for (address in listOf("about:config", "file:///system/etc/hosts")) {
                var notice: String? = null
                compose.runOnUiThread { gecko.notice = null; gecko.go(address); notice = gecko.notice }
                assertNotNull("$address is refused", notice)
                assertEquals("$address stays closed", before, gecko.page.url)
            }
            compose.runOnUiThread { gecko.go("https://expired.badssl.com/") }
            // A live site, so a slow or failed network shows up here as a different page.
            waitShowing("the certificate refusal", 45000, { gecko.page.let { "title='${it.title}' url='${it.url}' loading=${it.loading}" } }) {
                gecko.page.title == "This connection isn't private"
            }
            assertFalse(gecko.page.secure)
        } finally { end() }
    }

    @Test fun tabsOpenedByPagesAndExtensionsKeepTheLimitAndDesktopSites() {
        val gecko = start()
        try {
            compose.runOnUiThread { gecko.setDesktopSites(true) }
            var opened: org.mozilla.geckoview.GeckoSession? = null
            compose.runOnUiThread { opened = gecko.openedTab("https://example.com/", gecko.saved.currentProfile); opened!!.open(gecko.runtime) }
            assertEquals("A page's new tab honours Desktop sites", org.mozilla.geckoview.GeckoSessionSettings.USER_AGENT_MODE_DESKTOP, opened!!.settings.userAgentMode)
            compose.runOnUiThread { gecko.setDesktopSites(false); repeat(BrowserRules.MAX_TABS) { gecko.newTab() } }
            assertEquals(BrowserRules.MAX_TABS, gecko.saved.tabs.size)
            var refused: org.mozilla.geckoview.GeckoSession? = opened
            compose.runOnUiThread { gecko.notice = null; refused = gecko.openedTab("https://example.com/", gecko.saved.currentProfile) }
            assertEquals("No tab past the limit", null, refused)
            assertEquals(BrowserRules.MAX_TABS, gecko.saved.tabs.size)
        } finally {
            compose.runOnUiThread { gecko.setDesktopSites(false); gecko.tabs.map { it.id }.forEach(gecko::close) }
            end()
        }
    }

    private fun latest(slug: String): String {
        val connection = URL("https://addons.mozilla.org/api/v5/addons/addon/$slug/").openConnection() as HttpURLConnection
        return try {
            JSONObject(connection.inputStream.bufferedReader().readText()).getJSONObject("current_version").getJSONObject("file").getString("url")
        } finally { connection.disconnect() }
    }

    /** Installs [slug] from Mozilla's site, answering Raticode's permission dialog; null when Gecko refused it. */
    private fun install(gecko: GeckoBrowser, slug: String): GeckoBrowser.Extension? {
        val known = gecko.extensions.map { it.id }.toSet()
        val url = latest(slug)
        assertTrue(url, GeckoRules.installable(url))
        compose.runOnUiThread { gecko.notice = null; gecko.install(url) }
        var prompt: GeckoBrowser.Ask.Install? = null
        waitFor("$slug to install or fail", 90000) {
            (gecko.asks.firstOrNull() as? GeckoBrowser.Ask.Install)?.let { ask ->
                prompt = ask
                compose.runOnUiThread { gecko.answered(ask); ask.answer(true) }
            }
            url !in gecko.installing
        }
        waitFor("$slug listed or refused", 15000) { gecko.extensions.any { it.id !in known } || gecko.notice != null }
        val added = gecko.extensions.firstOrNull { it.id !in known }
        Log.i("GeckoExtensions", "$slug: " + (added?.let { "installed ${it.version} enabled=${it.enabled} button=${it.action != null} options=${it.options != null}" } ?: "refused: ${gecko.notice}") +
            " permissions=${prompt?.permissions?.size} origins=${prompt?.origins?.size}")
        return added
    }

    private fun geckoView(view: View): GeckoView? = when (view) {
        is GeckoView -> view
        is ViewGroup -> (0 until view.childCount).firstNotNullOfOrNull { geckoView(view.getChildAt(it)) }
        else -> null
    }

    /** The share of light pixels on the page as Gecko drew it. */
    private fun lightShare(): Double {
        var bitmap: Bitmap? = null; var failure: Throwable? = null
        // Right after a reload the compositor can briefly refuse a capture.
        for (attempt in 1..20) {
            val latch = CountDownLatch(1)
            compose.runOnUiThread { geckoView(compose.activity.window.decorView)!!.capturePixels().accept({ bitmap = it; latch.countDown() }, { failure = it; latch.countDown() }) }
            assertTrue("Gecko drew the page", latch.await(30, TimeUnit.SECONDS))
            if (bitmap != null) break
            SystemClock.sleep(400)
        }
        val shot = bitmap ?: throw AssertionError("capturePixels failed: $failure")
        var light = 0; var total = 0
        for (x in 0 until shot.width step 20) for (y in 0 until shot.height step 20) {
            val pixel = shot.getPixel(x, y); total++
            if ((android.graphics.Color.red(pixel) + android.graphics.Color.green(pixel) + android.graphics.Color.blue(pixel)) / 3 > 128) light++
        }
        return light.toDouble() / total
    }

    private fun screen(): Bitmap = instrumentation.uiAutomation.takeScreenshot() ?: throw AssertionError("no screenshot")
    private fun screencap(name: String) = instrumentation.uiAutomation.executeShellCommand("screencap -p /data/local/tmp/$name.png")
        .use { android.os.ParcelFileDescriptor.AutoCloseInputStream(it).readBytes() }

    /**
     * How many distinct colors (coarsely binned) the real screen shows inside [tag]. The popup's sheet covers the page, so
     * a popup that loaded but wasn't drawn shows only the sheet's own background: one or two colors.
     */
    private fun colorsIn(tag: String): Int {
        compose.waitForIdle() // lets the sheet's slide-in run on the test's clock
        val shot = screen()
        val area = compose.onNodeWithTag(tag, useUnmergedTree = true).fetchSemanticsNode().boundsInWindow
        val seen = HashSet<Int>()
        for (x in area.left.toInt().coerceAtLeast(0) until minOf(area.right.toInt(), shot.width) step 6)
            for (y in area.top.toInt().coerceAtLeast(0) until minOf(area.bottom.toInt(), shot.height) step 6) seen.add(shot.getPixel(x, y) and 0xF0F0F0)
        return seen.size
    }

    /** Delete asks before a profile and everything in it goes; Keep leaves it. Needs no internet. */
    @Test fun deletingAProfileAsksFirst() {
        val gecko = start()
        try {
            compose.runOnUiThread { assertTrue(gecko.addProfile("Work")) }
            waitFor("the new profile") { gecko.profile.name == "Work" }
            compose.onNodeWithTag("geckoMenu").performClick()
            waitFor("menu") { shown("geckoMenuSheet") }
            compose.onNode(hasText("Profiles")).performClick()
            waitFor("profiles sheet") { shown("geckoProfilesSheet") }
            assertFalse("The default profile has no Delete", shown("geckoProfileDelete-Personal"))

            compose.onNodeWithTag("geckoProfileDelete-Work").performClick()
            waitFor("the delete question") { shown("geckoDeleteProfile") }
            compose.onNode(hasText("Delete Work?")).assertExists()
            compose.onNode(hasText(GeckoRules.DELETE_PROFILE_TEXT)).assertExists()
            compose.onNodeWithTag("geckoDeleteProfileKeep").performClick()
            waitFor("the question closed") { !shown("geckoDeleteProfile") }
            assertTrue("Keep leaves the profile", gecko.saved.profiles.any { it.name == "Work" })
            assertEquals("Keep doesn't switch profiles", "Work", gecko.profile.name)

            compose.onNodeWithTag("geckoProfileDelete-Work").performClick()
            waitFor("the delete question again") { shown("geckoDeleteProfileConfirm") }
            compose.onNodeWithTag("geckoDeleteProfileConfirm").performClick()
            waitFor("the profile deleted") { gecko.saved.profiles.none { it.name == "Work" } }
            assertEquals(GeckoRules.DEFAULT_PROFILE, gecko.saved.currentProfile)
        } finally { end() }
    }

    /**
     * The Open button of an installed extension, run alone in a fresh app (`-e class …#opensExtensionsFromTheOpenButton`),
     * so no extension has opened a tab of its own first. Before the fix Gecko was never told which tab was in view, and
     * the button press found no tab and quietly did nothing.
     */
    @Test fun opensExtensionsFromTheOpenButton() {
        val gecko = start()
        try {
            assumeTrue("Needs the emulator's internet", online(gecko))
            // Start with no extensions, whatever an earlier run left. uBlock removed in an earlier app session is the case
            // that once blanked the popup (ExtensionStartupCache), so this also runs right after that.
            compose.runOnUiThread { gecko.extensions.forEach(gecko::uninstall) }
            waitFor("leftover extensions removed", 20000) { gecko.extensions.isEmpty() }
            val ublock = install(gecko, "ublock-origin")
            assertTrue("uBlock Origin installed: ${gecko.notice}", ublock != null && ublock.enabled)
            waitFor("uBlock's button", 30000) { gecko.extensions.first { it.id == ublock!!.id }.action != null }
            fun openFromSheet() {
                compose.onNodeWithTag("geckoMenu").performClick()
                waitFor("menu") { shown("geckoMenuSheet") }
                compose.onNode(hasText("Extensions")).performClick()
                waitFor("extensions sheet") { shown("geckoExtensionsSheet") }
                compose.onNode(hasScrollToNodeAction()).performScrollToNode(hasTestTag("geckoOpen-${ublock!!.id}"))
                compose.onNodeWithTag("geckoOpen-${ublock.id}").performClick()
            }

            // On a page: the real Open button closes the sheet and shows uBlock's popup, drawn over the page.
            openFromSheet()
            waitFor("uBlock's popup from Open", 20000) { gecko.popup != null && shown("geckoPopupView") }
            assertFalse("The Extensions sheet closed", shown("geckoExtensionsSheet"))
            // Raticode's part, every time: the popup's page loads and GeckoView puts its frames on screen. uBlock's part:
            // its popup stays invisible until uBlock's background script answers it, and on a busy phone the first
            // popup after installing can ask before that script is ready and then stays blank for good (twice in full
            // runs, each with uBlock's own storage call getting no answer). Opening it again asks uBlock again.
            var colors = 0
            var drawn = false
            for (attempt in 1..3) {
                if (attempt > 1) {
                    compose.runOnUiThread { gecko.closePopup() }
                    waitFor("popup closed") { !shown("geckoPopup") }
                    openFromSheet()
                    waitFor("uBlock's popup from Open, try $attempt", 20000) { gecko.popup != null && shown("geckoPopupView") }
                }
                waitFor("the popup's page loaded", 20000) { gecko.popupLoaded }
                // The emulator draws in software; on a busy computer the first frame took over 20 s.
                waitFor("GeckoView drew the popup", 60000) { gecko.popupDrawn }
                drawn = runCatching { waitFor("the popup drew its page", 30000) { colors = colorsIn("geckoPopupView"); colors > 6 } }.isSuccess
                Log.i("GeckoExtensions", "popup on a page, try $attempt: loaded=${gecko.popupLoaded}, frame=${gecko.popupDrawn}, $colors colors")
                if (drawn) break
            }
            screencap("raticode-gecko-extension-popup")
            assertTrue("uBlock's popup drew its page within 3 tries ($colors colors)", drawn)
            compose.runOnUiThread { gecko.closePopup() }
            waitFor("popup closed") { !shown("geckoPopup") }

            // On a new tab's start page, which has no page session until Open needs one.
            compose.runOnUiThread { gecko.newTab() }
            waitFor("start page") { gecko.page.url == BrowserRules.HOME }
            openFromSheet()
            waitFor("uBlock's popup on the start page", 20000) { gecko.popup != null && shown("geckoPopupView") }
            waitFor("the start page's popup loaded", 20000) { gecko.popupLoaded }
            waitFor("GeckoView drew the start page's popup", 60000) { gecko.popupDrawn }
            waitFor("the start page's popup drew", 60000) { colorsIn("geckoPopupView") > 6 }
            assertEquals("The start page stays the start page", BrowserRules.HOME, gecko.page.url)
            compose.runOnUiThread { gecko.closePopup() }
            waitFor("popup closed") { !shown("geckoPopup") }

            // In a private tab extensions don't run: Open says so under the row, and nothing opens.
            compose.runOnUiThread { gecko.newTab(private = true) }
            waitFor("private tab") { gecko.activeIsPrivate }
            openFromSheet()
            waitFor("the private-tab message") { shown("geckoOpenMessage-${ublock!!.id}") }
            SystemClock.sleep(1000)
            assertEquals("No popup from a private tab", null, gecko.popup)
            compose.onNode(hasText("private tabs", substring = true)).assertExists()

            // Remove asks first: Keep leaves uBlock installed, and only Remove extension uninstalls it.
            compose.onNode(hasScrollToNodeAction()).performScrollToNode(hasTestTag("geckoRemove-${ublock!!.id}"))
            compose.onNodeWithTag("geckoRemove-${ublock.id}").performClick()
            waitFor("the remove question") { shown("geckoRemoveExtension") }
            compose.onNode(hasText(GeckoRules.removeExtensionTitle(ublock.name))).assertExists()
            compose.onNodeWithTag("geckoRemoveExtensionKeep").performClick()
            waitFor("the question closed") { !shown("geckoRemoveExtension") }
            assertTrue("Keep leaves it installed", gecko.extensions.any { it.id == ublock.id })
            compose.onNodeWithTag("geckoRemove-${ublock.id}").performClick()
            waitFor("the remove question again") { shown("geckoRemoveExtensionConfirm") }
            compose.onNodeWithTag("geckoRemoveExtensionConfirm").performClick()
            waitFor("uBlock removed", 20000) { gecko.extensions.none { it.id == ublock.id } }
        } finally {
            compose.runOnUiThread { gecko.closePopup(); gecko.extensions.forEach(gecko::uninstall); gecko.tabs.map { it.id }.forEach(gecko::close) }
            runCatching { waitFor("extensions removed", 10000) { gecko.extensions.isEmpty() } }
            end()
        }
    }

    @Test fun installsAndRunsFirefoxExtensions() {
        val gecko = start()
        try {
            assumeTrue("Needs the emulator's internet", online(gecko))
            waitFor("the view") { shown("geckoView") }
            var before = 0.0
            waitFor("example.com drew, light", 20000) { before = lightShare(); before > 0.5 }
            Log.i("GeckoExtensions", "light share before Dark Reader: $before")

            // Dark Reader really changes how pages draw.
            val dark = install(gecko, "darkreader")
            assertTrue("Dark Reader installed: ${gecko.notice}", dark != null && dark.enabled)
            compose.runOnUiThread { gecko.reload() }
            waitFor("reloaded") { !gecko.page.loading }
            var after = before
            waitFor("Dark Reader darkens the page", 30000) { after = lightShare(); after < 0.3 }
            Log.i("GeckoExtensions", "light share after Dark Reader: $after")

            // Turned off, it stops.
            compose.runOnUiThread { gecko.setEnabled(gecko.extensions.first { it.id == dark!!.id }, false) }
            waitFor("disabled") { gecko.extensions.first { it.id == dark!!.id }.enabled.not() }
            SystemClock.sleep(1500)
            compose.runOnUiThread { gecko.go("https://example.com/?off") }
            waitFor("a fresh load") { gecko.page.url.endsWith("?off") && !gecko.page.loading }
            var off = 0.0
            val light = runCatching { waitFor("the page is light again", 20000) { off = lightShare(); off > 0.5 } }
            Log.i("GeckoExtensions", "light share with Dark Reader off: $off; enabled=${gecko.extensions.first { it.id == dark!!.id }.enabled}")
            light.getOrThrow()

            // uBlock Origin installs, and its toolbar button opens its popup inside Raticode.
            val ublock = install(gecko, "ublock-origin")
            assertTrue("uBlock Origin installed: ${gecko.notice}", ublock != null && ublock.enabled)
            waitFor("uBlock's button", 30000) { gecko.extensions.first { it.id == ublock!!.id }.action != null }
            compose.runOnUiThread { gecko.extensions.first { it.id == ublock!!.id }.action!!.click() }
            waitFor("uBlock's popup", 20000) { gecko.popup != null }
            waitFor("the popup on screen", 10000) { shown("geckoPopup") }
            compose.runOnUiThread { gecko.closePopup() }

            // The way a user does it: search Mozilla's catalogue from Extensions in the menu, tap Add, then approve Raticode's dialog.
            val guid = JSONObject(URL("https://addons.mozilla.org/api/v5/addons/addon/sponsorblock/").readText()).getString("guid")
            compose.onNodeWithTag("geckoMenu").performClick()
            waitFor("menu") { shown("geckoMenuSheet") }
            compose.onNode(hasText("Extensions")).performClick()
            waitFor("extensions sheet") { shown("geckoExtensionSearch") }
            compose.onNodeWithTag("geckoExtensionSearch").performTextInput("SponsorBlock")
            compose.onNodeWithTag("geckoExtensionSearch").performImeAction()
            waitFor("search results", 30000) { compose.onAllNodes(hasText("From Firefox Add-ons")).fetchSemanticsNodes().isNotEmpty() }
            compose.onNode(hasScrollToNodeAction()).performScrollToNode(hasTestTag("geckoInstall-$guid"))
            compose.onNodeWithTag("geckoInstall-$guid").performClick()
            waitFor("the permission dialog", 60000) { shown("geckoInstallAllow") }
            compose.onNodeWithTag("geckoInstallAllow").performClick()
            waitFor("SponsorBlock added", 30000) { gecko.extensions.any { it.id == guid && it.enabled } }
        } finally {
            compose.runOnUiThread { gecko.extensions.forEach(gecko::uninstall) }
            runCatching { waitFor("extensions removed", 10000) { gecko.extensions.isEmpty() } }
            end()
        }
    }
}
