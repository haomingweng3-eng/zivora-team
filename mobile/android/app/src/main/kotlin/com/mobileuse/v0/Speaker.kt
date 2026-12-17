package com.mobileuse.v0

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioManager
import android.media.ToneGenerator
import android.os.SystemClock
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import android.util.Log
import java.util.concurrent.ConcurrentHashMap

/**
 * 念给你听（项目计划 11/7～11/9：用系统 TTS 念结果）。用 ColorOS 自带的那个引擎（com.oplus.ttsaccessibilityengine，读屏念字用的也是它；
 * 手机上另有腾讯视频带的一个，不用它），没有就用系统默认的。声音走「无障碍」那一路：没开读屏时跟着媒体音量，开了读屏跟着读屏的音量。
 * 每句一个回调：开口的时刻（elapsedRealtime 毫秒，取第一段声音合成出来的时刻）、念完或者被打断。另有两声提示音：开始听、听完了。
 */
internal class Speaker(ctx: Context) {
    private val cacheDir = ctx.cacheDir
    class Spoke(val startedAt: Long, val ms: Long, val interrupted: Boolean)

    private class Job(val onStart: () -> Unit, val onDone: (Spoke) -> Unit) {
        var startedAt = 0L
        var audioAt = 0L   // 第一段声音合成出来、交给播放的时刻（onStart 是开始合成，ColorOS 的引擎几毫秒就报，不是出声）
    }

    @Volatile
    var ready = false
        private set

    @Volatile
    var engine: String = ""
        private set
    private val jobs = ConcurrentHashMap<String, Job>()
    private var seq = 0
    private val tones = runCatching { ToneGenerator(AudioManager.STREAM_ACCESSIBILITY, 60) }.getOrNull()

    private val tts: TextToSpeech = TextToSpeech(ctx.applicationContext, { status -> onInit(status) }, ENGINE)

    private fun onInit(status: Int) {
        if (status != TextToSpeech.SUCCESS) {
            Log.w(TAG, "TTS init $status")
            return
        }
        engine = tts.defaultEngine.orEmpty().let { if (tts.engines.any { e -> e.name == ENGINE }) ENGINE else it }
        tts.setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ASSISTANCE_ACCESSIBILITY)
            .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
        tts.setLanguage(java.util.Locale.SIMPLIFIED_CHINESE)
        tts.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
            override fun onStart(id: String) {
                jobs[id]?.let {
                    it.startedAt = SystemClock.elapsedRealtime()
                    it.onStart()
                }
            }

            override fun onAudioAvailable(id: String, audio: ByteArray) {
                jobs[id]?.let { if (it.audioAt == 0L) it.audioAt = SystemClock.elapsedRealtime() }
            }

            override fun onDone(id: String) = finish(id, false)

            override fun onStop(id: String, interrupted: Boolean) = finish(id, true)

            @Deprecated("系统还会调旧的这个")
            override fun onError(id: String) = finish(id, true)

            override fun onError(id: String, errorCode: Int) = finish(id, true)
        })
        ready = true
    }

    private fun finish(id: String, interrupted: Boolean) {
        val j = jobs.remove(id) ?: return
        val now = SystemClock.elapsedRealtime()
        val start = if (j.audioAt > 0) j.audioAt else if (j.startedAt > 0) j.startedAt else now
        j.onDone(Spoke(start, now - start, interrupted))
    }

    /** 念一句（把正在念的停掉）。还没准备好或者念不了，马上回调 onDone（ms 为 0、算被打断）。 */
    fun speak(text: String, onStart: () -> Unit = {}, onDone: (Spoke) -> Unit) {
        val id = synchronized(this) { "u${++seq}" }
        val job = Job(onStart, onDone)
        jobs[id] = job
        if (!ready || tts.speak(text, TextToSpeech.QUEUE_FLUSH, null, id) != TextToSpeech.SUCCESS) finish(id, true)
    }

    /**
     * 叫醒时先让引擎热起来：ColorOS 的引擎闲一阵以后，头一句要多等半秒多才出声（10/27 量的：热着时说完到出声
     * 92～119 毫秒，冷着 673 毫秒）。合成一个字到缓存目录的文件里，不出声；你说话那几秒它就热好了。
     */
    fun warmUp() {
        if (!ready || jobs.isNotEmpty()) return
        runCatching { tts.synthesizeToFile("嗯", android.os.Bundle(), java.io.File(cacheDir, "tts_warm.wav"), WARM) }
    }

    fun stop() {
        runCatching { tts.stop() }
        for (id in jobs.keys.toList()) finish(id, true)   // 有的引擎 stop 以后不回 onStop
    }

    val speaking: Boolean get() = jobs.isNotEmpty()

    /** 开始听的提示音（短的高音）。 */
    fun beepListen() {
        tones?.startTone(ToneGenerator.TONE_PROP_BEEP, 120)
    }

    /** 听完了的提示音（两声短的）。 */
    fun beepHeard() {
        tones?.startTone(ToneGenerator.TONE_PROP_ACK, 120)
    }

    fun shutdown() {
        stop()
        runCatching { tts.shutdown() }
        tones?.release()
    }

    companion object {
        const val ENGINE = "com.oplus.ttsaccessibilityengine"
        private const val WARM = "warm"
        private const val TAG = "V0Speaker"
    }
}
