package dev.raticode.mobile.live

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotSame
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test

class JournalJsonTest {
    private fun state() = JSONObject().put("device_id", "phone").put("sequence", 7L).put("cursor", Long.MAX_VALUE).put("low", Long.MIN_VALUE)
        .put("edge", Int.MAX_VALUE.toLong()).put("past", Int.MAX_VALUE + 1L).put("ratio", 0.25).put("whole", 3.0).put("big", 1e300)
        .put("empty", JSONObject()).put("none", JSONArray()).put("peer", JSONObject.NULL).put("on", true).put("", "no name")
        .put("odd \"key\"\n", "quote \" slash / back \\ tab \t bell \u0007 unit \u001f del \u007f line\r\n\b\u000c é 漢 😀 \u2028 </script>")
        .put("messages", JSONArray().put(JSONObject().put("id", "a").put("offset", 0L)).put(JSONObject.NULL).put(JSONArray().put(1).put("x")))

    /** Structure, values and the number types the old round trip through text gave. */
    private fun same(expected: Any?, actual: Any?, at: String = "$") {
        when (expected) {
            is JSONObject -> {
                assertTrue(at, actual is JSONObject)
                assertEquals(at, expected.keys().asSequence().toSet(), (actual as JSONObject).keys().asSequence().toSet())
                for (key in expected.keys()) same(expected.get(key), actual.get(key), "$at.$key")
            }
            is JSONArray -> {
                assertEquals(at, expected.length(), (actual as JSONArray).length())
                for (i in 0 until expected.length()) same(expected.get(i), actual.get(i), "$at[$i]")
            }
            else -> { assertEquals(at, expected, actual); assertEquals(at, expected!!::class, actual!!::class) }
        }
    }

    @Test fun aCopyIsWhatReadingTheTextBackGives() = same(JSONObject(state().toString()), JournalJson.copy(state()))

    @Test fun theTextReadsBackAsTheSameJournal() = same(JSONObject(state().toString()), JSONObject(JournalJson.text(state())))

    @Test fun changingACopyLeavesTheSavedJournalAlone() {
        val saved = state(); val before = saved.toString()
        val next = JournalJson.copy(saved)
        next.getJSONArray("messages").getJSONObject(0).put("state", "Completed")
        next.getJSONArray("messages").getJSONArray(2).put("more")
        next.getJSONObject("empty").put("id", 1)
        next.getJSONArray("none").put(1)
        next.remove("device_id")
        assertEquals(before, saved.toString())
        assertNotSame(saved.getJSONArray("messages").getJSONObject(0), next.getJSONArray("messages").getJSONObject(0))
    }

    @Test fun controlCharactersAreEscaped() {
        for (code in 0..0x7f) {
            val text = "a${code.toChar()}b"
            val written = JournalJson.text(JSONObject().put("t", text))
            assertFalse("$code", written.any { it < ' ' })
            assertEquals("$code", written.length, JournalJson.length(JSONObject().put("t", text)))
            assertEquals("$code", text, JSONObject(written).getString("t"))
        }
        val shared = "kept"
        assertSame(shared, JournalJson.copy(JSONObject().put("t", shared)).get("t"))
    }
}
