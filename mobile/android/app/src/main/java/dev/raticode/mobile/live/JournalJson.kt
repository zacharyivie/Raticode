package dev.raticode.mobile.live

import org.json.JSONArray
import org.json.JSONObject
import org.json.JSONTokener

/**
 * Copies and writes the journal without going through JSON text and back.
 *
 * Every message, tap and desktop answer changes a copy of the journal and saves it. Copying used to write the whole
 * journal as text and parse it again, and saving wrote it once more, one character at a time. With a few megabytes of
 * cached threads that took most of the sync thread's time, and whatever the user did next waited behind it.
 */
internal object JournalJson {
    /**
     * A copy sharing nothing that can change with [source], equal to `JSONObject(source.toString())`: values that text
     * can't tell apart come out as reading it back gives them, so a `Long` that fits becomes an `Int`.
     */
    fun copy(source: JSONObject): JSONObject {
        val out = JSONObject()
        for (key in source.keys()) out.put(key, value(source.get(key)))
        return out
    }

    private fun value(value: Any?): Any = when (value) {
        null, JSONObject.NULL -> JSONObject.NULL
        is String, is Boolean, is Int -> value
        is JSONObject -> copy(value)
        is JSONArray -> JSONArray().also { out -> for (i in 0 until value.length()) out.put(value(value.opt(i))) }
        is Long -> if (value in Int.MIN_VALUE..Int.MAX_VALUE) value.toInt() else value
        is Number -> JSONTokener(JSONObject.numberToString(value)).nextValue()
        else -> value.toString()
    }

    /** The same text as Android's `source.toString()`. [expected] is its likely length. */
    fun text(source: JSONObject, expected: Int = 1024): String = Writer(expected).also { it.write(source) }.toString()

    /** `text(source).length`, without making the text. */
    fun length(source: JSONObject): Int = Writer(4096).also { it.write(source) }.size

    /** One growing buffer: on Android, appending part of a string to a StringBuilder goes a character at a time. */
    private class Writer(expected: Int) {
        private var buffer = CharArray(expected)
        var size = 0; private set
        override fun toString() = String(buffer, 0, size)

        private fun room(more: Int) { if (buffer.size - size < more) buffer = buffer.copyOf(maxOf(size + more, buffer.size + (buffer.size shr 1))) }
        private fun put(c: Char) { room(1); buffer[size++] = c }
        private fun put(text: String) { room(text.length); text.toCharArray(buffer, size); size += text.length }

        fun write(value: Any?) {
            when (value) {
                null, JSONObject.NULL -> put("null")
                is String -> quote(value)
                is Boolean -> put(value.toString())
                is Number -> put(JSONObject.numberToString(value))
                is JSONObject -> {
                    put('{')
                    var first = true
                    for (key in value.keys()) {
                        if (first) first = false else put(',')
                        quote(key); put(':'); write(value.get(key))
                    }
                    put('}')
                }
                is JSONArray -> {
                    put('[')
                    for (i in 0 until value.length()) { if (i > 0) put(','); write(value.opt(i)) }
                    put(']')
                }
                else -> quote(value.toString())
            }
        }

        /** Copies [text] in whole, then opens gaps from its end for the characters that need a backslash. */
        private fun quote(text: String) {
            put('"')
            val start = size
            put(text)
            var extra = 0
            for (i in start until size) extra += added(buffer[i])
            if (extra > 0) {
                room(extra)
                var from = size; var to = size + extra
                size = to
                while (to > from) {
                    val c = buffer[--from]
                    when (added(c)) {
                        0 -> buffer[--to] = c
                        1 -> { buffer[--to] = when (c) { '\t' -> 't'; '\b' -> 'b'; '\n' -> 'n'; '\r' -> 'r'; '\u000C' -> 'f'; else -> c }; buffer[--to] = '\\' }
                        else -> { to -= 6; "\\u00".toCharArray(buffer, to); buffer[to + 4] = HEX[c.code shr 4]; buffer[to + 5] = HEX[c.code and 15] }
                    }
                }
            }
            put('"')
        }

        /** How many more characters [c] takes when written; Android escapes `/` too. */
        private fun added(c: Char) = when {
            c > '\\' -> 0
            c >= ' ' -> if (c == '"' || c == '/' || c == '\\') 1 else 0
            c == '\n' || c == '\t' || c == '\r' || c == '\b' || c == '\u000C' -> 1
            else -> 5
        }
    }
    private const val HEX = "0123456789abcdef"
}
