package dev.raticode.mobile.live

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class RemsTest {
    private val rems = listOf(Rems.DEFAULT, RemPerson("hamtaro-1a2b", "Hamtaro", "amber"), RemPerson("pax-9f00", "Pax", "teal"))

    @Test
    fun settingsRemsReadsAndChangesAreOperationsThePhoneSends() {
        // Opening Settings › Rems reads Rems.READ and each change sends Rems.CHANGE; missing from these sets, both closed the app.
        assertTrue(Rems.READ in DesktopViews.READS)
        assertTrue(Rems.CHANGE in DesktopViews.ACTIONS)
        assertEquals(Rems.READ, DesktopViews.key(Rems.CHANGE, JSONObject()))
    }

    @Test
    fun atHaSuggestsHamtaroAndCompletesIt() {
        val mention = Rems.mentionAt("please @Ha")!!
        assertEquals(Rems.Mention(7, "Ha"), mention)
        assertEquals(listOf("Hamtaro"), Rems.matches(rems, mention.query).map { it.name })
        assertEquals("please @Hamtaro " to 16, Rems.complete("please @Ha", mention, "Hamtaro"))
        assertNull(Rems.mentionAt("me@Ha"))
        assertEquals(3, Rems.matches(rems, "").size)
    }

    @Test
    fun filteringKeepsARemsOwnMessagesAndWhatItWasGiven() {
        assertTrue(Rems.belongsTo("user", "", listOf("pax-9f00"), "pax-9f00"))
        assertFalse(Rems.belongsTo("user", "", listOf("pax-9f00"), "rem"))
        assertTrue(Rems.belongsTo("user", "", emptyList(), "rem"))
        assertTrue(Rems.belongsTo("rem", "", emptyList(), "rem"))
        assertFalse(Rems.belongsTo("rem", "pax-9f00", emptyList(), "rem"))
        assertTrue(Rems.belongsTo("rem", "pax-9f00", emptyList(), null))
    }

    @Test
    fun onlyAnAutomaticRouteShowsTheNote() {
        assertEquals("Auto-routed to Hamtaro", Rems.routedNote(listOf("hamtaro-1a2b"), true, rems))
        assertEquals("", Rems.routedNote(listOf("hamtaro-1a2b"), false, rems))
    }

    @Test
    fun parsingAlwaysKeepsTheDefaultRemAndRemovedNames() {
        val parsed = Rems.parse(JSONArray().put(JSONObject().put("id", "pax-9f00").put("name", "Pax").put("picture", "teal")))
        assertEquals(listOf("rem", "pax-9f00"), parsed.map { it.id })
        val former = Rems.parseFormer(JSONObject().put("gone-1", JSONObject().put("name", "Juno")))
        assertEquals("Juno", Rems.byId(parsed, "gone-1", former).name)
        assertEquals("Rem", Rems.byId(parsed, "unknown").name)
    }

    @Test
    fun namesStayOnForARemovedRemsMessagesAndTheWaitingLineNamesItsRems() {
        assertFalse(Rems.showsNames(false, listOf("user" to "", "rem" to "", "rem" to "rem")))
        // Pax was removed: only Rem is left, but Pax's old messages keep its name and picture.
        assertTrue(Rems.showsNames(false, listOf("rem" to "", "rem" to "pax-9f00")))
        assertTrue(Rems.showsNames(true, emptyList()))
        assertEquals(listOf("pax-9f00", "rem"), Rems.parseIds(JSONArray().put("pax-9f00").put("").put("rem")))
        val waiting = RemHome("waiting", "", "", 0, emptyList(), emptyList(), rems = rems, waitingFor = listOf("rem", "pax-9f00"))
        assertEquals(listOf("Rem", "Pax"), Rems.waitingRems(waiting).map { it.name })
        assertEquals(emptyList<RemPerson>(), Rems.waitingRems(waiting.copy(turnState = "replying")))
    }

    @Test
    fun runsLanesAndHints() {
        assertTrue(Rems.startsRun(null, "", "rem", ""))
        assertFalse(Rems.startsRun("rem", "", "rem", "rem"))
        assertTrue(Rems.startsRun("rem", "", "rem", "pax-9f00"))
        assertFalse(Rems.startsRun("user", "", "user", ""))
        assertEquals("Pax is replying…", Rems.laneLine(rems[2], RemLane("replying", "", "", "")))
        assertEquals("Pax: Reading 2 messages…", Rems.laneLine(rems[2], RemLane("replying", "Reading 2 messages…", "", "")))
        assertEquals("Message Rem", Rems.hint(false))
        assertEquals("Message your Rems · @ to pick one", Rems.hint(true))
    }

    @Test
    fun settingsKeepProjectsByIdAndConfig() {
        val json = JSONObject().put("revision", 3).put("rems", JSONArray()
            .put(JSONObject().put("id", "rem").put("name", "Rem").put("picture", "rem").put("projects", JSONArray().put("p1"))
                .put("max_threads", 2).put("self_work", JSONObject().put("enabled", true)))
            .put(JSONObject().put("id", "pax-9f00").put("name", "Pax").put("picture", "teal").put("projects", JSONArray())
                .put("config", JSONObject().put("provider", "codex").put("model", "gpt-5.5").put("effort", "low").put("chat_effort", "medium")
                    .put("provider_accounts", JSONObject().put("codex", "spare")))))
            .put("projects", JSONArray().put(JSONObject().put("project_id", "p1").put("name", "Notes").put("rems", JSONArray().put("Rem"))))
            .put("pictures", JSONArray().put("teal").put("amber"))
            .put("added", JSONObject().put("id", "pax-9f00"))
        val settings = Rems.parseSettings(json)
        assertEquals(3, settings.revision)
        assertEquals(listOf("p1"), settings.rems[0].projects)
        assertTrue(settings.rems[0].selfWork && settings.rems[0].person.isDefault)
        assertEquals("codex", settings.rems[1].config["provider"])
        // Efforts come through too: each edit sends the whole config back, so a missing key would clear it.
        assertEquals("low", settings.rems[1].config["effort"])
        assertEquals("medium", settings.rems[1].config["chat_effort"])
        assertEquals("spare", settings.rems[1].accounts["codex"])
        assertEquals(listOf("Rem"), settings.projects[0].rems)
        assertEquals("pax-9f00", settings.added)
        val lanes = Rems.parseLanes(JSONObject().put("pax-9f00", JSONObject().put("turn_state", "replying").put("cancel_reply", "m1")))
        assertTrue(lanes.getValue("pax-9f00").replying)
        assertEquals("m1", lanes.getValue("pax-9f00").cancelReply)
    }

    @Test
    fun remsRepliesBesideItsFirstEachKeepTheirOwnMessageAndCancel() {
        val replies = Rems.parseOtherReplies(JSONArray()
            .put(JSONObject().put("id", "a1").put("turn_state", "replying").put("turn_label", "Responding to your message")
                .put("draft_reply", "On it").put("cancel_reply", "m2").put("answering", "m2"))
            .put(JSONObject().put("id", "b2").put("turn_state", "idle").put("answering", "m3"))
            .put(JSONObject().put("turn_state", "replying")))
        // Only replies still being written, each with an ID; the rest are left out.
        assertEquals(listOf("a1"), replies.map { it.id })
        assertEquals("m2", replies[0].cancelReply)
        assertEquals("m2", replies[0].answering)
        assertEquals("On it", replies[0].draftReply)
        assertEquals("Responding to your message…", RemRich.otherReplyLine(replies[0]))
        assertEquals("Rem is replying…", RemRich.otherReplyLine(replies[0].copy(turnLabel = "")))
        // An older desktop sends none.
        assertTrue(Rems.parseOtherReplies(null).isEmpty())
        val home = DesktopViews.parse("rem.home", JSONObject().put("turn_state", "replying").put("answering", "m1")
            .put("other_replies", JSONArray().put(JSONObject().put("id", "a1").put("turn_state", "replying").put("answering", "m2"))))
        assertTrue(home is RemHome)
        home as RemHome
        assertEquals("m1", home.answering)
        assertEquals(listOf("m2"), home.otherReplies.map { it.answering })
        // A desktop that names no Rem means the default Rem's.
        assertEquals(Rems.DEFAULT_ID, home.otherReplies[0].remId)
    }

    @Test
    fun anAddedRemsReplyBesideItsFirstKeepsItsRemAndNamesIt() {
        val pax = rems[2]
        val replies = Rems.parseOtherReplies(JSONArray().put(JSONObject().put("id", "p1").put("rem_id", pax.id)
            .put("turn_state", "replying").put("turn_label", "Responding to your message").put("cancel_reply", "m4").put("answering", "m4")))
        assertEquals(pax.id, replies[0].remId)
        assertEquals("Pax: Responding to your message…", RemRich.otherReplyLine(replies[0], pax))
        assertEquals("Responding to your message…", RemRich.otherReplyLine(replies[0], Rems.DEFAULT))
        // The lane's own reply names its message too, for the quote above it.
        val lanes = Rems.parseLanes(JSONObject().put(pax.id, JSONObject().put("turn_state", "replying").put("answering", "m3")))
        assertEquals("m3", lanes.getValue(pax.id).answering)
    }

    @Test
    fun eachRemsObjectivesGoWithItsRemIdAndKeepTheirOwnView() {
        assertFalse(Rems.forRem(JSONObject(), "rem").has("rem_id"))
        assertFalse(Rems.forRem(JSONObject(), null).has("rem_id"))
        val params = Rems.forRem(JSONObject().put("action", "add").put("text", "Find bugs"), "hamtaro-1a2b")
        assertEquals("hamtaro-1a2b", params.getString("rem_id"))
        assertEquals("add", params.getString("action"))
        // An added Rem's read and changes answer into its own view, never Rem's.
        assertEquals(Kanban.SELF_WORK, DesktopViews.key(Kanban.SELF_WORK, JSONObject()))
        assertEquals(Kanban.SELF_WORK, DesktopViews.key(Kanban.OBJECTIVES, JSONObject().put("action", "add")))
        assertEquals("${Kanban.SELF_WORK}:hamtaro-1a2b", DesktopViews.key(Kanban.SELF_WORK, Rems.forRem(JSONObject(), "hamtaro-1a2b")))
        assertEquals("${Kanban.SELF_WORK}:hamtaro-1a2b", DesktopViews.key(Kanban.OBJECTIVES, params))
        assertEquals(Kanban.SELF_WORK, Kanban.selfWorkKey("rem"))
        // Its projects' levels of effort are its own: the change names it and answers into its view.
        val effort = Rems.forRem(JSONObject().put("project_effort", JSONObject().put("p1", 60)), "hamtaro-1a2b")
        assertEquals("hamtaro-1a2b", effort.getString("rem_id"))
        assertEquals("${Kanban.SELF_WORK}:hamtaro-1a2b", DesktopViews.key(Kanban.SETTINGS, effort))
    }

    @Test
    fun thePickerListsRemFirstOnlyWithAddedRemsOnADesktopThatHasThem() {
        val listed = listOf(RemPerson("pax-9f00", "Pax", "teal"), Rems.DEFAULT, RemPerson("gone-1", "Juno", "slate", removed = true))
        assertEquals(listOf("rem", "pax-9f00"), Rems.objectiveChoices(listed, desktopRems = true).map { it.id })
        assertEquals(emptyList<RemPerson>(), Rems.objectiveChoices(listed, desktopRems = false))
        assertEquals(emptyList<RemPerson>(), Rems.objectiveChoices(listOf(Rems.DEFAULT), desktopRems = true))
        assertEquals("Objectives", Rems.objectivesTitle(Rems.DEFAULT))
        assertEquals("Pax's objectives", Rems.objectivesTitle(listed[0]))
    }

    @Test
    fun approvingItsOwnTicketsCarriesTheConfirmationOnlyWhenTurningOn() {
        val on = Rems.approveOwnParams(true)
        assertTrue(on.getBoolean("auto_approve_proposals") && on.getBoolean("confirm_auto_approve"))
        val off = Rems.approveOwnParams(false)
        assertFalse(off.getBoolean("auto_approve_proposals"))
        assertFalse(off.has("confirm_auto_approve"))
        assertEquals("Let Pax approve tickets it proposes?", Rems.approveOwnQuestion("Pax"))
        assertTrue(Rems.approveOwnWarning("Pax").endsWith("With backlog pulls on, Pax then works on them."))
    }

    @Test
    fun addRemSendsTypedNameOrTheSuggestedRatName() {
        val settings = Rems.parseSettings(JSONObject().put("revision", 1).put("rems", JSONArray()).put("suggested_name", "Remy"))
        assertEquals("Remy", settings.suggestedName)
        assertEquals("", Rems.parseSettings(JSONObject()).suggestedName)
        // A typed name is kept as typed; a blank one sends the name the form showed.
        assertEquals("Biscuit", Rems.newRemName("  Biscuit ", "Remy").getString("name"))
        val blank = Rems.newRemName("  ", "Remy")
        assertFalse(blank.has("name"))
        assertEquals("Remy", blank.getString("suggested_name"))
        assertEquals(0, Rems.newRemName("", "").length())
    }

    @Test
    fun sameAsRemNamesWhatItRunsAndItsOwnStartsThere() {
        val defaults = JSONObject().put("provider", "codex").put("model", "gpt-5.5").put("effort", "high")
            .put("chat_provider", "").put("chat_model", "").put("chat_effort", "")
        val settings = Rems.parseSettings(JSONObject().put("revision", 1).put("rems", JSONArray()).put("defaults", defaults))
        val work = Rems.inherited(settings.defaults, emptyMap(), chat = false)
        assertEquals(Rems.Selection("codex", "gpt-5.5", "high"), work)
        // Rem's chat has no provider of its own, so the chat follows the work selection, as on the desktop.
        assertEquals(work, Rems.inherited(settings.defaults, emptyMap(), chat = true))
        // An added Rem's own work provider is what its chat follows.
        assertEquals("claude_code", Rems.inherited(settings.defaults, mapOf("provider" to "claude_code", "model" to "cli-default"), chat = true).provider)
        assertEquals("", Rems.inherited(settings.defaults, mapOf("provider" to "claude_code", "model" to "cli-default"), chat = true).model)
        assertEquals("Codex · gpt-5.5 · high", Rems.inheritedLine(work, listOf("codex" to "Codex")))
        // "Its own" starts from Rem's selection, never another provider's first model.
        assertEquals(work, Rems.startOwn(work, "antigravity"))
        // An older desktop says nothing: the first provider on its own default model.
        val older = Rems.inherited(Rems.parseSettings(JSONObject()).defaults, emptyMap(), chat = false)
        assertEquals("", Rems.inheritedLine(older, emptyList()))
        assertEquals(Rems.Selection("codex", "", ""), Rems.startOwn(older, "codex"))
    }

    /** The same table as the desktop's rems.test.mjs, so each Rem pulses in the same colour on both. */
    @Test
    fun skinMatchesDesktop() {
        val skins = listOf("rem", "teal", "amber", "rose", "violet", "lime", "sky", "coral", "slate").associateWith { "#%06x".format(Rems.skin(it)) }
        assertEquals(mapOf("rem" to "#686ea3", "teal" to "#3e7f7a", "amber" to "#8a6d44", "rose" to "#a46175", "violet" to "#8266a1",
            "lime" to "#4f7e4a", "sky" to "#4d7895", "coral" to "#9f655b", "slate" to "#6f7078"), skins)
        assertEquals("#686ea3", "#%06x".format(Rems.skin("unknown")))
    }

    @Test
    fun eachPictureTurnsRemsFaceIntoItsSkin() {
        // Rem's own indigo is the picture as drawn; every other picture's matrix turns the fur into that Rem's skin.
        assertNull(Rems.pictureColorMatrix("rem"))
        assertNull(Rems.pictureColorMatrix("unknown"))
        val fur = doubleArrayOf(104.0, 110.0, 163.0)
        for (picture in listOf("teal", "amber", "rose", "violet", "lime", "sky", "coral", "slate")) {
            val matrix = Rems.pictureColorMatrix(picture)!!
            assertEquals(20, matrix.size)
            val turned = (0..2).fold(0) { colour, row ->
                val channel = Math.round((0..2).sumOf { matrix[row * 5 + it] * fur[it] }).toInt().coerceIn(0, 255)
                (colour shl 8) or channel
            }
            assertEquals(picture, "#%06x".format(Rems.skin(picture)), "#%06x".format(turned))
            // Alpha passes through untouched, so the keyed picture's see-through background stays see-through.
            assertEquals(listOf(0f, 0f, 0f, 1f, 0f), matrix.slice(15..19))
        }
    }

    @Test
    fun aRemsWorkReadsInWordsForTalkBack() {
        assertEquals("", Rems.workingWords(0))
        assertEquals("working on 1 thing", Rems.workingWords(1))
        assertEquals("working on 3 things", Rems.workingWords(3))
    }

    @Test
    fun eachTaskKeepsItsRemAndAnOlderDesktopsAreRems() {
        val home = DesktopViews.parse("rem.home", JSONObject().put("tasks", JSONArray()
            .put(JSONObject().put("task_id", "a").put("rem_id", "cody-f70f"))
            .put(JSONObject().put("task_id", "b")))) as RemHome
        assertEquals(listOf("cody-f70f", "rem"), home.tasks.map { it.remId })
    }
}
