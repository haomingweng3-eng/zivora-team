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
    fun search(pkg: String, query: String): Boolean {
        val args = com.phonework.l2.SearchRoute.intent(pkg, query) ?: return false
        return req("intent", args)["ok"] == true
    }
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
        val resolved = resolveApp(app)?.third ?: return false
        val res = v0.req("open", mapOf("component" to resolved, "settle" to true))
        return res["ok"] == true
    }

    override fun openUrl(url: String, surface: String): Boolean {
        val res = v0.req("intent", mapOf("action" to "android.intent.action.VIEW", "data" to url))
        return res["ok"] == true
    }

    // The service resolves this selector against the live accessibility tree.
    // Never replay a coordinate after the matching node disappeared.
    private fun selector(element:ScreenElement) = buildMap<String,Any?> {
        parseBounds(element.bounds)?.let { put("bounds",it) }
        if(element.viewId.isNotBlank())put("id",element.viewId)
        if(element.editable)put("editable",true)
        else if(element.label!=element.viewId && element.label.any { it.isLetterOrDigit() })put("text",element.label)
        if(element.clickable)put("clickable",true)
    }

    override fun tap(element: ScreenElement, longPress: Boolean, surface: String): Boolean {
        val sel=selector(element)
        if(sel.isEmpty())return false
        return v0.req("click", mapOf("sel" to sel,"unique" to true,"how" to "auto",
            "long" to longPress,"settle" to true))["ok"]==true
    }

    override fun typeText(text: String, target: ScreenElement?, submit: Boolean, surface: String): Boolean {
        val args=linkedMapOf<String,Any?>("text" to text,"enter" to submit,"wait_ms" to 1000,"settle" to true)
        if(target!=null){
            if(target.editable)args["sel"]=selector(target)
            else if(!tap(target,false,surface))return false
        }
        return v0.req("type",args)["ok"]==true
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
        // Count quiet time from the last accessibility event. Do not charge
        // another full quiet interval when a synchronous action already settled.
        v0.req("settle", mapOf("how" to "events", "from_now" to false,
            "min_ms" to minOf(90L, maxWaitMs), "quiet_ms" to 150, "timeout_ms" to maxWaitMs))
        return readScreen(surface)
    }

    override fun resolvePackage(app: String) = resolveApp(app)?.second
    override fun searchApp(pkg: String, query: String) = v0.search(pkg, query)

    private fun resolveApp(app: String): Triple<String, String, String>? {
        val key = app.trim().takeIf { it.isNotEmpty() } ?: return null
        val installed = v0.apps()
        installed.firstOrNull { it.second.equals(key, true) || it.third == key }?.let { return it }
        val exact = installed.filter { it.first.equals(key, true) }
        val choices = exact.ifEmpty { installed.filter { it.first.contains(key, true) } }
        return choices.distinctBy { it.second }.singleOrNull()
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
