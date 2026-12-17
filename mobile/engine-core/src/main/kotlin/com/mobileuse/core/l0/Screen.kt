package com.mobileuse.core.l0

/**
 * 控件树整理成控件列表（agent/screen.py 搬过来的）：能操作的、有字的控件各一项，没字的能点的借里面的字当名字。
 * 闸门（Safety）、L0 的核对（搜索栏里是不是这个词、念这一页）用它。规则见那个文件的开头。
 */
class Element(
    val kind: String, val names: List<String>, val desc: String, val rid: String, val bounds: IntArray, val states: List<String>,
    val interactive: Boolean, val nameBounds: List<IntArray>,
) {
    // 照 Python 的 //（往下取整）：滚出屏幕的半截控件范围是负的
    val cx: Int get() = Math.floorDiv(bounds[0] + bounds[2], 2)
    val cy: Int get() = Math.floorDiv(bounds[1] + bounds[3], 2)

    fun label(): String {
        if (names.isNotEmpty()) return kind + names.joinToString("") { "「$it」" }
        if (desc.isNotEmpty()) return "$kind「$desc」"
        return if (rid.isNotEmpty()) "$kind（id: $rid）" else kind
    }

    /** label 再带上描述和状态，写进「已经做过的步骤」（点开关时让模型知道点之前是开是关）。 */
    fun brief(): String {
        val d = if (names.isNotEmpty() && desc.isNotEmpty()) "（$desc）" else ""
        return label() + d + if (states.isNotEmpty()) " " + states.joinToString(" ") else ""
    }

    /**
     * 名字或描述里有没有 want（已经过 normText）：一样的、或者含着它的（至少两个字）。有就回那几个字所在的范围
     * （借来的名字是里面那段文字的范围），没有回 null（agent/screen.py 的 text_spot）。
     */
    fun textSpot(want: String, exactOnly: Boolean = false): IntArray? {
        val spots = names.mapIndexed { i, n -> n to (nameBounds.getOrNull(i) ?: bounds) }.toMutableList()
        if (nameBounds.isEmpty()) for (i in spots.indices) spots[i] = spots[i].first to bounds
        if (desc.isNotEmpty()) spots.add(desc to bounds)
        for ((name, b) in spots) {
            val n = Screen.normText(name)
            if (n == want || (!exactOnly && want.codePointCount(0, want.length) >= 2 && want in n)) return b
        }
        return null
    }
}

class Screen(xml: String, val width: Int, val height: Int) {
    val package_: String
    val elements = mutableListOf<Element>()
    var truncated = false
    private val used = HashSet<XNode>()

    init {
        val root = Tree.root(xml)
        package_ = root.children.firstOrNull()?.get("package") ?: ""
        for (node in root.children) walk(node)
    }

    private fun walk(top: XNode) {
        val stack = ArrayDeque(listOf(top))
        while (stack.isNotEmpty()) {
            val node = stack.removeLast()
            val a = node.attrs
            val b = boundsOf(a)
            val inter = interactive(a)
            val text = text(a["text"] ?: "")
            val desc = text(a["content-desc"] ?: "")
            if (visible(b) && node !in used && (inter || text.isNotEmpty() || desc.isNotEmpty())) {
                val kind = if (a["editable"] == "true") "输入框" else kindOf(a["class"] ?: "", inter)
                var names = if (text.isNotEmpty()) listOf(text) else emptyList()
                var nameBounds = if (text.isNotEmpty()) listOf(b!!) else emptyList()
                if (inter && text.isEmpty() && desc.isEmpty() && kind != "列表") {
                    val inner = innerTexts(node)
                    names = inner.map { it.first }
                    nameBounds = inner.map { it.second }
                }
                add(Element(kind, names, if (desc in names) "" else desc, (a["resource-id"] ?: "").substringAfterLast('/'), b!!,
                    states(a, kind), inter, nameBounds))
            }
            for (c in node.children.asReversed()) stack.addLast(c)
        }
    }

    private fun innerTexts(node: XNode, limit: Int = 3): List<Pair<String, IntArray>> {
        val found = mutableListOf<Pair<String, IntArray>>()
        val stack = ArrayDeque(node.children.asReversed())
        while (stack.isNotEmpty() && found.size < limit) {
            val sub = stack.removeLast()
            if (interactive(sub.attrs)) continue
            val t = text(sub.get("text")).ifEmpty { text(sub.get("content-desc")) }
            val b = boundsOf(sub.attrs)
            if (t.isNotEmpty() && visible(b)) {
                found.add(t to b!!)
                used.add(sub)
            }
            for (c in sub.children.asReversed()) stack.addLast(c)
        }
        return found
    }

    private fun add(e: Element) {
        if (elements.size >= MAX_ELEMENTS) truncated = true else elements.add(e)
    }

    /** 点 (x, y) 时接住这一下的控件（见 agent/screen.py 的 element_at）。 */
    fun elementAt(x: Double, y: Double, cell: Boolean = true): Element? {
        val hits = elements.filter { it.bounds[0] <= x && x <= it.bounds[2] && it.bounds[1] <= y && y <= it.bounds[3] }
        val best = (hits.filter { it.interactive }.ifEmpty { hits }).minByOrNull { area(it) } ?: return null
        if (cell && best.kind == "列表") {
            val named = hits.filter { (it.names.isNotEmpty() || it.desc.isNotEmpty()) && area(it) < area(best) }
            if (named.isNotEmpty()) return named.minByOrNull { area(it) }
        }
        return best
    }

    /**
     * 按字找要点的地方（agent/screen.py 的 find_text）：先找名字或描述和 text 一样的，没有再找名字里含着 text 的（至少两个字）；
     * 离 (x, y) 超过 maxDist 像素的不算，剩下的取最近的。回 (控件, 那几个字所在的范围)，找不到回 null。
     */
    fun findText(text: String, x: Double, y: Double, maxDist: Double): Pair<Element, IntArray>? {
        val want = normText(text)
        if (want.isEmpty()) return null
        val exact = mutableListOf<Pair<Element, IntArray>>()
        val partial = mutableListOf<Pair<Element, IntArray>>()
        for (e in elements) {
            val b = e.textSpot(want, exactOnly = true)
            if (b != null) {
                exact.add(e to b)
            } else {
                e.textSpot(want)?.let { partial.add(e to it) }
            }
        }
        for (group in listOf(exact, partial)) {
            // Python 的 min((距离, 面积, 序号, …))：距离一样比面积，再一样取前面的
            val near = group.withIndex().filter { dist(it.value.second, x, y) <= maxDist }
            val best = near.minWithOrNull(compareBy<IndexedValue<Pair<Element, IntArray>>>({ dist(it.value.second, x, y) }, { area(it.value.first) },
                { it.index }))
            if (best != null) return best.value
        }
        return null
    }

    /** 这一页上有哪些带字的控件（不管位置和状态）：判断是不是回到了同一页用。 */
    fun fingerprint(): Set<Pair<String, String>> {
        val out = LinkedHashSet<Pair<String, String>>()
        for (e in elements) for (n in e.names.ifEmpty { listOf(e.desc) }) if (n.isNotEmpty()) out.add(e.kind to n)
        return out
    }

    /** 给模型看的控件列表：编号、类型、名字、状态，以及中心点（0～1000 的相对坐标）。 */
    fun describe(): String {
        val lines = mutableListOf<String>()
        for ((i, e) in elements.withIndex()) {
            val parts = mutableListOf("[$i] ${e.label()}")
            if (e.names.isNotEmpty() && e.desc.isNotEmpty()) parts.add("（描述：${e.desc}）")
            if (e.states.isNotEmpty()) parts.add(e.states.joinToString(" "))
            parts.add("@(${Py.round(e.cx * 1000.0 / width)},${Py.round(e.cy * 1000.0 / height)})")
            lines.add(parts.joinToString(" "))
        }
        if (truncated) lines.add("（控件太多，只列了前 $MAX_ELEMENTS 个）")
        return lines.joinToString("\n").ifEmpty { "（控件树是空的）" }
    }

    companion object {
        /** 点 (x, y) 到范围 b 的距离，点在范围里面是 0。 */
        fun dist(b: IntArray, x: Double, y: Double): Double {
            val dx = maxOf(b[0] - x, 0.0, x - b[2])
            val dy = maxOf(b[1] - y, 0.0, y - b[3])
            return Math.sqrt(dx * dx + dy * dy)
        }

        const val MAX_ELEMENTS = 100
        private const val MAX_TEXT = 80
        private val KINDS = listOf("EditText" to "输入框", "AutoCompleteTextView" to "输入框", "Switch" to "开关", "ToggleButton" to "开关",
            "CheckBox" to "复选框", "RadioButton" to "单选项", "SeekBar" to "滑块", "Slider" to "滑块", "Button" to "按钮",
            "ScrollView" to "列表", "RecyclerView" to "列表", "ListView" to "列表", "GridView" to "列表", "ViewPager" to "列表",
            "ImageView" to "图片", "TextView" to "文本")
        private val NOISE = Py.re("[\\s「」『』《》“”\"'‘’()（）【】\\[\\]:：,，.。!！?？、]")

        /** 按字找控件时不算的符号：空白、引号书名号括号、标点；英文不分大小写。 */
        fun normText(s: String?): String = Py.sub(NOISE, "", s ?: "").lowercase()

        /** 换行、制表符合并成一个空格；太长的截掉。按「字」数（码位，和 Python 一样；表情符号在 Kotlin 的字符串里占两格）。 */
        private fun text(s: String): String {
            val t = Py.squash(s)
            if (t.codePointCount(0, t.length) <= MAX_TEXT) return t
            return t.substring(0, t.offsetByCodePoints(0, MAX_TEXT)) + "…"
        }

        fun interactive(a: Map<String, String>): Boolean =
            listOf("clickable", "long-clickable", "checkable", "scrollable", "editable").any { a[it] == "true" } ||
                listOf("EditText", "SeekBar", "Slider").any { it in (a["class"] ?: "") }

        private fun boundsOf(a: Map<String, String>): IntArray? {
            val b = Sel.bounds(a["bounds"])
            return if (Regex("-?\\d+").findAll(a["bounds"] ?: "").count() == 4) b else null
        }

        private fun visible(b: IntArray?): Boolean = b != null && b[2] - b[0] >= 10 && b[3] - b[1] >= 10

        private fun kindOf(cls: String, inter: Boolean): String {
            val kind = KINDS.firstOrNull { it.first in cls }?.second
            if (kind == "图片") return if (inter) "图标" else "图片"
            if (kind == "文本" || kind == null) return if (inter) (if (kind != null) "按钮" else "条目") else "文本"
            return kind
        }

        private fun states(a: Map<String, String>, kind: String): List<String> {
            val s = mutableListOf<String>()
            if (a["checkable"] == "true") {
                val on = a["checked"] == "true"
                s.add(if (kind == "开关") (if (on) "开" else "关") else (if (on) "已选" else "未选"))
            }
            if (a["selected"] == "true") s.add("已选中")
            if (a["focused"] == "true" && kind == "输入框") s.add("有焦点")
            if (a["password"] == "true") s.add("密码")
            if (a["scrollable"] == "true") s.add("可滚动")
            if (a["long-clickable"] == "true" && a["clickable"] != "true") s.add("可长按")
            if (a["enabled"] == "false") s.add("不可用")
            return s
        }

        private fun area(e: Element): Long = (e.bounds[2] - e.bounds[0]).toLong() * (e.bounds[3] - e.bounds[1])
    }
}
