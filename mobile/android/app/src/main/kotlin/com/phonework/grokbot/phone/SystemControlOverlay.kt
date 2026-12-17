package com.phonework.grokbot.phone

import android.accessibilityservice.AccessibilityService
import android.annotation.SuppressLint
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.PixelFormat
import android.graphics.RectF
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Handler
import android.os.Looper
import android.util.TypedValue
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.WindowManager
import android.widget.LinearLayout
import android.widget.TextView
import com.phonework.l2.ConfirmChoice
import com.phonework.l2.ConfirmationPrompter
import com.phonework.l2.SafetyDecision
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicReference
import kotlin.math.abs

/**
 * Item 3: Native Android System-Level Floating UI over ALL apps (WeChat, Meituan, Home Screen).
 *
 * Uses `TYPE_ACCESSIBILITY_OVERLAY` (same zero-extra-permission channel as `morning-cml/mobile-use`'s
 * `FloatButton.kt`), providing three surfaces:
 * 1. Global Draggable Floating Mic Orb (1:1 pointer drag, edge-snapping, tap to launch/wake).
 * 2. Top 48dp Control Capsule (shows active L2 step + Stop button while executing over other apps).
 * 3. Bottom 3-Button SafetyGate Native Confirmation Card (`允许一次` / `本轮允许` / `取消`, 30s timeout).
 *
 * Automatically conceals itself (`concealed { ... }`) during screen reads and gesture dispatches so
 * it never intercepts taps or pollutes screenshots.
 */
class SystemControlOverlay(
    private val service: AccessibilityService,
    private val onOrbTap: () -> Unit,
    private val onStopRequested: () -> Unit,
) : ConfirmationPrompter {

    private val main = Handler(Looper.getMainLooper())
    private val wm = service.getSystemService(WindowManager::class.java)!!

    private var orbView: MicOrbView? = null
    private var orbParams: WindowManager.LayoutParams? = null

    private var capsuleView: View? = null
    private var capsuleTitleView: TextView? = null
    private var capsuleSubView: TextView? = null

    private var confirmView: View? = null
    private val concealDepth = AtomicInteger(0)
    private var concealedNow = false
    private val revealRunnable = Runnable { if (concealDepth.get() == 0) setOrbConcealed(false) }

    @Volatile
    var orbShown: Boolean = false
        private set

    private fun dp(v: Int): Int =
        TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v.toFloat(), service.resources.displayMetrics).toInt()

    private fun onMain(block: () -> Unit) {
        if (Looper.myLooper() == Looper.getMainLooper()) block() else main.post(block)
    }

    private fun onMainWait(block: () -> Unit) {
        if (Looper.myLooper() == Looper.getMainLooper()) {
            block()
            return
        }
        val latch = CountDownLatch(1)
        main.post {
            try {
                block()
            } finally {
                latch.countDown()
            }
        }
        latch.await(1200, TimeUnit.MILLISECONDS)
    }

    // --------------------------------------------------------- 1. Global Desktop Floating Mic Orb

    fun showOrb() = onMain {
        if (orbView != null || !PhoneWorkPrefs.isOrbEnabled(service)) return@onMain
        val size = dp(54)
        val dm = service.resources.displayMetrics
        val (savedX, savedY) = PhoneWorkPrefs.loadOrbPos(service)

        val p = WindowManager.LayoutParams(
            size,
            size,
            WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL,
            PixelFormat.TRANSLUCENT,
        ).apply {
            gravity = Gravity.TOP or Gravity.START
            x = if (savedX >= 0) savedX else dm.widthPixels - size - dp(12)
            y = if (savedY >= 0) savedY else (dm.heightPixels * 0.62f).toInt()
        }

        val v = MicOrbView(service)
        attachOrbDrag(v, p)
        runCatching { wm.addView(v, p) }.onSuccess {
            orbView = v
            orbParams = p
            orbShown = true
        }
    }

    fun hideOrb() = onMain {
        orbView?.let { runCatching { wm.removeView(it) } }
        orbView = null
        orbParams = null
        orbShown = false
        concealedNow = false
    }

    fun setOrbState(state: String) = onMain {
        orbView?.setState(state)
    }

    /**
     * Hide overlay momentarily while taking screenshots or dispatching gestures.
     */
    fun <T> concealed(block: () -> T): T {
        if (!orbShown) return block()
        concealDepth.incrementAndGet()
        var newlyHidden = false
        onMainWait {
            main.removeCallbacks(revealRunnable)
            newlyHidden = !concealedNow
            setOrbConcealed(true)
        }
        if (newlyHidden) {
            runCatching { Thread.sleep(50L) }
        }
        return try {
            block()
        } finally {
            concealDepth.decrementAndGet()
            main.removeCallbacks(revealRunnable)
            main.postDelayed(revealRunnable, 1200L)
        }
    }

    private fun setOrbConcealed(hide: Boolean) {
        val v = orbView ?: return
        val p = orbParams ?: return
        if (concealedNow == hide) return
        concealedNow = hide
        v.visibility = if (hide) View.INVISIBLE else View.VISIBLE
        p.flags = if (hide) {
            p.flags or WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE
        } else {
            p.flags and WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE.inv()
        }
        runCatching { wm.updateViewLayout(v, p) }
    }

    @SuppressLint("ClickableViewAccessibility")
    private fun attachOrbDrag(v: View, p: WindowManager.LayoutParams) {
        var downX = 0f
        var downY = 0f
        var startX = 0
        var startY = 0
        var dragging = false
        val slop = dp(8)
        val dm = service.resources.displayMetrics

        v.setOnTouchListener { _, e ->
            when (e.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    downX = e.rawX
                    downY = e.rawY
                    startX = p.x
                    startY = p.y
                    dragging = false
                    v.scaleX = 0.94f
                    v.scaleY = 0.94f
                    true
                }
                MotionEvent.ACTION_MOVE -> {
                    val dx = e.rawX - downX
                    val dy = e.rawY - downY
                    if (!dragging && (abs(dx) > slop || abs(dy) > slop)) dragging = true
                    if (dragging) {
                        p.x = (startX + dx.toInt()).coerceIn(dp(6), dm.widthPixels - p.width - dp(6))
                        p.y = (startY + dy.toInt()).coerceIn(dp(48), dm.heightPixels - p.height - dp(64))
                        runCatching { wm.updateViewLayout(v, p) }
                    }
                    true
                }
                MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                    v.scaleX = 1f
                    v.scaleY = 1f
                    if (dragging) {
                        // Snap cleanly to nearest horizontal screen edge
                        val snapRight = (p.x + p.width / 2) > (dm.widthPixels / 2)
                        p.x = if (snapRight) dm.widthPixels - p.width - dp(12) else dp(12)
                        runCatching { wm.updateViewLayout(v, p) }
                        PhoneWorkPrefs.saveOrbPos(service, p.x, p.y)
                    } else if (e.actionMasked == MotionEvent.ACTION_UP) {
                        v.performClick()
                    }
                    true
                }
                else -> false
            }
        }
        v.setOnClickListener { onOrbTap() }
    }

    // --------------------------------------------------------- 2. Top 48dp Control Capsule

    private val dismissResult: Runnable = Runnable { hideCapsule() }

    fun dismissResultSoon() = onMain {
        main.removeCallbacks(dismissResult)
        main.postDelayed(dismissResult, 1600L)
    }

    fun showCapsule(title: String, subtitle: String) = onMain {
        main.removeCallbacks(dismissResult)
        if (capsuleView == null) {
            val container = LinearLayout(service).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                setPadding(dp(14), dp(8), dp(10), dp(8))
                background = GradientDrawable().apply {
                    setColor(Color.WHITE)
                    cornerRadius = dp(24).toFloat()
                    setStroke(dp(1), Color.argb(24, 0, 0, 0))
                }
                elevation = dp(10).toFloat()
            }

            val textCol = LinearLayout(service).apply {
                orientation = LinearLayout.VERTICAL
                layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply {
                    marginEnd = dp(10)
                }
            }

            val titleTv = TextView(service).apply {
                setTextColor(Color.parseColor("#111111"))
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
                setTypeface(null, Typeface.BOLD)
                maxLines = 1
            }
            val subTv = TextView(service).apply {
                setTextColor(Color.parseColor("#6E6E73"))
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 11.5f)
                maxLines = 1
            }
            textCol.addView(titleTv)
            textCol.addView(subTv)
            container.addView(textCol)

            val stopBtn = TextView(service).apply {
                text = "停止"
                setTextColor(Color.parseColor("#FF3B30"))
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f)
                setTypeface(null, Typeface.BOLD)
                setPadding(dp(12), dp(6), dp(12), dp(6))
                background = GradientDrawable().apply {
                    setColor(Color.argb(28, 255, 59, 48))
                    cornerRadius = dp(16).toFloat()
                }
                setOnClickListener { onStopRequested() }
            }
            container.addView(stopBtn)

            val dm = service.resources.displayMetrics
            val params = WindowManager.LayoutParams(
                (dm.widthPixels - dp(28)).coerceAtMost(dp(380)),
                WindowManager.LayoutParams.WRAP_CONTENT,
                WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL,
                PixelFormat.TRANSLUCENT,
            ).apply {
                gravity = Gravity.TOP or Gravity.CENTER_HORIZONTAL
                y = dp(42)
            }

            runCatching { wm.addView(container, params) }.onSuccess {
                capsuleView = container
                capsuleTitleView = titleTv
                capsuleSubView = subTv
            }
        }
        capsuleTitleView?.text = title
        capsuleSubView?.text = subtitle
    }

    fun hideCapsule() = onMain {
        main.removeCallbacks(dismissResult)
        capsuleView?.let { runCatching { wm.removeView(it) } }
        capsuleView = null
        capsuleTitleView = null
        capsuleSubView = null
    }

    // --------------------------------------------------------- 3. Bottom SafetyGate 3-Button Card

    /**
     * Blocks the L2 background thread until the user taps `允许一次` / `本轮允许` / `取消`
     * on the native system-level card (30s timeout defaults to CANCEL per dsh-Go safety contract).
     */
    override fun prompt(request: SafetyDecision.RequireConfirm): ConfirmChoice {
        val latch = CountDownLatch(1)
        val decisionRef = AtomicReference(ConfirmChoice.CANCEL)

        onMain {
            hideConfirmCardInternal()
            val card = LinearLayout(service).apply {
                orientation = LinearLayout.VERTICAL
                setPadding(dp(18), dp(16), dp(18), dp(16))
                background = GradientDrawable().apply {
                    setColor(Color.WHITE)
                    cornerRadius = dp(24).toFloat()
                    setStroke(dp(1), Color.argb(30, 0, 0, 0))
                }
                elevation = dp(14).toFloat()
            }

            val badge = TextView(service).apply {
                text = "SafetyGate 安全确认"
                setTextColor(Color.parseColor("#B25E00"))
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f)
                setTypeface(null, Typeface.BOLD)
            }
            val desc = TextView(service).apply {
                text = request.actionSummary
                setTextColor(Color.parseColor("#111111"))
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 14.5f)
                setPadding(0, dp(6), 0, dp(14))
            }
            card.addView(badge)
            card.addView(desc)

            val btnRow = LinearLayout(service).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
            }

            fun makeButton(label: String, bgHex: String, textHex: String, weight: Float, choice: ConfirmChoice): TextView =
                TextView(service).apply {
                    text = label
                    gravity = Gravity.CENTER
                    setTextColor(Color.parseColor(textHex))
                    setTextSize(TypedValue.COMPLEX_UNIT_SP, 13.5f)
                    setTypeface(null, Typeface.BOLD)
                    setPadding(dp(10), dp(10), dp(10), dp(10))
                    background = GradientDrawable().apply {
                        setColor(Color.parseColor(bgHex))
                        cornerRadius = dp(20).toFloat()
                    }
                    layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, weight).apply {
                        marginEnd = dp(8)
                    }
                    setOnClickListener {
                        decisionRef.set(choice)
                        hideConfirmCardInternal()
                        latch.countDown()
                    }
                }

            btnRow.addView(makeButton("允许一次", "#0071EC", "#FFFFFF", 1f, ConfirmChoice.ALLOW_ONCE))
            btnRow.addView(makeButton("本轮允许", "#F2F2F7", "#111111", 1f, ConfirmChoice.ALLOW_FOR_ROUND))
            btnRow.addView(
                makeButton("取消", "#FFE5E5", "#FF3B30", 0.75f, ConfirmChoice.CANCEL).apply {
                    (layoutParams as LinearLayout.LayoutParams).marginEnd = 0
                }
            )
            card.addView(btnRow)

            val dm = service.resources.displayMetrics
            val params = WindowManager.LayoutParams(
                (dm.widthPixels - dp(28)).coerceAtMost(dp(390)),
                WindowManager.LayoutParams.WRAP_CONTENT,
                WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL,
                PixelFormat.TRANSLUCENT,
            ).apply {
                gravity = Gravity.BOTTOM or Gravity.CENTER_HORIZONTAL
                y = dp(40)
            }

            runCatching { wm.addView(card, params) }.onSuccess { confirmView = card }
        }

        // 30-second timeout per dsh-Go safety contract -> CANCEL
        val answered = latch.await(30, TimeUnit.SECONDS)
        if (!answered) {
            onMain { hideConfirmCardInternal() }
            return ConfirmChoice.CANCEL
        }
        return decisionRef.get()
    }

    private fun hideConfirmCardInternal() {
        confirmView?.let { runCatching { wm.removeView(it) } }
        confirmView = null
    }

    fun destroyAll() = onMain {
        hideConfirmCardInternal()
        hideCapsule()
        hideOrb()
    }

    /**
     * Sculpted Apple Liquid Glass style floating microphone orb drawn directly on Canvas.
     */
    private class MicOrbView(service: AccessibilityService) : View(service) {
        private var state = "idle"
        private val outerGlass = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.argb(228, 255, 255, 255)
        }
        private val borderPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeWidth = 2f
            color = Color.argb(42, 0, 0, 0)
        }
        private val corePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#18181B")
        }
        private val micPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.WHITE
            style = Paint.Style.STROKE
            strokeWidth = 4.2f
            strokeCap = Paint.Cap.ROUND
        }
        private val micFill = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.WHITE
            style = Paint.Style.FILL
        }
        private val dotPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#34C759")
        }

        init {
            contentDescription = "Zivora 语音悬浮球"
            elevation = 14f
        }

        fun setState(s: String) {
            state = s
            corePaint.color = when (s) {
                "listening" -> Color.parseColor("#FF3B30")
                "working" -> Color.parseColor("#0071EC")
                else -> Color.parseColor("#18181B")
            }
            invalidate()
        }

        override fun onDraw(canvas: Canvas) {
            val cx = width / 2f
            val cy = height / 2f
            val r = minOf(cx, cy) - 3f

            canvas.drawCircle(cx, cy, r, outerGlass)
            canvas.drawCircle(cx, cy, r, borderPaint)
            canvas.drawCircle(cx, cy, r * 0.72f, corePaint)

            // Draw minimalist mic icon
            val micW = r * 0.22f
            val micH = r * 0.34f
            canvas.drawRoundRect(
                RectF(cx - micW, cy - micH - 2f, cx + micW, cy + 4f),
                micW,
                micW,
                micFill,
            )
            val arcR = r * 0.36f
            canvas.drawArc(
                RectF(cx - arcR, cy - arcR + 2f, cx + arcR, cy + arcR - 2f),
                15f,
                150f,
                false,
                micPaint,
            )
            canvas.drawLine(cx, cy + arcR - 2f, cx, cy + arcR + 7f, micPaint)

            // Status green dot
            canvas.drawCircle(cx + r * 0.62f, cy - r * 0.62f, r * 0.16f, dotPaint)
        }
    }
}
