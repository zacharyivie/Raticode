package dev.raticode.mobile.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp

/** The desktop sends speed choices as model IDs so earlier phones can pick them too. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun ThreadModels(
    provider: String,
    models: List<String>,
    available: List<String>,
    selected: String,
    choose: (String) -> Unit,
) {
    val speeds = if (provider == "codex" || provider == "claude_code") listOf("fast", "ultrafast") else emptyList()
    fun base(id: String): String {
        val model = id.substringBeforeLast('@')
        return if (id.substringAfterLast('@', "") in speeds && model in available && id in available) model else id
    }
    val current = base(selected)
    models.filter { it == base(it) }.forEach { model ->
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            RadioButton(current == model, { choose(model) })
            TextButton(onClick = { choose(model) }) { Text(model) }
        }
        val options = speeds.filter { "$model@$it" in available }
        if (current == model && options.isNotEmpty()) {
            Text("Speed", style = MaterialTheme.typography.titleSmall)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                FilterChip(selected == model, { choose(model) }, label = { Text("Provider default") })
                options.forEach { speed ->
                    val id = "$model@$speed"
                    FilterChip(selected == id, { choose(id) }, label = { Text(speed.replaceFirstChar { it.uppercase() }) })
                }
            }
            Text("Faster replies can use more credits.", style = MaterialTheme.typography.bodySmall)
        }
    }
}
