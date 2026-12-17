package com.mobileuse.core.voice

import com.mobileuse.core.l2.Llm
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.longOrNull
import kotlinx.serialization.json.put
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import java.util.Base64

/**
 * 云上的实时听写（项目计划 11/7～11/9：云上的实时听写和离线听写比一比）。
 * 用百炼的实时模型（和 L2 的主力是同一个）：一叫醒就连上，边说边把声音发过去，说完提交。出字有两条路（finish 的 respond）：
 * - 默认（respond 为 false）：只等它自己边听边出的听写稿（conversation.item.input_audio_transcription.completed），不让模型回答。
 *   10/27 在手机上拿 108 句真人说法比：字错率 0.08%、说完到齐了中位数 252 毫秒，拿去给 L0 认和你核对过的字一样（experiments/voice/stt_phone.py）；
 * - respond 为 true：照电脑上 experiments/voice/demo.py、record100.py 的做法，再让模型把听到的话原样写成文字（EAR）：0.23%、351 毫秒。
 * 一次说话开一个会话（start）：feed 发 16 kHz、16 位、单声道的 PCM（连上之前的先攒着），finish 提交、等字。
 * 出错不抛异常，记在 Result.error 里。
 */
class CloudStt(private val llm: Llm, val model: String = MODEL) {
    /**
     * 听写的结果：ms 是从 finish（说完）到字全出来；connectMs 是从 start 到连上；cost 是元。
     * text 是用上的那份（respond 为 false 时就是听写稿）；transcript 是听写稿，transcriptMs 是从 finish 到它齐了。
     * 不让模型回答时没有用量，cost 是 0（钱按音频时长另算，以百炼的账单为准）。
     */
    class Result(val text: String, val ms: Long, val cost: Double, val error: String?, val connectMs: Long?, val audioMs: Long,
                 val transcript: String? = null, val transcriptMs: Long? = null, val trace: List<String> = emptyList())

    fun start(): Session = Session()

    inner class Session internal constructor() : WebSocketListener() {
        private val lock = Object()
        private val t0 = System.nanoTime()
        private var ws: WebSocket? = null
        private var ready = false            // 收到 session.created、发了 session.update
        private var finishing = false        // finish 叫过了：连上以后马上提交
        private var done = false
        private val pending = ArrayList<ByteArray>()
        private val text = StringBuilder()
        private var error: String? = null
        private var usage: JsonObject? = null
        private var connectMs: Long? = null
        private var bytes = 0L
        private val trace = ArrayList<String>()   // 收到的每一件事：离开始多少毫秒、什么事（查慢在哪）
        private var transcript: String? = null
        private var transcriptAt: Long? = null
        private var finishAt = 0L
        private var respond = false

        init {
            val w = try {
                llm.openRealtime(model, this)
            } catch (e: Exception) {
                error = "realtime: $e"
                null
            }
            if (w == null) {
                if (error == null) error = "还没设百炼的 key（设置页里填）"
                done = true
            }
            ws = w
        }

        /** 发一段声音（16 kHz、16 位、单声道）。还没连上就先攒着。 */
        fun feed(pcm: ByteArray) {
            synchronized(lock) {
                if (done || finishing) return
                bytes += pcm.size
                if (!ready) pending.add(pcm) else ws?.send(append(pcm))
            }
        }

        /** 说完了：提交、等字（最多 timeoutMs）。respond 为 false 只等听写稿，为 true 再让模型写一遍、等它写完。 */
        fun finish(timeoutMs: Long = 10_000, respond: Boolean = false): Result {
            val tEnd = System.nanoTime()
            synchronized(lock) {
                finishAt = tEnd
                this.respond = respond
                if (!done && !finishing) {
                    finishing = true
                    if (ready) commit()
                }
                val until = System.currentTimeMillis() + timeoutMs
                while (!done) {
                    val left = until - System.currentTimeMillis()
                    if (left <= 0) {
                        error = error ?: "等了 ${timeoutMs / 1000} 秒还没写出字"
                        break
                    }
                    lock.wait(left)
                }
            }
            ws?.close(1000, null)
            val ms = (System.nanoTime() - tEnd) / 1_000_000
            val u = usage
            val cost = if (u == null) 0.0 else {
                val audio = ((u["input_tokens_details"] as? JsonObject)?.get("audio_tokens") as? JsonPrimitive)?.longOrNull ?: 0
                runCatching { llm.costNow(model, u.long("input_tokens"), u.long("output_tokens"), audio) }.getOrDefault(0.0)
            }
            return synchronized(lock) {
                Result(if (respond) text.toString().trim() else transcript?.trim().orEmpty(), ms, cost, error, connectMs, bytes / 32,
                    transcript?.trim(),
                    transcriptAt?.let { maxOf(0L, (it - tEnd) / 1_000_000) }, trace.toList())
            }
        }

        /** 不要了（没听到话、被打断）。 */
        fun cancel() {
            synchronized(lock) {
                done = true
                lock.notifyAll()
            }
            ws?.cancel()
        }

        private fun commit() {   // 在锁里调
            val w = ws ?: return
            trace.add("${(System.nanoTime() - t0) / 1_000_000} >commit")
            w.send(buildJsonObject { put("type", "input_audio_buffer.commit") }.toString())
            if (respond) w.send(buildJsonObject { put("type", "response.create") }.toString())
        }

        private fun append(pcm: ByteArray): String = buildJsonObject {
            put("type", "input_audio_buffer.append")
            put("audio", Base64.getEncoder().encodeToString(pcm))
        }.toString()

        override fun onMessage(webSocket: WebSocket, text: String) {
            val msg = runCatching { Json.parseToJsonElement(text).jsonObject }.getOrNull() ?: return
            synchronized(lock) {
                val type = (msg["type"] as? JsonPrimitive)?.contentOrNull
                if (trace.size < 200) trace.add("${(System.nanoTime() - t0) / 1_000_000} $type")
                when (type) {
                    "session.created" -> {
                        connectMs = (System.nanoTime() - t0) / 1_000_000
                        webSocket.send(buildJsonObject {
                            put("type", "session.update")
                            put("session", buildJsonObject {
                                put("modalities", buildJsonArray { add(JsonPrimitive("text")) })
                                llm.voiceOf(model)?.let { put("voice", it) }
                                put("instructions", EAR)
                                put("turn_detection", JsonNull)
                            })
                        }.toString())
                        for (p in pending) webSocket.send(append(p))
                        pending.clear()
                        ready = true
                        if (finishing) commit()
                    }
                    "conversation.item.input_audio_transcription.completed" -> {
                        transcript = (msg["transcript"] as? JsonPrimitive)?.contentOrNull
                        transcriptAt = System.nanoTime()
                        if (finishing && !respond) {
                            done = true
                            lock.notifyAll()
                        }
                    }
                    "conversation.item.input_audio_transcription.failed" -> if (!respond) {
                        error = "realtime: 听写稿没出来（" + text.take(200) + "）"
                        done = true
                        lock.notifyAll()
                    }
                    "response.text.delta", "response.audio_transcript.delta" ->
                        this.text.append((msg["delta"] as? JsonPrimitive)?.contentOrNull.orEmpty())
                    "response.done" -> {
                        usage = ((msg["response"] as? JsonObject)?.get("usage") as? JsonObject)
                        done = true
                        lock.notifyAll()
                    }
                    "error" -> {
                        error = "realtime: " + (((msg["error"] as? JsonObject)?.get("message") as? JsonPrimitive)?.contentOrNull ?: text.take(200))
                        done = true
                        lock.notifyAll()
                    }
                }
            }
        }

        override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
            synchronized(lock) {
                if (!done) {
                    error = "${t.javaClass.simpleName}: ${t.message}"
                    done = true
                    lock.notifyAll()
                }
            }
        }

        override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
            onFailure(webSocket, java.io.IOException("服务端关了连接（$code $reason）"), null)
        }
    }

    companion object {
        const val MODEL = "qwen3.8-omni-flash-realtime"
        /** 和 experiments/voice/demo.py 的 EAR 一字不差（108 句就是拿它录的）。 */
        const val EAR = "你是手机助手的耳朵。把用户刚才说的话原样写成文字，只输出这句话，不要回答，也不要加别的。"

        private fun JsonObject.long(k: String): Long = (this[k] as? JsonPrimitive)?.longOrNull ?: 0
    }
}
