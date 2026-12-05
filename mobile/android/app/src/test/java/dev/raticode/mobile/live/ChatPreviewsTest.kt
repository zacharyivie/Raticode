package dev.raticode.mobile.live

import java.util.Base64
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

/**
 * The source card reader: every field the desktop sends is cut to its cap, and a page image that isn't a listed
 * picture type, isn't valid base64 or is too large is refused before Android decodes anything. On the JVM the Android
 * bitmap classes are stubs that throw when called, so a null here also proves no decode was attempted.
 */
class ChatPreviewsTest {
    private fun dataUrl(type: String, bytes: ByteArray) = "data:$type;base64," + Base64.getEncoder().encodeToString(bytes)

    @Test fun parseCutsEveryFieldToItsCap() {
        val body = JSONObject().put("url", "https://example.com/" + "u".repeat(3000)).put("title", "t".repeat(500))
            .put("description", "d".repeat(900)).put("site_name", "s".repeat(200)).put("kind", "k".repeat(50))
        val preview = ChatPreviews.parse(body)
        assertEquals(2048, preview.url.length)
        assertTrue(preview.url.startsWith("https://example.com/u"))
        assertEquals("t".repeat(200), preview.title)
        assertEquals("d".repeat(300), preview.description)
        assertEquals("s".repeat(80), preview.siteName)
        assertEquals("k".repeat(20), preview.kind)
        assertNull(preview.thumbnail)
    }

    @Test fun parseKeepsFieldsAtOrUnderTheirCapsWhole() {
        val url = "https://example.com/" + "u".repeat(2048 - 20)
        val body = JSONObject().put("url", url).put("title", "t".repeat(200)).put("description", "A page.")
            .put("site_name", "s".repeat(80)).put("kind", "k".repeat(20))
        val preview = ChatPreviews.parse(body)
        assertEquals(url, preview.url)
        assertEquals("t".repeat(200), preview.title)
        assertEquals("A page.", preview.description)
        assertEquals("s".repeat(80), preview.siteName)
        assertEquals("k".repeat(20), preview.kind)
    }

    @Test fun parseOfAnEmptyReplyGivesAnEmptyCard() {
        val preview = ChatPreviews.parse(JSONObject())
        assertEquals(SourcePreview("", "", "", "", "", null), preview)
    }

    @Test fun anSvgOrOtherUnlistedTypeIsRefused() {
        val svg = "<svg xmlns=\"http://www.w3.org/2000/svg\"><script>alert(1)</script></svg>".toByteArray()
        for (type in listOf("image/svg+xml", "image/bmp", "image/x-icon", "image/tiff", "image/heic", "text/html",
            "application/octet-stream", "IMAGE/PNG", "image/png+xml"))
            assertNull(type, ChatPreviews.thumbnail(dataUrl(type, svg)))
        // A listed type without the base64 marker, or with parameters, isn't the form the desktop sends.
        assertNull(ChatPreviews.thumbnail("data:image/png," + Base64.getEncoder().encodeToString(svg)))
        assertNull(ChatPreviews.thumbnail("data:image/png;charset=utf-8;base64," + Base64.getEncoder().encodeToString(svg)))
        // Only data URLs: a page address would make the phone contact the site.
        assertNull(ChatPreviews.thumbnail("https://example.com/a.png"))
    }

    @Test fun aMalformedDataUrlIsRefused() {
        // The first two pass the type check but aren't valid base64; they must come back null, not throw.
        for (url in listOf(
            "data:image/png;base64,A",              // one character can't be base64
            "data:image/png;base64,AB=C",           // padding in the middle
            "data:image/png;base64,QUJD RA==",      // a space
            "data:image/png;base64,QUJD\nRA==",     // a line break
            "data:image/png;base64,QUJD-_",         // URL-safe alphabet
            " data:image/png;base64,QUJD",          // leading space
            "data:image/png;base64,QUJD ",          // trailing space
            "data:image/png;base64",                // no comma
            "image/png;base64,QUJD",                // no scheme
        )) assertNull(url, ChatPreviews.thumbnail(url))
    }

    @Test fun anEmptyDataUrlIsRefused() {
        for (url in listOf("", "data:", "data:image/png;base64,", "data:image/png;base64,===="))
            assertNull(url, ChatPreviews.thumbnail(url))
    }

    @Test fun dataOver210KiBIsRefused() {
        for (type in listOf("image/png", "image/jpeg", "image/gif", "image/webp", "image/avif"))
            assertNull(type, ChatPreviews.thumbnail(dataUrl(type, ByteArray(210 * 1024 + 1))))
        assertNull(ChatPreviews.thumbnail(dataUrl("image/png", ByteArray(4 * 1024 * 1024))))
    }

    @Test fun dataAtExactly210KiBGoesOnToTheDecoder() {
        // The cap is inclusive: the stubbed BitmapFactory throws, which shows this one reached the decode step.
        assertThrows(RuntimeException::class.java) { ChatPreviews.thumbnail(dataUrl("image/png", ByteArray(210 * 1024))) }
        // parse keeps the card when its image fails, with no thumbnail.
        val body = JSONObject().put("url", "https://example.com/").put("image", dataUrl("image/png", ByteArray(16)))
        assertNull(ChatPreviews.parse(body).thumbnail)
        assertEquals("https://example.com/", ChatPreviews.parse(body).url)
    }
}
