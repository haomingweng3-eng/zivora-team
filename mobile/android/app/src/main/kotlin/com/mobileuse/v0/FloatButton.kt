package com.mobileuse.v0

import android.accessibilityservice.AccessibilityService
import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.PixelFormat
import android.graphics.RectF
import android.os.Handler
import android.os.Looper
import android.util.TypedValue
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.WindowManager
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import kotlin.math.abs

/**
 * 悬浮按钮（项目计划 11/7～11/9：叫醒的两种办法之一，另一种是系统的无障碍按钮 / 快捷方式）。
 * 无障碍服务自己的浮层（TYPE_ACCESSIBILITY_OVERLAY），不要「显示在其他应用上层」的权限；点一下就是 Voice.wake：
 * 没在听就开始听，正在听就算说完，正在念就打断、接着听。按住拖能挪地方（记在设置里）。
 * 颜色跟着状态：灰蓝是等着、红是在听、橙是在认或者在做、绿是在念；读屏念的是 contentDescription。
 * 这个浮层盖在所有 App 上面，所以截图（L2 看屏幕）、自己发手势（点、划）之前先把它藏起来（concealed）：看不见、也不接触摸，
 * 模型看不见它，点到它底下的东西也不会被它截走。做事时一步接一步地截图、点，藏起来以后先不露，停手 1.5 秒才露出来
 * （每截一张都藏一次、露一次，一步要多等好几个 50 毫秒）。
 */
internal class FloatButton(private val service: AccessibilityService, private val onTap: () -> Unit,
                           private val savePos: (Int, Int) -> Unit) {
    private val main = Handler(Looper.getMainLooper())
    private val wm = service.getSystemService(WindowManager::class.java)!!
    private var view: Dot? = null
    private var params: WindowManager.LayoutParams? = null

    @Volatile
    var shown = false
        private set

    private fun dp(v: Int) = TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v.toFloat(), service.resources.displayMetrics).toInt()

    fun show(x: Int, y: Int) = onMain {
        if (view != null) return@onMain
        val size = dp(SIZE_DP)
        val p = WindowManager.LayoutParams(size, size, WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL,
            PixelFormat.TRANSLUCENT).apply {
            gravity = Gravity.TOP or Gravity.START
            this.x = if (x >= 0) x else service.resources.displayMetrics.widthPixels - size - dp(8)
            this.y = if (y >= 0) y else service.resources.displayMetrics.heightPixels / 2
        }
        val v = Dot(service)
        v.setState(state)
        attachDrag(v, p)
        runCatching { wm.addView(v, p) }.onSuccess {
            view = v
            params = p
            shown = true
        }
    }

    fun hide() = onMain {
        view?.let { runCatching { wm.removeView(it) } }
        view = null
        params = null
        shown = false
        concealedNow = false
    }

    private var state = "idle"

    /** 换颜色和读屏念的说明：idle / listening / thinking / speaking。 */
    fun setState(s: String) = onMain {
        state = s
        view?.setState(s)
    }

    private val active = AtomicInteger(0)
    private var concealedNow = false   // 只在主线程上改
    private val reveal = Runnable { if (active.get() == 0) setConcealed(false) }

    /** 截图、发手势之前藏起来（看不见、不接触摸），block 在调用的线程上跑；做完 1.5 秒内没再藏才露出来。按钮没显示时直接跑。 */
    fun <T> concealed(block: () -> T): T {
        if (!shown) return block()
        active.incrementAndGet()
        var was = false
        onMainWait {
            main.removeCallbacks(reveal)
            was = !concealedNow
            setConcealed(true)
        }
        if (was) Thread.sleep(HIDE_SETTLE_MS)   // 等合成器换下一帧
        try {
            return block()
        } finally {
            active.decrementAndGet()
            main.removeCallbacks(reveal)
            main.postDelayed(reveal, REVEAL_AFTER_MS)
        }
    }

    private fun setConcealed(on: Boolean) {   // 主线程
        val v = view ?: return
        val p = params ?: return
        if (concealedNow == on) return
        concealedNow = on
        v.visibility = if (on) View.INVISIBLE else View.VISIBLE
        p.flags = if (on) p.flags or WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE else p.flags and WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE.inv()
        runCatching { wm.updateViewLayout(v, p) }
    }

    @SuppressLint("ClickableViewAccessibility")   // 点一下照样走 performClick（读屏双击也是）
    private fun attachDrag(v: View, p: WindowManager.LayoutParams) {
        var downX = 0f
        var downY = 0f
        var startX = 0
        var startY = 0
        var dragging = false
        val slop = dp(8)
        v.setOnTouchListener { _, e ->
            when (e.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    downX = e.rawX
                    downY = e.rawY
                    startX = p.x
                    startY = p.y
                    dragging = false
                    true
                }
                MotionEvent.ACTION_MOVE -> {
                    val dx = e.rawX - downX
                    val dy = e.rawY - downY
                    if (!dragging && (abs(dx) > slop || abs(dy) > slop)) dragging = true
                    if (dragging) {
                        p.x = startX + dx.toInt()
                        p.y = startY + dy.toInt()
                        runCatching { wm.updateViewLayout(v, p) }
                    }
                    true
                }
                MotionEvent.ACTION_UP -> {
                    if (dragging) savePos(p.x, p.y) else v.performClick()
                    true
                }
                else -> false
            }
        }
        v.setOnClickListener { onTap() }
    }

    private fun onMain(block: () -> Unit) {
        if (Looper.myLooper() == Looper.getMainLooper()) block() else main.post(block)
    }

    private fun onMainWait(block: () -> Unit) {
        if (Looper.myLooper() == Looper.getMainLooper()) {
            block()
            return
        }
        val done = CountDownLatch(1)
        main.post {
            try {
                block()
            } finally {
                done.countDown()
            }
        }
        done.await(1, TimeUnit.SECONDS)
    }

    /** 画出来的圆按钮：底色跟着状态，中间一个白色的话筒。 */
    private class Dot(ctx: Context) : View(ctx) {
        private val bg = Paint(Paint.ANTI_ALIAS_FLAG)
        private val fg = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = 0xFFFFFFFF.toInt() }
        private val line = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = 0xFFFFFFFF.toInt()
            style = Paint.Style.STROKE
            strokeCap = Paint.Cap.ROUND
        }

        init {
            isClickable = true
            importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_YES
        }

        fun setState(s: String) {
            bg.color = when (s) {
                "listening" -> 0xE6D32F2F.toInt()
                "thinking" -> 0xE6EF6C00.toInt()
                "speaking" -> 0xE62E7D32.toInt()
                else -> 0xCC37474F.toInt()
            }
            contentDescription = when (s) {
                "listening" -> "mobile use 正在听，说完了点一下"
                "thinking" -> "mobile use 正在做，点一下说话"
                "speaking" -> "mobile use 正在念，点一下打断、接着说"
                else -> "mobile use，点一下说话"
            }
            invalidate()
        }

        override fun onDraw(c: Canvas) {
            val w = width.toFloat()
            val h = height.toFloat()
            c.drawCircle(w / 2, h / 2, minOf(w, h) / 2, bg)
            // 话筒：上面一个圆角竖条，下面一道弧和一根短杆
            val u = minOf(w, h) / 24f
            c.drawRoundRect(RectF(w / 2 - 2.6f * u, h / 2 - 7f * u, w / 2 + 2.6f * u, h / 2 + 2f * u), 2.6f * u, 2.6f * u, fg)
            line.strokeWidth = 1.4f * u
            c.drawArc(RectF(w / 2 - 5f * u, h / 2 - 4.5f * u, w / 2 + 5f * u, h / 2 + 5f * u), 20f, 140f, false, line)
            c.drawLine(w / 2, h / 2 + 5f * u, w / 2, h / 2 + 7.5f * u, line)
        }
    }

    companion object {
        const val SIZE_DP = 56
        private const val HIDE_SETTLE_MS = 50L
        private const val REVEAL_AFTER_MS = 1500L
    }
}
