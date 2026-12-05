package dev.raticode.mobile.update

import dev.raticode.mobile.update.AppUpdateRules.Version
import java.io.ByteArrayInputStream
import java.io.IOException
import java.io.InputStream
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class ReleaseFeedTest {
    private val now = 1_800_000_000_000L
    private val checksUrl = "https://github.com/zacharyivie/Raticode/releases/download/mobile-v0.35.0/apk-checks.json"

    private class Request(val url: String, val headers: Map<String, String>)

    /** The answer cache, as SharedPreferences keeps it: a null value removes the key. */
    private class MemoryStore(val values: MutableMap<String, String> = mutableMapOf()) : ReleaseFeed.Store {
        override fun get(key: String) = values[key]
        override fun put(values: Map<String, String?>) {
            values.forEach { (key, value) -> if (value == null) this.values.remove(key) else this.values[key] = value }
        }
    }

    /** GitHub in memory: each address answers from [routes], and every request and closed answer is recorded. */
    private inner class FakeGitHub {
        val routes = mutableMapOf<String, (Request) -> ReleaseFeed.Response>()
        val requests = mutableListOf<Request>()
        var closed = 0

        fun answer(status: Int, body: String = "", headers: Map<String, String> = emptyMap(), finalUrl: String? = null): (Request) -> ReleaseFeed.Response =
            { request -> ReleaseFeed.Response(status, headers, ByteArrayInputStream(body.toByteArray()), finalUrl ?: request.url) { closed++ } }

        fun feed(store: ReleaseFeed.Store) = ReleaseFeed({ url, headers ->
            val request = Request(url, headers)
            requests += request
            (routes[url] ?: error("unexpected request for $url"))(request)
        }, store, { now })
    }

    private fun v(text: String) = Version.parse(text)!!

    private fun tags(vararg names: String) = JSONArray(names.map { JSONObject().put("ref", "refs/tags/$it") }).toString()

    private fun asset(name: String, version: String, size: Long) =
        JSONObject().put("name", name).put("size", size).put("state", "uploaded")
            .put("browser_download_url", "https://github.com/zacharyivie/Raticode/releases/download/mobile-v$version/$name")

    private fun release(version: String) =
        JSONObject().put("tag_name", "mobile-v$version").put("draft", false).put("prerelease", false).put("published_at", "2026-11-14T00:00:00Z")
            .put("assets", JSONArray(listOf(asset("raticode-mobile-$version.apk", version, 175_033_343), asset("apk-checks.json", version, 1926)))).toString()

    @Test fun a200IsStoredWithItsETagAndA304ReusesTheStoredBody() {
        val github = FakeGitHub()
        val store = MemoryStore()
        val body = tags("mobile-v0.35.0")
        github.routes[AppUpdateRules.TAGS_URL] = github.answer(200, body, mapOf("etag" to "W/\"abc\""))
        assertEquals(body, github.feed(store).cachedGet(AppUpdateRules.TAGS_URL, "tags"))
        assertEquals(body, store.values["tags"])
        // GitHub's header name is matched whatever its case.
        assertEquals("W/\"abc\"", store.values["etag:tags"])
        assertEquals("application/vnd.github+json", github.requests.last().headers["Accept"])
        assertEquals("2022-11-28", github.requests.last().headers["X-GitHub-Api-Version"])

        github.routes[AppUpdateRules.TAGS_URL] = github.answer(304)
        assertEquals(body, github.feed(store).cachedGet(AppUpdateRules.TAGS_URL, "tags"))
        assertEquals("W/\"abc\"", github.requests.last().headers["If-None-Match"])
        assertEquals(body, store.values["tags"])
        assertEquals(2, github.closed)
    }

    @Test fun a200WithoutAnETagForgetsTheOldOne() {
        val github = FakeGitHub()
        val store = MemoryStore(mutableMapOf("tags" to "old", "etag:tags" to "\"old\""))
        github.routes[AppUpdateRules.TAGS_URL] = github.answer(200, "new")
        assertEquals("new", github.feed(store).cachedGet(AppUpdateRules.TAGS_URL, "tags"))
        assertEquals(mapOf("tags" to "new"), store.values)
    }

    @Test fun ifNoneMatchGoesOutOnlyWhenTheBodyIsStillCached() {
        val github = FakeGitHub()
        github.routes[AppUpdateRules.TAGS_URL] = github.answer(200, "[]", mapOf("ETag" to "\"new\""))
        // An ETag whose body is gone: a 304 would leave nothing to show, so GitHub is asked for the whole answer.
        github.feed(MemoryStore(mutableMapOf("etag:tags" to "\"orphan\""))).cachedGet(AppUpdateRules.TAGS_URL, "tags")
        assertNull(github.requests.last().headers["If-None-Match"])
        github.feed(MemoryStore()).cachedGet(AppUpdateRules.TAGS_URL, "tags")
        assertNull(github.requests.last().headers["If-None-Match"])
        github.feed(MemoryStore(mutableMapOf("tags" to "[]", "etag:tags" to "\"kept\""))).cachedGet(AppUpdateRules.TAGS_URL, "tags")
        assertEquals("\"kept\"", github.requests.last().headers["If-None-Match"])
    }

    @Test fun aDraftReleaseAnswering404IsSkippedForTheNextNewerTag() {
        val github = FakeGitHub()
        val store = MemoryStore()
        github.routes[AppUpdateRules.TAGS_URL] = github.answer(200, tags("mobile-v0.34.0", "mobile-v0.35.0", "mobile-v0.36.0"))
        github.routes[AppUpdateRules.releaseUrl(v("0.36.0"))] = github.answer(404, "{\"message\":\"Not Found\"}")
        github.routes[AppUpdateRules.releaseUrl(v("0.35.0"))] = github.answer(200, release("0.35.0"), mapOf("ETag" to "\"r35\""))
        val found = github.feed(store).latestRelease(v("0.34.0"))!!
        assertEquals(v("0.35.0"), found.version)
        assertEquals(listOf(AppUpdateRules.TAGS_URL, AppUpdateRules.releaseUrl(v("0.36.0")), AppUpdateRules.releaseUrl(v("0.35.0"))), github.requests.map { it.url })
        // The draft leaves nothing cached; the published release is kept for the next check and the app's restart.
        assertNull(store.values["release_json:0.36.0"])
        assertEquals(release("0.35.0"), store.values["release_json:0.35.0"])
    }

    @Test fun noNewerTagMeansUpToDateWithoutAskingForReleases() {
        val github = FakeGitHub()
        github.routes[AppUpdateRules.TAGS_URL] = github.answer(200, tags("mobile-v0.34.0"))
        assertNull(github.feed(MemoryStore()).latestRelease(v("0.34.0")))
        assertEquals(1, github.requests.size)
    }

    @Test fun aRateLimitBecomesAFailureWithItsRetryTime() {
        val github = FakeGitHub()
        val reset = now / 1000 + 600
        github.routes[AppUpdateRules.TAGS_URL] = github.answer(403, "{\"message\":\"API rate limit exceeded\"}",
            mapOf("X-RateLimit-Remaining" to "0", "X-RateLimit-Reset" to reset.toString()))
        val store = MemoryStore(mutableMapOf("tags" to "[]", "etag:tags" to "\"kept\""))
        val failure = assertThrows(UpdateFailure::class.java) { github.feed(store).latestRelease(v("0.34.0")) }
        assertEquals(reset * 1000, failure.retryAt)
        assertEquals("GitHub is limiting update checks from this network. Raticode tries again in 10 min.", failure.message)
        // The refusal doesn't replace the cached answer.
        assertEquals(mapOf("tags" to "[]", "etag:tags" to "\"kept\""), store.values)
        assertEquals(1, github.closed)
    }

    @Test fun aRefusalWithoutRateLimitHeadersHasNoRetryTime() {
        val github = FakeGitHub()
        github.routes[AppUpdateRules.TAGS_URL] = github.answer(403)
        val failure = assertThrows(UpdateFailure::class.java) { github.feed(MemoryStore()).latestRelease(v("0.34.0")) }
        assertEquals(0L, failure.retryAt)
        assertEquals("GitHub refused the update check (HTTP 403). A VPN, proxy or firewall may be blocking it.", failure.message)
    }

    @Test fun beingOfflineSaysGitHubCouldNotBeReached() {
        val offline = ReleaseFeed({ _, _ -> throw IOException("Unable to resolve host \"api.github.com\"") }, MemoryStore(), { now })
        val failure = assertThrows(UpdateFailure::class.java) { offline.latestRelease(v("0.34.0")) }
        assertEquals("Couldn't reach GitHub to check for updates. Check your internet connection.", failure.message)
        assertEquals(0L, failure.retryAt)
        val checks = assertThrows(UpdateFailure::class.java) { offline.releaseChecks(checksUrl) }
        assertEquals("Couldn't reach GitHub to download the update. Check your internet connection.", checks.message)
    }

    @Test fun aConnectionThatDropsMidAnswerCachesNothing() {
        val dropping = object : InputStream() {
            override fun read(): Int = throw IOException("connection reset")
            override fun read(b: ByteArray, off: Int, len: Int): Int = throw IOException("connection reset")
        }
        var closed = false
        val store = MemoryStore()
        val feed = ReleaseFeed({ url, _ -> ReleaseFeed.Response(200, mapOf("ETag" to "\"x\""), dropping, url) { closed = true } }, store, { now })
        val failure = assertThrows(UpdateFailure::class.java) { feed.cachedGet(AppUpdateRules.TAGS_URL, "tags") }
        assertEquals("Couldn't reach GitHub to check for updates. Check your internet connection.", failure.message)
        assertTrue(store.values.isEmpty())
        assertTrue(closed)
    }

    @Test fun releaseChecksOver256KbAreRefused() {
        val github = FakeGitHub()
        github.routes[checksUrl] = github.answer(200, "x".repeat(ReleaseFeed.MAX_CHECKS_BYTES))
        assertEquals(ReleaseFeed.MAX_CHECKS_BYTES, github.feed(MemoryStore()).releaseChecks(checksUrl).length)
        github.routes[checksUrl] = github.answer(200, "x".repeat(ReleaseFeed.MAX_CHECKS_BYTES + 1))
        val failure = assertThrows(UpdateFailure::class.java) { github.feed(MemoryStore()).releaseChecks(checksUrl) }
        assertEquals("The release checks are larger than expected, so Raticode stopped.", failure.message)
        assertEquals(2, github.closed)
        // The checks file isn't cached or sent with GitHub API headers.
        assertTrue(github.requests.all { it.headers.isEmpty() })
    }

    @Test fun releaseChecksThatEndUpOffHttpsAreRefused() {
        val github = FakeGitHub()
        github.routes[checksUrl] = github.answer(200, "{}", finalUrl = "http://objects.githubusercontent.com/apk-checks.json")
        val failure = assertThrows(UpdateFailure::class.java) { github.feed(MemoryStore()).releaseChecks(checksUrl) }
        assertEquals("GitHub sent the release checks somewhere other than HTTPS.", failure.message)
        github.routes[checksUrl] = github.answer(200, "{}", finalUrl = "https://objects.githubusercontent.com/apk-checks.json")
        assertEquals("{}", github.feed(MemoryStore()).releaseChecks(checksUrl))
    }

    @Test fun releaseChecksMustAnswer200() {
        val github = FakeGitHub()
        github.routes[checksUrl] = github.answer(404)
        val failure = assertThrows(UpdateFailure::class.java) { github.feed(MemoryStore()).releaseChecks(checksUrl) }
        assertEquals("GitHub returned HTTP 404 for the release checks. Try again later.", failure.message)
    }
}
