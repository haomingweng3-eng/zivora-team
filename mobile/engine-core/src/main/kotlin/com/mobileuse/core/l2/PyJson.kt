package com.mobileuse.core.l2

/**
 * 照 Python 的 json 模块读写 JSON（L2 循环搬进手机，11/3～11/6 那格）：
 * - rawDecode：照 json.JSONDecoder().raw_decode，从某个位置起读出一个完整的 JSON 值，后面还有别的字不管（模型常在 JSON 后面再说一句）；
 *   读出来的是 Python 那样的值：字典（LinkedHashMap，键按原来的先后，重复的键后面的算）、列表、字符串、整数（Int / Long）、小数（Double）、真假、空；
 * - dumps：照 json.dumps(x, ensure_ascii=False)（「已经做过的步骤」里的动作就这么写，给模型看的字要和电脑上一样）；
 *   sortKeys 照 sort_keys=True（循环里比两个动作是不是同一个）。
 */
object PyJson {
    class DecodeError(message: String) : Exception(message)

    /** 从 s 的第 start 个字起读一个 JSON 值，回 (值, 读到第几个字)。读不了抛 DecodeError（说法照 Python 的写）。 */
    fun rawDecode(s: String, start: Int = 0): Pair<Any?, Int> {
        val p = Parser(s)
        p.i = start
        val v = p.value()
        return v to p.i
    }

    private class Parser(val s: String) {
        var i = 0

        fun err(what: String): Nothing {
            val line = s.substring(0, minOf(i, s.length)).count { it == '\n' } + 1
            val col = i - s.lastIndexOf('\n', maxOf(i - 1, 0)).let { if (it < 0 || it >= i) -1 else it }
            throw DecodeError("$what: line $line column $col (char $i)")
        }

        private fun ws() {
            while (i < s.length && s[i] in " \t\n\r") i++
        }

        fun value(): Any? {
            if (i >= s.length) err("Expecting value")
            return when (val c = s[i]) {
                '{' -> obj()
                '[' -> arr()
                '"' -> str()
                't' -> lit("true", true)
                'f' -> lit("false", false)
                'n' -> lit("null", null)
                'N' -> lit("NaN", Double.NaN)
                'I' -> lit("Infinity", Double.POSITIVE_INFINITY)
                else -> if (c == '-' || c in '0'..'9') num() else err("Expecting value")
            }
        }

        private fun lit(word: String, v: Any?): Any? {
            if (!s.startsWith(word, i)) err("Expecting value")
            i += word.length
            return v
        }

        private fun num(): Any {
            val st = i
            if (s.startsWith("-Infinity", i)) {
                i += 9
                return Double.NEGATIVE_INFINITY
            }
            if (s[i] == '-') i++
            if (i >= s.length || s[i] !in '0'..'9') {
                i = st
                err("Expecting value")
            }
            if (s[i] == '0') i++ else while (i < s.length && s[i] in '0'..'9') i++
            var isFloat = false
            if (i + 1 < s.length && s[i] == '.' && s[i + 1] in '0'..'9') {
                isFloat = true
                i++
                while (i < s.length && s[i] in '0'..'9') i++
            }
            if (i < s.length && (s[i] == 'e' || s[i] == 'E')) {
                var j = i + 1
                if (j < s.length && (s[j] == '+' || s[j] == '-')) j++
                if (j < s.length && s[j] in '0'..'9') {
                    while (j < s.length && s[j] in '0'..'9') j++
                    isFloat = true
                    i = j
                }
            }
            val t = s.substring(st, i)
            if (isFloat) return t.toDouble()
            val l = t.toBigInteger()
            return when {
                l.bitLength() < 32 -> l.toInt()
                l.bitLength() < 64 -> l.toLong()
                else -> t.toDouble()
            }
        }

        private fun str(): String {
            val st = i
            i++
            val b = StringBuilder()
            while (true) {
                if (i >= s.length) {
                    i = st
                    err("Unterminated string starting at")
                }
                val c = s[i]
                when {
                    c == '"' -> {
                        i++
                        return b.toString()
                    }
                    c == '\\' -> {
                        if (i + 1 >= s.length) {
                            i = st
                            err("Unterminated string starting at")
                        }
                        val e = s[i + 1]
                        when (e) {
                            '"' -> b.append('"')
                            '\\' -> b.append('\\')
                            '/' -> b.append('/')
                            'b' -> b.append('\b')
                            'f' -> b.append('\u000c')
                            'n' -> b.append('\n')
                            'r' -> b.append('\r')
                            't' -> b.append('\t')
                            'u' -> {
                                val hex = s.substring(i + 2, minOf(i + 6, s.length))
                                if (hex.length != 4 || hex.any { it !in "0123456789abcdefABCDEF" }) {
                                    i += 1
                                    err("Invalid \\uXXXX escape")
                                }
                                b.append(hex.toInt(16).toChar())
                                i += 4
                            }
                            else -> {
                                i += 1
                                err("Invalid \\escape")
                            }
                        }
                        i += 2
                    }
                    c < ' ' -> err("Invalid control character at")
                    else -> {
                        b.append(c)
                        i++
                    }
                }
            }
        }

        private fun arr(): List<Any?> {
            i++
            val out = ArrayList<Any?>()
            ws()
            if (i < s.length && s[i] == ']') {
                i++
                return out
            }
            while (true) {
                ws()
                out.add(value())
                ws()
                if (i < s.length && s[i] == ']') {
                    i++
                    return out
                }
                if (i >= s.length || s[i] != ',') err("Expecting ',' delimiter")
                i++
            }
        }

        private fun obj(): Map<String, Any?> {
            i++
            val out = LinkedHashMap<String, Any?>()
            ws()
            if (i < s.length && s[i] == '}') {
                i++
                return out
            }
            while (true) {
                ws()
                if (i >= s.length || s[i] != '"') err("Expecting property name enclosed in double quotes")
                val k = str()
                ws()
                if (i >= s.length || s[i] != ':') err("Expecting ':' delimiter")
                i++
                ws()
                val v = value()
                out[k] = v   // 重复的键：值是后面的，位置照第一次出现的（和 Python 的 dict 一样）
                ws()
                if (i < s.length && s[i] == '}') {
                    i++
                    return out
                }
                if (i >= s.length || s[i] != ',') err("Expecting ',' delimiter")
                i++
            }
        }
    }

    /** json.dumps(v, ensure_ascii=False)：分隔照默认的「, 」「: 」；sortKeys 照 sort_keys=True。 */
    fun dumps(v: Any?, sortKeys: Boolean = false): String = StringBuilder().also { write(it, v, sortKeys) }.toString()

    private fun write(b: StringBuilder, v: Any?, sortKeys: Boolean) {
        when (v) {
            null -> b.append("null")
            true -> b.append("true")
            false -> b.append("false")
            is String -> quote(b, v)
            is Int, is Long -> b.append(v.toString())
            is Double -> b.append(floatRepr(v))
            is Float -> b.append(floatRepr(v.toDouble()))
            is Map<*, *> -> {
                b.append('{')
                val entries = v.entries.map { it.key.toString() to it.value }.let { e -> if (sortKeys) e.sortedBy { it.first } else e }
                entries.forEachIndexed { n, (k, x) ->
                    if (n > 0) b.append(", ")
                    quote(b, k)
                    b.append(": ")
                    write(b, x, sortKeys)
                }
                b.append('}')
            }
            is Iterable<*> -> {
                b.append('[')
                v.forEachIndexed { n, x ->
                    if (n > 0) b.append(", ")
                    write(b, x, sortKeys)
                }
                b.append(']')
            }
            is Array<*> -> write(b, v.toList(), sortKeys)
            is Pair<*, *> -> write(b, listOf(v.first, v.second), sortKeys)
            is Number -> b.append(v.toString())
            else -> quote(b, v.toString())
        }
    }

    private fun quote(b: StringBuilder, s: String) {
        b.append('"')
        for (c in s) {
            when (c) {
                '"' -> b.append("\\\"")
                '\\' -> b.append("\\\\")
                '\n' -> b.append("\\n")
                '\r' -> b.append("\\r")
                '\t' -> b.append("\\t")
                '\b' -> b.append("\\b")
                '\u000c' -> b.append("\\f")
                else -> if (c < ' ') b.append("\\u%04x".format(c.code)) else b.append(c)
            }
        }
        b.append('"')
    }

    /**
     * Python 的 repr(float)：最短能读回同一个数的写法，整的带「.0」，很大很小的用「1e-05」「1e+16」。
     * Java 的 Double.toString 在新的 JDK 上也是最短的，只是指数的写法不一样（「1.0E-5」），这里换成 Python 的。
     */
    fun floatRepr(d: Double): String {
        if (d.isNaN()) return "NaN"
        if (d.isInfinite()) return if (d > 0) "Infinity" else "-Infinity"
        if (d == 0.0) return if (1.0 / d < 0) "-0.0" else "0.0"
        val bd = java.math.BigDecimal(d.toString())
        val digits = bd.unscaledValue().abs().toString().trimEnd('0').ifEmpty { "0" }
        val exp = bd.precision() - bd.scale() - 1   // 科学计数法的指数：d = 0.ddd × 10^(exp+1)
        val sign = if (d < 0) "-" else ""
        return if (exp < -4 || exp >= 16) {
            val mant = if (digits.length == 1) digits else digits[0] + "." + digits.substring(1)
            sign + mant + "e" + (if (exp < 0) "-" else "+") + "%02d".format(Math.abs(exp))
        } else {
            val plain = bd.abs().stripTrailingZeros().toPlainString()
            sign + if ('.' in plain) plain else "$plain.0"
        }
    }

    /** Python 的 repr 写一列数（「坐标 [500, 300]」这种）：数照 repr，字符串加单引号。 */
    fun reprList(v: List<Any?>): String = v.joinToString(", ", "[", "]") { x ->
        when (x) {
            is Double -> floatRepr(x)
            is String -> "'$x'"
            null -> "None"
            true -> "True"
            false -> "False"
            else -> x.toString()
        }
    }
}
