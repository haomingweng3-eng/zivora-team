package com.mobileuse.core.l0

/**
 * 按条件找控件（agent/selector.py 搬过来的）：L0 技能、弹窗规则在读到的控件树 XML 上找。条件的写法见那个文件的开头；
 * 手机上 V0 的 find / wait / click 是另一份（app 里的 Selector.kt，直接在无障碍的控件上找），三份规则一样。
 */
class Node(
    val text: String, val desc: String, val rid: String, val cls: String, val pkg: String, val bounds: IntArray,
    val flags: Map<String, Boolean>, val parent: Node?, val order: Int,
) {
    val children = mutableListOf<Node>()
    val cx: Int get() = (bounds[0] + bounds[2]) / 2
    val cy: Int get() = (bounds[1] + bounds[3]) / 2
    val visible: Boolean get() = bounds[2] - bounds[0] >= Sel.MIN_SIDE && bounds[3] - bounds[1] >= Sel.MIN_SIDE
    fun flag(k: String): Boolean = flags[k] == true
    fun names(): List<String> = listOfNotNull(text.ifEmpty { null }, desc.ifEmpty { null })

    /** 日志、说明里用的写法：字，没有就描述，再没有就 id 末段和类名。 */
    fun label(): String {
        if (text.isNotEmpty() || desc.isNotEmpty()) return names().joinToString(" ") { Py.squash(it) }.take(60)
        return "(" + rid.substringAfterLast('/').ifEmpty { cls.substringAfterLast('.') } + ")"
    }

    fun boundsList(): List<Int> = bounds.toList()
}

object Sel {
    val FLAGS = listOf("clickable", "checkable", "checked", "editable", "scrollable", "selected", "enabled", "long_clickable", "focused")
    const val MIN_SIDE = 10
    private const val EDGE = 2
    private const val MAX_CLIMB = 5

    fun bounds(s: String?): IntArray {
        val nums = Regex("-?\\d+").findAll(s ?: "").map { it.value.toInt() }.toList()
        return if (nums.size == 4) nums.toIntArray() else IntArray(4)
    }

    /** 控件树 XML → 所有控件（先父后子、从前往后）。 */
    fun parse(xml: String): List<Node> {
        val root = Tree.root(xml)
        val nodes = ArrayList<Node>()
        val stack = ArrayDeque<Pair<XNode, Node?>>()
        for (c in root.children.asReversed()) stack.addLast(c to null)
        while (stack.isNotEmpty()) {
            val (el, parent) = stack.removeLast()
            val flags = FLAGS.associateWith { el.attrs[it.replace('_', '-')] == "true" }
            val node = Node(el.get("text"), el.get("content-desc"), el.get("resource-id"), el.get("class"), el.get("package"),
                bounds(el.attrs["bounds"]), flags, parent, nodes.size)
            parent?.children?.add(node)
            nodes.add(node)
            for (c in el.children.asReversed()) stack.addLast(c to node)
        }
        return nodes
    }

    private fun norm(s: String?): String = Screen.normText(s)

    private fun ownMatch(n: Node, sel: Map<String, Any?>, width: Int, height: Int): Boolean {
        if ("text" in sel) {
            val want = norm(Py.str(sel["text"]))
            if (want.isEmpty() || n.names().none { norm(it) == want }) return false
        }
        if ("contains" in sel) {
            val want = norm(Py.str(sel["contains"]))
            if (want.length < 2 || n.names().none { want in norm(it) }) return false
        }
        if ("text_re" in sel) {
            val p = Py.re(Py.str(sel["text_re"]))
            if (n.names().none { p.matcher(it).find() }) return false
        }
        if ("id" in sel) {
            val want = Py.str(sel["id"])
            if (n.rid != want && n.rid.substringAfterLast(":id/") != want) return false
        }
        if ("cls" in sel && !n.cls.endsWith(Py.str(sel["cls"]))) return false
        if ("pkg" in sel && n.pkg != Py.str(sel["pkg"])) return false
        for (k in FLAGS) if (k in sel && n.flag(k) != Py.truthy(sel[k])) return false
        if ("area" in sel) {
            val a = sel["area"].asList().map { (it as Number).toDouble() }
            val x = n.cx
            val y = n.cy
            if (!(a[0] * width <= x && x <= a[2] * width && a[1] * height <= y && y <= a[3] * height)) return false
        }
        if ("bounds" in sel && n.bounds.toList() != sel["bounds"].asList().map { (it as Number).toInt() }) return false
        return true
    }

    private fun sorted(nodes: List<Node>): List<Node> = nodes.sortedWith(compareBy({ it.bounds[1] }, { it.bounds[0] }, { it.order }))

    /** 满足条件的控件，从上到下、从左到右排；写了 index 只回那一个（没有就是空的）。 */
    fun find(nodes: List<Node>, sel: Map<String, Any?>, width: Int, height: Int): List<Node> {
        var hits = nodes.filter { it.visible && ownMatch(it, sel, width, height) }
        for (key in listOf("below", "above", "within")) {
            if (key !in sel) continue
            val anchors = find(nodes, sel[key].asMap(), width, height)
            if (anchors.isEmpty()) return emptyList()
            val a = anchors[0].bounds
            hits = when (key) {
                "below" -> hits.filter { it.bounds[1] >= a[3] - EDGE }
                "above" -> hits.filter { it.bounds[3] <= a[1] + EDGE }
                else -> hits.filter {
                    a[0] <= it.bounds[0] && a[1] <= it.bounds[1] && it.bounds[2] <= a[2] && it.bounds[3] <= a[3] && !it.bounds.contentEquals(a)
                }
            }
        }
        if ("has" in sel) {
            val inner = HashSet<Node>()
            for (m in find(nodes, sel["has"].asMap(), width, height)) {
                var p = m.parent
                while (p != null) {
                    inner.add(p)
                    p = p.parent
                }
            }
            hits = hits.filter { it in inner }
        }
        hits = sorted(hits)
        if ("index" in sel) {
            val i = (sel["index"] as Number).toInt()
            return if (-hits.size <= i && i < hits.size) listOf(hits[if (i < 0) hits.size + i else i]) else emptyList()
        }
        return hits
    }

    /** 点 node 时真正发点击的控件：它自己能点就是它，不然往上最近的能点的外层（最多 5 层），都不能点就是它自己。 */
    fun clickTarget(node: Node): Node {
        var n: Node? = node
        var k = 0
        while (n != null && k <= MAX_CLIMB) {
            if (n.flag("clickable")) return n
            n = n.parent
            k++
        }
        return node
    }

    /** 给日志、交给模型时的说明：条件写成一句话。 */
    fun describe(sel: Map<String, Any?>): String {
        val parts = mutableListOf<String>()
        for (k in listOf("text", "contains", "text_re", "id", "cls", "pkg")) if (k in sel) parts.add("$k=${Phrases.pyRepr(sel[k])}")
        for (k in FLAGS) if (k in sel) parts.add("$k=${Py.str(sel[k])}")
        for (k in listOf("below", "above", "within", "has")) if (k in sel) parts.add("$k(${describe(sel[k].asMap())})")
        if ("area" in sel) parts.add("area=${Phrases.pyRepr(sel["area"])}")
        if ("index" in sel) parts.add("第 ${sel["index"]} 个")
        return parts.joinToString("，")
    }

    // ---------------------------------------------------------------- 按名字找要点的控件，一层层放宽（问答 130、152）

    class Vocab(val syn: List<List<String>>, val ids: Map<String, List<String>>)

    /** words.json 里找控件用的两张表：同义词分组（button_syn）、id 里的词（button_id）。 */
    fun vocab(words: Map<String, Any?>): Vocab = Vocab(
        words["button_syn"].asList().map { g -> g.strList().map { Screen.normText(it) } },
        words["button_id"].asMap().entries.associate { (k, v) -> Screen.normText(k) to v.strList().map { it.lowercase() } },
    )

    private val CAMEL = Py.re("([a-z0-9])([A-Z])")
    private val SPLIT = Py.re("[_\\-.]+")

    /** resource-id 末段拆成词：btn_search、searchButton、ivBack → search、button、back……（都小写）。 */
    fun idWords(rid: String): Set<String> {
        val tail = Py.sub(CAMEL, "\\1_\\2", rid.substringAfterLast(":id/").substringAfterLast('/'))
        return SPLIT.split(tail).filter { it.isNotEmpty() }.map { it.lowercase() }.toSet()
    }

    /** 两个串只差一个字（换一个、多一个、少一个）。一样的不算。 */
    fun withinOne(a: String, b: String): Boolean {
        if (a == b || Math.abs(a.length - b.length) > 1) return false
        if (a.length == b.length) return a.indices.count { a[it] != b[it] } == 1
        val (short, long) = if (a.length < b.length) a to b else b to a
        return long.indices.any { long.removeRange(it, it + 1) == short }
    }

    /**
     * 按名字找要点的控件，一层层放宽：1 原样 → 2 含着它 → 3 同义词 → 4 id 里有这个词 → 5 只差一个字。
     * 每层按真正发点击的控件去重：只有一个就是它；两个以上就停（说不准点哪个）。回 (要点的控件, 对上的那个控件, 第几层)。
     */
    fun findNamed(nodes: List<Node>, name: String, width: Int, height: Int, v: Vocab): Triple<Node?, Node?, Int> {
        val want = Screen.normText(name)
        if (want.isEmpty()) return Triple(null, null, 0)
        val shown = nodes.filter { it.visible }
        fun namesOf(n: Node) = n.names().map { Screen.normText(it) }
        val layers = mutableListOf<((Node) -> Boolean)?>()
        layers.add { n -> want in namesOf(n) }
        layers.add { n -> want.length >= 2 && namesOf(n).any { want in it } }
        val group = v.syn.firstOrNull { want in it }
        layers.add(group?.let { g -> val others = g.filter { it != want }; { n: Node -> namesOf(n).any { it in others } } })
        val idw = v.ids[want]?.toSet().orEmpty()
        layers.add(if (idw.isNotEmpty()) { n: Node -> (idw intersect idWords(n.rid)).isNotEmpty() } else null)
        layers.add(if (want.length >= 3) { n: Node -> namesOf(n).any { it.length >= 3 && withinOne(want, it) } } else null)
        for ((k, ok) in layers.withIndex()) {
            if (ok == null) continue
            val targets = LinkedHashMap<Node, Node>()
            for (n in shown) if (ok(n)) {
                val t = clickTarget(n)
                if (t !in targets) targets[t] = n
            }
            if (targets.size == 1) return Triple(targets.keys.first(), targets.values.first(), k + 1)
            if (targets.size > 1) return Triple(null, null, k + 1)
        }
        return Triple(null, null, 0)
    }

    /** 子孙（不含自己），深度优先。 */
    fun descendants(node: Node): List<Node> {
        val out = mutableListOf<Node>()
        val stack = ArrayDeque(node.children)
        while (stack.isNotEmpty()) {
            val n = stack.removeLast()
            out.add(n)
            stack.addAll(n.children)
        }
        return out
    }

    /** 自己和子孙。 */
    fun subtree(node: Node): List<Node> {
        val out = mutableListOf<Node>()
        val stack = ArrayDeque(listOf(node))
        while (stack.isNotEmpty()) {
            val n = stack.removeLast()
            out.add(n)
            stack.addAll(n.children)
        }
        return out
    }
}
