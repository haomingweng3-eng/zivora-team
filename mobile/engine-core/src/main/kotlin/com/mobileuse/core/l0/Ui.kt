package com.mobileuse.core.l0

/**
 * L0 在手机上动手的那一层（agent/ui.py 搬过来的，只留 V0 那条路）：找控件、等控件、点、输入、滚动、拨滑块、系统的全局动作。
 * 每一下点击先过安全闸门（Safety.check）；测试时不碰的 App（avoid）里不点；弹窗规则（popups.json）只许点关掉弹窗的按钮，也一样过闸门。
 * 和 Python 那边不一样的几处（10/29～10/31 那格，见项目计划）：
 * - 读控件树碰上「没有活动窗口」（窗口正在切、控制中心正在收起）那一下，不马上交还：隔 0.25 秒再读，1.5 秒还读不到才算；
 * - 读不到是因为系统的权限框挡在前面（V0 读不到权限框里的控件，只读得到窗口的标题「允许“某 App”使用…?」）：
 *   不等了，交还，说清是哪个 App 要什么权限（问答 159：技能原来只报「读不到控件树」）；
 * - 输入框不认无障碍的「回车」时，原来是 adb 按回车键；手机上点页面顶上的「搜索」；
 * - 收起控制中心原来是 adb 的 cmd statusbar collapse；手机上用全局的「收起通知栏」，没收干净再按一下返回。
 */
class Env(val phone: Phone, val data: L0Data)

class Ui(val env: Env, avoid: Collection<String> = emptyList()) {
    val p: Phone get() = env.phone
    val w: Int get() = p.width
    val h: Int get() = p.height
    val avoid: Set<String> = avoid.toSet()
    val trace = mutableListOf<String>()
    private val popupHits = HashMap<String, Int>()

    // ---------------------------------------------------------------- 读

    /** 活动窗口的控件树（V0 不等界面空闲，几十毫秒）。读不到见文件开头。 */
    fun xml(): String {
        val end = Clock.mono() + NO_WINDOW_WAIT
        while (true) {
            val r = p.req("dump")
            if (r.ok()) return r["xml"] as String
            val win = r["active_window"].asMap()
            val title = win["title"] as String?
            permissionAsk(title)?.let { throw Blocked("permission", it) }
            if (Clock.mono() >= end) {
                val why = (r["error"] as String?) ?: (if (!title.isNullOrEmpty()) "活动窗口读不到（「$title」）" else "没有活动窗口")
                permissionWindow()?.let { throw Blocked("permission", it) }
                throw NotFound("V0 读不到控件树：$why")
            }
            Clock.sleep(0.25)
        }
    }

    /** 屏幕上的窗口里有没有系统的权限框（包名是权限控制器，或者标题是「允许…」）：有就回对用户说的话。 */
    fun permissionWindow(): String? {
        for (x in p.req("windows")["windows"].asList()) {
            val m = x.asMap()
            val title = m["title"] as String?
            permissionAsk(title)?.let { return it }
            if ((m["package"] as String?) in Safety.PERMISSION_PACKAGES) return permissionAsk("") ?: PERMISSION_MSG
        }
        return null
    }

    fun screen(xml: String? = null): Screen = Screen(xml ?: xml(), w, h)

    fun find(sel: Map<String, Any?>, xml: String? = null): Pair<List<Node>, String> {
        val x = xml ?: xml()
        return Sel.find(Sel.parse(x), sel, w, h) to x
    }

    /** 等 sel 出现（gone 为 true 时等它没了），最多 timeout 秒：先在手机上等，再读一次控件树拿到控件（闸门要看整页）。 */
    fun wait(sel: Map<String, Any?>, timeout: Double = 1.5, gone: Boolean = false): Pair<List<Node>, String> {
        p.req("wait", "sel" to sel, "timeout_ms" to Py.round(timeout * 1000), "gone" to gone)
        return find(sel)
    }

    /** 几个条件里哪个先出现：回 (名字, 找到的控件, 控件树)，都没等到回 (null, [], 控件树)。 */
    fun waitAny(sels: Map<String, Map<String, Any?>>, timeout: Double = 2.0, interval: Double = 0.15): Triple<String?, List<Node>, String> {
        val end = Clock.mono() + timeout
        while (true) {
            val x = xml()
            val nodes = Sel.parse(x)
            for ((name, sel) in sels) {
                val hits = Sel.find(nodes, sel, w, h)
                if (hits.isNotEmpty()) return Triple(name, hits, x)
            }
            if (Clock.mono() >= end) return Triple(null, emptyList(), x)
            Clock.sleep(interval)
        }
    }

    class Current(val pkg: String, val activity: String, val activePackage: String, val recent: List<String>)

    /** 现在在哪：package（Activity 所在的包）、activity、active_package（活动窗口的包：拉下通知栏时是 systemui）。 */
    fun current(): Current {
        val r = p.req("current")
        return Current((r["package"] as String?).orEmpty(), (r["activity"] as String?).orEmpty(), (r["active_package"] as String?).orEmpty(),
            r["recent"].strList())
    }

    // ---------------------------------------------------------------- 闸门

    /** 点 node（或按 point 这个位置）之前过闸门：测试时不碰的 App 不点；Safety.check 拦下的抛 Blocked。 */
    fun gate(node: Node?, xml: String, long: Boolean = false, point: Pair<Int, Int>? = null) {
        val screen = Screen(xml, w, h)
        if (screen.package_ in avoid) throw Blocked("private_app", "这个 App 测试时不碰，交给你。")
        val (x, y) = point ?: (node!!.cx to node.cy)
        val action = mapOf("action" to if (long) "long_press" else "click", "point" to listOf(x * 1000.0 / w, y * 1000.0 / h))
        Safety.check(action, screen, w, h)?.let { throw Blocked(it.first, it.second) }
    }

    // ---------------------------------------------------------------- 动手

    /**
     * 点一下。给 sel：只找到一个才点（写了 index 的取那一个）；给 node：点它。先过闸门。
     * V0 对控件发点击（不行再按坐标），并核对点的还是闸门看过的那个（位置没变）。回点到的控件。
     * how：auto 先发点击动作、不行再按坐标；tap 直接按坐标。stable：给 V0 的认法（id、字这类不会动的），代替范围。
     */
    fun click(sel: Map<String, Any?>? = null, node: Node? = null, xml: String? = null, long: Boolean = false, how: String = "auto",
              what: String = "", stable: Map<String, Any?>? = null): Node {
        var n = node
        var x = xml
        if (n == null) {
            val (hits, x2) = find(sel!!, x)
            x = x2
            if (hits.isEmpty()) throw NotFound("没找到${what.ifEmpty { Sel.describe(sel) }}")
            if (hits.size > 1 && "index" !in sel) throw NotFound("${what.ifEmpty { Sel.describe(sel) }}找到 ${hits.size} 个，不知道点哪个")
            n = hits[0]
        }
        x = x ?: xml()
        gate(n, x, long)
        val r = if (stable != null) {
            p.req("click", "sel" to LinkedHashMap(stable).apply { put("index", 0) }, "how" to how, "long" to long)
        } else {
            val target = linkedMapOf<String, Any?>("bounds" to n.boundsList())
            if (n.text.isNotEmpty() || n.desc.isNotEmpty()) target["text"] = n.text.ifEmpty { n.desc }
            if (n.flag("clickable")) target["clickable"] = true
            target["index"] = 0
            p.req("click", "sel" to target, "expect_bounds" to n.boundsList(), "how" to how, "long" to long)
        }
        if (!r.ok()) throw NotFound("点${what.ifEmpty { n.label() }}没点成：${r["error"]}")
        trace.add("点了${what.ifEmpty { n.label() }}（${r["how"]}）")
        return n
    }

    /** 按坐标真按一下，先过闸门（拨滑块按刻度用）。 */
    fun tap(x: Int, y: Int, xml: String? = null, what: String = "") {
        val label = what.ifEmpty { "($x, $y)" }
        gate(null, xml ?: xml(), point = x to y)
        val r = p.req("tap", "x" to x, "y" to y)
        if (!r.ok()) throw NotFound("按${label}没按成：${r["error"]}")
        trace.add("按了$label")
    }

    /**
     * 往输入框里填字（替换原有的）。给 sel 就填那一个，不给就填有焦点的那个。
     * 会发消息的 App 里不按回车，能发评论的 App 里只在搜索框里按（回车可能直接发出去）。
     */
    fun type(text: String, sel: Map<String, Any?>? = null, enter: Boolean = false, pkg: String = "") {
        var doEnter = enter
        if (doEnter && (pkg in Safety.MESSAGING_PACKAGES || pkg in Safety.POSTING_PACKAGES)) {
            val nodes = Sel.parse(xml())
            val box = if (sel != null) Sel.find(nodes, sel, w, h) else nodes.filter { it.flag("focused") && it.flag("editable") }
            doEnter = Safety.enterOk(pkg, box.take(1).flatMap { listOf(it.text, it.desc, it.rid) },
                box.firstOrNull()?.let { (it.bounds[1] + it.bounds[3]) / 2.0 / h })
        }
        val args = linkedMapOf<String, Any?>("text" to text, "enter" to doEnter, "wait_ms" to 1500)
        if (sel != null) args["sel"] = sel
        val r = p.req("type", args)
        if (!r.ok()) throw NotFound("没输进去：${r["error"]}")
        trace.add("输入了「$text」" + if (doEnter) "并按了回车" else "")
        if (doEnter && r["enter"] == false) pressSearch()
    }

    /** 输入框不认无障碍的「回车」：点页面顶上那一条里写着「搜索」的按钮（原来是 adb 按回车键）。点了回 true。 */
    fun pressSearch(): Boolean {
        val x = xml()
        val hits = Sel.find(Sel.parse(x), mapOf("text" to "搜索", "area" to listOf(0, 0, 1, 0.15)), w, h)
            .map { Sel.clickTarget(it) }.distinct()
        if (hits.size != 1) {
            trace.add("这个输入框不认「回车」，页面顶上也没找到唯一的「搜索」")
            return false
        }
        click(node = hits[0], xml = x, what = "「搜索」（输入框不认回车）")
        return true
    }

    /** 翻页：direction 是想看的内容在哪边。V0 对能滚动的控件发滚动动作。回翻成了几次。 */
    fun scroll(direction: String = "down", sel: Map<String, Any?>? = null, times: Int = 1): Int {
        val args = linkedMapOf<String, Any?>("dir" to direction, "times" to times)
        if (sel != null) args["sel"] = sel
        val done = (p.req("scroll", args)["done"] as Number?)?.toInt() ?: 0
        trace.add("往${DIRS[direction]}翻了 $done 次")
        return done
    }

    /** 把滑块拨到 value（0～1 的比例）。回 (拨之前, 拨之后, 最小, 最大)。 */
    fun progress(sel: Map<String, Any?>, value: Double): List<Any?> {
        val r = p.req("progress", "sel" to sel, "value" to value)
        if (!r.ok()) throw NotFound("滑块没拨成：${r["error"]}")
        trace.add("把滑块拨到了 ${Py.round(value * 100)}%")
        return listOf(r["before"], r["after"], r["min"], r["max"])
    }

    /**
     * 打开 App（component 是「包名/入口」），等它到前台；回到没到。ColorOS 上刚被关掉的 App，关完几秒内第一次打开会被系统丢掉，
     * 所以过 2.5 秒还没到前台就再开一次。flags：clear_task（从主页重开）这类。
     */
    fun open(component: String, timeout: Double = 8.0, flags: List<String> = emptyList()): Boolean {
        val pkg = component.substringBefore('/')
        var end = Clock.mono() + timeout
        var last = 0.0
        while (true) {
            if (Clock.mono() - last > 2.5) {
                val args = linkedMapOf<String, Any?>("component" to component)
                if (flags.isNotEmpty()) args["flags"] = flags
                val r = p.req("open", args)
                if (!r.ok()) throw NotFound("打不开 $component：${r["error"]}")
                trace.add("打开了 $component" + if (last > 0) "（没到前台，再开一次）" else "")
                last = Clock.mono()
            }
            Clock.sleep(0.3)
            val c = current()
            if (pkg == c.pkg || pkg == c.activePackage) return true
            if (allowAppStart(c)) {
                end = maxOf(end, Clock.mono() + 4)
                last = 0.0
                Clock.sleep(0.3)
                continue
            }
            if (Clock.mono() >= end) return false
        }
    }

    /**
     * 问答 166 你授权了：让 V0 打开任何 App。碰上 ColorOS 的关联启动框，就点「30天内允许」（V0 0.6.1 起服务自己也会点，这里是兜底）。
     * 只认这一种框；别的授权框照旧过闸门交还。点了回 true。
     */
    fun allowAppStart(cur: Current? = null): Boolean {
        val c = cur ?: current()
        if (APP_START_PKG != c.pkg && APP_START_PKG != c.activePackage) return false
        val (hits, x) = find(mapOf("text_re" to APP_START_ASK))
        if (hits.isEmpty()) return false
        val ask = hits[0].text
        val (allow, _) = find(mapOf("text" to "30天内允许"), x)
        if (allow.isEmpty()) return false
        val r = p.req("click", "sel" to mapOf("text" to "30天内允许", "index" to 0))
        if (!r.ok()) return false
        trace.add("系统问「$ask」，点了「30天内允许」（问答 166 你授权的）")
        return true
    }

    fun back() {
        p.req("global", "name" to "back")
        trace.add("按了返回")
    }

    fun home() {
        p.req("global", "name" to "home")
        trace.add("回了桌面")
    }

    /** 系统的全局动作：recents、notifications、quick_settings、lock_screen、screenshot、dismiss_shade、back、home。 */
    fun globalAction(name: String): Boolean {
        val ok = p.req("global", "name" to name).ok()
        trace.add("系统动作 $name")
        return ok
    }

    /** 等画面停稳（V0 在手机上连着截小图比，问答 101）。 */
    fun settle(minMs: Int = 300, timeoutMs: Int = 2500) {
        p.req("settle", "how" to "pixels", "min_ms" to minMs, "timeout_ms" to timeoutMs, "shot" to false)
    }

    /** 收起通知栏、控制中心（见文件开头）。 */
    fun closeShade() {
        p.req("global", "name" to "dismiss_shade")
        Clock.sleep(0.3)
        if (current().activePackage == SYSTEMUI) {
            p.req("global", "name" to "back")
            trace.add("控制中心没收干净，按了一下返回")
        }
    }

    // ---------------------------------------------------------------- 弹窗规则

    /**
     * 照弹窗规则看一遍这一页：命中了就点（只点关掉一类的按钮，照样过闸门），回点了哪条规则的名字；没命中回 null。
     * sinceOpen：技能打开这个 App 过了几秒（规则写了 within_s 的只在这段时间里管）。
     */
    fun popups(pkg: String, sinceOpen: Double? = null, xml: String? = null): String? {
        val x = xml ?: xml()
        val nodes = Sel.parse(x)
        val rules = env.data.popups.filter { (popupHits[it["name"] as String] ?: 0) < ((it["max"] as Number?)?.toInt() ?: 2) }
        for ((rule, node) in popupHits(rules, nodes, pkg, sinceOpen, w, h)) {
            try {
                click(node = node, xml = x, what = "弹窗「${rule["name"]}」的${node.label()}")
            } catch (e: Blocked) {
                continue
            } catch (e: NotFound) {
                continue
            }
            val name = rule["name"] as String
            popupHits[name] = (popupHits[name] ?: 0) + 1
            return name
        }
        return null
    }

    companion object {
        const val NO_WINDOW_WAIT = 1.5
        val LAUNCHERS = setOf("com.android.launcher", "com.oppo.launcher", "com.oplus.launcher")
        const val SYSTEMUI = "com.android.systemui"
        const val APP_START_PKG = "com.oplus.securitypermission"
        const val APP_START_ASK = "mobile use V0.{0,3}想要打开"
        val DIRS = mapOf("down" to "下", "up" to "上", "left" to "左", "right" to "右")
        private val DISMISS = Py.re("^(跳过|跳过广告|点击跳过|关闭|关闭广告|取消|暂不|暂不更新|暂不升级|暂不开启|暂不需要|以后再说|下次再说|稍后|稍后再说|" +
            "我知道了|知道了|好的|不再提醒|不感兴趣|残忍拒绝|不了|忽略|跳过此版本|×|x|X)\\s*\\d{0,2}\\s*(s|S|秒)?([，,]?\\s*按钮)?$")

        /** 系统权限框的标题：「允许“抖音”使用位置信息?」「要允许“QQ音乐”录制音频吗？」。 */
        private val PERMISSION_TITLE = Py.re("允许.{0,3}[“\"「『](.{1,20}?)[”\"」』].{0,30}")
        const val PERMISSION_MSG = "手机弹出了系统的权限框，给不给要你自己选，选完说一声我接着做。"

        /** 窗口标题是系统的权限框：回对用户说的话（说清是哪个 App 要什么权限），不是回 null。 */
        fun permissionAsk(title: String?): String? {
            if (title.isNullOrEmpty()) return null
            val m = PERMISSION_TITLE.matcher(title)
            if (!m.find()) return null
            return "手机弹出了系统的权限框：「${Py.strip(title)}」。给不给要你自己选，选完说一声我接着做。"
        }

        /** 这一页命中了哪几条弹窗规则：回 [(规则, 要点的按钮)]，按规则的先后。 */
        fun popupHits(rules: List<Map<String, Any?>>, nodes: List<Node>, pkg: String, sinceOpen: Double?, w: Int, h: Int):
            List<Pair<Map<String, Any?>, Node>> {
            val out = mutableListOf<Pair<Map<String, Any?>, Node>>()
            for (rule in rules) {
                val apps = rule["apps"] ?: "all"
                if (apps != "all" && pkg !in apps.strList()) continue
                val within = rule["within_s"] as Number?
                if (within != null && (sinceOpen == null || sinceOpen > within.toDouble())) continue
                if (!rule["when"].asList().all { Sel.find(nodes, it.asMap(), w, h).isNotEmpty() }) continue
                if (rule["unless"].asList().any { Sel.find(nodes, it.asMap(), w, h).isNotEmpty() }) continue
                var hits = Sel.find(nodes, rule["click"].asMap(), w, h).filter {
                    small(it, rule, w, h) && !it.flag("checkable") && !it.cls.endsWith("Switch") && !it.cls.endsWith("CheckBox") &&
                        !it.cls.endsWith("ToggleButton")
                }
                hits = hits.filter { n -> n.names().any { Py.match(DISMISS, Py.strip(it)) != null } }
                if (hits.isNotEmpty()) out.add(rule to hits[0])
            }
            return out
        }

        private fun small(n: Node, rule: Map<String, Any?>, w: Int, h: Int): Boolean {
            val b = n.bounds
            return (b[2] - b[0]) <= ((rule["max_w"] as Number?)?.toDouble() ?: 1.0) * w &&
                (b[3] - b[1]) <= ((rule["max_h"] as Number?)?.toDouble() ?: 1.0) * h
        }
    }
}
