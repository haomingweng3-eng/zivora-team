package com.mobileuse.core.l0

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import java.time.ZonedDateTime

/**
 * 说法表的逐句对照（项目计划 10/29～10/31：Kotlin 版和 Python 版逐句一致，电脑上、手机上各跑一遍）。
 * 句子和 Python 认的结果是电脑上 experiments/l0/export_parity.py 导出的 cases.json；
 * 电脑上 core 的测试（PhrasesParityTest）、手机上 V0 的 parse 命令都用这里认、比。
 */
object Parity {
    private val LIST = List(5) { mapOf("bounds" to listOf(0, 0, 10, 10), "label" to "x", "names" to listOf("x"), "desc" to "") }

    private class View(override val lastList: List<Any?>?, private val fg: String?) : Phrases.SessionView {
        override fun foreground(): String? = fg
    }

    /** 照一句的上下文认一遍，回和 Python 那边一样写法的结果。 */
    fun run(case: JsonObject, apps: Map<String, String>): JsonObject {
        val text = case["text"]!!.jsonPrimitive.content
        val now = ZonedDateTime.parse(case["now"]!!.jsonPrimitive.content)
        val kind = case["session"]!!.jsonPrimitive.content
        val fg = (case["fg"] as? JsonPrimitive)?.takeIf { it !is JsonNull }?.content
        val view = when {
            kind == "none" -> null
            else -> View(if (kind == "listed") LIST else null, fg)
        }
        val r = Phrases.recognize(text, now, apps, view, inSession = kind != "none")
        val plan = r.plan?.let {
            JsonObject(mapOf("skill" to JsonPrimitive(it.skill), "slots" to toJson(it.slots), "rest" to JsonPrimitive(it.rest),
                "by" to JsonPrimitive(it.by)))
        } ?: JsonNull
        return JsonObject(linkedMapOf(
            "canon" to JsonPrimitive(r.canon), "question" to JsonPrimitive(r.question), "ambiguous" to JsonPrimitive(r.ambiguous),
            "plan" to plan,
            "hits" to JsonArray(r.hits.map { JsonArray(listOf(JsonPrimitive(it.entry.id.ifEmpty { it.entry.skill }), JsonPrimitive(it.template))) }),
            "rejected" to JsonArray(r.rejected.map { JsonArray(listOf(JsonPrimitive(it.first), JsonPrimitive(it.second), JsonPrimitive(it.third))) }),
            "near" to JsonArray(r.near.map { n -> JsonArray(listOf(n.skill, n.slot, n.said, n.word, n.why).map { JsonPrimitive(it) }) }),
            "said" to JsonPrimitive(Normalize.normalize(text)),
        ))
    }

    /** 两份结果哪几项不一样（数按值比：Python 的 1 和 1.0、Kotlin 的 1 和 1.0 算一样）。 */
    fun diff(want: JsonObject, got: JsonObject): List<String> =
        want.keys.union(got.keys).filter { !same(want[it] ?: JsonNull, got[it] ?: JsonNull) }

    fun same(a: JsonElement, b: JsonElement): Boolean = when {
        a is JsonNull || b is JsonNull -> a is JsonNull && b is JsonNull
        a is JsonPrimitive && b is JsonPrimitive -> when {
            a.isString || b.isString -> a.isString && b.isString && a.content == b.content
            a.booleanOrNull != null || b.booleanOrNull != null -> a.booleanOrNull == b.booleanOrNull
            else -> a.doubleOrNull != null && a.doubleOrNull == b.doubleOrNull
        }
        a is JsonArray && b is JsonArray -> a.size == b.size && a.indices.all { same(a[it], b[it]) }
        a is JsonObject && b is JsonObject -> a.keys == b.keys && a.keys.all { same(a[it]!!, b[it]!!) }
        else -> false
    }

    /** 整份 cases.json 认一遍：回 (句数, 对不上的 [{句子, 哪几项, 两边}])。 */
    fun check(cases: JsonObject, limit: Int = 50): Pair<Int, List<JsonObject>> {
        val appSets = cases["apps"]!!.jsonObject.mapValues { (_, v) -> v.jsonObject.mapValues { it.value.jsonPrimitive.content } }
        val list = cases["cases"] as JsonArray
        val bad = mutableListOf<JsonObject>()
        var nBad = 0
        for (c in list) {
            val o = c.jsonObject
            val got = run(o, appSets.getValue(o["apps"]!!.jsonPrimitive.content))
            val want = o["want"]!!.jsonObject
            val d = diff(want, got)
            if (d.isNotEmpty()) {
                nBad++
                if (bad.size < limit) {
                    bad.add(JsonObject(linkedMapOf("text" to o["text"]!!, "src" to (o["src"] ?: JsonNull), "keys" to JsonArray(d.map { JsonPrimitive(it) }),
                        "want" to JsonObject(d.associateWith { want[it] ?: JsonNull }), "got" to JsonObject(d.associateWith { got[it] ?: JsonNull }))))
                }
            }
        }
        return list.size to bad.also { if (nBad > bad.size) it.add(JsonObject(mapOf("more" to JsonPrimitive(nBad - bad.size)))) }
    }
}
