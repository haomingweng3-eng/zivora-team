package com.mobileuse.v0

import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PackageManager
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.media.audiofx.AcousticEchoCanceler
import android.media.audiofx.NoiseSuppressor
import android.util.Log

/**
 * 麦克风（项目计划 11/7～11/9 语音）：16 kHz、16 位、单声道，每 0.1 秒交一段给 onAudio（在录音自己的线程上）。
 * 用「语音识别」那一路（VOICE_RECOGNITION：系统不做自动增益，听写最准）；手机有回声消除就挂上（念话的时候听「停」，
 * 别把自己念的话听进去）。没给麦克风权限、开不了回 false。
 * 安卓在后台不让用麦克风时不报错、只给全是 0 的声音：头 1 秒全是 0 就把 blocked 置上，Voice 照实告诉你。
 */
internal class Mic(private val ctx: Context, private val onAudio: (ShortArray) -> Unit) {
    @Volatile
    private var record: AudioRecord? = null
    private var thread: Thread? = null
    private var aec: AcousticEchoCanceler? = null
    private var ns: NoiseSuppressor? = null

    @Volatile
    var blocked = false
        private set

    val running: Boolean get() = record != null

    fun granted(): Boolean = ctx.checkSelfPermission(android.Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

    @SuppressLint("MissingPermission")   // granted() 先查过
    @Synchronized
    fun start(): Boolean {
        if (record != null) return true
        if (!granted()) return false
        val min = AudioRecord.getMinBufferSize(RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        val r = try {
            AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT,
                maxOf(min, FRAME * 2 * 4))
        } catch (e: RuntimeException) {
            Log.w(TAG, "AudioRecord: $e")
            return false
        }
        if (r.state != AudioRecord.STATE_INITIALIZED) {
            r.release()
            return false
        }
        if (AcousticEchoCanceler.isAvailable()) aec = runCatching { AcousticEchoCanceler.create(r.audioSessionId)?.also { it.enabled = true } }.getOrNull()
        if (NoiseSuppressor.isAvailable()) ns = runCatching { NoiseSuppressor.create(r.audioSessionId)?.also { it.enabled = true } }.getOrNull()
        try {
            r.startRecording()
        } catch (e: RuntimeException) {
            Log.w(TAG, "startRecording: $e")
            r.release()
            return false
        }
        blocked = false
        record = r
        thread = Thread({ loop(r) }, "mic").also { it.start() }
        return true
    }

    private fun loop(r: AudioRecord) {
        var zeros = 0
        var frames = 0
        while (record === r) {
            val buf = ShortArray(FRAME)
            var n = 0
            while (n < FRAME && record === r) {
                val k = r.read(buf, n, FRAME - n)
                if (k <= 0) break
                n += k
            }
            if (n < FRAME) break
            frames++
            if (frames <= 10) {
                if (buf.all { it.toInt() == 0 }) zeros++
                if (frames == 10 && zeros == 10) blocked = true
            }
            onAudio(buf)
        }
    }

    @Synchronized
    fun stop() {
        val r = record ?: return
        record = null
        runCatching { r.stop() }
        thread?.join(500)
        thread = null
        aec?.release()
        ns?.release()
        aec = null
        ns = null
        r.release()
    }

    companion object {
        const val RATE = 16000
        /** 一段 0.1 秒。 */
        const val FRAME = 1600
        private const val TAG = "V0Mic"

        fun toFloat(pcm: ShortArray): FloatArray = FloatArray(pcm.size) { pcm[it] / 32768f }

        fun toBytes(pcm: ShortArray): ByteArray = ByteArray(pcm.size * 2).also { b ->
            for (i in pcm.indices) {
                b[2 * i] = (pcm[i].toInt() and 0xff).toByte()
                b[2 * i + 1] = (pcm[i].toInt() shr 8).toByte()
            }
        }

        fun fromBytes(b: ByteArray): ShortArray = ShortArray(b.size / 2) { i ->
            ((b[2 * i].toInt() and 0xff) or (b[2 * i + 1].toInt() shl 8)).toShort()
        }
    }
}
