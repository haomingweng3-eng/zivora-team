package com.mobileuse.core.l0

import java.time.LocalDate
import java.time.ZonedDateTime
import java.util.regex.Matcher
import java.util.regex.Pattern

/**
 * L0 的统一说法表（问答 130、135、137、139、140），照 agent/phrases.py 一句一句搬过来（10/29～10/31 那格）：
 * 每个技能怎么说写在 phrases.json（电脑上 agent/l0data/phrases.yaml 转的），词典和词类在 words.json，编成一个匹配器。
 * 规矩见 agent/phrases.py 的开头，这里不再抄一遍；两边改一边要改另一边，电脑上 experiments/l0/export_parity.py 导出的句子两边逐句比。
 * 正则照 Python 的写法存在数据里，编的时候经 Py.translate 换成 Java 认的写法；组名 Python 那边是 g3、g3_q1、g3_day，
 * Java 的组名不许有下划线，这里写成 g3、g3q1、g3xday。
 */
object Phrases {
    const val QUOTE_CHARS = "「」“”\"《》"
    private val QUOTED = Py.re("「[^」]*」|“[^”]*”|\\\"[^\\\"]*\\\"|《[^》]*》")
    const val PH = '\ue000'   // 占位的字：只有开放参数吃得下

    /** 开放参数：(不带引号时最少几个字, 最多几个字, 带引号时最多几个字)。 */
    val OPEN_TYPES: Map<String, Triple<Int, Int, Int>> = linkedMapOf(
        "kw" to Triple(1, 20, 30), "kwf" to Triple(1, 15, 30), "name" to Triple(1, 12, 20), "toggle" to Triple(2, 12, 15),
        "text" to Triple(1, 20, 40), "title" to Triple(1, 30, 30), "body" to Triple(1, 200, 200), "place" to Triple(2, 20, 20),
        "poi" to Triple(2, 10, 10), "item" to Triple(2, 10, 10), "label" to Triple(1, 10, 10), "tab" to Triple(1, 8, 8),
        "rest" to Triple(1, 60, 60),
    )

    // ================================================================ 规整（带对齐）

    /** 规整后的句子 s；start[i]、end[i] 是 s 的第 i 个字在原话 raw 里的 [起, 止)。 */
    class Canon(val raw: String) {
        var s: String = raw
        var start: IntArray = IntArray(raw.length) { it }
        var end: IntArray = IntArray(raw.length) { it + 1 }

        fun copy(): Canon = Canon(raw).also {
            it.s = s
            it.start = start.copyOf()
            it.end = end.copyOf()
        }

        /** 像 re.sub，但记着对齐；protect 时引号里的不动。 */
        fun sub(pat: Pattern, repl: String, protect: Boolean = true): Canon = subWith(pat, protect) { Py.expand(it, repl) }

        fun sub(py: String, repl: String, protect: Boolean = true): Canon = sub(Py.re(py), repl, protect)

        fun subWith(pat: Pattern, protect: Boolean = true, repl: (Matcher) -> String): Canon {
            val quoted = mutableListOf<IntArray>()
            if (protect) {
                val q = QUOTED.matcher(s)
                while (q.find()) quoted.add(intArrayOf(q.start(), q.end()))
            }
            val m = pat.matcher(s)
            val out = StringBuilder()
            val ns = ArrayList<Int>(s.length)
            val ne = ArrayList<Int>(s.length)
            var last = 0
            while (m.find()) {
                val a = m.start()
                val b = m.end()
                if (a == b || quoted.any { it[0] < b && a < it[1] }) continue
                out.append(s, last, a)
                for (k in last until a) {
                    ns.add(start[k]); ne.add(end[k])
                }
                val r = repl(m)
                if (r.isNotEmpty()) {
                    val w0 = start[a]
                    val w1 = end[b - 1]
                    out.append(r)
                    repeat(r.length) { ns.add(w0); ne.add(w1) }
                }
                last = b
            }
            out.append(s, last, s.length)
            for (k in last until s.length) {
                ns.add(start[k]); ne.add(end[k])
            }
            s = out.toString()
            start = ns.toIntArray()
            end = ne.toIntArray()
            return this
        }

        /** 规整后 [i, j) 这一段在原话里是哪几个字。 */
        fun rawOf(i: Int, j: Int): String = if (i >= j) "" else raw.substring(start[i], end[j - 1])

        /** 原话里规整后最后一个字后面的那一截（剥掉的话尾）。 */
        fun afterEnd(): String = if (s.isNotEmpty()) raw.substring(end[s.length - 1]) else raw
    }

    class Said(val variants: List<Canon>, val question: Boolean) {
        val s: String get() = variants.lastOrNull()?.s ?: ""
    }

    // ================================================================ 词典、词类

    class Words(data: Map<String, Any?>, cities: Collection<String>) {
        val fill: List<String> = data["fill"].strList()
        val fillOpen: List<String> = data["fill_open"].strList()
        val classes: Map<String, List<String>> = data["classes"].asMap().mapValues { it.value.strList() }
        val dicts: Map<String, Map<String, String>> = LinkedHashMap<String, Map<String, String>>().also { d ->
            for ((name, v) in data["dicts"].asMap()) d[name] = dict(v)
            d["city"] = LinkedHashMap<String, String>().also { m -> for (c in cities) m[c] = c }
        }
        val types: Map<String, String> = data["types"].asMap().mapValues { Py.str(it.value) }
        private val cn = data["canon"].asMap()
        val canonSubs: List<Pair<Pattern, String>> = cn["replace"].asList().map { val p = it.asList(); Py.re(Py.str(p[0])) to Py.str(p[1]) }
        val redup: Pattern = Py.re(Py.str(cn["redup"]))
        val reasons: Pattern = Py.re(Py.str(cn["reasons"]))
        val head: Pattern = Py.re(Py.str(cn["head"]))
        val tail: Pattern = Py.re(Py.str(cn["tail"]))
        val question: Pattern = Py.re(Py.str(cn["question"]))
        val request: Pattern = Py.re(Py.str(cn["request"]))
        val reject: Map<String, Pattern> = data["reject"].asMap().mapValues { Py.re(Py.str(it.value)) }
        val appAlias: Map<String, String> = data["app_alias"].asMap().mapValues { Py.str(it.value) }
        val bagFill: List<String> = data["bag_fill"].strList()
        val glueOk: Set<String> = data["glue_ok"].strList().toSet()

        companion object {
            /** 词典 → {说法: 值}。写成 {值: [说法……]} 或 [说法……]（值就是说法本身）。 */
            fun dict(d: Any?): Map<String, String> {
                val out = LinkedHashMap<String, String>()
                if (d is List<*>) {
                    for (w in d) out[Py.str(w)] = Py.str(w)
                } else {
                    for ((value, ws) in d.asMap()) {
                        for (w in if (ws is List<*>) ws else listOf(ws)) out[Py.str(w)] = value
                    }
                }
                return out
            }

            /** 几个词 → 正则的几选一，长的在前。 */
            fun alt(ws: Collection<String>): String =
                LinkedHashSet(ws).sortedByDescending { it.length }.joinToString("|") { Py.escape(it) }
        }
    }

    /** 规整一句话：variants 是 [留着话头的, 剥掉话头的] 两份（一样时一份）。 */
    fun canon(text: String?, w: Words): Said {
        val raw = text ?: ""
        var c = Canon(raw)
        c.sub("[ 　\\t\\r\\n]", " ", protect = false)
        c.sub(" {2,}", " ", protect = false)
        c.sub("(?<![A-Za-z]) | (?![A-Za-z])", "")
        for ((a, b) in listOf("：" to ":", "（" to "(", "）" to ")", "％" to "%", "＋" to "+", "－" to "-")) {
            c.sub(Py.escape(a), b, protect = false)
        }
        c.sub("[，。；！？、~～…·]+|(?<!\\d)[,.]+|[,.]+(?!\\d)|[;!?]+", ",")
        c.sub(",{2,}", ",")
        for ((pat, rep) in w.canonSubs) c.sub(pat, rep)
        c.sub(w.redup, "\\1")
        val keep = c.copy()
        c.sub(w.reasons, "")
        if (Py.strip(c.s, ",").isEmpty()) c = keep
        c.sub(",{2,}", ",")
        repeat(3) {
            c.sub("^,+|,+$", "")
            c.sub(w.tail, "")
        }
        c.sub("^,+|,+$", "")
        val variants = mutableListOf(c)
        val h = c.copy()
        repeat(3) {
            h.sub(w.head, "")
            h.sub("^,+", "")
            h.sub(w.tail, "")
            h.sub(",+$", "")
        }
        if (h.s != c.s && h.s.isNotEmpty()) variants.add(h)
        val r = Py.strip(raw)
        val q = Py.search(w.question, r) != null && Py.search(w.request, r) == null
        return Said(variants, q)
    }

    // ================================================================ 模板 → 正则

    class Slot(val group: String, val name: String, val type: String, val subs: List<String> = emptyList())

    class Pat(val source: String, var regex: Pattern, val slots: List<Slot>)

    private val LITERAL = Py.re("(?:\\\\.|[^\\\\()\\[\\]{}|?*+.^$])*")
    private val UNESCAPE = Py.re("\\\\(.)")
    private val SUBGROUP = Py.re("\\(\\?P<(\\w+)>")

    class Compiler(val w: Words, val apps: Map<String, String> = emptyMap()) {
        private var n = 0
        private val fill = "(?:${Words.alt(w.fill)}|,)*"
        private val fillOpen = "(?:${Words.alt(w.fillOpen)}|,)*"
        private var slots = mutableListOf<Slot>()
        private var src = ""
        private var pos = 0

        fun compile(source: String): Pat {
            slots = mutableListOf()
            src = source
            pos = 0
            val body = alts("")
            if (pos != src.length) throw IllegalArgumentException("模板写错了（第 $pos 个字）：$src")
            return Pat(source, Pattern.compile(body, Py.FLAGS), slots.toList())
        }

        private fun typeOf(spec: String): String = if (':' in spec) spec.substringAfter(':') else spec

        private fun alts(end: String): String {
            val list = mutableListOf(seq("$end|"))
            while (pos < src.length && src[pos] == '|') {
                pos++
                list.add(seq("$end|"))
            }
            // 几个都是字面的词时，长的先试（问答 163）
            if (list.size > 1 && list.all { Py.fullmatch(LITERAL, it) != null }) {
                return list.sortedByDescending { Py.sub(UNESCAPE, "\\1", it).length }.joinToString("|")
            }
            return list.joinToString("|")
        }

        /** 模板第 i 个字（空格）往前、往后跳过 [..] 和空格，挨着的是不是开放参数。 */
        private fun nearOpen(i: Int): Boolean {
            var j = i - 1
            while (j >= 0 && (src[j] == ' ' || src[j] == ']')) {
                if (src[j] == ']') {
                    var depth = 0
                    while (j >= 0) {
                        depth += when (src[j]) {
                            ']' -> 1
                            '[' -> -1
                            else -> 0
                        }
                        j--
                        if (depth == 0) break
                    }
                } else {
                    j--
                }
            }
            if (j >= 0 && src[j] == '}') {
                val k = src.lastIndexOf('{', j - 1)
                if (typeOf(src.substring(k + 1, j)) in OPEN_TYPES) return true
            }
            j = i + 1
            while (j < src.length && (src[j] == ' ' || src[j] == '[')) j++
            if (j < src.length && src[j] == '{') {
                val k = src.indexOf('}', j)
                if (typeOf(src.substring(j + 1, k)) in OPEN_TYPES) return true
            }
            return false
        }

        private fun seq(stop: String): String {
            val parts = StringBuilder()
            while (pos < src.length && src[pos] !in stop) {
                val ch = src[pos]
                when (ch) {
                    '(', '[' -> {
                        val close = if (ch == '(') ')' else ']'
                        pos++
                        val inner = alts(close.toString())
                        if (pos >= src.length || src[pos] != close) throw IllegalArgumentException("括号没配对：$src")
                        pos++
                        parts.append("(?:").append(inner).append(")").append(if (ch == '[') "?" else "")
                    }
                    '{' -> {
                        val j = src.indexOf('}', pos)
                        parts.append(slot(src.substring(pos + 1, j)))
                        pos = j + 1
                    }
                    '<' -> {
                        val j = src.indexOf('>', pos)
                        val name = src.substring(pos + 1, j)
                        val words = w.classes[name] ?: throw IllegalArgumentException("没有这个词类 <$name>：$src")
                        parts.append("(?:").append(Words.alt(words)).append(")")
                        pos = j + 1
                    }
                    ' ' -> {
                        val near = nearOpen(pos)
                        while (pos < src.length && src[pos] == ' ') pos++
                        parts.append(if (near) fillOpen else fill)
                    }
                    else -> {
                        parts.append(Py.escape(ch.toString()))
                        pos++
                    }
                }
            }
            return parts.toString()
        }

        private fun slot(spec: String): String {
            val name = spec.substringBefore(':')
            val typ = if (':' in spec) spec.substringAfter(':') else name
            n++
            val g = "g$n"
            if (typ == "app") {
                slots.add(Slot(g, name, typ))
                val names = apps.keys.map { Py.sub("\\s+", "", it) } + w.appAlias.filter { it.value in apps }.keys
                if (names.isEmpty()) return "(?!)"
                return "(?<$g>(?i:${Words.alt(names)}))"
            }
            w.dicts[typ]?.let {
                slots.add(Slot(g, name, typ))
                return "(?<$g>${Words.alt(it.keys)})"
            }
            w.types[typ]?.let { t ->
                val subs = mutableListOf<String>()
                var body = t.replace("{NUM}", L0Time.NUM)
                body = Py.subn(SUBGROUP, body) { m -> subs.add(m.group(1)); "(?P<${g}x${m.group(1)}>" }.first
                slots.add(Slot(g, name, typ, subs))
                return "(?<$g>${Py.translate(body)})"
            }
            slots.add(Slot(g, name, typ))
            if (typ == "rest") {
                val (lo, hi, _) = OPEN_TYPES.getValue(typ)
                return "(?<$g>.{$lo,$hi})"
            }
            OPEN_TYPES[typ]?.let { (lo, hi, qhi) ->
                return "(?:「(?<${g}q1>[^」]{1,$qhi})」|“(?<${g}q2>[^”]{1,$qhi})”|\"(?<${g}q3>[^\"]{1,$qhi})\"" +
                    "|《(?<${g}q4>[^》]{1,$qhi})》|(?<$g>[^,$QUOTE_CHARS]{$lo,$hi}?))"
            }
            throw IllegalArgumentException("没有这种参数 {$spec}")
        }
    }

    // ================================================================ 表

    class Entry(
        val skill: String,
        val say: List<String> = emptyList(),
        val set: Map<String, Any?> = emptyMap(),
        val rank: Int = 0,
        val post: String = "",
        val kind: String = "command",
        val needs: String = "",
        val tail: String = "",
        val id: String = "",
        val bag: Map<String, Any?>? = null,
    ) {
        var patterns: List<Pat> = emptyList()
        var bagc: BagSpec? = null
    }

    class Table(val entries: List<Entry>, val w: Words, val apps: Map<String, String>) {
        init {
            val comp = Compiler(w, apps)
            val tail = "(?:,?(?:${Words.alt(w.classes.getValue("tell"))}))?"
            for (e in entries) {
                e.patterns = e.say.map { src ->
                    val p = comp.compile(src)
                    if (e.tail == "tell") p.regex = Pattern.compile("(?:${p.regex.pattern()})$tail", Py.FLAGS)
                    p
                }
                e.bagc = e.bag?.let { compileBag(it, w, apps, e.tail == "tell") }
            }
        }
    }

    // ---------------------------------------------------------------- 不管顺序的写法（bag）

    class BagSpec(
        val need: List<Pair<String?, Map<String, String?>>>,
        val opt: List<Pair<String?, Map<String, String?>>>,
        val allow: Set<String>,
        val deny: Set<String>,
        val asking: Set<String>,
        val vocab: Map<Char, List<String>>,
        val source: String,
    )

    /** 「<类>|{词典}|字面」按顶层的 | 拆开（<>、{} 里面的不拆）。 */
    private fun splitAlt(spec: String): List<String> {
        val parts = mutableListOf<String>()
        var depth = 0
        val cur = StringBuilder()
        for (ch in spec) {
            if (ch == '<' || ch == '{') depth++ else if (ch == '>' || ch == '}') depth--
            if (ch == '|' && depth == 0) {
                parts.add(cur.toString())
                cur.setLength(0)
            } else {
                cur.append(ch)
            }
        }
        parts.add(cur.toString())
        return parts.map { Py.strip(it) }.filter { it.isNotEmpty() }
    }

    /** → (参数名或 null, {说法: 值或 null})。词类、字面的值是 null；词典的值照词典。 */
    private fun bagWords(spec: String?, w: Words, apps: Map<String, String>): Pair<String?, Map<String, String?>> {
        var slot: String? = null
        val out = LinkedHashMap<String, String?>()
        for (part in splitAlt(spec ?: "")) {
            if (part.startsWith("<") && part.endsWith(">")) {
                val name = part.substring(1, part.length - 1)
                val ws = w.classes[name] ?: throw IllegalArgumentException("没有这个词类 $part")
                for (x in ws) if (x !in out) out[x] = null
            } else if (part.startsWith("{") && part.endsWith("}")) {
                val inner = part.substring(1, part.length - 1)
                val name = inner.substringBefore(':')
                val typ = if (':' in inner) inner.substringAfter(':') else name
                val d: Map<String, String> = if (typ == "app") {
                    LinkedHashMap<String, String>().also { m ->
                        for (a in apps.keys) m[Py.sub("\\s+", "", a)] = a
                        for ((a, label) in w.appAlias) if (label in apps) m[a] = label
                    }
                } else {
                    w.dicts[typ] ?: throw IllegalArgumentException("bag 里只能用词典参数：$part")
                }
                slot = name
                out.putAll(d)
            } else {
                out[part] = null
            }
        }
        return slot to out
    }

    private fun specOf(v: Any?): String? = v?.let { Py.str(it) }

    private fun compileBag(b: Map<String, Any?>, w: Words, apps: Map<String, String>, tell: Boolean): BagSpec {
        val need = b["need"].asList().map { bagWords(specOf(it), w, apps) }
        val opt = b["opt"].asList().map { bagWords(specOf(it), w, apps) }
        val allow = LinkedHashSet(bagWords(specOf(b["allow"]) ?: "", w, apps).second.keys).apply { addAll(w.bagFill) }
        if (tell) allow.addAll(w.classes.getValue("tell"))
        val deny = bagWords(specOf(b["deny"]) ?: "", w, apps).second.keys
        val asking = bagWords(specOf(b["asking"]) ?: "", w, apps).second.keys
        val words = LinkedHashSet<String>()
        need.forEach { words.addAll(it.second.keys) }
        opt.forEach { words.addAll(it.second.keys) }
        words.addAll(allow); words.addAll(deny); words.addAll(asking); words.add(",")
        val vocab = LinkedHashMap<Char, MutableList<String>>()
        for (x in words.sortedByDescending { it.length }) vocab.getOrPut(x[0]) { mutableListOf() }.add(x)
        val src = Py.squash("need=" + pyRepr(b["need"])) + (if (b["opt"] != null && Py.truthy(b["opt"])) " opt=" + pyRepr(b["opt"]) else "")
        return BagSpec(need, opt, allow, deny.toSet(), asking.toSet(), vocab, src)
    }

    /** 把句子切成词表里的词，整句都要切得开；每个位置先试长的词。切不开回 null。 */
    private fun segment(s: String, vocab: Map<Char, List<String>>): List<String>? {
        val n = s.length
        val best = arrayOfNulls<List<String>>(n + 1)
        best[n] = emptyList()
        for (i in n - 1 downTo 0) {
            for (x in vocab[s[i]] ?: continue) {
                if (s.startsWith(x, i) && best[i + x.length] != null) {
                    best[i] = listOf(x) + best[i + x.length]!!
                    break
                }
            }
        }
        return best[0]
    }

    private fun matchBag(e: Entry, said: Said, w: Words, ctx: Ctx, res: Result): Hit? {
        val b = e.bagc!!
        val needWords = b.need.flatMap { it.second.keys }.toSet()
        val optWords = b.opt.flatMap { it.second.keys }.toSet()
        for (c in said.variants) {
            val toks = (segment(c.s, b.vocab) ?: continue).filter { it != "," }
            if (toks.any { it in b.deny && it !in needWords }) continue
            if (toks.any { it !in needWords && it !in optWords && it !in b.allow && it !in b.asking }) continue
            val slots = LinkedHashMap<String, Any?>()
            var ok = true
            for ((group, x) in b.need.map { "need" to it } + b.opt.map { "opt" to it }) {
                val (slot, d) = x
                val got = toks.filter { it in d }
                if (got.isEmpty()) {
                    if (group == "need") {
                        ok = false
                        break
                    }
                    continue
                }
                if (slot != null) {
                    val values = got.map { d[it] }.toSet()
                    if (values.size != 1) {
                        ok = false
                        break
                    }
                    slots[slot] = values.first()
                    slots[slot + "_said"] = got[0]
                }
            }
            if (!ok) continue
            if (b.asking.isNotEmpty() && !said.question && toks.none { it in b.asking }) continue
            val merged = LinkedHashMap<String, Any?>(e.set).apply { putAll(slots) }
            val (out, why) = post(e.post.ifEmpty { "strip" }, merged, ctx, c, w)
            if (out == null) {
                res.rejected.add(Triple(e.id.ifEmpty { e.skill }, "bag", why ?: ""))
                continue
            }
            return Hit(e, out, "bag " + b.source)
        }
        return null
    }

    /** phrases.json 里的技能，加上 skills/ 里各 App 技能的 say（技能 id 放进参数 id）。 */
    fun loadEntries(phrases: List<Any?>, skills: List<Map<String, Any?>>): List<Entry> {
        val out = mutableListOf<Entry>()
        for (x in phrases) {
            val e = x.asMap()
            out.add(Entry(skill = Py.str(e["skill"]), say = e["say"].strList(), set = e["set"].asMap(),
                rank = (e["rank"] as Number?)?.toInt() ?: 0, post = e["post"]?.let { Py.str(it) } ?: "",
                kind = e["kind"]?.let { Py.str(it) } ?: "command", needs = e["needs"]?.let { Py.str(it) } ?: "",
                tail = e["tail"]?.let { Py.str(it) } ?: "", id = e["id"]?.let { Py.str(it) } ?: "",
                bag = e["bag"]?.asMap()))
        }
        for (sk in skills) {
            val say = sk["say"].strList()
            if (say.isEmpty()) continue
            val needs = when {
                Py.truthy(sk["fg"]) -> "fg:${Py.str(sk["app"])}"
                "{app" in say.joinToString(" ") -> "apps"
                else -> ""
            }
            out.add(Entry(skill = "skill", say = say, set = linkedMapOf("id" to sk["id"]), rank = (sk["rank"] as Number?)?.toInt() ?: 5,
                post = sk["post"]?.let { Py.str(it) } ?: "strip", kind = sk["kind"]?.let { Py.str(it) } ?: "command",
                tail = sk["tail"]?.let { Py.str(it) } ?: "", needs = needs, id = Py.str(sk["id"])))
        }
        return out
    }

    // ================================================================ 认

    class Hit(val entry: Entry, val slots: Map<String, Any?>, val template: String)

    class Near(val skill: String, val slot: String, val said: String, val word: String, val why: String, val template: String)

    class Result(var canon: String = "", var question: Boolean = false) {
        var plan: Plan? = null
        val hits = mutableListOf<Hit>()
        val rejected = mutableListOf<Triple<String, String, String>>()
        var ambiguous = false
        var near: List<Near> = emptyList()
    }

    /** 会话那边给说法表看的：刚念过的列表、前台是哪个 App。 */
    interface SessionView {
        val lastList: List<Any?>?
        fun foreground(): String?
    }

    class Ctx(val now: ZonedDateTime?, val apps: Map<String, String>, val session: SessionView?, val inSession: Boolean) {
        private var fg: String? = null
        private var asked = false

        /** 前台是哪个 App（技能写了 fg 的才问，一句话只问一次；没有会话、读不到回 null）。 */
        fun foreground(): String? {
            if (!asked) {
                asked = true
                fg = try {
                    session?.foreground()
                } catch (e: Exception) {
                    null
                }
            }
            return fg
        }
    }

    /** 说法表的数据：表（按 App 清单分别编一次）、词、拼音。 */
    class Data(val phrases: List<Any?>, val skills: List<Map<String, Any?>>, wordsData: Map<String, Any?>, cities: Collection<String>,
               val pinyin: Pinyin?) {
        val words = Words(wordsData, cities)
        private val tables = LinkedHashMap<Map<String, String>, Table>()

        @Synchronized
        fun table(apps: Map<String, String>): Table {
            val key = apps.toSortedMap()
            tables[key]?.let { return it }
            if (tables.size > 8) tables.clear()
            return Table(loadEntries(phrases, skills), words, apps).also { tables[key] = it }
        }

        internal val loose = java.util.concurrent.ConcurrentHashMap<String, Pattern?>()
        internal val singles: Pair<Set<String>, Map<Char, List<String>>> by lazy {
            val ws = words.classes.values.flatten().toSet()
            val multi = LinkedHashMap<Char, MutableList<String>>()
            for (x in ws) if (x.length > 1) multi.getOrPut(x[0]) { mutableListOf() }.add(x)
            (ws.filter { it.length == 1 }.toSet() - words.glueOk) to multi
        }
    }

    lateinit var data: Data

    /**
     * 认一句话：回 Result；plan 是认出来的（by 是 table），认不出、说不准是 null。
     * inSession 是 Python 那边「session 不是 None」（会话里才认「再说一遍」「停」）；session 给刚念过的列表、前台。
     */
    fun recognize(text: String?, now: ZonedDateTime?, apps: Map<String, String>?, session: SessionView?, inSession: Boolean,
                  wantNear: Boolean = true, d: Data = data): Result {
        val t = d.table(apps ?: emptyMap())
        val said = canon(text, t.w)
        val res = Result(said.s, said.question)
        if (said.s.isEmpty()) return res
        val ctx = Ctx(now, apps ?: emptyMap(), session, inSession)
        for (e in t.entries) {
            if (!kindOk(e, said) || !ctxOk(e, ctx)) continue
            matchEntry(e, said, t.w, ctx, res, d)?.let { res.hits.add(it) }
        }
        if (res.hits.isNotEmpty()) {
            val top = res.hits.maxOf { it.entry.rank }
            val best = res.hits.filter { it.entry.rank == top }
            if (best.map { key(it) }.toSet().size == 1) {
                val h = best[0]
                val slots = LinkedHashMap(h.slots)
                val rest = slots.remove("rest") as String? ?: ""
                res.plan = Plan(h.entry.skill, slots, rest = rest, by = "table")
            } else {
                res.ambiguous = true
            }
        } else if (wantNear) {
            res.near = near(said, t, ctx, d)
        }
        return res
    }

    private fun matchEntry(e: Entry, said: Said, w: Words, ctx: Ctx, res: Result, d: Data): Hit? {
        if (e.bagc != null) return matchBag(e, said, w, ctx, res)
        for (p in e.patterns) {
            for (c in said.variants) {
                val m0 = Py.fullmatch(p.regex, c.s) ?: continue
                val (m, why0) = resplit(m0, p, c.s, d)
                if (m == null) {
                    res.rejected.add(Triple(e.id.ifEmpty { e.skill }, p.source, why0))
                    continue
                }
                var (slots, why) = extract(m, p, c, w, ctx)
                if (slots != null) {
                    val merged = LinkedHashMap<String, Any?>(e.set).apply { putAll(slots!!) }
                    val r = post(e.post.ifEmpty { "strip" }, merged, ctx, c, w)
                    slots = r.first
                    why = r.second
                }
                if (slots == null) {
                    if (e.post != "calc") res.rejected.add(Triple(e.id.ifEmpty { e.skill }, p.source, why ?: ""))
                    continue
                }
                return Hit(e, slots, p.source)
            }
        }
        return null
    }

    /** 开放参数后面紧挨着一个单字词时，参数多取这一个字整句还对不对得上（问答 162，见 agent/phrases.py 的 _resplit）。 */
    private fun resplit(m: Matcher, p: Pat, s: String, d: Data): Pair<Matcher?, String> {
        val (singles, multi) = d.singles
        for (sl in p.slots) {
            if (sl.type !in OPEN_TYPES || sl.type == "rest" || m.group(sl.group) == null) continue
            val a = m.start(sl.group)
            val e = m.end(sl.group)
            if (e >= s.length || s[e].toString() !in singles || (multi[s[e]] ?: emptyList()).any { s.startsWith(it, e) }) continue
            val s2 = s.substring(0, a) + PH.toString().repeat(e + 1 - a) + s.substring(e + 1)
            val m2 = Py.fullmatch(p.regex, s2) ?: continue
            if (m2.group(sl.group) == null || m2.start(sl.group) != a || m2.end(sl.group) != e + 1) continue
            if (e + 1 == s.length || s[e + 1] in ",，。！？!?") return m2 to ""
            return null to "「${s.substring(a, e + 1)}」最后的「${s[e]}」是参数里的字还是另一个词，说不准"
        }
        return m to ""
    }

    private fun kindOk(e: Entry, said: Said): Boolean {
        if (e.kind == "question") return said.question
        return e.kind == "query" || !said.question
    }

    private fun ctxOk(e: Entry, ctx: Ctx): Boolean = when {
        e.needs == "session" -> ctx.inSession
        e.needs == "list" -> !ctx.session?.lastList.isNullOrEmpty()
        e.needs == "apps" -> ctx.apps.isNotEmpty()
        e.needs.startsWith("fg:") -> ctx.foreground() == e.needs.substring(3)
        else -> true
    }

    private fun key(h: Hit): String = h.entry.skill + "\u0000" + h.slots.entries.sortedBy { it.key }.joinToString("\u0001") {
        it.key + "=" + pyRepr(it.value)
    }

    /** Python 的 repr（只用来比两个值一不一样、写进说明）。 */
    fun pyRepr(v: Any?): String = when (v) {
        null -> "None"
        true -> "True"
        false -> "False"
        is String -> "'" + v + "'"
        is Map<*, *> -> v.entries.joinToString(", ", "{", "}") { pyRepr(it.key) + ": " + pyRepr(it.value) }
        is List<*> -> v.joinToString(", ", "[", "]") { pyRepr(it) }
        is Pair<*, *> -> "(" + pyRepr(v.first) + ", " + pyRepr(v.second) + ")"
        else -> Py.str(v)
    }

    /** 规整后对上的 App 名字 → 手机上桌面的名字（不分大小写、去掉空格；别名换成本名）。 */
    fun appLabel(v: String, apps: Map<String, String>, alias: Map<String, String>): String? {
        if (v in apps) return v
        val key = v.lowercase()
        for (label in apps.keys) if (Py.sub("\\s+", "", label).lowercase() == key) return label
        for ((a, label) in alias) if (a.lowercase() == key && label in apps) return label
        return null
    }

    private fun groupOrNull(m: Matcher, name: String): String? = try {
        m.group(name)
    } catch (e: IllegalArgumentException) {
        null
    }

    /** 模板对上以后取参数、核对开放参数。回 (参数, null) 或 (null, 为什么不行)。 */
    private fun extract(m: Matcher, p: Pat, c: Canon, w: Words, ctx: Ctx): Pair<Map<String, Any?>?, String?> {
        val slots = LinkedHashMap<String, Any?>()
        for (s in p.slots) {
            if (s.type in OPEN_TYPES) {
                var quoted: String? = null
                if (s.type != "rest") quoted = (1..4).firstNotNullOfOrNull { groupOrNull(m, "${s.group}q$it") }
                if (quoted == null && m.group(s.group) == null) continue
                val value = if (quoted != null) Py.strip(quoted) else Py.strip(c.rawOf(m.start(s.group), m.end(s.group)), " ,，、")
                val why = checkOpen(s.type, value, quoted != null, c, m, s, w, ctx)
                if (why.isNotEmpty()) return null to "${s.name}「$value」$why"
                slots[s.name] = value
                continue
            }
            val v = m.group(s.group) ?: continue
            when {
                s.type == "app" -> {
                    val label = appLabel(v, ctx.apps, w.appAlias) ?: return null to "App「$v」对不上"
                    slots[s.name] = listOf(label, ctx.apps[label])
                }
                s.type in w.dicts -> {
                    slots[s.name] = w.dicts.getValue(s.type)[v]
                    slots[s.name + "_said"] = v
                }
                s.type == "num" || s.type == "n" -> {
                    slots[s.name] = L0Time.cnNumber(v) ?: return null to "数认不出：$v"
                }
                s.type == "phone" -> slots[s.name] = v.filter { Character.isDigit(it) }
                s.type == "pct" -> {
                    val g = s.subs.associateWith { groupOrNull(m, "${s.group}x$it") }.filterValues { it != null }
                    val pct = when {
                        "half" in g -> 50
                        "cn" in g -> L0Time.cnNumber(g["cn"])
                        "pct" in g -> g.getValue("pct")!!.toInt()
                        else -> null
                    }
                    if (pct == null || pct !in 0..100) return null to "比例不对：$v"
                    slots[s.name] = pct
                }
                else -> {
                    val sub = LinkedHashMap<String, Any?>()
                    for (k in s.subs) sub[k] = groupOrNull(m, "${s.group}x$k")
                    slots[s.name] = if (sub.isNotEmpty()) sub else v
                    slots[s.name + "_text"] = v
                }
            }
        }
        return slots to null
    }

    // ---------------------------------------------------------------- 开放参数的核对

    private val ASKING_END = Py.re("[吗呢]\\W*$")

    private fun checkOpen(typ: String, value: String, quoted: Boolean, c: Canon, m: Matcher, s: Slot, w: Words, ctx: Ctx): String {
        val (lo, hi, qhi) = OPEN_TYPES.getValue(typ)
        if (value.isEmpty()) return "是空的"
        if (quoted) return if (value.length <= qhi) "" else "太长"
        if (value.length !in lo..hi) return "长度 ${value.length} 不在 $lo～$hi"
        if (typ == "rest") return ""
        if (m.start(s.group) == 0) {
            val hm = Py.match(w.head, value)
            if (hm != null && (hm.group().length >= 2 || hm.end() == value.length)) return "开头是客气话（话头），不是参数"
        }
        if (m.end(s.group) == c.s.length && Py.search(ASKING_END, c.afterEnd()) != null) return "后面跟着「吗」「呢」，像在问"
        return checkValue(typ, value, w, ctx)
    }

    /** 别处（L1）认出来的开放参数，照说法表的规矩核对一遍：不行回理由，行回空。 */
    fun checkValueOf(typ: String, value0: String?, apps: Map<String, String> = emptyMap(), d: Data = data): String {
        require(typ in OPEN_TYPES) { "没有这种开放参数：$typ" }
        val value = Py.strip(Py.strip(value0 ?: ""), "$QUOTE_CHARS ")
        val (lo, hi, _) = OPEN_TYPES.getValue(typ)
        if (value.isEmpty()) return "是空的"
        if (value.length !in lo..hi) return "长度 ${value.length} 不在 $lo～$hi"
        return checkValue(typ, value, d.words, Ctx(null, apps, null, false))
    }

    private fun Pattern.hit(s: String) = matcher(s).find()

    private fun checkValue(typ: String, value: String, w: Words, ctx: Ctx): String {
        val r = w.reject
        if (typ == "rest") return ""
        if (typ == "body") return if (r.getValue("body_more").hit(value)) "内容后面又跟了别的指令" else ""
        if (typ == "title") {
            if (r.getValue("title_more").hit(value)) return "带着第二件事（然后、接着……）"
            return if (r.getValue("bad_title").hit(value)) "像时间或闹钟，不像日程的事" else ""
        }
        if (r.getValue("connective").hit(value)) return "带着第二件事（然后、再、并且……）"
        if (typ == "text") return if (value.startsWith("法") || r.getValue("bad_text").hit(value)) "不像要填的字" else ""
        if (r.getValue("filler").hit(value)) return "带着虚词、代词（模板没剥干净，说不准参数到哪为止）"
        if (r.getValue(if (typ == "kw" || typ == "kwf") "edge_kw" else "edge_label").hit(value)) return "头尾是虚词、指代词（说不准参数到哪为止）"
        when (typ) {
            "kw", "kwf" -> {
                if (r.getValue("follow").hit(value)) return "带着别的动作（播放、买、第一个……）"
                if (r.getValue("question").hit(value)) return "带着问句（怎么、什么、几……）"
                if (typ == "kwf" && r.getValue("state").hit(value)) return "像在问手机的状态（电量、时间、天气……），不是在 App 里搜"
                if (typ == "kwf" && r.getValue("route").hit(value)) return "像在问路（公交、地铁、路线……），不是在 App 里搜"
            }
            "name" -> {
                if (r.getValue("bad_click").hit(value) || r.getValue("question").hit(value)) return "不像按钮的名字"
                if (appLabel(value, ctx.apps, emptyMap()) != null) return "是 App 的名字（打开 App 另有说法）"
                val heard = misheard(value, appWords(ctx, w))
                if (heard.isNotEmpty()) return "像是 App 名字听错了（$heard），交给 L1"
            }
            "toggle" -> {
                if (r.getValue("bad_toggle").hit(value) || r.getValue("question").hit(value)) return "不像页面上开关的名字"
                if (w.dicts.getValue("tile").keys.any { it in value } || w.classes.getValue("torch_word").any { it in value } ||
                    appLabel(value, ctx.apps, w.appAlias) != null
                ) return "是系统开关、手电筒或 App 的名字（另有说法）"
                if ((appWords(ctx, w) + w.dicts.getValue("search_app").keys).any { it.isNotEmpty() && value.startsWith(it + "的") }) {
                    return "说的是某个 App 里的开关（「淘宝的推送」），这一页上不会叫这个名字"
                }
                val heard = misheard(value, w.dicts.getValue("tile").keys.toList() + w.classes.getValue("torch_word") + appWords(ctx, w))
                if (heard.isNotEmpty()) return "像是系统开关或 App 名字听错了（$heard），交给 L1"
            }
            "place", "poi" -> {
                if (r.getValue("bad_place").hit(value) || r.getValue("follow").hit(value) || r.getValue("question").hit(value)) return "不像地名"
            }
            "item" -> {
                if (r.getValue("bad_item").hit(value) || r.getValue("question").hit(value) || value in w.dicts.getValue("page") ||
                    appLabel(value, ctx.apps, w.appAlias) != null || ctx.apps.keys.any { value.startsWith(it) }
                ) return "不像系统设置里的一项"
                val heard = misheard(value, w.dicts.getValue("page").keys.toList() + w.dicts.getValue("setting_item").keys + appWords(ctx, w))
                if (heard.isNotEmpty()) return "像是设置项或 App 名字听错了（$heard），交给 L1"
            }
            "tab" -> {
                if ("设置" in value || r.getValue("question").hit(value) || r.getValue("look").hit(value)) return "不像底部的标签"
            }
            "label" -> {
                if (r.getValue("action").hit(value) || r.getValue("question").hit(value)) return "不像计时的名字"
            }
        }
        return ""
    }

    private fun typeRegex(typ: String, d: Data = data): Pattern =
        d.loose.getOrPut("type:$typ") { Py.re(d.words.types.getValue(typ).replace("{NUM}", L0Time.NUM)) }!!

    /** 一段说时间的话（L1 从原话里取出来的）→ whenFrom 要的小组；不是一个完整的时间说法回 null。 */
    fun whenGroups(text: String?, d: Data = data): Map<String, Any?>? {
        val said = canon(text ?: "", d.words)
        if (said.s.isEmpty()) return null
        val m = Py.fullmatch(typeRegex("when", d), said.s) ?: return null
        return listOf("day", "period", "hour", "half", "quarter", "minute").associateWith { groupOrNull(m, it) }
    }

    // ---------------------------------------------------------------- 给 L1 用的（L1 认出来的参数照说法表的规矩换算、核对，agent/l1.py）

    /** 一段话（先规整）整个对得上某个词类（words 的 types：pct、wday……）就回各小组，对不上回 null。 */
    fun typeGroups(typ: String, text: String?, names: List<String>, d: Data = data): Map<String, String?>? {
        val said = canon(text ?: "", d.words).s
        if (said.isEmpty()) return null
        val m = Py.fullmatch(typeRegex(typ, d), said) ?: return null
        return names.associateWith { groupOrNull(m, it) }
    }

    /** 天气问的是哪几天（wday 的小组）→ [日期]；过去的、超过 14 天的回 null。 */
    fun wxDatesOf(g: Map<String, Any?>, today: LocalDate): List<LocalDate>? = wxDates(g, today)

    /** 不像城市名（今天、外面、空调、带着动词……）。 */
    fun notCity(v: String): Boolean = Py.search(WX_NOT_CITY, v) != null

    /** 闹钟：时间的小组 → {at, label}，拿不准、过了、超过 24 小时回 (null, 理由)。 */
    fun postAlarm(groups: Map<String, Any?>, label: String, ctx: Ctx): Pair<Map<String, Any?>?, String?> =
        pAlarm(linkedMapOf("when" to groups, "label" to label), ctx)

    /** 日程：时间的小组、要做的事 → {at, title}，不行回 (null, 理由)。 */
    fun postCalendar(groups: Map<String, Any?>, title: String, ctx: Ctx, d: Data = data): Pair<Map<String, Any?>?, String?> =
        pCalendar(linkedMapOf("when" to groups, "title" to title), ctx, d.words)

    /** 一段说时长的话 → 秒；认不出回 null。 */
    fun durSeconds(text: String?, d: Data = data): Int? {
        val said = canon(text ?: "", d.words)
        val s = Py.sub("^过|(?:以后|之后|后)$", "", said.s)
        if (s.isEmpty() || Py.fullmatch(typeRegex("dur", d), s) == null) return null
        return L0Time.secondsFrom(s)
    }

    private fun appWords(ctx: Ctx, w: Words): List<String> =
        ctx.apps.keys.map { Py.sub("\\s+", "", it) } + w.appAlias.filter { it.value in ctx.apps }.keys

    /** 开放参数和词典里的某个词同音、或者只差一个字：多半是听错了，回那句说明，不然回空。 */
    private fun misheard(value: String, vocab: List<String>): String {
        if (value in vocab) return ""
        for (word in vocab) {
            val why = similar(value, word)
            if (why.isNotEmpty()) return why
        }
        return ""
    }

    // ---------------------------------------------------------------- 认完以后的换算、核对

    private fun post(name: String, sl: Map<String, Any?>, ctx: Ctx, c: Canon, w: Words): Pair<Map<String, Any?>?, String?> = when (name) {
        "strip" -> pStrip(sl)
        "alarm" -> pAlarm(sl, ctx)
        "timer" -> pTimer(sl, c)
        "calendar" -> pCalendar(sl, ctx, w)
        "number" -> pNumber(sl)
        "search" -> linkedMapOf<String, Any?>("app" to sl["app"], "app_said" to sl["app_said"],
            "keyword" to Py.strip(sl["keyword"] as String, QUOTE_CHARS), "rest" to (sl["rest"] ?: "")) to null
        "route" -> {
            val mode = sl["mode_said"] as String?
            linkedMapOf<String, Any?>("place" to Py.strip(sl["place"] as String, QUOTE_CHARS), "t" to (MODE_T[mode] ?: 0),
                "mode" to (if (mode.isNullOrEmpty()) "开车" else mode)) to null
        }
        "app" -> pApp(sl)
        "pct" -> {
            val pct = (sl["pct"] as Number).toInt()
            linkedMapOf<String, Any?>("to" to pct / 100.0, "say" to "$pct%") to null
        }
        "date" -> {
            val day = mapOf("今天" to 0, "明天" to 1, "后天" to 2, "昨天" to -1)[sl["day_said"] as String? ?: "今天"] ?: 0
            val lunar = Py.truthy(sl["lunar_said"]) || Py.search("农历|阴历|初几", c.s)
            linkedMapOf<String, Any?>("day" to day, "lunar" to lunar) to null
        }
        "page" -> linkedMapOf<String, Any?>("page" to sl["page"], "then" to "done") to null
        "index" -> {
            val n = sl["n"]
            if (n is Int && n >= 1) linkedMapOf<String, Any?>("n" to n) to null else null to "第几个不对：${Py.str(n)}"
        }
        "calc" -> Calc.expr(c.s)?.let { linkedMapOf<String, Any?>("expr" to it.first, "value" to it.second) to null } ?: (null to "不是算数")
        "wx" -> pWx(sl, ctx, c)
        else -> throw IllegalArgumentException("没有这种 post：$name")
    }

    /** 去掉内部用的（词典参数的 _said、时间的 _text），引号去掉。 */
    private fun pStrip(sl: Map<String, Any?>): Pair<Map<String, Any?>?, String?> {
        val out = LinkedHashMap<String, Any?>()
        for ((k, v) in sl) {
            if (k.endsWith("_said") || k.endsWith("_text")) continue
            out[k] = if (v is String) Py.strip(v, QUOTE_CHARS) else v
        }
        return out to null
    }

    private fun pAlarm(sl: Map<String, Any?>, ctx: Ctx): Pair<Map<String, Any?>?, String?> {
        val at = L0Time.whenFrom(sl["when"].asMap(), ctx.now!!)
        if (at == null || !at.isBefore(ctx.now.plusHours(24))) return null to "时间拿不准、过了，或者不是下一次（闹钟入口只能定 24 小时以内）"
        return linkedMapOf<String, Any?>("at" to at, "label" to (sl["label"] ?: "")) to null
    }

    private val TIMER_AMBIGUOUS = Py.re("(?:设|定|开|来)一个半(?:个)?(?:小时|钟头)")

    private fun pTimer(sl: Map<String, Any?>, c: Canon): Pair<Map<String, Any?>?, String?> {
        val dur = (sl["dur_text"] as String?).orEmpty()
        if (Py.search(TIMER_AMBIGUOUS, c.s) != null) return null to "「一个半小时」还是「一个半小时的」分不清"
        val sec = L0Time.secondsFrom(dur) ?: return null to "时长认不出：$dur"
        return linkedMapOf<String, Any?>("seconds" to sec, "label" to Py.strip((sl["label"] as String?).orEmpty(), QUOTE_CHARS)) to null
    }

    private fun pCalendar(sl: Map<String, Any?>, ctx: Ctx, w: Words): Pair<Map<String, Any?>?, String?> {
        var title = Py.strip(sl["title"] as String, QUOTE_CHARS)
        if (title.startsWith("要")) title = title.substring(1)
        if (title.isEmpty() || w.reject.getValue("bad_title").matcher(title).find()) return null to "日程的事「$title」不像"
        val g = sl["when"].asMap()
        val now = ctx.now!!
        val at = if (g["day"] == null) {
            if (now.hour >= 5) L0Time.whenFrom(LinkedHashMap(g).apply { put("day", "今天") }, now) else null
        } else {
            L0Time.whenFrom(g, now, needDay = true)
        }
        if (at == null) return null to "时间拿不准、已经过了"
        return linkedMapOf<String, Any?>("at" to at, "title" to title) to null
    }

    private fun pNumber(sl: Map<String, Any?>): Pair<Map<String, Any?>?, String?> {
        val num = (sl["number"] as String?).orEmpty()
        if (num.length !in 3..15) return null to "号码位数不对：$num"
        return pStrip(sl)
    }

    /** 高德路线：怎么去 → 链接里的 t（0 开车、1 公交、2 步行、3 骑车）。 */
    val MODE_T = mapOf("坐公交" to 1, "乘公交" to 1, "公交" to 1, "坐地铁" to 1, "地铁" to 1, "开车" to 0, "驾车" to 0, "自驾" to 0,
        "步行" to 2, "走路" to 2, "骑车" to 3, "骑行" to 3)

    private fun pApp(sl: Map<String, Any?>): Pair<Map<String, Any?>?, String?> {
        val app = sl["app"].asList()
        val label = app[0] as String
        val pkg = app[1] as String
        val out = linkedMapOf<String, Any?>("app" to label, "package" to pkg)
        if ("id" in sl) out["id"] = sl["id"]
        if ("tab" in sl) {
            if (pkg == "com.android.settings") return null to "设置里的项走全局搜索"
            out["tab"] = Py.strip(sl["tab"] as String, QUOTE_CHARS)
        }
        return out to null
    }

    private val WX_NOT_CITY = Py.re("今天|明天|后天|昨天|今儿|明儿|周|星期|礼拜|现在|外面|外边|这里|这边|这儿|那边|那里|家里|屋里|室外|室内|" +
        "天气|气温|温度|下雨|带伞|空气|调|开|关|设|把|让|一点|空调|冰箱|热水器|车里|屋子|房间|" +
        "看|查|说|帮|告诉|念|读|听|瞅|瞧|问|报|给|一眼|出门|(会|要|能|下|用|得)不|不$|(会|要|能|得|用)$")
    private const val WEEKDAY = "一二三四五六日天"

    /** 天气问的是哪几天 → [日期]；过去的、超过 14 天的回 null。 */
    private fun wxDates(g: Map<String, Any?>, today: LocalDate): List<LocalDate>? {
        var days: List<LocalDate>
        val rel = g["rel"] as String?
        val we = g["we"] as String?
        if (!rel.isNullOrEmpty()) {
            days = listOf(today.plusDays(mapOf("明天" to 1L, "后天" to 2L, "大后天" to 3L).getValue(rel)))
        } else if (!we.isNullOrEmpty()) {
            val wd = L0Time.weekday(today)
            if (wd == 6) {
                days = if (!we.startsWith("下")) listOf(today) else listOf(today.plusDays(6), today.plusDays(7))
            } else {
                val sat = today.plusDays((5 - wd).toLong())
                days = listOf(sat, sat.plusDays(1))
                if (we.startsWith("下")) days = days.map { it.plusDays(7) }
            }
            days = days.filter { !it.isBefore(today) }
        } else {
            val target = minOf(WEEKDAY.indexOf(g["wd"] as String), 6)
            val wd = L0Time.weekday(today)
            val pre = (g["pre"] as String?).orEmpty()
            days = when {
                pre.startsWith("下") -> listOf(today.plusDays((7 - wd + target).toLong()))
                pre.startsWith("这") || pre.startsWith("本") -> listOf(today.plusDays((target - wd).toLong()))
                else -> listOf(today.plusDays(Math.floorMod(target - wd, 7).toLong()))
            }
        }
        if (days.isEmpty() || days[0].isBefore(today) || java.time.temporal.ChronoUnit.DAYS.between(today, days.last()) > 14) return null
        return days
    }

    private fun pWx(sl: Map<String, Any?>, ctx: Ctx, c: Canon): Pair<Map<String, Any?>?, String?> {
        val out = LinkedHashMap(pStrip(sl).first!!)
        val city = out["city"] as String?
        if (city != null && (Py.search(WX_NOT_CITY, city) != null || city.length > 10)) return null to "「$city」不像城市"
        if ("day" in sl) {
            val g = sl["day"] as? Map<*, *>
            @Suppress("UNCHECKED_CAST")
            val days = wxDates((g as Map<String, Any?>?) ?: emptyMap(), ctx.now!!.toLocalDate())
                ?: return null to "「${sl["day_text"] ?: ""}」不在天气预报的日子里（过去的、半个月以后的）"
            val mds = days.map { "${it.monthValue}月${it.dayOfMonth}日" }
            out["day"] = sl["day_text"] ?: ""
            out["md_re"] = mds.joinToString("|")
            out["md_last"] = mds.last()
        }
        val s = c.s.replace(city ?: "\u0000", "")
        val day = (out["day"] as String?).takeUnless { it.isNullOrEmpty() } ?: "今天"
        if ("雪" in s) {
            out["wx_re"] = "雪"; out["wx_yes"] = "预报${day}有雪。"; out["wx_no"] = "预报${day}没有雪。"
        } else if (Py.search("雨|伞", s)) {
            val umb = "伞" in s
            out["wx_re"] = "雨"
            out["wx_yes"] = "预报${day}有雨" + if (umb) "，出门带上伞。" else "。"
            out["wx_no"] = "预报${day}没有雨" + if (umb) "，不用带伞。" else "。"
        } else {
            out["wx_re"] = ""; out["wx_yes"] = ""; out["wx_no"] = ""
        }
        return out to null
    }

    // ================================================================ 近似对上（只当提示，交给 L1）

    private fun near(said: Said, t: Table, ctx: Ctx, d: Data): List<Near> {
        val out = mutableListOf<Near>()
        val seen = HashSet<String>()
        val w = t.w
        for (e in t.entries) {
            if (!kindOk(e, said) || !ctxOk(e, ctx)) continue
            for (p in e.patterns) {
                val dictSlots = p.slots.filter { it.type in w.dicts || it.type == "app" }
                if (dictSlots.size != 1) continue
                val s = dictSlots[0]
                val loose = loosened(t, p, s, d) ?: continue
                for (c in said.variants) {
                    val m = Py.fullmatch(loose, c.s) ?: continue
                    val got = m.group(s.group) ?: continue
                    val vocab = if (s.type == "app") appWords(ctx, w) else w.dicts.getValue(s.type).keys.toList()
                    for (word in vocab) {
                        val why = similar(got, word)
                        if (why.isNotEmpty() && seen.add(e.skill + "\u0000" + word)) {
                            out.add(Near(e.skill, s.name, got, word, why, p.source))
                        }
                    }
                    break
                }
            }
        }
        return out.take(5)
    }

    private fun loosened(t: Table, p: Pat, s: Slot, d: Data): Pattern? {
        val key = "${System.identityHashCode(t)}\u0000${p.source}\u0000${s.group}"
        if (d.loose.containsKey(key)) return d.loose[key]
        val pat = p.regex.pattern()
        val head = "(?<${s.group}>"
        val at = pat.indexOf(head)
        val out: Pattern? = if (at < 0) null else {
            var depth = 1
            var i = at + head.length
            while (i < pat.length && depth > 0) {
                if (pat[i] == '\\') {
                    i += 2
                    continue
                }
                depth += when (pat[i]) {
                    '(' -> 1
                    ')' -> -1
                    else -> 0
                }
                i++
            }
            try {
                Pattern.compile(pat.substring(0, at) + "(?<${s.group}>[^,]{2,8}?)" + pat.substring(i), Py.FLAGS)
            } catch (e: java.util.regex.PatternSyntaxException) {
                null
            }
        }
        if (out == null) d.loose.remove(key) else d.loose[key] = out
        return out
    }

    private fun similar(said: String, word: String): String {
        if (said == word || word.length < 2) return ""
        val py = data.pinyin
        val a = py?.of(said)
        val b = py?.of(word)
        if (!a.isNullOrEmpty() && !b.isNullOrEmpty() && a == b) return "「$said」和「$word」同音"
        if (word.length >= 3 && said.length == word.length && said.indices.count { said[it] != word[it] } == 1) {
            return "「$said」和「$word」只差一个字"
        }
        return ""
    }
}

