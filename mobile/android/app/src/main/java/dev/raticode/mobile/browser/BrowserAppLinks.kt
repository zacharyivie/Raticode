package dev.raticode.mobile.browser

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.os.Build
import androidx.core.net.toUri
import dev.raticode.mobile.live.BrowserAddress

/**
 * Links in Raticode's two built-in browsers that another app opens: phone, message, mail and map links, and `intent:` or
 * an app's own links. [plainAddress] says which open at once after a tap, and [open] starts the app.
 */
internal object BrowserAppLinks {
    /** The extra an intent: link names its fallback page in. */
    const val FALLBACK_EXTRA = "browser_fallback_url"

    const val STOPPED = "Raticode's browser stopped this page from opening another app."
    const val ASK_TITLE = "Open another app?"
    const val ASK_TEXT = "This link leaves Raticode's browser and opens in another app on this phone:"

    private val NEVER = setOf("file", "content", "javascript", "data", "blob")
    private val SHOWS = setOf(Intent.ACTION_VIEW, Intent.ACTION_DIAL, Intent.ACTION_SENDTO)
    private const val GRANTS = Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION or
        Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION or Intent.FLAG_GRANT_PREFIX_URI_PERMISSION

    /** What came of [open]. */
    sealed interface Opened {
        data object App : Opened
        /** No app took the link; it names this https page to show instead. */
        data class Page(val url: String) : Opened
        /** Nothing opened, for the reason in [notice]. */
        data class Nothing(val notice: String) : Opened
    }

    /**
     * An intent: link parsed with its named component, selector and URI grants removed, or a view intent for any other
     * address. Either way only browsable activities may answer, in a task of their own. Null when the link doesn't
     * parse, or names a file or script: an intent: link can carry a `file:` address past [BrowserRules]' own check, and
     * Android ends an app that passes one on.
     */
    fun appIntent(url: String): Intent? {
        val intent = try {
            if (url.startsWith("intent:", ignoreCase = true)) Intent.parseUri(url, Intent.URI_INTENT_SCHEME).apply {
                component = null
                selector = null
                flags = flags and GRANTS.inv()
                // Raticode may place calls for its voice commands. A page's link never borrows that: it only shows the number.
                if (data?.scheme.equals("tel", ignoreCase = true)) action = Intent.ACTION_VIEW
            } else Intent(Intent.ACTION_VIEW, url.toUri())
        } catch (_: Exception) {
            return null
        }
        if (intent.data?.scheme?.lowercase() in NEVER) return null
        intent.addCategory(Intent.CATEGORY_BROWSABLE)
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        return intent
    }

    /**
     * The address a tapped link opens without a question, or null when the user is asked first. That is a phone number,
     * message, mail or map address (see [BrowserRules.opensOnTap]), or an intent: link that comes to no more than one.
     * An intent: link that carries anything else for the app, such as extras, asks.
     */
    fun plainAddress(url: String): String? {
        if (!url.startsWith("intent:", ignoreCase = true)) return url.takeIf(BrowserRules::opensOnTap)
        val intent = appIntent(url) ?: return null
        val extras = intent.extras?.keySet().orEmpty() - FALLBACK_EXTRA
        if (intent.action !in SHOWS || intent.type != null || extras.isNotEmpty()) return null
        return intent.dataString?.takeIf { BrowserRules.opensOnTap(it) || (BrowserRules.mapPage(it) && Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) }
    }

    /**
     * Opens [url] in the app it is for, in that app's own task. With [plain], only that address goes to the app and
     * nothing else the link carries. A web address goes to an app that claims it, never back to a browser.
     */
    fun open(context: Context, url: String, plain: String? = null): Opened {
        val link = appIntent(url) ?: return Opened.Nothing("This link to another app isn't valid.")
        val intent = if (plain == null) link else appIntent(plain) ?: link
        val web = intent.dataString?.takeIf { it.startsWith("https://", ignoreCase = true) || it.startsWith("http://", ignoreCase = true) }
        if (web != null && intent.`package` == null && Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) intent.addFlags(Intent.FLAG_ACTIVITY_REQUIRE_NON_BROWSER)
        return try { context.startActivity(intent); Opened.App } catch (_: ActivityNotFoundException) {
            (fallbackAddress(link.getStringExtra(FALLBACK_EXTRA)) ?: fallbackAddress(web?.let { BrowserRules.secureVersion(it) ?: it }))
                ?.let { Opened.Page(it) } ?: Opened.Nothing(NO_APP)
        } catch (_: RuntimeException) {
            // Another app's refusal, or a link too long to hand over. A page's link never ends Raticode.
            Opened.Nothing(NO_APP)
        }
    }

    /** Opens a map page the user tapped in an app that shows maps. False, with nothing opened, when only a browser would. */
    fun openMap(context: Context, url: String): Boolean =
        Build.VERSION.SDK_INT >= Build.VERSION_CODES.R && open(context, BrowserRules.secureVersion(url) ?: url) is Opened.App

    /** A link's fallback page, kept only when it is an https page the browser would load itself. */
    fun fallbackAddress(raw: String?): String? = raw?.takeIf { it.startsWith("https://") && BrowserAddress.isWeb(it) }

    private const val NO_APP = "No app on this phone opens this link."
}
