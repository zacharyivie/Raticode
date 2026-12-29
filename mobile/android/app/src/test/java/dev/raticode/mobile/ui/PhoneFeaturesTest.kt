package dev.raticode.mobile.ui

import dev.raticode.mobile.live.PhoneFeatures
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** Which pages work before the phone is paired: the audit of every bar destination and More page, kept as a test. */
class PhoneFeaturesTest {
    private val generic = PhoneFeatures.reason("SomeFutureDesktopPage")

    @Test fun theBrowserBoardFilesAndVoiceWorkWithoutAComputer() {
        listOf("Browser", "Kanban", "Explorer", "Voice").forEach { assertFalse(it, PhoneFeatures.needsComputer(it)) }
        assertEquals(listOf("Browser", "Kanban", "Explorer", "Voice"), PhoneFeatures.offered.map { it.page })
    }

    @Test fun moreAndThePhonesOwnSettingsWorkWithoutAComputer() {
        listOf(LiveNavigation.MORE, LiveNavigation.NAV_BAR, LiveNavigation.PEOPLE, LiveNavigation.APP_LOCK, LiveNavigation.OPEN_WITH, LiveNavigation.STORAGE)
            .forEach { assertFalse(it, PhoneFeatures.needsComputer(it)) }
    }

    @Test fun everyDesktopPageNeedsTheComputerAndSaysWhy() {
        val desktop = listOf("Rem", "Threads", "Chat", "Files", "Workflows", "Approvals", "Settings", "Usage", "SourceControl", "Developer",
            "Posts", LiveNavigation.SELF_WORK, LiveNavigation.COMPUTERS)
        desktop.forEach { page ->
            assertTrue(page, PhoneFeatures.needsComputer(page))
            assertNotEquals("$page has its own reason", generic, PhoneFeatures.reason(page))
            assertTrue(page, PhoneFeatures.reason(page).contains("Pair this phone"))
        }
        // The connection page holds the pairing controls themselves.
        assertTrue(PhoneFeatures.needsComputer("Desktop"))
    }

    @Test fun everyBarDestinationIsDecided() {
        val onPhone = PhoneFeatures.offered.map { it.page }.toSet()
        LiveNavigation.destinations.forEach { destination ->
            assertEquals(destination.page, destination.page in onPhone, !PhoneFeatures.needsComputer(destination.page))
        }
    }

    @Test fun aPageNobodyListedNeedsTheComputer() {
        assertTrue(PhoneFeatures.needsComputer("SomeFutureDesktopPage"))
        assertTrue(generic.contains("Pair this phone"))
    }
}
