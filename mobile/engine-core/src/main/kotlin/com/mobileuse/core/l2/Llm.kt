package com.mobileuse.core.l2

import com.mobileuse.core.l0.BEIJING
import com.mobileuse.core.l0.asList
import com.mobileuse.core.l0.asMap
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.longOrNull
import kotlinx.serialization.json.put
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import java.io.IOException
import java.net.Proxy
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter
import java.util.Base64
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import com.mobileuse.core.l0.py

/**
 * 一次调模型的结果（agent/llm.py 的 Result）：计时都是秒，从开始连接算起；ttft 是第一个字，ttfat 是第一个答案的字（不开思考时一样）；
 * 输入 token 含缓存命中的部分，输出含思考的部分；cost 是元；error 不为 null 就是出错了（调用方照电脑上的规矩处理，不抛异常）。
 */
class LlmResult(val model: String, val thinking: Boolean, val startedAt: String) {
    var text = ""
    var reasoning = ""
    var ttft: Double? = null
    var ttfat: Double? = null
    var total: Double? = null
    var inputTokens = 0L
    var cachedTokens = 0L
    var outputTokens = 0L
    var reasoningTokens = 0L
    var cost: Double? = null
    var finishReason: String? = null
    var attempts = 0
    var requestId: String? = null
    var servedModel: String? = null
    var fingerprint: String? = null
    var error: String? = null
    val details = LinkedHashMap<String, Any?>()
}

/**
 * 统一的模型客户端（agent/llm.py 搬过来的，只留手机上用得到的两条路）：
 * - 百炼、DeepSeek 走 OpenAI 兼容的接口（/chat/completions，流式），复核和付款判断（qwen3.8-max）、备用（deepseek-flash）用它；
 * - 百炼的实时模型（qwen3.8-omni-flash-realtime，L2 的主力，问答 156）走 WebSocket：每次开一个新会话，只要文字回答；
 *   system 当 instructions，截图当视频帧发（发图前先发 0.1 秒静音，文档要求），文字用 conversation.item.create 发。
 * 模型清单、关思考的参数、能不能看图、价格都从 models.json 读（电脑上的 agent/models.json，push_data.py 推到手机）；
 * API Key 由 keys 给（手机上存在 App 自己的 secrets 里，环境名 DASHSCOPE / DEEPSEEK）。
 * 和电脑上一样：只在还没收到字时重试（最多 3 次，隔 2、4、8 秒）；直连，不走系统代理；出错不抛异常，记在 error 里，
 * 说法照 openai 库的写（「RateLimitError: Error code: 429 - …」），循环认账号问题（欠费、Key 不对）靠它。
 */
class Llm(
    modelsJson: String,
    private val keys: (String) -> String?,
    private val baseUrls: Map<String, String> = BASE_URLS,
    private val timeoutSec: Long = 60,
    private val retries: Int = 3,
    private val now: () -> ZonedDateTime = { ZonedDateTime.now(BEIJING) },
) {
    val providers: Map<String, Map<String, Any?>>
    val models: Map<String, Map<String, Any?>>

    init {
        val cfg = Json.parseToJsonElement(modelsJson).py().asMap()
        providers = cfg["providers"].asMap().mapValues { it.value.asMap() }
        models = cfg["models"].asMap().mapValues { it.value.asMap() }
    }

    private val http = OkHttpClient.Builder().proxy(Proxy.NO_PROXY).connectTimeout(timeoutSec, TimeUnit.SECONDS)
        .readTimeout(timeoutSec, TimeUnit.SECONDS).writeTimeout(timeoutSec, TimeUnit.SECONDS).build()

    fun vision(model: String): Boolean = models[model]?.get("vision") == true

    private fun stamp(): String = now().format(ISO_MS)

    /** 调一次模型。出错不抛异常，记在 error 里。 */
    fun chat(model: String, messages: List<Msg>, thinking: Boolean = false, maxTokens: Int? = null, temperature: Double = 0.0): LlmResult {
        val spec = models[model] ?: throw IllegalArgumentException("models.json 里没有 $model，可选：${models.keys.joinToString(", ")}")
        val prov = providers.getValue(spec["provider"] as String)
        val extra: Map<String, Any?> = when (spec["thinking"]) {
            "switch" -> prov[if (thinking) "thinking_on" else "thinking_off"].asMap()
            "always" -> if (!thinking) throw IllegalArgumentException("$model 的思考关不掉") else emptyMap()
            else -> if (thinking) throw IllegalArgumentException("$model 的思考开不了") else emptyMap()
        }
        if (prov["realtime"] != null) return realtime(model, spec, prov, messages)
        val r = LlmResult(model, thinking, stamp())
        val env = prov["env"] as String
        val key = keys(env)
        val base = baseUrls[env]
        if (key.isNullOrEmpty() || base == null) {   // 照账号问题算（循环里不换备用模型，整组停下）
            r.error = "AuthenticationError: Error code: 401 - 没有 $env 的 API Key（设置页里填，或者电脑上 experiments/v0/push_keys.py 推）"
            return r
        }
        val body = buildJsonObject {
            put("model", (spec["model"] as String?) ?: model)
            put("messages", buildJsonArray { for (m in messages) add(openAiMessage(m)) })
            put("stream", true)
            put("stream_options", buildJsonObject { put("include_usage", true) })
            put("max_tokens", maxTokens ?: if (thinking) 4096 else 512)
            put("temperature", temperature)
            for ((k, v) in spec["params"].asMap()) put(k, com.mobileuse.core.l0.toJson(v))
            for ((k, v) in extra) put(k, com.mobileuse.core.l0.toJson(v))
        }.toString()
        for (attempt in 1..retries + 1) {
            r.attempts = attempt
            r.text = ""
            r.reasoning = ""
            r.ttft = null
            r.ttfat = null
            var gotToken = false
            val t0 = System.nanoTime()
            fun since() = (System.nanoTime() - t0) / 1e9
            var retryable = false
            try {
                val req = Request.Builder().url("$base/chat/completions").header("Authorization", "Bearer $key")
                    .post(body.toRequestBody(JSON)).build()
                http.newCall(req).execute().use { resp ->
                    if (!resp.isSuccessful) {
                        retryable = resp.code == 429 || resp.code >= 500
                        throw ApiError(httpError(resp))
                    }
                    val src = resp.body!!.source()
                    while (true) {
                        val line = src.readUtf8Line() ?: break
                        if (!line.startsWith("data:")) continue
                        val data = line.substring(5).trim()
                        if (data == "[DONE]") break
                        val chunk = Json.parseToJsonElement(data).jsonObject
                        val now = since()
                        r.requestId = r.requestId ?: chunk.str("id")
                        r.servedModel = r.servedModel ?: chunk.str("model")
                        r.fingerprint = r.fingerprint ?: chunk.str("system_fingerprint")
                        (chunk["usage"] as? JsonObject)?.let { readUsage(r, it) }
                        for (c in (chunk["choices"] as? JsonArray).orEmpty()) {
                            val choice = c.jsonObject
                            val delta = choice["delta"] as? JsonObject ?: JsonObject(emptyMap())
                            val thought = delta.str("reasoning_content")
                            val content = delta.str("content")
                            if (!thought.isNullOrEmpty() || !content.isNullOrEmpty()) {
                                gotToken = true
                                if (r.ttft == null) r.ttft = now
                            }
                            if (!thought.isNullOrEmpty()) r.reasoning += thought
                            if (!content.isNullOrEmpty()) {
                                r.text += content
                                if (r.ttfat == null) r.ttfat = now
                            }
                            choice.str("finish_reason")?.let { r.finishReason = it }
                        }
                    }
                }
                r.total = since()
                r.error = null
                break
            } catch (e: ApiError) {
                r.error = e.message
                if (!retryable || gotToken || attempt > retries) break
            } catch (e: IOException) {   // 连不上、断了、超时：openai 库里算 APIConnectionError（超时是 APITimeoutError），都重试
                r.error = "${if (e is java.net.SocketTimeoutException || e is java.io.InterruptedIOException) "APITimeoutError" else "APIConnectionError"}: $e"
                if (gotToken || attempt > retries) break
            } catch (e: Exception) {   // 回来的东西读不了
                r.error = "APIError: $e"
                break
            }
            r.requestId = null
            Thread.sleep(minOf(30, 1L shl attempt) * 1000)
        }
        if (r.inputTokens > 0 || r.outputTokens > 0) r.cost = cost(model, r.inputTokens, r.cachedTokens, r.outputTokens, r.startedAt)
        return r
    }

    private class ApiError(message: String) : Exception(message)

    private fun httpError(resp: Response): String {
        val name = when {
            resp.code == 400 -> "BadRequestError"
            resp.code == 401 -> "AuthenticationError"
            resp.code == 403 -> "PermissionDeniedError"
            resp.code == 404 -> "NotFoundError"
            resp.code == 409 -> "ConflictError"
            resp.code == 422 -> "UnprocessableEntityError"
            resp.code == 429 -> "RateLimitError"
            resp.code >= 500 -> "InternalServerError"
            else -> "APIStatusError"
        }
        val text = runCatching { resp.body?.string().orEmpty() }.getOrDefault("").take(2000)
        return "$name: Error code: ${resp.code} - $text"
    }

    private fun openAiMessage(m: Msg): JsonObject = buildJsonObject {
        put("role", m.role)
        if (m.images.isEmpty()) {
            put("content", m.text)
        } else {
            put("content", buildJsonArray {
                for (img in m.images) add(buildJsonObject {
                    put("type", "image_url")
                    put("image_url", buildJsonObject { put("url", "data:image/jpeg;base64," + Base64.getEncoder().encodeToString(img)) })
                })
                add(buildJsonObject {
                    put("type", "text")
                    put("text", m.text)
                })
            })
        }
    }

    private fun readUsage(r: LlmResult, u: JsonObject) {
        val pd = u["prompt_tokens_details"] as? JsonObject
        val cd = u["completion_tokens_details"] as? JsonObject
        r.inputTokens = u.long("prompt_tokens") ?: 0
        r.outputTokens = u.long("completion_tokens") ?: 0
        // DeepSeek 用 prompt_cache_hit_tokens，百炼用 prompt_tokens_details.cached_tokens
        r.cachedTokens = u.long("prompt_cache_hit_tokens") ?: pd?.long("cached_tokens") ?: 0
        r.reasoningTokens = cd?.long("reasoning_tokens") ?: 0
        pd?.long("image_tokens")?.let { r.details["image_tokens"] = it }
    }

    /** 百炼的实时模型：WebSocket，只要文字回答。只支持 system + 一条 user（以前的步骤写在文字里）。 */
    private fun realtime(model: String, spec: Map<String, Any?>, prov: Map<String, Any?>, messages: List<Msg>): LlmResult {
        val r = LlmResult(model, false, stamp())
        val users = messages.filter { it.role == "user" }
        if (users.size != 1 || messages.any { it.role != "system" && it.role != "user" }) {
            r.error = "实时模型这里只支持 system + 一条 user 消息"
            return r
        }
        val env = prov["env"] as String
        val key = keys(env)
        if (key.isNullOrEmpty()) {
            r.error = "AuthenticationError: Error code: 401 - 没有 $env 的 API Key（设置页里填，或者电脑上 experiments/v0/push_keys.py 推）"
            return r
        }
        val system = messages.filter { it.role == "system" }.joinToString("\n") { it.text }
        val frames = users[0].images.map { Base64.getEncoder().encodeToString(it) }
        val events = mutableListOf<JsonObject>()
        events.add(buildJsonObject {
            put("type", "session.update")
            put("session", buildJsonObject {
                put("modalities", buildJsonArray { add(JsonPrimitive("text")) })
                put("voice", prov["voice"] as String)
                put("instructions", system)
                put("turn_detection", JsonNull)
            })
        })
        if (frames.isNotEmpty()) {
            events.add(buildJsonObject {
                put("type", "input_audio_buffer.append")
                put("audio", Base64.getEncoder().encodeToString(ByteArray(3200)))
            })
            for (f in frames) events.add(buildJsonObject {
                put("type", "input_image_buffer.append")
                put("image", f)
            })
            events.add(buildJsonObject { put("type", "input_audio_buffer.commit") })
        }
        events.add(buildJsonObject {
            put("type", "conversation.item.create")
            put("item", buildJsonObject {
                put("type", "message")
                put("role", "user")
                put("content", buildJsonArray {
                    add(buildJsonObject {
                        put("type", "input_text")
                        put("text", users[0].text)
                    })
                })
            })
        })
        events.add(buildJsonObject { put("type", "response.create") })
        val url = "${prov["realtime"]}?model=${(spec["model"] as String?) ?: model}"
        for (attempt in 1..retries + 1) {
            r.attempts = attempt
            r.text = ""
            r.ttft = null
            r.ttfat = null
            r.error = null
            val t0 = System.nanoTime()
            fun since() = (System.nanoTime() - t0) / 1e9
            val q = LinkedBlockingQueue<Any>()
            val ws = http.newWebSocket(Request.Builder().url(url).header("Authorization", "Bearer $key").build(), object : WebSocketListener() {
                override fun onOpen(webSocket: WebSocket, response: Response) {
                    q.put(OPEN)
                }

                override fun onMessage(webSocket: WebSocket, text: String) {
                    q.put(text)
                }

                override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                    q.put(IOException("服务端关了连接（$code $reason）"))
                }

                override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                    q.put(if (t is IOException) t else IOException(t))
                }
            })
            try {
                fun next(): Any {
                    val x = q.poll(timeoutSec, TimeUnit.SECONDS) ?: throw java.net.SocketTimeoutException("$timeoutSec 秒没收到东西")
                    if (x is IOException) throw x
                    return x
                }
                if (next() != OPEN) throw IOException("没连上")
                r.details["connect"] = since()
                next()   // session.created
                for (e in events) ws.send(e.toString())
                while (true) {
                    val msg = Json.parseToJsonElement(next() as String).jsonObject
                    when (msg.str("type")) {
                        "response.text.delta" -> {
                            val now = since()
                            if (r.ttft == null) r.ttft = now
                            if (r.ttfat == null) r.ttfat = now
                            r.text += msg.str("delta").orEmpty()
                        }
                        "error" -> {
                            r.error = "realtime: " + ((msg["error"] as? JsonObject)?.str("message")).orEmpty()
                            break
                        }
                        "response.done" -> {
                            val resp = msg["response"] as? JsonObject ?: JsonObject(emptyMap())
                            val usage = resp["usage"] as? JsonObject ?: JsonObject(emptyMap())
                            r.inputTokens = usage.long("input_tokens") ?: 0
                            r.outputTokens = usage.long("output_tokens") ?: 0
                            (usage["input_tokens_details"] as? JsonObject)?.forEach { (k, v) -> r.details[k] = v.py() }
                            r.requestId = resp.str("id")
                            r.finishReason = resp.str("status")
                            break
                        }
                    }
                }
                ws.close(1000, null)
                r.total = since()
                break
            } catch (e: IOException) {   // 连不上、断了、超时：没收到字就重试
                ws.cancel()
                r.error = "${e.javaClass.simpleName}: ${e.message}"
                if (r.text.isNotEmpty() || attempt > retries) break
                Thread.sleep(minOf(30, 1L shl attempt) * 1000)
            } catch (e: Exception) {
                ws.cancel()
                r.error = "realtime: $e"
                break
            }
        }
        if (r.inputTokens > 0 || r.outputTokens > 0) {
            r.cost = cost(model, r.inputTokens, 0, r.outputTokens, r.startedAt, (r.details["audio_tokens"] as? Number)?.toLong() ?: 0)
        }
        return r
    }

    /**
     * 开一个实时模型的 WebSocket，收到什么由 listener 自己处理（语音听写用，11/7～11/9：com.mobileuse.core.voice.CloudStt）。
     * 和上面的实时模型一样直连、不走系统代理。回 null 是没设 key。
     */
    fun openRealtime(model: String, listener: WebSocketListener): WebSocket? {
        val spec = models[model] ?: throw IllegalArgumentException("models.json 里没有 $model")
        val prov = providers.getValue(spec["provider"] as String)
        val url = prov["realtime"] as String? ?: throw IllegalArgumentException("$model 不是实时模型")
        val key = keys(prov["env"] as String)
        if (key.isNullOrEmpty()) return null
        return http.newWebSocket(Request.Builder().url("$url?model=${(spec["model"] as String?) ?: model}")
            .header("Authorization", "Bearer $key").build(), listener)
    }

    /** 实时模型会话里要填的音色（models.json 里 provider 的 voice）。 */
    fun voiceOf(model: String): String? = providers[models[model]?.get("provider") as String?]?.get("voice") as String?

    /** 现在调的一次的费用（元）：和 cost 一样，时间取现在。 */
    fun costNow(model: String, input: Long, output: Long, audio: Long = 0): Double = cost(model, input, 0, output, stamp(), audio)

    /** 按官方单价算一次调用的费用（元）：分档的按这次的输入 token 定档；缓存命中按 cached 价；音频输入按 audio_input；DeepSeek 闲时半价。 */
    fun cost(model: String, input: Long, cached: Long, output: Long, startedAt: String, audio: Long = 0): Double {
        val spec = models.getValue(model)
        val prov = providers.getValue(spec["provider"] as String)
        var p = spec["price"].asMap()
        if ("tiers" in p) {
            val tiers = p["tiers"].asList().map { it.asMap() }
            p = tiers.firstOrNull { input <= (it["max_input"] as Number).toLong() } ?: tiers.last()
        }
        val inPrice = (p["input"] as Number).toDouble()
        val cachedPrice = (p["cached"] as Number?)?.toDouble() ?: (inPrice * ((prov["cached_ratio"] as Number?)?.toDouble() ?: 1.0))
        val audioPrice = (p["audio_input"] as Number?)?.toDouble() ?: inPrice
        var yuan = ((input - cached - audio) * inPrice + cached * cachedPrice + audio * audioPrice + output * (p["output"] as Number).toDouble()) / 1e6
        val rule = prov["offpeak"].asMap()
        if (rule.isNotEmpty() && !isPeak(ZonedDateTime.parse(startedAt), rule)) yuan *= (rule["factor"] as Number).toDouble()
        return yuan
    }

    private fun isPeak(t0: ZonedDateTime, rule: Map<String, Any?>): Boolean {
        val t = t0.withZoneSameInstant(BEIJING)
        if (t.dayOfWeek.value >= 6 || t.toLocalDate().toString() in rule["holidays"].asList().map { it.toString() }) return false
        return rule["peak_hours"].asList().any { h ->
            val (start, end) = h.asList().map { (it as Number).toInt() }
            t.hour in start until end
        }
    }

    companion object {
        /** 各家的接口地址（电脑上在 .env 的 *_BASE_URL；不是密钥，写在这里）。 */
        val BASE_URLS = mapOf("DASHSCOPE" to "https://dashscope.aliyuncs.com/compatible-mode/v1", "DEEPSEEK" to "https://api.deepseek.com")
        private val JSON = "application/json".toMediaType()
        private val OPEN = Any()
        val ISO_MS: DateTimeFormatter = DateTimeFormatter.ofPattern("yyyy-MM-dd'T'HH:mm:ss.SSSxxx")

        private fun JsonObject.str(k: String): String? = (this[k] as? JsonPrimitive)?.takeIf { it !is JsonNull }?.contentOrNull
        private fun JsonObject.long(k: String): Long? = (this[k] as? JsonPrimitive)?.longOrNull
    }
}
