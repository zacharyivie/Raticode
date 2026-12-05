package dev.raticode.mobile.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.luminance
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

// Status pills, avatars and section titles the board, Rem's pages and the scan views share. Each pill also says its state in words.
internal enum class PillTone { RUN, WAIT, BAD, DONE, IDLE, ACCENT }

@Composable
internal fun toneColors(tone: PillTone): Pair<Color, Color> {
    val dark = MaterialTheme.colorScheme.background.luminance() < 0.5f
    return when (tone) {
        PillTone.RUN -> if (dark) Color(0xFF7FD3CF) to Color(0xFF173436) else Color(0xFF17767B) to Color(0xFFDEF1F1)
        PillTone.WAIT -> if (dark) Color(0xFFF0C27A) to Color(0xFF3A2C14) else Color(0xFF8F5D16) to Color(0xFFFBEFD9)
        PillTone.BAD -> if (dark) Color(0xFFF4A39C) to Color(0xFF3D1D1B) else Color(0xFFA13C36) to Color(0xFFF8E3E1)
        PillTone.DONE -> if (dark) Color(0xFF8FD9B6) to Color(0xFF17332A) else Color(0xFF23765A) to Color(0xFFE0F1E8)
        PillTone.IDLE -> if (dark) Color(0xFFB8C4CE) to Color(0xFF263038) else Color(0xFF4D5D6A) to Color(0xFFE8EDF1)
        PillTone.ACCENT -> if (dark) Color(0xFF8AC9E2) to Color(0xFF16313F) else Color(0xFF215879) to Color(0xFFDDEBF3)
    }
}

@Composable
internal fun Pill(text: String, tone: PillTone, modifier: Modifier = Modifier) {
    val (ink, fill) = toneColors(tone)
    Text(text, modifier.clip(RoundedCornerShape(50)).background(fill).padding(horizontal = 8.dp, vertical = 2.dp),
        color = ink, style = MaterialTheme.typography.labelSmall.copy(fontWeight = FontWeight.SemiBold), maxLines = 1)
}

/** Avatar colors, picked by a stable hash of the participant's ID. */
private val AVATAR_COLORS = listOf(0xFF6A4BB0, 0xFF215879, 0xFF17767B, 0xFF2F6FB3, 0xFFA13C36, 0xFF8F5D16, 0xFF5F6F2A, 0xFF7A4A7F, 0xFF3B6E5A, 0xFF4D5D6A)

internal fun avatarColor(id: String): Color {
    var hash = 0L
    for (char in id) hash = (hash * 31 + char.code) and 0xffffffffL
    return Color(AVATAR_COLORS[(hash % AVATAR_COLORS.size).toInt()])
}

internal fun initials(name: String) = name.split(Regex("\\s+")).filter { it.isNotEmpty() }.joinToString("") { it.take(1) }.take(2).uppercase().ifEmpty { "?" }

@Composable
internal fun Avatar(name: String, id: String, size: Dp = 32.dp) {
    Box(Modifier.size(size).clip(CircleShape).background(avatarColor(id)), contentAlignment = Alignment.Center) {
        Text(initials(name), color = Color.White, style = MaterialTheme.typography.labelSmall.copy(fontWeight = FontWeight.Bold,
            fontSize = (size.value * 0.36f).sp), maxLines = 1)
    }
}

@Composable
internal fun SectionTitle(text: String, trailing: @Composable RowScope.() -> Unit = {}) {
    Row(Modifier.fillMaxWidth().padding(top = 12.dp, bottom = 2.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(text.uppercase(), Modifier.weight(1f).semantics { heading() }, style = MaterialTheme.typography.labelMedium.copy(letterSpacing = 0.8.sp,
            fontWeight = FontWeight.SemiBold), color = MaterialTheme.colorScheme.onSurfaceVariant)
        trailing()
    }
}

/** A choice menu in a row of filters: as wide as its label, up to a limit. */
internal val MENU = Modifier.width(IntrinsicSize.Max).widthIn(max = 200.dp)
