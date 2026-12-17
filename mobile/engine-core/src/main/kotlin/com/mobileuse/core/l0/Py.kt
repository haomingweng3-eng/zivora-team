package com.mobileuse.core.l0

import java.math.BigDecimal
import java.math.RoundingMode
import java.util.regex.Matcher
import java.util.regex.Pattern

/**
 * 照 Python 的写法做事的几样（问答 171：说法表的逐句对照，电脑上、手机上各跑一遍，两边的正则不是同一套）。
 * L0 从 agent/ 下的 Python 搬过来（10/29～10/31 那格），数据文件（agent/l0data）里的正则是照 Python 的 re 写的，这里统一换成
 * java.util.regex 认的写法，再补上两边不一样的地方：
 * - 电脑上的 JVM 默认 \d \w \s 只认 ASCII，Python 认全部 Unicode：能加 UNICODE_CHARACTER_CLASS 就加；
 *   安卓的正则是 ICU 的，不认这个参数（0.5 那次整个服务崩了），但 ICU 的 \d \w \s 本来就认 Unicode，加不上就不加；
 * - 「.」和「$」只看 \n（UNIX_LINES），和 Python 一样；
 * - 命名组 (?P<名字>…) 写成 (?<名字>…)，(?P=名字) 写成 \k<名字>；
 * - 方括号里的「[」「&&」在 Java 里是套的类、取交集，Python 里只是字：转义掉；方括号里打头的「]」也转义。
 * 取整、保留几位小数照 Python 的 round（四舍六入五成双）。
 */
object Py {
    /** 编正则时加的参数（见上）。 */
    val FLAGS: Int = run {
        var f = 0
        for (flag in intArrayOf(Pattern.UNICODE_CHARACTER_CLASS, Pattern.UNIX_LINES)) {
            if (try {
                    Pattern.compile("\\w", flag)
                    true
                } catch (e: IllegalArgumentException) {
                    false
                }
            ) f = f or flag
        }
        f
    }

    private val cache = java.util.concurrent.ConcurrentHashMap<String, Pattern>()

    /** 照 Python 的写法编一个正则（编过的存着）。 */
    fun re(py: String, flags: Int = 0): Pattern =
        if (flags == 0) cache.getOrPut(py) { Pattern.compile(translate(py), FLAGS) } else Pattern.compile(translate(py), FLAGS or flags)

    /** Python re 的写法 → Java 的写法（见文件开头）。 */
    fun translate(py: String): String {
        val out = StringBuilder(py.length + 8)
        var i = 0
        var inClass = false
        var classStart = -1
        while (i < py.length) {
            val c = py[i]
            if (c == '\\' && i + 1 < py.length) {
                out.append(c).append(py[i + 1])
                i += 2
                continue
            }
            if (inClass) {
                when {
                    c == ']' && i != classStart -> {
                        inClass = false
                        out.append(c)
                    }
                    c == ']' -> out.append("\\]")
                    c == '[' -> out.append("\\[")
                    c == '&' && i + 1 < py.length && py[i + 1] == '&' -> {
                        out.append("&\\&")
                        i += 2
                        continue
                    }
                    else -> out.append(c)
                }
                i++
                continue
            }
            if (c == '[') {
                inClass = true
                out.append(c)
                i++
                if (i < py.length && py[i] == '^') {
                    out.append('^')
                    i++
                }
                classStart = i
                continue
            }
            if (py.startsWith("(?P<", i)) {
                out.append("(?<")
                i += 4
                continue
            }
            if (py.startsWith("(?P=", i)) {
                val j = py.indexOf(')', i)
                out.append("\\k<").append(py, i + 4, j).append('>')
                i = j + 1
                continue
            }
            out.append(c)
            i++
        }
        return out.toString()
    }

    /** re.escape：只在正则里有意思的字前面加反斜杠（汉字不动），和 Python 3.7 起一样。 */
    fun escape(s: String): String {
        val out = StringBuilder(s.length + 4)
        for (c in s) {
            if (c in SPECIAL) out.append('\\')
            out.append(c)
        }
        return out.toString()
    }

    private const val SPECIAL = "()[]{}?*+-|^$\\.&~# \t\n\r\u000b\u000c"

    fun fullmatch(p: Pattern, s: String): Matcher? = p.matcher(s).let { if (it.matches()) it else null }

    fun search(p: Pattern, s: String): Matcher? = p.matcher(s).let { if (it.find()) it else null }

    /** re.match：从开头对。 */
    fun match(p: Pattern, s: String): Matcher? = p.matcher(s).let { if (it.lookingAt()) it else null }

    fun search(py: String, s: String): Boolean = re(py).matcher(s).find()

    /** re.sub：repl 是 Python 的写法（\1、\g<名字>）。 */
    fun sub(p: Pattern, repl: String, s: String): String = subn(p, s) { expand(it, repl) }.first

    fun sub(py: String, repl: String, s: String): String = sub(re(py), repl, s)

    /** re.subn，换成什么由 f 给。回 (换完的, 换了几处)。 */
    fun subn(p: Pattern, s: String, f: (Matcher) -> String): Pair<String, Int> {
        val m = p.matcher(s)
        val out = StringBuilder()
        var last = 0
        var n = 0
        while (m.find()) {
            out.append(s, last, m.start()).append(f(m))
            last = m.end()
            n++
        }
        out.append(s, last, s.length)
        return out.toString() to n
    }

    /** Match.expand：\1～\99、\g<数或名字>、\\；别的转义照字面留着。 */
    fun expand(m: Matcher, repl: String): String {
        if ('\\' !in repl) return repl
        val out = StringBuilder()
        var i = 0
        while (i < repl.length) {
            val c = repl[i]
            if (c != '\\' || i + 1 >= repl.length) {
                out.append(c)
                i++
                continue
            }
            val d = repl[i + 1]
            when {
                d.isDigit() -> {
                    var j = i + 1
                    while (j < repl.length && j < i + 3 && repl[j].isDigit()) j++
                    out.append(m.group(repl.substring(i + 1, j).toInt()) ?: "")
                    i = j
                }
                d == 'g' && i + 2 < repl.length && repl[i + 2] == '<' -> {
                    val j = repl.indexOf('>', i)
                    val ref = repl.substring(i + 3, j)
                    out.append((if (ref.all { it.isDigit() }) m.group(ref.toInt()) else m.group(ref)) ?: "")
                    i = j + 1
                }
                d == '\\' -> {
                    out.append('\\')
                    i += 2
                }
                d == 'n' -> {
                    out.append('\n')
                    i += 2
                }
                d == 't' -> {
                    out.append('\t')
                    i += 2
                }
                else -> {
                    out.append(c).append(d)
                    i += 2
                }
            }
        }
        return out.toString()
    }

    /** str.strip()：去掉头尾的空白（Unicode 的）。 */
    fun strip(s: String): String = s.trim { isSpace(it) }

    /** str.strip(chars)。 */
    fun strip(s: String, chars: String): String = s.trim { it in chars }

    fun lstrip(s: String, chars: String): String = s.trimStart { it in chars }

    fun rstrip(s: String, chars: String): String = s.trimEnd { it in chars }

    /** str.isspace() 的一个字。 */
    fun isSpace(c: Char): Boolean = c.isWhitespace() || c in "\u001c\u001d\u001e\u001f\u0085"

    /** str.split()：按连着的空白切，不要空的。 */
    fun split(s: String): List<String> {
        val out = mutableListOf<String>()
        val cur = StringBuilder()
        for (c in s) {
            if (isSpace(c)) {
                if (cur.isNotEmpty()) {
                    out.add(cur.toString())
                    cur.setLength(0)
                }
            } else {
                cur.append(c)
            }
        }
        if (cur.isNotEmpty()) out.add(cur.toString())
        return out
    }

    /** " ".join(s.split())：空白并成一个空格，去掉头尾的。 */
    fun squash(s: String): String = split(s).joinToString(" ")

    /** str.isdigit()（只认 Unicode 的十进制数字，说法表里够用）。 */
    fun isDigits(s: String): Boolean = s.isNotEmpty() && s.all { Character.isDigit(it) }

    /** round(x)：四舍六入五成双。 */
    fun round(x: Double): Long = Math.rint(x).toLong()

    /** f"{x:.nf}"：照 Python 按二进制的真实值舍入（正好是一半时五成双）。 */
    fun fixed(x: Double, n: Int): String = BigDecimal(x).setScale(n, RoundingMode.HALF_EVEN).toPlainString()

    /** str(x)：Python 的写法（真假是 True / False，空是 None，整的小数带「.0」）。 */
    fun str(v: Any?): String = when (v) {
        null -> "None"
        true -> "True"
        false -> "False"
        is Double -> if (v == Math.floor(v) && !v.isInfinite() && Math.abs(v) < 1e16) "${v.toLong()}.0" else v.toString()
        is Float -> str(v.toDouble())
        else -> v.toString()
    }

    /** Python 里算「有」的值（bool(x)）。 */
    fun truthy(v: Any?): Boolean = when (v) {
        null -> false
        is Boolean -> v
        is Number -> v.toDouble() != 0.0
        is String -> v.isNotEmpty()
        is Collection<*> -> v.isNotEmpty()
        is Map<*, *> -> v.isNotEmpty()
        else -> true
    }
}
