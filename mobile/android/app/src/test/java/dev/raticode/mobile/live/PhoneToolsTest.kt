package dev.raticode.mobile.live

import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import java.util.UUID

class PhoneToolsTest {
    private val turn = UUID.randomUUID().toString()
    private val id = UUID.randomUUID().toString()
    private fun tool(name: String, query: String) = JSONObject().put("version", 2).put("turn", turn)
        .put("id", id).put("type", "live.phone.tool").put("name", name).put("query", query)

    @Test fun strictToolRequestsAndStatusOnlyResults() {
        val text = tool("text", "my brother").put("body", "I'll be there.")
        assertEquals("I'll be there.", PhoneTool.parse(text)?.body)
        assertNull(PhoneTool.parse(text.put("number", "5550100")))
        assertNull(PhoneTool.parse(tool("text", "brother")))
        assertNull(PhoneTool.parse(tool("call", "5550100")))
        assertNull(PhoneTool.parse(tool("call", "brother").put("body", "hi")))
        assertNull(PhoneTool.parse(tool("contacts", "*")))
        assertNull(PhoneTool.parse(tool("navigate", "Town\u202e")))
        assertNull(PhoneTool.parse(tool("install", "other app")))
        for (query in listOf("file:///tmp/a", "tel:555", "intent://thing", "javascript:alert(1)",
            "https://good.example@evil.example", "https://a.example/\u202E", "https://a.example:99999/")) {
            assertNull(query, PhoneTool.parse(tool("browser", query)))
        }
        assertNotNull(PhoneTool.parse(tool("browser", "https://example.org/path?a=b")))
        val lookup = requireNotNull(PhoneTool.parse(tool("contacts", "Baby Bro")))
        val reply = lookup.result("one")
        assertEquals(setOf("version", "type", "turn", "id", "status"), reply.keys().asSequence().toSet())
        assertFalse(reply.toString().contains("Baby"))
        assertNull(PhoneTool.parse(reply))
    }

    /** As the connection hands them over: its reader makes whole numbers Longs, which records built by hand don't have. */
    @Test fun requestsFromTheDesktopAreReadAsTheyArrive() {
        fun arrived(name: String) = dev.raticode.mobile.protocol.StrictJson.parse(
            java.io.File("../../../src/gofer/devices/protocol/v2/fixtures/live.phone.$name.json").readBytes())
        val lookup = requireNotNull(PhoneTool.parse(arrived("tool")))
        assertEquals("contacts" to "brother", lookup.name to lookup.query)
        assertNotNull(lookup.stream)
        assertEquals("live.phone.run", PhoneTool.parse(arrived("run"))?.name)
        assertEquals("live.phone.cancel", PhoneTool.parse(arrived("cancel"))?.name)
        assertNull(PhoneTool.parse(arrived("tool").put("version", 1L)))
        assertNull(PhoneTool.parse(arrived("tool").put("version", 2.0)))
        assertNull(PhoneTool.parse(arrived("tool").put("version", "2")))
    }

    @Test fun rejectedToolAnswersOnlyValidCorrelationIds() {
        val invalid = tool("browser", "https://example.org/%zz")
        assertNull(PhoneTool.parse(invalid))
        val failure = requireNotNull(PhoneTool.rejection(invalid))
        assertEquals("failed", failure.getString("status"))
        assertEquals(turn, failure.getString("turn"))
        assertEquals(id, failure.getString("id"))
        assertEquals(setOf("type", "version", "turn", "id", "status"), failure.keys().asSequence().toSet())
        assertNull(PhoneTool.rejection(failure))
        assertNull(PhoneTool.rejection(invalid.put("id", "not an id")))
        for ((name, field, length) in listOf(Triple("text", "body", 1000), Triple("call", "query", 60), Triple("navigate", "query", 200))) {
            val valid = "a".repeat(length - 2) + "😀"
            val record = tool(name, "Baby").put(field, valid)
            assertNotNull(PhoneTool.parse(record))
            assertNull(PhoneTool.parse(record.put(field, "a" + valid)))
            assertNotNull(PhoneTool.rejection(record))
        }
    }

    @Test fun onlyTheStartOfActiveVoiceCanOfferPhoneTools() {
        val mic = ComputerLive.MicStream(held = true, keep = ComputerLive.WAKE_CHUNKS)
        // Listening for the wake word, no record exists, so nothing can offer the tools.
        assertTrue(mic.chunk(byteArrayOf(1, 2)).isEmpty())
        mic.release()
        val records = mic.chunk(byteArrayOf(3, 4))
        assertEquals(listOf(true, false), records.map(mic::startsVoice))
        val first = records.first()
        assertFalse(mic.startsVoice(ComputerLive.audio(mic.stream, 0, "voice", ByteArray(0), end = true)))
        assertFalse(mic.startsVoice(ComputerRemote.stop()))
        // Muting or a new wake word starts another stream; what the old one said can't offer tools for it.
        assertFalse(ComputerLive.MicStream(held = true).startsVoice(first))
    }

    @Test fun directionsEscapeTheWholeDestinationEvenInTheFallback() {
        val spec = PhoneActions.navigation("First & Main#2")
        assertEquals("google.navigation:q=First%20%26%20Main%232", spec.uri)
        assertEquals("https://www.google.com/maps/dir/?api=1&destination=First%20%26%20Main%232", spec.fallbackUri)
    }

    @Test fun familyNamesPartialWordsAndAliasesRankWithoutGuessing() {
        fun person(name: String, number: String) = SavedPerson(name, name, number, "", "", emptyList(), 1)
        val baby = person("Baby Bro", "5550101")
        val older = person("Big Bro", "5550102")
        val alias = person("Al", "5550103").copy(names = listOf("brother"))
        val people = listOf(older, baby, alias, baby.copy(number = "555-0101"), person("Broken", "*123#"))
        assertEquals(listOf(alias, older, baby), PhoneContacts.matches("my brother", people))
        assertEquals(listOf(baby), PhoneContacts.matches("baby", people))
        assertEquals(listOf(baby), PhoneContacts.matches("báby brother", people))
        assertEquals(listOf(baby), PhoneContacts.matches("bab", people))
        assertTrue(PhoneContacts.matches("ba", people).isEmpty())
        assertTrue(PhoneContacts.matches("the", people).isEmpty())
        assertEquals("saved_only", PhoneContacts.Search(emptyList(), false).status)
        assertEquals("none", PhoneContacts.Search(emptyList(), true).status)
        assertEquals("several", PhoneContacts.Search(listOf(baby, older), true).status)
    }
}
