package com.mobileuse.core.l0

import java.time.ZonedDateTime

/**
 * L0：常见操作走直达入口，不叫模型（agent/l0.py 搬过来的）。认出来的（说法表）用系统意图、App 自己的链接一步到位，调起以后一定核对；
 * 认不出、拿不准、核对不上的，交给模型。三种结果见 Outcome。
 * 原来走 adb 的换成了手机上的做法（docs/architecture/adb-migration.md）：
 * - 意图、链接：V0 的 intent（原来是 am start）；
 * - 闹钟建没建上：系统只公开「下一个闹钟」（V0 的 alarm）：对得上就算；有更早的闹钟挡着时，打开闹钟列表读；
 * - 计时开没开起来：没有公开的接口，开完打开计时页，读「几点几分 响铃」（原来看时钟的计时服务开没开）；
 * - 建日程：V0 的 calendar（要日历权限，写进本机日历、带提醒）；没给权限就打开日历的新建页、填好交给模型核对着点保存。
 */
object L0 {
    const val CLOCK = "com.coloros.alarmclock"
    private const val MMS = "com.android.mms"
    private const val AMAP = "com.autonavi.minimap"
    private val DIALERS = setOf("com.android.contacts", "com.android.dialer", "com.google.android.dialer")
    private val HOMES = setOf("com.android.launcher", "com.oppo.launcher", "com.oplus.launcher")

    /** 入口 id → (包名, 名字, 链接)。 */
    val SEARCH_LINKS = mapOf(
        "bili" to Triple("tv.danmaku.bili", "哔哩哔哩", "bilibili://search?keyword={}"),
        "douyin" to Triple("com.ss.android.ugc.aweme", "抖音", "snssdk1128://search?keyword={}"),
        "toutiao" to Triple("com.ss.android.article.news", "今日头条", "snssdk143://search?keyword={}"),
        "weibo" to Triple("com.sina.weibo", "微博", "sinaweibo://searchall?q={}"),
        "xhs" to Triple("com.xingin.xhs", "小红书", "xhsdiscover://search/result?keyword={}"),
        "taobao" to Triple("com.taobao.taobao", "淘宝", "taobao://s.taobao.com/search?q={}"),
        "pdd" to Triple("com.xunmeng.pinduoduo", "拼多多", "pinduoduo://com.xunmeng.pinduoduo/search_result.html?search_key={}"),
        "fanqie" to Triple("com.xs.fm", "番茄畅听", "novelfm3040://search?keyword={}"),
        "xianyu" to Triple("com.taobao.idlefish", "闲鱼", "fleamarket://searchresult?keyword={}"),
    )
    private val TYPE_AFTER_LINK = setOf("fanqie")

    /** 设置的几页：页 → (意图, 落到的包名, 核对的字)。 */
    val SETTINGS_PAGES = mapOf(
        "蓝牙" to Triple("android.settings.BLUETOOTH_SETTINGS", "com.oplus.wirelesssettings", "蓝牙"),
        "WLAN" to Triple("android.settings.WIFI_SETTINGS", "com.oplus.wirelesssettings", "WLAN|Wi-?Fi"),
        "无障碍" to Triple("android.settings.ACCESSIBILITY_SETTINGS", "com.android.settings", "无障碍|辅助"),
        "定位" to Triple("android.settings.LOCATION_SOURCE_SETTINGS", "com.android.settings", "定位|位置"),
        "声音" to Triple("android.settings.SOUND_SETTINGS", "com.android.settings", "声音|音量"),
        "显示" to Triple("android.settings.DISPLAY_SETTINGS", "com.android.settings", "亮度|显示"),
        "电池" to Triple("android.intent.action.POWER_USAGE_SUMMARY", "com.oplus.battery", "电池|电量"),
    )

    /**
     * 认指令：说法表认得出、有把握的回 Plan（by 是 table），认不出、说不准回 null。
     * 给了 l1（手机上的自训 L1，11/1～11/2 搬进来的，问答 179）的话，说法表认不出、说不准的问 L1：有把握的回它认的 Plan
     * （by 是 l1），没把握、出错都回 null；L1 认的结果放进 info["l1"]（会话层拿去记日志）。
     */
    fun parse(text: String, now: ZonedDateTime, apps: Map<String, String>, session: Phrases.SessionView?, inSession: Boolean,
              info: MutableMap<String, Any?>? = null, l1: com.mobileuse.core.l1.Recognizer? = null): Plan? {
        val t = Normalize.normalize(text)
        if (t.isEmpty()) return null
        val r = Phrases.recognize(text, now, apps, session, inSession)
        info?.set("table", r)
        r.plan?.let {
            it.said = t
            return it
        }
        if (l1 != null) {
            val res = l1.recognize(text, apps, session, inSession, now)
            info?.set("l1", res)
            val plan = res["plan"] as Plan?
            if (plan != null) plan.said = t
            return plan
        }
        return null
    }

    // ---------------------------------------------------------------- 调起、核对

    private fun screen(env: Env): Screen? = try {
        Screen(Dev.dumpUi(env.phone), env.phone.width, env.phone.height)
    } catch (e: NotFound) {
        null
    }

    private fun words(env: Env): String = screen(env)?.elements?.joinToString(" ") { it.label() } ?: ""

    /** 活动窗口是系统的权限框（包名是权限控制器，或者没包名、标题是「允许…」）。 */
    fun isPermission(fp: String): Boolean = fp in Safety.PERMISSION_PACKAGES || Ui.permissionAsk(fp) != null

    private class Waited(val ok: Boolean, val pkg: String, val seen: String)

    /**
     * 等前台到了 packages 里的一个，并且（给了 text）控件树里有这些字（正则），或者（给了 check）check(控件列表) 回了东西。
     * 系统的权限框弹出来就马上回。
     */
    private fun waitFor(env: Env, packages: Set<String>, text: String? = null, timeout: Double = 8.0, check: ((Screen) -> String?)? = null): Waited {
        val end = Clock.mono() + timeout
        var pkg: String
        var seen = ""
        while (true) {
            pkg = Dev.focusedPackage(env.phone)
            if (isPermission(pkg)) return Waited(false, pkg, "")
            if (pkg in packages) {
                if (text == null && check == null) return Waited(true, pkg, "")
                if (check != null) {
                    val s = screen(env)
                    val hit = if (s != null) check(s) else null
                    if (!hit.isNullOrEmpty()) return Waited(true, pkg, hit)
                } else {
                    seen = words(env)
                    if (Py.search(text!!, seen)) return Waited(true, pkg, seen.take(160))
                }
            }
            if (Clock.mono() >= end) return Waited(false, pkg, seen.take(160))
            Clock.sleep(0.5)
        }
    }

    /** 弹了系统的权限框：留给用户选（关掉它会被记成「不允许」），交还。 */
    private fun permission(pkg: String, out: Outcome): Outcome {
        out.status = "handback"
        out.reason = "permission"
        out.message = Ui.permissionAsk(pkg) ?: "手机弹出了权限请求，要你自己选，选完说一声我接着做。"
        out.checked = "前台是权限框 $pkg"
        return out
    }

    /** 调起了但核对不上：不说做完了，交给模型看一眼再接着做。 */
    private fun notChecked(out: Outcome, note: String, action: Map<String, Any?>? = null): Outcome {
        out.status = "handover"
        out.note = note
        out.action = action
        out.checked = out.checked.ifEmpty { "没核对上" }
        return out
    }

    private fun intent(env: Env, out: Outcome, action: String, data: String? = null, extras: List<List<Any?>> = emptyList(),
                       flags: List<String> = emptyList()): Boolean {
        out.commands.add("intent $action" + (data?.let { " $it" } ?: "") + if (extras.isNotEmpty()) " ${Phrases.pyRepr(extras)}" else "")
        val r = Dev.intent(env.phone, action, data, extras, flags)
        if (!r.ok()) out.commands.add("没打开：${r["error"]}")
        return r.ok()
    }

    /** 照 parse 认出的 Plan 调起入口、核对结果，回 Outcome；这个入口这次用不了回 null（交给模型）。 */
    fun execute(plan: Plan, env: Env, now: ZonedDateTime, avoid: Collection<String> = emptyList(), session: ListHolder? = null): Outcome? {
        if (plan.skill in General.NAMES) return General.execute(plan, env, now, avoid, session)
        if (plan.skill == "skill") {
            val sk = env.data.skills.first { it["id"] == plan.slots["id"] }
            if (sk["app"] in avoid) return null
            return Skills.run(sk, plan.slots.filterKeys { it != "id" }, env, avoid)
        }
        val a = avoid.toSet()
        return try {
            when (plan.skill) {
                "alarm" -> doAlarm(plan, env, now)
                "timer" -> doTimer(plan, env, now)
                "calendar" -> doCalendar(plan, env, now)
                "dial" -> doDial(plan, env)
                "sms" -> doSms(plan, env)
                "search" -> doSearch(plan, env, a)
                "route" -> doRoute(plan, env)
                "poi" -> doPoi(plan, env)
                "settings" -> doSettings(plan, env)
                "home" -> doHome(env)
                "show_alarms" -> doShowAlarms(plan, env)
                "find_setting" -> doFindSetting(plan, env)
                "open_app" -> doOpen(plan, env, a)
                else -> null
            }
        } catch (b: Blocked) {
            Outcome("handback", message = b.message, reason = b.reason, checked = "安全闸门拦下")
        } catch (e: NotFound) {
            Outcome.handover("L0 做「${plan.said.ifEmpty { plan.skill }}」做到一半走不下去：${e.message}；看一下现在的页面再接着做", checked = e.message ?: "")
        }
    }

    // ---- 闹钟

    private fun key(t: ZonedDateTime): String = String.format("%04d-%02d-%02d %02d:%02d", t.year, t.monthValue, t.dayOfMonth, t.hour, t.minute)

    /** 下一个闹钟（V0 的 alarm）：「2026-10-08 07:30」这样的写法；没有回 null。 */
    private fun nextAlarm(env: Env): String? = env.phone.req("alarm")["next"]?.asMap()?.get("local") as String?

    /** 闹钟列表里有没有这个钟点、开着的（下一个闹钟比它早、看不到它时才读列表）。 */
    private fun inAlarmList(env: Env, at: ZonedDateTime, out: Outcome): Boolean {
        intent(env, out, "android.intent.action.SHOW_ALARMS")
        val hm = L0Time.hm(at)
        val w = waitFor(env, setOf(CLOCK), timeout = 5.0, check = { s ->
            if (s.elements.any { e -> e.names.any { Py.squash(it) == hm || Py.squash(it) == hm.removePrefix("0") } }) "有" else null
        })
        if (!w.ok) return false
        val x = try { Dev.dumpUi(env.phone) } catch (e: NotFound) { return false }
        val nodes = Sel.parse(x)
        for (n in nodes) {
            if (n.text != hm && n.text != hm.removePrefix("0")) continue
            val row = nodes.filter { it.visible && it.flag("checkable") && it.bounds[1] < n.bounds[3] + 200 && it.bounds[3] > n.bounds[1] - 200 }
            if (row.isEmpty() || row.any { it.flag("checked") }) return true
        }
        return false
    }

    private fun doAlarm(plan: Plan, env: Env, now: ZonedDateTime): Outcome {
        val at = plan.time("at")
        val label = plan.str("label")
        val out = Outcome("done")
        val k = key(at)
        val whenSaid = L0Time.sayTime(at, now)
        val next = nextAlarm(env)
        if (next == k) {
            out.message = "${whenSaid}已经有一个闹钟了，没再重复设。"
            out.checked = "下一个闹钟本来就是 $k"
            return out
        }
        if (next != null && next < k && inAlarmList(env, at, out)) {
            out.message = "${whenSaid}已经有一个闹钟了，没再重复设。"
            out.checked = "闹钟列表里本来就有 ${L0Time.hm(at)} 开着的"
            return out
        }
        val extras = mutableListOf<List<Any?>>(listOf("i", "android.intent.extra.alarm.HOUR", at.hour),
            listOf("i", "android.intent.extra.alarm.MINUTES", at.minute), listOf("b", "android.intent.extra.alarm.SKIP_UI", true))
        if (label.isNotEmpty()) extras.add(listOf("s", "android.intent.extra.alarm.MESSAGE", label))
        intent(env, out, "android.intent.action.SET_ALARM", extras = extras)
        repeat(12) {
            Clock.sleep(0.5)
            val n = nextAlarm(env)
            if (n == k) {
                out.message = "好了，${whenSaid}的闹钟设好了。"
                out.checked = "下一个闹钟是 $k"
                return out
            }
            if (n != null && n < k) {   // 有更早的闹钟挡着：看不到新建的这个，去列表里读
                if (inAlarmList(env, at, out)) {
                    out.message = "好了，${whenSaid}的闹钟设好了。"
                    out.checked = "闹钟列表里有 ${L0Time.hm(at)} 开着的（下一个闹钟是更早的 $n）"
                    return out
                }
                return notChecked(out, "用直达入口设了${whenSaid}的闹钟，闹钟列表里没核对上；已经打开了闹钟列表。看一下有没有这个闹钟：有就说做完了，没有再设，别重复建",
                    Outcome.openApp("时钟"))
            }
        }
        intent(env, out, "android.intent.action.SHOW_ALARMS")
        return notChecked(out, "用直达入口设了${whenSaid}的闹钟，但没核对上；已经打开了闹钟列表。看一下有没有这个闹钟：有就说做完了，没有再设，别重复建",
            Outcome.openApp("时钟"))
    }

    // ---- 计时：系统意图直接开始；开完打开计时页，读「几点几分 响铃」核对（时钟的计时服务开没开，手机上没有公开的接口能看）

    private fun ringPattern(ring: ZonedDateTime): String {
        val hms = listOf(0L, 1L, -1L).joinToString("|") { L0Time.hm(ring.plusMinutes(it)) }
        return "(?<!\\d)(?:$hms)\\s*响铃"
    }

    private fun doTimer(plan: Plan, env: Env, now: ZonedDateTime): Outcome {
        val sec = plan.int("seconds")
        val label = plan.str("label")
        val out = Outcome("done")
        val extras = mutableListOf<List<Any?>>(listOf("i", "android.intent.extra.alarm.LENGTH", sec), listOf("b", "android.intent.extra.alarm.SKIP_UI", true))
        if (label.isNotEmpty()) extras.add(listOf("s", "android.intent.extra.alarm.MESSAGE", label))
        intent(env, out, "android.intent.action.SET_TIMER", extras = extras)
        val ring = now.plusSeconds(sec.toLong())
        Clock.sleep(0.5)
        val fp = Dev.focusedPackage(env.phone)
        if (isPermission(fp)) return permission(fp, out)
        intent(env, out, "android.intent.action.SHOW_TIMERS")   // 翻到计时页，让用户看到在倒数
        val w = waitFor(env, setOf(CLOCK), ringPattern(ring), timeout = 4.0)
        if (isPermission(w.pkg)) return permission(w.pkg, out)
        if (w.ok) {
            out.checked = "计时页上有 ${L0Time.hm(ring)} 前后响铃的计时"
            out.message = if (label.isNotEmpty()) "好了，${L0Time.saySeconds(sec)}后响铃，提醒你$label（时钟的计时器上不显示「$label」）。"
            else "好了，计时 ${L0Time.saySeconds(sec)}，开始了。"
            return out
        }
        return notChecked(out, "用直达入口开了 ${L0Time.saySeconds(sec)} 的计时，但计时页上没核对到；已经打开了计时页。看一下有没有 ${L0Time.hm(ring)} 前后响铃的计时：" +
            "有就说做完了，没有再开，别重复开", Outcome.openApp("时钟"))
    }

    // ---- 日程：写进本机日历（带提醒）；没有日历权限就打开新建日程页

    private fun doCalendar(plan: Plan, env: Env, now: ZonedDateTime): Outcome? {
        val at = plan.time("at")
        val title = plan.str("title").replace("\"", "")
        val out = Outcome("done")
        val whenSaid = L0Time.sayTime(at, now)
        val ms = at.toInstant().toEpochMilli()
        val r = env.phone.req("calendar", "op" to "add", "title" to title, "start_ms" to ms, "end_ms" to ms + 3600_000, "tz" to "Asia/Shanghai",
            "reminder_min" to 0)
        out.commands.add("calendar add「$title」$ms")
        if (r.ok()) {
            if (r["existed"] == true) {
                out.message = "日历里${whenSaid}已经有「$title」了，没再重复记。"
                out.checked = "日历里本来就有 _id=${r["id"]}"
                return out
            }
            out.message = "记好了：$whenSaid「$title」，到时候提醒你。"
            out.checked = "日历里有 _id=${r["id"]}，" + if (r["reminder"] == true) "带提醒" else "提醒没加上"
            return out
        }
        if (r["error"] == "no_local_calendar") return null   // 找不到本机日历：交给模型用日历 App 建
        intent(env, out, "android.intent.action.INSERT", data = "content://com.android.calendar/events",
            extras = listOf(listOf("s", "title", title), listOf("l", "beginTime", ms), listOf("l", "endTime", ms + 3600_000)))
        out.checked = "直接写日程没成（${r["error"]}）"
        return notChecked(out, "直接写日程没成（${if (r["error"] == "no_permission") "没有日历权限" else r["error"]}）；已经用日历的入口打开了新建日程的页面" +
            "（标题「$title」、$whenSaid 都填好了），核对一下再点保存", Outcome.openApp("日历"))
    }

    // ---- 拨号、短信：填好，最后一下交给用户

    private fun digitsRe(num: String): String = num.map { Py.escape(it.toString()) }.joinToString("\\D?")

    private fun doDial(plan: Plan, env: Env): Outcome {
        val num = plan.str("number")
        val out = Outcome("handback", reason = "irreversible")
        intent(env, out, "android.intent.action.DIAL", data = "tel:$num")
        val w = waitFor(env, DIALERS, digitsRe(num), timeout = 6.0)
        if (w.ok) {
            out.message = "$num 已经填在拨号盘上了，要打就按拨号键。"
            out.checked = "拨号盘上有这个号码"
            return out
        }
        if (isPermission(w.pkg)) return permission(w.pkg, out)
        return notChecked(out, "用直达入口打开拨号盘填 $num，没核对上；看一下现在在哪，号码填好后交给用户按拨号")
    }

    private fun doSms(plan: Plan, env: Env): Outcome {
        val num = plan.str("number")
        val body = plan.str("body")
        val out = Outcome("handback", reason = "irreversible")
        intent(env, out, "android.intent.action.SENDTO", data = "smsto:$num", extras = listOf(listOf("s", "sms_body", body)))
        val w = waitFor(env, setOf(MMS), Py.escape(body.take(12)), timeout = 6.0)
        if (w.ok) {
            out.message = "短信写好了：发给 $num，内容「$body」。确认没问题你按发送。"
            out.checked = "短信编辑页上有这段内容"
            return out
        }
        if (isPermission(w.pkg)) return permission(w.pkg, out)
        return notChecked(out, "用直达入口写短信（发给 $num，内容「$body」）没核对上；看一下现在在哪，写好以后交给用户按发送")
    }

    // ---- App 的搜索页、高德

    private val SEARCH_PAGE = Py.re("历史搜索|搜索历史|历史记录|猜你想搜|最近搜索|搜索发现")
    private val SEARCH_HEAD = Py.re("^(?:搜索框|搜索)")

    /** 顶上的搜索栏里是不是这个词：是就回那个控件的写法，不是回 null（问答 107 的核对法）。 */
    fun inSearchBar(screen: Screen, kw: String): String? {
        val h = screen.height
        for (e in screen.elements) {
            val b = e.bounds
            if (SEARCH_PAGE.matcher(e.label()).find() && (b[1] + b[3]) / 2.0 < h * 0.5 && b[3] - b[1] < h * 0.2) return null
        }
        val want = Screen.normText(kw)
        for (e in screen.elements) {
            val b = e.bounds
            val mid = (b[1] + b[3]) / 2.0
            if (!(h * 0.03 < mid && mid < h * 0.13) || b[3] - b[1] > h * 0.1) continue
            for (name in e.names + listOfNotNull(e.desc.ifEmpty { null })) {
                if (Py.sub(SEARCH_HEAD, "", Screen.normText(name)) == want) return e.label()
            }
        }
        return null
    }

    /** 搜索页的搜索框：顶上那一条里唯一的输入框；顶上没有，就取整页唯一的输入框。没有、或者不止一个，回 null。 */
    private fun searchBox(screen: Screen): Element? {
        val h = screen.height
        val boxes = screen.elements.filter { it.kind == "输入框" }
        val top = boxes.filter { val m = (it.bounds[1] + it.bounds[3]) / 2.0; h * 0.03 < m && m < h * 0.13 }
        if (top.size == 1) return top[0]
        return if (boxes.size == 1) boxes[0] else null
    }

    /** 点搜索框（按它的中心按一下）、输入、按回车；不认回车就点「搜索」。做了回 true（还要核对），找不到唯一的搜索框、输不进去回 false。 */
    private fun typeSearch(env: Env, out: Outcome, kw: String, enter: Boolean = true): Boolean {
        val s = screen(env) ?: return false
        val box = searchBox(s) ?: return false
        Dev.tap(env.phone, box.cx.toDouble(), box.cy.toDouble())
        Clock.sleep(0.3)
        val r = env.phone.req("type", "text" to kw, "enter" to enter, "wait_ms" to 1500)
        if (!r.ok()) {
            out.commands.add("输不进去：${r["error"]}")
            return false
        }
        out.commands.add("在${box.label()}输入了「$kw」" + if (enter) "并按了回车" else "")
        if (enter && r["enter"] == false) tapSearchButton(env, out)
        return true
    }

    /** 回车没搜起来时，点顶上那一条里写着「搜索」的按钮。点了回 true。 */
    private fun tapSearchButton(env: Env, out: Outcome): Boolean {
        val s = screen(env) ?: return false
        val h = s.height
        for (e in s.elements) {
            val m = (e.bounds[1] + e.bounds[3]) / 2.0
            if (e.interactive && h * 0.03 < m && m < h * 0.13 && (e.names + e.desc).any { Screen.normText(it) == "搜索" }) {
                Dev.tap(env.phone, e.cx.toDouble(), e.cy.toDouble())
                out.commands.add("点了${e.label()}")
                return true
            }
        }
        return false
    }

    private fun doSearch(plan: Plan, env: Env, avoid: Set<String>): Outcome? {
        val (pkg, label, link) = SEARCH_LINKS.getValue(plan.str("app"))
        if (pkg in avoid) return null
        val kw = plan.str("keyword")
        val out = Outcome("done")
        intent(env, out, "android.intent.action.VIEW", data = link.replace("{}", Skills.quote(kw)))
        val onBar = { s: Screen -> inSearchBar(s, kw) }
        var typed = false
        if (plan.str("app") in TYPE_AFTER_LINK) {   // 链接只打开搜索页：等搜索框出来，自己输入
            val w = waitFor(env, setOf(pkg), timeout = 10.0, check = { s -> searchBox(s)?.kind })
            if (isPermission(w.pkg)) return permission(w.pkg, out)
            typed = w.ok && typeSearch(env, out, kw)
        }
        var w = waitFor(env, setOf(pkg), timeout = if (typed) 8.0 else 12.0, check = onBar)
        if (!w.ok && w.pkg == pkg && !typed && typeSearch(env, out, kw)) {
            typed = true
            w = waitFor(env, setOf(pkg), timeout = 8.0, check = onBar)
        }
        if (!w.ok && w.pkg == pkg && typed && tapSearchButton(env, out)) w = waitFor(env, setOf(pkg), timeout = 6.0, check = onBar)
        if (isPermission(w.pkg)) return permission(w.pkg, out)
        val seen = if (typed && w.ok) "${w.seen}（词是自己在搜索框里输入的）" else w.seen
        val action = Outcome.openApp(label)
        if (w.ok && plan.rest.isEmpty()) {
            out.message = "在${label}搜了「$kw」，结果页打开了。"
            out.checked = "顶上搜索栏里是这个词：$seen"
            return out
        }
        if (w.ok) {
            out.status = "handover"
            out.action = action
            out.checked = "顶上搜索栏里是这个词：$seen"
            out.note = "用直达入口打开了$label，搜了「$kw」，现在是搜索结果页；接着做剩下的：${plan.rest}"
            return out
        }
        if (w.pkg == pkg) {
            return notChecked(out, "用直达入口打开了${label}搜「$kw」，但顶上的搜索栏里没核对到这个词（可能只打开了搜索页、词没带进去）；看一下现在在哪，再接着做", action)
        }
        return notChecked(out, "用直达入口打开${label}的搜索没成功（现在在 ${w.pkg.ifEmpty { "不知道哪" }}）；照平常的办法做")
    }

    private fun doRoute(plan: Plan, env: Env): Outcome {
        val place = plan.str("place")
        val out = Outcome("handover", action = Outcome.openApp("高德地图"))
        intent(env, out, "android.intent.action.VIEW",
            data = "amapuri://route/plan/?sourceApplication=mobileuse&dname=${Skills.quote(place)}&dev=0&t=${plan.int("t")}")
        val w = waitFor(env, setOf(AMAP), Py.escape(place.take(6)), timeout = 12.0)
        if (isPermission(w.pkg)) return permission(w.pkg, out)
        if (w.ok) {
            out.checked = "高德的路线页上有这个地方"
            out.note = "用直达入口在高德打开了去「$place」的${plan.str("mode")}路线；接着照任务做（路线说给用户听，或者开始导航）"
            return out
        }
        return notChecked(out, "用直达入口在高德查去「$place」的路线，没核对上（现在在 ${w.pkg.ifEmpty { "不知道哪" }}）；看一下现在在哪，再接着做", out.action)
    }

    private fun doPoi(plan: Plan, env: Env): Outcome {
        val kw = plan.str("keyword")
        val out = Outcome("handover", action = Outcome.openApp("高德地图"))
        intent(env, out, "android.intent.action.VIEW", data = "amapuri://poi?sourceApplication=mobileuse&keywords=${Skills.quote(kw)}")
        val w = waitFor(env, setOf(AMAP), Py.escape(kw), timeout = 12.0)
        if (isPermission(w.pkg)) return permission(w.pkg, out)
        if (w.ok) {
            out.checked = "高德的搜索结果上有这个词"
            out.note = "用直达入口在高德搜了附近的「$kw」，现在是结果页；接着照任务做（把结果说给用户听）"
            return out
        }
        return notChecked(out, "用直达入口在高德搜「$kw」，没核对上（现在在 ${w.pkg.ifEmpty { "不知道哪" }}）；看一下现在在哪，再接着做", out.action)
    }

    // ---- 设置的几页、桌面、闹钟列表、打开 App

    private fun doSettings(plan: Plan, env: Env): Outcome {
        val page = plan.str("page")
        val then = plan.str("then")
        val (action, pkg, check) = SETTINGS_PAGES.getValue(page)
        val out = Outcome("done", action = Outcome.openApp("设置"))
        intent(env, out, action)
        val w = waitFor(env, setOf(pkg), check, timeout = 6.0)
        if (w.ok && then == "done") {
            out.message = "打开了${page}设置。"
            out.checked = "$pkg 上有「$check」"
            return out
        }
        if (w.ok) {
            out.status = "handover"
            out.checked = "$pkg 上有「$check」"
            out.note = "用直达入口打开了${page}设置页；接着照任务做：${plan.said}"
            return out
        }
        return notChecked(out, "用直达入口打开${page}设置，没核对上（现在在 ${w.pkg.ifEmpty { "不知道哪" }}）；看一下现在在哪，再接着做")
    }

    /** 全局搜索里「设置」那一栏的条目：[(控件编号, 名字, 路径)]（见 agent/l0.py 的 setting_results）。 */
    fun settingResults(screen: Screen): List<Triple<Int, String, String>> {
        val els = screen.elements
        val heads = els.filter { !it.interactive && it.names == listOf("设置") }
        if (heads.isEmpty()) return emptyList()
        val top = heads[0].bounds[3]
        val boxes = els.filter { it.interactive && it.kind != "列表" }.map { it.bounds }
        fun loose(e: Element): Boolean {
            val b = e.bounds
            return boxes.none { c -> c[0] <= b[0] && c[1] <= b[1] && b[2] <= c[2] && b[3] <= c[3] }
        }
        val nxt = els.filter { !it.interactive && it.names.isNotEmpty() && it.bounds[1] >= top && loose(it) }.map { it.bounds[1] }
        val bottom = nxt.minOrNull() ?: screen.height
        return els.mapIndexedNotNull { i, e ->
            if (e.interactive && e.kind == "条目" && e.names.isNotEmpty() && top <= e.bounds[1] && e.bounds[3] <= bottom)
                Triple(i, e.names[0], if (e.names.size > 1) e.names[1] else "") else null
        }
    }

    private fun pickSetting(results: List<Triple<Int, String, String>>, item: String): Triple<Int, String, String>? {
        val want = Screen.normText(item)
        val same = results.filter { Screen.normText(it.second) == want }
        if (same.size != 1) return null
        for ((_, title, path) in results) {
            for (seg in path.split(">")) {
                val s = Screen.normText(seg)
                if (want in s && s != want && s != Screen.normText(title)) return null
            }
        }
        return same[0]
    }

    private fun doFindSetting(plan: Plan, env: Env): Outcome {
        val item = plan.str("item")
        val out = Outcome("done")
        intent(env, out, "android.search.action.GLOBAL_SEARCH")
        var w = waitFor(env, setOf(General.QSB), timeout = 6.0, check = { s -> searchBox(s)?.kind })
        if (isPermission(w.pkg)) return permission(w.pkg, out)
        if (!w.ok) return notChecked(out, "打开全局搜索没成功（现在在 ${w.pkg.ifEmpty { "不知道哪" }}）；照平常的办法做")
        if (!typeSearch(env, out, item, enter = false)) {
            return notChecked(out, "打开了全局搜索，但输不进「$item」；照平常的办法做，要找的是设置里的「$item」")
        }
        w = waitFor(env, setOf(General.QSB), timeout = 6.0, check = { s -> if (settingResults(s).isNotEmpty()) "有设置那一栏" else null })
        val s = if (w.ok) screen(env) else null
        val results = if (s != null) settingResults(s) else emptyList()
        val hit = pickSetting(results, item)
        if (hit == null) {
            val seen = results.take(5).joinToString("、") { "「${it.second}」（${it.third}）" }.ifEmpty { "没有设置那一栏" }
            return notChecked(out, "在全局搜索里搜了「$item」，设置那一栏对不上（$seen）；看一下结果再决定点哪个，软件商店那一栏的「安装」别点")
        }
        val (i, title, path) = hit
        val e = s!!.elements[i]
        Dev.tap(env.phone, e.cx.toDouble(), e.cy.toDouble())
        out.commands.add("点了${e.label()}")
        val end = Clock.mono() + 8
        while (true) {
            val cur = Dev.focusedPackage(env.phone)
            if (isPermission(cur)) return permission(cur, out)
            if (cur.isNotEmpty() && cur != General.QSB && cur !in HOMES && Screen.normText(title) in Screen.normText(words(env))) {
                out.message = "打开了设置里的「$title」（$path）。"
                out.checked = "前台是 $cur，页面上有「$title」"
                return out
            }
            if (Clock.mono() >= end) {
                return notChecked(out, "在全局搜索里点了设置里的「$title」（$path），没核对上（现在在 ${cur.ifEmpty { "不知道哪" }}）；看一下现在在哪，再接着做")
            }
            Clock.sleep(0.5)
        }
    }

    private fun doHome(env: Env): Outcome {
        val out = Outcome("done")
        env.phone.req("global", "name" to "home")
        out.commands.add("回桌面")
        val w = waitFor(env, HOMES, timeout = 3.0)
        if (w.ok) {
            out.message = "回到桌面了。"
            out.checked = "前台是 ${w.pkg}"
            return out
        }
        return notChecked(out, "按了回桌面，前台不是桌面（现在在 ${w.pkg.ifEmpty { "不知道哪" }}）；看一下现在在哪")
    }

    private fun doShowAlarms(plan: Plan, env: Env): Outcome {
        val out = Outcome("done", action = Outcome.openApp("时钟"))
        intent(env, out, "android.intent.action.SHOW_ALARMS")
        val w = waitFor(env, setOf(CLOCK), "闹钟", timeout = 6.0)
        if (w.ok && plan.said.startsWith("打开")) {
            out.message = "闹钟列表打开了。"
            out.checked = "时钟的闹钟页"
            return out
        }
        if (w.ok) {
            out.status = "handover"
            out.checked = "时钟的闹钟页"
            out.note = "用直达入口打开了闹钟列表；接着照任务做：${plan.said}"
            return out
        }
        return notChecked(out, "用直达入口打开闹钟列表，没核对上（现在在 ${w.pkg.ifEmpty { "不知道哪" }}）；看一下现在在哪，再接着做")
    }

    private fun doOpen(plan: Plan, env: Env, avoid: Set<String>): Outcome? {
        val name = plan.str("app")
        val pkg = plan.str("package")
        if (pkg in avoid) return null
        val out = Outcome("done")
        if (pkg in Safety.FINANCIAL_PACKAGES) {
            out.status = "handback"
            out.reason = "financial_app"
            out.message = "${name}是金融类 App，按规矩我不替你打开，要用的话你自己打开。"
            return out
        }
        val entries = Dev.launchers(env.phone)[pkg]
        if (entries.isNullOrEmpty()) return null
        val r = env.phone.req("open", "component" to entries[0])
        out.commands.add("open ${entries[0]}")
        if (!r.ok()) out.commands.add("没打开：${r["error"]}")
        val w = waitFor(env, setOf(pkg), timeout = 8.0)
        if (w.ok) {
            out.message = "打开了$name。"
            out.checked = "前台是 $pkg"
            return out
        }
        if (isPermission(w.pkg)) return permission(w.pkg, out)
        return notChecked(out, "用直达入口打开$name，前台没核对到它（现在在 ${w.pkg.ifEmpty { "不知道哪" }}）；看一下现在在哪，再接着做", Outcome.openApp(name))
    }
}
