package dev.raticode.mobile.live

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.Instant

class RemFallbacksTest {
    private val now = Instant.parse("2026-12-11T15:00:00Z")

    private fun onCodex(remId: String = Rems.DEFAULT_ID) = JSONObject().put("rem_id", remId).put("kind", "fallback").put("provider", "codex")
        .put("model", "").put("label", "Codex").put("from_provider", "claude_code").put("from_label", "Claude Code")
        .put("cause", "maintenance").put("reason", "it is down for maintenance").put("until", "2026-12-11T18:19:30+00:00")

    private fun stopped(remId: String, revision: Long? = 7) = JSONObject().put("rem_id", remId).put("kind", "stopped")
        .put("provider", "claude_code").put("label", "Claude Code").put("cause", "outage")
        .put("text", "Stopped starting new work: Claude Code failed because it is down or overloaded, and no fallback provider is set.")
        .put("retry_at", "2026-12-11T15:19:30+00:00").put("has_fallbacks", false)
        .apply { if (revision != null) put("self_work_revision", revision) }

    @Test
    fun aRemOnCodexShowsUsingFallbackCodexAndStopSendsTheChange() {
        val home = DesktopViews.parse("rem.home", JSONObject().put("provider_fallbacks", JSONArray().put(onCodex()))) as RemHome
        val item = home.providerFallbacks.single()
        assertTrue(item.onFallback)
        assertEquals("Using fallback Codex. Claude Code failed because it is down for maintenance. Back to Claude Code in 3 h 20 min.",
            RemFallbacks.fallbackLine(item, now))
        // With several Rems the banner names its Rem.
        assertTrue(RemFallbacks.fallbackLine(item, now, "Pax").startsWith("Pax is using fallback Codex."))
        assertEquals("Stop using fallback model", RemFallbacks.STOP_BUTTON)
        val params = RemFallbacks.stopParams(item.remId)
        assertEquals("edit", params.getString("action"))
        assertEquals(Rems.DEFAULT_ID, params.getString("rem_id"))
        assertTrue(params.getBoolean("stop_fallback"))
        assertFalse(params.has("revision"))
        assertTrue(Rems.CHANGE in DesktopViews.ACTIONS)
    }

    @Test
    fun aDesktopWithoutFallbacksShowsNothing() {
        val home = DesktopViews.parse("rem.home", JSONObject()) as RemHome
        assertEquals(emptyList<RemFallbackItem>(), home.providerFallbacks)
        // Unknown kinds and items without a Rem are left out.
        assertEquals(emptyList<RemFallbackItem>(), RemFallbacks.parse(JSONArray().put(JSONObject().put("kind", "other").put("rem_id", "rem"))
            .put(onCodex().put("rem_id", ""))))
        val row = Rems.parseSettings(JSONObject().put("rems", JSONArray().put(JSONObject().put("id", "rem")))).rems.single()
        assertNull(row.fallbackProviders)
        assertNull(row.fallback)
    }

    @Test
    fun aStoppedRemSaysWhenItTriesAgainAndTryAgainStartsItsSelfWork() {
        val item = RemFallbacks.parse(JSONArray().put(stopped("pax-9f00"))).single()
        assertEquals("Stopped starting new work: Claude Code failed because it is down or overloaded, and no fallback provider is set. " +
            "Tries again in 20 min, or as soon as Claude Code answers.", RemFallbacks.stoppedLine(item, now = now))
        assertEquals("Pax's self-work stopped starting new work. Claude Code failed because it is down or overloaded, and no fallback " +
            "provider is set. Tries again in 20 min, or as soon as Claude Code answers.", RemFallbacks.stoppedLine(item, "Pax", now))
        // Past its wait it says nothing about when; a signed-out stop waits for a sign-in.
        assertEquals("", RemFallbacks.stoppedRetry(item, Instant.parse("2026-12-11T15:30:00Z")))
        assertEquals("Starts again once you sign in to Claude Code.", RemFallbacks.stoppedRetry(item.copy(cause = "signed_out"), now))
        val params = RemFallbacks.tryAgainParams(item)!!
        assertTrue(params.getBoolean("start_now"))
        assertEquals(7L, params.getLong("expected_revision"))
        assertEquals("pax-9f00", params.getString("rem_id"))
        // The default Rem's start carries no rem_id; a desktop that sends no revision gets no Try again now.
        assertFalse(RemFallbacks.tryAgainParams(item.copy(remId = Rems.DEFAULT_ID))!!.has("rem_id"))
        assertNull(RemFallbacks.tryAgainParams(RemFallbacks.parse(JSONArray().put(stopped("pax-9f00", null))).single()))
    }

    @Test
    fun theChatShowsOnlyThePickedRemsBanner() {
        val items = RemFallbacks.parse(JSONArray().put(onCodex()).put(stopped("pax-9f00")))
        assertEquals(2, RemFallbacks.shown(items, null).size)
        assertEquals(listOf("pax-9f00"), RemFallbacks.shown(items, "pax-9f00").map { it.remId })
    }

    @Test
    fun settingsReadTheListAndEditItInOrder() {
        val settings = Rems.parseSettings(JSONObject().put("fallback_hours", 4).put("fallback_max", 3).put("rems", JSONArray().put(
            JSONObject().put("id", "rem").put("fallback_providers", JSONArray().put(JSONObject().put("provider", "codex").put("model", "gpt-5.5"))
                .put(JSONObject().put("provider", "cursor").put("model", ""))).put("fallback", onCodex()))))
        assertEquals(4, settings.fallbackHours)
        assertEquals(3, settings.fallbackMax)
        val row = settings.rems.single()
        val listed = row.fallbackProviders!!
        assertEquals(listOf(RemFallbackEntry("codex", "gpt-5.5"), RemFallbackEntry("cursor")), listed)
        assertEquals("Codex", row.fallback?.label)
        val providers = listOf("claude_code" to "Claude Code", "codex" to "Codex", "cursor" to "Cursor")
        assertEquals("Using Codex", RemFallbacks.summary(row.fallback, listed, providers))
        assertEquals("Codex (gpt-5.5) → Cursor", RemFallbacks.summary(null, listed, providers))
        assertEquals("None", RemFallbacks.summary(null, emptyList(), providers))

        val moved = RemFallbacks.move(listed, 1, -1)
        assertEquals(listOf("cursor", "codex"), moved.map { it.provider })
        assertEquals(listed, RemFallbacks.move(listed, 0, -1))
        val sent = RemFallbacks.listParams(moved).getJSONArray("fallback_providers")
        assertEquals("cursor", sent.getJSONObject(0).getString("provider"))
        assertEquals("gpt-5.5", sent.getJSONObject(1).getString("model"))
        // A desktop that doesn't say keeps the desktop's own numbers.
        assertEquals(RemFallbacks.DEFAULT_MAX, Rems.parseSettings(JSONObject()).fallbackMax)
    }

    @Test
    fun choicesExcludeUsedPairsButAllowAnotherModelAndTypedNames() {
        val settings = Rems.parseSettings(JSONObject().put("providers", JSONArray()
            .put(JSONObject().put("id", "openai_api")).put(JSONObject().put("id", "anthropic_api"))
            .put(JSONObject().put("id", "cursor").put("label", "Cursor"))))
        assertEquals(listOf("cursor" to "Cursor"), settings.providers)
        val catalog = mapOf("cursor" to listOf("default", "cli-default", "auto", "auto"))
        val listed = listOf(RemFallbackEntry("cursor"))
        val choices = RemFallbacks.choices(settings, catalog, listed, emptyMap())
        assertNull(RemFallbacks.readyAlternative(choices, listed))
        assertEquals(listOf("auto"), choices.single().models)
        val full = listed + RemFallbackEntry("cursor", "auto")
        assertTrue(RemFallbacks.choices(settings, catalog, full, emptyMap()).isEmpty())
        assertEquals(listOf(""), RemFallbacks.choices(settings, catalog, full, emptyMap(), editing = 0).single().models)
        val typed = RemFallbacks.choices(settings, emptyMap(), full, emptyMap()).single()
        assertFalse(typed.allows(RemFallbackEntry("cursor", " cli-default ").normalized().model))
        assertFalse(typed.allows(RemFallbackEntry("cursor", " auto ").normalized().model))
        assertTrue(typed.allows("composer-2"))
        assertNull(RemFallbacks.readyAlternative(RemFallbacks.choices(settings, emptyMap(), emptyList(), emptyMap()), emptyList()))
    }

    @Test fun workDefaultsAreNeverOfferedAndReadinessIsIndependentOfTheModelCatalog() {
        val view = Rems.parseSettings(JSONObject().put("providers", JSONArray()
            .put(JSONObject().put("id", "codex")).put(JSONObject().put("id", "cursor")))
            .put("fallback_readiness", JSONObject().put("codex", false).put("cursor", true)))
        val catalog = mapOf("codex" to listOf("gpt-5.5", "gpt-5.4"), "cursor" to listOf("auto"))
        val claude = mapOf("provider" to "claude_code")
        val alternatives = RemFallbacks.choices(view, catalog, emptyList(), claude)
        assertEquals(RemFallbackEntry("cursor"), RemFallbacks.readyAlternative(alternatives, emptyList()))
        val unknown = RemFallbacks.choices(view.copy(fallbackReadiness = emptyMap()), catalog, emptyList(), claude)
        assertNull(RemFallbacks.readyAlternative(unknown, emptyList()))
        val unset = RemFallbacks.choices(view, catalog, emptyList(), emptyMap())
        assertEquals(listOf("gpt-5.5", "gpt-5.4"), unset.first().models)
        val config = mapOf("provider" to "codex", "model" to "gpt-5.5")
        val explicit = RemFallbacks.choices(view, catalog, emptyList(), config)
        assertEquals(listOf("gpt-5.4"), explicit.first().models)
        val inherited = RemFallbacks.choices(view.copy(defaults = config), emptyMap(), emptyList(), emptyMap()).first()
        assertFalse(inherited.allows(""))
        assertFalse(inherited.allows("gpt-5.5"))
        assertTrue(inherited.allows("gpt-5.4"))
    }

    @Test fun partialOverridesAndProviderDefaultsReserveOnlyTheEffectiveWorkModel() {
        val settings = Rems.parseSettings(JSONObject()
            .put("providers", JSONArray().put(JSONObject().put("id", "codex")))
            .put("defaults", JSONObject().put("provider", "codex").put("model", "gpt-5.5"))
            .put("rems", JSONArray().put(JSONObject().put("id", "pax").put("work_model", "gpt-5.4")
                .put("config", JSONObject().put("model", "cli-default")))))
        val catalog = mapOf("codex" to listOf("gpt-5.5", "gpt-5.4"))
        val listed = emptyList<RemFallbackEntry>()
        val same = mapOf("provider" to "codex", "model" to "")
        assertEquals(listOf("gpt-5.4"), RemFallbacks.choices(settings, catalog, listed, same).single().models)
        val modelOnly = mapOf("model" to "gpt-5.4")
        assertEquals(listOf("gpt-5.5"), RemFallbacks.choices(settings, catalog, listed, modelOnly).single().models)
        val row = settings.rems.single()
        val choices = RemFallbacks.choices(settings, catalog, listed, row.config, workModel = row.workModel)
        assertEquals(listOf("gpt-5.5"), choices.single().models)
        val typed = RemFallbacks.choices(settings, emptyMap(), listed, row.config, workModel = row.workModel).single()
        assertFalse(typed.allows(""))
        assertFalse(typed.allows("gpt-5.4"))
        assertTrue(typed.allows("gpt-5.5"))
        val switched = settings.copy(defaults = mapOf("provider" to "cursor", "model" to "gpt-5.5"))
        assertEquals(catalog["codex"], RemFallbacks.choices(switched, catalog, listed, same).single().models)
    }
}
