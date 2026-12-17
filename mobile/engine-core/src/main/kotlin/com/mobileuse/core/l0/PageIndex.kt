package com.mobileuse.core.l0

/**
 * 页面指纹（agent/pageindex.py 搬过来的）：所有 App 的页面地图里，每一页认页用的固定的字和 id 编成一个多模式匹配的自动机
 * （Aho-Corasick），控件树的原文扫一遍就知道可能是哪几页，再拿页面地图的条件核对。读一次控件树就知道现在是哪个 App 的哪一页
 * （技能在任务中途接手要用）。指纹怎么取见那个文件的开头：包名、id、只有汉字的 text，锚点里的也算；text_re、contains、类名不取。
 */
class Automaton(patterns: List<String>) {
    private val goto = mutableListOf(HashMap<Char, Int>())
    private val fail = mutableListOf(0)
    private val out = mutableListOf(HashSet<Int>())

    init {
        for ((k, p) in patterns.withIndex()) {
            var s = 0
            for (ch in p) {
                val next = goto[s][ch]
                if (next == null) {
                    goto.add(HashMap())
                    fail.add(0)
                    out.add(HashSet())
                    goto[s][ch] = goto.size - 1
                }
                s = goto[s].getValue(ch)
            }
            out[s].add(k)
        }
        val q = ArrayDeque(goto[0].values)
        while (q.isNotEmpty()) {
            val s = q.removeFirst()
            for ((ch, t) in goto[s]) {
                q.addLast(t)
                var f = fail[s]
                while (f != 0 && ch !in goto[f]) f = fail[f]
                val g = goto[f][ch]
                fail[t] = if (g != null && g != t) g else 0
                out[t].addAll(out[fail[t]])
            }
        }
    }

    /** 一次扫过文本，回出现过的模式的编号。 */
    fun find(text: String): Set<Int> {
        val found = HashSet<Int>()
        var s = 0
        for (ch in text) {
            while (s != 0 && ch !in goto[s]) s = fail[s]
            s = goto[s][ch] ?: 0
            if (out[s].isNotEmpty()) found.addAll(out[s])
        }
        return found
    }
}

class PageIndex(data: L0Data) {
    val maps = LinkedHashMap<String, PageMap>()
    private val pages = mutableListOf<Triple<String, String, Set<Int>>>()
    private val patterns: List<String>
    private val ac: Automaton

    init {
        val ids = LinkedHashMap<String, Int>()
        for ((_, m) in data.pages) {
            val pm = PageMap(m)
            maps[pm.app] = pm
            for ((name, spec) in pm.pages) {
                val toks = linkedSetOf("package=\"${pm.app}\"")
                for (s in spec.asMap()["is"].asList()) toks.addAll(tokens(s.asMap()))
                pages.add(Triple(pm.app, name, toks.map { ids.getOrPut(it) { ids.size } }.toSet()))
            }
        }
        patterns = ids.entries.sortedBy { it.value }.map { it.key }
        ac = Automaton(patterns)
    }

    /** 指纹全在原文里的页：[(包名, 页名)]。 */
    fun candidates(xml: String): List<Pair<String, String>> {
        val hit = ac.find(xml)
        return pages.filter { hit.containsAll(it.third) }.map { it.first to it.second }
    }

    /** 现在是哪个 App 的哪一页：候选里拿页面地图核对，对得上的都回（具体的在前，part_of 的所属页在后）。 */
    fun which(xml: String, w: Int, h: Int, activity: String = "", nodes: List<Node>? = null): List<Pair<String, String>> {
        val cands = candidates(xml)
        if (cands.isEmpty()) return emptyList()
        val ns = nodes ?: Sel.parse(xml)
        val out = mutableListOf<Pair<String, String>>()
        for (app in cands.map { it.first }.distinct()) {
            val pm = maps.getValue(app)
            val seen = cands.filter { it.first == app && pm.isPage(it.second, ns, activity, w, h) }.map { it.second }
            val parents = seen.map { pm.page(it)["part_of"] }.toSet()
            out += seen.filter { it !in parents }.map { app to it } + seen.filter { it in parents }.map { app to it }
        }
        return out
    }

    companion object {
        private val HAN = Regex("^[一-鿿]+$")

        /** 一个条件（连同锚点）一定会在控件树原文里留下的字串。 */
        fun tokens(sel: Map<String, Any?>): List<String> {
            val out = mutableListOf<String>()
            sel["id"]?.let { v ->
                val s = Py.str(v)
                out.add(if (":id/" in s) "\"$s\"" else ":id/$s\"")
            }
            sel["text"]?.let { t -> if (HAN.matches(Py.str(t))) out.add(Py.str(t)) }
            for (k in listOf("has", "within", "below", "above")) (sel[k] as? Map<*, *>)?.let { out += tokens(sel[k].asMap()) }
            return out
        }
    }
}
