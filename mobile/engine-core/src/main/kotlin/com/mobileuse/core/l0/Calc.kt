package com.mobileuse.core.l0

import java.math.BigDecimal

/** 算数：「25乘4等于多少」「368的15%是多少」「一百二十加三十五」「100除以3」（agent/l0_general.py 的 calc_expr）。 */
object Calc {
    private val DIGITS = mapOf('零' to 0, '〇' to 0, '一' to 1, '二' to 2, '两' to 2, '三' to 3, '四' to 4, '五' to 5, '六' to 6,
        '七' to 7, '八' to 8, '九' to 9)
    private val UNITS = mapOf('十' to 10, '百' to 100, '千' to 1000)
    private const val CN_ALL = "零〇一二两三四五六七八九十百千万亿点"
    private val PLAIN = Py.re("\\d+(?:\\.\\d+)?")

    /** 中文或阿拉伯数字 → 数：「一万二千三百」「三点五」「2.5」「1,200」「两千」；认不出回 null。 */
    fun cnValue(s0: String): Double? {
        val s = s0.replace(",", "")
        if (Py.fullmatch(PLAIN, s) != null) return s.map { if (Character.isDigit(it)) ('0' + Character.digit(it, 10)) else it }
            .joinToString("").toDouble()
        if (s.isEmpty() || s.any { it !in CN_ALL }) return null
        if ('点' in s) {
            val whole = s.substringBefore('点')
            val frac = s.substringAfter('点')
            val w = if (whole.isNotEmpty()) cnValue(whole) else 0.0
            if (w == null || frac.isEmpty() || frac.any { it !in DIGITS }) return null
            return w + ("0." + frac.map { DIGITS.getValue(it) }.joinToString("")).toDouble()
        }
        var total = 0L
        var section = 0L
        var num = 0L
        for (c in s) {
            when {
                c in DIGITS -> num = DIGITS.getValue(c).toLong()
                c in UNITS -> {
                    section += (if (num == 0L) 1 else num) * UNITS.getValue(c)
                    num = 0
                }
                c == '万' -> {
                    total += (section + num) * 10000
                    section = 0
                    num = 0
                }
                c == '亿' -> {
                    total = (total + section + num) * 100000000
                    section = 0
                    num = 0
                }
            }
        }
        return (total + section + num).toDouble()
    }

    private const val NUM_TOKEN = "[\\d.,]+|[零〇一二两三四五六七八九十百千万亿点]+"
    private val OPS = listOf("加上" to "+", "减去" to "-", "乘以" to "*", "除以" to "/", "加" to "+", "减" to "-", "乘" to "*",
        "除" to "/", "+" to "+", "-" to "-", "*" to "*", "×" to "*", "x" to "*", "X" to "*", "÷" to "/", "/" to "/")
    private val HEAD = Py.re("^(?:算一下|计算一下|帮我算一下|帮我算下|帮我算|算算|算一算|算下|请问|算)")
    private val TAIL = Py.re("(?:等于多少|是多少|等于几|得多少|等于|是几|多少|得几)$")
    private val PERCENT = Py.re("(?P<a>$NUM_TOKEN)的(?:(?P<p>$NUM_TOKEN)%|百分之(?P<cp>$NUM_TOKEN))")
    private val SQUARE = Py.re("(?P<a>$NUM_TOKEN)的平方")
    private val TOKEN = Py.re(NUM_TOKEN)

    /** 认算数题：回 (说给用户听的算式, 结果)；不是算数、认不全的回 null。 */
    fun expr(t: String): Pair<String, Double>? {
        val (s1, head) = Py.subn(HEAD, t) { "" }
        val (s2, tail) = Py.subn(TAIL, s1) { "" }
        val s = Py.strip(s2)
        if (s.isEmpty() || (head == 0 && tail == 0)) return null   // 没有「算」「等于多少」这类话头话尾的不认（「一加15」是手机的名字）
        Py.fullmatch(PERCENT, s)?.let { m ->
            val a = cnValue(m.group("a"))
            val p = cnValue(m.group("p") ?: m.group("cp"))
            if (a == null || p == null) return null
            return "${fmt(a)} 的 ${fmt(p)}%" to a * p / 100
        }
        Py.fullmatch(SQUARE, s)?.let { m ->
            val a = cnValue(m.group("a"))
            if (a != null) return "${fmt(a)} 的平方" to a * a
        }
        val tokens = mutableListOf<Any>()
        var i = 0
        while (i < s.length) {
            if (s[i] == ' ') {
                i++
                continue
            }
            val num = TOKEN.matcher(s).region(i, s.length)
            if (num.lookingAt() && (tokens.isEmpty() || tokens.last() is String)) {
                tokens.add(cnValue(num.group()) ?: return null)
                i = num.end()
                continue
            }
            val op = OPS.firstOrNull { s.startsWith(it.first, i) && tokens.isNotEmpty() && tokens.last() !is String } ?: return null
            tokens.add(op.second)
            i += op.first.length
        }
        if (tokens.size < 3 || tokens.size % 2 == 0 || tokens.last() is String) return null
        val vals = mutableListOf(tokens[0] as Double)
        val ops = mutableListOf<String>()
        for (k in 1 until tokens.size step 2) {
            val op = tokens[k] as String
            val v = tokens[k + 1] as Double
            if (op == "*" || op == "/") {
                if (op == "/" && v == 0.0) return null
                vals[vals.size - 1] = if (op == "*") vals.last() * v else vals.last() / v
            } else {
                ops.add(op)
                vals.add(v)
            }
        }
        var total = vals[0]
        for ((op, v) in ops.zip(vals.drop(1))) total = if (op == "+") total + v else total - v
        val names = mapOf("+" to "加", "-" to "减", "*" to "乘", "/" to "除以")
        val said = tokens.joinToString("") { if (it is String) " ${names.getValue(it)} " else fmt(it as Double) }
        return Py.strip(said) to total
    }

    /** 数说给人听：整数不带小数点，不然最多 4 位小数、去掉末尾的 0。 */
    fun fmt(v: Double?): String {
        if (v == null) return ""
        if (Math.abs(v - Math.rint(v)) < 1e-9) return BigDecimal(Math.rint(v)).toBigInteger().toString()
        return Py.rstrip(Py.rstrip(Py.fixed(v, 4), "0"), ".")
    }
}
