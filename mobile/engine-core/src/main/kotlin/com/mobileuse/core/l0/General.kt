package com.mobileuse.core.l0

import java.time.Instant
import java.time.ZoneId
import java.time.ZonedDateTime
import java.time.temporal.ChronoUnit

/**
 * L0 第一批：通用和系统场景（agent/l0_general.py 搬过来的）。规矩一样：只认有把握的说法，做完一定核对；每一下点击照样过闸门。
 * 原来走 adb 的换成了手机上的做法（docs/architecture/adb-migration.md）：
 * - 锁屏了没有：V0 的 screen（亮没亮）；截屏截好了没有：看截屏的窗口（com.oplus.screenshot）出没出来；
 * - 「关掉这个 App」：在最近任务里把卡片划掉（close_app），系统给 App 的「清后台」杀不掉带后台服务的；
 * - 在放什么、媒体键该发给谁：媒体会话（V0 的 media_sessions，要通知使用权；没给就交给模型）；
 * - 收起控制中心：全局的「收起通知栏」，没收干净再按返回（Ui.closeShade）。
 */
interface ListHolder {
    var lastList: List<Map<String, Any?>>?
    var lastListPackage: String?
}

object General {
    const val V0_PKG = "com.mobileuse.v0"
    const val QSB = "com.heytap.quicksearchbox"
    val EPISODE_APPS = setOf("com.tencent.qqlive", "com.qiyi.video", "com.xs.fm")

    class Tile(val label: String, val sel: Map<String, Any?>, val how: List<String>)

    /** 快捷开关：名字 → (在控制中心里认它的条件, 怎么读开没开)。见 agent/l0_general.py 的 TILES。 */
    val TILES: Map<String, Tile> = linkedMapOf(
        "wifi" to Tile("WLAN", mapOf("text_re" to "^WLAN"), listOf("wifi")),
        "bt" to Tile("蓝牙", mapOf("text_re" to "^蓝牙"), listOf("setting", "global", "bluetooth_on", "^1$")),
        "data" to Tile("移动数据", mapOf("text_re" to "^移动数据"), listOf("setting", "global", "mobile_data", "^1$")),
        "airplane" to Tile("飞行模式", mapOf("text_re" to "^飞行模式"), listOf("setting", "global", "airplane_mode_on", "^1$")),
        "location" to Tile("定位服务", mapOf("text_re" to "^定位服务"), listOf("setting", "secure", "location_mode", "^[123]$")),
        "dnd" to Tile("免打扰", mapOf("text_re" to "^免打扰"), listOf("setting", "global", "zen_mode", "^[123]$")),
        "dark" to Tile("暗色模式", mapOf("text_re" to "^暗色模式"), listOf("setting", "secure", "ui_night_mode", "^2$")),
        "eye" to Tile("护眼模式", mapOf("text_re" to "^护眼模式"), listOf("page")),
        "rotate" to Tile("自动旋转", mapOf("text_re" to "^自动旋转"), listOf("setting", "system", "accelerometer_rotation", "^1$")),
        "powersave" to Tile("省电模式", mapOf("text_re" to "^省电模式"), listOf("setting", "global", "low_power", "^1$")),
        "torch" to Tile("手电筒", mapOf("text_re" to "^手电筒"), listOf("torch")),
    )

    fun execute(plan: Plan, env: Env, now: ZonedDateTime, avoid: Collection<String>, session: ListHolder?): Outcome? {
        val fn = SKILLS[plan.skill] ?: return null
        return try {
            fn(plan, env, now, avoid.toSet(), session)
        } catch (b: Blocked) {
            Outcome("handback", message = b.message, reason = b.reason, checked = "安全闸门拦下")
        } catch (e: NotFound) {
            Outcome.handover("L0 做「${plan.said.ifEmpty { plan.skill }}」做到一半走不下去：${e.message}；看一下现在的页面再接着做", checked = e.message ?: "")
        }
    }

    private fun done(message: String, checked: String = "", commands: List<String> = emptyList()) = Outcome.done(message, checked, commands)
    private fun handover(note: String, checked: String = "", commands: List<String> = emptyList(), action: Map<String, Any?>? = null) =
        Outcome.handover(note, checked, commands, action)

    // ---- 时间、日期、别的城市

    fun phoneNow(p: Phone): ZonedDateTime {
        val r = p.req("clock")
        val zone = (r["tz"] as String?)?.let { runCatching { ZoneId.of(it) }.getOrNull() } ?: BEIJING
        return Instant.ofEpochMilli((r["now_ms"] as Number).toLong()).atZone(zone)
    }

    /** 「晚上10点58分」「中午12点整」：给用户听的钟点。 */
    fun sayClock(t: ZonedDateTime): String {
        val h = t.hour
        val period = if (h < 5) "凌晨" else if (h < 9) "早上" else if (h < 12) "上午" else if (h < 13) "中午" else if (h < 18) "下午" else "晚上"
        val h12 = if (h % 12 == 0) 12 else h % 12
        return "$period${h12}点" + if (t.minute == 0) "整" else String.format("%02d分", t.minute)
    }

    private const val WEEK = "一二三四五六日"
    private val LUNAR_MONTHS = listOf("正", "二", "三", "四", "五", "六", "七", "八", "九", "十", "冬", "腊")
    private const val STEMS = "甲乙丙丁戊己庚辛壬癸"
    private const val BRANCHES = "子丑寅卯辰巳午未申酉戌亥"
    private const val ANIMALS = "鼠牛虎兔龙蛇马羊猴鸡狗猪"

    /** V0 回的农历 → 「农历八月廿九」，withYear 再带上「丙午年（马年）」。 */
    fun lunarText(lunar: Map<String, Any?>, withYear: Boolean = false): String {
        val d = (lunar["day"] as Number).toInt()
        val one = "一二三四五六七八九十"
        val day = if (d <= 10) "初${one[d - 1]}" else if (d < 20) "十${one[d - 11]}" else if (d == 20) "二十" else if (d < 30) "廿${one[d - 21]}" else "三十"
        val month = (if (lunar["leap"] == true) "闰" else "") + LUNAR_MONTHS[(lunar["month"] as Number).toInt() - 1] + "月"
        var head = ""
        if (withYear) {
            val k = (lunar["cycle_year"] as Number).toInt() - 1
            head = "${STEMS[k % 10]}${BRANCHES[k % 12]}年（${ANIMALS[k % 12]}年）"
        }
        return "农历$head$month$day"
    }

    private fun doTime(plan: Plan, env: Env, now: ZonedDateTime, avoid: Set<String>, s: ListHolder?): Outcome? {
        val t = phoneNow(env.phone)
        return done("现在是${sayClock(t)}。", "手机上的时间 ${String.format("%02d:%02d:%02d", t.hour, t.minute, t.second)}")
    }

    private fun doDate(plan: Plan, env: Env, now: ZonedDateTime, avoid: Set<String>, s: ListHolder?): Outcome? {
        val t = phoneNow(env.phone)
        val off = plan.int("day")
        val day = t.plusDays(off.toLong())
        val name = mapOf(0 to "今天", 1 to "明天", 2 to "后天", -1 to "昨天").getValue(off)
        var msg = "${name}是${day.monthValue}月${day.dayOfMonth}日，星期${WEEK[L0Time.weekday(day)]}"
        val noon = day.withHour(12).withMinute(0).withSecond(0).withNano(0)
        val lr = env.phone.req("clock", "at_ms" to noon.toInstant().toEpochMilli())
        val lunar = if (lr.ok()) lr["lunar"]?.asMap() else null
        val wantLunar = plan.bool("lunar") == true
        if (lunar != null) msg += "，${lunarText(lunar, withYear = wantLunar)}" else if (wantLunar) return null
        return done("$msg。", "手机上的日期 ${day.toLocalDate()}" + if (lunar != null) "，农历 $lunar" else "")
    }

    private fun doWorldTime(plan: Plan, env: Env, now: ZonedDateTime, avoid: Set<String>, s: ListHolder?): Outcome? {
        val city = plan.str("city")
        val t = phoneNow(env.phone)
        val there = t.withZoneSameInstant(ZoneId.of(Cities.ZONES.getValue(city)))
        val here = t.withZoneSameInstant(BEIJING)
        val diff = (there.offset.totalSeconds - here.offset.totalSeconds) / 3600.0
        val rel = if (diff == 0.0) "和北京一样" else "比北京${if (diff > 0) "快" else "慢"} ${Calc.fmt(Math.abs(diff))} 小时"
        val day = when {
            there.toLocalDate() == here.toLocalDate() -> ""
            there.toLocalDate().isAfter(here.toLocalDate()) -> "（那边已经是明天了）"
            else -> "（那边还是昨天）"
        }
        return done("${city}现在是星期${WEEK[L0Time.weekday(there)]}${sayClock(there)}$day，$rel。",
            "${Cities.ZONES[city]} ${there.toLocalDate()} ${String.format("%02d:%02d", there.hour, there.minute)}")
    }

    private fun doCalc(plan: Plan, env: Env, now: ZonedDateTime, avoid: Set<String>, s: ListHolder?): Outcome? {
        val v = plan.dbl("value")
        val r4 = java.math.BigDecimal(v).setScale(4, java.math.RoundingMode.HALF_EVEN).toDouble()
        val approx = Math.abs(v - r4) > 1e-12 || (Math.abs(v - Math.rint(v)) > 1e-9 && Calc.fmt(v).substringAfterLast('.').length >= 4)
        val shown = if (approx) Py.rstrip(Py.rstrip(Py.fixed(v, 2), "0"), ".") else Calc.fmt(v)
        val expr = plan.slots["expr"] as String?
        val msg = if (!expr.isNullOrEmpty()) "$expr ${if (approx) "约" else ""}等于 $shown。" else "算出来${if (approx) "约" else ""}是 $shown。"
        return done(msg, if (!expr.isNullOrEmpty()) "直接算的：$v" else "L1 算的：$v")
    }

    // ---- 电量、网络、存储、机型

    private fun doBattery(plan: Plan, env: Env, now: ZonedDateTime, avoid: Set<String>, s: ListHolder?): Outcome? {
        val r = env.phone.req("battery")
        if (!r.ok()) return null
        val level = (r["level"] as Number).toInt()
        val charging = r["charging"] == true
        val full = r["full"] == true
        val msg = "电量还剩 $level%，" + if (charging) "正在充电" + (if (full) "，已经充满了" else "") else "没在充电"
        return done("$msg。", "电量 $level，充电 ${Py.str(charging)}")
    }

    private fun doNetwork(plan: Plan, env: Env, now: ZonedDateTime, avoid: Set<String>, s: ListHolder?): Outcome? {
        val r = env.phone.req("network")
        if (!r.ok()) return null
        val t = r["transports"].strList()
        if (r["internet"] != true) return done("现在没连上网。", r.toString())
        val valid = if (r["validated"] == true) "，能上网" else "，不过好像上不了外网"
        val msg = when {
            "wifi" in t -> {
                val ssid = Py.strip((r["ssid"] as String?).orEmpty(), "\"")
                val name = if (ssid.isNotEmpty() && ssid != "<unknown ssid>") "「$ssid」" else ""
                "连着 WLAN$name$valid" + if (name.isEmpty()) "（WLAN 的名字要给定位权限才读得到）" else ""
            }
            "cellular" in t -> "用的是移动数据$valid"
            else -> "连着网$valid"
        }
        return done("$msg。", "网络：$t，validated=${Py.str(r["validated"])}")
    }

    private fun gb(b: Double): String = Py.rstrip(Py.rstrip(Py.fixed(b / 1e9, 1), "0"), ".")

    private fun doStorage(plan: Plan, env: Env, now: ZonedDateTime, avoid: Set<String>, s: ListHolder?): Outcome? {
        val r = env.phone.req("storage")
        if (!r.ok() || !Py.truthy(r["total"])) return null
        val total = (r["total"] as Number).toDouble()
        val free = (r["free"] as Number).toDouble()
        return done("手机存储总共 ${gb(total)} GB，已经用了 ${gb(total - free)} GB，还剩 ${gb(free)} GB。", "total=${r["total"]} free=${r["free"]}")
    }

    private fun doAbout(plan: Plan, env: Env, now: ZonedDateTime, avoid: Set<String>, s: ListHolder?): Outcome? {
        val r = env.phone.req("info")
        if (!r.ok()) return null
        val market = r["market_name"] as String?
        val model = r["model"] as String?
        val rom = Py.lstrip((r["rom"] as String?).orEmpty(), "Vv")
        val android = r["android"] as String?
        var msg = "这台手机是${market.takeUnless { it.isNullOrEmpty() } ?: model}" + if (!market.isNullOrEmpty() && !model.isNullOrEmpty()) "（$model）" else ""
        if (rom.isNotEmpty()) msg += "，系统是 ColorOS $rom"
        if (!android.isNullOrEmpty()) msg += "，基于安卓 $android"
        return done("$msg。", "$market $model $rom $android")
    }

    // ---- 媒体

    class Session(val pkg: String, val state: Int?, val title: String)

    /**
     * 媒体会话：[(包名, 状态, 标题)]，状态 3 是在放、2 是暂停。V0 的 media_sessions 要通知使用权，没给回 null（交给模型）。
     * 排在前面的是系统认为最要紧的那个（媒体键发给它），代替 dumpsys 的「Media button session is …」。
     */
    fun mediaSessions(p: Phone): List<Session>? {
        val r = p.req("media_sessions")
        if (!r.ok()) return null
        return r["sessions"].asList().map { it.asMap() }.map { Session(it["package"] as String, (it["state"] as Number?)?.toInt(), (it["title"] as String?).orEmpty()) }
            .filter { it.state != null }
    }

    fun playing(p: Phone): Boolean {
        val r = p.req("media", "key" to "state")
        if (r.ok()) return r["music_active"] == true
        return mediaSessions(p)?.any { it.state == 3 } ?: false
    }

    private fun appLabel(p: Phone, pkg: String): String {
        if (pkg == Ui.SYSTEMUI) return "系统界面"
        return p.apps().firstOrNull { it.second == pkg }?.first ?: pkg
    }

    private fun doMedia(plan: Plan, env: Env, now: ZonedDateTime, avoid: Set<String>, s: ListHolder?): Outcome? {
        val p = env.phone
        val key = plan.str("key")
        val sessions = mediaSessions(p)
        val playing = playing(p)
        if (key == "pause" && !playing) return null
        if (key == "play" && (playing || sessions == null || sessions.none { it.state == 2 })) return null
        if (key in setOf("next", "previous", "fast_forward", "rewind") && sessions.isNullOrEmpty()) return null
        val episode = plan.slots["unit"] == "episode"
        var cur: List<String> = emptyList()
        if (episode) {   // 「下一集」「下一章」：媒体键要发给看剧、听书的 App 才接
            val target = sessions!!.firstOrNull()?.pkg
            cur = if (target != null) listOf(target) else sessions.filter { it.state == 3 }.map { it.pkg }.ifEmpty { sessions.filter { it.state == 2 }.map { it.pkg } }
            if (cur.isEmpty() || cur.any { it !in EPISODE_APPS }) return null
        }
        val before = sessions.orEmpty().filter { it.state == 2 || it.state == 3 }.associate { it.pkg to it.title }
        if (!p.req("media", "key" to key).ok()) return null
        val want = mapOf("pause" to false, "play" to true)[key]
        val nextWord = if (key == "next") "下" else "上"
        if (episode && cur[0] !in before) {
            Clock.sleep(1.0)
            return handover("按了媒体键「${nextWord}一个」；${appLabel(p, cur[0])}不报在放哪一集，我核对不了，看一下屏幕上放的是哪一集")
        }
        val end = Clock.mono() + if (episode) 6.0 else 2.5
        while (Clock.mono() < end) {
            Clock.sleep(0.3)
            if (want != null && playing(p) == want) return done(if (key == "pause") "暂停了。" else "接着放了。", "放的状态变成了 ${Py.str(want)}")
            if (want == null) {
                val nowS = mediaSessions(p).orEmpty().filter { it.state == 2 || it.state == 3 }.associate { it.pkg to it.title }
                val changed = nowS.filter { (pkg, title) -> before[pkg] != null && before[pkg] != title }.values.toList()
                if (key == "fast_forward" || key == "rewind") return done(if (key == "fast_forward") "快进了一下。" else "往回退了一下。", "发了媒体键")
                if (changed.isNotEmpty()) return done("换到「${changed[0]}」了。", "标题变了")
            }
        }
        if (want == null && episode) return handover("按了媒体键「${nextWord}一个」，没看到换集；看一下现在放的是哪一集")
        if (want == null) return done("按了${nextWord}一个（没核对到换没换）。", "标题没变或读不到")
        return handover("发了媒体键「$key」，没核对到放的状态变了；看一下现在在放什么")
    }

    private fun doNowPlaying(plan: Plan, env: Env, now: ZonedDateTime, avoid: Set<String>, s: ListHolder?): Outcome? {
        val p = env.phone
        val sessions = mediaSessions(p) ?: return null   // 没给通知使用权：读不到在放什么，交给模型看屏幕
        val playing = sessions.filter { it.state == 3 }
        val paused = sessions.filter { it.state == 2 }
        if (playing.isNotEmpty()) {
            val x = playing[0]
            return done(if (x.title.isNotEmpty()) "在放「${x.title}」，用的是${appLabel(p, x.pkg)}。" else "${appLabel(p, x.pkg)}在放，读不到名字。", "媒体会话")
        }
        if (paused.isNotEmpty()) {
            val x = paused[0]
            return done(if (x.title.isNotEmpty()) "现在没在放；暂停着的是${appLabel(p, x.pkg)}里的「${x.title}」。" else "现在没在放。", "媒体会话")
        }
        return done("现在没在放东西。", "媒体会话里没有在放、暂停的")
    }

    // ---- 音量、响铃

    /** 媒体音量：ColorOS 17 只认「调大一格、调小一格」（一格是 10，共 160），算出要调几格，一格一格调，再读回来。 */
    private fun doVolume(plan: Plan, env: Env, now: ZonedDateTime, avoid: Set<String>, s: ListHolder?): Outcome? {
        val p = env.phone
        val r = p.req("volume", "stream" to "music")
        val cur = (r["volume"] as Number).toInt()
        val top = (r["max"] as Number).toInt()
        val step = maxOf(1L, Py.round(top / 16.0)).toInt()
        var target = if ("to" in plan.slots) Py.round(top * plan.dbl("to")).toInt()
        else cur + (if (plan.dbl("step") > 0) 2 else -2) * step
        target = maxOf(0, minOf(top, target))
        val k = Py.round((target - cur).toDouble() / step).toInt()
        if (k == 0) {
            val edge = if (cur == top) "最大" else if (cur == 0) "0（静音）" else "${Py.round(cur * 100.0 / top)}%"
            return done("媒体音量本来就是${edge}了。", "音量 $cur/$top")
        }
        val extra = if (target == 0 || target == top) 2 else 0
        val r2 = p.req("volume", "stream" to "music", "op" to "adjust", "dir" to if (k > 0) "raise" else "lower", "steps" to Math.abs(k) + extra)
        val after = (r2["volume"] as Number?)?.toInt()
        if (after == null || (after - cur) * k <= 0) {
            return handover("想把媒体音量从 $cur 调到 $target（共 $top 格），读回来是 ${after ?: "None"}；看一下音量", "读回 $after")
        }
        val pct = Py.round(after * 100.0 / top)
        return done(if (after == 0) "媒体音量调成 0 了（静音）。" else if (after == top) "媒体音量调到最大了。" else "媒体音量调到 $pct% 了。",
            "音量 $cur → $after/$top（调了 ${Math.abs(k) + extra} 格）")
    }

    private fun doRinger(plan: Plan, env: Env, now: ZonedDateTime, avoid: Set<String>, s: ListHolder?): Outcome? {
        val mode = plan.str("mode")
        val r = env.phone.req("ringer", "op" to "set", "mode" to mode)
        if (r["mode"] != mode) return handover("想把手机调成${if (mode == "vibrate") "振动" else "响铃"}，没调成（${r["error"] ?: r["mode"]}）", r.toString())
        return done(if (mode == "vibrate") "调成振动了。" else "恢复响铃了。", "响铃模式 ${r["before"]} → ${r["mode"]}")
    }

    // ---- 控制中心：快捷开关、亮度

    private fun openQs(ui: Ui) {
        ui.globalAction("quick_settings")
        ui.wait(mapOf("id" to "qs_container_area_layout"), timeout = 2.0)
        ui.settle(300, 2500)
    }

    private fun pickTile(hits: List<Node>): Node? {
        for (tail in listOf("left_view", "tile_container")) hits.firstOrNull { it.rid.endsWith(tail) }?.let { return it }
        return hits.firstOrNull()
    }

    private fun findTile(ui: Ui, sel: Map<String, Any?>): Pair<Node?, String> {
        val (hits, x) = ui.find(sel)
        pickTile(hits)?.let { return it to x }
        val (box, _) = ui.find(mapOf("id" to "other_tiles_container"), x)
        if (box.isEmpty()) return null to x
        val b = box[0].bounds
        val y = (b[1] + b[3]) / 2.0
        Dev.swipe(ui.p, b[2] - 60.0, y, b[0] + 60.0, y, 300)
        ui.trace.add("控制中心往左划到第 2 页")
        ui.settle(300, 2000)
        val (hits2, x2) = ui.find(sel)
        return pickTile(hits2) to x2
    }

    fun setting(p: Phone, ns: String, key: String): String {
        val r = p.req("setting", "ns" to ns, "key" to key)
        return if (r.ok()) r["value"]?.let { Py.str(it) } ?: "" else ""
    }

    /** 快捷开关开没开：true / false，读不出回 null。 */
    fun tileState(p: Phone, how: List<String>, node: Node? = null): Boolean? = when (how[0]) {
        "setting" -> Py.search(how[3], setting(p, how[1], how[2]))
        "wifi" -> p.req("network").let { if (it.ok()) it["wifi_enabled"] == true else null }
        "torch" -> p.req("torch", "op" to "get").let { if (it.ok()) it["on"] as Boolean? else null }
        "tile" -> if (node != null && node.flag("checkable")) node.flag("checked") else null
        else -> null
    }

    private fun stateDesc(p: Phone, how: List<String>): String =
        if (how[0] == "setting") "${how[2]}=${setting(p, how[1], how[2])}"
        else mapOf("wifi" to "WLAN 开没开（WifiManager）", "tile" to "开关上的 checked", "torch" to "手电筒的状态")[how[0]] ?: how.toString()

    private fun doQs(plan: Plan, env: Env, now: ZonedDateTime, avoid: Set<String>, s: ListHolder?): Outcome? {
        val tile = TILES.getValue(plan.str("tile"))
        val want = plan.bool("want")
        if (tile.how[0] == "page") return fallbackSettings(plan, env, now, avoid, "控制中心里看不出「${tile.label}」开没开")
        val ui = Ui(env, avoid)
        val (result, fallback) = try {
            qsInPanel(ui, tile, want)
        } finally {
            ui.closeShade()
        }
        if (fallback != null) {
            Clock.sleep(0.4)
            return fallbackSettings(plan, env, now, avoid, fallback)
        }
        return result
    }

    private val CONFIRM = mapOf("id" to "button1", "text_re" to "^(开启|打开|确定|关闭)$")
    private val NO_MORE = mapOf("text_re" to "^(不再询问|不再提醒|不再提示)$", "checkable" to true)

    /** 拨了开关以后系统弹的确认框：标题里有这个开关的名字、只有一个确认按钮的，点它；「不再询问」先去掉勾。回点没点。 */
    private fun confirmDialog(ui: Ui, label: String): Boolean {
        var x = ui.xml()
        var nodes = Sel.parse(x)
        val title = Sel.find(nodes, mapOf("id" to "alertTitle"), ui.w, ui.h)
        if (title.isEmpty() || label !in title[0].text.ifEmpty { title[0].desc }) return false
        var btn = Sel.find(nodes, CONFIRM, ui.w, ui.h)
        if (btn.size != 1) return false
        for (box in Sel.find(nodes, NO_MORE, ui.w, ui.h)) {
            if (box.flag("checked")) {
                ui.click(node = box, xml = x, what = "确认框里的「${box.text}」（去掉勾，不改你的偏好）")
                Clock.sleep(0.3)
                x = ui.xml()
                nodes = Sel.parse(x)
                btn = Sel.find(nodes, CONFIRM, ui.w, ui.h)
                if (btn.size != 1 || Sel.find(nodes, NO_MORE, ui.w, ui.h).any { it.flag("checked") }) return false
            }
        }
        ui.click(node = btn[0], xml = x, what = "确认框「${title[0].text}」的「${btn[0].text}」")
        return true
    }

    private fun qsInPanel(ui: Ui, tile: Tile, want: Boolean?): Pair<Outcome?, String?> {
        val p = ui.p
        openQs(ui)
        val (node, x) = findTile(ui, tile.sel)
        if (node == null) return null to "控制中心里没找到「${tile.label}」"
        if ("不可用" in node.desc) return done("${tile.label}现在用不了（${node.desc}）。", "控制中心：${node.desc}", ui.trace) to null
        val state = tileState(p, tile.how, node) ?: return null to "控制中心里看不出「${tile.label}」开没开"
        if (want == null) return done("${tile.label}现在${if (state) "开着" else "关着"}。", stateDesc(p, tile.how), ui.trace) to null
        if (state == want) return done("${tile.label}本来就${if (state) "开着" else "关着"}。", stateDesc(p, tile.how), ui.trace) to null
        val stable = LinkedHashMap<String, Any?>().apply { put("id", node.rid.substringAfterLast(":id/")); putAll(tile.sel) }
        ui.click(node = node, xml = x, what = "控制中心的「${tile.label}」开关", stable = stable)
        var end = Clock.mono() + 4.0
        var confirmed = false
        while (Clock.mono() < end) {
            Clock.sleep(0.35)
            if (!confirmed && confirmDialog(ui, tile.label)) {
                confirmed = true
                end = maxOf(end, Clock.mono() + 3.0)
                continue
            }
            val (hits, _) = ui.find(tile.sel)
            if (tileState(p, tile.how, pickTile(hits)) == want) {
                return done("${tile.label}${if (want) "打开" else "关掉"}了。", "点了控制中心的开关，${stateDesc(p, tile.how)}", ui.trace) to null
            }
        }
        return handover("在控制中心点了「${tile.label}」开关，没核对到它变成${if (want) "开" else "关"}；看一下控制中心", commands = ui.trace) to null
    }

    /** 全局搜索里点了结果以后，等那一页真换过来、画面停稳再动手。 */
    private fun afterSearch(ui: Ui, timeout: Double = 3.0) {
        val end = Clock.mono() + timeout
        while (Clock.mono() < end && ui.current().activePackage == QSB) Clock.sleep(0.2)
        ui.settle(300, 2000)
    }

    /** 控制中心做不了的：去设置里那一页，按开关的名字拨。 */
    private fun fallbackSettings(plan: Plan, env: Env, now: ZonedDateTime, avoid: Set<String>, why: String): Outcome? {
        val tile = TILES.getValue(plan.str("tile"))
        val want = plan.bool("want") ?: return null
        val out = L0.execute(Plan("find_setting", linkedMapOf<String, Any?>("item" to tile.label)), env, now, avoid)
        if (out == null || out.status != "done") return null
        afterSearch(Ui(env, avoid))
        val res = doToggle(Plan("toggle", linkedMapOf<String, Any?>("name" to tile.label, "on" to want)), env, now, avoid, null)
        if (res != null) {
            res.checked = "$why；${res.checked}"
            res.commands = (out.commands + res.commands).toMutableList()
        }
        return res
    }

    private val BRIGHT = mapOf("text" to "屏幕亮度", "cls" to "SeekBar")

    private fun slider(p: Phone, sel: Map<String, Any?>): Map<String, Any?>? {
        val nodes = p.req("find", "sel" to sel)["nodes"].asList().map { it.asMap() }.filter { "range" in it }
        return if (nodes.size == 1) nodes[0] else null
    }

    /** 亮度：控制中心里竖着的那根滑块，像人一样从现在的位置拖到要的位置，拖完读回来，差得多再拖一次。 */
    private fun doBrightness(plan: Plan, env: Env, now: ZonedDateTime, avoid: Set<String>, s: ListHolder?): Outcome? {
        val p = env.phone
        val ui = Ui(env, avoid)
        try {
            openQs(ui)
            var n = slider(p, BRIGHT) ?: return handover("控制中心里没找到唯一的亮度滑块；照平常的办法调亮度", commands = ui.trace)
            val rg = n["range"].asList().map { (it as Number).toDouble() }
            val (lo, hi) = rg[0] to rg[1]
            val (x1, y1, x2, y2) = n["bounds"].asList().map { (it as Number).toInt() }
            var frac = if (hi > lo) (rg[2] - lo) / (hi - lo) else 0.0
            val start = frac
            val target = if ("to" in plan.slots) plan.dbl("to") else maxOf(0.0, minOf(1.0, frac + plan.dbl("step")))
            val beforeSetting = setting(p, "system", "screen_brightness")
            val cx = (x1 + x2) / 2
            fun yOf(f: Double) = Py.round(y2 - f * (y2 - y1))
            for (k in 0 until 2) {
                p.req("swipe", "x1" to cx, "y1" to yOf(frac), "x2" to cx, "y2" to yOf(target), "duration" to 500)
                ui.trace.add("把亮度滑块从 ${Py.round(frac * 100)}% 拖到 ${Py.round(target * 100)}%")
                Clock.sleep(0.6)
                n = slider(p, BRIGHT) ?: break
                frac = if (hi > lo) ((n["range"].asList()[2] as Number).toDouble() - lo) / (hi - lo) else 0.0
                if (Math.abs(frac - target) <= 0.05) break
            }
            val afterSetting = setting(p, "system", "screen_brightness")
            if (Math.abs(frac - start) < 0.02) return handover("拖了控制中心的亮度滑块，亮度没变；照平常的办法调亮度", commands = ui.trace)
            return done("屏幕亮度调到 ${Py.round(frac * 100)}% 了。",
                "滑块 ${Py.round(start * 100)}% → ${Py.round(frac * 100)}%（要的是 ${Py.round(target * 100)}%）；screen_brightness $beforeSetting → $afterSetting", ui.trace)
        } finally {
            ui.closeShade()
        }
    }

    // ---- 手电筒、锁屏、截屏

    private fun doTorch(plan: Plan, env: Env, now: ZonedDateTime, avoid: Set<String>, s: ListHolder?): Outcome? {
        val p = env.phone
        val want = plan.bool("on") == true
        var r = p.req("torch", "op" to "get")
        if (r.ok() && r["on"] == want) return done("手电筒本来就${if (want) "开着" else "关着"}。", "手电筒的状态")
        r = p.req("torch", "op" to if (want) "on" else "off")
        if (r.ok() && r["on"] == want) return done("手电筒${if (want) "打开" else "关掉"}了。", "手电筒 ${r["before"]} → ${r["on"]}")
        val res = doQs(Plan("qs", linkedMapOf<String, Any?>("tile" to "torch", "want" to want)), env, now, avoid, s)
        res?.checked = "直接开关没成（${r["error"]}）；${res?.checked}"
        return res
    }

    private fun doLock(plan: Plan, env: Env, now: ZonedDateTime, avoid: Set<String>, s: ListHolder?): Outcome? {
        val ui = Ui(env, avoid)
        ui.globalAction("lock_screen")
        val end = Clock.mono() + 3
        while (Clock.mono() < end) {
            Clock.sleep(0.4)
            if (env.phone.req("screen")["interactive"] == false) return done("锁屏了。", "屏幕灭了（V0 的 screen）", ui.trace)
        }
        return handover("按了锁屏，屏幕没灭；看一下", commands = ui.trace)
    }

    private const val SHOT_PKG = "com.oplus.screenshot"

    private fun shotWindow(p: Phone): Boolean = p.req("windows")["windows"].asList().any { it.asMap()["package"] == SHOT_PKG }

    /**
     * 截屏：按了以后看截屏的窗口（预览）出没出来（App 没有读相册的权限，原来是 adb 看截屏目录多没多一张）。
     * 预览出来以后等它自己收起来再回话（最多 8 秒，不去碰它）：10/26 头一遍没等，预览还浮在屏幕上，下一句「念一下这一页」
     * 念成了预览，「点第二个」点到了预览上的「长截屏」；ColorOS 也是预览收起来前后才把图存进相册。
     */
    private fun doScreenshot(plan: Plan, env: Env, now: ZonedDateTime, avoid: Set<String>, s: ListHolder?): Outcome? {
        val ui = Ui(env, avoid)
        val before = shotWindow(env.phone)
        ui.globalAction("screenshot")
        var end = Clock.mono() + 6
        while (Clock.mono() < end) {
            Clock.sleep(0.3)
            if (!before && shotWindow(env.phone)) {
                end = Clock.mono() + 8
                while (Clock.mono() < end && shotWindow(env.phone)) Clock.sleep(0.3)
                val gone = !shotWindow(env.phone)
                return done("截好了，存在相册的截屏里。", "截屏的预览窗口出来了（$SHOT_PKG）" + if (gone) "，又收起来了" else "，8 秒还没收起来", ui.trace)
            }
        }
        return handover("按了截屏，没看到截屏的预览；看一下", commands = ui.trace)
    }

    private val FONT_SLIDERS = listOf(mapOf("id" to "font_seek_bar"), mapOf("cls" to "SeekBar", "below" to mapOf("text" to "字体大小"), "index" to 0))

    private fun fontSlider(p: Phone): Pair<Map<String, Any?>?, Map<String, Any?>?> {
        for (sel in FONT_SLIDERS) slider(p, sel)?.let { return it to sel }
        return null to null
    }

    /** 字大字小：全局搜索打开「字体」那一页，在「字体大小」滑块上要的那一档按一下，点「应用」；核对系统的字体比例。 */
    private fun doFont(plan: Plan, env: Env, now: ZonedDateTime, avoid: Set<String>, s: ListHolder?): Outcome? {
        val p = env.phone
        val before = setting(p, "system", "font_scale")
        val out = L0.execute(Plan("find_setting", linkedMapOf<String, Any?>("item" to "字体大小")), env, now, avoid)
        if (out == null || out.status != "done") return if (out != null && out.status == "handback") out else null
        val ui = Ui(env, avoid)
        ui.trace.addAll(out.commands)
        afterSearch(ui)
        val (n, _) = fontSlider(p)
        if (n == null) return handover("打开了字体大小那一页，没找到「字体大小」的滑块；照平常的办法调字体", commands = ui.trace)
        val page = ui.current().activePackage
        val rg = n["range"].asList().map { (it as Number).toDouble() }
        val (lo, hi, cur) = rg
        val how = plan.str("how")
        val step = if (hi - lo <= 20) 1.0 else (hi - lo) / 6
        val raw = when (how) {
            "max" -> hi
            "min" -> lo
            "up" -> minOf(hi, cur + step)
            else -> maxOf(lo, cur - step)
        }
        if (raw == cur) return done("字已经是${if (cur == hi) "最大" else "最小"}了。", "滑块 ${Calc.fmt(cur)}（${Calc.fmt(lo)}～${Calc.fmt(hi)}）", ui.trace)
        val (x1, y1, x2, y2) = n["bounds"].asList().map { (it as Number).toInt() }
        val pad = (y2 - y1) / 2
        fun xs(v: Double) = Py.round(x1 + pad + (v - lo) / (hi - lo) * (x2 - x1 - 2 * pad)).toInt()
        val y = (y1 + y2) / 2
        ui.tap(xs(raw), y, what = "字体大小滑块的第 ${Calc.fmt(raw)} 档（原来第 ${Calc.fmt(cur)} 档）")
        Clock.sleep(0.5)
        var got = fontSlider(p).first?.let { (it["range"].asList()[2] as Number).toDouble() }
        if (got != null && got != raw) {
            p.req("swipe", "x1" to xs(got), "y1" to y, "x2" to xs(raw), "y2" to y, "duration" to 500)
            ui.trace.add("按了没到那一档（在第 ${Calc.fmt(got)} 档），拖了过去")
            Clock.sleep(0.5)
            got = fontSlider(p).first?.let { (it["range"].asList()[2] as Number).toDouble() }
        }
        var after = waitFont(p, before, 1.5)
        if (after == before) {   // 17 上这一页底下有「应用」：拨了还要点它才生效
            val sel = linkedMapOf<String, Any?>("text" to "应用", "cls" to "Button")
            if (page.isNotEmpty()) sel["pkg"] = page
            val (hits, x) = ui.find(sel)
            if (hits.size == 1) {
                ui.click(node = hits[0], xml = x, what = "「应用」")
                after = waitFont(p, before, 3.0)
            }
        }
        val bigger = runCatching { after.toDouble() > before.toDouble() }.getOrNull()
        if (after == before || bigger == null || bigger != (how == "up" || how == "max")) {
            return handover("在字体大小的滑块上按了第 ${Calc.fmt(raw)} 档（原来第 ${Calc.fmt(cur)} 档，按完是第 ${Calc.fmt(got)} 档），系统的字体比例没按要的变（$before → $after）；看一下",
                commands = ui.trace)
        }
        return done("字调${if (bigger) "大" else "小"}了（字体比例 $before → $after）。", "font_scale $before → $after，滑块 ${Calc.fmt(cur)} → ${Calc.fmt(got)}", ui.trace)
    }

    private fun waitFont(p: Phone, before: String, timeout: Double): String {
        val end = Clock.mono() + timeout
        var after = before
        while (Clock.mono() < end) {
            Clock.sleep(0.4)
            after = setting(p, "system", "font_scale")
            if (after != before) break
        }
        return after
    }

    // ================================================================ 通用：念这一页、点、搜、填、开关、翻页、返回、切 App、关 App、底部标签

    private fun readingItems(screen: Screen): List<Element> =
        screen.elements.filter { it.interactive && it.kind != "列表" && (it.names.isNotEmpty() || it.desc.isNotEmpty()) }
            .sortedWith(compareBy({ it.bounds[1] }, { it.bounds[0] }))

    private fun speak(e: Element): String {
        val name = if (e.names.isNotEmpty()) e.names.take(2).joinToString("、") else e.desc
        val state = when (e.kind) {
            "开关" -> if ("开" in e.states) "，开着" else "，关着"
            "复选框", "单选项" -> if ("已选" in e.states) "，选了" else "，没选"
            else -> ""
        }
        val kind = mapOf("输入框" to "输入框", "开关" to "开关", "复选框" to "复选框", "单选项" to "选项")[e.kind] ?: ""
        return name + if (kind.isNotEmpty()) "（$kind$state）" else ""
    }

    private const val READ_MAX = 8

    private fun doReadScreen(plan: Plan, env: Env, now: ZonedDateTime, avoid: Set<String>, s: ListHolder?): Outcome? {
        val ui = Ui(env, avoid)
        val screen = Screen(ui.xml(), ui.w, ui.h)
        if (screen.package_ in avoid) return Outcome("handback", message = "这个 App 测试时不碰，交给你。", reason = "private_app", checked = "测试时不碰的 App")
        val app = appLabel(env.phone, screen.package_)
        val heads = screen.elements.filter { !it.interactive && it.names.isNotEmpty() && it.bounds[1] < ui.h * 0.16 }
        val title = heads.firstOrNull()?.names?.get(0) ?: ""
        val items = readingItems(screen)
        val shown = items.take(READ_MAX)
        var msg = "现在在「$app」" + (if (title.isNotEmpty()) "，页面上方写着「$title」" else "") + "。"
        if (shown.isNotEmpty()) {
            msg += "能点的有：" + shown.mapIndexed { i, e -> "${i + 1}、${speak(e)}" }.joinToString("；")
            if (items.size > READ_MAX) msg += "；还有 ${items.size - READ_MAX} 项，说「往下翻」再念"
            msg += "。说「点第几个」就点那一个。"
        } else {
            msg += "这一页上没有能点的、带名字的东西。"
        }
        if (s != null) {
            s.lastList = shown.map { mapOf("bounds" to it.bounds.toList(), "label" to speak(it), "names" to it.names, "desc" to it.desc) }
            s.lastListPackage = screen.package_
        }
        return done(msg, "念了 ${shown.size} 项（这一页能点的带名字的一共 ${items.size} 项）")
    }

    /** 这一页长什么样：带字的控件和它们的状态。 */
    fun pageSig(screen: Screen): Set<String> =
        screen.elements.map { it.kind + "\u0001" + it.names.joinToString("\u0002") + "\u0001" + it.desc + "\u0001" + it.states.joinToString("\u0002") }.toSet()

    private fun fingerprint(ui: Ui): Set<String>? = try {
        pageSig(Screen(ui.xml(), ui.w, ui.h))
    } catch (e: NotFound) {
        null
    }

    private fun changed(ui: Ui, before: Set<String>?, timeout: Double = 1.5): Boolean {
        val end = Clock.mono() + timeout
        while (Clock.mono() < end) {
            Clock.sleep(0.3)
            if (fingerprint(ui) != before) return true
        }
        return false
    }

    private fun doClickIndex(plan: Plan, env: Env, now: ZonedDateTime, avoid: Set<String>, s: ListHolder?): Outcome? {
        val items = s?.lastList.orEmpty()
        val n = plan.int("n")
        if (n !in 1..items.size) return done("刚才只念了 ${items.size} 项，没有第 $n 个。", "超出刚念的列表")
        val item = items[n - 1]
        val ui = Ui(env, avoid)
        val x = ui.xml()
        val nodes = Sel.parse(x)
        val names = item["names"].strList()
        val want = Screen.normText(names.firstOrNull() ?: (item["desc"] as String?).orEmpty())
        val cands = Sel.find(nodes, mapOf("bounds" to item["bounds"]), ui.w, ui.h)
        val hit = cands.firstOrNull { nd ->
            val texts = nd.names().map { Screen.normText(it) } + Sel.descendants(nd).flatMap { c -> c.names().map { Screen.normText(it) } }
            want in texts
        } ?: return handover("用户要点刚才念的第 $n 个「${item["label"]}」，可页面已经变了、原地找不到它；看一下现在的页面再点", checked = "页面变了")
        val ch = clickAndSee(ui, Sel.clickTarget(hit), x, "第 $n 个「${item["label"]}」")
        return done("点了第 $n 个「${item["label"]}」。" + if (ch) "" else "页面看起来没变。", if (ch) "页面变了" else "页面没变", ui.trace)
    }

    /** 点一下，看页面变没变；发点击动作说成功、页面却没变的，真按一下再看。 */
    private fun clickAndSee(ui: Ui, node: Node, xml: String, what: String): Boolean {
        val before = pageSig(Screen(xml, ui.w, ui.h))
        ui.click(node = node, xml = xml, what = what)
        if (changed(ui, before)) return true
        val x2 = ui.xml()
        val hits = Sel.find(Sel.parse(x2), mapOf("bounds" to node.boundsList()), ui.w, ui.h)
        if (hits.isEmpty()) return true
        ui.click(node = hits[0], xml = x2, what = "$what（真按一下）", how = "tap")
        return changed(ui, before)
    }

    private fun doClickName(plan: Plan, env: Env, now: ZonedDateTime, avoid: Set<String>, s: ListHolder?): Outcome? {
        val name = plan.str("name")
        val ui = Ui(env, avoid)
        val x = ui.xml()
        val screen = Screen(x, ui.w, ui.h)
        if (screen.package_ in avoid || screen.package_ in Ui.LAUNCHERS) return null
        val (target, matched, layer) = Sel.findNamed(Sel.parse(x), name, ui.w, ui.h, Sel.vocab(env.data.words))
        if (target == null) return null
        val how = mapOf(1 to "", 2 to "", 3 to "（同义词）", 4 to "（按 id 认的）", 5 to "（只差一个字）").getValue(layer)
        val label = if (!matched!!.label().startsWith("(")) matched.label() else name
        val ch = clickAndSee(ui, target, x, "「$label」$how")
        return done("点了「$label」。" + if (ch) "" else "页面看起来没变。", if (ch) "页面变了" else "页面没变", ui.trace)
    }

    private val TYPE_AHEAD = setOf("com.android.settings")
    private val SEARCH_ENTRY = "^搜索$|^搜索框|^搜索栏"

    private fun doSearchHere(plan: Plan, env: Env, now: ZonedDateTime, avoid: Set<String>, s: ListHolder?): Outcome? {
        val kw = plan.str("keyword")
        val ui = Ui(env, avoid)
        val cur = ui.current()
        val pkg = cur.activePackage.ifEmpty { cur.pkg }
        if (pkg.isEmpty() || pkg in Ui.LAUNCHERS || pkg in avoid || pkg == Ui.SYSTEMUI || pkg == QSB) return null
        val app = appLabel(env.phone, pkg)
        val x = ui.xml()
        val top = listOf(0, 0, 1, 0.25)
        var entry = ui.find(mapOf("editable" to true, "area" to top), x).first
        if (entry.size != 1) {
            entry = ui.find(mapOf("text_re" to SEARCH_ENTRY, "area" to top), x).first
            if (entry.isEmpty()) entry = ui.find(mapOf("id" to "search", "area" to top), x).first
        }
        if (entry.size != 1) return handover("想在${app}里搜「$kw」，这一页上没找到唯一的搜索框；看一下再搜", checked = "没找到搜索框")
        val focused = mapOf("editable" to true, "focused" to true)
        ui.click(node = Sel.clickTarget(entry[0]), xml = x, what = "搜索框")
        var (box, _) = ui.wait(focused, timeout = 2.5)
        if (box.isEmpty()) {
            var (again, x2) = ui.find(mapOf("editable" to true, "area" to top))
            if (again.size != 1) again = ui.find(mapOf("text_re" to SEARCH_ENTRY, "area" to top), x2).first
            if (again.size == 1) {
                ui.click(node = again[0], xml = x2, what = "搜索框（真按一下）", how = "tap")
                box = ui.wait(focused, timeout = 2.5).first
            }
        }
        if (box.isEmpty()) return handover("点了${app}的搜索框，没等到能输入的框；接着搜「$kw」", commands = ui.trace)
        if (pkg in TYPE_AHEAD) {
            ui.type(kw, sel = focused, enter = false, pkg = pkg)
            if (waitResults(ui, kw, 2.5)) return done("在${app}里搜了「$kw」，结果出来了。", "顶上搜索栏里是这个词、结果出来了（边输边出）", ui.trace)
            return handover("在${app}的搜索框里输了「$kw」，没看到结果；看一下", commands = ui.trace)
        }
        ui.type(kw, sel = focused, enter = true, pkg = pkg)
        if (waitResults(ui, kw, 4.0)) return done("在${app}里搜了「$kw」，结果出来了。", "顶上搜索栏里是这个词、结果出来了", ui.trace)
        return handover("在${app}的搜索框里输了「$kw」并按了回车，没核对到搜索结果页；看一下，没搜起来就点「搜索」", commands = ui.trace)
    }

    private fun waitResults(ui: Ui, kw: String, timeout: Double): Boolean {
        val end = Clock.mono() + timeout
        while (Clock.mono() < end) {
            Clock.sleep(0.4)
            if (L0.inSearchBar(ui.screen(), kw) != null) return true
        }
        return false
    }

    private fun doType(plan: Plan, env: Env, now: ZonedDateTime, avoid: Set<String>, s: ListHolder?): Outcome? {
        val text = plan.str("text")
        val ui = Ui(env, avoid)
        val x = ui.xml()
        val screen = Screen(x, ui.w, ui.h)
        if (screen.package_ in avoid) return null
        var boxes = ui.find(mapOf("editable" to true, "focused" to true), x).first
        if (boxes.size != 1) boxes = ui.find(mapOf("editable" to true), x).first
        if (boxes.size != 1) return null
        ui.type(text, sel = mapOf("editable" to true, "bounds" to boxes[0].boundsList()), enter = false, pkg = screen.package_)
        Clock.sleep(0.3)
        val (hits, _) = ui.find(mapOf("editable" to true, "bounds" to boxes[0].boundsList()))
        if (hits.isNotEmpty() && Screen.normText(hits[0].text) == Screen.normText(text)) return done("输好了：「$text」。", "输入框里是这几个字", ui.trace)
        return handover("往输入框里填了「$text」，没核对上框里的字；看一下", commands = ui.trace)
    }

    /** 这一页上名字是 label 的那一行的开关。 */
    fun rowSwitch(nodes: List<Node>, label: String, w: Int, h: Int): Node? {
        val named = Sel.find(nodes, mapOf("text" to label), w, h)
        named.firstOrNull { it.flag("checkable") }?.let { return it }
        for (nd in named) {
            val top = nd.bounds[1]
            val bottom = nd.bounds[3]
            val row = nodes.filter { it.visible && it.flag("checkable") && it.bounds[1] < bottom && it.bounds[3] > top && it.bounds[0] >= nd.bounds[0] }
            if (row.size == 1) return row[0]
            if (row.isNotEmpty()) return row.minByOrNull { it.bounds[0] - nd.bounds[2] }
        }
        return null
    }

    fun doToggle(plan: Plan, env: Env, now: ZonedDateTime, avoid: Set<String>, s: ListHolder?): Outcome? {
        val name = plan.str("name")
        val want = plan.bool("on") == true
        val ui = Ui(env, avoid)
        var x = ui.xml()
        val screen = Screen(x, ui.w, ui.h)
        if (screen.package_ in avoid) return null
        var sw = rowSwitch(Sel.parse(x), name, ui.w, ui.h) ?: return null
        if (sw.flag("checked") == want) return done("「$name」本来就${if (want) "开着" else "关着"}。", "开关的状态", ui.trace)
        try {
            ui.click(node = sw, xml = x, what = "「$name」开关")
        } catch (e: NotFound) {
            Clock.sleep(0.5)
            x = ui.xml()
            sw = rowSwitch(Sel.parse(x), name, ui.w, ui.h) ?: return handover("点「$name」开关时页面变了，再找没找到它；看一下现在的页面", commands = ui.trace)
            if (sw.flag("checked") == want) return done("「$name」${if (want) "打开" else "关掉"}了。", "重新找到的开关已经是要的状态", ui.trace)
            ui.click(node = sw, xml = x, what = "「$name」开关（重新找到的）")
        }
        val end = Clock.mono() + 2.5
        while (Clock.mono() < end) {
            Clock.sleep(0.3)
            val nowSw = rowSwitch(Sel.parse(ui.xml()), name, ui.w, ui.h)
            if (nowSw != null && nowSw.flag("checked") == want) return done("「$name」${if (want) "打开" else "关掉"}了。", "开关变成了${if (want) "开" else "关"}", ui.trace)
        }
        return handover("点了「$name」开关，没核对到它变成${if (want) "开" else "关"}（也许弹了确认框）；看一下", commands = ui.trace)
    }

    private fun doScroll(plan: Plan, env: Env, now: ZonedDateTime, avoid: Set<String>, s: ListHolder?): Outcome? {
        val ui = Ui(env, avoid)
        val before = fingerprint(ui)
        val edge = plan.bool("edge") == true
        val dir = plan.str("dir")
        val n = ui.scroll(dir, times = if (edge) 15 else 1)
        Clock.sleep(0.5)
        val ch = fingerprint(ui) != before
        val word = if (dir == "down") "下" else "上"
        if (n == 0 || !ch) return done("已经到${if (word == "下") "底" else "顶"}了，翻不动了。", "翻了页面没变", ui.trace)
        s?.lastList = null
        return done("翻到${if (edge) "最${word}面" else if (word == "下") "下一页" else "上一页"}了。", "页面变了", ui.trace)
    }

    private fun doBack(plan: Plan, env: Env, now: ZonedDateTime, avoid: Set<String>, s: ListHolder?): Outcome? {
        val ui = Ui(env, avoid)
        val beforeCur = ui.current()
        val before = fingerprint(ui)
        ui.back()
        val ch = changed(ui, before)
        val after = ui.current()
        val where = if (after.pkg.isNotEmpty()) appLabel(env.phone, after.pkg) else ""
        if (after.pkg in Ui.LAUNCHERS) return done("返回到桌面了。", "前台是桌面", ui.trace)
        return done("返回了上一页" + (if (where.isNotEmpty()) "，现在在「$where」" else "") + "。" + if (ch) "" else "页面看起来没变。",
            "${beforeCur.activity} → ${after.activity}", ui.trace)
    }

    private fun doRecent(plan: Plan, env: Env, now: ZonedDateTime, avoid: Set<String>, s: ListHolder?): Outcome? {
        val ui = Ui(env, avoid)
        val cur = ui.current()
        val skip = Ui.LAUNCHERS + setOf(Ui.SYSTEMUI, V0_PKG, QSB, cur.pkg, cur.activePackage) + avoid
        val target = cur.recent.firstOrNull { it !in skip } ?: return done("最近没有别的 App 可以切回去。", "最近用过的里没有别的 App")
        val entries = Dev.launchers(env.phone)[target]
        if (entries.isNullOrEmpty()) return null
        if (ui.open(entries[0], timeout = 8.0)) return done("切回「${appLabel(env.phone, target)}」了。", "前台是 $target", ui.trace)
        val c = ui.current()
        return handover("想切回${appLabel(env.phone, target)}，前台没核对到它（现在是 ${c.pkg.ifEmpty { c.activePackage }}）；看一下", commands = ui.trace)
    }

    /** 关掉这个 App：在最近任务里把卡片划掉（close_app，划完自己回桌面），核对回到了桌面。 */
    private fun doCloseApp(plan: Plan, env: Env, now: ZonedDateTime, avoid: Set<String>, s: ListHolder?): Outcome? {
        val ui = Ui(env, avoid)
        val cur = ui.current()
        val pkg = cur.pkg
        if (pkg.isEmpty() || pkg in Ui.LAUNCHERS) return done("现在就在桌面，没有要关的 App。", "前台是桌面")
        if (pkg == Ui.SYSTEMUI || pkg == V0_PKG) return null
        val label = appLabel(env.phone, pkg)
        val r = env.phone.req("close_app", "package" to pkg, "label" to label)
        ui.trace.add(if (r.ok()) "在最近任务里划掉了「$label」" else "想在最近任务里划掉「$label」，没划成（${r["error"]}）")
        Clock.sleep(0.5)
        if (ui.current().pkg in Ui.LAUNCHERS) {
            return if (r.ok()) done("把「$label」关掉了，回到了桌面。", "最近任务里的卡片没了，前台是桌面", ui.trace)
            else handover("想关掉$label，最近任务里没划掉它（${r["error"]}）；看一下", commands = ui.trace)
        }
        return handover("想关掉$label，划完前台不是桌面；看一下", commands = ui.trace)
    }

    private fun doOpenTab(plan: Plan, env: Env, now: ZonedDateTime, avoid: Set<String>, s: ListHolder?): Outcome? {
        val app = plan.str("app")
        val pkg = plan.str("package")
        val tab = plan.str("tab")
        if (pkg in avoid || pkg in Safety.FINANCIAL_PACKAGES) return null
        val entries = Dev.launchers(env.phone)[pkg]
        if (entries.isNullOrEmpty()) return null
        val ui = Ui(env, avoid)
        val opened = Clock.mono()
        if (!ui.open(entries[0], timeout = 8.0)) {
            val c = ui.current()
            return handover("打开$app，前台没核对到它（现在是 ${c.pkg.ifEmpty { c.activePackage }}）；看一下", commands = ui.trace)
        }
        val sel = mapOf("text" to tab, "area" to listOf(0, 0.82, 1, 1))
        val end = Clock.mono() + 8
        while (Clock.mono() < end) {
            Clock.sleep(0.4)
            if (ui.current().activePackage != pkg) continue
            val x = ui.xml()
            if (ui.popups(pkg, Clock.mono() - opened, x) != null) continue
            val (hits, _) = ui.find(sel, x)
            if (hits.size == 1) {
                val ch = clickAndSee(ui, Sel.clickTarget(hits[0]), x, "底部的「$tab」")
                return done("打开了${app}的「$tab」。", if (ch) "页面变了" else "点了底部标签，页面没变", ui.trace)
            }
            val (here, _) = ui.find(mapOf("text_re" to "^" + Py.escape(tab) + "\\s*(\\(\\d+\\))?$", "area" to listOf(0, 0, 1, 0.15)), x)
            if (here.isNotEmpty() && Clock.mono() - opened > 2.5) {
                return done("打开了$app，现在就在「$tab」。", "页面顶上是「${here[0].text.ifEmpty { here[0].desc }}」", ui.trace)
            }
        }
        return handover("打开了$app，底部没找到「$tab」这个标签；看一下页面，找到「$tab」再点", commands = ui.trace, action = Outcome.openApp(app))
    }

    private val SKILLS: Map<String, (Plan, Env, ZonedDateTime, Set<String>, ListHolder?) -> Outcome?> = mapOf(
        "time" to ::doTime, "date" to ::doDate, "world_time" to ::doWorldTime, "calc" to ::doCalc, "battery" to ::doBattery,
        "network" to ::doNetwork, "storage" to ::doStorage, "about" to ::doAbout, "media" to ::doMedia, "now_playing" to ::doNowPlaying,
        "volume" to ::doVolume, "ringer" to ::doRinger, "qs" to ::doQs, "brightness" to ::doBrightness, "torch" to ::doTorch,
        "lock" to ::doLock, "screenshot" to ::doScreenshot, "font" to ::doFont, "read_screen" to ::doReadScreen,
        "click_index" to ::doClickIndex, "click_name" to ::doClickName, "search_here" to ::doSearchHere, "type" to ::doType,
        "toggle" to ::doToggle, "scroll" to ::doScroll, "back" to ::doBack, "recent" to ::doRecent, "close_app" to ::doCloseApp,
        "open_tab" to ::doOpenTab,
    )

    val NAMES: Set<String> get() = SKILLS.keys

    @Suppress("unused")
    private val unusedUnit = ChronoUnit.DAYS
}
