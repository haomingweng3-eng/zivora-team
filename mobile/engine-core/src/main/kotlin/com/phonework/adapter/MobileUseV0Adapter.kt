package com.phonework.adapter

import com.phonework.l2.DshL2Runner
import com.phonework.l2.L2PlannerClient
import com.phonework.l2.PhoneDriver
import com.phonework.l2.PhoneSkillStore
import com.phonework.l2.SafetyGate
import com.phonework.l2.ScreenElement
import com.phonework.l2.ScreenObservation
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger

/**
 * Minimal command interface matching `morning-cml/mobile-use`'s `com.mobileuse.core.l0.Phone`
 * (`LocalPhone` / `LockedPhone` in `L0Host.kt:58`).
 */
interface MobileUseV0CommandBus {
    fun req(cmd: String, args: Map<String, Any?> = emptyMap()): Map<String, Any?>
    fun apps(): List<Triple<String, String, String>> = emptyList()
    fun screenWidth(): Int = 1080
    fun screenHeight(): Int = 2400
}

/**
 * Zero-rewrite adapter that bridges `morning-cml/mobile-use` V0Service (`LocalPhone`)
 * to our dsh-Go inspired [PhoneDriver] and exposes a drop-in `runModel` callback
 * for `Session.kt:25` / `L0Host.kt:91`.
 */
class MobileUseV0PhoneDriver(
    private val v0: MobileUseV0CommandBus,
) : PhoneDriver {
    private val seqMain = AtomicInteger(0)
    private val seqBg = AtomicInteger(0)

    override fun listApps(query: String): List<String> {
        val q = query.trim()
        val all = v0.apps()
        val filtered = if (q.isEmpty()) all else all.filter { (name, pkg, _) ->
            name.contains(q, ignoreCase = true) || pkg.contains(q, ignoreCase = true)
        }
        return filtered.map { (name, pkg, _) -> "$name($pkg)" }
    }

    override fun readScreen(surface: String): ScreenObservation {
        val current = v0.req("current")
        val pkg = (current["package"] as? String)?.ifEmpty { (current["active_package"] as? String).orEmpty() }.orEmpty()
        val activity = (current["activity"] as? String).orEmpty()
        val activeWin = current["active_window"] as? Map<*, *>
        val winTitle = (activeWin?.get("title") as? String).orEmpty()

        // Fetch up to 400 raw nodes and filter out empty invisible layout containers
        // so the LLM actually sees all real interactive buttons, inputs, and readable texts.
        val found = v0.req("find", mapOf("sel" to emptyMap<String, Any?>(), "limit" to 400))
        @Suppress("UNCHECKED_CAST")
        val rawNodes = (found["nodes"] as? List<Map<String, Any?>>).orEmpty()

        val elements = mutableListOf<ScreenElement>()
        for (node in rawNodes) {
            val text = (node["text"] as? String).orEmpty().trim()
            val desc = (node["desc"] as? String).orEmpty().trim()
            val label = text.ifEmpty { desc }
            val clickable = node["clickable"] == true
            val editable = node["editable"] == true
            val scrollable = node["scrollable"] == true
            val cls = (node["cls"] as? String) ?: (node["class"] as? String).orEmpty()
            val viewId = (node["id"] as? String).orEmpty()

            // Skip empty non-interactive layout wrappers (FrameLayout/LinearLayout with no text/desc)
            if (label.isEmpty() && !editable && !scrollable && !(clickable && viewId.isNotEmpty())) {
                continue
            }

            val role = inferRole(cls, editable, clickable, scrollable)
            val boundsStr = formatBounds(node["bounds"])
            elements.add(
                ScreenElement(
                    id = elements.size + 1,
                    label = label.ifEmpty { shortViewId(viewId) },
                    desc = desc,
                    viewId = shortViewId(viewId),
                    role = role,
                    clickable = clickable,
                    editable = editable,
                    isPassword = node["password"] == true,
                    bounds = boundsStr,
                )
            )
            if (elements.size >= 85) break
        }

        val screenId = if (surface == "background") "b${seqBg.incrementAndGet()}" else "s${seqMain.incrementAndGet()}"
        return ScreenObservation(
            screenId = screenId,
            surface = surface,
            packageName = pkg,
            activityName = activity,
            windowTitle = winTitle,
            complete = true,
            elements = elements,
        )
    }

    override fun openApp(app: String, surface: String): Boolean {
        val resolved = resolveAppComponent(app)
        val res = v0.req("open", mapOf("component" to resolved, "settle" to true))
        return res["ok"] == true
    }

    override fun openUrl(url: String, surface: String): Boolean {
        val res = v0.req("intent", mapOf("action" to "android.intent.action.VIEW", "data" to url))
        return res["ok"] == true
    }

    override fun tap(element: ScreenElement, longPress: Boolean, surface: String): Boolean {
        val boundsInts = parseBounds(element.bounds)
        val sel = buildMap<String, Any?> {
            if (boundsInts != null) {
                put("bounds", boundsInts)
            } else {
                if (element.viewId.isNotEmpty()) put("id", element.viewId)
                if (element.label.isNotEmpty()) put("text", element.label)
            }
        }
        val res = v0.req("click", mapOf("sel" to sel, "unique" to false, "how" to "auto", "long" to longPress, "settle" to true))
        if (res["ok"] == true) return true

        // Reliable coordinate fallback using observed element bounds center
        if (boundsInts != null) {
            val cx = (boundsInts[0] + boundsInts[2]) / 2
            val cy = (boundsInts[1] + boundsInts[3]) / 2
            val tapRes = v0.req(
                "tap",
                mapOf(
                    "x" to cx,
                    "y" to cy,
                    "duration" to (if (longPress) 650L else 50L),
                    "settle" to true,
                )
            )
            return tapRes["ok"] == true
        }
        return false
    }

    override fun typeText(text: String, target: ScreenElement?, submit: Boolean, surface: String): Boolean {
        if (target != null) {
            // Tap target first so custom search bars (Meituan/Taobao/WeChat) open their real EditText
            tap(target, longPress = false, surface = surface)
        }
        val args = linkedMapOf<String, Any?>("text" to text, "enter" to submit, "wait_ms" to 1000, "settle" to true)
        val res = v0.req("type", args)
        if (res["ok"] == true) return true

        // Fallback: pass selector explicitly if focus wasn't acquired yet
        if (target != null) {
            val boundsInts = parseBounds(target.bounds)
            val sel = buildMap<String, Any?> {
                if (boundsInts != null) put("bounds", boundsInts)
                else if (target.viewId.isNotEmpty()) put("id", target.viewId)
                else if (target.label.isNotEmpty()) put("text", target.label)
            }
            if (sel.isNotEmpty()) {
                val retry = v0.req("type", mapOf("text" to text, "sel" to sel, "enter" to submit, "wait_ms" to 800, "settle" to true))
                return retry["ok"] == true
            }
        }
        return false
    }

    override fun scroll(dir: String, target: ScreenElement?, surface: String): Boolean {
        val args = linkedMapOf<String, Any?>("dir" to dir, "times" to 1, "settle" to true)
        target?.let {
            parseBounds(it.bounds)?.let { b -> args["sel"] = mapOf("bounds" to b) }
        }
        val res = v0.req("scroll", args)
        if (res["ok"] == true) return true

        // Fallback: real finger swipe gesture (for WebViews / Flutter / custom scrollable feeds)
        val w = v0.screenWidth().coerceAtLeast(360)
        val h = v0.screenHeight().coerceAtLeast(640)
        val (x1, y1, x2, y2) = when (dir) {
            "up" -> listOf(w / 2, (h * 0.30).toInt(), w / 2, (h * 0.78).toInt())
            "left" -> listOf((w * 0.20).toInt(), h / 2, (w * 0.85).toInt(), h / 2)
            "right" -> listOf((w * 0.85).toInt(), h / 2, (w * 0.20).toInt(), h / 2)
            else -> listOf(w / 2, (h * 0.78).toInt(), w / 2, (h * 0.28).toInt())
        }
        val swipeRes = v0.req("swipe", mapOf("x1" to x1, "y1" to y1, "x2" to x2, "y2" to y2, "duration" to 320L, "settle" to true))
        return swipeRes["ok"] == true
    }

    override fun pressKey(key: String, surface: String): Boolean {
        val res = v0.req("global", mapOf("name" to key, "settle" to true))
        return res["ok"] == true
    }

    override fun waitNextObservation(surface: String, maxWaitMs: Long): ScreenObservation {
        v0.req("settle", mapOf("how" to "events", "quiet_ms" to 220, "timeout_ms" to maxWaitMs))
        return readScreen(surface)
    }

    private fun resolveAppComponent(app: String): String {
        val raw = app.trim()
        if (raw.contains("/")) return raw
        val installed = v0.apps()
        if (installed.isEmpty()) return raw

        // 1. Exact package match
        installed.firstOrNull { (_, pkg, _) -> pkg.equals(raw, ignoreCase = true) }?.let { return it.third }
        // 2. Exact launcher label match
        installed.firstOrNull { (name, _, _) -> name.equals(raw, ignoreCase = true) }?.let { return it.third }
        // 3. Substring label match (e.g. "高德" -> "高德地图", "微信" -> "微信")
        installed.firstOrNull { (name, _, _) -> name.contains(raw, ignoreCase = true) || raw.contains(name, ignoreCase = true) }
            ?.let { return it.third }
        // 4. Package substring match
        installed.firstOrNull { (_, pkg, _) -> pkg.contains(raw, ignoreCase = true) }?.let { return it.third }
        return raw
    }

    private fun formatBounds(raw: Any?): String = when (raw) {
        is List<*> -> if (raw.size == 4) {
            raw.mapNotNull { (it as? Number)?.toInt() }.takeIf { it.size == 4 }?.joinToString(",") ?: ""
        } else ""
        is String -> raw
        else -> ""
    }

    private fun parseBounds(bounds: String): List<Int>? {
        if (bounds.isBlank()) return null
        val nums = Regex("-?\\d+").findAll(bounds).map { it.value.toInt() }.toList()
        return if (nums.size == 4) nums else null
    }

    private fun shortViewId(raw: String): String {
        val idx = raw.lastIndexOf(":id/")
        return if (idx >= 0) raw.substring(idx + 4) else raw
    }

    private fun inferRole(className: String, editable: Boolean, clickable: Boolean, scrollable: Boolean): String = when {
        editable || className.contains("EditText") -> "input"
        scrollable || className.contains("RecyclerView") || className.contains("ListView") -> "list"
        className.contains("Switch") -> "switch"
        className.contains("CheckBox") -> "checkbox"
        className.contains("Button") -> "button"
        className.contains("Image") -> "image"
        clickable -> "button"
        else -> "text"
    }

    companion object {
        /**
         * Creates the exact `runModel` lambda expected by `morning-cml/mobile-use` `Session.kt:25`.
         */
        fun createSessionRunModel(
            v0: MobileUseV0CommandBus,
            planner: L2PlannerClient,
            safetyGate: SafetyGate = SafetyGate(),
            skillStore: PhoneSkillStore = PhoneSkillStore(),
        ): (String, AtomicBoolean, List<Pair<Map<String, Any?>, String>>) -> Map<String, Any?> {
            val runner = DshL2Runner(MobileUseV0PhoneDriver(v0), planner, safetyGate, skillStore)
            return { text, stop, prior -> runner.run(text, stop, prior) }
        }
    }
}
