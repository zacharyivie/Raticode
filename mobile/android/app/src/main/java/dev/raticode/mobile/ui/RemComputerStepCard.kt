package dev.raticode.mobile.ui

import androidx.annotation.RequiresApi
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import dev.raticode.mobile.live.LiveClient
import dev.raticode.mobile.live.RemComputerStep
import dev.raticode.mobile.live.RemHome
import org.json.JSONObject

/**
 * What only the user can do before RT Computer Use goes on, or what went wrong, and Continue while it waits. The words come
 * from the computer's screen, so they show as plain text, never as Markdown or links. A refused Continue says why here.
 */
@RequiresApi(29)
@Composable
internal fun RemComputerStepCard(client: LiveClient, messageId: String, step: RemComputerStep) {
    if (!step.open && step.step.isBlank() && step.note.isBlank()) return
    // The chat's own reads share this key, so only a failure after a tap here is about this card.
    var pressed by rememberSaveable(messageId) { mutableStateOf(false) }
    RemComputerStepContent(step, enabled = "rem.home" !in client.desktopBusy && client.connected && client.desktopControl,
        error = client.desktopErrors["rem.home"].takeIf { pressed && step.open }) {
        pressed = true
        client.desktopAction(RemHome.COMPUTER_CONTINUE, JSONObject().put("message_id", messageId))
    }
}

/** The card itself, drawn from what [RemComputerStepCard] reads off the client. */
@Composable
internal fun RemComputerStepContent(step: RemComputerStep, enabled: Boolean, error: String?, onContinue: () -> Unit) {
    val scheme = MaterialTheme.colorScheme
    Surface(shape = RoundedCornerShape(12.dp), color = scheme.surface, border = BorderStroke(1.dp, if (step.open) scheme.primary else scheme.outlineVariant),
        modifier = Modifier.widthIn(max = 520.dp).fillMaxWidth().testTag("remComputerStep")) {
        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            if (step.step.isNotBlank()) {
                if (step.label.isNotBlank()) Text(step.label, style = MaterialTheme.typography.labelMedium, color = if (step.open) scheme.primary else scheme.onSurfaceVariant)
                Text(step.step, style = MaterialTheme.typography.bodyLarge, color = if (step.open) scheme.onSurface else scheme.onSurfaceVariant)
            }
            if (step.open) {
                Button(onClick = onContinue, enabled = enabled, modifier = Modifier.testTag("remComputerContinue")) { Text("Continue") }
                if (error != null) Text(error, Modifier.semantics { liveRegion = LiveRegionMode.Polite }, style = MaterialTheme.typography.bodySmall, color = scheme.error)
            } else if (step.note.isNotBlank()) Text(step.note, style = MaterialTheme.typography.bodySmall, color = scheme.onSurfaceVariant)
        }
    }
}
