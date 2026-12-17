package com.mobileuse.v0

import android.graphics.Rect
import android.view.accessibility.AccessibilityNodeInfo
import android.view.accessibility.AccessibilityWindowInfo
import java.util.ArrayDeque

/**
 * 把控件树写成和 `uiautomator dump` 一样的 XML，电脑上的 agent/screen.py 不用改就能读，两边好比对。
 * 照 uiautomator 的写法：看不见的子控件（isVisibleToUser 为 false）跳过；范围裁到屏幕以内，整个在屏幕外的写成 [0,0][0,0]。
 * 多写一项 editable（uiautomator 没有，screen.py 认它：能编辑的算输入框）。
 * 0.5.1（问答 155）：一次读树设上限。10/23 在微博上读出的树拼成字超过七千万个字，回给电脑时内存爆了、V0 崩溃，
 * 那一屏一闪而过，没复现出来是树里套了圈还是有特别长的字。现在控件最多 MAX_NODES 个、字最多 MAX_CHARS 个，
 * 每个属性最多 MAX_ATTR 个字（多出的写成「…」），读到已经写过的控件（树里套圈）就跳过；截断了在末尾留一句注释说为什么。
 * 平常的页面远到不了上限（同一个微博页 137 个控件、5 万个字）。
 */
internal object TreeDumper {
    const val MAX_NODES = 20000
    const val MAX_CHARS = 4_000_000
    const val MAX_ATTR = 2000

    /** 一次读树用掉的额度：写过哪些控件、写了几个、为什么截断（null 是没截断）、跳过了几处套圈。 */
    private class Budget {
        val seen = HashSet<AccessibilityNodeInfo>()
        var nodes = 0
        var cycles = 0
        var cut: String? = null

        fun full(sb: StringBuilder): Boolean {
            if (cut == null && nodes >= MAX_NODES) {
                cut = "nodes>$MAX_NODES"
            } else if (cut == null && sb.length >= MAX_CHARS) {
                cut = "chars>$MAX_CHARS"
            }
            return cut != null
        }
    }

    private fun tail(sb: StringBuilder, b: Budget): String {
        if (b.cut != null || b.cycles > 0) {
            sb.append("<!-- truncated: ").append(b.cut ?: "no")
                .append(", cycles skipped: ").append(b.cycles).append(" -->")
        }
        return sb.append("</hierarchy>").toString()
    }

    /** 当前活动窗口的控件树（和 uiautomator dump 读的一样）。 */
    fun dump(root: AccessibilityNodeInfo?, width: Int, height: Int, rotation: Int): String {
        val sb = head(rotation)
        val b = Budget()
        if (root != null) {
            node(sb, root, 0, width, height, b)
        }
        return tail(sb, b)
    }

    /** 屏幕上所有窗口的控件树，从底下一层到最上一层（弹框、输入法、通知栏这类别的窗口也在里面）。 */
    fun dumpAll(windows: List<AccessibilityWindowInfo>, width: Int, height: Int, rotation: Int): String {
        val sorted = windows.sortedBy { it.layer }
        val sb = head(rotation)
        val b = Budget()
        var i = 0
        for (w in sorted) {
            if (b.full(sb)) {
                break
            }
            val root = w.root
            if (root != null) {
                node(sb, root, i++, width, height, b)
            }
        }
        return tail(sb, b)
    }

    private fun head(rotation: Int): StringBuilder {
        val sb = StringBuilder(64 * 1024)
        sb.append("<?xml version='1.0' encoding='UTF-8' standalone='yes' ?><hierarchy rotation=\"").append(rotation).append("\">")
        return sb
    }

    /** 还没写完子控件的一层：控件、下一个要看的子控件、子控件个数。 */
    private class Frame(val node: AccessibilityNodeInfo) {
        val count = node.childCount
        var next = 0
    }

    /**
     * 写一个控件和它下面看得见的控件。网页的控件树能嵌几百层（问答 58：微博热搜页），0.3 以前用递归，
     * 读命令的线程开了 8MB 的栈也爆了（问答 101 补测微博热搜时 V0 崩了）；0.4 起用自己的栈，多深都行。
     */
    private fun node(sb: StringBuilder, root: AccessibilityNodeInfo, rootIndex: Int, width: Int, height: Int, b: Budget) {
        if (!b.seen.add(root)) {
            b.cycles++
            return
        }
        val stack = ArrayDeque<Frame>()
        open(sb, root, rootIndex, width, height)
        b.nodes++
        stack.push(Frame(root))
        while (!stack.isEmpty()) {
            val f = stack.peek()!!
            if (f.next >= f.count || b.full(sb)) {   // 超了上限：不再往下写，把已经打开的几层关上
                sb.append("</node>")
                stack.pop()
                continue
            }
            val i = f.next++
            val child = f.node.getChild(i)
            if (child != null && child.isVisibleToUser) {
                if (!b.seen.add(child)) {   // 写过的控件又出现了：树里套了圈，跳过
                    b.cycles++
                    continue
                }
                open(sb, child, i, width, height)
                b.nodes++
                stack.push(Frame(child))
            }
        }
    }

    /** 写一个控件的开头：<node 和它的属性，到 > 为止（子控件和 </node> 由 node 写）。 */
    @Suppress("DEPRECATION")   // isChecked：安卓 16 起换成了 getChecked，XML 照旧写真假
    private fun open(sb: StringBuilder, n: AccessibilityNodeInfo, index: Int, width: Int, height: Int) {
        sb.append("<node")
        attr(sb, "index", index.toString())
        attr(sb, "text", str(n.text))
        attr(sb, "resource-id", str(n.viewIdResourceName))
        attr(sb, "class", str(n.className))
        attr(sb, "package", str(n.packageName))
        attr(sb, "content-desc", str(n.contentDescription))
        attr(sb, "checkable", bool(n.isCheckable))
        attr(sb, "checked", bool(n.isChecked))
        attr(sb, "clickable", bool(n.isClickable))
        attr(sb, "enabled", bool(n.isEnabled))
        attr(sb, "focusable", bool(n.isFocusable))
        attr(sb, "focused", bool(n.isFocused))
        attr(sb, "scrollable", bool(n.isScrollable))
        attr(sb, "long-clickable", bool(n.isLongClickable))
        attr(sb, "password", bool(n.isPassword))
        attr(sb, "selected", bool(n.isSelected))
        attr(sb, "editable", bool(n.isEditable))
        val r = Rect()
        n.getBoundsInScreen(r)
        if (!r.intersect(0, 0, width, height)) {
            r.setEmpty()
        }
        attr(sb, "bounds", "[" + r.left + "," + r.top + "][" + r.right + "," + r.bottom + "]")
        sb.append('>')
    }

    private fun str(s: CharSequence?): String = s?.toString() ?: ""

    private fun bool(b: Boolean): String = if (b) "true" else "false"

    /** 写一个属性：转义 XML 的特殊字符，去掉 XML 1.0 不允许的控制字符；超过 MAX_ATTR 个字的截断，末尾写「…」。 */
    private fun attr(sb: StringBuilder, name: String, value: String) {
        sb.append(' ').append(name).append("=\"")
        val n = Math.min(value.length, MAX_ATTR)
        for (i in 0 until n) {
            when (val c = value[i]) {
                '&' -> sb.append("&amp;")
                '<' -> sb.append("&lt;")
                '>' -> sb.append("&gt;")
                '"' -> sb.append("&quot;")
                '\n' -> sb.append("&#10;")
                '\r' -> sb.append("&#13;")
                '\t' -> sb.append("&#9;")
                else -> if (c.code >= 0x20 && c.code != 0xFFFE && c.code != 0xFFFF) {
                    sb.append(c)
                }
            }
        }
        if (n < value.length) {
            sb.append('…')
        }
        sb.append('"')
    }
}
