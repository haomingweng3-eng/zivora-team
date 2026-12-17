package com.mobileuse.v0

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.graphics.Bitmap
import android.graphics.Path
import android.graphics.Rect
import android.os.SystemClock
import android.util.Base64
import android.view.Display
import android.view.accessibility.AccessibilityNodeInfo
import org.json.JSONArray
import org.json.JSONObject
import java.util.ArrayDeque
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executor
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicLong

/**
 * probe 命令（V0 中，问答 96～99）：做一个动作，接着在手机上连着看一段时间，给电脑判断「看界面事件判断停稳」准不准。
 * 看三样，时间都从动作发出去那一刻（t0）算，单位毫秒：
 * - 界面事件（Events 里记的）；
 * - 控件树的指纹：每隔 treeEveryMs 读一次活动窗口，把看得见的控件的类名、id、字、描述、范围、勾选状态拼起来算一个哈希，
 *   只回哈希和控件个数，不回字；
 * - 小截图：每隔 shotEveryMs 截一张（系统限制无障碍服务截图至少隔 333 毫秒），缩到长边 shotSide、转成灰度，
 *   原样回给电脑（agent/device.py 的 change_ratio 也是缩小、转灰度以后比）。
 * 动作前先各看一次，当「做之前」。
 */
internal class Probe(
    private val service: AccessibilityService,
    private val events: Events,
    private val shotExecutor: Executor,
) {
    fun run(req: JSONObject): JSONObject {
        val duration = req.optLong("duration_ms", 3000)
        val treeEvery = req.optLong("tree_every_ms", 100)
        val shotEvery = Math.max(340L, req.optLong("shot_every_ms", 340))
        val shotSide = req.optInt("shot_side", 346)
        val shotsOn = req.optBoolean("shots", true)
        val action = req.optJSONObject("action")

        val trees = JSONArray()
        val shots = ArrayList<JSONArray>()
        val pending = AtomicInteger()
        val actionDone = AtomicLong(-1)
        val actionOk = AtomicBoolean(true)

        // 做之前：控件树一次、截图一次（截图要等它回来，免得和动作后的第一张挨得太近被系统拒掉）
        val pre = SystemClock.uptimeMillis()
        var lastShot = Long.MIN_VALUE / 2
        if (shotsOn) {
            val first = CountDownLatch(1)
            requestShot(shots, pre, shotSide, pending, first)
            lastShot = pre
            first.await(1, TimeUnit.SECONDS)
        }
        val t0Tree = SystemClock.uptimeMillis()
        var fp = fingerprint()
        // 动作
        val t0 = SystemClock.uptimeMillis()
        trees.put(row(t0Tree - t0, fp))
        dispatch(action, actionDone, actionOk)
        var nextTree = t0 + treeEvery
        val end = t0 + duration
        while (true) {
            val now = SystemClock.uptimeMillis()
            if (now >= end) {
                break
            }
            if (shotsOn && now - lastShot >= shotEvery) {
                requestShot(shots, now, shotSide, pending, null)
                lastShot = now
            }
            if (now >= nextTree) {
                val t = SystemClock.uptimeMillis()
                fp = fingerprint()
                trees.put(row(t - t0, fp))
                nextTree = t + treeEvery
            }
            val wake = Math.min(end, Math.min(nextTree, if (shotsOn) lastShot + shotEvery else end))
            val sleep = wake - SystemClock.uptimeMillis()
            if (sleep > 0) {
                Thread.sleep(sleep)
            }
        }
        // 等还没回来的截图（最多 1 秒）
        val waitUntil = SystemClock.uptimeMillis() + 1000
        while (pending.get() > 0 && SystemClock.uptimeMillis() < waitUntil) {
            Thread.sleep(10)
        }
        val shotRows = JSONArray()
        synchronized(shots) {
            for (r in shots) {
                val copy = JSONArray()
                copy.put(r.getLong(0) - t0).put(r.getLong(1) - t0)
                for (k in 2 until r.length()) {
                    copy.put(r.get(k))
                }
                shotRows.put(copy)
            }
        }
        val evs = events.list(pre - 200, end, Events.CAPACITY)
        for (k in 0 until evs.length()) {
            val e = evs.getJSONArray(k)
            e.put(0, e.getLong(0) - t0)
        }
        return JSONObject().put("ok", true).put("t0", t0)
            .put("action_ok", actionOk.get()).put("action_ms", if (actionDone.get() < 0) -1L else actionDone.get() - t0)
            .put("trees", trees).put("shots", shotRows).put("events", evs)
    }

    /** 发出动作，不等它做完：手势做完的时刻在回调里记下。tap、swipe、back、home、open（打开 App），不给就是只看不动。 */
    private fun dispatch(action: JSONObject?, done: AtomicLong, ok: AtomicBoolean) {
        if (action == null) {
            done.set(SystemClock.uptimeMillis())
            return
        }
        when (val kind = action.optString("kind")) {
            "tap", "swipe" -> {
                val tap = kind == "tap"
                val x1 = action.getInt(if (tap) "x" else "x1")
                val y1 = action.getInt(if (tap) "y" else "y1")
                val x2 = if (tap) x1 else action.getInt("x2")
                val y2 = if (tap) y1 else action.getInt("y2")
                val path = Path()
                path.moveTo(x1.toFloat(), y1.toFloat())
                if (x2 != x1 || y2 != y1) {
                    path.lineTo(x2.toFloat(), y2.toFloat())
                }
                val ms = action.optLong("duration", if (tap) 50L else 300L)
                val g = GestureDescription.Builder()
                    .addStroke(GestureDescription.StrokeDescription(path, 0, Math.max(1L, ms))).build()
                val sent = service.dispatchGesture(g, object : AccessibilityService.GestureResultCallback() {
                    override fun onCompleted(description: GestureDescription?) {
                        done.set(SystemClock.uptimeMillis())
                    }

                    override fun onCancelled(description: GestureDescription?) {
                        ok.set(false)
                        done.set(SystemClock.uptimeMillis())
                    }
                }, null)
                if (!sent) {
                    ok.set(false)
                }
            }
            "back" -> {
                ok.set(service.performGlobalAction(AccessibilityService.GLOBAL_ACTION_BACK))
                done.set(SystemClock.uptimeMillis())
            }
            "home" -> {
                ok.set(service.performGlobalAction(AccessibilityService.GLOBAL_ACTION_HOME))
                done.set(SystemClock.uptimeMillis())
            }
            "open" -> {
                ok.set(V0Service.open(service, action.getString("component")) == null)
                done.set(SystemClock.uptimeMillis())
            }
            else -> ok.set(false)
        }
    }

    /** 活动窗口的指纹：{哈希（16 位十六进制）, 看得见的控件个数, 包名}。读不到窗口时哈希是空的。 */
    @Suppress("DEPRECATION")   // isChecked：安卓 16 起换成了 getChecked，指纹照旧用真假
    private fun fingerprint(): Array<String> {
        val root = service.rootInActiveWindow ?: return arrayOf("", "0", "")
        var h = FNV_OFFSET
        var n = 0
        val r = Rect()
        val stack = ArrayDeque<AccessibilityNodeInfo>()
        stack.push(root)
        while (!stack.isEmpty()) {
            val node = stack.pop()
            if (node !== root && !node.isVisibleToUser) {
                continue
            }
            n++
            node.getBoundsInScreen(r)
            h = mix(h, node.className)
            h = mix(h, node.viewIdResourceName)
            h = mix(h, node.text)
            h = mix(h, node.contentDescription)
            h = mix(h, "${r.left},${r.top},${r.right},${r.bottom}" + (if (node.isChecked) "c" else "") +
                (if (node.isSelected) "s" else "") + (if (node.isEnabled) "" else "d"))
            for (k in node.childCount - 1 downTo 0) {
                val child = node.getChild(k)
                if (child != null) {
                    stack.push(child)
                }
            }
        }
        val pkg = root.packageName
        return arrayOf(String.format("%016x", h), n.toString(), pkg?.toString() ?: "")
    }

    /**
     * 要一张截图，回来以后缩到长边 side、转成灰度（每个像素一个字节），存进 shots：[要的时刻, 回来的时刻, 宽, 高, base64]。
     * 截不了（太密、出错）时存 [要的时刻, 回来的时刻, 0, 0, 错误码]。
     */
    private fun requestShot(shots: MutableList<JSONArray>, askedAt: Long, side: Int, pending: AtomicInteger,
                            done: CountDownLatch?) {
        pending.incrementAndGet()
        service.takeScreenshot(Display.DEFAULT_DISPLAY, shotExecutor, object : AccessibilityService.TakeScreenshotCallback {
            override fun onSuccess(result: AccessibilityService.ScreenshotResult) {
                val got = SystemClock.uptimeMillis()
                val row = JSONArray()
                val buffer = result.hardwareBuffer
                val hw = Bitmap.wrapHardwareBuffer(buffer, result.colorSpace)
                buffer.close()
                val soft = hw?.copy(Bitmap.Config.ARGB_8888, false)
                hw?.recycle()
                if (soft == null) {
                    row.put(askedAt).put(got).put(0).put(0).put("wrap")
                } else {
                    val s = Math.min(1f, side.toFloat() / Math.max(soft.width, soft.height))
                    val small = Bitmap.createScaledBitmap(soft, Math.max(1, Math.round(soft.width * s)),
                        Math.max(1, Math.round(soft.height * s)), true)
                    soft.recycle()
                    row.put(askedAt).put(got).put(small.width).put(small.height).put(gray(small))
                    small.recycle()
                }
                finish(row)
            }

            override fun onFailure(errorCode: Int) {
                finish(JSONArray().put(askedAt).put(SystemClock.uptimeMillis()).put(0).put(0).put("code $errorCode"))
            }

            private fun finish(row: JSONArray) {
                synchronized(shots) {
                    shots.add(row)
                }
                pending.decrementAndGet()
                done?.countDown()
            }
        })
    }

    private companion object {
        // FNV-1a 64 位的起始值和乘数（起始值超过 Long 的上限，按无符号写再转）
        val FNV_OFFSET = 0xcbf29ce484222325uL.toLong()
        const val FNV_PRIME = 0x100000001b3L

        fun row(t: Long, fp: Array<String>): JSONArray = JSONArray().put(t).put(fp[0]).put(fp[1].toInt()).put(fp[2])

        /** FNV-1a，每段后面加一个分隔，免得「ab」+「c」和「a」+「bc」一样。 */
        fun mix(h0: Long, s: CharSequence?): Long {
            var h = h0
            if (s != null) {
                for (i in 0 until s.length) {
                    h = h xor s[i].code.toLong()
                    h *= FNV_PRIME
                }
            }
            h = h xor 0x1fL
            return h * FNV_PRIME
        }

        /** 灰度：0.299 R + 0.587 G + 0.114 B（PIL 的 convert("L") 也是这个），每个像素一个字节，base64。 */
        fun gray(b: Bitmap): String {
            val w = b.width
            val h = b.height
            val px = IntArray(w * h)
            b.getPixels(px, 0, w, 0, 0, w, h)
            val out = ByteArray(w * h)
            for (i in px.indices) {
                val c = px[i]
                out[i] = ((((c shr 16) and 0xff) * 299 + ((c shr 8) and 0xff) * 587 + (c and 0xff) * 114) / 1000).toByte()
            }
            return Base64.encodeToString(out, Base64.NO_WRAP)
        }
    }
}
