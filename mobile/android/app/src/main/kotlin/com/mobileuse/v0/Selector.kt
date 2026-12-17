package com.mobileuse.v0

import android.graphics.Rect
import android.view.accessibility.AccessibilityNodeInfo
import org.json.JSONArray
import org.json.JSONObject
import java.util.ArrayDeque
import java.util.Locale
import java.util.regex.Pattern

/**
 * 按条件找控件（0.5，问答 119、121：调研/14 第三节）。规则和电脑上的 agent/selector.py 一字不差，改一边要改另一边：
 * 条件是一个 JSON 对象，写了的几项都要满足——
 * text（自己的字或描述规整以后一样）、contains（规整以后含着，至少两个字）、text_re（原样的字或描述里搜得到这个正则）、
 * id（resource-id 一样，或者等于「:id/」后面那段）、cls（类名以它结尾）、pkg（包名）、
 * clickable、checkable、checked、editable、scrollable、selected、enabled、long_clickable、focused（true / false）、
 * area（[左, 上, 右, 下]，0～1 的屏幕比例，控件中心在里面）、bounds（[左, 上, 右, 下] 像素，范围正好是这个）、
 * below / above（锚点取最上面那个：上沿不高于锚点下沿 / 下沿不低于锚点上沿，差 2 像素以内也算）、
 * within（整个在锚点里，和锚点不一样大）、has（子孙里有满足它的）、
 * index（满足的按从上到下、从左到右排，取第几个，0 起，负数从后往前）。
 * 只认看得见的：和 TreeDumper 一样只走 isVisibleToUser 的子控件、范围裁到屏幕以内，再要求宽、高都不小于 10 像素。
 * 「规整」：去掉空白、引号书名号括号和标点，英文转小写（和 agent/screen.py 的 norm_text 一样）。
 */
internal object Selector {
    const val MIN_SIDE = 10
    const val EDGE = 2
    const val MAX_CLIMB = 5

    // 安卓的正则是 ICU 的：\s 本来就认全角空格这类 Unicode 空白，不支持 UNICODE_CHARACTER_CLASS 这个参数（加了会崩，
    // 0.5 第一次装上时崩过）；再加上 \p{Z}，和 Python 的 \s 认的一样
    private val NOISE: Pattern = Pattern.compile("[\\s\\p{Z}「」『』《》“”\"'‘’()（）【】\\[\\]:：,，.。!！?？、]")
    private val FLAGS = arrayOf("clickable", "checkable", "checked", "editable", "scrollable", "selected",
        "enabled", "long_clickable", "focused")

    /** 一个控件：在 flatten 的结果里的位置（先父后子、从前往后，和 dump 的 XML 一样）、范围、外层的位置。 */
    class N(val info: AccessibilityNodeInfo, val b: Rect, val parent: Int, val order: Int) {
        val text = str(info.text)
        val desc = str(info.contentDescription)
        val id = str(info.viewIdResourceName)
        val cls = str(info.className)
        val pkg = str(info.packageName)

        @Suppress("DEPRECATION")   // isChecked：安卓 16 起换成了 getChecked，这里照旧只认真假
        val flags = booleanArrayOf(info.isClickable, info.isCheckable, info.isChecked, info.isEditable, info.isScrollable,
            info.isSelected, info.isEnabled, info.isLongClickable, info.isFocused)

        fun visible(): Boolean = b.width() >= MIN_SIDE && b.height() >= MIN_SIDE

        fun cx(): Int = (b.left + b.right) / 2

        fun cy(): Int = (b.top + b.bottom) / 2

        fun toJson(): JSONObject {
            val o = JSONObject().put("i", order).put("text", text).put("desc", desc).put("id", id).put("cls", cls)
                .put("bounds", JSONArray().put(b.left).put(b.top).put(b.right).put(b.bottom))
            for (k in FLAGS.indices) {
                if (flags[k]) {
                    o.put(FLAGS[k], true)
                }
            }
            if (info.isPassword) o.put("password",true).put("text","").put("desc","")
            // 滑块：最小、最大、现在的值（XML 里没有，只有这里回）。Java 版是 float 放宽成 double 写的，这里照样转成 Double
            val r = info.rangeInfo
            if (r != null) {
                o.put("range", JSONArray().put(r.min.toDouble()).put(r.max.toDouble()).put(r.current.toDouble()))
            }
            return o
        }
    }

    private fun str(s: CharSequence?): String = s?.toString() ?: ""

    fun norm(s: String?): String = NOISE.matcher(s ?: "").replaceAll("").lowercase(Locale.ROOT)

    /** 几个窗口的控件树摊平：和 TreeDumper 写 XML 的顺序、看得见的规则、裁范围的办法一样。 */
    fun flatten(roots: List<AccessibilityNodeInfo?>, width: Int, height: Int): List<N> {
        val out = ArrayList<N>()
        for (root in roots) {
            if (root == null) {
                continue
            }
            // 先父后子、从前往后：栈里倒着压子控件（控件和它外层在 out 里的位置）
            val stack = ArrayDeque<Pair<AccessibilityNodeInfo, Int>>()
            stack.push(root to -1)
            while (!stack.isEmpty()) {
                val (n, parent) = stack.pop()
                val r = Rect()
                n.getBoundsInScreen(r)
                if (!r.intersect(0, 0, width, height)) {
                    r.setEmpty()
                }
                val me = out.size
                out.add(N(n, r, parent, me))
                for (i in n.childCount - 1 downTo 0) {
                    val c = n.getChild(i)
                    if (c != null && c.isVisibleToUser) {
                        stack.push(c to me)
                    }
                }
            }
        }
        return out
    }

    private fun ownMatch(n: N, s: JSONObject, width: Int, height: Int): Boolean {
        if (s.has("text")) {
            val want = norm(s.optString("text"))
            if (want.isEmpty() || !(eq(n.text, want) || eq(n.desc, want))) {
                return false
            }
        }
        if (s.has("contains")) {
            val want = norm(s.optString("contains"))
            if (want.length < 2 || !(has(n.text, want) || has(n.desc, want))) {
                return false
            }
        }
        if (s.has("text_re")) {
            val p = Pattern.compile(s.optString("text_re"))
            if (!((n.text.isNotEmpty() && p.matcher(n.text).find()) || (n.desc.isNotEmpty() && p.matcher(n.desc).find()))) {
                return false
            }
        }
        if (s.has("id")) {
            val want = s.optString("id")
            val k = n.id.lastIndexOf(":id/")
            val tail = if (k >= 0) n.id.substring(k + 4) else n.id
            if (n.id != want && tail != want) {
                return false
            }
        }
        if (s.has("cls") && !n.cls.endsWith(s.optString("cls"))) {
            return false
        }
        if (s.has("pkg") && n.pkg != s.optString("pkg")) {
            return false
        }
        for (k in FLAGS.indices) {
            if (s.has(FLAGS[k]) && n.flags[k] != s.optBoolean(FLAGS[k])) {
                return false
            }
        }
        val area = s.optJSONArray("area")
        if (area != null && area.length() == 4) {
            val x = n.cx().toDouble()
            val y = n.cy().toDouble()
            if (!(area.optDouble(0) * width <= x && x <= area.optDouble(2) * width &&
                    area.optDouble(1) * height <= y && y <= area.optDouble(3) * height)) {
                return false
            }
        }
        val bounds = s.optJSONArray("bounds")
        if (bounds != null && (bounds.length() != 4 || bounds.optInt(0) != n.b.left || bounds.optInt(1) != n.b.top ||
                bounds.optInt(2) != n.b.right || bounds.optInt(3) != n.b.bottom)) {
            return false
        }
        return true
    }

    private fun eq(s: String, want: String): Boolean = s.isNotEmpty() && norm(s) == want

    private fun has(s: String, want: String): Boolean = s.isNotEmpty() && norm(s).contains(want)

    /** 满足条件的控件，从上到下、从左到右排；写了 index 只回那一个（没有就是空的）。没给条件（sel）是电脑那边写错了，报错。 */
    fun find(nodes: List<N>, sel: JSONObject?, width: Int, height: Int): List<N> {
        val s = sel ?: throw NullPointerException("没给条件（sel）")
        var hits: MutableList<N> = ArrayList()
        for (n in nodes) {
            if (n.visible() && ownMatch(n, s, width, height)) {
                hits.add(n)
            }
        }
        for (key in arrayOf("below", "above", "within")) {
            val sub = s.optJSONObject(key) ?: continue
            val anchors = find(nodes, sub, width, height)
            if (anchors.isEmpty()) {
                return ArrayList()
            }
            val a = anchors[0].b
            val kept = ArrayList<N>()
            for (n in hits) {
                val ok = when (key) {
                    "below" -> n.b.top >= a.bottom - EDGE
                    "above" -> n.b.bottom <= a.top + EDGE
                    else -> a.left <= n.b.left && a.top <= n.b.top && n.b.right <= a.right && n.b.bottom <= a.bottom &&
                        n.b != a
                }
                if (ok) {
                    kept.add(n)
                }
            }
            hits = kept
        }
        val inner = s.optJSONObject("has")
        if (inner != null) {
            val outer = HashSet<Int>()
            for (m in find(nodes, inner, width, height)) {
                var p = m.parent
                while (p >= 0) {
                    outer.add(p)
                    p = nodes[p].parent
                }
            }
            val kept = ArrayList<N>()
            for (n in hits) {
                if (outer.contains(n.order)) {
                    kept.add(n)
                }
            }
            hits = kept
        }
        hits.sortWith(Comparator.comparingInt<N> { it.b.top }.thenComparingInt { it.b.left }.thenComparingInt { it.order })
        if (s.has("index")) {
            val i = s.optInt("index")
            val one = ArrayList<N>()
            if (-hits.size <= i && i < hits.size) {
                one.add(hits[if (i < 0) hits.size + i else i])
            }
            return one
        }
        return hits
    }

    /** 点 n 时真正发点击的控件：自己能点就是自己，不然往上最近的能点的外层（最多 MAX_CLIMB 层），都不能点就是自己。 */
    fun clickTarget(nodes: List<N>, n: N): N {
        var cur: N? = n
        var k = 0
        while (cur != null && k <= MAX_CLIMB) {
            if (cur.flags[0]) {
                return cur
            }
            cur = if (cur.parent >= 0) nodes[cur.parent] else null
            k++
        }
        return n
    }

    /** 能滚动的控件里面积最大的（没给条件时滚它）。 */
    fun largestScrollable(nodes: List<N>): N? {
        var best: N? = null
        for (n in nodes) {
            if (n.visible() && n.flags[4] && (best == null ||
                    n.b.width().toLong() * n.b.height() > best.b.width().toLong() * best.b.height())) {
                best = n
            }
        }
        return best
    }

    fun toJson(hits: List<N>, limit: Int): JSONArray {
        val a = JSONArray()
        var i = 0
        while (i < hits.size && i < limit) {
            a.put(hits[i].toJson())
            i++
        }
        return a
    }
}
