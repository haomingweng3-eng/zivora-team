package com.mobileuse.v0

import android.os.SystemClock
import android.view.accessibility.AccessibilityEvent
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.TimeUnit
import java.util.concurrent.locks.ReentrantLock

/**
 * 界面事件（V0 中，问答 96～99）：记下最近收到的界面事件，判断画面停稳了没有。
 * 实验端现在执行完动作后连着截图，相邻两张几乎一样才算停稳（ADB 截一张约 0.47 秒，第七版每步平均等 1.35 秒，占每步的 29%）；
 * 这里改成看界面事件：执行完以后连着 quietMs 毫秒没有新的界面事件，就算停稳。
 * 一直在动的页面（轮播图、倒计时、进度条）会一直来事件，等到 timeoutMs 为止，和截图的办法一样。
 * 只记事件的时间、类型、包名、类名、变化类型和窗口，不记控件上的字。
 * 0.6（问答 172，转成 Kotlin）：Java 版用 synchronized 加 wait / notifyAll，这里换成一把可重入的锁和它的条件，做的事一样。
 */
internal class Events(private val self: String) {
    private val lock = ReentrantLock()
    private val changed = lock.newCondition()

    // 环形缓冲：第 total 个事件放在 total % CAPACITY
    private val at = LongArray(CAPACITY)
    private val types = IntArray(CAPACITY)
    private val packages = Array(CAPACITY) { "" }
    private val classes = Array(CAPACITY) { "" }
    private val changes = IntArray(CAPACITY)
    private val windows = IntArray(CAPACITY)
    private var total = 0L
    private var lastAt = 0L
    private var lastType = 0

    // 算数的事件：每个包最近一次的时间（settle 可以不看某几个包，比如状态栏）
    private val lastByPackage = HashMap<String, Long>()

    private inline fun <T> locked(block: () -> T): T {
        lock.lock()
        try {
            return block()
        } finally {
            lock.unlock()
        }
    }

    /** 收到一个事件（主线程上调）。时间用收到的时刻（SystemClock.uptimeMillis），和 settle 的计时同一个钟。 */
    fun add(e: AccessibilityEvent) = locked {
        val now = SystemClock.uptimeMillis()
        val i = (total % CAPACITY).toInt()
        at[i] = now
        types[i] = e.eventType
        packages[i] = e.packageName?.toString() ?: ""
        classes[i] = shortClass(e.className)
        changes[i] = e.contentChangeTypes
        windows[i] = e.windowId
        total++
        lastAt = now
        lastType = types[i]
        if (counts(types[i], packages[i])) {
            lastByPackage[packages[i]] = now
            changed.signalAll()
        }
    }

    private fun counts(type: Int, pkg: String): Boolean = (type and IGNORED) == 0 && self != pkg

    private fun lastCounted(ignore: Set<String>): Long {
        var last = 0L
        for ((pkg, t) in lastByPackage) {
            if (!ignore.contains(pkg)) {
                last = Math.max(last, t)
            }
        }
        return last
    }

    /**
     * 等画面停稳：从现在起至少等 minMs，并且连着 quietMs 没有算数的界面事件（ignore 里的包不看），最多等 timeoutMs。
     * fromNow 为 true 时「连着 quietMs 没有事件」从现在起算：刚做完动作时界面往往还没开始变（点下去以后 App 过几十毫秒才切页面），
     * 所以至少等 quietMs；为 false 时从最近一个事件算，早就没事件了就马上回（读控件树前等空闲用）。
     * 回 settled（停稳了没有）、waited_ms，和这段时间里的事件一数（见 summarize）。
     */
    fun settle(minMs: Long, quietMs: Long, timeoutMs: Long, fromNow: Boolean, ignore: Set<String>): JSONObject {
        val start = SystemClock.uptimeMillis()
        var from: Long
        var settled: Boolean
        var now: Long
        lock.lock()
        try {
            from = total
            while (true) {
                now = SystemClock.uptimeMillis()
                val last = if (fromNow) Math.max(lastCounted(ignore), start) else lastCounted(ignore)
                val readyAt = Math.max(start + minMs, last + quietMs)
                if (now >= readyAt) {
                    settled = true
                    break
                }
                if (now - start >= timeoutMs) {
                    settled = false
                    break
                }
                changed.await(Math.max(1L, Math.min(readyAt, start + timeoutMs) - now), TimeUnit.MILLISECONDS)
            }
        } finally {
            lock.unlock()
        }
        val out = JSONObject().put("settled", settled).put("waited_ms", now - start)
        summarize(out, from, ignore, now)
        return out
    }

    /** 从第 from 个事件到现在：算数的事件有几个、按类型和按包各几个、最后一个算数的离现在多久（毫秒，没有为 -1）。 */
    private fun summarize(out: JSONObject, from: Long, ignore: Set<String>, now: Long) = locked {
        val byType = JSONObject()
        val byPackage = JSONObject()
        var n = 0
        var last = -1L
        var k = Math.max(from, total - CAPACITY)
        while (k < total) {
            val i = (k % CAPACITY).toInt()
            k++
            if (!counts(types[i], packages[i]) || ignore.contains(packages[i])) {
                continue
            }
            n++
            last = at[i]
            val t = typeName(types[i])
            byType.put(t, byType.optInt(t) + 1)
            byPackage.put(packages[i], byPackage.optInt(packages[i]) + 1)
        }
        out.put("events", n).put("by_type", byType).put("by_package", byPackage)
            .put("idle_ms", if (last < 0) -1L else now - last)
    }

    /** events 命令：最近一次事件和总数；给了 since（uptimeMillis）就把那以后的事件一条条列出来（最多 limit 条，取最新的）。 */
    fun describe(since: Long, limit: Int): JSONObject = locked {
        val out = JSONObject().put("last", lastAt).put("now", SystemClock.uptimeMillis())
            .put("type", lastType).put("count", total)
        if (since >= 0) {
            out.put("recent", list(since, Long.MAX_VALUE, limit))
        }
        out
    }

    /** [from, to] 之间的事件，每条 [时间, 类型, 包名, 类名, 内容变化类型, 窗口, 算不算数]，按时间先后；多于 limit 条时取最新的。 */
    fun list(from: Long, to: Long, limit: Int): JSONArray = locked {
        val rows = JSONArray()
        var k = Math.max(0L, total - Math.min(CAPACITY, limit))
        while (k < total) {
            val i = (k % CAPACITY).toInt()
            k++
            if (at[i] < from || at[i] > to) {
                continue
            }
            rows.put(JSONArray().put(at[i]).put(typeName(types[i])).put(packages[i]).put(classes[i])
                .put(changes[i]).put(windows[i]).put(counts(types[i], packages[i])))
        }
        rows
    }

    companion object {
        const val CAPACITY = 4096

        // 不算「界面在变」的事件：通知、播报、触摸和手势（我们自己点按也会来）、悬停、读屏的焦点
        // （TYPE_ANNOUNCEMENT 安卓 16 起标了弃用，有的 App 还在发，照旧不算）
        @Suppress("DEPRECATION")
        private const val IGNORED = AccessibilityEvent.TYPE_NOTIFICATION_STATE_CHANGED or
            AccessibilityEvent.TYPE_ANNOUNCEMENT or
            AccessibilityEvent.TYPE_TOUCH_INTERACTION_START or AccessibilityEvent.TYPE_TOUCH_INTERACTION_END or
            AccessibilityEvent.TYPE_TOUCH_EXPLORATION_GESTURE_START or
            AccessibilityEvent.TYPE_TOUCH_EXPLORATION_GESTURE_END or
            AccessibilityEvent.TYPE_GESTURE_DETECTION_START or AccessibilityEvent.TYPE_GESTURE_DETECTION_END or
            AccessibilityEvent.TYPE_VIEW_HOVER_ENTER or AccessibilityEvent.TYPE_VIEW_HOVER_EXIT or
            AccessibilityEvent.TYPE_VIEW_ACCESSIBILITY_FOCUSED or
            AccessibilityEvent.TYPE_VIEW_ACCESSIBILITY_FOCUS_CLEARED or
            AccessibilityEvent.TYPE_ASSIST_READING_CONTEXT or
            AccessibilityEvent.TYPE_SPEECH_STATE_CHANGE or AccessibilityEvent.TYPE_VIEW_TARGETED_BY_SCROLL

        fun typeName(type: Int): String {
            val s = AccessibilityEvent.eventTypeToString(type)
            return if (s.startsWith("TYPE_")) s.substring(5) else s
        }

        private fun shortClass(c: CharSequence?): String {
            if (c == null) {
                return ""
            }
            val s = c.toString()
            return s.substring(s.lastIndexOf('.') + 1)
        }
    }
}
