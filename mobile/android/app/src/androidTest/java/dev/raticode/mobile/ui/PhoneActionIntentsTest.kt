package dev.raticode.mobile.ui

import android.content.ActivityNotFoundException
import android.content.Intent
import android.provider.AlarmClock
import androidx.activity.ComponentActivity
import androidx.test.ext.junit.rules.ActivityScenarioRule
import dev.raticode.mobile.live.PhoneAction
import dev.raticode.mobile.live.PhoneActions
import dev.raticode.mobile.live.PhoneIntentSpec
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test

/**
 * The intents Rem's phone action cards and voice mode build, checked as real Android [Intent]s, and how [startSpec]
 * answers when Android starts one, finds no app, or refuses. No other app is opened: the starter is replaced, so
 * nothing here needs a clock, maps or mail app, and no live desktop.
 */
class PhoneActionIntentsTest {
    @get:Rule val scenario = ActivityScenarioRule(ComponentActivity::class.java)

    @Test fun timerSetsLengthAsIntAndKeepsTheClockScreen() {
        val intent = PhoneActions.intent(PhoneAction.Timer(300, "Tea")).toIntent()
        assertEquals(AlarmClock.ACTION_SET_TIMER, intent.action)
        assertNull(intent.data); assertNull(intent.type); assertNull(intent.`package`); assertNull(intent.categories)
        assertExtras(intent, AlarmClock.EXTRA_LENGTH to 300, AlarmClock.EXTRA_SKIP_UI to false, AlarmClock.EXTRA_MESSAGE to "Tea")
        assertEquals(300, intent.getIntExtra(AlarmClock.EXTRA_LENGTH, -1))
        assertFalse(intent.getBooleanExtra(AlarmClock.EXTRA_SKIP_UI, true))
        // An empty label sends no message at all.
        assertExtras(PhoneActions.intent(PhoneAction.Timer(60, "")).toIntent(), AlarmClock.EXTRA_LENGTH to 60, AlarmClock.EXTRA_SKIP_UI to false)
    }

    @Test fun alarmDaysTravelAsAnIntegerArrayListOfCalendarDays() {
        val intent = PhoneActions.intent(PhoneAction.Alarm(7, 30, "Gym", listOf("mon", "wed", "sun"))).toIntent()
        assertEquals(AlarmClock.ACTION_SET_ALARM, intent.action)
        assertNull(intent.data); assertNull(intent.type); assertNull(intent.`package`); assertNull(intent.categories)
        // java.util.Calendar: SUNDAY 1, MONDAY 2, WEDNESDAY 4; in the order the card lists them.
        assertExtras(intent, AlarmClock.EXTRA_HOUR to 7, AlarmClock.EXTRA_MINUTES to 30, AlarmClock.EXTRA_SKIP_UI to false,
            AlarmClock.EXTRA_MESSAGE to "Gym", AlarmClock.EXTRA_DAYS to arrayListOf(2, 4, 1))
        assertEquals(arrayListOf(2, 4, 1), intent.getIntegerArrayListExtra(AlarmClock.EXTRA_DAYS))
        // A one-time alarm sends no days.
        assertFalse(PhoneActions.intent(PhoneAction.Alarm(6, 0, "", emptyList())).toIntent().hasExtra(AlarmClock.EXTRA_DAYS))
    }

    @Test fun calendarEventInsertsWithItsTypeAndTypedFields() {
        val event = PhoneAction.CalendarEvent("Dentist", 1_900_000_000_000L, 1_900_003_600_000L, false, "Main St", "Bring card")
        val intent = PhoneActions.intent(event).toIntent()
        assertEquals(Intent.ACTION_INSERT, intent.action)
        assertEquals("content://com.android.calendar/events", intent.dataString)
        assertEquals("vnd.android.cursor.dir/event", intent.type)
        assertNull(intent.`package`); assertNull(intent.categories)
        assertExtras(intent, "title" to "Dentist", "beginTime" to 1_900_000_000_000L, "endTime" to 1_900_003_600_000L,
            "allDay" to false, "eventLocation" to "Main St", "description" to "Bring card")
    }

    @Test fun placeOpensGeoFirstWithTheWebMapAsItsFallback() {
        val spec = PhoneActions.intent(PhoneAction.Place("1st & Pike", directions = false))
        val first = spec.toIntent()
        assertEquals(Intent.ACTION_VIEW, first.action)
        assertEquals("geo:0,0?q=1st%20%26%20Pike", first.dataString)
        assertNull(first.type); assertNull(first.`package`); assertNull(first.categories); assertNull(first.extras)
        val fallback = spec.toIntent(spec.fallbackUri)
        assertEquals(Intent.ACTION_VIEW, fallback.action)
        assertEquals("https://www.google.com/maps/search/?api=1&query=1st%20%26%20Pike", fallback.dataString)

        val directions = PhoneActions.intent(PhoneAction.Place("Pike Place", directions = true))
        assertNull(directions.fallbackUri)
        assertEquals("https://www.google.com/maps/dir/?api=1&destination=Pike%20Place", directions.toIntent().dataString)
    }

    @Test fun dialOnlyFillsTheDialer() {
        val intent = PhoneActions.intent(PhoneAction.Dial("+1 555-010-0001")).toIntent()
        assertEquals(Intent.ACTION_DIAL, intent.action)
        assertEquals("tel:%2B1%20555-010-0001", intent.dataString)
        assertEquals("+1 555-010-0001", intent.data!!.schemeSpecificPart)
        assertNull(intent.type); assertNull(intent.`package`); assertNull(intent.categories); assertNull(intent.extras)
    }

    @Test fun textDraftCarriesItsBody() {
        val intent = PhoneActions.intent(PhoneAction.TextDraft("555-010-0002", "On my way")).toIntent()
        assertEquals(Intent.ACTION_SENDTO, intent.action)
        assertEquals("smsto:555-010-0002", intent.dataString)
        assertNull(intent.type); assertNull(intent.`package`); assertNull(intent.categories)
        assertExtras(intent, "sms_body" to "On my way")
        assertNull(PhoneActions.intent(PhoneAction.TextDraft("555-010-0002", "")).toIntent().extras)
    }

    @Test fun emailDraftSendsRecipientsAsAStringArray() {
        val intent = PhoneActions.intent(PhoneAction.EmailDraft("sam@example.com", "Plans", "See you at 6")).toIntent()
        assertEquals(Intent.ACTION_SENDTO, intent.action)
        assertEquals("mailto:", intent.dataString)
        assertNull(intent.type); assertNull(intent.`package`); assertNull(intent.categories)
        assertArrayEquals(arrayOf("sam@example.com"), intent.getStringArrayExtra(Intent.EXTRA_EMAIL))
        assertExtras(intent, Intent.EXTRA_EMAIL to arrayOf("sam@example.com"), Intent.EXTRA_SUBJECT to "Plans", Intent.EXTRA_TEXT to "See you at 6")
    }

    @Test fun appLaunchTargetsThatPackagesLauncherScreenOnly() {
        val intent = PhoneIntentSpec(Intent.ACTION_MAIN, null, emptyMap(), pkg = "com.example.notes").toIntent()
        assertEquals(Intent.ACTION_MAIN, intent.action)
        assertEquals("com.example.notes", intent.`package`)
        assertEquals(setOf(Intent.CATEGORY_LAUNCHER), intent.categories)
        assertNull(intent.data); assertNull(intent.type); assertNull(intent.extras)
        // The launcher category comes only with ACTION_MAIN and a package.
        val viewInPackage = PhoneIntentSpec(Intent.ACTION_VIEW, "https://example.com", emptyMap(), pkg = "com.example.notes").toIntent()
        assertEquals("com.example.notes", viewInPackage.`package`)
        assertNull(viewInPackage.categories)
        val mainWithoutPackage = PhoneIntentSpec(Intent.ACTION_MAIN, null, emptyMap()).toIntent()
        assertNull(mainWithoutPackage.`package`)
        assertNull(mainWithoutPackage.categories)
    }

    @Test fun noAppForTheFirstAddressTriesTheFallbackAndOpens() {
        val spec = PhoneActions.intent(PhoneAction.Place("Pike Place", directions = false))
        val tried = mutableListOf<String?>()
        val problem = start(spec) { intent ->
            tried += intent.dataString
            if (intent.data?.scheme == "geo") throw ActivityNotFoundException()
        }
        assertNull(problem)
        assertEquals(listOf("geo:0,0?q=Pike%20Place", "https://www.google.com/maps/search/?api=1&query=Pike%20Place"), tried)
    }

    @Test fun refusedByAndroidSaysSoWithoutTryingTheFallback() {
        val spec = PhoneActions.intent(PhoneAction.Place("Pike Place", directions = false))
        val tried = mutableListOf<String?>()
        val problem = start(spec) { intent -> tried += intent.dataString; throw SecurityException("not exported") }
        assertEquals("Android didn't let Raticode open this app.", problem)
        assertEquals(listOf("geo:0,0?q=Pike%20Place"), tried)
    }

    @Test fun noAppForAnyAddressSaysSo() {
        val place = PhoneActions.intent(PhoneAction.Place("Pike Place", directions = false))
        var attempts = 0
        assertEquals("No app on this phone can open this.", start(place) { attempts++; throw ActivityNotFoundException() })
        assertEquals(2, attempts)

        // A spec without any address is still tried once, as itself.
        val timer = PhoneActions.intent(PhoneAction.Timer(60, ""))
        val tried = mutableListOf<Intent>()
        assertEquals("No app on this phone can open this.", start(timer) { tried += it; throw ActivityNotFoundException() })
        assertEquals(1, tried.size)
        assertEquals(AlarmClock.ACTION_SET_TIMER, tried.single().action)
        assertNull(tried.single().data)
    }

    @Test fun newTaskAddsTheNewTaskFlagToEveryAttempt() {
        val spec = PhoneActions.intent(PhoneAction.Place("Pike Place", directions = false))
        val flags = mutableListOf<Int>()
        assertEquals("No app on this phone can open this.",
            start(spec, newTask = true) { flags += it.flags; throw ActivityNotFoundException() })
        assertEquals(2, flags.size)
        assertTrue(flags.all { it and Intent.FLAG_ACTIVITY_NEW_TASK != 0 })

        var plain = -1
        assertNull(start(spec) { plain = it.flags })
        assertEquals(0, plain and Intent.FLAG_ACTIVITY_NEW_TASK)
    }

    private fun start(spec: PhoneIntentSpec, newTask: Boolean = false, starter: (Intent) -> Unit): String? {
        var problem: String? = "not run"
        scenario.scenario.onActivity { problem = startSpec(it, spec, newTask, starter) }
        return problem
    }

    /** [intent] carries exactly these extras, each with the same value and Java type. */
    private fun assertExtras(intent: Intent, vararg expected: Pair<String, Any>) {
        val extras = intent.extras ?: error("no extras on $intent")
        assertEquals(expected.map { it.first }.toSet(), extras.keySet())
        for ((key, want) in expected) {
            @Suppress("DEPRECATION") val got = extras.get(key)
            assertNotNull(key, got)
            assertEquals(key, want.javaClass, got!!.javaClass)
            if (want is Array<*>) assertArrayEquals(key, want, got as Array<*>) else assertEquals(key, want, got)
        }
    }
}
