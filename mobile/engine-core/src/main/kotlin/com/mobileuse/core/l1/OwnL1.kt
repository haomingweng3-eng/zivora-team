package com.mobileuse.core.l1

import ai.onnxruntime.OnnxTensor
import ai.onnxruntime.OrtEnvironment
import ai.onnxruntime.OrtSession
import com.mobileuse.core.l0.BEIJING
import com.mobileuse.core.l0.Calc
import com.mobileuse.core.l0.L0Time
import com.mobileuse.core.l0.Phrases
import com.mobileuse.core.l0.Plan
import com.mobileuse.core.l0.Py
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.double
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import java.io.File
import java.nio.LongBuffer
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter

/**
 * 自己训的认说法 L1，在手机上用 ONNX Runtime 跑（项目计划 11/1～11/2；问答 179：手机上的 L1 就用它，不接云上的千问——
 * 它真在成品里认、认错的说法记进日志，才有拿去再训的数据）。和电脑上 agent/l1_own.py 的 OwnL1 一个写法：
 * mmBERT（裁过词表，experiments/l1/trim_vocab.py）一次前向出「是哪一类」和「每个字块标成哪个参数的开始 / 中间 / 外面」；
 * 类和取出的字拼成 {skill, slots}（unflat），再照 L0 的规矩换算、核对（L1.toL0）。
 * 把握 = 这一类的概率 × 取出的每个参数的把握（参数里每个字块标对的概率取平均）；两档阈值是电脑上在校准集上给这份模型定的
 * （experiments/l1/calibrate.py --save，存在模型目录的 thresholds.json），照搬。
 * 模型目录（手机上 files/l1/<名字>，电脑上 archive/models\l1\<名字>）：model.onnx（和 model.onnx.data）、tokenizer.json、meta.json、
 * thresholds.json；电脑上那份的 model.onnx 在 onnx/ 下、tokenizer.json 在 encoder/ 下，两种都认。
 */
class OwnL1(val dir: File, threads: Int = 4) : AutoCloseable, Recognizer {
    val name: String = dir.name
    val intents: List<String>
    private val allowed: Map<String, Set<String>>
    val maxLen: Int
    val t95: Double
    val t98: Double
    private val bpe: Bpe
    private val env: OrtEnvironment = OrtEnvironment.getEnvironment()
    private val session: OrtSession
    val loadMs: Long

    init {
        val t0 = System.nanoTime()
        val meta = Json.parseToJsonElement(File(dir, "meta.json").readText()).jsonObject
        intents = meta["intents"]!!.jsonArray.map { it.jsonPrimitive.content }
        allowed = meta["allowed"]!!.jsonObject.mapValues { (_, v) -> v.jsonArray.map { it.jsonPrimitive.content }.toSet() }
        maxLen = meta["max_len"]?.jsonPrimitive?.int ?: 64
        val th = Json.parseToJsonElement(File(dir, "thresholds.json").readText()).jsonObject
        t95 = th["t95"]!!.jsonPrimitive.double
        t98 = th["t98"]!!.jsonPrimitive.double
        bpe = Bpe.load(first("tokenizer.json", "encoder/tokenizer.json"), maxLen)
        val opts = OrtSession.SessionOptions()
        opts.setIntraOpNumThreads(threads)
        opts.setOptimizationLevel(OrtSession.SessionOptions.OptLevel.ALL_OPT)
        session = env.createSession(first("model.onnx", "onnx/model.onnx").path, opts)
        loadMs = (System.nanoTime() - t0) / 1_000_000
    }

    private fun first(vararg paths: String): File =
        paths.map { File(dir, it) }.firstOrNull { it.exists() } ?: throw IllegalStateException("$dir 里没有 ${paths.joinToString(" / ")}")

    /** 一句话认的结果：类、类的概率、取出的参数 {名字: (字, 把握)}，还有分词（核对用）和这一句跑了多久。 */
    class Pred(val intent: String, val prob: Double, val spans: Map<String, Pair<String, Double>>, val ids: LongArray,
               val offsets: List<IntArray>, val ms: Double)

    @Synchronized
    fun predict(said: String): Pred {
        val t0 = System.nanoTime()
        val enc = bpe.encode(said)
        val n = enc.ids.size.toLong()
        val mask = LongArray(enc.ids.size) { 1L }
        val il: FloatArray
        val tl: Array<FloatArray>
        OnnxTensor.createTensor(env, LongBuffer.wrap(enc.ids), longArrayOf(1, n)).use { ids ->
            OnnxTensor.createTensor(env, LongBuffer.wrap(mask), longArrayOf(1, n)).use { m ->
                session.run(mapOf("ids" to ids, "mask" to m), setOf("intent", "tag")).use { r ->
                    @Suppress("UNCHECKED_CAST")
                    il = (r.get("intent").get().value as Array<FloatArray>)[0]
                    @Suppress("UNCHECKED_CAST")
                    tl = (r.get("tag").get().value as Array<Array<FloatArray>>)[0]
                }
            }
        }
        val ip = softmax(il)
        var k = 0
        for (i in ip.indices) if (ip[i] > ip[k]) k = i
        val intent = intents[k]
        val spans = decodeSpans(said, enc.offsets, tl.map { softmax(it) }, allowed[intent] ?: emptySet())
        return Pred(intent, ip[k], spans, enc.ids, enc.offsets, (System.nanoTime() - t0) / 1e6)
    }

    /** 认一句：回 (拼好的 {skill, slots}, 把握, 认的结果)。 */
    fun ask(said: String): Triple<Map<String, Any?>, Double, Pred> {
        val p = predict(said)
        var conf = p.prob
        for ((_, c) in p.spans.values) conf *= c
        return Triple(unflat(p.intent, p.spans.mapValues { it.value.first }), conf, p)
    }

    /**
     * 认一句话（agent/l1.py 的 L1.recognize）：回 decision 是 take（有把握，plan 交给 L0 做）/ unsure（没把握）/
     * none（说不是 L0 的事）/ unfit（参数在手机上对不上）/ error（模型跑出错），另有 conf、threshold、tier、skill、slots、
     * output（拼好的）、ms。inSession 是在不在会话里（会话的「再说一遍」「停」只在会话里认）。
     */
    override fun recognize(said: String, apps: Map<String, String>, session: Phrases.SessionView?, inSession: Boolean,
                           now: ZonedDateTime): LinkedHashMap<String, Any?> {
        val res = linkedMapOf<String, Any?>("said" to said, "model" to "own:$name",
            "at" to ZonedDateTime.now(BEIJING).format(DateTimeFormatter.ISO_OFFSET_DATE_TIME).substring(0, 19), "plan" to null)
        val (out, conf, p) = try {
            ask(Py.strip(said))
        } catch (e: Exception) {
            res["decision"] = "error"
            res["error"] = e.toString().take(200)
            return res
        }
        res["output"] = out
        res["conf"] = conf
        res["ms"] = p.ms
        res["intent"] = p.intent
        val raw = L1.planOf(out)
        if (raw == null) {
            res["decision"] = "none"
            return res
        }
        val (plan, why) = L1.toL0(raw, apps, session, inSession, now)
        if (plan == null) {
            res["decision"] = "unfit"
            res["reason"] = why
            res["raw"] = if (raw is Plan) listOf(raw.skill, raw.slots) else listOf("session", (raw as L1.SessionKind).kind)
            return res
        }
        val th = if (plan.skill != "session" && L1.risky(plan)) t98 else t95
        res["threshold"] = th
        res["tier"] = if (th == t98) "98%" else "95%"
        res["skill"] = plan.skill
        res["slots"] = plan.slots
        if (conf >= th) {
            plan.by = "l1"
            res["decision"] = "take"
            res["plan"] = plan
        } else {
            res["decision"] = "unsure"
        }
        return res
    }

    override fun close() {
        session.close()
    }

    companion object {
        private val SPANS = listOf("when", "dur", "label", "title", "number", "body", "app", "kw", "city", "place", "name", "text", "tab",
            "item", "day", "amount", "expr")
        val TAGS: List<String> = listOf("O") + SPANS.flatMap { s -> listOf("B-$s", "I-$s") }
        private val NO_SLOTS = setOf("time", "battery", "network", "storage", "about", "now_playing", "lock", "screenshot", "read_screen",
            "show_alarms", "back", "home", "recent", "close_app")
        /** App 技能的参数名 → 标注用的名字（agent/l1_own.py 的 _APP_SPAN）。 */
        private val APP_SPAN = mapOf("kw" to "kw", "keyword" to "kw", "city" to "city", "day" to "day", "place" to "place", "name" to "name",
            "app" to "app", "n" to "number", "opt" to "dur")
        private val CN_DIGIT = mapOf('零' to '0', '〇' to '0', '一' to '1', '幺' to '1', '二' to '2', '两' to '2', '三' to '3', '四' to '4',
            '五' to '5', '六' to '6', '七' to '7', '八' to '8', '九' to '9')

        fun softmax(x: FloatArray): DoubleArray {
            var mx = Double.NEGATIVE_INFINITY
            for (v in x) if (v > mx) mx = v.toDouble()
            val e = DoubleArray(x.size) { Math.exp(x[it] - mx) }
            val s = e.sum()
            for (i in e.indices) e[i] /= s
            return e
        }

        private fun cpSlice(s: String, a: Int, b: Int): String = s.substring(s.offsetByCodePoints(0, a), s.offsetByCodePoints(0, b))

        /**
         * 每个字块标得最像的那个 → 一段段参数：同一个名字取平均把握最高的一段（agent/l1_own.py 的 decode_spans）。
         * offsets 是每个字块在原话里的 [起, 止)（码位，特殊字块是 (0, 0)）。回 {名字: (原话里的字, 把握)}。
         */
        fun decodeSpans(said: String, offsets: List<IntArray>, tagProbs: List<DoubleArray>, allowed: Set<String>): Map<String, Pair<String, Double>> {
            class Run(val name: String, val start: Int, var end: Int, val probs: MutableList<Double>)
            val runs = mutableListOf<Run>()
            var cur: Run? = null
            for (i in offsets.indices) {
                val (a, b) = offsets[i][0] to offsets[i][1]
                val probs = tagProbs[i]
                if (b <= a) {
                    cur?.let { runs.add(it) }
                    cur = null
                    continue
                }
                var k = 0
                for (j in probs.indices) if (probs[j] > probs[k]) k = j
                val tag = TAGS[k]
                if (tag == "O") {
                    cur?.let { runs.add(it) }
                    cur = null
                    continue
                }
                val p = tag.substringBefore('-')
                val name = tag.substringAfter('-')
                val c = cur
                if (c != null && name == c.name && p == "I") {
                    c.end = b
                    c.probs.add(probs[k])
                    continue
                }
                c?.let { runs.add(it) }
                cur = Run(name, a, b, mutableListOf(probs[k]))
            }
            cur?.let { runs.add(it) }
            val out = LinkedHashMap<String, Pair<String, Double>>()
            for (r in runs) {
                if (r.name !in allowed) continue
                val conf = r.probs.sum() / r.probs.size
                val old = out[r.name]
                if (old == null || conf > old.second) out[r.name] = Py.strip(cpSlice(said, r.start, r.end)) to conf
            }
            return out
        }

        /** (类名, {标注名: 原话里取出来的字}) → {skill, slots}（agent/l1_own.py 的 unflat）；「不是」回 {skill: null}。 */
        fun unflat(intent: String, spans0: Map<String, String>): Map<String, Any?> {
            if (intent == "none") return mapOf("skill" to null)
            val head = intent.substringBefore(':')
            val rest = if (':' in intent) intent.substringAfter(':') else ""
            val args = if (rest.isNotEmpty()) rest.split(':') else emptyList()
            val sp = spans0.filterValues { it.isNotEmpty() }
            fun g(k: String) = sp[k] ?: ""
            fun r(skill: String, vararg kv: Pair<String, Any?>): Map<String, Any?> = linkedMapOf("skill" to skill, "slots" to linkedMapOf(*kv))
            return when {
                head == "session" -> r(args[0])
                head in NO_SLOTS -> r(head)
                head == "date" -> r("date", "day" to args[0].toInt(), "lunar" to (args[1] == "1"))
                head == "world_time" -> r(head, "city" to g("city"))
                head == "calc" -> {
                    val got = if (sp["expr"] != null) Calc.expr("算" + sp["expr"] + "等于多少") else null
                    r("calc", "value" to got?.second)
                }
                head == "alarm" -> r("alarm", "when" to g("when"), "label" to if (args.isNotEmpty()) "起床" else "")
                head == "timer" -> r("timer", "dur" to g("dur"), "label" to g("label"))
                head == "calendar" -> r(head, "when" to g("when"), "title" to g("title"))
                head == "dial" || head == "sms" -> {
                    val number = g("number").map { CN_DIGIT[it] ?: it }.joinToString("")
                    if (head == "sms") r(head, "number" to number, "body" to g("body")) else r(head, "number" to number)
                }
                head == "search" -> r("search", "app" to g("app"), "keyword" to g("kw"))
                head == "route" -> r("route", "place" to g("place"), "mode" to args[0])
                head == "media" -> r("media", "key" to args[0])
                head == "volume" || head == "brightness" -> when (val how = args[0]) {
                    "min", "max" -> r(head, "to" to if (how == "min") 0 else 1)
                    "up", "down" -> r(head, "step" to if (how == "up") 0.1 else -0.1)
                    else -> {
                        val gr = if (sp["amount"] != null) Phrases.typeGroups("pct", sp["amount"], listOf("cn", "pct", "half")) else null
                        val pct: Int? = when {
                            gr == null -> null
                            gr["half"] != null -> 50
                            gr["cn"] != null -> L0Time.cnNumber(gr["cn"])
                            gr["pct"] != null -> gr["pct"]!!.toInt()
                            else -> null
                        }
                        r(head, "to" to pct?.let { it / 100.0 })
                    }
                }
                head == "ringer" -> r(head, "mode" to args[0])
                head == "torch" -> r(head, "on" to (args[0] == "on"))
                head == "qs" -> r("qs", "tile" to args[0], "want" to if (args[1] == "ask") null else args[1] == "on")
                head == "font" -> r(head, "how" to args[0])
                head == "click_index" -> r(head, "n" to args[0].toInt())
                head == "click_name" -> r(head, "name" to g("name"))
                head == "search_here" -> r(head, "keyword" to g("kw"))
                head == "type" -> r(head, "text" to g("text"))
                head == "toggle" -> r(head, "name" to g("name"), "on" to (args[0] == "on"))
                head == "scroll" -> r(head, "dir" to args[0], "edge" to (args[1] == "1"))
                head == "open_app" -> r(head, "app" to g("app"))
                head == "open_tab" -> r(head, "app" to g("app"), "tab" to g("tab"))
                head == "find_setting" -> r(head, "item" to g("item"))
                head in L1.APP_SKILLS -> linkedMapOf("skill" to head,
                    "slots" to LinkedHashMap<String, Any?>().also { m -> for (n in L1.APP_SKILLS.getValue(head).keys) m[n] = g(APP_SPAN.getValue(n)) })
                else -> mapOf("skill" to null)
            }
        }

        /** 记进步骤、结果的一句话（agent/l1.py 的 L1.brief）。 */
        fun brief(res: Map<String, Any?>?): String {
            if (res == null) return ""
            val d = res["decision"]
            if (d == "error") return "L1 出错了（${res["error"]}），交给模型"
            val head = "L1（${Py.fixed(((res["ms"] as Number?)?.toDouble() ?: 0.0) / 1000, 2)} 秒）"
            if (d == "none") return head + "说不是一步能做完的事，交给模型"
            if (d == "unfit") return head + "认成了 ${Phrases.pyRepr(res["raw"])}，但${res["reason"]}，交给模型"
            val what = "${res["skill"]} ${Phrases.pyRepr(res["slots"])}，把握 ${Py.fixed((res["conf"] as Number).toDouble(), 2)}，" +
                "${res["tier"]} 那档阈值 ${Py.fixed((res["threshold"] as Number).toDouble(), 4)}"
            return head + if (d == "take") "认成 $what，交给 L0 做" else "认成 $what，没把握，交给模型"
        }
    }
}
