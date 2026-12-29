package dev.raticode.mobile.live

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.random.Random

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
        assertEquals("Auto-routed to Hamtaro, the first Rem with this project; Rem couldn't decide",
            Rems.routedNote(listOf("hamtaro-1a2b"), true, rems, routeGuess = true))
        assertEquals("Sent to Pax by you", Rems.routedNote(listOf("pax-9f00"), false, rems, sentByYou = true))
        assertEquals("Sent to Rem by you", Rems.routedNote(listOf("rem"), false, rems, sentByYou = true))
    }

    @Test
    fun sendToListsTheOtherRemsAndSendsTheSameActionAsTheProtocolFixture() {
        // As the desktop sends the chat: a guessed route to Hamtaro, one you sent to Pax, and one you named the Rem in.
        val home = DesktopViews.parse("rem.home", JSONObject().put("send_to", true)
            .put("rems", JSONArray().put(JSONObject().put("id", "hamtaro-1a2b").put("name", "Hamtaro").put("picture", "amber"))
                .put(JSONObject().put("id", "pax-9f00").put("name", "Pax").put("picture", "teal")))
            .put("messages", JSONArray()
                .put(JSONObject().put("id", "guessed").put("role", "user").put("body", "Fix the build").put("read", true)
                    .put("routed_to", JSONArray().put("hamtaro-1a2b")).put("auto_routed", true).put("route_guess", true))
                .put(JSONObject().put("id", "sent").put("role", "user").put("body", "Check the login").put("read", true)
                    .put("routed_to", JSONArray().put("pax-9f00")).put("sent_by_you", true))
                .put(JSONObject().put("id", "named").put("role", "user").put("body", "@Pax hi").put("read", true)
                    .put("routed_to", JSONArray().put("pax-9f00"))))) as RemHome
        assertTrue(home.sendTo)
        val (guessed, sent, named) = home.messages
        assertTrue(guessed.routeGuess && !guessed.sentByYou && sent.sentByYou)
        assertEquals(listOf("Rem", "Pax"), Rems.sendToChoices(guessed, home).map { it.name })
        assertEquals(listOf("Rem", "Hamtaro"), Rems.sendToChoices(sent, home).map { it.name })
        // No note, no Send to…; and an older desktop can't take it.
        assertTrue(Rems.sendToChoices(named, home).isEmpty())
        assertTrue(Rems.sendToChoices(guessed, home.copy(sendTo = false)).isEmpty())
        // src/gofer/devices/protocol/v2/fixtures/desktop.action.rem-send-to.json
        assertEquals("rem.send_to", RemHome.SEND_TO)
        assertEquals("""{"message_id":"guessed","rem_id":"pax-9f00"}""", Rems.sendToParams(guessed, "pax-9f00").toString())
        assertTrue(RemHome.SEND_TO in DesktopViews.ACTIONS && RemHome.SEND_TO !in DesktopViews.READS)
        assertEquals("rem.home", DesktopViews.key(RemHome.SEND_TO, JSONObject()))
    }

    @Test fun remsLineCarriesWhatRtComputerUseWaitsForAndContinueRefreshesTheChat() {
        val waiting = JSONObject().put("label", "What you need to do").put("step", "Sign in to Steam.").put("open", true).put("note", "")
        val home = DesktopViews.parse("rem.home", JSONObject().put("messages", JSONArray()
            .put(JSONObject().put("id", "computer-check-1").put("role", "rem").put("body", "RT Computer Use needs you.").put("open_question", true).put("computer_step", waiting))
            // Only Rem's own lines carry one.
            .put(JSONObject().put("id", "mine").put("role", "user").put("body", "Hi").put("computer_step", waiting))
            .put(JSONObject().put("id", "plain").put("role", "rem").put("body", "Hello")))) as RemHome
        val (line, mine, plain) = home.messages
        assertEquals(RemComputerStep("What you need to do", "Sign in to Steam.", true, ""), line.computerStep)
        assertTrue(line.openQuestion && mine.computerStep == null && plain.computerStep == null)
        // src/gofer/devices/protocol/v2/fixtures/desktop.action.rem-computer-continue.json
        assertEquals("rem.computer_continue", RemHome.COMPUTER_CONTINUE)
        assertTrue(RemHome.COMPUTER_CONTINUE in DesktopViews.ACTIONS && RemHome.COMPUTER_CONTINUE !in DesktopViews.READS)
        assertEquals("rem.home", DesktopViews.key(RemHome.COMPUTER_CONTINUE, JSONObject()))
    }

    @Test
    fun initialPictureUsesAnAvailableColourForBothFurAndBackground() {
        val row = JSONObject().put("id", "pax").put("name", "Pax")
        val listing = JSONObject().put("rems", JSONArray().put(row)).put("picture_parts_version", 1)
            .put("pictures", JSONArray(listOf("mint", "rem", "rose", "sky")))
        for (colour in listOf(null, "rem", "mint", "sky")) {
            row.put("picture", colour)
            val view = Rems.parseSettings(listing)
            assertEquals(listOf("rose", "sky"), view.pictures)
            val expected = if (colour == "sky") "sky" else "rose"
            assertEquals(RemPictureParts("cheerful", "round", expected, expected),
                view.initialPicture(view.rems.single().person.picture))
        }
        val unknown = Rems.parseSettings(listing.put("pictures", JSONArray().put("mint")))
        assertEquals(Rems.pictureColours, unknown.pictures)
        assertEquals("teal", unknown.initialPicture("mint").background)
    }

    @Test
    fun onlyALiveVersionOneListingAllowsTheFirstCustomPicture() {
        val body = """{"rems":[{"id":"rem","name":"Rem","picture":"rem"}],"picture_parts_version":1}"""
        val listing = JSONObject(body)
        val supported = Rems.parseSettings(listing)
        assertTrue(supported.rems.single().person.isDefault)
        assertTrue(supported.supportsPictureParts)
        val draft = RemPictureParts("curious", "folded", "amber", "sky")
        val add = supported.pictureChange("rose", draft, Rems.newRemName("Pax", ""))!!
        assertEquals("Pax", add.getString("name"))
        assertEquals("amber", add.getString("picture"))
        assertEquals(draft, RemPictureParts.parse(add))

        val cached = SavedViews.parse(mapOf(Rems.READ to SavedViews.Entry(123, body)))[Rems.READ] as RemsSettings
        assertFalse(cached.supportsPictureParts)
        assertNull(cached.pictureChange("teal", draft))

        // Even an existing custom picture tells us nothing about the current desktop's write support.
        listing.getJSONArray("rems").put(add.put("id", "pax"))
        for (version in listOf(null, JSONObject.NULL, 0, 2, "1", true, 1.5)) {
            val view = Rems.parseSettings(listing.put("picture_parts_version", version))
            assertFalse(view.supportsPictureParts)
            assertEquals(8, view.pictures.size)
            assertEquals(draft, view.rems.last().person.pictureParts)
            assertEquals("""{"picture":"rose"}""", view.pictureChange("rose").toString())
            assertNull(view.pictureChange("rose", draft))
        }
        assertEquals(draft, RemPictureParts.parse(supported.pictureChange("rose", draft)!!))
    }

    @Test
    fun eachRemsRetryBlockedTasksSwitchIsReadOnlyFromDesktopsThatSendIt() {
        val view = Rems.parseSettings(JSONObject("""{"rems":[
            {"id":"rem","name":"Rem","self_work":{"enabled":true,"retry_blocked":true}},
            {"id":"pax","name":"Pax","self_work":{"enabled":false,"retry_blocked":false}},
            {"id":"kit","name":"Kit","self_work":{"enabled":false}}]}"""))
        assertEquals(listOf(true, false, null), view.rems.map { it.retryBlocked })
    }

    @Test
    fun picturePartsRoundTripThroughSettingsChatAndBoardAndColourChangesKeepOtherChoices() {
        val file = java.io.File("../../../src/gofer/devices/protocol/v2/fixtures/desktop.action.rem-rems-change.json")
        val row = JSONObject(file.readText()).getJSONObject("payload").getJSONObject("params").put("id", "ham")
        val listing = JSONObject().put("rems", JSONArray().put(row)).put("picture_parts_version", 1)
        val view = Rems.parseSettings(listing)
        val person = view.rems.single().person
        val parts = RemPictureParts("curious", "folded", "amber", "sky")
        assertEquals(parts, person.pictureParts)
        val change = view.pictureChange(person.picture, parts.copy(fur = "lime"))!!
        assertEquals("lime", change.getString("picture"))
        assertEquals(parts.copy(fur = "lime"), RemPictureParts.parse(change))
        assertEquals(parts, person.pictureParts)

        listing.put("rems_former", JSONObject().put("old", row))
        val home = DesktopViews.parse("rem.home", listing) as RemHome
        assertEquals(person, home.rems.last())
        assertEquals(parts, home.remsFormer.getValue("old").pictureParts)
        val board = Kanban.parseBoard(JSONObject().put("participants", JSONArray().put(row.put("participant_id", "ham"))))
        assertEquals(person, board.participants.single().person)

        row.getJSONObject("picture_parts").put("version", 2)
        assertNull(Rems.parseSettings(listing).rems.single().person.pictureParts)
        row.remove("picture_parts")
        val old = Rems.parseSettings(listing).rems.single().person
        assertNull(old.pictureParts)
        assertEquals("""{"picture":"rose"}""", view.pictureChange("rose").toString())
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
        assertEquals(listOf("rem", "pax-9f00"), Rems.choices(listed, desktopRems = true).map { it.id })
        assertEquals(emptyList<RemPerson>(), Rems.choices(listed, desktopRems = false))
        assertEquals(emptyList<RemPerson>(), Rems.choices(listOf(Rems.DEFAULT), desktopRems = true))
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
    fun twelveNewRemsUseEveryPictureOnceOrTwice() {
        val random = Random(42)
        val items = JSONArray()
        val listing = JSONObject().put("rems", items)
        val pictures = Rems.parseSettings(listing).pictures
        assertEquals(8, pictures.size)
        val chosen = List(12) { index ->
            val picture = Rems.suggestPicture(Rems.parseSettings(listing), random)
            items.put(JSONObject().put("id", "rat-$index").put("picture", picture))
            picture
        }
        assertEquals(pictures.toSet(), chosen.take(8).toSet())
        assertTrue(pictures.all { color -> chosen.count { it == color } in 1..2 })
    }

    @Test
    fun eitherLeastUsedPictureCanBeSuggested() {
        val view = Rems.parseSettings(JSONObject("""{
            "pictures": ["teal", "amber", "rose"],
            "rems": [{"id":"rem","picture":"amber"}, {"id":"a","picture":"teal"}, {"id":"b","picture":"teal"},
                     {"id":"c","picture":"amber"}, {"id":"d","picture":"rose"}]
        }"""))
        for (index in 0..1) {
            val random = object : Random() {
                override fun nextBits(bitCount: Int): Int = index
            }
            assertEquals(listOf("amber", "rose")[index], Rems.suggestPicture(view, random))
        }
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

    @Test
    fun removeNamesTheTicketsTasksAndObjectivesThatGoToRemAndWhatIsDeleted() {
        // As the desktop's rem.rems sends it: Hamtaro has 3 open tickets, 2 tasks, 5 objectives, 2 projects (one this phone
        // can't see) and self-work on; Pax has one open ticket, no tasks or objectives and self-work off.
        val settings = Rems.parseSettings(JSONObject().put("revision", 2).put("rems", JSONArray()
            .put(JSONObject().put("id", "rem").put("name", "Rem"))
            .put(JSONObject().put("id", "hamtaro-1a2b").put("name", "Hamtaro").put("projects", JSONArray().put("p1")).put("hidden_projects", 1)
                .put("self_work", JSONObject().put("enabled", true)).put("open_tickets", 3).put("tasks", 2).put("open_objectives", 5))
            .put(JSONObject().put("id", "pax-9f00").put("name", "Pax").put("projects", JSONArray().put("p1")).put("open_tickets", 1)
                .put("open_objectives", 0))))
        val hamtaro = settings.rems[1]
        assertEquals(Triple(3, 2, 5), Triple(hamtaro.openTickets, hamtaro.tasks, hamtaro.openObjectives))
        assertEquals("Remove Hamtaro? Its 3 open tickets, 2 tasks and 5 objectives go to Rem. Its list of 2 projects and its " +
            "self-work settings are deleted and won't come back if you add a Rem with this name again. Running work finishes, " +
            "and old messages keep its name.", Rems.removeQuestion(hamtaro))
        val pax = Rems.removeQuestion(settings.rems[2])
        assertEquals("Remove Pax? Its 1 open ticket goes to Rem. Its list of 1 project is deleted and won't come back if you " +
            "add a Rem with this name again. Running work finishes, and old messages keep its name.", pax)
        assertFalse("objective" in pax || "self-work" in pax || "task" in pax)
        // An older desktop sends no counts: nothing about tickets, tasks or objectives, never a 0.
        val older = Rems.removeQuestion(Rems.parseSettings(JSONObject().put("rems", JSONArray()
            .put(JSONObject().put("id", "cody-f70f").put("name", "Cody")))).rems[0])
        assertEquals("Remove Cody? Running work finishes, and old messages keep its name.", older)
    }

    @Test
    fun whatItIsForSaysWhichRemGetsTheTicketsItFilesAsTheDesktopReadsIt() {
        // As the desktop's rem.rems sends it: Cody's instructions hand its tickets to Rem, Pax's name nobody, and Juno's
        // desktop is too old to say. RemsSettingsPage shows this line under the What it's for field.
        val settings = Rems.parseSettings(JSONObject().put("revision", 3).put("rems", JSONArray()
            .put(JSONObject().put("id", "rem").put("name", "Rem").put("tickets_go_to", JSONObject.NULL))
            .put(JSONObject().put("id", "cody-f70f").put("name", "Cody")
                .put("instructions", "Security reviews that create tickets for Rem to handle.").put("tickets_go_to", "rem"))
            .put(JSONObject().put("id", "pax-9f00").put("name", "Pax")
                .put("instructions", "Security review. File findings on the board; Rem fixes them.").put("tickets_go_to", JSONObject.NULL))
            .put(JSONObject().put("id", "juno-1").put("name", "Juno").put("tickets_go_to", "pax-9f00"))
            .put(JSONObject().put("id", "ham-2").put("name", "Ham"))))
        val (_, cody, pax, juno, ham) = settings.rems
        assertEquals("rem", cody.ticketsGoTo)
        assertEquals("Tickets it files go to Rem.", Rems.ticketsGoToLine(cody, settings.rems))
        assertEquals("", pax.ticketsGoTo)
        assertEquals("No Rem named: tickets it files stay with it, or go to a Rem that has their project.",
            Rems.ticketsGoToLine(pax, settings.rems))
        // By the Rem's name, not its id.
        assertEquals("Tickets it files go to Pax.", Rems.ticketsGoToLine(juno, settings.rems))
        // An older desktop sends nothing: no line rather than a wrong one.
        assertNull(ham.ticketsGoTo)
        assertNull(Rems.ticketsGoToLine(ham, settings.rems))
    }

    @Test fun taskEditKeepsARemovedOwnerByTheNameItHad() {
        val pax = RemPerson("pax-9f00", "Pax", "brown")
        val listed = listOf(Rems.DEFAULT, pax)
        assertEquals(listOf("rem", "pax-9f00"), Rems.taskChoices(listed, emptyMap(), "pax-9f00", desktopRems = true).map { it.id })
        val former = mapOf("ivy-1a2b" to RemPerson("ivy-1a2b", "Ivy", "grey"))
        val kept = Rems.taskChoices(listed, former, "ivy-1a2b", desktopRems = true).last()
        assertEquals("ivy-1a2b" to "Ivy", kept.id to kept.name)
        assertEquals("Removed Rem", Rems.taskChoices(listed, emptyMap(), "gone-0000", desktopRems = true).last().name)
        // With only Rem there is no menu, whoever owned the task.
        assertEquals(emptyList<RemPerson>(), Rems.taskChoices(listOf(Rems.DEFAULT), former, "ivy-1a2b", desktopRems = true))
    }
}
