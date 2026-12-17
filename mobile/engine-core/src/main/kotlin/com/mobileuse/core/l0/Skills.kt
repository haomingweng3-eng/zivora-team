package com.mobileuse.core.l0

/**
 * L0 技能执行器（agent/skills.py 搬过来的）：照「页面地图 + 技能」两份数据文件在手机上一步步做，执行器只有这一份。
 * 页面地图、技能、每一步怎么写，见那个文件的开头。和 Python 那边不一样的：原来走 adb 的几处换成了 V0 的命令（docs/architecture/adb-migration.md）——
 * 关掉 App 用 close_app（在最近任务里把卡片划掉），开链接、系统意图用 intent，从主页重开用 open 带 clear_task。
 */
class PageMap(data: Map<String, Any?>) {
    val app: String = (data["app"] as String?).orEmpty()
    val version: String = Py.str(data["version"] ?: "")
    val pages: Map<String, Any?> = data["pages"].asMap()

    fun page(name: String?): Map<String, Any?> = pages[name].asMap()

    /** 现在在哪一页：对得上的最具体的那一页，都对不上回 null。 */
    fun which(nodes: List<Node>, activity: String, w: Int, h: Int): String? = at(nodes, activity, w, h).firstOrNull()

    /** 对得上的页，具体的在前（写了 part_of 的两页都对上时只算它，它所属的那页排到后面）。 */
    fun at(nodes: List<Node>, activity: String, w: Int, h: Int): List<String> {
        val seen = pages.keys.filter { isPage(it, nodes, activity, w, h) }
        val parents = seen.map { page(it)["part_of"] }.toSet()
        return seen.filter { it !in parents } + seen.filter { it in parents }
    }

    fun isPage(name: String, nodes: List<Node>, activity: String, w: Int, h: Int): Boolean {
        val page = page(name)
        if (app.isNotEmpty() && nodes.isNotEmpty() && nodes.none { it.pkg == app }) return false
        val act = page["activity"] as String?
        if (!act.isNullOrEmpty() && !Py.re(act).matcher(activity).find()) return false
        if (page["not"].asList().any { Sel.find(nodes, it.asMap(), w, h).isNotEmpty() }) return false
        val isList = page["is"].asList()
        return isList.isNotEmpty() && isList.all { Sel.find(nodes, it.asMap(), w, h).isNotEmpty() }
    }

    /** 页上的固定控件：几种认法按顺序试，第一种找到唯一一个的就是它。回 (控件, 用的是第几种认法)。 */
    fun control(pageName: String?, name: String, nodes: List<Node>, w: Int, h: Int): Pair<Node, Int> {
        val ways = page(pageName)["controls"].asMap()[name].asList()
        if (ways.isEmpty()) throw NotFound("页面地图里「$pageName」没有控件「$name」")
        for ((k, s) in ways.withIndex()) {
            val sel = s.asMap()
            val hits = Sel.find(nodes, sel, w, h)
            if (hits.size == 1 || (hits.isNotEmpty() && "index" in sel)) return hits[0] to k
        }
        throw NotFound("「$pageName」上没找到「$name」（${ways.size} 种认法都没对上）")
    }

    /** 列表的条目，从上到下，剔掉广告、推广这类；每个回 (条目控件, 标题)。 */
    fun items(pageName: String?, name: String, nodes: List<Node>, w: Int, h: Int): List<Pair<Node, String>> {
        val spec = page(pageName)["lists"].asMap()[name].asMap()
        if (spec.isEmpty()) throw NotFound("页面地图里「$pageName」没有列表「$name」")
        val boxes = Sel.find(nodes, spec["container"].asMap(), w, h)
        if (boxes.isEmpty()) throw NotFound("「$pageName」上没找到列表「$name」")
        val box = boxes[0]
        val sel = LinkedHashMap(spec["item"]?.asMap() ?: mapOf("clickable" to true))
        sel["within"] = mapOf("bounds" to box.boundsList())
        val out = mutableListOf<Pair<Node, String>>()
        for (it in Sel.find(nodes, sel, w, h)) {
            if (out.isNotEmpty() && inside(it, out.last().first)) continue
            val sub = Sel.subtree(it)
            if (spec["skip"].asList().any { s -> Sel.find(sub, s.asMap(), w, h).isNotEmpty() }) continue
            val longest = { sub.mapNotNull { n -> (n.text.ifEmpty { n.desc }).ifEmpty { null } }.maxByOrNull { s -> s.length } ?: "" }
            val title: String
            if (Py.truthy(spec["title_join"])) {
                val parts = Sel.find(sub, spec["title_join"].asMap(), w, h).filter { n -> n.text.isNotEmpty() || n.desc.isNotEmpty() }
                val inner = parts.filter { n -> parts.none { m -> m !== n && inside(m, n) && under(m, n) } }.sortedBy { n -> n.order }
                title = inner.joinToString("") { n -> Py.strip(n.text.ifEmpty { n.desc }) }.ifEmpty { longest() }
            } else if (Py.truthy(spec["title_any"])) {
                var hits: List<Node> = emptyList()
                for (t in spec["title_any"].asList()) {
                    val x = Sel.find(sub, t.asMap(), w, h)
                    if (x.isNotEmpty()) {
                        hits = x
                        break
                    }
                }
                if (hits.isEmpty() && Py.truthy(spec["need_title"])) continue
                title = if (hits.isNotEmpty()) hits[0].text.ifEmpty { hits[0].desc } else longest()
            } else if (spec["title"] is List<*>) {
                val parts = spec["title"].asList().map { t -> Sel.find(sub, t.asMap(), w, h) }
                title = parts.filter { p -> p.isNotEmpty() }.joinToString((spec["title_sep"] as String?) ?: "，") { p -> clean(p[0].text.ifEmpty { p[0].desc }) }
            } else {
                val titles = if (Py.truthy(spec["title"])) Sel.find(sub, spec["title"].asMap(), w, h) else emptyList()
                title = if (titles.isNotEmpty()) titles[0].text.ifEmpty { titles[0].desc } else longest()
            }
            out.add(it to clean(title))
        }
        return out
    }

    /** 列表里夹着的、不算条数的块（B 站结果页的 UP 主卡片）：回 [(控件, 要说的话)]，从上到下。 */
    fun notes(pageName: String?, name: String, nodes: List<Node>, w: Int, h: Int): List<Pair<Node, String>> {
        val spec = page(pageName)["lists"].asMap()[name].asMap()
        val boxes = if (Py.truthy(spec["notes"])) Sel.find(nodes, spec["container"].asMap(), w, h) else emptyList()
        if (boxes.isEmpty()) return emptyList()
        val out = mutableListOf<Pair<Node, String>>()
        for (note in spec["notes"].asList()) {
            val n0 = note.asMap()
            val sel = LinkedHashMap(n0["sel"].asMap())
            sel["within"] = mapOf("bounds" to boxes[0].boundsList())
            val say = (n0["say"] as String?) ?: "{text}"
            out += Sel.find(nodes, sel, w, h).map { it to say.replace("{text}", clean(it.text.ifEmpty { it.desc })) }
        }
        return out.sortedBy { it.first.bounds[1] }
    }

    /** 碰上就交还的页（页面地图里写了 handback）：对上了回 (页名, handback)，没有回 null。 */
    fun stop(nodes: List<Node>, w: Int, h: Int): Pair<String, Map<String, Any?>>? {
        for ((name, page) in pages) {
            val hb = page.asMap()["handback"]
            if (Py.truthy(hb) && isPage(name, nodes, "", w, h)) return name to hb.asMap()
        }
        return null
    }

    companion object {
        fun load(data: L0Data, pkg: String): PageMap = PageMap(data.pages[pkg] ?: mapOf("app" to pkg, "pages" to emptyMap<String, Any?>()))
        fun clean(text: String?): String = Py.squash(text ?: "")
        fun inside(a: Node, b: Node): Boolean =
            b.bounds[0] <= a.bounds[0] && b.bounds[1] <= a.bounds[1] && a.bounds[2] <= b.bounds[2] && a.bounds[3] <= b.bounds[3]

        /** a 在 b 的里面（b 是 a 的祖先）。 */
        fun under(a: Node, b: Node): Boolean {
            var n = a.parent
            while (n != null) {
                if (n === b) return true
                n = n.parent
            }
            return false
        }
    }
}

object Skills {
    private class Stop(val page: String, val hb: Map<String, Any?>) : Exception(page)

    /** 技能要的参数名（说法模板里的 {名字} 或 {名字:类型}），照第一次出现的顺序。 */
    fun params(skill: Map<String, Any?>): List<String> {
        val out = mutableListOf<String>()
        for (t in skill["say"].strList()) {
            for (m in Regex("\\{([^}:]+)(?::[^}]*)?\\}").findAll(t)) if (m.groupValues[1] !in out) out.add(m.groupValues[1])
        }
        return out
    }

    /** 技能接进循环中途（问答 161）：前台是 pkg、屏幕上的控件是 nodes 时，能交给技能做的那几个。 */
    fun usable(data: L0Data, pkg: String, nodes: List<Node>, w: Int, h: Int): List<Pair<Map<String, Any?>, List<String>>> {
        val mine = data.skills.filter { it["app"] == pkg }
        if (mine.isEmpty()) return emptyList()
        val pm = PageMap.load(data, pkg)
        val here = if (nodes.isNotEmpty()) pm.at(nodes, "", w, h).toSet() else emptySet()
        val out = mutableListOf<Pair<Map<String, Any?>, List<String>>>()
        for (s in mine) {
            val (op, arg) = step(s["steps"].asList()[0])
            if (Py.truthy(s["fg"])) {
                val pages = if (arg is List<*>) arg.strList() else listOf(Py.str(arg))
                if (op != "page" || here.intersect(pages.toSet()).isEmpty()) continue
            }
            out.add(s to params(s))
        }
        return out
    }

    /** 技能参数里的数：照 Python 的 int()、float()，写成字符串的（参数填进去的「{n}」）也认。 */
    fun num(v: Any?): Double? = when (v) {
        null -> null
        is Number -> v.toDouble()
        is String -> Py.strip(v).toDoubleOrNull()
        is Boolean -> if (v) 1.0 else 0.0
        else -> null
    }

    fun step(raw: Any?): Pair<String, Any?> =
        if (raw is Map<*, *>) raw.entries.first().let { (it.key as String) to it.value } else Py.str(raw) to null

    /** 链接里的参数照 urllib.parse.quote(…, safe="") 转义。 */
    fun quote(s: String): String {
        val out = StringBuilder()
        for (b in s.toByteArray(Charsets.UTF_8)) {
            val c = b.toInt() and 0xff
            if (c in 'A'.code..'Z'.code || c in 'a'.code..'z'.code || c in '0'.code..'9'.code || c.toChar() in "_.-~") out.append(c.toChar())
            else out.append('%').append(String.format("%02X", c))
        }
        return out.toString()
    }

    private val FILL = Regex("\\{(\\w+)\\}")

    fun fill(v: Any?, slots: Map<String, String>): Any? = when (v) {
        is String -> FILL.replace(v) { m -> slots[m.groupValues[1]] ?: m.value }
        is Map<*, *> -> LinkedHashMap<String, Any?>().also { o -> for ((k, x) in v) o[k as String] = fill(x, slots) }
        is List<*> -> v.map { fill(it, slots) }
        else -> v
    }

    private fun all(arg: Any?) = arg is Map<*, *> && arg["windows"] == "all"

    /** 技能里读到的控件树：中间没动手的几步用同一份，省掉再读。 */
    private class TreeCache(val ui: Ui) {
        var xml: String? = null
        var xmlAll: String? = null

        fun now(allWindows: Boolean = false): String {
            if (allWindows) {
                if (xmlAll == null) {
                    val r = ui.p.req("dump_all")
                    if (!r.ok()) throw NotFound("V0 读不到所有窗口：${r["error"]}")
                    xmlAll = r["xml"] as String
                }
                return xmlAll!!
            }
            if (xml == null) xml = ui.xml()
            return xml!!
        }

        fun fresh(allWindows: Boolean = false): String {
            drop()
            return now(allWindows)
        }

        fun drop() {
            xml = null
            xmlAll = null
        }
    }

    /** 照技能一步步做，回 Outcome（done / handback / handover）。 */
    fun run(skill: Map<String, Any?>, slots0: Map<String, Any?>, env: Env, avoid: Collection<String> = emptyList(), pageTimeout: Double = 6.0): Outcome {
        val ui = Ui(env, avoid)
        val app = (skill["app"] as String?).orEmpty()
        val appName = (skill["app_name"] as String?) ?: app
        val id = Py.str(skill["id"])
        val pm = PageMap.load(env.data, app)
        val said = mutableListOf<String>()
        val seen = HashMap<String, String?>()
        var skipped = false
        val slots = LinkedHashMap(slots0)
        val tree = TreeCache(ui)
        var opened: Double? = null
        fun since() = opened?.let { Clock.mono() - it }
        for ((i0, raw) in skill["steps"].asList().withIndex()) {
            val i = i0 + 1
            val (op, arg0) = step(raw)
            val strSlots = slots.mapValues { (_, v) -> if (op == "open") quote(Py.str(v)) else Py.str(v) }
            val arg = fill(arg0, strSlots)
            val a = arg.asMap()
            val where = "技能「$id」第 $i 步（$op${if (arg != null && arg != "") "：" + (if (arg is String) arg else Phrases.pyRepr(arg)) else ""}）"
            try {
                when (op) {
                    "open" -> {
                        open(ui, arg, app)
                        opened = Clock.mono()
                    }
                    "page" -> if (arg is Map<*, *>) waitPage(ui, pm, app, a["name"], since(), num(a["timeout"]) ?: pageTimeout, tree)
                    else waitPage(ui, pm, app, arg, since(), pageTimeout, tree)
                    "wait" -> {
                        num(a["delay"])?.let { Clock.sleep(it) }
                        try {
                            waitSel(ui, app, a["sel"], opened, num(a["timeout"]) ?: pageTimeout, tree, all(arg), pm)
                        } catch (e: NotFound) {
                            if (!Py.truthy(a["optional"])) throw e
                        }
                    }
                    "click" -> {
                        if (Py.truthy(a["unless"]) && Sel.find(Sel.parse(tree.now()), a["unless"].asMap(), ui.w, ui.h).isNotEmpty()) {
                            skipped = true
                            ui.trace.add("没点「${(a["control"] as String?) ?: ""}」：已经是要的样子了")
                            continue
                        }
                        val opt = a["optional"]
                        try {
                            retry(ui, tree, if (!Py.truthy(opt)) 3.0 else if (opt == true) 0.6 else num(opt) ?: 0.6) {
                                click(ui, pm, a, tree)
                            }
                        } catch (e: NotFound) {
                            if (!Py.truthy(a["optional"])) throw e
                            continue
                        }
                    }
                    "seek" -> seek(ui, a, tree)
                    "toggle" -> toggle(ui, a, tree)
                    "type" -> ui.type(a["text"] as String, sel = a["sel"]?.asMap(), enter = Py.truthy(a["enter"]), pkg = app)
                    "scroll" -> if (arg is Map<*, *>) ui.scroll((a["dir"] as String?) ?: "down", sel = a["sel"]?.asMap())
                    else ui.scroll((arg as String?)?.ifEmpty { null } ?: "down")
                    "back" -> ui.back()
                    "read" -> {
                        var text = try {
                            retry(ui, tree, if (!Py.truthy(a["optional"])) 3.0 else 0.5) { read(ui, pm, a, tree) }
                        } catch (e: NotFound) {
                            if (!Py.truthy(a["optional"])) throw e
                            ""
                        }
                        (a["strip"] as String?)?.takeIf { it.isNotEmpty() }?.let { text = Py.strip(Py.sub(it, "", text)) }
                        for (ps in a["sub"].asList()) {
                            val pair = ps.asList()
                            text = Py.strip(Py.sub(Py.str(pair[0]), Py.str(pair[1]), text))
                        }
                        if ("control" in a) seen[a["control"] as String] = text
                        if (Py.truthy(a["as"])) slots[a["as"] as String] = text else said.add(text)
                    }
                    "remember" -> {
                        seen[key(a)] = try {
                            retry(ui, tree, if (!Py.truthy(a["optional"])) 3.0 else 0.5) { read(ui, pm, a, tree) }
                        } catch (e: NotFound) {
                            if (!Py.truthy(a["optional"])) throw e
                            null
                        }
                    }
                    "changed" -> if (!skipped) waitChanged(ui, pm, a, seen[key(a)], num(a["timeout"]) ?: 3.0, tree)
                    "swipe" -> swipe(ui, if (arg is Map<*, *>) (a["dir"] as String?) ?: "up" else (arg as String?)?.ifEmpty { null } ?: "up")
                    "media" -> if (arg is Map<*, *>) waitMedia(ui.p, a["want"] as String, num(a["timeout"]) ?: (pageTimeout / 2), app, ui.trace)
                    else waitMedia(ui.p, arg as String, pageTimeout / 2, app, ui.trace)
                    "verdict" -> {
                        val pat = (a["re"] as String?).orEmpty()
                        val asName = (a["as"] as String?) ?: "verdict"
                        slots[asName] = if (pat.isEmpty() || Regex("\\{\\w+\\}").containsMatchIn(pat)) ""
                        else (a[if (Py.search(pat, (a["text"] as String?).orEmpty())) "yes" else "no"] as String?) ?: ""
                    }
                    "done" -> {
                        val msg = tidy(((arg as String?) ?: "做完了。").replace("{said}", said.joinToString("；")))
                        return Outcome("done", message = msg, checked = "技能「$id」走完 $i 步", commands = ui.trace)
                    }
                    "handback" -> return Outcome("handback", message = (a["message"] as String?).orEmpty(),
                        reason = (a["reason"] as String?) ?: "irreversible", checked = "技能「$id」到了该交还的地方", commands = ui.trace)
                    "on_page" -> {
                        val nodes = Sel.parse(tree.now())
                        val act = if (a.keys.any { Py.truthy(pm.page(it)["activity"]) }) ui.current().activity else ""
                        val hit = a.entries.firstOrNull { pm.isPage(it.key, nodes, act, ui.w, ui.h) }?.value?.asMap()
                        if (hit != null) endAt(hit, id, i, ui, appName, "到了要交还的页", "到了要交给模型的页")?.let { return it }
                    }
                    "when" -> {
                        val nodes = Sel.parse(tree.now())
                        val hit = arg.asList().map { it.asMap() }.firstOrNull { Sel.find(nodes, it["sel"].asMap(), ui.w, ui.h).isNotEmpty() }
                        if (hit != null) endAt(hit, id, i, ui, appName, "到了要交还的地方", null)?.let { return it }
                    }
                    "handover" -> return Outcome("handover", note = "技能「$id」做到第 $i 步：${Py.str(arg)}；前面做了：${ui.trace.joinToString("、")}",
                        checked = "技能「$id」做到第 $i 步，交给模型", commands = ui.trace, action = Outcome.openApp(appName))
                    else -> throw NotFound("技能里写了不认得的一步：$op")
                }
                if (op in setOf("open", "click", "type", "scroll", "back", "swipe", "seek", "toggle")) {
                    tree.drop()
                    skipped = false
                }
            } catch (b: Blocked) {
                return Outcome("handback", message = b.message, reason = b.reason, checked = "$where：安全闸门拦下", commands = ui.trace)
            } catch (e: Exception) {
                if (e !is Stop && e !is NotFound) throw e
                val stop = if (e is Stop) e.page to e.hb else stopped(pm, tree, ui)
                if (stop != null) {
                    return Outcome("handback", message = (stop.second["message"] as String?).orEmpty(),
                        reason = (stop.second["reason"] as String?) ?: "verification", checked = "$where：碰上了「${stop.first}」", commands = ui.trace)
                }
                return Outcome("handover", note = "${where}走不下去：${e.message}；前面做了：${ui.trace.joinToString("、").ifEmpty { "什么都没做" }}。看一下现在的页面接着做",
                    checked = e.message ?: "", commands = ui.trace, action = if (opened != null) Outcome.openApp(appName) else null)
            }
        }
        return Outcome("done", message = said.joinToString("；").ifEmpty { "做完了。" }, checked = "技能「$id」走完", commands = ui.trace)
    }

    /** on_page、when 对上了：done 说一句，handback 交还，handover 交给模型；都没写回 null 接着往下。 */
    private fun endAt(hit: Map<String, Any?>, id: String, i: Int, ui: Ui, appName: String, hbWhy: String, hoWhy: String?): Outcome? {
        if ("done" in hit) {
            val d = hit["done"] as String
            return Outcome("done", message = tidy(d), checked = "技能「$id」第 $i 步：${d.take(30)}", commands = ui.trace)
        }
        if ("handback" in hit) {
            val hb = hit["handback"].asMap()
            return Outcome("handback", message = (hb["message"] as String?).orEmpty(), reason = (hb["reason"] as String?) ?: "irreversible",
                checked = "技能「$id」第 $i 步：$hbWhy", commands = ui.trace)
        }
        if (hoWhy != null && "handover" in hit) {
            return Outcome("handover", note = "技能「$id」做到第 $i 步：${Py.str(hit["handover"])}；前面做了：${ui.trace.joinToString("、")}",
                checked = "技能「$id」第 $i 步：$hoWhy", commands = ui.trace, action = Outcome.openApp(appName))
        }
        return null
    }

    private fun open(ui: Ui, arg: Any?, app: String) {
        val a = arg.asMap()
        if (arg is Map<*, *> && a["link"] != null && Py.truthy(a["restart"]) && app.isNotEmpty()) {
            closeApp(ui, app)   // 先关掉再用链接开（问答 163：番茄畅听停在播放页时，搜索的链接不换页）
        }
        if (arg is Map<*, *> && a["link"] != null) {
            val link = a["link"] as String
            val r = Dev.intent(ui.p, "android.intent.action.VIEW", data = link, flags = if (Py.truthy(a["clear_top"])) listOf("clear_top") else emptyList())
            if (!r.ok()) throw NotFound("打不开链接 $link：${r["error"]}")
            ui.trace.add("打开了链接 $link")
            return
        }
        if (arg is Map<*, *> && a["action"] != null) {
            val extras = a["extras"].asMap().map { (k, v) -> listOf("s", k, Py.str(v)) }
            val r = Dev.intent(ui.p, a["action"] as String, extras = extras, flags = listOf("clear_task"))
            if (!r.ok()) throw NotFound("打不开 ${a["action"]}：${r["error"]}")
            ui.trace.add("打开了 ${a["action"]}")
            return
        }
        val pkg = if (arg is Map<*, *>) a["app"] as String else arg as String
        val entries = Dev.launchers(ui.p)[pkg]
        if (entries.isNullOrEmpty()) throw NotFound("手机上没装 $pkg")
        if (arg is Map<*, *> && Py.truthy(a["restart"])) closeApp(ui, pkg)
        if (arg is Map<*, *> && Py.truthy(a["fresh"])) {
            val r = ui.p.req("open", "component" to entries[0], "flags" to listOf("clear_task"))
            if (!r.ok()) throw NotFound("打不开 ${entries[0]}：${r["error"]}")
            ui.trace.add("重开了 ${entries[0]}")
            val end = Clock.mono() + 8
            while (true) {
                val c = ui.current()
                if (pkg == c.pkg || pkg == c.activePackage) return
                if (ui.allowAppStart(c)) {
                    ui.p.req("open", "component" to entries[0], "flags" to listOf("clear_task"))
                } else if (Clock.mono() >= end) {
                    throw NotFound("重开 $pkg，等了 8 秒没到前台")
                }
                Clock.sleep(0.3)
            }
        }
        if (!ui.open(entries[0], timeout = 8.0)) throw NotFound("打开 $pkg，等了 8 秒没到前台")
    }

    /** 关掉一个 App（原来是 am force-stop；手机上在最近任务里把卡片划掉，见 docs/architecture/adb-migration.md）。 */
    fun closeApp(ui: Ui, pkg: String) {
        val r = ui.p.req("close_app", "package" to pkg)
        ui.trace.add(if (r.ok()) "关掉了 $pkg" else "想关掉 $pkg，没关成（${r["error"]}）")
        Clock.sleep(0.3)
    }

    private fun stopped(pm: PageMap, tree: TreeCache, ui: Ui): Pair<String, Map<String, Any?>>? = try {
        pm.stop(Sel.parse(tree.now()), ui.w, ui.h)
    } catch (e: NotFound) {
        null
    } catch (e: Blocked) {
        null
    }

    /** 等到了这一页（写成几页的列表时到了哪一页都行）。等的时候碰上该交还的页就不等了。 */
    private fun waitPage(ui: Ui, pm: PageMap, app: String, name: Any?, sinceOpen: Double?, timeout: Double, tree: TreeCache) {
        val names = if (name is List<*>) name.strList() else listOf(Py.str(name))
        val end = Clock.mono() + timeout
        while (true) {
            val x = tree.fresh()
            val nodes = Sel.parse(x)
            val act = if (names.any { Py.truthy(pm.page(it)["activity"]) }) ui.current().activity else ""
            if (names.any { pm.isPage(it, nodes, act, ui.w, ui.h) }) return
            pm.stop(nodes, ui.w, ui.h)?.let { throw Stop(it.first, it.second) }
            if (ui.popups(app, sinceOpen, x) != null) continue
            if (Clock.mono() >= end) {
                val seen = pm.which(nodes, act, ui.w, ui.h)
                throw NotFound("等了 ${Py.round(timeout)} 秒没到「${names.joinToString("、")}」" + if (seen != null) "（现在像是「$seen」）" else "（认不出现在是哪一页）")
            }
            Clock.sleep(0.2)
        }
    }

    /** 等到页面上有对得上条件的控件；sel 写成列表是哪个先出现都行。碰上该交还的页就不等了。 */
    private fun waitSel(ui: Ui, app: String, sel: Any?, opened: Double?, timeout: Double, tree: TreeCache, allWindows: Boolean, pm: PageMap) {
        val sels = (if (sel is List<*>) sel else listOf(sel)).map { it.asMap() }
        val end = Clock.mono() + timeout
        while (true) {
            val x = tree.fresh(allWindows)
            val nodes = Sel.parse(x)
            if (sels.any { Sel.find(nodes, it, ui.w, ui.h).isNotEmpty() }) return
            pm.stop(nodes, ui.w, ui.h)?.let { throw Stop(it.first, it.second) }
            if (ui.popups(app, opened?.let { Clock.mono() - it }, if (allWindows) tree.now() else x) != null) continue
            if (Clock.mono() >= end) throw NotFound("等了 ${Py.round(timeout)} 秒没等到（${sels.joinToString(" 或 ") { Sel.describe(it) }}）")
            Clock.sleep(0.2)
        }
    }

    /** 点、念找不到控件时隔一会儿重读再找，最多 timeout 秒。 */
    private fun <T> retry(ui: Ui, tree: TreeCache, timeout: Double = 3.0, step: () -> T): T {
        val end = Clock.mono() + timeout
        while (true) {
            try {
                return step()
            } catch (e: NotFound) {
                if (Clock.mono() >= end) throw e
                tree.drop()
                Clock.sleep(0.3)
            }
        }
    }

    /** 等控件的字变了；写了 reload 的，中间没了一下、又出来的也算变了。 */
    private fun waitChanged(ui: Ui, pm: PageMap, arg: Map<String, Any?>, before: String?, timeout: Double, tree: TreeCache) {
        val end = Clock.mono() + timeout
        var gone = false
        while (true) {
            val now: String? = try {
                tree.drop()
                read(ui, pm, arg, tree)
            } catch (e: NotFound) {
                gone = Py.truthy(arg["reload"]) && before != null
                null
            }
            if (now != null && (now != before || gone)) return
            if (Clock.mono() >= end) throw NotFound("等了 ${Py.round(timeout)} 秒「${key(arg)}」没变（还是「${(before ?: "").take(20)}」）")
            Clock.sleep(0.2)
        }
    }

    private fun key(arg: Map<String, Any?>): String = ((arg["control"] ?: arg["list"]) as String?).orEmpty()

    /** 在屏幕中间用手指划一下：direction 是手指往哪边走（刷下一个视频是往上划）。 */
    private fun swipe(ui: Ui, direction: String) {
        val (x1, y1, x2, y2) = mapOf("up" to listOf(0.5, 0.72, 0.5, 0.28), "down" to listOf(0.5, 0.28, 0.5, 0.72),
            "left" to listOf(0.8, 0.5, 0.2, 0.5), "right" to listOf(0.2, 0.5, 0.8, 0.5)).getValue(direction)
        Dev.swipe(ui.p, x1 * ui.w, y1 * ui.h, x2 * ui.w, y2 * ui.h, 250)
        ui.trace.add("往${Ui.DIRS[direction]}划了一下")
    }

    /** 核对在不在放：want 是 playing 或 paused。 */
    /**
     * 核对在放还是停了。这个 App 有带片名的媒体会话就看它自己的状态（要通知使用权）：问答 178 查出，腾讯视频冷启动正片前放广告时，
     * 它的会话报「暂停」、手机却有声音在出来，只看有没有声音的话广告一响就算在放了，接着读片名读不到。没有会话的看有没有声音（原来的做法）。
     */
    private fun waitMedia(p: Phone, want: String, timeout: Double, app: String = "", trace: MutableList<String>? = null) {
        val end = Clock.mono() + timeout
        while (true) {
            // 有片名的会话才算数（问答 178：抖音放视频时它的会话报「停了」、没有片名，声音却在出来）
            val mine = if (app.isNotEmpty()) General.mediaSessions(p)?.filter { it.pkg == app && it.title.isNotEmpty() } else null
            val playing = if (!mine.isNullOrEmpty()) mine.any { it.state == 3 } else General.playing(p)
            if (playing == (want == "playing")) return
            if (Clock.mono() >= end) {
                // 等到时限还是暂停，可这个 App 的会话有片名、手机又有声音：多半是正片前的广告还没放完，照样往下（改之前就是这样算在放的）
                if (want == "playing" && adBeforeContent(p, mine)) {
                    trace?.add("正片前在放广告（${mine!!.first { it.title.isNotEmpty() }.title}）")
                    return
                }
                throw NotFound("等了 ${Py.round(timeout)} 秒，没核对到${if (want == "playing") "在放" else "停了"}")
            }
            Clock.sleep(0.3)
        }
    }

    /** 这个 App 的会话有片名、没在放，手机却有声音：正片前的广告。 */
    private fun adBeforeContent(p: Phone, mine: List<General.Session>?): Boolean =
        !mine.isNullOrEmpty() && mine.none { it.state == 3 } && mine.any { it.title.isNotEmpty() } && General.playing(p)

    /** 在 in 这个控件里划着找 sel（横着滚的日期条、标签栏）。 */
    private fun seek(ui: Ui, arg: Map<String, Any?>, tree: TreeCache) {
        val dirs = arg["dir"].let { if (it is List<*>) it.strList() else listOf((it as String?) ?: "up") }
        val n = num(arg["max"])?.toInt() ?: 3
        val inSel = arg["in"].asMap()
        val sel = arg["sel"].asMap()
        for (d in dirs) {
            repeat(n) {
                val end = Clock.mono() + 3
                var nodes: List<Node>
                var box: List<Node>
                while (true) {
                    nodes = Sel.parse(tree.fresh())
                    box = Sel.find(nodes, inSel, ui.w, ui.h)
                    if (box.isNotEmpty() || Clock.mono() >= end) break
                    Clock.sleep(0.3)
                }
                if (Sel.find(nodes, sel, ui.w, ui.h).isNotEmpty()) return
                if (box.isEmpty()) throw NotFound("没找到要在里面划的控件（${Sel.describe(inSel)}）")
                val (l, t, r, b) = box[0].bounds.toList()
                val cx = (l + r) / 2.0
                val cy = (t + b) / 2.0
                val dx = (r - l) * 0.3
                val dy = (b - t) * 0.3
                val (x1, y1, x2, y2) = mapOf("left" to listOf(cx + dx, cy, cx - dx, cy), "right" to listOf(cx - dx, cy, cx + dx, cy),
                    "up" to listOf(cx, cy + dy, cx, cy - dy), "down" to listOf(cx, cy - dy, cx, cy + dy)).getValue(d)
                Dev.swipe(ui.p, x1, y1, x2, y2, 300)
                ui.trace.add("在${box[0].label()}里往${Ui.DIRS[d]}划了一下")
                Clock.sleep(0.6)
            }
        }
        if (Sel.find(Sel.parse(tree.fresh()), sel, ui.w, ui.h).isNotEmpty()) return
        throw NotFound("划了几下没找到（${Sel.describe(sel)}）")
    }

    /** 拨开关：sel 认开关，on 是要拨到开还是关；已经是了就不动，拨完核对。 */
    private fun toggle(ui: Ui, arg: Map<String, Any?>, tree: TreeCache) {
        val want = Py.truthy(arg["on"])
        val sel = arg["sel"].asMap()
        var hits = Sel.find(Sel.parse(tree.now()), sel, ui.w, ui.h)
        if (hits.size != 1) throw NotFound("开关找到 ${hits.size} 个（${Sel.describe(sel)}）")
        val name = (arg["name"] as String?) ?: hits[0].label()
        if (hits[0].flag("checked") == want) {
            ui.trace.add("「$name」本来就是${if (want) "开" else "关"}着的")
            return
        }
        ui.click(node = hits[0], xml = tree.now(), what = "开关「$name」")
        val end = Clock.mono() + 3
        while (true) {
            Clock.sleep(0.3)
            hits = Sel.find(Sel.parse(tree.fresh()), sel, ui.w, ui.h)
            if (hits.isNotEmpty() && hits[0].flag("checked") == want) return
            if (Clock.mono() >= end) throw NotFound("拨了开关「$name」，等了 3 秒没变成${if (want) "开" else "关"}（可能弹了确认框）")
        }
    }

    private fun click(ui: Ui, pm: PageMap, arg: Map<String, Any?>, tree: TreeCache) {
        val x = tree.now(all(arg))
        val nodes = Sel.parse(x)
        val node: Node
        val what: String
        if ("sel" in arg) {
            val sels = (if (arg["sel"] is List<*>) arg["sel"].asList() else listOf(arg["sel"])).map { it.asMap() }
            var hit: List<Node>? = null
            var used: Map<String, Any?>? = null
            for (sel in sels) {
                val hits = Sel.find(nodes, sel, ui.w, ui.h)
                if (hits.size == 1 || (hits.isNotEmpty() && "index" in sel)) {
                    hit = hits
                    used = sel
                    break
                }
            }
            if (hit == null) throw NotFound("按条件没找到唯一的一个（${sels.joinToString(" 或 ") { Sel.describe(it) }}）")
            node = hit[0]
            what = Sel.describe(used!!)
            if (all(arg)) {
                val t = Sel.clickTarget(node)
                ui.tap(t.cx, t.cy, xml = x, what = "「${node.label()}」")
                return
            }
        } else if ("list" in arg) {
            val page = (arg["on"] as String?) ?: pageWith(ui, pm, nodes, "lists", arg["list"] as String)
            var items = pm.items(page, arg["list"] as String, nodes, ui.w, ui.h)
            if (Py.truthy(arg["where"])) items = items.filter { Sel.find(Sel.subtree(it.first), arg["where"].asMap(), ui.w, ui.h).isNotEmpty() }
            val n = num(arg["index"])?.toInt() ?: 1
            if (n !in 1..items.size) {
                throw NotFound("列表「${arg["list"]}」" + (if (Py.truthy(arg["where"])) "里对得上的" else "") + "只有 ${items.size} 条，没有第 $n 条")
            }
            node = items[n - 1].first
            what = "「${arg["list"]}」第 $n 条「${items[n - 1].second}」"
        } else {
            val page = (arg["on"] as String?) ?: pageWith(ui, pm, nodes, "controls", arg["control"] as String)
            val (n, k) = pm.control(page, arg["control"] as String, nodes, ui.w, ui.h)
            node = n
            what = "「${arg["control"]}」" + if (k != 0) "（第 ${k + 1} 种认法）" else ""
        }
        ui.click(node = if (Py.truthy(arg["self"])) node else Sel.clickTarget(node), xml = x, what = what, how = (arg["how"] as String?) ?: "auto")
    }

    /** 现在这一页（几页都对得上时，挑地图里有这个控件或列表的那一页）。 */
    private fun pageWith(ui: Ui, pm: PageMap, nodes: List<Node>, kind: String, name: String): String? {
        val act = if (pm.pages.values.any { Py.truthy(it.asMap()["activity"]) }) ui.current().activity else ""
        val seen = pm.at(nodes, act, ui.w, ui.h)
        return seen.firstOrNull { name in pm.page(it)[kind].asMap() } ?: seen.firstOrNull()
    }

    private fun read(ui: Ui, pm: PageMap, arg: Map<String, Any?>, tree: TreeCache): String {
        if (Py.truthy(arg["media"])) {   // 正在放的是什么（媒体会话的标题），只认这个 App 的
            val want = arg["app"] as String?
            val all = General.mediaSessions(ui.p).orEmpty().filter { want == null || it.pkg == want }
            val mine = all.filter { it.state == 3 && it.title.isNotEmpty() }
            if (mine.isNotEmpty()) return mine[0].title
            // 正片前的广告（会话报暂停、手机有声音）：念会话上的片名（问答 178）
            if (want != null && adBeforeContent(ui.p, all)) return all.first { it.title.isNotEmpty() }.title
            throw NotFound("媒体会话里没有${want ?: ""}在放、有标题的")
        }
        val x = tree.now(all(arg))
        val nodes = Sel.parse(x)
        if ("list" in arg) {
            val page = (arg["on"] as String?) ?: pageWith(ui, pm, nodes, "lists", arg["list"] as String)
            val items = pm.items(page, arg["list"] as String, nodes, ui.w, ui.h).take(num(arg["count"])?.toInt() ?: 3)
            if (items.isEmpty()) throw NotFound("列表「${arg["list"]}」是空的")
            val last = items.last().first.bounds[1]
            val parts = items.mapIndexed { k, (it, t) -> Triple(it.bounds[1], 1, "第 ${k + 1} 条：$t") } +
                pm.notes(page, arg["list"] as String, nodes, ui.w, ui.h).filter { it.first.bounds[1] < last }.map { Triple(it.first.bounds[1], 0, it.second) }
            return parts.sortedWith(compareBy({ it.first }, { it.second }, { it.third })).joinToString("；") { it.third }
        }
        if ("control" in arg) {
            val page = (arg["on"] as String?) ?: pageWith(ui, pm, nodes, "controls", arg["control"] as String)
            if (Py.truthy(arg["all"])) {
                val ways = pm.page(page)["controls"].asMap()[arg["control"]].asList()
                val hits = ways.asSequence().map { Sel.find(nodes, it.asMap(), ui.w, ui.h) }.firstOrNull { it.isNotEmpty() }
                    ?: throw NotFound("「$page」上没找到「${arg["control"]}」")
                return join(hits.take(num(arg["count"])?.toInt() ?: hits.size))
            }
            val (node, _) = pm.control(page, arg["control"] as String, nodes, ui.w, ui.h)
            return PageMap.clean(node.text.ifEmpty { node.desc })
        }
        val sel = arg["sel"].asMap()
        val hits = Sel.find(nodes, sel, ui.w, ui.h)
        if (hits.isEmpty()) throw NotFound("没找到要念的（${Sel.describe(sel)}）")
        return if (Py.truthy(arg["all"])) join(hits.take(num(arg["count"])?.toInt() ?: hits.size))
        else PageMap.clean(hits[0].text.ifEmpty { hits[0].desc })
    }

    /** 几行字接成一句念：每行去掉句末的标点，用句号隔开。 */
    private fun join(nodes: List<Node>): String =
        nodes.map { Py.rstrip(PageMap.clean(it.text.ifEmpty { it.desc }), "。.，,；;：:！!") }.filter { it.isNotEmpty() }.joinToString("。")

    /** 回答里可有可无的参数空着时，去掉空的引号和多出来的逗号。 */
    fun tidy(msg0: String): String {
        var msg = msg0.replace("「」", "")
        msg = Py.sub("[，,]\\s*(?=[，,。])", "", msg)
        msg = Py.sub("(?<=[：:])[。，,]+|(?<=。)。+", "", msg)
        return Py.sub("^[，,、\\s]+", "", msg)
    }
}
