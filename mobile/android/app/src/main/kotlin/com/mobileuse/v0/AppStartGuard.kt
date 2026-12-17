package com.mobileuse.v0

import android.accessibilityservice.AccessibilityService
import android.os.SystemClock
import android.util.Log
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import org.json.JSONObject
import java.util.concurrent.Executors
import java.util.regex.Pattern

/**
 * ColorOS 的关联启动框（问答 166，用户授权的；项目计划 10/26～10/28 那格「关联启动框照搬」）：
 * 别的 App 在前台时由 V0 去打开一个 App、开一个链接，ColorOS 会弹 com.oplus.securitypermission 的框「mobile use V0 想要打开某某」
 * （30天内允许 / 仅本次 / 取消）。V0 自己发起打开以后 WINDOW_S 秒内碰上这个框，就点「30天内允许」，再把刚才要开的重新开一次
 * （点完 App 不会自己起来，问答 166 查过）。电脑这边原来的做法是 agent/ui.py 的 allow_app_start，这里照搬：
 * - 只认这一种框：包名是 com.oplus.securitypermission，框里有「<我们 App 的名字> 想要打开」；
 * - 必须是 V0 刚发起的打开（armed 之后 WINDOW_S 秒内）；别的授权框一律不碰；
 * - 看界面事件来做，不让每次打开 App 都多等。
 */
internal class AppStartGuard(private val service: AccessibilityService, appLabel: String) {
    private val ask: Pattern = Pattern.compile(Pattern.quote(appLabel) + ".{0,3}想要打开")
    private val worker = Executors.newSingleThreadExecutor { r -> Thread(r, "v0-appstart").apply { isDaemon = true } }

    @Volatile
    private var pending: (() -> Unit)? = null

    @Volatile
    private var armedAt = 0L

    @Volatile
    private var busy = false

    // 最近一次点了允许：框里的话、什么时候（current 命令回给电脑）
    @Volatile
    var last: JSONObject? = null
        private set

    /** V0 要打开别的 App 了：记下怎么再开一次。 */
    fun arm(reopen: () -> Unit) {
        pending = reopen
        armedAt = SystemClock.uptimeMillis()
    }

    fun onEvent(e: AccessibilityEvent) {
        if (e.eventType != AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED || e.packageName?.toString() != PKG) {
            return
        }
        val reopen = pending ?: return
        if (busy || SystemClock.uptimeMillis() - armedAt > WINDOW_S * 1000) {
            return
        }
        busy = true
        worker.execute {
            try {
                allow(reopen)
            } catch (t: Throwable) {   // 点不成就算了，照旧交给电脑或技能去认这一页
                Log.w(V0Service.TAG, "app start confirm: $t")
            } finally {
                busy = false
            }
        }
    }

    /** 等框画出来（最多 1.5 秒），认那句话，点「30天内允许」，再开一次。 */
    private fun allow(reopen: () -> Unit) {
        val until = SystemClock.uptimeMillis() + 1500
        while (SystemClock.uptimeMillis() < until) {
            val root = service.windows.firstOrNull { it.root?.packageName?.toString() == PKG }?.root
            if (root != null) {
                val text = findText(root) { ask.matcher(it).find() }
                val button = findNode(root) { it.text?.toString() == ALLOW }
                if (text != null && button != null) {
                    var target: AccessibilityNodeInfo? = button
                    while (target != null && !target.isClickable) {
                        target = target.parent
                    }
                    if ((target ?: button).performAction(AccessibilityNodeInfo.ACTION_CLICK)) {
                        pending = null
                        last = JSONObject().put("ask", text).put("at", System.currentTimeMillis())
                        Thread.sleep(400)
                        reopen()
                    }
                    return
                }
            }
            Thread.sleep(100)
        }
    }

    private fun findText(root: AccessibilityNodeInfo, ok: (String) -> Boolean): String? =
        findNode(root) { n -> n.text?.toString()?.let(ok) == true }?.text?.toString()

    /** 先父后子找第一个满足的控件（不递归，套圈的跳过）。 */
    private fun findNode(root: AccessibilityNodeInfo, ok: (AccessibilityNodeInfo) -> Boolean): AccessibilityNodeInfo? {
        val stack = ArrayDeque<AccessibilityNodeInfo>()
        val seen = HashSet<AccessibilityNodeInfo>()
        stack.addLast(root)
        while (stack.isNotEmpty()) {
            val n = stack.removeLast()
            if (!seen.add(n)) {
                continue
            }
            if (ok(n)) {
                return n
            }
            for (i in n.childCount - 1 downTo 0) {
                n.getChild(i)?.let { stack.addLast(it) }
            }
            if (seen.size > 500) {
                break
            }
        }
        return null
    }

    companion object {
        const val PKG = "com.oplus.securitypermission"
        const val ALLOW = "30天内允许"
        const val WINDOW_S = 5
    }
}
