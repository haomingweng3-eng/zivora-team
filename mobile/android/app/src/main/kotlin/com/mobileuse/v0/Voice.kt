package com.mobileuse.v0

import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.os.Handler
import android.os.HandlerThread
import android.os.SystemClock
import android.util.Base64
import android.util.Log
import com.k2fsa.sherpa.onnx.SpeechSegment
import com.k2fsa.sherpa.onnx.Vad
import com.mobileuse.core.log.Stt
import com.mobileuse.core.voice.CloudStt
import org.json.JSONObject
import java.util.concurrent.Executors

/**
 * 语音（项目计划 11/7～11/9）：叫醒 → 听 → 听写 → 交给会话层（L0Host.sayVoice）→ 念结果；说「停」能打断。
 *
 * - **叫醒**：悬浮按钮（FloatButton），或者系统的无障碍按钮、无障碍快捷方式（V0Service 收 onClicked）。两种都调 wake：
 *   没在听就开始听，正在听就算说完，正在念就打断、接着听。
 * - **听**：一叫醒就响一声、开麦克风；silero VAD 认出你说完（停够 silence_ms，默认 0.7 秒）就停，响两声。6 秒没开口算没说，
 *   最长听 20 秒。听的时候让在放的歌、视频把声音压低（不暂停：暂停了「暂停」「下一首」这些就不知道在放什么了）。
 * - **听写**：两条路，设置里选（engine）：云上的实时版（CloudStt，一叫醒就连上、边说边发，用它自带的听写稿）、
 *   手机上的 SenseVoice（OfflineStt，说完再认）。默认云上：10/27 拿 108 句比，云上的稿子给 L0 认和你核对过的字一样，
 *   手机上的少认对 3 句（experiments/voice/stt_phone.py）；云上出错、断网、没出字时，手机上的模型读进来了就退回它再认一次。
 * - **念**：系统 TTS（Speaker）。交给 L2 的事先回一句「好的，我看看」，做完再念结果；交还、没做成时念清楚停在哪、为什么（core 的 Spoken）。
 * - **说「停」打断**（barge_in，默认开）：在做事、在念的时候麦克风开着，VAD 切出的短句（3 秒以内）交给手机上的听写认，
 *   会话层认得是「停」（「停」「别说了」「别做了」……）才算：在念就不念了，在做事就停下。只用手机上的听写（不往云上发）；
 *   手机上的模型没推，就只能点按钮打断。
 * 状态只在 voice 这个线程上改：idle / listening / recognizing / working / speaking。
 */
internal class Voice(private val service: V0Service) : L0Host.VoiceOut {
    private val thread = HandlerThread("voice").also { it.start() }
    private val h = Handler(thread.looper)
    private val work = Executors.newSingleThreadExecutor { Thread(it, "voice-stt").apply { isDaemon = true } }
    private val turns = Executors.newSingleThreadExecutor { Thread(it, "voice-turn").apply { isDaemon = true } }
    private val sl get() = ServiceLog.get(service)

    val speaker = Speaker(service)
    val button = FloatButton(service, onTap = { wake("button") }, savePos = { x, y ->
        sl.settings.edit().putInt("voice_btn_x", x).putInt("voice_btn_y", y).apply()
    })
    private val mic = Mic(service) { pcm -> h.post { onAudio(pcm) } }
    private val audio = service.getSystemService(AudioManager::class.java)!!

    @Volatile
    private var offline: OfflineStt? = null
    @Volatile
    private var offlineError: String? = null
    @Volatile
    private var offlineLoading = false
    private var vadListen: Vad? = null
    private var vadStop: Vad? = null
    private var vadSilence = 0

    @Volatile
    var state = "idle"
        private set
    private var wakeAt = 0L                 // 叫醒的时刻（elapsedRealtime）
    private var speechSeen = false
    private val frames = ArrayList<ShortArray>()
    private var cloudSes: CloudStt.Session? = null
    private var engineNow = ""
    private var monitoring = false
    private var focus: AudioFocusRequest? = null
    private var lastWake = ""

    // ---------------------------------------------------------------- 设置（设置页改；电脑上 voice 命令的 set 也能改）

    fun engine(): String = sl.settings.getString("voice_engine", null) ?: "cloud"
    fun buttonOn(): Boolean = sl.settings.getBoolean("voice_button", !service.packageName.endsWith(".zivora"))
    fun bargeIn(): Boolean = sl.settings.getBoolean("voice_barge_in", true)
    fun silenceMs(): Int = sl.settings.getInt("voice_silence_ms", 700)

    // ---------------------------------------------------------------- 起停

    /** 服务起来时：手机上的听写模型在后台读进来（要用时），按钮按设置显示。 */
    fun start() {
        h.post { makeVads() }
        if (engine() == "offline" || bargeIn()) loadOfflineAsync()
        if (buttonOn()) showButton()
    }

    fun shutdown() {
        h.post {
            cancelListening()
            stopMonitor()
            mic.stop()
            abandonFocus()
        }
        speaker.shutdown()
        button.hide()
        offline?.release()
        offline = null
        thread.quitSafely()
    }

    fun showButton() = button.show(sl.settings.getInt("voice_btn_x", -1), sl.settings.getInt("voice_btn_y", -1))

    private fun makeVads() {
        val s = silenceMs()
        if (vadListen != null && vadSilence == s) return
        vadListen?.release()
        vadStop?.release()
        vadListen = runCatching { OfflineStt.vad(service.filesDir, s) }.getOrNull()
        vadStop = runCatching { OfflineStt.vad(service.filesDir, 400) }.getOrNull()
        vadSilence = s
    }

    fun loadOfflineAsync() {
        if (offline != null || offlineLoading) return
        val dir = OfflineStt.current(service.filesDir)
        if (dir == null) {
            offlineError = "没推手机上的听写模型（experiments/v0/push_asr.py）"
            return
        }
        offlineLoading = true
        Thread({
            try {
                offline = OfflineStt.load(dir)
                offlineError = null
            } catch (e: Throwable) {
                offlineError = e.toString().take(300)
            } finally {
                offlineLoading = false
            }
        }, "asr-load").apply { isDaemon = true }.start()
    }

    // ---------------------------------------------------------------- 叫醒、听

    /** 叫醒（按钮、无障碍按钮、电脑上的 voice wake）。 */
    fun wake(from: String) {
        h.post {
            lastWake = from
            when (state) {
                "listening" -> endListening(null)
                "recognizing" -> {}
                "speaking" -> {
                    speaker.stop()
                    startListening()
                }
                else -> startListening()
            }
        }
    }

    private val noSpeech = Runnable { if (state == "listening" && !speechSeen) giveUp("没听到。") }
    private val maxListen = Runnable { if (state == "listening") endListening(null) }
    private val checkBlocked = Runnable {
        if (state == "listening" && mic.blocked) giveUp("麦克风被系统挡住了，听不到声音。")
    }

    private fun startListening() {
        if (!mic.granted()) {
            sayNow("还没给我用麦克风，请在 mobile use 的设置页里允许。")
            return
        }
        makeVads()
        service.micForeground(true)
        requestFocus()
        speaker.beepListen()
        speaker.warmUp()
        frames.clear()
        speechSeen = false
        vadListen?.reset()
        engineNow = engine().let { if (it == "offline" && offline == null) "cloud" else it }
        cloudSes?.cancel()
        cloudSes = if (engineNow == "cloud") service.l0.voiceLlm()?.let { CloudStt(it).start() } else null
        if (!mic.running && !mic.start()) {
            giveUp("麦克风打不开。")
            return
        }
        wakeAt = SystemClock.elapsedRealtime()
        state = "listening"
        button.setState("listening")
        if (vadListen != null) h.postDelayed(noSpeech, NO_SPEECH_MS)   // 没有 VAD 认不出开没开口：只能点按钮说完
        h.postDelayed(maxListen, MAX_LISTEN_MS)
        h.postDelayed(checkBlocked, 1100)
    }

    private fun onAudio(pcm: ShortArray) {
        when (state) {
            "listening" -> {
                frames.add(pcm)
                cloudSes?.feed(Mic.toBytes(pcm))
                val v = vadListen ?: return
                v.acceptWaveform(Mic.toFloat(pcm))
                if (!speechSeen && v.isSpeechDetected()) {
                    speechSeen = true
                    h.removeCallbacks(noSpeech)
                }
                if (!v.empty()) {
                    val seg = v.front()
                    v.pop()
                    endListening(seg)
                }
            }
            "working", "speaking" -> if (monitoring) {
                val v = vadStop ?: return
                v.acceptWaveform(Mic.toFloat(pcm))
                while (!v.empty()) {
                    val seg = v.front()
                    v.pop()
                    checkStop(seg)
                }
            }
        }
    }

    /** 说完了：seg 是 VAD 切出来的那一段；null 是你点了按钮（或者听满了 20 秒）。 */
    private fun endListening(seg: SpeechSegment?) {
        val now = SystemClock.elapsedRealtime()
        h.removeCallbacks(noSpeech)
        h.removeCallbacks(maxListen)
        h.removeCallbacks(checkBlocked)
        if (seg == null && vadListen != null && !speechSeen) {   // VAD 开着且还没开口就点了：不听了；没装 VAD 时点第二次按钮表示说完了
            giveUp(null)
            return
        }
        speaker.beepHeard()
        val endAt = if (seg != null) now - vadSilence else now   // 说完的那一刻
        val all = concat(frames)
        // VAD 每次开始听都 reset 过，seg.start 就是从叫醒算的第几个点；对不上（不该有）就用它切出来的那段
        val samples = if (seg != null) {
            if (seg.start + seg.samples.size <= all.size) {
                all.copyOfRange(maxOf(0, seg.start - PAD), minOf(all.size, seg.start + seg.samples.size + PAD))
            } else seg.samples
        } else all
        frames.clear()
        val cs = cloudSes
        cloudSes = null
        val eng = engineNow
        val listenMs = endAt - wakeAt
        state = "recognizing"
        button.setState("thinking")
        if (!monitorWanted()) mic.stop()
        work.execute {
            var text = ""
            var err: String? = null
            var name = eng
            try {
                if (eng == "cloud") {
                    name = CloudStt.MODEL
                    if (cs == null) err = "手机上还没有模型清单或者没设 key" else {
                        val r = cs.finish(CLOUD_WAIT_MS)
                        text = r.text
                        err = r.error
                    }
                    val o = offline
                    if (text.isBlank() && o != null) {   // 云上没出字（断网、出错）：退回手机上的再认一次
                        Log.w(TAG, "cloud stt: $err，退回手机上的")
                        name = o.name
                        text = o.decode(samples)
                        err = null
                    }
                } else {
                    val o = offline!!
                    name = o.name
                    text = o.decode(samples)
                }
            } catch (e: Exception) {
                err = e.toString().take(200)
            }
            val sttMs = SystemClock.elapsedRealtime() - now   // 从认出说完算起（含排队）
            h.post { onHeard(text, name, sttMs, endAt, listenMs, err) }
        }
    }

    private fun onHeard(text: String, engine: String, sttMs: Long, endAt: Long, listenMs: Long, err: String?) {
        if (state != "recognizing") return
        if (text.isBlank()) {
            if (err != null) Log.w(TAG, "stt: $err")
            sayNow(if (err != null) "听写出错了，请再说一遍。" else "没听清，请再说一遍。")
            return
        }
        state = "working"
        button.setState("thinking")
        startMonitor()
        val startEpoch = System.currentTimeMillis() - (SystemClock.elapsedRealtime() - endAt)
        turns.execute { service.l0.sayVoice(text, Stt(engine, text, sttMs), startEpoch, listenMs, this) }
    }

    /** 不听了（没开口、麦克风打不开）：说一句（null 不说），回到等着。 */
    private fun giveUp(say: String?) {
        cancelListening()
        if (say != null) sayNow(say) else toIdle()
    }

    private fun cancelListening() {
        h.removeCallbacks(noSpeech)
        h.removeCallbacks(maxListen)
        h.removeCallbacks(checkBlocked)
        cloudSes?.cancel()
        cloudSes = null
        frames.clear()
        if (state == "listening") state = "idle"
    }

    private fun toIdle() {
        state = if (service.l0.busy()) "working" else "idle"
        if (state == "idle") {
            stopMonitor()
            mic.stop()
            abandonFocus()
            service.micForeground(false)
            button.setState("idle")
        } else {
            startMonitor()
            button.setState("thinking")
        }
    }

    // ---------------------------------------------------------------- 念（L0Host 调）

    /** 不经会话层、直接念一句（没听清、没给权限这类）。 */
    private fun sayNow(text: String) = say(text, true) {}

    override fun say(text: String, final: Boolean, onDone: (Speaker.Spoke?) -> Unit) {
        h.post {
            if (state == "listening" || state == "recognizing") {   // 你又开口了：这句不念
                onDone(null)
                return@post
            }
            state = "speaking"
            button.setState("speaking")
            requestFocus()
            startMonitor()
            speaker.speak(text) { spoke ->
                h.post {
                    onDone(spoke)
                    if (state == "speaking" && !speaker.speaking) toIdle()
                }
            }
        }
    }

    // ---------------------------------------------------------------- 说「停」打断

    private fun monitorWanted(): Boolean = bargeIn() && offline != null && vadStop != null && mic.granted()

    private fun startMonitor() {
        if (!monitorWanted()) return
        if (!monitoring) vadStop?.reset()
        monitoring = true
        if (!mic.running) {
            service.micForeground(true)
            mic.start()
        }
    }

    private fun stopMonitor() {
        monitoring = false
    }

    private fun checkStop(seg: SpeechSegment) {
        if (seg.samples.size > STOP_MAX_SAMPLES) return   // 「停」都很短；长的多半是自己念的话被听进去了
        val o = offline ?: return
        val heardAt = SystemClock.elapsedRealtime()
        work.execute {
            val t0 = SystemClock.elapsedRealtime()
            val text = runCatching { o.decode(seg.samples) }.getOrDefault("")
            val ms = SystemClock.elapsedRealtime() - t0
            if (text.isNotBlank() && service.l0.isStop(text)) h.post { onStopHeard(text, o.name, ms, heardAt) }
        }
    }

    private fun onStopHeard(text: String, engine: String, sttMs: Long, heardAt: Long) {
        if (state == "listening" || state == "recognizing") return
        val busy = service.l0.busy()
        if (state == "speaking") speaker.stop()
        if (!busy) return
        state = "working"
        button.setState("thinking")
        val startEpoch = System.currentTimeMillis() - (SystemClock.elapsedRealtime() - heardAt)
        turns.execute { service.l0.sayVoice(text, Stt(engine, text, sttMs), startEpoch, null, this) }
    }

    // ---------------------------------------------------------------- 声音焦点：听、念的时候让别的声音压低

    private fun requestFocus() {
        if (focus != null) return
        val f = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK)
            .setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ASSISTANT)
                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
            .build()
        if (audio.requestAudioFocus(f) == AudioManager.AUDIOFOCUS_REQUEST_GRANTED) focus = f
    }

    private fun abandonFocus() {
        focus?.let { audio.abandonAudioFocusRequest(it) }
        focus = null
    }

    // ---------------------------------------------------------------- voice 命令（电脑上的 experiments/voice/stt_phone.py 等用）

    /**
     * op：status；set（engine: cloud / offline、button、barge_in、silence_ms）；wake；speak（text：念一句，回开口和念完用了多久）；
     * stt（engine、pcm：16 kHz 16 位单声道的 base64；pace 为 true 时照说话的速度每 0.1 秒发一段：量云上「说完到字出来」；
     * 回 text、stt_ms，云上的另回 transcript、transcript_ms，trace 为 true 时回收到的每件事）；
     * load（读手机上的听写模型）；heard（text：当作刚听写出这一句，往下照常认、做、念、记日志，不用麦克风；
     * 记进日志的听写引擎写 test，叫醒到说完记 0）。
     */
    fun command(req: JSONObject): JSONObject = when (req.optString("op", "status")) {
        "set" -> {
            if (req.has("engine")) sl.setVoice("voice_engine", req.getString("engine"))
            if (req.has("button")) sl.setVoice("voice_button", req.getBoolean("button"))
            if (req.has("barge_in")) sl.setVoice("voice_barge_in", req.getBoolean("barge_in"))
            if (req.has("silence_ms")) sl.setVoice("voice_silence_ms", req.getInt("silence_ms"))
            applySettings()
            status()
        }
        "wake" -> {
            wake("command")
            JSONObject().put("ok", true)
        }
        "speak" -> speakTest(req.getString("text"))
        "heard" -> {
            val text = req.getString("text")
            h.post {
                if (state == "idle" || state == "working" || state == "speaking") {
                    if (state == "speaking") speaker.stop()
                    state = "recognizing"
                    onHeard(text, "test", 0, SystemClock.elapsedRealtime(), 0, null)
                }
            }
            JSONObject().put("ok", true)
        }
        "stt" -> sttTest(req)
        "load" -> {
            loadOfflineAsync()
            val until = SystemClock.elapsedRealtime() + 60_000
            while (offlineLoading && SystemClock.elapsedRealtime() < until) Thread.sleep(100)
            status()
        }
        else -> status()
    }

    /** 设置改了：按钮显示 / 藏起来，要用手机上的听写就读模型，断句换新的停顿长度。 */
    fun applySettings() {
        if (buttonOn()) showButton() else button.hide()
        if (engine() == "offline" || bargeIn()) loadOfflineAsync()
        h.post { makeVads() }
    }

    fun status(): JSONObject {
        val mem = android.os.Debug.MemoryInfo().also { android.os.Debug.getMemoryInfo(it) }
        return JSONObject().put("ok", true).put("state", state).put("engine", engine()).put("button", buttonOn())
            .put("button_shown", button.shown).put("barge_in", bargeIn()).put("silence_ms", silenceMs())
            .put("mic", mic.granted()).put("mic_blocked", mic.blocked).put("last_wake", lastWake)
            .put("offline", JSONObject().put("loaded", offline != null).put("name", offline?.name ?: JSONObject.NULL)
                .put("load_ms", offline?.loadMs ?: JSONObject.NULL).put("loading", offlineLoading).put("error", offlineError ?: JSONObject.NULL))
            .put("vad", vadListen != null)
            .put("tts", JSONObject().put("ready", speaker.ready).put("engine", speaker.engine))
            .put("pss_kb", mem.totalPss)
    }

    private fun speakTest(text: String): JSONObject {
        val t0 = SystemClock.elapsedRealtime()
        val done = java.util.concurrent.CountDownLatch(1)
        var spoke: Speaker.Spoke? = null
        speaker.speak(text) { s ->
            spoke = s
            done.countDown()
        }
        done.await(60, java.util.concurrent.TimeUnit.SECONDS)
        val s = spoke ?: return JSONObject().put("ok", false).put("error", "60 秒没念完")
        return JSONObject().put("ok", !s.interrupted || s.ms > 0).put("first_ms", s.startedAt - t0).put("speak_ms", s.ms)
            .put("interrupted", s.interrupted).put("engine", speaker.engine)
    }

    private fun sttTest(req: JSONObject): JSONObject {
        val pcm = Mic.fromBytes(Base64.decode(req.getString("pcm"), Base64.DEFAULT))
        val out = JSONObject().put("ok", true).put("audio_ms", pcm.size * 1000L / Mic.RATE)
        when (req.optString("engine", "offline")) {
            "offline" -> {
                val o = offline ?: return JSONObject().put("ok", false).put("error", offlineError ?: "手机上的听写模型还没读进来")
                val t0 = System.nanoTime()
                val text = o.decode(Mic.toFloat(pcm))
                out.put("engine", o.name).put("text", text).put("stt_ms", (System.nanoTime() - t0) / 1_000_000)
            }
            else -> {
                val llm = service.l0.voiceLlm() ?: return JSONObject().put("ok", false).put("error", "手机上还没有模型清单（先推数据文件）")
                val ses = CloudStt(llm).start()
                val pace = req.optBoolean("pace", true)
                val t0 = SystemClock.elapsedRealtime()
                var k = 0
                while (k * Mic.FRAME < pcm.size) {
                    val chunk = pcm.copyOfRange(k * Mic.FRAME, minOf(pcm.size, (k + 1) * Mic.FRAME))
                    ses.feed(Mic.toBytes(chunk))
                    k++
                    if (pace) SystemClock.sleep(maxOf(0L, t0 + k * 100L - SystemClock.elapsedRealtime()))
                }
                val r = ses.finish(15_000, req.optBoolean("respond", false))
                out.put("engine", CloudStt.MODEL).put("text", r.text).put("stt_ms", r.ms).put("connect_ms", r.connectMs ?: JSONObject.NULL)
                    .put("transcript", r.transcript ?: JSONObject.NULL).put("transcript_ms", r.transcriptMs ?: JSONObject.NULL)
                    .put("cost", r.cost).put("error", r.error ?: JSONObject.NULL)
                if (req.optBoolean("trace")) out.put("trace", org.json.JSONArray(r.trace))
                if (r.error != null && r.text.isEmpty()) out.put("ok", false)
            }
        }
        return out
    }

    companion object {
        private const val TAG = "V0Voice"
        private const val NO_SPEECH_MS = 6000L
        /** 云上的听写稿最多等多久（108 句里最长 0.4 秒）；等不到就退回手机上的。 */
        private const val CLOUD_WAIT_MS = 3000L
        private const val MAX_LISTEN_MS = 20_000L
        /** 切给听写时前后各多带 0.25 秒（VAD 切得紧，字头字尾别丢）。 */
        private const val PAD = Mic.RATE / 4
        /** 「停」这类短句最长 3 秒。 */
        private const val STOP_MAX_SAMPLES = Mic.RATE * 3
        /** 交给 L2 时先回的一句。 */
        const val ACK = "好的，我看看。"

        private fun concat(frames: List<ShortArray>): FloatArray {
            val out = FloatArray(frames.sumOf { it.size })
            var i = 0
            for (f in frames) for (s in f) out[i++] = s / 32768f
            return out
        }
    }
}
