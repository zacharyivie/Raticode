package dev.raticode.mobile.ui

import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.annotation.RequiresApi
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import dev.raticode.mobile.live.ChatLinks
import dev.raticode.mobile.live.PhonePeople
import dev.raticode.mobile.live.PhoneTools
import dev.raticode.mobile.live.PhoneUse
import dev.raticode.mobile.live.PickPhoneNumber
import dev.raticode.mobile.live.SavedPerson
import dev.raticode.mobile.live.readPickedContact
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** The phone owns the selection and the tap. Neither the pick nor the choices go into chat. */
@RequiresApi(29)
@Composable
internal fun PhoneToolReview(tools: PhoneTools) {
    val shown = tools.review ?: return
    val activity = LocalContext.current.findActivity() ?: return
    val tool = shown.tool
    if (shown.askSearch) {
        Dialog(onDismissRequest = { tools.decline(shown) }) {
            val view = LocalView.current
            Surface(shape = MaterialTheme.shapes.extraLarge, modifier = Modifier.fillMaxWidth()) {
                Column(Modifier.padding(20.dp).verticalScroll(rememberScrollState()),
                    verticalArrangement = Arrangement.spacedBy(16.dp)) {
                    Text("Search for “${tool.query}”?", style = MaterialTheme.typography.headlineSmall)
                    Text("Allow this search for one voice request. Rem can see whether there’s a match. Names and numbers stay on your phone.")
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.End)) {
                        TextButton(onClick = { tools.decline(shown) }) { Text("Cancel") }
                        Button(onClick = { tools.allowSearch(shown, view) }, modifier = Modifier.testTag("phoneSearch")) {
                            Text("Search once")
                        }
                    }
                }
            }
        }
        return
    }
    val scope = rememberCoroutineScope()
    var selected by remember(shown) { mutableStateOf(shown.choices.singleOrNull()) }
    var picked by remember(shown) { mutableStateOf<SavedPerson?>(null) }
    var problem by remember(shown) { mutableStateOf<String?>(null) }
    val picker = rememberLauncherForActivityResult(PickPhoneNumber()) { uri ->
        tools.picking = false
        if (uri != null) scope.launch {
            val contact = withContext(Dispatchers.IO) { readPickedContact(activity, uri) }
            if (contact == null || PhonePeople.usableNumber(contact.number) == null) {
                problem = "That number can’t be used. Choose another contact."
            } else {
                picked = PhonePeople.once(contact, System.currentTimeMillis())
                selected = picked
                problem = null
            }
        }
    }
    val person = tool.name == "call" || tool.name == "text"
    val number = selected?.number.orEmpty()
    val use = if (!person || selected != null) tools.use(tool, number) else null
    val title = when (tool.name) {
        "call" -> "Call " + tool.query
        "text" -> "Text " + tool.query
        "navigate" -> "Directions"
        else -> "Open link"
    }
    Dialog(onDismissRequest = { tools.decline(shown) }) {
        val view = LocalView.current
        Surface(shape = MaterialTheme.shapes.extraLarge, modifier = Modifier.fillMaxWidth().testTag("phoneReview")) {
            Column(Modifier.padding(20.dp), verticalArrangement = Arrangement.spacedBy(16.dp)) {
                Column(Modifier.weight(1f, fill = false).verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                    Text(title, style = MaterialTheme.typography.headlineSmall)
                    if (!person) Text(tool.query, style = MaterialTheme.typography.bodyLarge)
                    if (tool.body.isNotEmpty()) Text(tool.body, style = MaterialTheme.typography.bodyLarge)
                    if (person) {
                        val choices = (listOfNotNull(picked) + shown.choices).distinctBy { it.number }
                        if (choices.size != 1) Text(if (choices.isEmpty()) "Choose a number from your contacts." else "Which number?",
                            style = MaterialTheme.typography.titleSmall)
                        choices.forEachIndexed { index, choice ->
                            val checked = selected?.number == choice.number
                            Surface(onClick = { selected = choice }, enabled = !tools.approved,
                                color = if (checked) MaterialTheme.colorScheme.primaryContainer else MaterialTheme.colorScheme.surfaceVariant,
                                shape = MaterialTheme.shapes.medium, modifier = Modifier.fillMaxWidth().testTag("phoneRecipient$index")) {
                                Row(Modifier.padding(12.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                                    if (choices.size > 1) RadioButton(selected = checked, onClick = null)
                                    Column(Modifier.weight(1f)) {
                                        Text(ChatLinks.inOrder(choice.contactName), style = MaterialTheme.typography.titleMedium)
                                        Text(listOf(ChatLinks.inOrder(choice.label), "ending " + PhonePeople.ending(choice.number))
                                            .filter { it.isNotBlank() }.joinToString(" · "), style = MaterialTheme.typography.bodyMedium)
                                    }
                                }
                            }
                        }
                        TextButton(enabled = !tools.approved, onClick = {
                            tools.picking = true
                            try { picker.launch(Unit) } catch (_: android.content.ActivityNotFoundException) {
                                tools.picking = false; problem = NO_PICKER
                            }
                        }) { Text(if (choices.isEmpty()) "Choose contact" else "Someone else") }
                        problem?.let { Text(it, color = MaterialTheme.colorScheme.error) }
                        if (use == PhoneUse.DRAFT) Text("Send from your messaging app.", style = MaterialTheme.typography.bodyMedium)
                    }
                }
                @OptIn(ExperimentalLayoutApi::class)
                FlowRow(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.End)) {
                    TextButton(onClick = { tools.decline(shown) }) { Text("Cancel") }
                    if (use != null) Button(enabled = !tools.approved, modifier = Modifier.testTag("phoneApprove"),
                        onClick = { tools.approve(shown, activity, view, use, number) }) {
                        Text(if (tools.approved) "Connecting…" else use.label)
                    }
                }
            }
        }
    }
}
