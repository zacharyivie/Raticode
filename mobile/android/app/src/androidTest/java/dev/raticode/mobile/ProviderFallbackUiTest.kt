package dev.raticode.mobile

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.unit.dp
import dev.raticode.mobile.live.*
import dev.raticode.mobile.ui.FallbackProviders
import dev.raticode.mobile.ui.ProviderFallbackBanner
import dev.raticode.mobile.ui.RaticodeTheme
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import java.time.Instant

/**
 * A Rem's fallback above Rem's chat, with Stop using fallback model, a stopped Rem with Try again now, and the Fallback
 * providers section of Settings › Rems.
 */
class ProviderFallbackUiTest {
    @get:Rule val compose = createComposeRule()

    private val now = Instant.now()
    private val providers = listOf("claude_code" to "Claude Code", "codex" to "Codex", "cursor" to "Cursor")

    private fun home(vararg items: JSONObject): RemHome =
        DesktopViews.parse("rem.home", JSONObject().put("provider_fallbacks", JSONArray(items.toList()))) as RemHome

    private fun onCodex(remId: String = Rems.DEFAULT_ID) = JSONObject().put("rem_id", remId).put("kind", "fallback").put("provider", "codex")
        .put("label", "Codex").put("from_provider", "claude_code").put("from_label", "Claude Code").put("cause", "maintenance")
        .put("reason", "it is down for maintenance").put("until", now.plusSeconds(3 * 3600 + 19 * 60 + 30).toString())

    private fun stopped(remId: String) = JSONObject().put("rem_id", remId).put("kind", "stopped").put("provider", "claude_code")
        .put("label", "Claude Code").put("cause", "outage")
        .put("text", "Stopped starting new work: Claude Code failed because it is down or overloaded, and no fallback provider is set.")
        .put("retry_at", now.plusSeconds(19 * 60 + 30).toString()).put("has_fallbacks", false).put("self_work_revision", 7)

    @Test fun aRemOnCodexShowsUsingFallbackCodexAndStopSendsTheChange() {
        val item = home(onCodex()).providerFallbacks.single()
        val sent = mutableListOf<JSONObject>()
        compose.setContent {
            RaticodeTheme(darkTheme = true) {
                Surface(Modifier.fillMaxSize().safeDrawingPadding()) {
                    Column {
                        ProviderFallbackBanner(item, "", now, enabled = true, busy = false,
                            onStop = { sent += RemFallbacks.stopParams(item.remId) }, onTryAgain = null)
                        Text("Rem's chat", Modifier.padding(16.dp), style = MaterialTheme.typography.bodyMedium)
                    }
                }
            }
        }
        compose.onNodeWithText("Using fallback Codex", substring = true).assertIsDisplayed()
        compose.onNodeWithText("Back to Claude Code in 3 h 20 min", substring = true).assertIsDisplayed()
        Screenshots.take("fallback-banner-dark.png")
        compose.onNodeWithText("Stop using fallback model").assertIsDisplayed().performClick()
        val params = sent.single()
        assertEquals("edit", params.getString("action"))
        assertEquals(Rems.DEFAULT_ID, params.getString("rem_id"))
        assertTrue(params.getBoolean("stop_fallback"))
    }

    @Test fun severalRemsEachGetANamedBannerAndAStoppedRemCanTryAgain() {
        val items = home(onCodex("pax-9f00"), stopped("cody-1a2b")).providerFallbacks
        val tried = mutableListOf<JSONObject>()
        compose.setContent {
            RaticodeTheme(darkTheme = false) {
                Surface(Modifier.fillMaxSize().safeDrawingPadding()) {
                    Column {
                        ProviderFallbackBanner(items[0], "Pax", now, enabled = true, busy = false, onStop = {}, onTryAgain = null)
                        ProviderFallbackBanner(items[1], "Cody", now, enabled = true, busy = false, onStop = {},
                            onTryAgain = RemFallbacks.tryAgainParams(items[1])?.let { p -> { tried += p } })
                        Text("Rem's chat", Modifier.padding(16.dp), style = MaterialTheme.typography.bodyMedium)
                    }
                }
            }
        }
        compose.onNodeWithText("Pax is using fallback Codex", substring = true).assertIsDisplayed()
        compose.onNodeWithText("Cody's self-work stopped starting new work", substring = true).assertIsDisplayed()
        compose.onNodeWithText("Tries again in 20 min", substring = true).assertIsDisplayed()
        Screenshots.take("fallback-banners-light.png")
        compose.onNodeWithText("Try again now").assertIsDisplayed().performClick()
        assertEquals(true, tried.single().getBoolean("start_now"))
        assertEquals(7L, tried.single().getLong("expected_revision"))
        assertEquals("cody-1a2b", tried.single().getString("rem_id"))
    }

    @Test fun settingsListTheFallbacksInOrderAndChangeThem() {
        var listed by mutableStateOf(listOf(RemFallbackEntry("codex", "gpt-5.5"), RemFallbackEntry("cursor")))
        val stops = mutableListOf<Unit>()
        val settings = Rems.parseSettings(JSONObject().put("fallback_hours", 4).put("fallback_max", 5)
            .put("providers", JSONArray(providers.map { JSONObject().put("id", it.first).put("label", it.second) }))
            .put("rems", JSONArray().put(JSONObject().put("id", "pax-9f00").put("name", "Pax").put("config", JSONObject().put("provider", "claude_code"))
                .put("fallback_providers", JSONArray()).put("fallback", onCodex("pax-9f00")))))
        val row = settings.rems.single()
        compose.setContent {
            RaticodeTheme(darkTheme = true) {
                Surface(Modifier.fillMaxSize().safeDrawingPadding()) {
                    Column(Modifier.verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(16.dp)) {
                        FallbackProviders(settings, row, listed, mapOf("codex" to listOf("gpt-5.5")), busy = false, enabled = true, onSave = { listed = it }, onStop = { stops += Unit })
                    }
                }
            }
        }
        compose.onNodeWithText("Fallback providers").assertIsDisplayed()
        compose.onNodeWithText("Using Codex").assertIsDisplayed()
        compose.onNodeWithTag("remsFallback-1").assertIsDisplayed()
        Screenshots.take("fallback-settings-dark.png")
        compose.onNodeWithContentDescription("Move fallback 2 up").performClick()
        compose.runOnIdle { assertEquals(listOf("cursor", "codex"), listed.map { it.provider }) }
        // Codex is already listed with a named model. Its default is still a choice.
        compose.onNodeWithTag("remsFallbackAdd").performScrollTo().performClick()
        compose.runOnIdle { assertEquals(2, listed.size) }
        compose.onNodeWithTag("remsFallbackSave-2").performScrollTo().performClick()
        compose.runOnIdle { assertEquals(RemFallbackEntry("codex"), listed.last()) }
        compose.onNodeWithContentDescription("Remove fallback 3").performScrollTo().performClick()
        compose.runOnIdle { assertEquals(2, listed.size) }
        compose.onNodeWithTag("remsFallbackStop").performScrollTo().performClick()
        assertEquals(1, stops.size)
    }

    @Test fun addOnlySavesDistinctReadyChoicesUntilTheLimit() {
        val settings = Rems.parseSettings(JSONObject().put("fallback_max", 2)
            .put("providers", JSONArray(providers.map { JSONObject().put("id", it.first).put("label", it.second) }))
            .put("defaults", JSONObject().put("provider", "claude_code"))
            .put("fallback_readiness", JSONObject().put("codex", false).put("cursor", true).put("claude_code", true))
            .put("rems", JSONArray().put(JSONObject().put("id", "rem").put("name", "Rem"))))
        val catalog = mapOf("codex" to listOf("gpt-5.5"), "claude_code" to listOf("sonnet"), "cursor" to listOf("auto", "composer-2"))
        val sent = mutableListOf<List<RemFallbackEntry>>()
        var listed by mutableStateOf(emptyList<RemFallbackEntry>())
        compose.setContent {
            RaticodeTheme(darkTheme = false) {
                Surface(Modifier.fillMaxSize().safeDrawingPadding()) {
                    Column(Modifier.verticalScroll(rememberScrollState()).padding(16.dp)) {
                        FallbackProviders(settings, settings.rems.single(), listed, catalog, busy = false, enabled = true,
                            onSave = { sent += it; listed = it }, onStop = {})
                    }
                }
            }
        }
        compose.onNodeWithTag("remsFallbackAdd").performClick()
        compose.runOnIdle { assertEquals(listOf(RemFallbackEntry("cursor")), sent.single()) }
        compose.onNodeWithTag("remsFallbackAdd").performClick()
        compose.runOnIdle { assertEquals(1, sent.size) }
        compose.onNodeWithContentDescription("Fallback 2 provider").performClick()
        compose.onNodeWithText("Codex · Unavailable").assertIsDisplayed()
        Screenshots.take("fallback-readiness.png")
        compose.onNodeWithText("Cursor · Ready").performClick()
        compose.onNodeWithContentDescription("Fallback 2 model").performClick()
        compose.onNodeWithText("composer-2").performClick()
        compose.onNodeWithTag("remsFallbackSave-1").performScrollTo().assertIsDisplayed()
        Screenshots.take("fallback-choice.png")
        compose.onNodeWithTag("remsFallbackSave-1").performClick()
        compose.runOnIdle { assertEquals(listOf(RemFallbackEntry("cursor"), RemFallbackEntry("cursor", "composer-2")), sent.last()) }
        compose.onNodeWithTag("remsFallbackAdd").assertDoesNotExist()
    }

    @Test fun unsetWorkProviderSkipsCodexDefaultButAllowsNamedCodexModels() {
        val settings = Rems.parseSettings(JSONObject()
            .put("providers", JSONArray(providers.drop(1).map { JSONObject().put("id", it.first).put("label", it.second) }))
            .put("fallback_readiness", JSONObject().put("codex", true).put("cursor", true))
            .put("rems", JSONArray().put(JSONObject().put("id", "rem"))))
        val catalog = mapOf("codex" to listOf("gpt-5.5", "gpt-5.4"), "cursor" to listOf("auto"))
        var listed by mutableStateOf(emptyList<RemFallbackEntry>())
        compose.setContent {
            RaticodeTheme(darkTheme = false) {
                Surface(Modifier.fillMaxSize().safeDrawingPadding()) {
                    Column(Modifier.verticalScroll(rememberScrollState()).padding(16.dp)) {
                        FallbackProviders(settings, settings.rems.single(), listed, catalog, busy = false, enabled = true,
                            onSave = { listed = it }, onStop = {})
                    }
                }
            }
        }
        compose.onNodeWithTag("remsFallbackAdd").performClick()
        compose.runOnIdle { assertEquals(listOf(RemFallbackEntry("cursor")), listed) }
        compose.onNodeWithTag("remsFallbackAdd").performClick()
        compose.onNodeWithContentDescription("Fallback 2 provider").performClick()
        compose.onNodeWithText("Codex · Ready").performClick()
        compose.onNodeWithContentDescription("Fallback 2 model").performClick()
        // The only Default model on screen belongs to Cursor in the first row.
        compose.onAllNodesWithText("Default model").assertCountEquals(1)
        compose.onNodeWithText("gpt-5.4").assertIsDisplayed()
        Screenshots.take("fallback-work-model.png")
        compose.onNodeWithText("gpt-5.4").performClick()
        compose.onNodeWithTag("remsFallbackSave-1").performScrollTo().performClick()
        compose.runOnIdle { assertEquals(listOf(RemFallbackEntry("cursor"), RemFallbackEntry("codex", "gpt-5.4")), listed) }
    }

    @Test fun aRemUsingTheProviderDefaultCanOnlySaveAnotherModel() {
        val settings = Rems.parseSettings(JSONObject()
            .put("providers", JSONArray().put(JSONObject().put("id", "codex").put("label", "Codex")))
            .put("defaults", JSONObject().put("provider", "codex").put("model", "gpt-5.5"))
            .put("rems", JSONArray().put(JSONObject().put("id", "pax").put("name", "Pax")
                .put("config", JSONObject().put("model", "cli-default")).put("work_model", "gpt-5.4"))))
        val catalog = mapOf("codex" to listOf("gpt-5.4", "gpt-5.5", "gpt-5.3"))
        var listed by mutableStateOf(emptyList<RemFallbackEntry>())
        compose.setContent {
            RaticodeTheme(darkTheme = false) {
                Surface(Modifier.fillMaxSize().safeDrawingPadding()) {
                    Column(Modifier.verticalScroll(rememberScrollState()).padding(16.dp)) {
                        FallbackProviders(settings, settings.rems.single(), listed, catalog, busy = false, enabled = true,
                            onSave = { listed = it }, onStop = {})
                    }
                }
            }
        }
        compose.onNodeWithTag("remsFallbackAdd").performClick()
        compose.runOnIdle { assertTrue(listed.isEmpty()) }
        compose.onNodeWithContentDescription("Fallback 1 model").performClick()
        compose.onNodeWithText("Default model").assertDoesNotExist()
        compose.onNodeWithText("gpt-5.4").assertDoesNotExist()
        compose.onNodeWithText("gpt-5.3").assertIsDisplayed()
        Screenshots.take("fallback-provider-default.png")
        compose.onNodeWithText("gpt-5.3").performClick()
        compose.onNodeWithTag("remsFallbackSave-0").performClick()
        compose.runOnIdle { assertEquals(listOf(RemFallbackEntry("codex", "gpt-5.3")), listed) }
        compose.onNodeWithContentDescription("Fallback 1 model").performClick()
        compose.onNodeWithText("gpt-5.4").assertDoesNotExist()
        compose.onNodeWithText("gpt-5.5").performClick()
        compose.runOnIdle { assertEquals(listOf(RemFallbackEntry("codex", "gpt-5.5")), listed) }
    }
}
