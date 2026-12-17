package com.mobileuse.core.l1

import com.mobileuse.core.l0.Cities
import com.mobileuse.core.l0.L0
import com.mobileuse.core.l0.L0Time
import com.mobileuse.core.l0.Phrases
import com.mobileuse.core.l0.Plan
import com.mobileuse.core.l0.Py
import java.time.ZonedDateTime

/**
 * L1 认出来的 → L0 能做的（agent/l1.py 的 plan_of、risky、to_l0 搬过来的；问答 179：手机上的 L1 就是自训的那个）。
 * L1 认的是 {skill, slots}（自训的 L1 由类和取出的字拼出来，见 OwnL1.unflat），这里照 L0 的写法转一遍、核一遍：
 * App 要装在手机上、城市要在时区表里、「点第几个」要刚念过一串、开放参数照说法表的规矩核对、时间时长照 L0 的换算……
 * 对不上的交给模型。两边改一边要改另一边，电脑上 experiments/l1/export_l1_parity.py 导出的句子两边逐句比。
 */
object L1 {
    /** 认成会话的「再说一遍」「停」。 */
    data class SessionKind(val kind: String)

    /** L1 认的各 App 技能：编号 → {参数名: 怎么核对}（agent/l1.py 的 APP_SKILLS，顺序照抄）。 */
    val APP_SKILLS: Map<String, Map<String, String>> = linkedMapOf(
        "bili-search-play" to mapOf("kw" to "kw"), "bili-read-results" to mapOf("kw" to "kw"), "bili-hot" to emptyMap(),
        "bili-resume" to emptyMap(), "bili-history" to emptyMap(),
        "dy-search-title" to mapOf("kw" to "kw"), "xhs-search-title" to mapOf("kw" to "kw"), "xhs-search-read" to mapOf("kw" to "kw"),
        "tb-search-price" to mapOf("kw" to "kw"), "tb-search-detail" to mapOf("kw" to "kw"), "tb-cart" to emptyMap(),
        "wx-now" to emptyMap(), "wx-day" to mapOf("day" to "day"), "wx-now-city" to mapOf("city" to "city"),
        "wx-day-city" to linkedMapOf("city" to "city", "day" to "day"),
        "amap-where" to emptyMap(), "amap-nearby" to mapOf("keyword" to "poi"), "amap-drive" to mapOf("place" to "place"),
        "amap-walk" to mapOf("place" to "place"), "amap-bus" to mapOf("place" to "place"), "set-wifi-list" to emptyMap(),
        "set-wifi-connect" to mapOf("name" to "name"), "set-notify-off" to mapOf("app" to "app"), "set-notify-on" to mapOf("app" to "app"),
        "tt-headline" to emptyMap(), "tt-search" to mapOf("kw" to "kw"), "tt-hot" to emptyMap(), "tt-open" to mapOf("n" to "n"),
        "tt-refresh" to emptyMap(), "wb-hot" to emptyMap(), "zh-hot" to emptyMap(), "zh-search" to mapOf("kw" to "kw"),
        "txv-search-play" to mapOf("kw" to "kw"), "txv-search-ep" to linkedMapOf("kw" to "kw", "n" to "n"), "txv-continue" to emptyMap(),
        "iqy-search-play" to mapOf("kw" to "kw"), "iqy-search-ep" to linkedMapOf("kw" to "kw", "n" to "n"), "iqy-continue" to emptyMap(),
        "qqm-song" to mapOf("kw" to "kw"), "qqm-singer" to mapOf("kw" to "kw"),
        "fq-search-play" to mapOf("kw" to "kw"), "fq-continue" to emptyMap(), "fq-sleep" to mapOf("opt" to "sleep_opt"),
        "fq-sleep-chapter" to emptyMap(),
    )

    private val TILES = setOf("wifi", "bt", "data", "airplane", "location", "dnd", "dark", "eye", "rotate", "powersave")
    private val NO_SLOTS = setOf("time", "battery", "network", "storage", "about", "now_playing", "lock", "screenshot", "read_screen",
        "back", "home", "recent", "close_app")

    /** 系统开关的叫法 → 开关（agent/l0_general.py 的 TILES 里的 words；toggle 说的其实是系统开关时换成 qs）。 */
    private val TILE_WORDS: Map<String, String> = LinkedHashMap<String, String>().also { m ->
        for ((k, ws) in listOf(
            "wifi" to listOf("WLAN", "wlan", "WiFi", "wifi", "WIFI", "Wi-Fi", "无线网", "无线网络", "无线局域网"),
            "bt" to listOf("蓝牙"), "data" to listOf("移动数据", "数据流量", "流量", "移动网络"), "airplane" to listOf("飞行模式"),
            "location" to listOf("定位", "定位服务", "位置信息", "位置服务", "GPS", "gps"),
            "dnd" to listOf("免打扰", "勿扰", "勿扰模式", "免打扰模式"), "dark" to listOf("暗色模式", "深色模式", "夜间模式", "暗黑模式"),
            "eye" to listOf("护眼模式", "护眼"), "rotate" to listOf("自动旋转", "屏幕旋转", "自动转屏", "屏幕自动旋转", "旋转屏幕"),
            "powersave" to listOf("省电模式", "省电", "低电量模式"), "torch" to listOf("手电筒", "手电"),
        )) for (w in ws) m[w] = k
    }
    private const val STRIP = "「」“”\"'《》 "

    /** 模型的输出 {skill, slots} → Plan，会话的「再说一遍」「停」回 SessionKind；认不出（skill 是空的）回 null。 */
    fun planOf(out: Map<String, Any?>): Any? {
        val skill = out["skill"] as? String
        if (skill.isNullOrEmpty()) return null
        if (skill == "repeat" || skill == "stop") return SessionKind(skill)
        @Suppress("UNCHECKED_CAST")
        val slots = (out["slots"] as? Map<String, Any?>) ?: emptyMap()
        return Plan(skill, LinkedHashMap(slots))
    }

    /** 认错了代价大的（问答 131、152）：开飞行模式、关 WLAN、关移动数据会断网，锁屏、关 App 打断用户，连别的 WiFi 也会断一下网。 */
    fun risky(plan: Plan): Boolean {
        if (plan.skill == "lock" || plan.skill == "close_app") return true
        if (plan.skill == "skill") return plan.slots["id"] == "set-wifi-connect"
        if (plan.skill == "qs") {
            val tile = plan.slots["tile"]
            val want = plan.slots["want"]
            return (tile == "airplane" && want == true) || ((tile == "wifi" || tile == "data") && want == false)
        }
        return false
    }

    private fun key(s: Any?): String = Py.sub("\\s+", "", Py.str(s ?: "")).lowercase()

    private fun cleaned(v: Any?): String = Py.strip(Py.strip(if (v == null) "" else Py.str(v)), STRIP)

    private fun num(v: Any?): Boolean = v is Number && v !is Boolean && v.toDouble().isFinite()

    /** App 的名字 → (桌面上的名字, 包名)：先比桌面上的名字，再比常用的别名，再看唯一一个互相包含的；对不上唯一一个回 null。 */
    fun findApp(name: Any?, apps: Map<String, String>): Pair<String, String>? {
        if (name == null || (name is String && name.isEmpty()) || apps.isEmpty()) return null
        val k = key(name)
        val pkgs = LinkedHashMap<String, String>().also { m -> for ((label, pkg) in apps) m[pkg] = label }
        var hits = apps.filter { key(it.key) == k }.values.toMutableSet()
        if (hits.isEmpty()) {
            val w = Phrases.data.words
            val label = w.appAlias.entries.firstOrNull { key(it.key) == k }?.value
            hits = apps.filter { it.key == label }.values.toMutableSet()
            if (hits.isEmpty()) {
                val sid = w.dicts.getValue("search_app").entries.firstOrNull { key(it.key) == k }?.value
                val pkg = sid?.let { L0.SEARCH_LINKS[it]?.first }
                if (pkg != null && pkg in pkgs) hits = mutableSetOf(pkg)
            }
        }
        if (hits.isEmpty() && k.length >= 2) {
            hits = apps.filter { (label, _) -> key(label).length >= 2 && (k in key(label) || key(label) in k) }
                .values.toMutableSet()
        }
        if (hits.size != 1) return null
        val pkg = hits.first()
        return pkgs.getValue(pkg) to pkg
    }

    /** App 名 → 能带搜索词直接打开的入口 id（说法表的 search_app 词典，含别名；桌面上的名字也认）；对不上回 null。 */
    private fun searchApp(name: String, apps: Map<String, String>): String? {
        val k = key(name)
        var hit = Phrases.data.words.dicts.getValue("search_app").entries.firstOrNull { key(it.key) == k }?.value
        if (hit == null && apps.isNotEmpty()) {
            val app = findApp(name, apps)
            hit = L0.SEARCH_LINKS.entries.firstOrNull { app != null && it.value.first == app.second }?.key
        }
        return hit
    }

    /** App 技能的参数照 L1 的规矩核对、换算（L2 循环中途用技能时也走这里）。 */
    fun appSkill(sid: String, sl: Map<String, Any?>, apps: Map<String, String>, now: ZonedDateTime): Pair<Plan?, String> {
        val out = linkedMapOf<String, Any?>("id" to sid)
        val w = Phrases.data.words
        for ((name, how) in APP_SKILLS.getValue(sid)) {
            val v = cleaned(sl[name])
            when {
                how == "app" -> {
                    val hit = findApp(v, apps) ?: return null to "手机上对不上唯一一个 App：${Phrases.pyRepr(v)}"
                    out["app"] = hit.first
                    out["package"] = hit.second
                }
                how == "day" -> {   // 原话里说哪天的那几个字：照说法表的写法认、换算成几月几号（天气预报只到半个月）
                    val said = Phrases.canon(v, w).s
                    val g = Phrases.typeGroups("wday", v, listOf("rel", "pre", "wd", "we"))
                    val days = g?.let { Phrases.wxDatesOf(it, now.toLocalDate()) }
                    if (days.isNullOrEmpty()) return null to "哪天认不出、或者不在天气预报的日子里：${Phrases.pyRepr(v)}"
                    val mds = days.map { "${it.monthValue}月${it.dayOfMonth}日" }
                    out["day"] = said
                    out["md_re"] = mds.joinToString("|")
                    out["md_last"] = mds.last()
                }
                how == "n" -> {   // 第几条、第几集：阿拉伯数字或汉字数（问答 163）
                    val n = if (v.isEmpty()) null else L0Time.cnNumber(v)
                    if (n == null || n !in 1..999) return null to "$name 不是第几个：${Phrases.pyRepr(v)}"
                    out[name] = n
                }
                how in w.dicts && how != "city" -> {   // 词典里的几档（定时关闭的「半小时」→「30分钟」）；天气的城市照地名核对
                    val d = w.dicts.getValue(how)
                    val hit = d[v] ?: (if (v in d.values) v else null) ?: return null to "$name「$v」不在能选的几档里"
                    out[name] = hit
                }
                else -> {
                    val typ = mapOf("kw" to "kw", "poi" to "poi", "place" to "place", "name" to "name", "city" to "place").getValue(how)
                    var why = Phrases.checkValueOf(typ, v, apps)
                    if (why.isEmpty() && how == "city" && Phrases.notCity(v)) why = "不像城市"
                    if (why.isNotEmpty()) return null to "$name「$v」$why"
                    out[name] = v
                }
            }
        }
        return Plan("skill", out) to ""
    }

    /**
     * L1 认的（planOf 的结果）→ (L0 的 Plan, 为什么不行)。参数缺了、不合 L0 的写法、手机上对不上的回 (null, 理由)。
     * 会话的「再说一遍」「停」回 Plan("session", {kind})，只在会话里用（inSession）。
     */
    fun toL0(raw: Any, apps: Map<String, String>, session: Phrases.SessionView?, inSession: Boolean, now: ZonedDateTime): Pair<Plan?, String> {
        if (raw is SessionKind) return if (inSession) Plan("session", linkedMapOf("kind" to raw.kind)) to "" else null to "会话外的「再说一遍」「停」"
        raw as Plan
        val s = raw.skill
        val sl = raw.slots
        if (s in APP_SKILLS) return appSkill(s, sl, apps, now)
        if (s in NO_SLOTS) return Plan(s) to ""
        fun bad(why: String): Pair<Plan?, String> = null to why
        fun ok(skill: String, vararg kv: Pair<String, Any?>): Pair<Plan?, String> = Plan(skill, linkedMapOf(*kv)) to ""
        when (s) {
            "date" -> {
                val day = if ("day" in sl) sl["day"] else 0
                val lunar = if ("lunar" in sl) sl["lunar"] else false
                val d = (day as? Number)?.takeIf { day !is Boolean && it.toDouble() == it.toInt().toDouble() }?.toInt()
                if (d == null || d !in listOf(0, 1, 2, -1) || lunar !is Boolean) return bad("日期参数不对：${Phrases.pyRepr(sl)}")
                return ok("date", "day" to d, "lunar" to lunar)
            }
            "world_time" -> {
                val city = Py.strip(Py.str(sl["city"] ?: ""))
                return if (city in Cities.ZONES) ok("world_time", "city" to city) else bad("时区表里没有「$city」")
            }
            "calc" -> {
                val v = sl["value"]
                return if (num(v)) ok("calc", "value" to (v as Number).toDouble()) else bad("算数没给出数：${Phrases.pyRepr(v)}")
            }
            "media" -> {
                val k = sl["key"]
                return if (k in listOf("pause", "play", "next", "previous")) ok("media", "key" to k) else bad("媒体键不对：${Phrases.pyRepr(k)}")
            }
            "volume", "brightness" -> {
                val unit = if (s == "volume") 0.1 else 0.15
                val to = sl["to"]
                if (num(to) && (to as Number).toDouble() in 0.0..1.0) return ok(s, "to" to to.toDouble())
                val step = sl["step"]
                if (num(step) && (step as Number).toDouble() != 0.0) return ok(s, "step" to if (step.toDouble() > 0) unit else -unit)
                return bad("$s 参数不对：${Phrases.pyRepr(sl)}")
            }
            "ringer" -> {
                val mode = sl["mode"]
                return if (mode == "vibrate" || mode == "normal") ok("ringer", "mode" to mode) else bad("响铃参数不对：${Phrases.pyRepr(mode)}")
            }
            "torch" -> {
                val on = sl["on"]
                return if (on is Boolean) ok("torch", "on" to on) else bad("手电筒参数不对：${Phrases.pyRepr(on)}")
            }
            "qs" -> {
                val tile = sl["tile"]
                val want = sl["want"]
                if (tile !in TILES || !(want == true || want == false || want == null)) return bad("系统开关参数不对：${Phrases.pyRepr(sl)}")
                return ok("qs", "tile" to tile, "want" to want)
            }
            "font" -> {
                val how = sl["how"]
                return if (how in listOf("up", "down", "max", "min")) ok("font", "how" to how) else bad("字体参数不对：${Phrases.pyRepr(how)}")
            }
            "click_index" -> {
                val n = sl["n"]
                if (n !is Int || n < 1) return bad("第几个不对：${Phrases.pyRepr(n)}")
                if (session?.lastList.isNullOrEmpty()) return bad("刚才没念过一串，不知道第几个指的是什么")
                return ok("click_index", "n" to n)
            }
            "click_name", "search_here", "type" -> {
                val (slot, typ) = mapOf("click_name" to ("name" to "name"), "search_here" to ("keyword" to "kw"), "type" to ("text" to "text")).getValue(s)
                val v = cleaned(sl[slot])
                val why = Phrases.checkValueOf(typ, v, apps)
                return if (why.isEmpty()) ok(s, slot to v) else bad("$slot「$v」$why")
            }
            "toggle" -> {
                val name = Py.strip(Py.strip(Py.str(sl["name"] ?: "")), "「」 ")
                val on = sl["on"]
                if (name.isEmpty() || on !is Boolean) return bad("开关参数不对：${Phrases.pyRepr(sl)}")
                val tile = TILE_WORDS[name]
                if (tile in TILES) return ok("qs", "tile" to tile, "want" to on)   // 说的其实是系统开关
                val why = Phrases.checkValueOf("toggle", name, apps)
                return if (why.isEmpty()) ok("toggle", "name" to name, "on" to on) else bad("开关名「$name」$why")
            }
            "scroll" -> {
                val d = sl["dir"]
                val edge = if ("edge" in sl) sl["edge"] else false
                if ((d != "up" && d != "down") || edge !is Boolean) return bad("翻页参数不对：${Phrases.pyRepr(sl)}")
                return ok("scroll", "dir" to d, "edge" to edge)
            }
            "open_app", "open_tab" -> {
                val hit = findApp(sl["app"], apps) ?: return bad("手机上对不上唯一一个 App：${Phrases.pyRepr(sl["app"])}")
                val (label, pkg) = hit
                if (s == "open_app") return ok("open_app", "app" to label, "package" to pkg)
                val tab = Py.strip(Py.strip(Py.str(sl["tab"] ?: "")), "「」 ")
                if (tab.isEmpty() || tab.length > 8 || pkg == "com.android.settings" || "设置" in tab) return bad("标签不对：${Phrases.pyRepr(tab)}")
                return ok("open_tab", "app" to label, "package" to pkg, "tab" to tab)
            }
            "find_setting" -> {
                val item = Py.strip(Py.strip(Py.str(sl["item"] ?: "")), "「」 ")
                val page = Phrases.data.words.dicts.getValue("page")[item]
                if (page != null) return ok("settings", "page" to page, "then" to "done")   // 设置里有直达入口的那几页
                if (item.length !in 2..10 || Py.search(ITEM_BAD, item) != null || apps.keys.any { item.startsWith(it) }) {
                    return bad("设置项不对：${Phrases.pyRepr(item)}")   // App 自己的设置照旧交给模型（问答 128 定的）
                }
                val why = Phrases.checkValueOf("item", item, apps)
                return if (why.isEmpty()) ok("find_setting", "item" to item) else bad("设置项「$item」$why")
            }
            "show_alarms" -> return ok("show_alarms")
            "alarm", "calendar" -> {   // 时间照 L0 的换算和规矩（拿不准的、已经过了的、闹钟超过 24 小时的都不认）
                val groups = Phrases.whenGroups(Py.str(sl["when"] ?: "")) ?: return bad("时间认不出：${Phrases.pyRepr(sl["when"])}")
                val ctx = Phrases.Ctx(now, apps, session, inSession)
                var (out, why) = if (s == "alarm") {
                    Phrases.postAlarm(groups, if ("起床" in Py.str(sl["label"] ?: "")) "起床" else "", ctx)
                } else {
                    Phrases.postCalendar(groups, Py.strip(Py.str(sl["title"] ?: "")), ctx)
                }
                if (out != null && s == "calendar") {
                    val tw = Phrases.checkValueOf("title", out["title"] as String, apps)
                    if (tw.isNotEmpty()) {
                        why = "日程的事「${out["title"]}」$tw"
                        out = null
                    }
                }
                return if (out != null) Plan(s, LinkedHashMap(out)) to "" else null to (why ?: "")
            }
            "timer" -> {
                val sec = Phrases.durSeconds(Py.str(sl["dur"] ?: "")) ?: return bad("时长认不出：${Phrases.pyRepr(sl["dur"])}")
                var label = Py.strip(Py.strip(Py.str(sl["label"] ?: "")), "「」 ")
                if (label.isNotEmpty() && Phrases.checkValueOf("label", label, apps).isNotEmpty()) label = ""   // 名字不像就不起，时长照用
                return ok("timer", "seconds" to sec, "label" to label)
            }
            "dial", "sms" -> {
                val number = Py.str(sl["number"] ?: "").filter { Character.isDigit(it) }
                if (number.length !in 3..15) return bad("号码不对：${Phrases.pyRepr(sl["number"])}")
                if (s == "dial") return ok("dial", "number" to number)
                val body = Py.strip(Py.strip(Py.str(sl["body"] ?: "")), "「」“” ")
                val why = Phrases.checkValueOf("body", body, apps)
                return if (why.isEmpty()) ok("sms", "number" to number, "body" to body) else bad("短信内容$why")
            }
            "search" -> {
                val appSaid = Py.str(sl["app"] ?: "")
                val sid = searchApp(appSaid, apps)
                val kw = cleaned(sl["keyword"])
                if (sid == null) return bad("这个 App 不能带着词直接搜：${Phrases.pyRepr(sl["app"])}")
                val why = Phrases.checkValueOf("kw", kw, apps)
                return if (why.isEmpty()) ok("search", "app" to sid, "app_said" to Py.str(sl["app"]), "keyword" to kw) else bad("搜的词「$kw」$why")
            }
            "route" -> {
                val place = Py.strip(Py.strip(Py.str(sl["place"] ?: "")), "「」 ")
                val mode = Py.strip(Py.str(sl["mode"]?.takeIf { it != "" } ?: "开车"))
                val t = Phrases.MODE_T[mode] ?: return bad("怎么去不认得：${Phrases.pyRepr(mode)}")
                val why = Phrases.checkValueOf("place", place, apps)
                return if (why.isEmpty()) ok("route", "place" to place, "t" to t, "mode" to mode) else bad("地名「$place」$why")
            }
            "poi" -> {
                val kw = Py.strip(Py.strip(Py.str(sl["keyword"] ?: "")), "「」 ")
                val why = Phrases.checkValueOf("poi", kw, apps)
                return if (why.isEmpty()) ok("poi", "keyword" to kw) else bad("找的东西「$kw」$why")
            }
        }
        return null to "不认得的技能：${Phrases.pyRepr(s)}"
    }

    private val ITEM_BAD = Py.re("App|app|应用$|这个|那个|^手机$|^系统$")
}
