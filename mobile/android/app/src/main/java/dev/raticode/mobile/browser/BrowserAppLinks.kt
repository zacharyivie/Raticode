package dev.raticode.mobile.browser

import android.content.Intent
import androidx.core.net.toUri
import dev.raticode.mobile.live.BrowserAddress

/**
 * The Android intent behind a link to another app that the user agreed to open from the browser, and the page to load
 * instead when no app takes it. [BrowserRuntime.openApp] starts the intent and shows the notices.
 */
object BrowserAppLinks {
    /** The extra an intent: link names its fallback page in. */
    const val FALLBACK_EXTRA = "browser_fallback_url"

    private const val GRANTS = Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION or
        Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION or Intent.FLAG_GRANT_PREFIX_URI_PERMISSION

    /**
     * An intent: link parsed with its named component, selector and URI grants removed, or a view intent for any other
     * address. Either way only browsable activities may answer, and [fromActivity] false adds a new task. Null when the
     * link doesn't parse.
     */
    fun appIntent(url: String, fromActivity: Boolean): Intent? {
        val intent = try {
            if (url.startsWith("intent:", ignoreCase = true)) Intent.parseUri(url, Intent.URI_INTENT_SCHEME).apply {
                component = null
                selector = null
                flags = flags and GRANTS.inv()
            } else Intent(Intent.ACTION_VIEW, url.toUri())
        } catch (_: Exception) {
            return null
        }
        intent.addCategory(Intent.CATEGORY_BROWSABLE)
        if (!fromActivity) intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        return intent
    }

    /** A link's fallback page, kept only when it is an https page the browser would load itself. */
    fun fallbackAddress(raw: String?): String? = raw?.takeIf { it.startsWith("https://") && BrowserAddress.isWeb(it) }
}
