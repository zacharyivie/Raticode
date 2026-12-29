package dev.raticode.mobile

import android.Manifest
import android.content.ContentProviderOperation
import android.content.Intent
import android.provider.ContactsContract
import android.provider.ContactsContract.CommonDataKinds.Phone
import android.provider.ContactsContract.CommonDataKinds.StructuredName
import androidx.test.platform.app.InstrumentationRegistry
import androidx.activity.ComponentActivity
import androidx.compose.material3.Surface
import androidx.compose.ui.Modifier
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import dev.raticode.mobile.live.*
import dev.raticode.mobile.ui.safeDrawingPaddingOnce
import dev.raticode.mobile.ui.PeoplePage
import dev.raticode.mobile.ui.PhoneToolReview
import dev.raticode.mobile.ui.RaticodeTheme
import dev.raticode.mobile.voice.CommandPlan
import dev.raticode.mobile.voice.CommandStep
import dev.raticode.mobile.voice.VoiceState
import dev.raticode.mobile.voice.PhoneEffects
import dev.raticode.mobile.voice.VoiceActivity
import dev.raticode.mobile.voice.VoiceRuntime
import kotlinx.coroutines.MainScope
import kotlinx.coroutines.cancel
import org.json.JSONObject
import org.junit.*
import org.junit.Assert.*
import java.util.UUID

/** Real Compose host and permission checks, synthetic recipients, a recording phone radio. */
class PhoneToolsDeviceTest {
    @get:Rule val compose = createAndroidComposeRule<ComponentActivity>()
    private val scope = MainScope()
    private lateinit var tools: PhoneTools
    private var turn = UUID.randomUUID().toString()
    private lateinit var radio: PhoneEffects
    private val searches = java.util.concurrent.CopyOnWriteArrayList<String>()
    private val results = mutableListOf<JSONObject>()
    private val sent = mutableListOf<String>()
    private val people = listOf(
        SavedPerson("1", "Baby Bro", "5550101", "Mobile", "", emptyList(), 0),
        SavedPerson("2", "Big Bro", "5550102", "Work", "", emptyList(), 0)
    )
    private var active = true
    private var allowed = true

    @Before fun start() {
        val app = compose.activity.application
        val effects = object : PhoneEffects(app, { true }) {
            override fun canCall() = allowed
            override fun canText() = allowed
            override fun hasTelephony() = true
            override fun isEmergency(number: String) = false
            override fun placeCall(number: String): String? { sent += number; return null }
            override fun sendText(number: String, body: String, done: (String?) -> Unit) {
                sent += "$number $body"
                done(null)
            }
        }
        radio = effects
        tools = PhoneTools(app, scope, effects) {
            searches += it
            PhoneContacts.Search(PhoneContacts.matches(it, people), false)
        }
        tools.offer(turn, "Text my brother. Call Baby Bro.", { active }) { results += it }
        compose.setContent {
            RaticodeTheme {
                Surface(Modifier.fillMaxSize()) {
                    Box(Modifier.fillMaxSize().safeDrawingPaddingOnce()) { PeoplePage({}) }
                }
                PhoneToolReview(tools)
            }
        }
    }

    @After fun close() { scope.cancel() }

    private fun nextTurn() = compose.runOnIdle {
        turn = UUID.randomUUID().toString()
        tools.offer(turn, "Text my brother. Call Baby Bro.", { active }) { results += it }
    }

    private fun show(name: String, query: String, body: String = ""): PhoneTool {
        val tool = PhoneTool(turn, UUID.randomUUID().toString(), name, query, body)
        compose.runOnIdle { tools.receive(tool) }
        compose.waitUntil(5000) { tools.review?.tool == tool }
        compose.waitForIdle()
        return tool
    }

    @Test fun androidDirectoryIsOptInAndDoesNotSaveTheResults() {
        val app = compose.activity.application
        val automation = InstrumentationRegistry.getInstrumentation().uiAutomation
        automation.adoptShellPermissionIdentity(Manifest.permission.WRITE_CONTACTS, Manifest.permission.READ_CONTACTS)
        val ops = arrayListOf(
            ContentProviderOperation.newInsert(ContactsContract.RawContacts.CONTENT_URI)
                .withValue(ContactsContract.RawContacts.ACCOUNT_TYPE, null).withValue(ContactsContract.RawContacts.ACCOUNT_NAME, null).build(),
            ContentProviderOperation.newInsert(ContactsContract.Data.CONTENT_URI).withValueBackReference(ContactsContract.Data.RAW_CONTACT_ID, 0)
                .withValue(ContactsContract.Data.MIMETYPE, StructuredName.CONTENT_ITEM_TYPE).withValue(StructuredName.DISPLAY_NAME, "Baby Bro").build(),
            ContentProviderOperation.newInsert(ContactsContract.Data.CONTENT_URI).withValueBackReference(ContactsContract.Data.RAW_CONTACT_ID, 0)
                .withValue(ContactsContract.Data.MIMETYPE, Phone.CONTENT_ITEM_TYPE).withValue(Phone.NUMBER, "(212) 555-0101").withValue(Phone.TYPE, Phone.TYPE_MOBILE).build()
        )
        var inserted: android.net.Uri? = null
        try {
            inserted = app.contentResolver.applyBatch(ContactsContract.AUTHORITY, ops)[0].uri!!
            assertEquals("saved_only", PhoneContacts.search(app, "my brother").status)
            PhoneContacts.enable(app, true)
            for (phrase in listOf("my brother", "baby", "Baby Bro")) {
                val found = PhoneContacts.search(app, phrase)
                assertTrue("Contacts permission for $phrase", found.searchedContacts)
                assertEquals("Baby Bro", found.people.single().contactName)
                assertEquals("2125550101", found.people.single().number.filter(Char::isDigit))
            }
            assertEquals("none", PhoneContacts.search(app, "someone else").status)
            PhoneContacts.enable(app, false)
            assertEquals("saved_only", PhoneContacts.search(app, "Baby Bro").status)
        } finally {
            PhoneContacts.enable(app, false)
            try {
                inserted?.let { app.contentResolver.delete(it.buildUpon()
                    .appendQueryParameter(ContactsContract.CALLER_IS_SYNCADAPTER, "true").build(), null, null) }
            } finally { automation.dropShellPermissionIdentity() }
        }
    }

    @Test fun partialVoiceMatchesRequireAChoiceAndMissingNamesUseThePicker() {
        val app = compose.activity.application
        compose.runOnIdle {
            LiveRuntime.install(TestClients.make(app))
            PeopleStore.update(app) { people }
        }
        app.startActivity(VoiceActivity.intent(app).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        try {
            compose.waitUntil(10000) { compose.onAllNodesWithTag("voicePanel").fetchSemanticsNodes().isNotEmpty() }
            compose.runOnIdle {
                val controller = VoiceRuntime.controller(app)
                controller.cancel()
                controller.send("Text my brother saying I will be there soon")
            }
            compose.onNodeWithTag("voiceCommandChoice1").assertIsDisplayed()
            compose.onNodeWithTag("voiceCommandBody").assertTextContains("I will be there soon", substring = true, ignoreCase = true)
            Screenshots.take("phone-voice-choices.png")
            compose.runOnIdle {
                val controller = VoiceRuntime.controller(app)
                controller.cancel()
                controller.send("Call Baby")
            }
            compose.onNodeWithText("Did you mean this person?").assertIsDisplayed()
            compose.onNodeWithTag("voiceCommandChoice0").assertIsDisplayed()
            compose.onNodeWithTag("voiceCommandChoice1").assertDoesNotExist()
            Screenshots.take("phone-voice-match.png")
            compose.runOnIdle {
                val controller = VoiceRuntime.controller(app)
                controller.cancel()
                controller.send("Call Alex")
            }
            compose.onNodeWithText("Choose contact").assertIsDisplayed()
            Screenshots.take("phone-voice-picker.png")
            compose.onNodeWithContentDescription("Close voice mode").performClick()
        } finally {
            compose.runOnIdle {
                VoiceRuntime.controller(app).cancel()
                PeopleStore.update(app) { emptyList() }
            }
        }
    }

    @Test fun someoneElseIsConsumedOnlyForTheCurrentVoiceCommand() {
        val app = compose.activity.application
        compose.runOnIdle {
            LiveRuntime.install(TestClients.make(app))
            PeopleStore.update(app) { people }
            val controller = VoiceRuntime.controller(app)
            val original = controller.effects
            controller.effects = radio
            controller.attach()
            try {
                controller.cancel()
                controller.send("Call my brother")
                val choice = (controller.state as VoiceState.Command).step as CommandStep.Choose
                val card = CommandPlan.card(choice.call, choice.words, choice.body)
                val other = PickedContact("Someone Else", "5550103", "Work", "")
                assertNull(PeopleStore.picked(app, card, other, false))
                controller.picked(card)
                assertTrue((controller.state as VoiceState.Command).step is CommandStep.Countdown)
                assertFalse(PeopleStore.chosen.containsKey(card))
                controller.cancel()
                controller.send("Call my brother")
                assertTrue((controller.state as VoiceState.Command).step is CommandStep.Choose)
                assertTrue(sent.isEmpty())
            } finally {
                controller.cancel()
                controller.detach()
                controller.effects = original
                PeopleStore.update(app) { emptyList() }
                PeopleStore.chosen.clear()
            }
        }
    }

    @Test fun microphoneContactSearchNeedsLocalApprovalForEachPhrase() {
        val stream = UUID.randomUUID().toString()
        val phrase = UUID.randomUUID().toString()
        val lookup = PhoneTool(phrase, UUID.randomUUID().toString(), "contacts", "brother", "", stream)
        fun request(tool: PhoneTool) = compose.runOnIdle { tools.receive(tool) { results += it } }
        compose.runOnIdle { tools.offer(stream, null, { active }) { results += it } }
        request(lookup.copy(turn = stream, stream = null))
        assertEquals("unavailable", results.single().getString("status"))
        request(lookup)
        compose.onNodeWithText("Search once").assertIsDisplayed()
        Screenshots.take("phone-voice-search.png")
        assertTrue(searches.isEmpty())
        compose.onNodeWithTag("phoneSearch").performClick()
        compose.waitUntil(5000) { results.size == 2 }
        assertEquals("several", results.last().getString("status"))
        request(lookup.copy(id = UUID.randomUUID().toString(), query = "Alex"))
        assertEquals("failed", results.last().getString("status"))
        request(lookup.copy(id = UUID.randomUUID().toString(), name = "call", query = "Alex"))
        assertEquals("failed", results.last().getString("status"))
        assertEquals(listOf("brother"), searches.toList())
        compose.runOnIdle { tools.forget(phrase) }
        request(lookup)
        assertEquals("unavailable", results.last().getString("status"))
        val next = lookup.copy(turn = UUID.randomUUID().toString(), id = UUID.randomUUID().toString())
        request(next)
        compose.onNodeWithText("Cancel").performClick()
        compose.runOnIdle { assertEquals("declined", results.last().getString("status")) }
        assertEquals(listOf("brother"), searches.toList())
        request(next.copy(turn = UUID.randomUUID().toString(), id = UUID.randomUUID().toString(), name = "call"))
        compose.onNodeWithText("Search once").assertIsDisplayed()
        compose.onNodeWithText("Cancel").performClick()
        assertEquals(listOf("brother"), searches.toList())
    }

    @Test fun lookupThenChooseAndSendOnlyOnce() {
        compose.onNodeWithTag("searchAndroidContacts").assertIsOff()
        Screenshots.take("phone-people.png")
        val lookup = PhoneTool(turn, UUID.randomUUID().toString(), "contacts", "brother", "")
        compose.runOnIdle { tools.receive(lookup) }
        compose.waitUntil(5000) { results.isNotEmpty() }
        assertEquals("several", results.single().getString("status"))
        val tool = show("text", "my brother", "I’ll be there in ten minutes.")
        compose.onNodeWithTag("phoneApprove").assertDoesNotExist()
        compose.onNodeWithTag("phoneRecipient0").performClick()
        compose.onNodeWithText("Send text").assertIsDisplayed()
        Screenshots.take("phone-text.png")
        compose.onNodeWithTag("phoneApprove").performClick()
        compose.runOnIdle {
            assertEquals("approved", results.last().getString("status"))
            assertTrue(sent.isEmpty())
            tools.receive(tool.copy(name = "live.phone.run", id = UUID.randomUUID().toString()))
            assertTrue(sent.isEmpty())
            repeat(2) { tools.receive(tool.copy(name = "live.phone.run")) }
            assertEquals(listOf("5550101 I’ll be there in ten minutes."), sent)
            assertEquals("sent", results.last().getString("status"))
            assertFalse(results.toString().contains("Baby Bro"))
            assertFalse(results.toString().contains("5550101"))
        }
    }

    @Test fun disconnectBetweenTapAndRunStopsTheCall() {
        val tool = show("call", "Baby Bro")
        compose.onNodeWithText("Call").assertIsDisplayed()
        Screenshots.take("phone-call.png")
        compose.onNodeWithTag("phoneApprove").performClick()
        compose.runOnIdle {
            active = false
            tools.receive(tool.copy(name = "live.phone.run"))
            assertEquals("unavailable", results.last().getString("status"))
            assertTrue(sent.isEmpty())
        }
    }

    @Test fun deniedPermissionsOnlyOfferDraftAndDialer() {
        allowed = false
        show("call", "Baby Bro")
        compose.onNodeWithText("Open dialer").assertIsDisplayed()
        compose.onNodeWithText("Cancel").performClick()
        nextTurn()
        show("text", "Baby Bro", "Hi!")
        compose.onNodeWithText("Open draft").assertIsDisplayed()
        compose.onNodeWithText("Cancel").performClick()
        assertTrue(sent.isEmpty())
    }

    @Test fun reviewAddressesAndDecline() {
        show("navigate", "10 Main Street, Portland")
        compose.onNodeWithText("Start navigation").assertIsDisplayed()
        Screenshots.take("phone-navigation.png")
        compose.onNodeWithText("Cancel").performClick()
        nextTurn()
        show("browser", "https://example.org/travel")
        compose.onNodeWithText("Open in browser").assertIsDisplayed()
        Screenshots.take("phone-browser.png")
        compose.onNodeWithText("Cancel").performClick()
        compose.runOnIdle { assertEquals(listOf("declined", "declined"), results.map { it.getString("status") }) }
    }
}
