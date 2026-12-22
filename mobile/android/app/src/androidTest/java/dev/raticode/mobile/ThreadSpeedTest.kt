package dev.raticode.mobile

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.unit.dp
import dev.raticode.mobile.ui.RaticodeTheme
import dev.raticode.mobile.ui.ThreadModels
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test

class ThreadSpeedTest {
    @get:Rule val compose = createComposeRule()

    @Test fun onlyTheSpeedsListedOnTheDesktopCanBeChosen() {
        val models = listOf("gpt-6.1-terra", "gpt-6.1-terra@fast", "gpt-6.2-sol", "gpt-6.2-sol@fast", "gpt-6.2-sol@ultrafast", "other")
        var chosen by mutableStateOf(models.first())
        compose.setContent {
            RaticodeTheme(darkTheme = true) {
                AlertDialog(onDismissRequest = {}, title = { Text("Thread settings") }, text = {
                    Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Text("Provider and model", style = MaterialTheme.typography.titleSmall)
                        Text("Uses this thread's desktop permissions and resources.", style = MaterialTheme.typography.bodySmall)
                        FilterChip(true, {}, label = { Text("codex") })
                        ThreadModels("codex", models, models, chosen) { chosen = it }
                    }
                }, confirmButton = { TextButton(onClick = {}) { Text("Apply") } },
                    dismissButton = { TextButton(onClick = {}) { Text("Cancel") } })
            }
        }
        compose.onNodeWithText("Ultrafast").assertDoesNotExist()
        compose.onNodeWithText("Fast").performClick().assertIsSelected()
        assertEquals("gpt-6.1-terra@fast", chosen)
        Screenshots.take("thread-speed.png")
        compose.onNodeWithText("Provider default").performClick()
        assertEquals("gpt-6.1-terra", chosen)
        compose.onNodeWithText("gpt-6.2-sol").performScrollTo().performClick()
        compose.onNodeWithText("Ultrafast").performScrollTo().performClick()
        assertEquals("gpt-6.2-sol@ultrafast", chosen)
        compose.onNodeWithText("other").performScrollTo().performClick()
        compose.onNodeWithText("Speed").assertDoesNotExist()
    }
}
