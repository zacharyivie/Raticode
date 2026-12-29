package dev.raticode.mobile

import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.ComputerLive
import dev.raticode.mobile.live.LiveClient

/** Recorded speech (androidTest/assets/wake) in the microphone's 100 ms pieces. */
internal object WakeSounds {
    /** A recording's samples, after its 44-byte WAV header. */
    fun clip(name: String): List<ByteArray> {
        val pcm = InstrumentationRegistry.getInstrumentation().context.assets.open("wake/$name.wav").use { it.readBytes() }.drop(44).toByteArray()
        return (0..(pcm.size - 1) / ComputerLive.CHUNK_BYTES).map {
            pcm.copyOfRange(it * ComputerLive.CHUNK_BYTES, minOf(pcm.size, (it + 1) * ComputerLive.CHUNK_BYTES)).copyOf(ComputerLive.CHUNK_BYTES)
        }
    }
    fun quiet(count: Int) = List(count) { ByteArray(ComputerLive.CHUNK_BYTES) }

    /**
     * Gives [client] [sound] in place of the emulator's own microphone, whose silence would land between the pieces: one
     * every [pace] milliseconds, 100 being as spoken.
     */
    fun speak(client: LiveClient, sound: List<ByteArray>, pace: Long = 0) {
        val recorder = LiveClient::class.java.getDeclaredField("micRecorder").apply { isAccessible = true }
        recorder.get(client)?.let { it.javaClass.getMethod("stop").invoke(it) }
        recorder.set(client, null)
        val chunk = LiveClient::class.java.getDeclaredMethod("micChunk", ByteArray::class.java).apply { isAccessible = true }
        sound.forEach { chunk.invoke(client, it); if (pace > 0) Thread.sleep(pace) }
    }
}
