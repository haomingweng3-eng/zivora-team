package com.mobileuse.core.l2

import com.mobileuse.core.l0.Py

/** 模型输出的不是合法动作（agent/actions.py 的 ActionError）。 */
class ActionError(message: String) : Exception(message)

/**
 * 动作格式（agent/actions.py 搬过来的）：从模型的输出里取出动作、按 agent/schema.json 校验、换算坐标。
 * schema.json 是动作格式唯一的定义；电脑上用 jsonschema 校验，这里照着那份手写了一遍（12 种动作、每种的字段和取值范围）。
 * 报错的说法照 jsonschema 的英文写（写进「已经做过的步骤」给模型看），逐句对照只比合法不合法和换算好的动作。
 */
object Actions {
    val ACTIONS = listOf("click", "long_press", "type", "scroll", "set_value", "back", "home", "open_app", "wait", "done", "handback", "skill")
    val DIRECTIONS = listOf("up", "down", "left", "right")
    val REASONS = listOf("payment", "verification", "permission", "login", "financial_app", "app_disallowed", "risk_warning", "irreversible",
        "stuck", "other")

    /** 从模型输出里取出第一个 JSON 对象；前后有别的文字、包在 ```json 代码块里都可以。 */
    fun extractJson(text: String): MutableMap<String, Any?> {
        val start = text.indexOf('{')
        if (start < 0) throw ActionError("输出里没有 JSON 对象")
        val obj = try {
            PyJson.rawDecode(text, start).first
        } catch (e: PyJson.DecodeError) {
            throw ActionError("JSON 解析失败：${e.message}")
        }
        @Suppress("UNCHECKED_CAST")
        return LinkedHashMap(obj as? Map<String, Any?> ?: throw ActionError("JSON 不是对象"))
    }

    private fun isInt(v: Any?) = v is Int || v is Long || (v is Double && v == Math.floor(v) && !v.isInfinite())
    private fun isNum(v: Any?) = v is Int || v is Long || v is Double
    private fun num(v: Any?): Double = (v as Number).toDouble()
    private fun r(v: Any?): String = when (v) {   // jsonschema 报错里的值照 Python 的 repr
        is String -> "'$v'"
        is Double -> PyJson.floatRepr(v)
        null -> "None"
        true -> "True"
        false -> "False"
        is List<*> -> v.joinToString(", ", "[", "]") { r(it) }
        is Map<*, *> -> v.entries.joinToString(", ", "{", "}") { "${r(it.key)}: ${r(it.value)}" }
        else -> v.toString()
    }

    private fun typeErr(v: Any?, t: String) = "${r(v)} is not of type '$t'"

    private fun checkElement(o: Map<String, Any?>, out: MutableList<String>) {
        if ("element" !in o) return
        val v = o["element"]
        if (!isInt(v) || v is Boolean) out.add(typeErr(v, "integer")) else if (num(v) < 0) out.add("${r(v)} is less than the minimum of 0")
    }

    private fun checkPoint(o: Map<String, Any?>, out: MutableList<String>) {
        if ("point" !in o) return
        val v = o["point"]
        if (v !is List<*>) {
            out.add(typeErr(v, "array"))
            return
        }
        for (x in v) {
            if (!isNum(x)) out.add(typeErr(x, "number"))
            else if (num(x) < 0) out.add("${r(x)} is less than the minimum of 0")
            else if (num(x) > 1000) out.add("${r(x)} is greater than the maximum of 1000")
        }
        if (v.size < 2) out.add("${r(v)} is too short") else if (v.size > 2) out.add("${r(v)} is too long")
    }

    private fun checkString(o: Map<String, Any?>, key: String, out: MutableList<String>, minLength: Int = 0) {
        if (key !in o) return
        val v = o[key]
        if (v !is String) out.add(typeErr(v, "string")) else if (v.codePointCount(0, v.length) < minLength) out.add("${r(v)} should be non-empty")
    }

    private fun checkBool(o: Map<String, Any?>, key: String, out: MutableList<String>) {
        if (key in o && o[key] !is Boolean) out.add(typeErr(o[key], "boolean"))
    }

    private fun required(o: Map<String, Any?>, keys: List<String>, out: MutableList<String>) {
        for (k in keys) if (k !in o) out.add("${r(k)} is a required property")
    }

    private fun oneTarget(o: Map<String, Any?>, out: MutableList<String>) {
        if (("element" in o) == ("point" in o)) out.add("element 和 point 要给一个，而且只能给一个")
    }

    /** 按 schema.json 校验一个动作，合法就原样回，不合法抛 ActionError。 */
    fun validate(o: Map<String, Any?>): Map<String, Any?> {
        val name = o["action"]
        if (name !is String || name !in ACTIONS) {
            throw ActionError("action 应为 ${ACTIONS.joinToString(" / ")} 之一，实际是 ${r(name)}")
        }
        val p = mutableListOf<String>()
        when (name) {
            "click", "long_press" -> {
                oneTarget(o, p); checkElement(o, p); checkPoint(o, p); checkString(o, "text", p)
            }
            "type" -> {
                required(o, listOf("text"), p); checkString(o, "text", p); checkElement(o, p); checkBool(o, "enter", p)
            }
            "scroll" -> {
                required(o, listOf("direction"), p)
                if ("direction" in o && o["direction"] !in DIRECTIONS) p.add("${r(o["direction"])} is not one of ${r(DIRECTIONS)}")
                checkElement(o, p); checkPoint(o, p)
            }
            "set_value" -> {
                required(o, listOf("value"), p)
                oneTarget(o, p); checkElement(o, p); checkPoint(o, p)
                val v = o["value"]
                if ("value" in o) {
                    if (v !is String) p.add(typeErr(v, "string")) else if (!DIGIT.matcher(v).find()) p.add("${r(v)} does not match '\\\\d'")
                }
            }
            "open_app" -> {
                required(o, listOf("app"), p); checkString(o, "app", p, minLength = 1)
            }
            "wait" -> if ("seconds" in o) {
                val v = o["seconds"]
                if (!isNum(v) || v is Boolean) p.add(typeErr(v, "number"))
                else if (num(v) <= 0) p.add("${r(v)} is less than or equal to the minimum of 0")
                else if (num(v) > 30) p.add("${r(v)} is greater than the maximum of 30")
            }
            "done" -> {
                checkBool(o, "success", p); checkString(o, "message", p)
            }
            "handback" -> {
                required(o, listOf("reason", "message"), p)
                if ("reason" in o && o["reason"] !in REASONS) p.add("${r(o["reason"])} is not one of ${r(REASONS)}")
                checkString(o, "message", p, minLength = 1)
            }
            "skill" -> {
                required(o, listOf("id"), p); checkString(o, "id", p, minLength = 1)
                for ((k, v) in o) if (k != "action" && k != "id" && v !is String) p.add(typeErr(v, "string"))
            }
        }
        if (p.isNotEmpty()) throw ActionError(p.joinToString("；"))
        return o
    }

    private val SWIPE_TO_SCROLL = mapOf("up" to "down", "down" to "up", "left" to "right", "right" to "left")

    private val DIGIT = Py.re("\\d")   // schema 里 value 的 pattern；\d 认全角数字（Python 的 re 认）

    private fun isPoint(p: Any?) = p is List<*> && p.size == 2 && p.all { isNum(it) && it !is Boolean }

    /**
     * 模型常用的别名换成 schema 里的写法（见 agent/actions.py 的 normalize）：swipe → scroll（方向反过来，带起点的留下当 point）；
     * set_value 的 value、点击长按的 text 写成数的换成字符串。
     */
    fun normalize(o: Map<String, Any?>): Map<String, Any?> {
        val a = o["action"]
        if (a == "set_value" && isNum(o["value"]) && o["value"] !is Boolean) return LinkedHashMap(o).also { it["value"] = pyIntStr(o["value"]) }
        if ((a == "click" || a == "long_press") && isNum(o["text"]) && o["text"] !is Boolean) {
            return LinkedHashMap(o).also { it["text"] = pyIntStr(o["text"]) }
        }
        if (a != "swipe") return o
        val start = listOf("point", "start_point", "start").firstNotNullOfOrNull { k -> o[k].takeIf { isPoint(it) } } as List<*>?
        val end = listOf("end_point", "end").firstNotNullOfOrNull { k -> o[k].takeIf { isPoint(it) } } as List<*>?
        var finger = o["direction"]
        if (finger !in SWIPE_TO_SCROLL && start != null && end != null) {
            val dx = num(end[0]) - num(start[0])
            val dy = num(end[1]) - num(start[1])
            finger = if (Math.abs(dy) >= Math.abs(dx)) (if (dy > 0) "down" else "up") else (if (dx > 0) "right" else "left")
        }
        if (finger !in SWIPE_TO_SCROLL) return o
        val out = linkedMapOf<String, Any?>("action" to "scroll", "direction" to SWIPE_TO_SCROLL[finger])
        if (start != null) out["point"] = start.map { v -> clamp(v) }
        return out
    }

    /** max(0, min(1000, v))：照 Python，数的类型不变（整数还是整数）。 */
    private fun clamp(v: Any?): Any? = when (v) {
        is Int -> v.coerceIn(0, 1000)
        is Long -> v.coerceIn(0, 1000)
        is Double -> if (v < 0) 0 else if (v > 1000) 1000 else v
        else -> v
    }

    /** str(int(x))。 */
    private fun pyIntStr(v: Any?): String = when (v) {
        is Double -> java.math.BigDecimal(v).toBigInteger().toString()
        else -> (v as Number).toLong().toString()
    }

    /** 模型输出的文字 → 合法的动作。 */
    fun parseAction(text: String): Map<String, Any?> = validate(normalize(extractJson(text)))

    /** 0～1000 的相对坐标 → 屏幕像素（照 Python 的 round，五成双）。 */
    fun toPixels(point: List<Any?>, width: Int, height: Int): Pair<Int, Int> {
        val x = num(point[0])
        val y = num(point[1])
        return minOf(width - 1, Py.round(x * width / 1000).toInt()) to minOf(height - 1, Py.round(y * height / 1000).toInt())
    }

    /** 屏幕像素 → 0～1000 的相对坐标。 */
    fun fromPixels(x: Double, y: Double, width: Int, height: Int): List<Any?> =
        listOf(Py.round(x * 1000 / width).toInt(), Py.round(y * 1000 / height).toInt())
}
