package dev.raticode.mobile.ui

import androidx.activity.compose.BackHandler
import androidx.annotation.RequiresApi
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import dev.raticode.mobile.live.*
import org.json.JSONArray
import org.json.JSONObject

/**
 * Desktop settings › Rems, as Settings › Rems on the desktop: every Rem, adding one (picture, one-word name, what it's for,
 * its projects and max threads), and changing or removing an added one. The default Rem keeps its name.
 */
@RequiresApi(29)
@Composable
internal fun RemsSettingsPage(client: LiveClient, onBack: () -> Unit) {
    DisposableEffect(Unit) { client.openDesktop(Rems.READ); onDispose { client.openDesktop(null) } }
    BackHandler(onBack = onBack)
    val view = client.desktopViews[Rems.READ] as? RemsSettings
    val busy = Rems.READ in client.desktopBusy || !client.connected
    var selected by rememberSaveable { mutableStateOf(Rems.DEFAULT_ID) }
    var adding by rememberSaveable { mutableStateOf(false) }
    // A Rem just added opens once the desktop answers.
    LaunchedEffect(view?.added) { view?.added?.takeIf { it.isNotBlank() }?.let { selected = it; adding = false } }
    fun change(params: JSONObject) = client.desktopAction(Rems.CHANGE, params.put("revision", view?.revision ?: 0))
    Column(Modifier.fillMaxSize().testTag("remsSettings")) {
        Header("Rems", if (busy && client.connected) "Saving…" else "Each Rem works in its own projects", onBack)
        Box(Modifier.weight(1f)) {
            DesktopGate(client, Rems.READ, "Loading your Rems…") {
                if (view != null) Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(16.dp)) {
                    Note("Each Rem is one more coordinator in Rem's chat. Projects no added Rem has go to Rem. Several Rems can share a project.")
                    Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        view.rems.forEach { row ->
                            FilterChip(selected = !adding && row.person.id == selected, onClick = { adding = false; selected = row.person.id },
                                label = { Text(row.person.name) }, leadingIcon = { RemPicture(row.person, 20.dp, 13.dp) },
                                modifier = Modifier.testTag("remsTab-${row.person.id}"))
                        }
                        FilterChip(selected = adding, onClick = { adding = true }, label = { Text("Add a Rem") }, modifier = Modifier.testTag("remsAdd"))
                    }
                    val row = view.rems.firstOrNull { it.person.id == selected } ?: view.rems.firstOrNull()
                    if (adding) AddRemForm(view, busy) { params -> change(params.put("action", "add")) }
                    else if (row != null) key(row.person.id) {
                        RemForm(client, view, row, busy, onChange = { params -> change(params.put("action", "edit").put("rem_id", row.person.id)) },
                            onRemove = { change(JSONObject().put("action", "remove").put("rem_id", row.person.id)); selected = Rems.DEFAULT_ID })
                    }
                }
            }
        }
    }
}

@Composable
private fun PicturePicker(pictures: List<String>, selected: String, enabled: Boolean, onPick: (String) -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text("Picture", style = MaterialTheme.typography.labelLarge)
        Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            pictures.forEach { picture ->
                val chosen = picture == selected
                Box(Modifier.border(2.dp, if (chosen) MaterialTheme.colorScheme.primary else Color.Transparent, CircleShape).padding(3.dp)
                    .clickable(enabled = enabled, role = Role.RadioButton) { onPick(picture) }
                    .semantics { contentDescription = picture; this.selected = chosen }.testTag("remsPicture-$picture")) {
                    RemPicture(RemPerson("picture", picture, picture), 32.dp, 20.dp)
                }
            }
        }
    }
}

@Composable
private fun ProjectChecks(view: RemsSettings, chosen: List<String>, self: String, enabled: Boolean, onChange: (List<String>) -> Unit) {
    Column {
        Text("Enabled projects", style = MaterialTheme.typography.labelLarge)
        if (view.projects.isEmpty()) Note("Open a project in Raticode on your computer first.")
        view.projects.forEach { project ->
            val on = project.id in chosen
            Row(Modifier.fillMaxWidth().heightIn(min = 48.dp).clickable(enabled = enabled, role = Role.Checkbox) {
                onChange(if (on) chosen - project.id else chosen + project.id)
            }.testTag("remsProject-${project.id}"), verticalAlignment = Alignment.CenterVertically) {
                Checkbox(on, null, enabled = enabled)
                Text(project.name, Modifier.weight(1f))
                val others = project.rems.filter { it != self }
                if (others.isNotEmpty()) Text(others.joinToString(", "), style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
    }
}

@Composable
private fun ThreadsStepper(value: Int, enabled: Boolean, onChange: (Int) -> Unit) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text("Max threads", Modifier.weight(1f))
        TextButton(onClick = { onChange(value - 1) }, enabled = enabled && value > 1,
            modifier = Modifier.semantics { contentDescription = "Fewer threads" }) { Text("−") }
        Text("$value", style = MaterialTheme.typography.bodyLarge, modifier = Modifier.testTag("remsThreads"))
        TextButton(onClick = { onChange(value + 1) }, enabled = enabled && value < 16,
            modifier = Modifier.semantics { contentDescription = "More threads" }) { Text("+") }
    }
}

@Composable
private fun SwitchLine(label: String, checked: Boolean, enabled: Boolean, tag: String, onChange: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth().heightIn(min = 48.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(label, Modifier.weight(1f))
        Switch(checked, onChange, enabled = enabled, modifier = Modifier.testTag(tag).semantics { contentDescription = label })
    }
}

@Composable
private fun AddRemForm(view: RemsSettings, busy: Boolean, onAdd: (JSONObject) -> Unit) {
    val used = view.rems.map { it.person.picture }.toSet()
    var picture by rememberSaveable { mutableStateOf(view.pictures.firstOrNull { it !in used } ?: view.pictures.firstOrNull().orEmpty()) }
    var name by rememberSaveable { mutableStateOf("") }
    // A random unused rat name from the desktop, kept while the form is open.
    val suggested by rememberSaveable { mutableStateOf(view.suggestedName) }
    val shown = name.trim().ifBlank { suggested }
    var purpose by rememberSaveable { mutableStateOf("") }
    var projects by rememberSaveable { mutableStateOf(emptyList<String>()) }
    var threads by rememberSaveable { mutableIntStateOf(2) }
    Column(Modifier.testTag("remsAddForm"), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        PicturePicker(view.pictures, picture, !busy) { picture = it }
        OutlinedTextField(name, { name = it.take(24) }, Modifier.fillMaxWidth().testTag("remsName"), label = { Text("Name") },
            placeholder = if (suggested.isNotBlank()) {{ Text(suggested) }} else null,
            supportingText = { Text("One word. ${if (suggested.isNotBlank()) "Leave it blank to use the name shown. " else ""}Type @${shown.ifBlank { "Name" }} in the chat to talk to it.") },
            singleLine = true)
        OutlinedTextField(purpose, { purpose = it.take(2000) }, Modifier.fillMaxWidth().testTag("remsPurpose"), label = { Text("What it's for") }, minLines = 2)
        ProjectChecks(view, projects, shown, !busy) { projects = it }
        ThreadsStepper(threads, !busy) { threads = it }
        Note("A new Rem starts with self-work off and Rem's models and accounts. Change them after adding it.")
        Button(onClick = {
            onAdd(Rems.newRemName(name, suggested).put("picture", picture).put("instructions", purpose.trim())
                .put("projects", JSONArray(projects)).put("max_threads", threads))
        }, enabled = !busy && shown.isNotBlank(), modifier = Modifier.heightIn(min = 48.dp).testTag("remsAddSave")) {
            Text("Add ${shown.ifBlank { "Rem" }}")
        }
    }
}

@RequiresApi(29)
@Composable
private fun RemForm(client: LiveClient, view: RemsSettings, row: RemSettingsRow, busy: Boolean, onChange: (JSONObject) -> Unit, onRemove: () -> Unit) {
    val person = row.person
    var name by rememberSaveable(person.id, person.name) { mutableStateOf(person.name) }
    var purpose by rememberSaveable(person.id, row.instructions) { mutableStateOf(row.instructions) }
    var confirming by remember { mutableStateOf(false) }
    var askingApproval by remember(person.id) { mutableStateOf(false) }
    Column(Modifier.testTag("remsForm-${person.id}"), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            RemPicture(person, 44.dp, 28.dp)
            Text(if (row.running > 0) "${row.running} running" else "Nothing running", style = MaterialTheme.typography.bodyMedium)
        }
        OutlinedTextField(name, { name = it.take(24) }, Modifier.fillMaxWidth().testTag("remsName"), label = { Text("Name") }, singleLine = true,
            enabled = !person.isDefault, supportingText = if (person.isDefault) {
                { Text("The default Rem is always named Rem. It routes requests to the Rem that fits and answers the rest.") }
            } else null)
        if (!person.isDefault && name.trim() != person.name && name.isNotBlank()) TextButton(onClick = { onChange(JSONObject().put("name", name.trim())) },
            enabled = !busy, modifier = Modifier.testTag("remsRename")) { Text("Rename to ${name.trim()}") }
        if (!person.isDefault) {
            PicturePicker(view.pictures, person.picture, !busy) { onChange(JSONObject().put("picture", it)) }
            OutlinedTextField(purpose, { purpose = it.take(2000) }, Modifier.fillMaxWidth().testTag("remsPurpose"), label = { Text("What ${person.name} is for") }, minLines = 2)
            if (purpose != row.instructions) TextButton(onClick = { onChange(JSONObject().put("instructions", purpose)) }, enabled = !busy) { Text("Save") }
        }
        ProjectChecks(view, row.projects, person.name, !busy) { onChange(JSONObject().put("projects", JSONArray(it))) }
        if (row.hiddenProjects > 0) Note("Also has ${row.hiddenProjects} ${if (row.hiddenProjects == 1) "project" else "projects"} this phone can't see. Saving here keeps them.")
        ThreadsStepper(row.maxThreads, !busy) { onChange(JSONObject().put("max_threads", it)) }
        SwitchLine("Self-work", row.selfWork, !busy, "remsSelfWork") { onChange(JSONObject().put("enabled", it)) }
        SwitchLine("Pull backlog tickets when threads are free", row.pullBacklog, !busy, "remsPull") { onChange(JSONObject().put("auto_pull_backlog", it)) }
        // Turning it on asks first, as on the computer; the desktop refuses it without confirm_auto_approve.
        SwitchLine("Approve its own backlog tickets", row.approveOwn || askingApproval, !busy, "remsApprove") { on ->
            if (on) askingApproval = true else if (askingApproval) askingApproval = false else onChange(Rems.approveOwnParams(false))
        }
        if (askingApproval && !row.approveOwn) Column(Modifier.testTag("remsApproveConfirm"), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(Rems.approveOwnQuestion(person.name), style = MaterialTheme.typography.titleSmall)
            Text(Rems.approveOwnWarning(person.name), style = MaterialTheme.typography.bodyMedium)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Button(onClick = { askingApproval = false; onChange(Rems.approveOwnParams(true)) }, enabled = !busy,
                    modifier = Modifier.testTag("remsApproveTurnOn")) { Text("Turn on") }
                TextButton(onClick = { askingApproval = false }, modifier = Modifier.testTag("remsApproveKeepAsking")) { Text("Keep asking me") }
            }
        }
        if (person.isDefault) Note("Rem's models, accounts and objectives are in Desktop settings and Rem self-work.")
        else {
            Note("${person.name}'s objectives are on the Rem self-work page: pick ${person.name} at the top.")
            ModelLines(client, view, row, busy, onChange)
            if (confirming) Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("Remove ${person.name}? Its open tickets go back to Rem. Running work finishes, and old messages keep its name.")
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(onClick = { confirming = false; onRemove() }, enabled = !busy, colors = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.error),
                        modifier = Modifier.testTag("remsRemoveConfirm")) { Text("Remove") }
                    TextButton(onClick = { confirming = false }) { Text("Cancel") }
                }
            } else TextButton(onClick = { confirming = true }, enabled = !busy, modifier = Modifier.testTag("remsRemove")) { Text("Remove ${person.name}…") }
        }
    }
}

/**
 * An added Rem's chat and work provider, model and effort in the threads' picker ([ModelControls]), and its account per
 * provider. "Same as Rem" follows Rem's, named under it; "Its own" starts from what that ran, as on the desktop.
 */
@RequiresApi(29)
@Composable
private fun ModelLines(client: LiveClient, view: RemsSettings, row: RemSettingsRow, busy: Boolean, onChange: (JSONObject) -> Unit) {
    val choices = listOf("" to "Same as Rem", "own" to "Its own")
    fun config(change: Map<String, String>, accounts: Map<String, String> = row.accounts) = JSONObject().put("config", JSONObject().apply {
        (row.config + change).forEach { (key, value) -> if (value.isNotBlank()) put(key, value) }
        val chosen = accounts.filterValues { it.isNotBlank() }
        if (chosen.isNotEmpty()) put("provider_accounts", JSONObject(chosen))
    })
    for ((label, keys) in listOf("Work" to Triple("provider", "model", "effort"), "Chat" to Triple("chat_provider", "chat_model", "chat_effort"))) {
        val (providerKey, modelKey, effortKey) = keys
        val provider = row.config[providerKey].orEmpty()
        val inherited = Rems.inherited(view.defaults, row.config, chat = providerKey == "chat_provider")
        fun pick(p: String, m: String, e: String) = onChange(config(mapOf(providerKey to p, modelKey to m, effortKey to e)))
        Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                Text(label, Modifier.weight(1f))
                ChoiceMenu(if (provider.isBlank()) "Same as Rem" else "Its own", "$label provider", choices, if (provider.isBlank()) "" else "own",
                    Modifier.testTag("remsProvider-$providerKey"), enabled = !busy) { choice ->
                    if (choice.isBlank()) pick("", "", "")
                    else if (provider.isBlank()) Rems.startOwn(inherited, client.providers.keys.firstOrNull())?.let { pick(it.provider, it.model, it.effort) }
                }
            }
            if (provider.isBlank()) Rems.inheritedLine(inherited, view.providers).takeIf { it.isNotBlank() }?.let {
                Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.testTag("remsInherited-$providerKey"))
            }
            if (provider.isNotBlank()) ModelControls(client, provider, row.config[modelKey].orEmpty(), row.config[effortKey].orEmpty(), !busy) { p, m, e -> pick(p, m, e) }
        }
    }
    if (view.accounts.isNotEmpty()) Column {
        Text("Coding agent accounts", style = MaterialTheme.typography.labelLarge)
        view.accounts.forEach { choice ->
            val current = row.accounts[choice.provider].orEmpty()
            val options = listOf("" to "Same as Rem", "auto" to "Choose by usage") + choice.accounts.map { it to it }
            Row(Modifier.fillMaxWidth().heightIn(min = 48.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(choice.label, Modifier.weight(1f))
                ChoiceMenu(options.firstOrNull { it.first == current }?.second ?: current, "${choice.label} account", options, current, enabled = !busy) {
                    onChange(config(emptyMap(), row.accounts + (choice.provider to it)))
                }
            }
        }
    }
}
