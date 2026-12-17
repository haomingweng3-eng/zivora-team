package com.mobileuse.core.l1

import com.mobileuse.core.l0.Parity
import com.mobileuse.core.l0.Phrases
import com.mobileuse.core.l0.Plan
import com.mobileuse.core.l0.toJson
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import java.time.ZonedDateTime

/**
 * 自训 L1 的逐句对照（项目计划 11/1～11/2：核对用句子上，手机和电脑的结果一致）。句子和电脑上 Python 认的结果是
 * experiments/l1/export_l1_parity.py 导出的 l1_cases.json；电脑上 core 的测试（L1ParityTest）、手机上 V0 的 l1 命令都用这里认。
 * 比的是：分词（字块编号、位置）、类、取出的参数、拼好的 {skill, slots}、结论（take / unsure / none / unfit）、那一档、换算好的
 * 技能和参数、对不上的理由一模一样；类的概率、参数的把握、整体的把握差在 TOL 以内（ONNX Runtime 在电脑和手机上算的末几位不一样）。
 */
object L1Parity {
    const val TOL = 1e-4
    private val FLOATS = setOf("prob", "conf")

    private class View(override val lastList: List<Any?>?) : Phrases.SessionView {
        override fun foreground(): String? = null
    }

    private val LIST = List(5) { mapOf("bounds" to listOf(0, 0, 10, 10), "label" to "x", "names" to listOf("x"), "desc" to "") }

    /** 一句话认一遍，回和 Python 那边一样写法的结果。session：none 不在会话里，plain 在会话里，listed 刚念过 5 项。 */
    fun run(own: OwnL1, text: String, apps: Map<String, String>, now: ZonedDateTime, session: String = "listed"): JsonObject {
        val s = com.mobileuse.core.l0.Py.strip(text)
        val (out, conf, p) = own.ask(s)
        val view = when (session) {
            "none" -> null
            else -> View(if (session == "listed") LIST else null)
        }
        val res = own.recognize(text, apps, view, session != "none", now)
        val plan = res["plan"] as Plan?
        return JsonObject(linkedMapOf(
            "text" to JsonPrimitive(text), "ids" to JsonArray(p.ids.map { JsonPrimitive(it) }),
            "offsets" to JsonArray(p.offsets.map { JsonArray(listOf(JsonPrimitive(it[0]), JsonPrimitive(it[1]))) }),
            "intent" to JsonPrimitive(p.intent), "prob" to JsonPrimitive(p.prob),
            "spans" to JsonObject(p.spans.mapValues { (_, v) -> JsonArray(listOf(JsonPrimitive(v.first), JsonPrimitive(v.second))) }),
            "conf" to JsonPrimitive(conf), "out" to toJson(out), "decision" to toJson(res["decision"]),
            "threshold" to toJson(res["threshold"]), "tier" to toJson(res["tier"]), "skill" to toJson(res["skill"]),
            "slots" to toJson(res["slots"]), "reason" to toJson(res["reason"]),
            "plan" to (plan?.let { JsonObject(mapOf("skill" to JsonPrimitive(it.skill), "slots" to toJson(it.slots))) } ?: JsonNull),
            "ms" to JsonPrimitive(p.ms),
        ))
    }

    /** 浮点（类的概率、把握、参数的把握）差在 TOL 以内算一样，别的照 Parity.same。 */
    fun close(a: JsonElement, b: JsonElement): Boolean = when {
        a is JsonPrimitive && b is JsonPrimitive && !a.isString && !b.isString && a.doubleOrNull != null && b.doubleOrNull != null ->
            Math.abs(a.doubleOrNull!! - b.doubleOrNull!!) <= TOL
        a is JsonArray && b is JsonArray -> a.size == b.size && a.indices.all { close(a[it], b[it]) }
        a is JsonObject && b is JsonObject -> a.keys == b.keys && a.keys.all { close(a[it]!!, b[it]!!) }
        else -> Parity.same(a, b)
    }

    /** 两份结果哪几项不一样（ms 不比）。 */
    fun diff(want: JsonObject, got: JsonObject): List<String> = want.keys.filter { it != "text" && it != "ms" }.filter { k ->
        val a = want[k] ?: JsonNull
        val b = got[k] ?: JsonNull
        if (k in FLOATS || k == "spans") !close(a, b) else !Parity.same(a, b)
    }

    /** 整份 l1_cases.json 认一遍：回 (句数, 对不上的, 把握挨着阈值、结论翻了的句数, 每句毫秒)。 */
    fun check(own: OwnL1, cases: JsonObject, limit: Int = 50): Triple<Int, List<JsonObject>, Pair<Int, List<Double>>> {
        val apps = cases["apps"]!!.jsonObject.mapValues { it.value.jsonPrimitive.content }
        val now = ZonedDateTime.parse(cases["now"]!!.jsonPrimitive.content)
        val session = cases["session"]?.jsonPrimitive?.content ?: "listed"
        val list = cases["cases"]!!.jsonArray
        val bad = mutableListOf<JsonObject>()
        var nBad = 0
        var edge = 0
        val ms = ArrayList<Double>(list.size)
        for (c in list) {
            val want = c.jsonObject
            val got = run(own, want["text"]!!.jsonPrimitive.content, apps, now, session)
            ms.add(got["ms"]!!.jsonPrimitive.doubleOrNull ?: 0.0)
            val d = diff(want, got)
            if (d.isEmpty()) continue
            val th = want["threshold"]?.jsonPrimitive?.doubleOrNull
            val cw = want["conf"]!!.jsonPrimitive.doubleOrNull!!
            if (th != null && Math.abs(cw - th) <= TOL && d.all { it in setOf("decision", "plan", "conf") }) {
                edge++   // 把握正好挨着阈值（阈值就是校准集里某一句的把握），末几位不一样就翻了：单独数，不算对不上
                continue
            }
            nBad++
            if (bad.size < limit) {
                bad.add(JsonObject(linkedMapOf("text" to want["text"]!!, "keys" to JsonArray(d.map { JsonPrimitive(it) }),
                    "want" to JsonObject(d.associateWith { want[it] ?: JsonNull }), "got" to JsonObject(d.associateWith { got[it] ?: JsonNull }))))
            }
        }
        if (nBad > bad.size) bad.add(JsonObject(mapOf("more" to JsonPrimitive(nBad - bad.size))))
        return Triple(list.size, bad, edge to ms)
    }
}
