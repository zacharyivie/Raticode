package dev.raticode.mobile.live

import android.Manifest
import android.annotation.SuppressLint
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.os.IBinder
import androidx.annotation.RequiresApi
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import dev.raticode.mobile.R

/**
 * This phone's microphone for RT Computer Use: 16 kHz mono 16-bit PCM in 100 ms pieces, handed to [onChunk] on its own
 * thread. Nothing is written to disk. [stop] ends it; a microphone that fails ends it with [onFailed].
 */
internal class ComputerMicRecorder(private val onChunk: (ByteArray) -> Unit, private val onFailed: () -> Unit) {
    @Volatile private var running = false
    private var thread: Thread? = null

    @SuppressLint("MissingPermission") // The caller checks RECORD_AUDIO first (ComputerMic.permitted).
    fun start() {
        if (running) return
        running = true
        thread = Thread({
            val minimum = AudioRecord.getMinBufferSize(ComputerLive.SAMPLE_RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
            val record = try {
                AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, ComputerLive.SAMPLE_RATE, AudioFormat.CHANNEL_IN_MONO,
                    AudioFormat.ENCODING_PCM_16BIT, maxOf(minimum, ComputerLive.CHUNK_BYTES * 4))
            } catch (_: Exception) { null }
            if (record == null || record.state != AudioRecord.STATE_INITIALIZED) {
                record?.release(); running = false; onFailed(); return@Thread
            }
            try {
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
                runCatching { record.stop() }
                record.release()
            }
        }, "computer-mic").apply { isDaemon = true; start() }
    }

    fun stop() { running = false; thread = null }
}

/**
 * Keeps the microphone allowed while RT Computer Use listens through this phone, with a notification and its Stop. It
 * starts only from a tap in the app on screen (Android doesn't let a microphone service start from the background), and
 * the recording itself lives in [LiveClient].
 */
@RequiresApi(29)
class ComputerMicService : Service() {
    override fun onCreate() {
        super.onCreate()
        val notifications = getSystemService(NotificationManager::class.java)
        notifications.createNotificationChannel(NotificationChannel(CHANNEL, "RT Computer Use microphone", NotificationManager.IMPORTANCE_LOW))
        val open = PendingIntent.getActivity(this, 0, dev.raticode.mobile.childlock.NotificationOpenActivity.intent(this), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val stop = PendingIntent.getService(this, 1, Intent(this, ComputerMicService::class.java).setAction(STOP), PendingIntent.FLAG_IMMUTABLE)
        val notification = NotificationCompat.Builder(this, CHANNEL).setSmallIcon(R.drawable.ic_mic)
            .setContentTitle("Raticode is listening for RT Computer Use")
            .setContentText("Your words go to your computer's speech model. Tap Stop to turn the microphone off.")
            .setOngoing(true).setContentIntent(open).addAction(0, "Stop", stop).build()
        ServiceCompat.startForeground(this, NOTIFICATION, notification,
            if (android.os.Build.VERSION.SDK_INT >= 30) ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE else 0)
    }
    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == STOP) {
            LiveRuntime.client(application).stopComputerMic(tellComputer = true)
            stopSelf()
        }
        return START_NOT_STICKY
    }
    override fun onDestroy() {
        stopForeground(STOP_FOREGROUND_REMOVE)
        super.onDestroy()
    }
    override fun onBind(intent: Intent?): IBinder? = null

    companion object {
        private const val CHANNEL = "raticode-computer-mic"
        private const val NOTIFICATION = 2010
        private const val STOP = "stop"
        fun permitted(context: Context) = ContextCompat.checkSelfPermission(context, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
        fun start(context: Context) = runCatching { ContextCompat.startForegroundService(context, Intent(context, ComputerMicService::class.java)) }.isSuccess
        fun stop(context: Context) { context.stopService(Intent(context, ComputerMicService::class.java)) }
    }
}
