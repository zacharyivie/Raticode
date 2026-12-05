package dev.raticode.mobile.live

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class LiveHistoryTest {
    @Test fun anAcceptedEditCutsTheThreadFromTheEditedMessageAndKeepsTheEdit() {
        val local = JSONArray("""[{"id":"ask-1","thread":"thread","text":"List","state":"Completed","history_index":0},
          {"id":"p2","source_id":"ask-2","thread":"thread","text":"Close the oldest","state":"Completed","history_index":2},
          {"id":"other","thread":"other","text":"Elsewhere","state":"Completed","history_index":3},
          {"id":"r2","source_id":"reply-2","thread":"thread","text":"Closed","state":"Rem","history_index":3},
          {"id":"edit","thread":"thread","text":"Close the newest","state":"Accepted by desktop"}]""")
        val cut = LiveHistory.cutFrom(local, "thread", "ask-2", keep = "edit")
        assertEquals(listOf("ask-1", "other", "edit"), (0 until cut.length()).map { cut.getJSONObject(it).getString("id") })
        assertSame(local, LiveHistory.cutFrom(local, "thread", "gone", keep = "edit"))
    }

    @Test fun refreshedMetadataReplacesOldPlainBubblesAndRemovedSummaryWithoutLosingPendingWork() {
        val local = JSONArray("""[{"id":"thought","thread":"thread","text":"bash","state":"Rem","history_index":0},
          {"id":"empty","thread":"thread","text":"","state":"Rem","history_index":1},
          {"id":"pending","thread":"thread","text":"New turn","state":"Queued on phone","history_index":99}]""")
        val page = JSONObject("""{"before":0,"total":1,"messages":[{"id":"thought","role":"assistant","text":"bash",
          "presentation":{"kind":"thought","groupId":"turn","trace":{"id":"tool","kind":"tool","title":"bash"}}}]}""")
        val merged = LiveHistory.merge(local, "thread", page)
        assertEquals(2, merged.length())
        assertEquals("thought", merged.getJSONObject(0).getJSONObject("presentation").getString("kind"))
        assertEquals("Queued on phone", merged.getJSONObject(1).getString("state"))
        assertEquals(merged.toString(), LiveHistory.merge(merged, "thread", page).toString())
    }

    @Test fun queuedAttachmentMetadataPersistsAfterRemovingLocalFileAndPreservesReceiptOnReplay() {
        val state = JSONObject("""{"files":{"file":{"name":"README.md","size":42,"mime":"text/markdown"}}}""")
        val (queued, event) = LiveJournal.prepare(state, "chat.submit", "thread", JSONObject("""{"text":"","attachment_ids":["file"]}"""))
        queued.remove("files")
        val message = queued.getJSONArray("messages").getJSONObject(0)
        assertEquals("README.md", message.getJSONArray("attachments").getJSONObject(0).getString("name"))
        val page = JSONObject().put("before", 0).put("messages", JSONArray().put(JSONObject().put("id", event.getString("request_id")).put("role", "user").put("text", "")))
        val merged = LiveHistory.merge(queued.getJSONArray("messages"), "thread", page).getJSONObject(0)
        assertEquals("Queued on phone", merged.getString("state"))
        assertEquals(42, merged.getJSONArray("attachments").getJSONObject(0).getInt("size"))
    }
}
