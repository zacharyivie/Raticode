package dev.raticode.mobile.live

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** Web images in Rem's replies load on sight only where the desktop said so; everywhere else they wait for a tap or never load. */
class ChatImageModeTest {
    private fun messages(vararg items: JSONObject) =
        (DesktopViews.parse("rem.home", JSONObject().put("messages", JSONArray(items.toList()))) as RemHome).messages.associateBy { it.id }

    private fun message(id: String, role: String = "rem") = JSONObject().put("id", id).put("role", role)
        .put("body", "![chart](https://example.com/chart.png)").put("created_at", "2026-12-08T10:00:00Z")

    @Test fun aReplyLoadsOnSightOnlyWithTheDesktopsMark() {
        val shown = messages(
            message("web").put("load_web_images", true).put("result", JSONObject().put("sources", JSONArray()
                .put(JSONObject().put("url", "https://example.com/a").put("title", "A")))),
            message("plain").put("load_web_images", false),
            // An older desktop sends no mark: the phone fails closed.
            message("older"),
            // Only a real true counts.
            message("text").put("load_web_images", "true"),
            // The user's own messages never load on sight.
            message("mine", role = "user").put("load_web_images", true),
        )
        assertEquals(ChatImageMode.LOAD, shown.getValue("web").imageMode)
        assertEquals(ChatImageMode.TAP, shown.getValue("plain").imageMode)
        assertEquals(ChatImageMode.TAP, shown.getValue("older").imageMode)
        assertEquals(ChatImageMode.TAP, shown.getValue("text").imageMode)
        assertEquals(ChatImageMode.TAP, shown.getValue("mine").imageMode)
    }

    @Test fun onlyLoadFetchesBeforeATapAndNoneNeverFetches() {
        assertTrue(ChatImageMode.LOAD.fetches(tapped = false))
        assertFalse(ChatImageMode.TAP.fetches(tapped = false))
        assertTrue(ChatImageMode.TAP.fetches(tapped = true))
        assertFalse(ChatImageMode.NONE.fetches(tapped = false))
        assertFalse(ChatImageMode.NONE.fetches(tapped = true))
    }
}
