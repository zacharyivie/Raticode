package dev.raticode.mobile.live

import android.Manifest
import android.annotation.SuppressLint
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.AudioRecordingConfiguration
import android.media.MediaRecorder
import android.os.IBinder
import android.os.PowerManager
import androidx.annotation.RequiresApi
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import dev.raticode.mobile.R

/**
 * This phone's microphone for RT Computer Use: 16 kHz mono 16-bit PCM in 100 ms pieces, handed to [onChunk] on its own
 * thread. Nothing is written to disk. [stop] ends it; a microphone that fails ends it with [onFailed]. [headset] records
 * from the Bluetooth headset [ComputerAudio] opened. [onSilenced] says when Android gives a phone call or another app the
 * microphone, which leaves this one with silence, and when it's back.
 */
@RequiresApi(29)
internal class ComputerMicRecorder(private val headset: Boolean, private val onChunk: (ByteArray) -> Unit, private val onSilenced: (Boolean) -> Unit,
                                   private val onFailed: () -> Unit) {
    @Volatile private var running = false
    private var thread: Thread? = null

    @SuppressLint("MissingPermission") // The caller checks RECORD_AUDIO first (ComputerMic.permitted).
    fun start() {
        if (running) return
        running = true
        thread = Thread({
            val minimum = AudioRecord.getMinBufferSize(ComputerLive.SAMPLE_RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
            val record = try {
                AudioRecord(if (headset) MediaRecorder.AudioSource.VOICE_COMMUNICATION else MediaRecorder.AudioSource.VOICE_RECOGNITION, ComputerLive.SAMPLE_RATE, AudioFormat.CHANNEL_IN_MONO,
                    AudioFormat.ENCODING_PCM_16BIT, maxOf(minimum, ComputerLive.CHUNK_BYTES * 4))
            } catch (_: Exception) { null }
            if (record == null || record.state != AudioRecord.STATE_INITIALIZED) {
                record?.release(); running = false; onFailed(); return@Thread
            }
            val silenced = @RequiresApi(29) object : AudioManager.AudioRecordingCallback() {
                private var last = false
                override fun onRecordingConfigChanged(configs: List<AudioRecordingConfiguration>) {
                    val now = configs.any { it.clientAudioSessionId == record.audioSessionId && it.isClientSilenced }
                    if (now != last && running) { last = now; onSilenced(now) }
                }
            }
            try {
                record.registerAudioRecordingCallback({ it.run() }, silenced)
                record.startRecording()
                val buffer = ByteArray(ComputerLive.CHUNK_BYTES)
                while (running) {
                    var filled = 0
                    while (running && filled < buffer.size) {
                        val count = record.read(buffer, filled, buffer.size - filled)
                        if (count < 0) { running = false; onFailed(); break }
                        filled += count
                    }
                    if (filled == buffer.size) onChunk(buffer.copyOf())
                }
            } catch (_: Exception) {
                if (running) { running = false; onFailed() }
            } finally {
                runCatching { record.unregisterAudioRecordingCallback(silenced) }
                runCatching { record.stop() }
                record.release()
            }
        }, "computer-mic").apply { isDaemon = true; start() }
    }

    fun stop() { running = false; thread = null }
}

/**
 * Keeps the microphone allowed while RT Computer Use listens through this phone, with the screen off too, with a
 * notification and its Stop. Android lets a microphone service start only while the app is on screen: after a restart, or
 * after Android closed Raticode, listening needs Raticode opened once, and a notification says so. The recording itself
 * lives in [LiveClient].
 */
@RequiresApi(29)
class ComputerMicService : Service() {
    private var awake: PowerManager.WakeLock? = null

    @SuppressLint("WakelockTimeout") // Held exactly as long as the user keeps the microphone on, which has no set end.
    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == STOP) {
            LiveRuntime.client(application).stopComputerListening()
            stopSelf()
            return START_NOT_STICKY
        }
        // Android started this again after closing Raticode: it can't have the microphone from the background.
        if (intent == null) { noteStopped(this); stopSelf(); return START_NOT_STICKY }
        val word = intent.getStringExtra(WORD).orEmpty()
        try {
            ServiceCompat.startForeground(this, NOTIFICATION, notification(this, word),
                if (android.os.Build.VERSION.SDK_INT >= 30) ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE else 0)
        } catch (_: Exception) {
            // Raticode left the screen in the moment between the tap and this.
            LiveRuntime.client(application).computerMicRefused()
            if (word.isNotEmpty()) noteStopped(this)
            stopSelf()
            return START_NOT_STICKY
        }
        getSystemService(NotificationManager::class.java).cancel(STOPPED_NOTIFICATION)
        if (awake == null) awake = getSystemService(PowerManager::class.java).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "raticode:computer-mic").apply { acquire() }
        return if (word.isEmpty()) START_NOT_STICKY else START_STICKY
    }
    override fun onDestroy() {
        awake?.release(); awake = null
        stopForeground(STOP_FOREGROUND_REMOVE)
        super.onDestroy()
    }
    override fun onBind(intent: Intent?): IBinder? = null

    companion object {
        private const val CHANNEL = "raticode-computer-mic"
        private const val NOTIFICATION = 2010
        private const val STOPPED_NOTIFICATION = 2011
        private const val STOP = "stop"
        private const val WORD = "word"
        fun permitted(context: Context) = ContextCompat.checkSelfPermission(context, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
        /** [word]: the wake word this phone listens for, or empty for live voice alone. Called again to change the notification. */
        fun start(context: Context, word: String) = runCatching {
            ContextCompat.startForegroundService(context, Intent(context, ComputerMicService::class.java).putExtra(WORD, word))
        }.isSuccess
        /** The computer's wake word changed while this listens. Only the words change, so it works with the screen off. */
        @SuppressLint("MissingPermission") // Without the notification permission Android drops it.
        fun relabel(context: Context, word: String) = context.getSystemService(NotificationManager::class.java).notify(NOTIFICATION, notification(context, word))
        fun stop(context: Context) { context.stopService(Intent(context, ComputerMicService::class.java)) }

        private fun notification(context: Context, word: String): Notification {
            channel(context)
            val stop = PendingIntent.getService(context, 1, Intent(context, ComputerMicService::class.java).setAction(STOP), PendingIntent.FLAG_IMMUTABLE)
            val text = if (word.isEmpty()) "Your words go to your computer's speech model. Tap Stop to turn the microphone off."
                else "Nothing you say leaves this phone before that word. Tap Stop to turn the microphone off."
            return NotificationCompat.Builder(context, CHANNEL).setSmallIcon(R.drawable.ic_mic)
                .setContentTitle(if (word.isEmpty()) "Raticode is listening for RT Computer Use" else "Listening for “$word”")
                .setContentText(text).setStyle(NotificationCompat.BigTextStyle().bigText(text))
                .setOngoing(true).setContentIntent(open(context)).addAction(0, "Stop", stop).build()
        }
        private fun channel(context: Context) = context.getSystemService(NotificationManager::class.java)
            .createNotificationChannel(NotificationChannel(CHANNEL, "RT Computer Use microphone", NotificationManager.IMPORTANCE_LOW))
        private fun open(context: Context) = PendingIntent.getActivity(context, 0, dev.raticode.mobile.childlock.NotificationOpenActivity.intent(context),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)

        /** Listening for the wake word ended without the user stopping it. */
        @SuppressLint("MissingPermission") // Without the notification permission Android drops it.
        fun noteStopped(context: Context) {
            channel(context)
            context.getSystemService(NotificationManager::class.java).notify(STOPPED_NOTIFICATION, NotificationCompat.Builder(context, CHANNEL)
                .setSmallIcon(R.drawable.ic_mic).setContentTitle("Raticode stopped listening for the wake word")
                .setContentText("Open Raticode to listen again.").setAutoCancel(true).setContentIntent(open(context)).build())
        }
    }
}
