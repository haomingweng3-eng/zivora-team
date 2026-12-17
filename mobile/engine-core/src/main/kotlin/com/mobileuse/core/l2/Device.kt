package com.mobileuse.core.l2

import com.mobileuse.core.l0.Clock
import com.mobileuse.core.l0.Dev
import com.mobileuse.core.l0.Element
import com.mobileuse.core.l0.NotFound
import com.mobileuse.core.l0.Phone
import com.mobileuse.core.l0.Py
import com.mobileuse.core.l0.Screen
import com.mobileuse.core.l0.Ui
import com.mobileuse.core.l0.asList
import com.mobileuse.core.l0.asMap
import com.mobileuse.core.l0.ok
import com.mobileuse.core.l0.req
import java.util.Base64

/** 手机读不了屏、动不了（V0 回错误）：循环照电脑上 RuntimeError 的规矩处理（读屏出错就结束，执行出错写进步骤）。 */
class DeviceError(message: String) : Exception(message)

/** 控件树读不到。permission 不为 null：是系统的权限框挡在前面（V0 读不到框里的控件），值是对用户说的话。 */
class NoTree(message: String, val permission: String? = null) : Exception(message)

/**
 * L2 循环动手机的那一层（agent/device.py 里 V0 模式那条路搬过来的）：截图、等画面停稳、读控件树、执行动作。
 * 都走 V0 的命令（手机上直接调服务，不走网络）；电脑那边走 adb 的几样（按回车键、拨滚轮的拖动）换成了 V0 的命令。
 * 和电脑上不一样的几处：
 * - 截图本来就是 V0 截的 JPEG（长边 1024），不再转成 PNG；
 * - 输入框不认无障碍的「回车」时，原来 adb 按回车键；这里点页面顶上的「搜索」（和 L0 一样）；
 * - 读不到控件树时看是不是系统的权限框挡着（V0 读不到权限框里的控件，只读得到窗口标题「允许“某 App”使用…?」），是就告诉循环；
 * - 打开 App 碰上关联启动框，V0 自己会点「30天内允许」再开一次（AppStartGuard），这里只等 App 到前台。
 */
class L2Device(val phone: Phone, val images: Images) {
    val width: Int get() = phone.width
    val height: Int get() = phone.height
    /** 上一次等画面停稳的情况（等了多久、最后两张差多少），循环记进每一步的 settle。 */
    var lastSettle: Map<String, Any?>? = null

    // ---------------------------------------------------------------- 读屏

    /** 截一张（JPEG，长边 1024）。截得太密被系统拒（无障碍服务截图至少隔 333 毫秒）就等一下再截。 */
    fun screenshot(): ByteArray {
        var last: Map<String, Any?> = emptyMap()
        repeat(2) {
            val r = phone.req("screenshot", "max_side" to SHOT_SIDE, "format" to "jpeg", "quality" to SHOT_QUALITY)
            (r["data"] as String?)?.let { return Base64.getDecoder().decode(it) }
            last = r
            if ((r["code"] as Number?)?.toInt() != 3) throw DeviceError("截图失败：${r["error"] ?: r}")
            Clock.sleep(0.35)
        }
        throw DeviceError("截图失败：${last["error"] ?: last}")
    }

    /**
     * 执行完动作后截一张画面停稳了的图：V0 先等 minWait 秒，再连着截小图比，相邻两张几乎一样就算停稳，最多等 maxWait 秒；
     * 停稳那一帧直接回来。回 (JPEG, 停稳了没有, 截了几张)。手机上截不了就再截一次。
     */
    fun screenshotStable(minWait: Double, maxWait: Double): Triple<ByteArray, Boolean, Int> {
        val r = phone.req("settle", "how" to "pixels", "min_ms" to Py.round(minWait * 1000), "timeout_ms" to Py.round(maxWait * 1000),
            "max_side" to SHOT_SIDE, "quality" to SHOT_QUALITY)
        val s = r["settle"].asMap()
        lastSettle = linkedMapOf("how" to "pixels", "waited_ms" to s["waited_ms"], "last_ratio" to s["last_ratio"])
        val data = s["data"] as String?
        if (data != null) return Triple(Base64.getDecoder().decode(data), s["settled"] == true, (s["shots"] as Number?)?.toInt() ?: 1)
        return Triple(screenshot(), false, (s["shots"] as Number?)?.toInt() ?: 0)
    }

    /**
     * 控件树：先等最近一个界面事件过去 300 毫秒（最多 2 秒，等不到也照样读）。读不到抛 NoTree；
     * 是系统的权限框挡在前面时 NoTree.permission 是对用户说的话。
     */
    fun dumpUi(): String {
        val r = phone.req("dump", "idle" to mapOf("how" to "events", "quiet_ms" to Dev.QUIET_MS, "timeout_ms" to 2000, "from_now" to false))
        if (r.ok()) return r["xml"] as String
        val title = r["active_window"].asMap()["title"] as String?
        val ask = Ui.permissionAsk(title) ?: permissionWindow()
        throw NoTree("V0 读控件树失败：${r["error"] ?: "读不到活动窗口"}", ask)
    }

    /** 屏幕上的窗口里有没有系统的权限框（包名是权限控制器，或者标题是「允许…」）：有就回对用户说的话。 */
    private fun permissionWindow(): String? {
        for (x in phone.req("windows")["windows"].asList()) {
            val m = x.asMap()
            Ui.permissionAsk(m["title"] as String?)?.let { return it }
            if ((m["package"] as String?) in com.mobileuse.core.l0.Safety.PERMISSION_PACKAGES) return Ui.PERMISSION_MSG
        }
        return null
    }

    /** 现在拿着焦点的窗口属于哪个 App（活动窗口的包名，没有包名回标题）。 */
    fun focusedPackage(): String = Dev.focusedPackage(phone)

    /** 软键盘弹出着就回它上沿的 y（像素），没弹出回 null。 */
    fun keyboardTop(): Int? {
        val tops = phone.req("windows")["windows"].asList().map { it.asMap() }.filter { (it["type"] as Number?)?.toInt() == 2 }
            .map { (it["bounds"].asList()[1] as Number).toInt() }.filter { it in 1 until height }
        return tops.minOrNull()
    }

    // ---------------------------------------------------------------- 执行

    /** 执行一个动作（已经校验过），回一句说明。控件编号不存在、App 找不到这类问题抛 ActionError；手机没做成抛 DeviceError。 */
    fun execute(action: Map<String, Any?>, screen: Screen?): String {
        return when (val a = action["action"]) {
            "click", "long_press" -> {
                val (x, y, what) = target(action, screen)
                tap(x.toDouble(), y.toDouble(), if (a == "click") null else 800)
                "${if (a == "click") "点了" else "长按了"}$what"
            }
            "type" -> {
                var what = ""
                if ("element" in action) {
                    val (x, y, w) = target(action, screen)
                    what = w
                    tap(x.toDouble(), y.toDouble())
                    Clock.sleep(0.3)   // 原来有焦点的输入框还没交出焦点时，会填进那一个
                }
                val enter = action["enter"] == true
                val r = phone.req("type", "text" to action["text"], "enter" to enter, "wait_ms" to if ("element" in action) 1500 else 300)
                if (!r.ok()) throw ActionError("没输进去（${r["error"] ?: r}）：先点一下要输入的框")
                var extra = ""
                if (enter && r["enter"] == false) extra = if (pressSearch()) "（这个输入框不认回车，点了顶上的「搜索」）" else ""
                "在${what.ifEmpty { "当前输入框" }}输入了「${action["text"]}」" + (if (enter) "并按了回车" else "") + extra
            }
            "scroll" -> if ("point" in action) scrollFrom(action) else scroll(action, screen)
            "back" -> {
                ok("back")
                "按了返回键"
            }
            "home" -> {
                ok("home")
                "回到了桌面"
            }
            "open_app" -> {
                val component = resolveApp(action["app"] as String)
                val r = phone.req("open", "component" to component)
                if (!r.ok()) throw DeviceError("V0 open 没做成：${r["error"] ?: r}")
                waitForeground(component.substringBefore('/'))
                "打开了 $component"
            }
            "wait" -> {
                val sec = (action["seconds"] as Number?)?.toDouble() ?: 2.0
                Clock.sleep(sec)
                "等了 ${Py.str(action["seconds"] ?: 2)} 秒"
            }
            "set_value" -> setValue(action, screen)
            else -> throw ActionError("$a 不在手机上执行")
        }
    }

    private fun ok(cmd: String, vararg kv: Pair<String, Any?>): Map<String, Any?> {
        val r = phone.req(cmd, *kv)
        if (!r.ok()) throw DeviceError("V0 $cmd 没做成：${r["error"] ?: r}")
        return r
    }

    private fun tap(x: Double, y: Double, ms: Int? = null) {
        ok("tap", "x" to Py.round(x), "y" to Py.round(y), "duration" to (ms ?: 50))
    }

    private fun swipe(x1: Double, y1: Double, x2: Double, y2: Double, ms: Int) {
        ok("swipe", "x1" to Py.round(x1), "y1" to Py.round(y1), "x2" to Py.round(x2), "y2" to Py.round(y2), "duration" to ms)
    }

    /** 打开 App 以后等它到前台（最多 3 秒）：关联启动框由 V0 自己点掉再开一次。 */
    private fun waitForeground(pkg: String, timeout: Double = 3.0) {
        val end = Clock.mono() + timeout
        while (Clock.mono() < end) {
            val cur = phone.req("current")
            if (pkg == cur["package"] || pkg == cur["active_package"]) return
            Clock.sleep(0.2)
        }
    }

    /** 输入框不认无障碍的「回车」：点页面顶上那一条里唯一写着「搜索」的（L0 的 Ui.pressSearch 一样的找法）。点了回 true。 */
    private fun pressSearch(): Boolean {
        val r = phone.req("find", "sel" to mapOf("text" to "搜索", "area" to listOf(0, 0, 1, 0.15)), "limit" to 5)
        if ((r["count"] as Number?)?.toInt() != 1) return false
        val r2 = phone.req("click", "sel" to mapOf("text" to "搜索", "area" to listOf(0, 0, 1, 0.15)))
        return r2.ok()
    }

    /** 给了起点：手指从这一点往 direction 的反方向滑半屏（比如从最上沿往下拉出通知栏）。 */
    private fun scrollFrom(action: Map<String, Any?>): String {
        val (sx, sy) = Actions.toPixels(action["point"].asList(), width, height)
        val (dx, dy) = mapOf("down" to (0 to -1), "up" to (0 to 1), "right" to (-1 to 0), "left" to (1 to 0)).getValue(action["direction"] as String)
        val ex = minOf(width - 1, maxOf(0, sx + dx * (width / 2)))
        val ey = minOf(height - 1, maxOf(0, sy + dy * (height / 2)))
        swipe(sx.toDouble(), sy.toDouble(), ex.toDouble(), ey.toDouble(), 400)
        val finger = mapOf((0 to -1) to "上", (0 to 1) to "下", (-1 to 0) to "左", (1 to 0) to "右").getValue(dx to dy)
        return "手指从坐标 ${PyJson.reprList(action["point"].asList())} 往${finger}滑了半屏"
    }

    private fun scroll(action: Map<String, Any?>, screen: Screen?): String {
        var (x1, y1, x2, y2) = if ("element" in action) element((action["element"] as Number).toInt(), screen).bounds.toList()
        else listOf(0, 0, width, height)
        var note = ""
        val kb = keyboardTop()
        if (kb != null && y2 > kb) {
            // 键盘弹出着：手指从键盘上滑过会被当成滑行输入打出字来。只在键盘上方滑；上方太窄就先收起键盘
            if (kb - y1 >= height / 5) {
                y2 = kb
                note = "（键盘弹出着，在键盘上方滑的）"
            } else {
                hideKeyboard()
                note = "（先收起了键盘）"
            }
        }
        val cx = Math.floorDiv(x1 + x2, 2)
        val cy = Math.floorDiv(y1 + y2, 2)
        val w = x2 - x1
        val h = y2 - y1
        val (start, end) = when (action["direction"]) {
            "down" -> (cx to y1 + Math.floorDiv(h * 3, 4)) to (cx to y1 + Math.floorDiv(h, 4))
            "up" -> (cx to y1 + Math.floorDiv(h, 4)) to (cx to y1 + Math.floorDiv(h * 3, 4))
            "right" -> (x1 + Math.floorDiv(w * 3, 4) to cy) to (x1 + Math.floorDiv(w, 4) to cy)
            else -> (x1 + Math.floorDiv(w, 4) to cy) to (x1 + Math.floorDiv(w * 3, 4) to cy)
        }
        swipe(start.first.toDouble(), start.second.toDouble(), end.first.toDouble(), end.second.toDouble(), 400)
        return "往${Ui.DIRS[action["direction"]]}翻了一页$note"
    }

    /** 按一下返回键收起软键盘（只在键盘弹出着时用：这时返回键只收键盘）。 */
    private fun hideKeyboard() {
        ok("back")
        Clock.sleep(0.3)
    }

    private fun element(i: Int, screen: Screen?): Element {
        if (screen == null || i !in screen.elements.indices) throw ActionError("当前屏幕没有编号 $i 的控件")
        return screen.elements[i]
    }

    /**
     * 要点的位置和一句说明。给了控件编号：键盘挡住了这个控件的中心，就点露出来的那截；全被挡住就先收起键盘。
     * 给了坐标：照点，说明里写上那里是什么（在键盘上就写键盘，否则写接住这一下的控件）。
     */
    private fun target(action: Map<String, Any?>, screen: Screen?): Triple<Int, Int, String> {
        val kb = keyboardTop()
        if ("element" in action) {
            val i = (action["element"] as Number).toInt()
            val e = element(i, screen)
            var x = e.cx
            var y = e.cy
            var what = "[$i] ${e.brief()}"
            if (kb != null && y >= kb) {
                if (kb - e.bounds[1] >= 20) {
                    y = Math.floorDiv(e.bounds[1] + kb, 2)
                } else {
                    hideKeyboard()
                    what += "（先收起了挡住它的键盘）"
                }
            }
            return Triple(x, y, what)
        }
        val p = action["point"].asList()
        val (x, y) = Actions.toPixels(p, width, height)
        if (kb != null && y >= kb) return Triple(x, y, "坐标 ${PyJson.reprList(p)}（键盘上）")
        val e = screen?.elementAt(x.toDouble(), y.toDouble())
        return Triple(x, y, "坐标 ${PyJson.reprList(p)}" + (if (e != null) "（${e.brief()}）" else ""))
    }

    // ---------------------------------------------------------------- 拨滚轮

    /**
     * 把数字滚轮拨到 value（agent/device.py 的 _set_value）：滚轮在控件树里只有当前值，先按「一格约是滚轮高度的五分之一」估，
     * 离得远先慢慢拖（停一下再松手，不甩）到差两格左右，剩下的一格一格点；每轮读回来看拨到几了、往哪边是加，最多 8 轮。
     * 问答 174：V0 的拖动往上拖两格只走了一格，所以每轮都读回来再补（和电脑上的做法一样）。
     */
    private fun setValue(action: Map<String, Any?>, screen0: Screen?): String {
        val screen = screen0 ?: Screen(dumpTree(), width, height)
        val wheel = if ("element" in action) element((action["element"] as Number).toInt(), screen) else {
            val (px, py) = Actions.toPixels(action["point"].asList(), width, height)
            screen.elementAt(px.toDouble(), py.toDouble(), cell = false)
        }
        val start = wheelValue(wheel)
            ?: throw ActionError("那里不是数字滚轮（控件树里读不到它当前的数），可以用 click 点滚轮上下露出的数字，一次挪一格")
        val target = Regex("\\d+").find(action["value"] as String)!!.value.toInt()
        val b = wheel!!.bounds
        val (x1, y1, x2, y2) = b.toList()
        val cx = Math.floorDiv(x1 + x2, 2).toDouble()
        val cy = (y1 + y2) / 2.0
        val row = (y2 - y1) / 5.0
        val top = maxOf(start, target)
        val unit: String? = wheelMatch(wheel)!!.group(2)
        var cycle: Int? = if (unit != null) WHEEL_CYCLE[unit] else if (top in 24..59) 60 else if (top <= 23) 24 else null
        fun gap(a: Int, c: Int): Int {
            val d = c - a
            val cy0 = cycle ?: return d
            return Math.floorMod(d + cy0 / 2, cy0) - cy0 / 2
        }
        var flip = false
        var cur = start
        var rounds = 0
        while (cur != target && rounds < 8) {
            val rows = gap(cur, target)
            val up = (rows > 0) != flip
            rounds++
            if (Math.abs(rows) > 4) {
                // 起点按在滚轮里面：往上拖从靠下处起，往下拖从靠上处起
                val sy = if (up) y2 - (y2 - y1) * 0.15 else y1 + (y2 - y1) * 0.15
                val dist = minOf((Math.abs(rows) - 1) * row, if (up) sy - 10 else height - 10 - sy)
                drag(cx, sy, cx, if (up) sy - dist else sy + dist)
            } else {
                repeat(Math.abs(rows)) {
                    tap(cx, if (up) cy + row else cy - row)
                    Clock.sleep(0.25)
                }
            }
            Clock.sleep(0.4)   // 等滚轮停稳、吸附到格子上
            val now = wheelValue(sameWheel(Screen(dumpTree(), width, height), b)) ?: break
            val moved = gap(cur, now)
            if (moved != 0 && (moved > 0) != (rows > 0)) flip = !flip   // 往反方向走了：这个滚轮下面是小的数
            else if (moved == 0 && Math.abs(rows) > 4) cycle = null   // 拖了没走：到头了，不转圈
            cur = now
        }
        val what = "把滚轮从 $start 拨到了 $cur"
        return if (cur == target) what else "$what（要的是 $target，拨了 $rounds 轮还没到）"
    }

    private fun dumpTree(): String = try {
        dumpUi()
    } catch (e: NoTree) {
        throw DeviceError(e.message ?: "读不到控件树")
    }

    /** 手指按下、分 8 步慢慢挪过去、停 0.3 秒再松手：松手时速度是 0，滚轮不会甩出去。 */
    private fun drag(x1: Double, y1: Double, x2: Double, y2: Double, steps: Int = 8) {
        val pts = (0..steps).map { i -> listOf(Py.round(x1 + (x2 - x1) * i / steps), Py.round(y1 + (y2 - y1) * i / steps)) }
        ok("drag", "points" to pts, "move_ms" to 500, "hold_ms" to 300)
    }

    // ---------------------------------------------------------------- App

    /** 桌面上能打开的 App：[(名字, 包名, 入口组件)]。 */
    fun appLabels(): List<Triple<String, String, String>> = phone.apps()

    /**
     * App 名字 → 启动用的组件名（agent/device.py 的 resolve_app）：先查手写的别名表，再查桌面上的真实名字：一模一样的优先；
     * 其次是说的包含在名字里，或者名字包含在说的里、只多一个字。对上好几个 App 就报出来，让模型写全名。
     */
    fun resolveApp(name: String): String {
        val apps = Dev.launchers(phone)
        val key = Py.strip(name).lowercase()
        for (t in listOf(key) + (APP_ALIASES[key] ?: emptyList())) {
            val pkg = t.substringBefore('/')
            val comps = apps[pkg] ?: continue
            if ('/' !in t) return comps[0]
            if (t in comps) return t
        }
        val labels = appLabels()
        if (labels.isNotEmpty()) {
            val k = normName(name)
            labels.firstOrNull { normName(it.first) == k }?.let { return it.third }
            val near = labels.filter { (label, _, _) ->
                val n = normName(label)
                n.isNotEmpty() && (k in n || n in k && k.codePointCount(0, k.length) - n.codePointCount(0, n.length) <= 1)
            }
            if (near.map { it.third.substringBefore('/') }.toSet().size == 1) return near[0].third
            if (near.isNotEmpty()) throw ActionError("「$name」对得上好几个 App：${near.map { it.first }.distinct().joinToString("、")}，写全名")
        }
        val hits = apps.keys.filter { key.replace(" ", "") in it }
        if (hits.size == 1) return apps.getValue(hits[0])[0]
        throw ActionError("找不到 App「$name」" + when {
            hits.isNotEmpty() -> "，可能是：${hits.joinToString(", ")}"
            labels.isNotEmpty() -> "，手机上装着的 App 里没有叫这个的"
            else -> "，手机上没装，换一个装着的 App"
        })
    }

    /** 包名（认不出回 null）。 */
    fun packageOf(app: String): String? = try {
        resolveApp(app).substringBefore('/')
    } catch (e: ActionError) {
        null
    }

    /** 手机上装着的 App 的名字（给模型挑）：exclude 里的包名不列；给了 only 就只列这几个包。 */
    fun installedApps(exclude: Set<String> = emptySet(), only: Set<String>? = null): List<String> =
        appLabels().filter { (_, pkg, _) -> pkg !in exclude && (only == null || pkg in only) }.map { it.first }.distinct()

    companion object {
        const val SHOT_SIDE = 1024
        const val SHOT_QUALITY = 90

        private fun normName(s: String) = Py.sub(Py.re("\\s+"), "", s).lowercase()

        /** 数字滚轮上的字：一个数，或者数后面跟时间、日期的单位（ColorOS 17 的「13时」「30分」「10分钟」「00秒钟」）。 */
        private val WHEEL = Py.re("(\\d{1,4})\\s*(小时|分钟|秒钟|时|点|分|秒|年|月|日|号)?")
        private val WHEEL_CYCLE = mapOf("小时" to 24, "时" to 24, "点" to 24, "分钟" to 60, "分" to 60, "秒钟" to 60, "秒" to 60,
            "年" to null, "月" to null, "日" to null, "号" to null)

        private fun wheelMatch(e: Element?): java.util.regex.Matcher? = Py.fullmatch(WHEEL, Py.strip(e?.names?.firstOrNull() ?: ""))

        fun wheelValue(e: Element?): Int? = wheelMatch(e)?.group(1)?.toInt()

        /** 拖完重新读的控件树里找回原来那个滚轮：和原来的范围重叠最多的、名字是数字的控件。 */
        private fun sameWheel(screen: Screen, b: IntArray): Element? {
            fun overlap(x: IntArray): Int = maxOf(0, minOf(x[2], b[2]) - maxOf(x[0], b[0])) * maxOf(0, minOf(x[3], b[3]) - maxOf(x[1], b[1]))
            return screen.elements.filter { wheelValue(it) != null && overlap(it.bounds) > 0 }.maxByOrNull { overlap(it.bounds) }
        }

        /** App 名字 → 包名，或者「包名/入口」（agent/device.py 的 _APPS）。 */
        private val APPS: List<Pair<List<String>, List<String>>> = listOf(
            listOf("设置", "系统设置", "settings", "system settings") to listOf("com.android.settings"),
            listOf("联系人", "通讯录", "contacts") to listOf("com.google.android.contacts", "com.android.contacts/.PeopleActivityAlias"),
            listOf("电话", "拨号", "phone", "dialer") to listOf("com.google.android.dialer", "com.android.contacts/.DialtactsActivityAlias"),
            listOf("时钟", "闹钟", "clock") to listOf("com.google.android.deskclock", "com.coloros.alarmclock"),
            listOf("信息", "短信", "messages") to listOf("com.google.android.apps.messaging", "com.android.mms"),
            listOf("日历", "calendar") to listOf("com.google.android.calendar", "com.coloros.calendar"),
            listOf("相机", "camera") to listOf("com.android.camera2", "com.oplus.camera"),
            listOf("浏览器", "browser") to listOf("com.android.chrome", "com.heytap.browser"),
            listOf("chrome") to listOf("com.android.chrome"),
            listOf("地图", "maps") to listOf("com.google.android.apps.maps", "com.autonavi.minimap"),
            listOf("高德地图", "高德") to listOf("com.autonavi.minimap"),
            listOf("文件", "文件管理", "files") to listOf("com.google.android.documentsui", "com.coloros.filemanager"),
            listOf("相册", "照片", "图库", "photos", "gallery") to listOf("com.google.android.apps.photos", "com.coloros.gallery3d"),
            listOf("天气", "weather") to listOf("com.coloros.weather2"),
            listOf("计算器", "calculator") to listOf("com.coloros.calculator"),
            listOf("便签", "笔记", "notes") to listOf("com.coloros.note"),
            listOf("电话本") to listOf("com.android.contacts/.PeopleActivityAlias"),
            listOf("微信", "wechat") to listOf("com.tencent.mm"),
            listOf("淘宝", "手机淘宝", "taobao") to listOf("com.taobao.taobao"),
            listOf("拼多多", "pinduoduo") to listOf("com.xunmeng.pinduoduo"),
            listOf("闲鱼") to listOf("com.taobao.idlefish"),
            listOf("支付宝", "alipay") to listOf("com.eg.android.AlipayGphone"),
            listOf("钱包") to listOf("com.finshell.wallet"),
            listOf("携程", "携程旅行", "ctrip") to listOf("ctrip.android.view"),
            listOf("同程", "同程旅行") to listOf("com.tongcheng.android"),
            listOf("今日头条", "头条") to listOf("com.ss.android.article.news"),
            listOf("哔哩哔哩", "b站", "bilibili") to listOf("tv.danmaku.bili"),
            listOf("番茄畅听") to listOf("com.xs.fm"),
            listOf("番茄小说", "番茄免费小说") to listOf("com.dragon.read"),
            listOf("微博", "weibo") to listOf("com.sina.weibo"),
            listOf("小红书", "xiaohongshu") to listOf("com.xingin.xhs"),
            listOf("抖音", "douyin") to listOf("com.ss.android.ugc.aweme"),
            listOf("快手") to listOf("com.smile.gifmaker"),
            listOf("腾讯视频") to listOf("com.tencent.qqlive"),
            listOf("爱奇艺") to listOf("com.qiyi.video"),
            listOf("优酷", "优酷视频") to listOf("com.youku.phone"),
            listOf("百度") to listOf("com.baidu.searchbox"),
            listOf("夸克") to listOf("com.quark.browser"),
            listOf("uc浏览器", "uc") to listOf("com.UCMobile"),
            listOf("1688", "阿里巴巴") to listOf("com.alibaba.wireless"),
        )
        val APP_ALIASES: Map<String, List<String>> = LinkedHashMap<String, List<String>>().also { m ->
            for ((names, targets) in APPS) for (n in names) m[n] = targets   // 和 Python 的字典推导一样：同名的后面的算
        }
    }
}
