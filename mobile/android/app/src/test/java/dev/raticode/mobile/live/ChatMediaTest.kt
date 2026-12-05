package dev.raticode.mobile.live

import dev.raticode.mobile.ui.tileNote
import org.junit.Assert.*
import org.junit.Test

/** Which files Rem sends preview inline, and what their tiles say before the preview is ready. */
class ChatMediaTest {
    @Test fun picturesAndVideosAreKnownByName() {
        for (name in listOf("chart.png", "Photo.JPG", "a.jpeg", "anim.gif", "x.webp", "scan.heic"))
            assertEquals(name, MediaKind.IMAGE, ChatMedia.kind(name))
        for (name in listOf("demo.mp4", "clip.MOV", "a.webm", "phone.3gp", "b.mkv", "c.m4v"))
            assertEquals(name, MediaKind.VIDEO, ChatMedia.kind(name))
        // Other files, and names without a usable extension, keep their plain file row.
        for (name in listOf("notes.txt", "report.html", "song.mp3", "png", "archive.png.zip", "Makefile", "x.péng"))
            assertNull(name, ChatMedia.kind(name))
    }

    @Test fun theGalleryStepsThroughEveryPictureAndWraps() {
        assertEquals(1, ChatMedia.step(0, 4, 1))
        assertEquals(0, ChatMedia.step(3, 4, 1))
        assertEquals(3, ChatMedia.step(0, 4, -1))
        assertEquals(2, ChatMedia.step(3, 4, -1))
        assertEquals(0, ChatMedia.step(0, 1, 1))
        assertEquals(0, ChatMedia.step(0, 0, 1))
        assertEquals("2 of 4", ChatMedia.position(1, 4))
        // A single picture shows no count, as it shows no arrows.
        assertEquals("", ChatMedia.position(0, 1))
    }

    @Test fun aMessagesFilesGroupIntoPicturesRowsAndGone() {
        val states = mapOf("a.png" to "available", "b.png" to "offered", "c.png" to null, "run.log" to null, "demo.mp4" to "receiving",
            "old.mp4" to "expired", "d.png" to "receiving")
        val groups = ChatMedia.group(states.keys.toList(), { it }) { states[it] }
        assertEquals(listOf("a.png", "b.png", "d.png"), groups.pictures)
        // A file that isn't a picture or video keeps its row, which says itself when it's gone.
        assertEquals(listOf("run.log", "demo.mp4"), groups.rows)
        assertEquals(listOf("c.png", "old.mp4"), groups.gone)
    }

    @Test fun attachedAndLinkedFilesGroupLikeTheDesktop() {
        val names = listOf("proving.tap", "shot-1.png", "check.log", "demo.mp4", "shot-2.png", "gone.png", "report.html")
        val groups = ChatMedia.groupAttachments(names, { it }) { it == "proving.tap" || it == "gone.png" }
        // Pictures and videos share the grid, in the order they came; other files are rows; gone files go last together.
        assertEquals(listOf("shot-1.png", "demo.mp4", "shot-2.png"), groups.pictures)
        assertEquals(listOf("check.log", "report.html"), groups.rows)
        assertEquals(listOf("proving.tap", "gone.png"), groups.gone)
        assertEquals(MediaGroups(emptyList<String>(), emptyList(), emptyList()), ChatMedia.groupAttachments(emptyList<String>(), { it }) { false })
    }

    @Test fun durationsReadLikeAPlayer() {
        assertEquals("0:00", ChatMedia.duration(0))
        assertEquals("0:03", ChatMedia.duration(2_600))
        assertEquals("1:05", ChatMedia.duration(65_000))
        assertEquals("1:02:03", ChatMedia.duration(3_723_000))
        assertEquals("0:00", ChatMedia.duration(-5))
    }

    @Test fun tilesSayWhatIsHappening() {
        assertEquals("Downloading 45%", tileNote(MediaKind.VIDEO, "receiving", 45, true, null))
        assertEquals("Downloading", tileNote(MediaKind.IMAGE, "offered", 0, true, null))
        assertEquals("Connect to your desktop to load this video", tileNote(MediaKind.VIDEO, "offered", 0, false, null))
        assertEquals("Loading picture", tileNote(MediaKind.IMAGE, "available", 100, true, MediaPreview.Loading))
        assertEquals("This phone can't preview this video. Open it in another app instead.",
            tileNote(MediaKind.VIDEO, "available", 100, true, MediaPreview.Failed))
        for (state in listOf(null, "failed", "cancelled"))
            assertEquals("This picture is no longer available. Ask Rem to send it again.", tileNote(MediaKind.IMAGE, state, 0, true, null))
    }
}
