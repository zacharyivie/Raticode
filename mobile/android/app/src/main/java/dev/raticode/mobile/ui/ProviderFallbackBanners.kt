package dev.raticode.mobile.ui

import androidx.annotation.RequiresApi
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import dev.raticode.mobile.live.*
import kotlinx.coroutines.delay
import java.time.Instant

/** The time now, read again every 30 seconds, so a "Back to Claude Code in 3 h 20 min" line counts down. */
@Composable
internal fun rememberMinuteClock(): Instant {
    var now by remember { mutableStateOf(Instant.now()) }
    LaunchedEffect(Unit) { while (true) { delay(30_000); now = Instant.now() } }
    return now
}

/**
 * Above Rem's chat, one banner per Rem whose provider broke, as on the desktop: the fallback standing in, how long is left
 * and Stop using fallback model, or why its self-work stopped, when it starts again and Try again now. With several Rems
 * each names its Rem; with one picked ([filter]) only that Rem's shows. A desktop that sends no fallbacks shows none.
 */
@RequiresApi(29)
@Composable
internal fun ProviderFallbackBanners(client: LiveClient, home: RemHome, filter: String?) {
    val shown = RemFallbacks.shown(home.providerFallbacks, filter)
    if (shown.isEmpty()) return
    val now = rememberMinuteClock()
    val enabled = client.connected && client.desktopControl
    Column(Modifier.fillMaxWidth()) {
        shown.forEach { item ->
            val name = if (home.severalRems) Rems.byId(home.rems, item.remId, home.remsFormer).name else ""
            ProviderFallbackBanner(item, name, now, enabled, busy = Rems.READ in client.desktopBusy ||
                Kanban.selfWorkKey(item.remId) in client.desktopBusy,
                onStop = { client.desktopAction(Rems.CHANGE, RemFallbacks.stopParams(item.remId)); client.refreshDesktop() },
                onTryAgain = RemFallbacks.tryAgainParams(item)?.let { params -> { client.desktopAction(Kanban.SETTINGS, params); client.refreshDesktop() } })
        }
    }
}

/** One Rem's banner, drawn from its [item] alone; [onTryAgain] is null when the desktop sent no way to start it now. */
@Composable
internal fun ProviderFallbackBanner(item: RemFallbackItem, name: String, now: Instant, enabled: Boolean, busy: Boolean,
                                    onStop: () -> Unit, onTryAgain: (() -> Unit)?) {
    val (ink, fill) = toneColors(PillTone.WAIT)
    Surface(color = fill, modifier = Modifier.fillMaxWidth().testTag("remFallbackBanner-${item.remId}")) {
        Column(Modifier.padding(start = 16.dp, end = 8.dp, top = 8.dp, bottom = 2.dp)) {
            Text(if (item.onFallback) RemFallbacks.fallbackLine(item, now, name) else RemFallbacks.stoppedLine(item, name, now),
                style = MaterialTheme.typography.bodySmall, color = ink,
                modifier = Modifier.padding(end = 8.dp).semantics { liveRegion = LiveRegionMode.Polite }.testTag("remFallbackLine-${item.remId}"))
            val button: Pair<String, () -> Unit>? = if (item.onFallback) RemFallbacks.STOP_BUTTON to onStop
                else onTryAgain?.let { RemFallbacks.TRY_AGAIN_BUTTON to it }
            if (button != null) Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End, verticalAlignment = Alignment.CenterVertically) {
                TextButton(onClick = button.second, enabled = enabled && !busy, colors = ButtonDefaults.textButtonColors(contentColor = ink),
                    modifier = Modifier.heightIn(min = 48.dp).testTag(if (item.onFallback) "remFallbackStop-${item.remId}" else "remFallbackTryAgain-${item.remId}")) {
                    Text(button.first)
                }
            } else Spacer(Modifier.height(6.dp))
        }
    }
}
