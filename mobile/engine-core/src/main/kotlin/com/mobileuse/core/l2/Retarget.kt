package com.mobileuse.core.l2

import com.mobileuse.core.l0.Screen
import com.mobileuse.core.l0.asList

/**
 * 按字对准（问答 81，循环第五版；agent/loop.py 的 _retarget）：只给截图时模型点击、长按顺带写上要点的字，执行前在控件树里按字对准。
 * - 在桌面上、写的是打得开的 App 名字：换成 open_app；
 * - 模型的点落在的控件名字里本来就有这几个字：不动；不然在离那个点不远（屏幕高度的 12%）处找这几个字，找到就点在字上；
 * - open_app 认不出名字、桌面这一页上又有叫这个名字的图标：改成点它。
 * 对准发生在安全闸门之前，闸门查的是真正要点的东西。
 */
object Retarget {
    /** 回 (要执行的动作, 记一笔的 dict；没动过为 null)。 */
    fun apply(action: Map<String, Any?>, screen: Screen?, dev: L2Device): Pair<Map<String, Any?>, Map<String, Any?>?> {
        val a = action["action"]
        if (screen == null) return action to null
        val w = dev.width
        val h = dev.height
        val text = action["text"] as String?
        if ((a == "click" || a == "long_press") && "point" in action && !text.isNullOrEmpty()) {
            if (a == "click" && onLauncher(screen) && dev.packageOf(text) != null) {
                return linkedMapOf<String, Any?>("action" to "open_app", "app" to text) to
                    linkedMapOf("text" to text, "to" to "open_app", "from" to action["point"])
            }
            val (xi, yi) = Actions.toPixels(action["point"].asList(), w, h)
            val x = xi.toDouble()
            val y = yi.toDouble()
            val here = screen.elementAt(x, y)
            val want = Screen.normText(text)
            val spot = if (here != null && want.isNotEmpty()) here.textSpot(want) else null
            if (spot != null && (here!!.names.size <= 1 || spot[0] <= x && x <= spot[2] && spot[1] <= y && y <= spot[3])) {
                return action to linkedMapOf("text" to text, "found" to true, "moved" to false)
            }
            val hit = (if (spot != null) here!! to spot else screen.findText(text, x, y, Loop.SNAP_DIST * h))
                ?: return action to linkedMapOf("text" to text, "found" to false)
            val (e, b) = hit
            if (b[0] <= x && x <= b[2] && b[1] <= y && y <= b[3]) return action to linkedMapOf("text" to text, "found" to true, "moved" to false)
            val point = centerPoint(b, w, h)
            return LinkedHashMap(action).also { it["point"] = point } to
                linkedMapOf("text" to text, "found" to true, "moved" to true, "from" to action["point"], "to" to point, "element" to e.label())
        }
        if (a == "open_app" && onLauncher(screen) && dev.packageOf(action["app"] as String) == null) {
            val hit = screen.findText(action["app"] as String, w / 2.0, h / 2.0, h.toDouble())
            if (hit != null) {
                val (e, b) = hit
                return linkedMapOf<String, Any?>("action" to "click", "point" to centerPoint(b, w, h), "text" to action["app"]) to
                    linkedMapOf("text" to action["app"], "to" to "click", "element" to e.label())
            }
        }
        return action to null
    }

    private fun centerPoint(b: IntArray, w: Int, h: Int): List<Any?> =
        Actions.fromPixels(Math.floorDiv(b[0] + b[2], 2).toDouble(), Math.floorDiv(b[1] + b[3], 2).toDouble(), w, h)

    private fun onLauncher(screen: Screen) = "launcher" in screen.package_.lowercase()

    /** 按字对准了的，在「已经做过的步骤」里说一句。 */
    fun note(snap: Map<String, Any?>?): String {
        if (snap == null) return ""
        return when {
            snap["to"] == "open_app" -> "（在桌面上要点「${snap["text"]}」，直接打开了它）"
            snap["to"] == "click" -> "（open_app 认不出「${snap["text"]}」，点了桌面上叫这个名字的图标）"
            snap["moved"] == true -> "（按「${snap["text"]}」这几个字对准了位置）"
            else -> ""
        }
    }
}
