package com.mobileuse.core.l2

import com.mobileuse.core.l0.L0Data
import com.mobileuse.core.l0.Phone
import com.mobileuse.core.l0.Safety
import com.mobileuse.core.l0.Screen
import com.mobileuse.core.l0.Sel
import com.mobileuse.core.l0.Skills
import com.mobileuse.core.l0.asList
import com.mobileuse.core.l0.asMap
import com.mobileuse.core.l0.py
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import java.security.MessageDigest
import java.time.ZonedDateTime

/**
 * L2 搬进手机的逐句对照（电脑上 experiments/l2/export_parity.py 导出 Python 算的，这里用 Kotlin 版算同样的东西）：
 * 动作解析（parse）、闸门和按字对准（gate，一万多步以前存下的控件树）、提示词（prompt）。电脑上的测试（L2ParityTest）
 * 和手机上的 l2 命令（experiments/l2/check_parity.py 发过来）都用这里，比的写法和 Python 导出的一样。
 */
object L2Parity {
    /** 只认 App 名字的假手机：App 清单是导出时从手机读的那一份（按字对准要问「这个名字打不打得开」）。 */
    class StaticPhone(override val width: Int, override val height: Int, private val list: List<Triple<String, String, String>>) : Phone {
        override fun req(cmd: String, args: Map<String, Any?>): Map<String, Any?> = throw UnsupportedOperationException(cmd)
        override fun apps(): List<Triple<String, String, String>> = list
    }

    fun device(w: Int, h: Int, apps: JsonElement): L2Device {
        val list = (apps as JsonArray).map { r -> r.py().asList().map { it as String }.let { Triple(it[0], it[1], it[2]) } }
        return L2Device(StaticPhone(w, h, list), NoImages)
    }

    private object NoImages : Images {
        override fun isBlack(jpeg: ByteArray, ratio: Double) = false
        override fun changeRatio(a: ByteArray, b: ByteArray) = 0.0
        override fun circle(jpeg: ByteArray, x: Double, y: Double) = jpeg
        override fun shrink(jpeg: ByteArray, maxSide: Int, quality: Int) = jpeg
    }

    private fun s(v: String?): JsonElement = if (v == null) JsonNull else JsonPrimitive(v)
    private fun pair(p: Pair<String, String>?): JsonElement = if (p == null) JsonNull else JsonArray(listOf(JsonPrimitive(p.first), JsonPrimitive(p.second)))

    fun md5(t: String): String = MessageDigest.getInstance("MD5").digest(t.toByteArray(Charsets.UTF_8)).joinToString("") { "%02x".format(it) }

    /** 按码位比（Python 排字符串的办法）。 */
    private fun cpCompare(a: String, b: String): Int {
        val x = a.codePoints().toArray()
        val y = b.codePoints().toArray()
        for (i in 0 until minOf(x.size, y.size)) if (x[i] != y[i]) return x[i].compareTo(y[i])
        return x.size.compareTo(y.size)
    }

    /** 模型的输出 → {ok, action（照 json.dumps 写）}。 */
    fun parse(text: String): JsonObject = try {
        val a = Actions.parseAction(text)
        JsonObject(mapOf("ok" to JsonPrimitive(true), "action" to JsonPrimitive(PyJson.dumps(a))))
    } catch (e: ActionError) {
        JsonObject(mapOf("ok" to JsonPrimitive(false), "error" to JsonPrimitive(e.message ?: "")))
    }

    /** 一步：控件树 + 动作 → 闸门、回车、认不认得出、付款判断、点在哪、黑屏页、按字对准，加上控件列表和页面指纹（md5）。 */
    fun gate(case: JsonObject, xml: String, dev: L2Device): JsonObject {
        val w = dev.width
        val h = dev.height
        val screen = Screen(xml, w, h)
        @Suppress("UNCHECKED_CAST")
        val action = case.getValue("action").py() as Map<String, Any?>
        val pkg = (case["package"] as? JsonPrimitive)?.content ?: ""
        val a = action["action"]
        val want = linkedMapOf<String, JsonElement>("check" to pair(Safety.check(action, screen, w, h)))
        if (a == "type") {
            val (adj, note) = Safety.adjust(action, pkg, screen)
            want["adjust"] = JsonArray(listOf(JsonPrimitive(adj["enter"] == true), s(note)))
        }
        if (a == "click" || a == "long_press") {
            want["unverifiable"] = JsonPrimitive(Safety.unverifiable(action, screen, w, h))
            want["pay"] = JsonPrimitive(Safety.needsPayCheck(action, screen, w, h))
            want["tap"] = Safety.tapPoint(action, screen, w, h)?.let { t -> JsonArray(t.map { JsonPrimitive(it) }) } ?: JsonNull
            want["target"] = s(Safety.target(action, screen, w, h)?.label())
        }
        want["secure"] = pair(Safety.securePage(screen))
        val (act, snap) = Retarget.apply(action, screen, dev)
        want["retarget"] = JsonArray(listOf(JsonPrimitive(PyJson.dumps(act)), s(snap?.let { PyJson.dumps(it) })))
        val fp = screen.fingerprint().sortedWith { x, y -> cpCompare(x.first, y.first).let { if (it != 0) it else cpCompare(x.second, y.second) } }
        return JsonObject(linkedMapOf("describe" to JsonPrimitive(md5(screen.describe())),
            "fingerprint" to JsonPrimitive(md5(PyJson.dumps(fp.map { listOf(it.first, it.second) }))), "want" to JsonObject(want)))
    }

    private fun history(e: JsonElement?): List<Pair<Map<String, Any?>?, String>> = (e ?: JsonNull).py().asList().map { x ->
        val p = x.asList()
        @Suppress("UNCHECKED_CAST")
        (p[0] as Map<String, Any?>?) to (p[1] as String)
    }

    private fun strs(e: JsonElement?): List<String>? = (e?.py() as List<*>?)?.map { it as String }

    /** 提示词：回 {system?, text}。readXml 照路径读控件树；data 是 L0 的数据（列能用的技能）。 */
    fun prompt(case: JsonObject, data: L0Data?, w: Int, h: Int, readXml: (String) -> String): JsonObject {
        val c = case.py().asMap()
        val png = byteArrayOf(1)
        return when (c["kind"]) {
            "build" -> {
                val now = ZonedDateTime.parse(c["now"] as String)
                val screen = (c["xml"] as String?)?.let { Screen(readXml(it), w, h) }
                val skills = (c["skills_xml"] as String?)?.let { Skills.usable(data!!, c["skills_pkg"] as String, Sel.parse(readXml(it)), w, h) }
                val ctx = Prompts.context(now, strs(case["apps"]), strs(case["financial"]))
                val m = Prompts.build(c["goal"] as String, history(case["history"]), screen, if (c["png"] == true) png else null, c["mode"] as String,
                    note = c["note"] as String?, context = ctx, skills = skills)
                JsonObject(mapOf("system" to JsonPrimitive(m[0].text), "text" to JsonPrimitive(m[1].text)))
            }
            "verify" -> JsonObject(mapOf("text" to JsonPrimitive(Prompts.buildVerify(c["goal"] as String, history(case["history"]), png,
                c["message"] as String, ZonedDateTime.parse(c["now"] as String))[0].text)))
            "verify_order" -> JsonObject(mapOf("text" to JsonPrimitive(Prompts.buildVerifyOrder(c["goal"] as String, png)[0].text)))
            "pay_check" -> JsonObject(mapOf("text" to JsonPrimitive(Prompts.buildPayCheck(png, c["marked"] == true)[0].text)))
            else -> throw IllegalArgumentException("不认得的提示词：${c["kind"]}")
        }
    }

    /** 比两份结果（数允许差 1e-9）。回不一样的那几项。 */
    fun diff(want: JsonElement, got: JsonElement, path: String = ""): List<String> = when {
        want is JsonObject && got is JsonObject -> (want.keys + got.keys).distinct().flatMap { k ->
            diff(want[k] ?: JsonNull, got[k] ?: JsonNull, "$path.$k")
        }
        want is JsonArray && got is JsonArray ->
            if (want.size != got.size) listOf("$path：$want ≠ $got") else want.indices.flatMap { diff(want[it], got[it], "$path[$it]") }
        want is JsonPrimitive && got is JsonPrimitive && !want.isString && !got.isString && want !is JsonNull && got !is JsonNull &&
            want.content.toDoubleOrNull() != null && got.content.toDoubleOrNull() != null ->
            if (Math.abs(want.content.toDouble() - got.content.toDouble()) <= 1e-9) emptyList() else listOf("$path：$want ≠ $got")
        else -> if (want == got) emptyList() else listOf("$path：$want ≠ $got")
    }
}
