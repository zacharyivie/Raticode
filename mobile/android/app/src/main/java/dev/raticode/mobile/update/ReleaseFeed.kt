package dev.raticode.mobile.update

import dev.raticode.mobile.update.AppUpdateRules.Version
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.io.InputStream
import java.util.TreeMap

/**
 * Reads the phone's releases from GitHub: the `mobile-v` tags, each newer tag's release, and a release's checks file.
 * Network access and the answer cache are passed in, as [ApkDownload] takes its opener, so tests can drive every
 * answer GitHub gives without a server or SharedPreferences.
 */
class ReleaseFeed(
    private val fetch: (url: String, headers: Map<String, String>) -> Response,
    private val store: Store,
    private val now: () -> Long = System::currentTimeMillis,
) {
    /** One HTTP answer: status, the response headers, the body, and the address it finally came from after redirects. */
    class Response(
        val status: Int,
        headers: Map<String, String>,
        val body: InputStream,
        val finalUrl: String,
        private val release: () -> Unit = {},
    ) : AutoCloseable {
        /** Header names match whatever their case, as HTTP's do. */
        val headers: Map<String, String> = TreeMap<String, String>(String.CASE_INSENSITIVE_ORDER).apply { putAll(headers) }

        override fun close() {
            try { body.close() } finally { release() }
        }
    }

    /** Where the last answers and their ETags are kept between checks. */
    interface Store {
        fun get(key: String): String?
        /** Saves every entry together; a null value removes its key. */
        fun put(values: Map<String, String?>)
    }

    /** The newest published phone release newer than [installed], or null when there is none. */
    fun latestRelease(installed: Version): AppUpdateRules.Release? {
        val tags = cachedGet(AppUpdateRules.TAGS_URL, "tags") ?: return null
        for (version in AppUpdateRules.newerTags(tags, installed).take(AppUpdateRules.MAX_RELEASE_LOOKUPS)) {
            // A tag whose release is still a draft answers 404: it isn't out yet.
            val json = cachedGet(AppUpdateRules.releaseUrl(version), "release_json:$version") ?: continue
            AppUpdateRules.release(json, version)?.let { return it }
        }
        return null
    }

    /**
     * GET with GitHub's ETag: an unchanged answer comes back as 304 with no body. Without an account GitHub still
     * counts it against the 60 requests an hour per address, so the backoff and retryAt handle a rate limit.
     * Returns null for 404.
     */
    internal fun cachedGet(url: String, key: String): String? {
        val headers = linkedMapOf<String, String>()
        // Only an answer that is still cached can be reused, so the ETag goes out only with one.
        store.get("etag:$key")?.takeIf { store.get(key) != null }?.let { headers["If-None-Match"] = it }
        headers["Accept"] = "application/vnd.github+json"
        headers["X-GitHub-Api-Version"] = "2022-11-28"
        try {
            fetch(url, headers).use { answer ->
                return when (val status = answer.status) {
                    304 -> store.get(key)
                    200 -> {
                        val body = answer.body.readBytes().toString(Charsets.UTF_8)
                        store.put(mapOf(key to body, "etag:$key" to answer.headers["ETag"]))
                        body
                    }
                    404 -> null
                    else -> {
                        val at = now()
                        val retryAt = AppUpdateRules.retryAt(status, answer.headers["X-RateLimit-Remaining"],
                            answer.headers["X-RateLimit-Reset"], answer.headers["Retry-After"], at)
                        throw UpdateFailure(AppUpdateRules.httpProblem(status, retryAt, at), retryAt)
                    }
                }
            }
        } catch (error: IOException) {
            throw UpdateFailure("Couldn't reach GitHub to check for updates. Check your internet connection.")
        }
    }

    /** A release's checks file, refused when it isn't a 200 over HTTPS or grows past [MAX_CHECKS_BYTES]. */
    fun releaseChecks(url: String): String {
        try {
            fetch(url, emptyMap()).use { answer ->
                if (answer.status != 200) throw UpdateFailure("GitHub returned HTTP ${answer.status} for the release checks. Try again later.")
                if (!answer.finalUrl.startsWith("https://")) throw UpdateFailure("GitHub sent the release checks somewhere other than HTTPS.")
                val out = ByteArrayOutputStream()
                val buffer = ByteArray(8 * 1024)
                while (true) {
                    val read = answer.body.read(buffer)
                    if (read < 0) break
                    out.write(buffer, 0, read)
                    if (out.size() > MAX_CHECKS_BYTES) throw UpdateFailure("The release checks are larger than expected, so Raticode stopped.")
                }
                return out.toString(Charsets.UTF_8.name())
            }
        } catch (error: IOException) {
            throw UpdateFailure("Couldn't reach GitHub to download the update. Check your internet connection.")
        }
    }

    companion object {
        const val MAX_CHECKS_BYTES = 256 * 1024
    }
}
