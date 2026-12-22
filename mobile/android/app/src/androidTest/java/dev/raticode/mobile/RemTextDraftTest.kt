package dev.raticode.mobile

import android.app.Application
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Surface
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.unit.dp
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.LiveClient
import dev.raticode.mobile.live.Rems
import dev.raticode.mobile.ui.Header
import dev.raticode.mobile.ui.RaticodeTheme
import dev.raticode.mobile.ui.RemForm
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test

class RemTextDraftTest {
    @get:Rule val compose = createComposeRule()

    private fun listing(revision: Int, name: String, purpose: String) = Rems.parseSettings(JSONObject("""
        {"revision":$revision,"rems":[{"id":"pax","name":"$name","picture":"teal","instructions":"$purpose"}]}
    """))

    private var view by mutableStateOf(listing(4, "Pax", "Review tests"))
    private val sent = mutableListOf<JSONObject>()
    private lateinit var dismissKeyboard: () -> Unit
    private lateinit var client: LiveClient

    @Before fun showForm() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        client = compose.runOnUiThread { TestClients.make(app).apply { publish("connected", true) } }
        compose.setContent {
            val focus = LocalFocusManager.current
            val keyboard = LocalSoftwareKeyboardController.current
            dismissKeyboard = { keyboard?.hide(); focus.clearFocus() }
            RaticodeTheme(darkTheme = false) {
                Surface(Modifier.fillMaxSize()) {
                    Column(Modifier.safeDrawingPadding()) {
                        Header("Rems")
                        Column(Modifier.verticalScroll(rememberScrollState()).padding(16.dp)) {
                            RemForm(client, view, view.rems.single(), busy = false, onChange = { sent.add(it) },
                                onSavePicture = { _, _ -> }, onRemove = {},
                                onSaveText = { sent.add(it); "request-${sent.size}" })
                        }
                    }
                }
            }
        }
    }

    @Test fun renameKeepsLeadingAtUntilTheDesktopConfirmsFinn() {
        val name = compose.onNodeWithTag("remsName")
        name.performTextClearance()
        name.performTextInput("@Finn")
        name.assertTextContains("@Finn")
        compose.runOnIdle { assertTrue(sent.isEmpty()); dismissKeyboard() }
        compose.onNodeWithTag("remsRename").performClick()
        name.assertTextContains("@Finn")
        compose.runOnIdle {
            assertEquals("@Finn", sent.single().getString("name"))
            assertEquals(4, sent.single().getInt("revision"))
            client.publish("lastRemEdit", "request-1")
            view = listing(5, "Finn", "Review tests")
        }
        name.assertTextContains("Finn")
        compose.onNodeWithTag("remsNameConflict").assertDoesNotExist()
        compose.onNodeWithTag("remsRename").assertDoesNotExist()
        Screenshots.take("rem-name-saved.png")
        compose.runOnIdle { view = listing(6, "Kit", "Review tests") }
        name.assertTextContains("Kit")
        compose.runOnIdle { assertEquals(1, sent.size) }
    }

    @Test fun refreshAndResolveEachFieldWithTheRevisionShown() {
        val name = compose.onNodeWithTag("remsName")
        val purpose = compose.onNodeWithTag("remsPurpose")
        fun choose(tag: String, action: String) = compose.onNode(
            hasAnyAncestor(hasTestTag(tag + "Conflict")) and hasText(action)
        ).performScrollTo().performClick()

        compose.runOnIdle { view = listing(5, "Kit", "Review docs") }
        purpose.assertTextContains("Review docs")
        name.assertTextContains("Kit")
        compose.onNodeWithText("Save").assertDoesNotExist()
        name.performTextClearance()
        name.performTextInput("Finn")
        purpose.performTextReplacement("Review the Android app")
        compose.runOnIdle { dismissKeyboard(); view = listing(6, "Ash", "Review docs") }
        compose.onNodeWithTag("remsPurposeConflict").assertDoesNotExist()
        compose.runOnIdle { view = listing(7, "Ash", "Review the website") }
        name.assertTextContains("Finn")
        purpose.assertTextContains("Review the Android app")
        compose.onNodeWithText("Ash").assertIsDisplayed()
        compose.onNodeWithText("Review the website").assertIsDisplayed()
        Screenshots.take("rem-text-conflicts.png")

        choose("remsName", "Keep saved")
        name.assertTextContains("Ash")
        compose.runOnIdle { assertTrue(sent.isEmpty()) }
        choose("remsPurpose", "Save draft")
        compose.runOnIdle {
            // An unseen eighth revision makes this request stale. Show the refusal's fresh listing.
            assertEquals(7, sent.single().getInt("revision"))
            assertEquals("Review the Android app", sent.single().getString("instructions"))
            assertEquals(2, sent.single().length())
            view = listing(8, "Ash", "Review the CLI")
        }
        purpose.assertTextContains("Review the Android app")
        compose.onNodeWithText("Review the CLI").assertIsDisplayed()
        choose("remsPurpose", "Keep saved")
        purpose.assertTextContains("Review the CLI")
        name.performTextReplacement("Pip")
        compose.runOnIdle { view = listing(9, "Cody", "Review the CLI") }
        choose("remsName", "Save draft")
        compose.runOnIdle {
            assertEquals(2, sent.size)
            assertEquals(9, sent.last().getInt("revision"))
            assertEquals("Pip", sent.last().getString("name"))
            client.publish("lastRemEdit", "request-2")
            view = listing(10, "Pip", "Review the CLI")
        }
        compose.onNodeWithTag("remsNameConflict").assertDoesNotExist()
        compose.runOnIdle { view = listing(11, "Luna", "Review the CLI") }
        name.assertTextContains("Luna")

        // An unrelated update must not trim a space as the next word is being typed.
        purpose.performTextReplacement("Review the CLI ")
        compose.runOnIdle { view = listing(12, "Pax", "Review the CLI") }
        purpose.assertTextContains("Review the CLI ")
        purpose.performTextReplacement("Review the CLI help")
        compose.onNodeWithText("Save").performScrollTo().performClick()
        compose.runOnIdle {
            assertEquals(12, sent.last().getInt("revision"))
            assertEquals("Review the CLI help", sent.last().getString("instructions"))
        }

        // A different response and then a poll match the draft, but neither acknowledges it.
        compose.runOnIdle {
            client.publish("lastRemEdit", "another-request")
            view = listing(13, "Pax", "Review the CLI help")
        }
        compose.runOnIdle { view = listing(14, "Pax", "Review tests") }
        purpose.assertTextContains("Review the CLI help")
        choose("remsPurpose", "Keep saved")

        purpose.performClick().performTextReplacement("Review docs ")
        compose.runOnIdle { view = listing(15, "Pax", "Review docs") }
        purpose.assertTextContains("Review docs ")
        compose.runOnIdle { view = listing(16, "Pax", "Investigate testing") }
        purpose.assertTextContains("Review docs ")
        compose.onNodeWithText("Investigate testing").assertExists()
        compose.runOnIdle { assertEquals(3, sent.size) }
        choose("remsPurpose", "Save draft")
        // Continuing to type before the reply arrives starts a new draft.
        purpose.performTextReplacement("Review docs and examples")
        compose.runOnIdle {
            client.publish("lastRemEdit", "request-4")
            view = listing(17, "Pax", "Review docs")
        }
        purpose.assertTextContains("Review docs and examples")
        compose.onNodeWithTag("remsPurposeConflict").assertExists()
    }
}
