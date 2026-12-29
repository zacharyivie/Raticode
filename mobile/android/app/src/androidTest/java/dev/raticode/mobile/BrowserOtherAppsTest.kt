package dev.raticode.mobile

import android.app.Application
import android.app.Instrumentation
import android.content.Intent
import android.os.ParcelFileDescriptor
import android.os.SystemClock
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onAllNodesWithTag
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.browser.BrowserRules
import dev.raticode.mobile.browser.BrowserRuntime
import dev.raticode.mobile.browser.GeckoBrowser
import dev.raticode.mobile.ui.BrowserPage
import dev.raticode.mobile.ui.RaticodeTheme
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Rule
import org.junit.Test
import org.mozilla.geckoview.GeckoRuntimeSettings
import org.mozilla.geckoview.GeckoSession
import java.net.InetAddress
import java.net.ServerSocket
import java.util.concurrent.CopyOnWriteArrayList
import kotlin.concurrent.thread

/**
 * Links to other apps on a page in either built-in browser, tapped with a real finger tap. Most checks catch what Raticode
 * starts before Android opens it; the last ones let the phone's own Phone and Maps apps open. No internet is needed.
 */
class BrowserOtherAppsTest {
    @get:Rule val compose = createAndroidComposeRule<MainActivity>()
    private val instrumentation get() = InstrumentationRegistry.getInstrumentation()
    private val app get() = instrumentation.targetContext.applicationContext as Application
    private val started = CopyOnWriteArrayList<Intent>()
    private val catcher = object : Instrumentation.ActivityMonitor() {
        override fun onStartActivity(intent: Intent): Instrumentation.ActivityResult { started += intent; return Instrumentation.ActivityResult(0, null) }
    }
    private var server: ServerSocket? = null
    private lateinit var chromium: BrowserRuntime
    private var gecko: GeckoBrowser? = null

    private fun waitFor(what: String, timeout: Long = 20000, condition: () -> Boolean) {
        val deadline = SystemClock.uptimeMillis() + timeout
        while (!runCatching { compose.waitForIdle(); condition() }.getOrDefault(false)) {
            if (SystemClock.uptimeMillis() > deadline) throw AssertionError("$what; title='${title()}' started=$started")
            SystemClock.sleep(100)
        }
    }
    private fun shown(tag: String) = compose.onAllNodesWithTag(tag).fetchSemanticsNodes().isNotEmpty()
    private fun text(text: String) = compose.onAllNodesWithText(text).fetchSemanticsNodes().isNotEmpty()
    private fun shell(command: String) = instrumentation.uiAutomation.executeShellCommand(command)
        .use { ParcelFileDescriptor.AutoCloseInputStream(it).readBytes().decodeToString() }
    private fun title() = gecko?.page?.title ?: chromium.page.title
    private fun tabs() = gecko?.tabs?.size ?: chromium.tabs.size

    private fun show(engine: String, private: Boolean = false) {
        compose.runOnUiThread {
            chromium = BrowserRuntime.get(app)
            chromium.setEngine(engine)
            chromium.tabs.map { it.id }.forEach(chromium::close)
            if (engine == BrowserRules.ENGINE_GECKO) gecko = GeckoBrowser.get(app).also { g -> g.tabs.map { it.id }.forEach(g::close); g.asks.clear(); g.notice = null }
            if (private) gecko?.newTab(private = true) ?: chromium.newTab(private = true)
            val client = TestClients.make(app)
            compose.activity.setContent { RaticodeTheme { Box(Modifier.fillMaxSize().safeDrawingPadding()) { BrowserPage(client, null) {} } } }
        }
        waitFor("the browser") { shown(if (gecko != null) "geckoPage" else "browserContent") }
    }

    /** Shows [html] as a page of a shop. Gecko reads it from the phone's loopback address, Android's WebView is handed it as a secure page. */
    private fun open(html: String) {
        val page = "<!doctype html><meta name=viewport content='width=device-width'><title>Shop</title>$html"
        val g = gecko
        if (g == null) {
            // A tab gets its WebView with its first address. This one needs no network and can't fail, and it has finished
            // before the shop loads, so no error or late event of its own can replace the shop.
            compose.runOnUiThread { chromium.go("about:blank#shop") }
            waitFor("the WebView") { chromium.page.url == "about:blank#shop" && !chromium.page.loading }
            // The WebView asks the page's address for its icon. Nothing listens there, so that ends at once with no name lookup.
            val closed = ServerSocket(0, 1, InetAddress.getByName("127.0.0.1")).use { it.localPort }
            compose.runOnUiThread { chromium.view(chromium.active!!)!!.loadDataWithBaseURL("https://127.0.0.1:$closed/", page, "text/html", "utf-8", null) }
        } else {
            server?.close()
            val socket = ServerSocket(0, 8, InetAddress.getByName("127.0.0.1")).also { server = it }
            thread(isDaemon = true) {
                runCatching { while (true) socket.accept().use { client ->
                    val request = client.getInputStream().bufferedReader().readLine().orEmpty()
                    val body = (if ("/ " in request) page else "").toByteArray()
                    client.getOutputStream().write("HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nContent-Length: ${body.size}\r\nConnection: close\r\n\r\n".toByteArray() + body)
                } }
            }
            compose.runOnUiThread {
                g.session ?: g.go("about:blank")
                g.runtime.settings.setAllowInsecureConnections(GeckoRuntimeSettings.ALLOW_ALL)
            }
            waitFor("a Gecko tab") { g.session != null }
            compose.runOnUiThread { g.session!!.load(GeckoSession.Loader().uri("http://127.0.0.1:${socket.localPort}/").flags(GeckoSession.LOAD_FLAGS_BYPASS_LOAD_URI_DELEGATE)) }
        }
        waitFor("the shop page") { title() == "Shop" && !(g?.page?.loading ?: chromium.page.loading) }
        SystemClock.sleep(1000)
    }

    /** Rows of links, 60 CSS pixels each, for [tap]. */
    private fun links(vararg hrefs: String) = "<body style='margin:0;font:20px sans-serif'>" + hrefs.joinToString("") {
        "<a href=\"${it.replace("&", "&amp;")}\" style='display:block;height:60px;line-height:60px;padding-left:16px'>${it.take(34).replace("&", "&amp;")}</a>" }

    private fun tap(row: Int) {
        val area = compose.onNodeWithTag(if (gecko != null) "geckoContent" else "browserContent").fetchSemanticsNode().boundsInRoot
        val origin = IntArray(2).also { compose.activity.window.decorView.getLocationOnScreen(it) }
        val density = compose.activity.resources.displayMetrics.density
        shell("input tap ${(origin[0] + area.left + 100 * density).toInt()} ${(origin[1] + area.top + (row * 60 + 30) * density).toInt()}")
    }
    /** Taps [row] until Raticode starts something; a freshly started engine can drop a tap. */
    private fun tapStarts(row: Int): Intent {
        started.clear()
        for (attempt in 1..4) { tap(row); if (runCatching { waitFor("", 4000) { started.isNotEmpty() } }.isSuccess) break }
        waitFor("tapping row $row opened an app", 100) { started.isNotEmpty() }
        SystemClock.sleep(500)
        return started.single()
    }
    private fun tapAsks(row: Int) {
        for (attempt in 1..4) { tap(row); if (runCatching { waitFor("", 4000) { text("Open another app?") } }.isSuccess) break }
        waitFor("tapping row $row asked", 100) { text("Open another app?") }
    }
    private fun catching(check: () -> Unit) {
        instrumentation.addMonitor(catcher)
        try { check() } finally { instrumentation.removeMonitor(catcher) }
    }

    @After fun end() {
        server?.close()
        compose.runOnUiThread {
            gecko?.let { it.runtime.settings.setAllowInsecureConnections(GeckoRuntimeSettings.HTTPS_ONLY); it.tabs.map { tab -> tab.id }.forEach(it::close) }
            chromium.setEngine(BrowserRules.ENGINE_RATICODE)
            chromium.tabs.map { it.id }.forEach(chromium::close)
        }
    }

    private fun plainLinks(engine: String) = catching {
        show(engine)
        val plain = listOf("tel:+1-555-010-0100", "sms:+15550100?body=Hi", "mailto:shop@example.com?subject=Hi", "geo:0,0?q=1+Main+St", "https://www.google.com/maps/search/?api=1&query=1+Main+St")
        open(links(*plain.toTypedArray(), "intent:0,0?q=2+Main+St#Intent;scheme=geo;package=com.google.android.apps.maps;component=dev.raticode.mobile/.MainActivity;end"))
        if (gecko != null) Screenshots.take("raticode-browser-links.png")
        (plain + "geo:0,0?q=2+Main+St").forEachIndexed { row, address ->
            val intent = tapStarts(row)
            assertEquals(address, intent.dataString)
            assertEquals(Intent.ACTION_VIEW, intent.action)
            assertTrue(intent.hasCategory(Intent.CATEGORY_BROWSABLE))
            assertNull(intent.component); assertNull(intent.selector); assertNull(intent.`package`)
            assertFalse("No question for $address", text("Open another app?"))
        }
        assertEquals("The page stayed", "Shop", title())
        assertEquals(1, tabs())
    }

    private fun otherWays(engine: String) = catching {
        show(engine)
        val row = "style='display:block;height:60px;border:0;padding:0;margin:0;width:100%'"
        open("<body style='margin:0;font:20px sans-serif'><a target=_blank href='tel:5550101' $row>New tab</a><button $row onclick=\"location.href='tel:5550102'\">Script</button>" +
            "<iframe $row srcdoc=\"<body style='margin:0'><a href='tel:5550103' style='display:block;height:60px'>Frame</a>\"></iframe>")
        listOf("tel:5550101", "tel:5550102", "tel:5550103").forEachIndexed { at, address -> assertEquals(address, tapStarts(at).dataString) }
        waitFor("no empty tab is left") { tabs() == 1 && title() == "Shop" }
    }

    private fun asksFirst(engine: String) = catching {
        show(engine)
        open(links("slack://open", "tel:*21*5550100#"))
        tapAsks(0)
        Screenshots.take("raticode-browser-app-question-$engine.png")
        assertTrue("Nothing opens before the answer", started.isEmpty())
        compose.onNodeWithText("Cancel").performClick()
        waitFor("the question closed") { !text("Open another app?") }
        assertTrue(started.isEmpty())
        tapAsks(0)
        compose.onNodeWithText("Open").performClick()
        waitFor("the app opened") { started.isNotEmpty() }
        assertEquals("slack://open", started.single().dataString)
        started.clear()
        // Gecko's engine itself ignores a tap on a number with * or #; Android's WebView passes it on, and Raticode asks.
        if (gecko != null) { tap(1); SystemClock.sleep(2500) }
        else {
            tapAsks(1)
            compose.onNodeWithText("Cancel").performClick()
            waitFor("the question closed") { !text("Open another app?") }
        }
        assertTrue("A phone code never opens by itself", started.isEmpty())
        // Nobody touched the page: it can't open or even offer an app.
        open("<body><script>setTimeout(function(){location.href='tel:5550100'},300)</script>")
        waitFor("the notice") { text("Raticode's browser stopped this page from opening another app.") }
        assertTrue("$started", started.isEmpty())
        assertFalse(text("Open another app?"))
    }

    private fun privateAsks(engine: String) = catching {
        show(engine, private = true)
        open(links("tel:5550100"))
        tapAsks(0)
        assertTrue(started.isEmpty())
        compose.onNodeWithText("Cancel").performClick()
    }

    @Test fun geckoOpensPhoneMessageMailAndMapLinksOnATap() = plainLinks(BrowserRules.ENGINE_GECKO)
    @Test fun chromiumOpensPhoneMessageMailAndMapLinksOnATap() = plainLinks(BrowserRules.ENGINE_RATICODE)
    @Test fun geckoOpensLinksInNewTabsScriptsAndFrames() = otherWays(BrowserRules.ENGINE_GECKO)
    @Test fun chromiumOpensLinksInNewTabsScriptsAndFrames() = otherWays(BrowserRules.ENGINE_RATICODE)
    @Test fun geckoAsksBeforeOtherAppsAndStopsAPageNobodyTapped() = asksFirst(BrowserRules.ENGINE_GECKO)
    @Test fun chromiumAsksBeforeOtherAppsAndStopsAPageNobodyTapped() = asksFirst(BrowserRules.ENGINE_RATICODE)
    @Test fun geckoPrivateTabsAsk() = privateAsks(BrowserRules.ENGINE_GECKO)
    @Test fun chromiumPrivateTabsAsk() = privateAsks(BrowserRules.ENGINE_RATICODE)

    /** The package Android shows on top. */
    private fun front() = Regex("""ResumedActivity[:=].*? ([\w.]+)/""").find(shell("dumpsys activity activities"))?.groupValues?.get(1).orEmpty()

    @Test fun thePhonesOwnPhoneAndMapsAppsOpenFromGecko() = realApps(BrowserRules.ENGINE_GECKO)
    @Test fun thePhonesOwnPhoneAndMapsAppsOpenFromChromium() = realApps(BrowserRules.ENGINE_RATICODE)

    private fun realApps(engine: String) {
        show(engine)
        val links = listOf("tel:+15550100", "geo:0,0?q=1+Main+St", "https://www.google.com/maps/search/?api=1&query=1+Main+St")
        open(links(*links.toTypedArray()))
        val mine = app.packageName
        var opened = 0
        links.forEachIndexed { row, address ->
            if (shell("pm path ${if (row == 0) "com.google.android.dialer" else "com.google.android.apps.maps"}").isBlank()) return@forEachIndexed
            for (attempt in 1..4) { tap(row); if (runCatching { waitFor("", 6000) { front().let { it.isNotEmpty() && it != mine } } }.isSuccess) break }
            assertTrue("$address opened another app", front() != mine)
            opened++
            SystemClock.sleep(6000)
            Screenshots.take("raticode-browser-opened-$engine-$row.png")
            // Back leads to the page again, as from any link.
            for (press in 1..5) { if (front() == mine) break; shell("input keyevent KEYCODE_BACK"); SystemClock.sleep(1500) }
            assertEquals("Back returned to Raticode", mine, front())
            waitFor("the page is still there") { title() == "Shop" }
        }
        assumeTrue("This emulator has no Phone or Maps app", opened > 0)
    }
}
