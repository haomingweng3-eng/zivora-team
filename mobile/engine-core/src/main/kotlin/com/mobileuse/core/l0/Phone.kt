package com.mobileuse.core.l0

/**
 * L0 动手机走的那一层：发 V0 的命令（写法和电脑经端口转发发过去的一样，见 android/README.md），回 V0 的回话。
 * 手机上的成品直接调服务里的命令（不走网络，app 里的 LocalPhone）；电脑上可以经端口转发连手机上的 V0 跑同一份 L0
 * （SocketPhone，开发时不用每改一次就重装）。原来 Python 那边走 adb 的几样，照 docs/architecture/adb-migration.md 换成了 V0 的命令。
 */
interface Phone {
    val width: Int
    val height: Int

    /** 发一条 V0 的命令（cmd 和参数），回回话（Python 那样的值：字符串、数、真假、列表、字典）。 */
    fun req(cmd: String, args: Map<String, Any?> = emptyMap()): Map<String, Any?>

    /** 桌面上能打开的 App：[(名字, 包名, 入口组件「包名/入口」)]（V0 的 apps，读一次存着）。 */
    fun apps(): List<Triple<String, String, String>>
}

fun Phone.req(cmd: String, vararg kv: Pair<String, Any?>): Map<String, Any?> = req(cmd, linkedMapOf(*kv))

fun Map<String, Any?>.ok(): Boolean = this["ok"] == true

/** 照 Python 的 time.sleep、time.monotonic（秒）。 */
object Clock {
    fun sleep(sec: Double) {
        if (sec > 0) Thread.sleep((sec * 1000).toLong())
    }

    fun mono(): Double = System.nanoTime() / 1e9
}

/** agent/device.py 里 L0 要用的几样，走 V0。 */
object Dev {
    const val QUIET_MS = 300

    /** 现在拿着焦点的窗口属于哪个 App（活动窗口的包名，没有包名回标题）；读不出来回空。 */
    fun focusedPackage(p: Phone): String {
        val r = p.req("windows")
        for (w in r["windows"].asList().asReversed()) {
            val m = w.asMap()
            if (m["active"] == true) return (m["package"] as String?).orEmpty().ifEmpty { (m["title"] as String?).orEmpty() }
        }
        return ""
    }

    /** 包名 → 桌面入口（组件名）。 */
    fun launchers(p: Phone): Map<String, List<String>> {
        val out = LinkedHashMap<String, MutableList<String>>()
        for ((_, pkg, comp) in p.apps()) out.getOrPut(pkg) { mutableListOf() }.add(comp)
        return out
    }

    /** {名字: 包名}（说法表认「打开某个 App」用）。 */
    fun labels(p: Phone): Map<String, String> = LinkedHashMap<String, String>().also { m -> for ((l, pkg, _) in p.apps()) m[l] = pkg }

    /** 控件树：先等最近一个界面事件过去 300 毫秒（最多 2 秒，等不到也照样读）。读不出来抛 NotFound。 */
    fun dumpUi(p: Phone): String {
        val r = p.req("dump", "idle" to mapOf("how" to "events", "quiet_ms" to QUIET_MS, "timeout_ms" to 2000, "from_now" to false))
        if (!r.ok()) throw NotFound("V0 读控件树失败：${r["error"] ?: "读不到活动窗口"}")
        return r["xml"] as String
    }

    fun tap(p: Phone, x: Double, y: Double, ms: Int? = null) {
        val r = p.req("tap", "x" to Py.round(x), "y" to Py.round(y), "duration" to (ms ?: 50))
        if (!r.ok()) throw NotFound("V0 tap 没做成：${r["error"]}")
    }

    fun swipe(p: Phone, x1: Double, y1: Double, x2: Double, y2: Double, ms: Int) {
        val r = p.req("swipe", "x1" to Py.round(x1), "y1" to Py.round(y1), "x2" to Py.round(x2), "y2" to Py.round(y2), "duration" to ms)
        if (!r.ok()) throw NotFound("V0 swipe 没做成：${r["error"]}")
    }

    /**
     * 打开一个意图（V0 的 intent，代替 adb 的 am start -a …）：action、data、extras（[类型, 键, 值]，类型 i / l / b / s，
     * 和 am start 的 --ei / --el / --ez / --es 一样）、flags（clear_task / clear_top / single_top）。
     */
    fun intent(p: Phone, action: String, data: String? = null, extras: List<List<Any?>> = emptyList(), flags: List<String> = emptyList(),
               pkg: String? = null): Map<String, Any?> {
        val args = linkedMapOf<String, Any?>("action" to action)
        if (data != null) args["data"] = data
        if (pkg != null) args["pkg"] = pkg
        if (extras.isNotEmpty()) args["extras"] = extras
        if (flags.isNotEmpty()) args["flags"] = flags
        return p.req("intent", args)
    }
}

/** 闸门拦下了这一下：reason 和循环里的交还原因一样，message 是对用户说的话。 */
class Blocked(val reason: String, override val message: String) : Exception(message)

/** 按条件没找到（或者找到不止一个）：这一步走不下去，交给模型。 */
class NotFound(message: String) : Exception(message)
