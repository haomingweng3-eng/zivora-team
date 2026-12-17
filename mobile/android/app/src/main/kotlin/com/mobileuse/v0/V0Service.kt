package com.mobileuse.v0

import android.accessibilityservice.AccessibilityButtonController
import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.BroadcastReceiver
import android.content.ClipData
import android.content.ClipboardManager
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import com.phonework.grokbot.R
import com.phonework.grokbot.phone.SystemControlOverlay
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.graphics.Bitmap
import android.graphics.Path
import android.graphics.Rect
import android.hardware.camera2.CameraManager
import android.hardware.display.DisplayManager
import android.os.Build
import android.os.Bundle
import android.os.SystemClock
import android.util.Base64
import android.util.DisplayMetrics
import android.util.Log
import android.view.Display
import android.view.WindowManager
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import android.view.accessibility.AccessibilityWindowInfo
import android.view.accessibility.AccessibilityNodeInfo.AccessibilityAction
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException
import java.nio.charset.StandardCharsets
import java.security.SecureRandom
import java.util.LinkedList
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.CountDownLatch
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

/**
 * V0：最小的无障碍服务（项目计划 10/6 起，问答 79、80、85）。要回答的问题：
 * 读一次控件树要多久（ADB 的 uiautomator dump 要 2 秒多）、读到的和 uiautomator 有什么不一样（微信聊天页、高德的权限说明框）、
 * 用界面事件能不能判断画面停稳（V0 中）。
 * 0.1（问答 85～87）：ping、dump（活动窗口）、dump_all（所有窗口）、tap、events。
 * 0.2（问答 89、92）：swipe（滚动、拨滚轮用）、back、home、type（往有焦点的输入框里填字）、screenshot（自己截图）、
 * apps（手机上所有 App 的名字）；服务被停掉时断开旧连接；试常驻前台扛不扛得住息屏（问答 87：ColorOS 息屏后杀掉服务进程）。
 * 0.3（V0 中，问答 96～99）：看界面事件判断画面停稳（settle，代替实验端的连拍截图）；tap、swipe、back、home、open、type
 * 可以带 settle，做完顺带等停稳；dump 可以带 idle，先等界面空闲再读（像 uiautomator，但等不到也照样读）；
 * probe（做一个动作，接着连着看界面事件、控件树的指纹和小截图，量停稳判断准不准）；windows（屏幕上的窗口：键盘在哪、
 * 前台是哪个 App）；open（打开 App，不经过 adb）；events 能列出最近的事件；type 可以等输入框拿到焦点。
 * 0.4（问答 101）：在 16 上量出来只看界面事件判停稳会判早（能停稳的 19 次里判早了 10 次：切页面的动画、图片加载时没有事件），
 * settle 默认改成在手机上连着截小图比（how: pixels，和实验端 ADB 的连拍截图一个道理，截图快得多），停稳后把那一帧直接回给电脑；
 * 看事件的留着（how: events）。读树不再递归（微博热搜嵌几百层，8MB 的栈也爆了，V0 崩了）。
 * 0.5（问答 119～122：L0 技能引擎跑在 V0 上，调研/14 第三节）：在手机上按条件找控件、等控件出现、对控件发点击（读屏开着时
 * 按坐标点不开，问答 116）和滚动（find、wait、click、scroll，条件的写法见 Selector）；当前是哪个 App 的哪个界面、最近用过的 App
 * （current）；存一份快照（snapshot：控件树、所有窗口、截图、App 版本，勘察页面用）；系统动作和状态（global、media、volume、
 * ringer、torch、battery、storage、info、clock、network、setting、kill_bg、intent，见 Sys）；type 可以按条件指定输入框。
 * 0.5.1（问答 155）：正式基线走 V0 时在微博上崩过一次（读出的树太大，回复时内存爆了）。读树设上限、跳过套圈（TreeDumper），
 * 回复拼不出来时只回错误（CommandServer）。
 * 0.6（问答 172）：整个转成 Kotlin，命令和回话一个不改（转之前存了底子，experiments/v0/replies.py 逐条比）。
 * 0.6.1（问答 174）：记日志（docs/architecture/logging.md，写日志的是 core 的 RunLog）：服务起停、崩溃、心跳；log 命令查日志；
 * 数据文件从 App 自己的目录读（files/data，电脑上 experiments/v0/push_data.py 推），data 命令看版本、推完重新读；
 * 活动窗口的根要不到时到窗口列表里找（root_from: windows），还读不到就在回话里带上活动窗口的标题（active_window）；
 * 关联启动框（问答 166 授权的）在手机上自己点「30天内允许」、再开一次（AppStartGuard），current 回最近一次。
 * 0.10（项目计划 11/7～11/9）：语音（Voice）：悬浮按钮、系统的无障碍按钮叫醒，听写（云上的实时版、手机上的 SenseVoice），
 * 系统 TTS 念结果，说「停」能打断；voice 命令。悬浮按钮盖在所有 App 上面：截图、自己发手势之前先藏起来（看不见、不接触摸），
 * 读所有窗口时不读它。
 * 命令由 CommandServer 从手机本机的 8765 端口收，电脑这边是 agent/v0.py。
 */
class V0Service : AccessibilityService() {
    private var server: CommandServer? = null
    private var token: String? = null

    /** 手机上的 L0 和会话层（10/29～10/31 搬进来的）。 */
    internal val l0 by lazy { L0Host(this) }

    /** 语音（11/7～11/9）：服务连上以后才有。 */
    @Volatile
    internal var voice: Voice? = null
    private var a11yButton: AccessibilityButtonController.AccessibilityButtonCallback? = null

    /** dsh-Go style system-level Control Capsule + SafetyGate 3-button confirmation card. */
    @Volatile
    internal var controlOverlay: SystemControlOverlay? = null
    private val screenOffReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) {
            if (intent?.action == Intent.ACTION_SCREEN_OFF) {
                l0.stopActive()
            }
        }
    }

    /** L0 在手机里直接调命令（LocalPhone）：补上口令，和电脑发来的走同一个入口。 */
    internal fun local(req: JSONObject): JSONObject = command(req.put("token", token))

    /** 屏幕的宽、高（像素，跟着横竖屏）。 */
    internal fun screenSize(): Pair<Int, Int> = screenBounds().let { it.width() to it.height() }

    // 截图的回调在这个线程上跑（不占主线程，读命令的线程在等它）
    private val shots: ExecutorService = Executors.newSingleThreadExecutor()

    // 界面事件：最近收到的记在这里，settle 拿它判断画面停稳（V0 中）
    private val events by lazy { Events(packageName) }
    private val probe by lazy { Probe(this, events, shots) }

    // 上一次要截图的时刻（uptimeMillis）：系统限制无障碍服务截图至少隔 333 毫秒，capture 自己等够
    private var lastShotAt = -10_000L

    // 常驻前台成没成（startForeground 在 Android 12 起后台调可能被拒），ping 里报给电脑
    @Volatile
    private var foreground = false

    @Volatile
    private var foregroundError = ""
    private val startedAt = SystemClock.elapsedRealtime()

    // 当前界面（0.5）：窗口切换的事件里，类名是这个包的 Activity 的，记下包名和类名；最近用过的 App（新的在前，不重复）
    private val currentLock = Any()
    private var curPackage = ""
    private var curActivity = ""
    private var curWindowClass = ""
    private var curAt = 0L
    private val recentPackages = LinkedList<String>()
    private val isActivity = ConcurrentHashMap<String, Boolean>()
    private var torchCallback: CameraManager.TorchCallback? = null

    // 日志（问答 174）：服务起停、崩溃、心跳；起不来也不耽误服务
    private var serviceLog: ServiceLog? = null

    // 关联启动框（问答 166 授权的）：V0 打开别的 App 时 ColorOS 问一句，点「30天内允许」再开一次
    private val appStart by lazy { AppStartGuard(this, getString(R.string.app_name)) }

    private var taskEvents = 0
    // In the companion build the service should only observe windows during
    // an authorized action, never while the user reads their own conversation.
    internal fun observingTask(active: Boolean) {
        if (!packageName.endsWith(".zivora")) return
        val info = serviceInfo ?: return
        info.eventTypes = if (active) taskEvents else 0
        serviceInfo = info
    }

    override fun onServiceConnected() {
        taskEvents = serviceInfo.eventTypes
        observingTask(false)
        instance = this
        ensureBundledL0Data()
        token = newToken()
        server = CommandServer(this, PORT).also { it.start() }
        serviceLog = runCatching { ServiceLog.get(this).also { it.start() } }
            .onFailure { Log.w(TAG, "run log: $it") }.getOrNull()
        goForeground()
        controlOverlay = SystemControlOverlay(
            service = this,
            onOrbTap = { voice?.wake("float_orb") },
            onStopRequested = { l0.stopActive() },
        )
        runCatching { registerReceiver(screenOffReceiver, IntentFilter(Intent.ACTION_SCREEN_OFF)) }
        l0.loadL1Async()   // 自训 L1 的模型几百 MB，读要几秒：服务一起来就在后台读（问答 179）
        startVoice()
        // 手电筒开没开：系统登记以后马上回一次现在的状态，以后每变一次回一次（Sys.TORCH）
        val cb = object : CameraManager.TorchCallback() {
            override fun onTorchModeChanged(cameraId: String, enabled: Boolean) {
                Sys.TORCH[cameraId] = enabled
            }
        }
        torchCallback = cb
        try {
            getSystemService(CameraManager::class.java)!!.registerTorchCallback(cb, null)
        } catch (e: RuntimeException) {
            Log.w(TAG, "torch callback: $e")
        }
        Log.i(TAG, "service connected, foreground=$foreground")
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent) {
        events.add(event)
        appStart.onEvent(event)
        if (event.eventType == AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED) {
            trackWindow(event)
        }
    }

    /** 窗口切换：类名是 Activity 的（问 PackageManager，结果记下来不再问），就是换了界面（和 GKD 认 Activity 的办法一样）。 */
    @Suppress("DEPRECATION")   // getActivityInfo(…, int)：安卓 13 起有带 ComponentInfoFlags 的写法，这里只问在不在
    private fun trackWindow(e: AccessibilityEvent) {
        val p = e.packageName
        val c = e.className
        if (p == null || c == null) {
            return
        }
        val pkg = p.toString()
        val cls = c.toString()
        val key = "$pkg/$cls"
        val act = isActivity[key] ?: run {
            val found = try {
                packageManager.getActivityInfo(ComponentName(pkg, cls), 0)
                true
            } catch (ex: PackageManager.NameNotFoundException) {
                false
            } catch (ex: RuntimeException) {
                false
            }
            isActivity[key] = found
            found
        }
        synchronized(currentLock) {
            curWindowClass = cls
            if (act) {
                curPackage = pkg
                curActivity = cls
                curAt = SystemClock.uptimeMillis()
                recentPackages.remove(pkg)
                recentPackages.addFirst(pkg)
                while (recentPackages.size > 12) {
                    recentPackages.removeLast()
                }
            }
        }
    }

    override fun onInterrupt() {
    }

    /**
     * 语音（11/7～11/9）：悬浮按钮、手机上的听写模型按设置起来；系统的无障碍按钮、无障碍快捷方式（音量键）指到 V0 时，
     * 按一下就是叫醒（设置 → 无障碍 → mobile use V0 → 快捷方式里选）。
     */
    private fun startVoice() {
        val v = runCatching { Voice(this).also { it.start() } }.onFailure { Log.w(TAG, "voice: $it") }.getOrNull() ?: return
        voice = v
        val cb = object : AccessibilityButtonController.AccessibilityButtonCallback() {
            override fun onClicked(controller: AccessibilityButtonController) {
                v.wake("a11y_button")
            }
        }
        runCatching { accessibilityButtonController.registerAccessibilityButtonCallback(cb) }
            .onSuccess { a11yButton = cb }.onFailure { Log.w(TAG, "a11y button: $it") }
    }

    private fun stopVoice() {
        a11yButton?.let { cb -> runCatching { accessibilityButtonController.unregisterAccessibilityButtonCallback(cb) } }
        a11yButton = null
        voice?.shutdown()
        voice = null
    }

    /** 系统解绑（用户关掉服务、uiautomator 连上来把它停下）时先把端口和当前的连接关掉，不等 onDestroy。 */
    /** 自动解压 APK 内置的 full mobile-use l0data（6901句说法表 + 拼音 + 14 App YAML 技能 + models.json）到 files/data。 */
    private fun ensureBundledL0Data() {
        runCatching {
            val bundledVer = assets.open("mobileuse_data/version").bufferedReader().use { it.readText().trim() }
            val dstRoot = File(filesDir, "data")
            val curVer = File(dstRoot, "version").takeIf { it.exists() }?.readText()?.trim()
            if (curVer == bundledVer && File(dstRoot, "phrases.json").exists()) return
            copyAssetDir("mobileuse_data", dstRoot)
            Log.i(TAG, "Extracted bundled mobileuse_data version=$bundledVer")
        }.onFailure { Log.w(TAG, "ensureBundledL0Data: $it") }
    }

    private fun copyAssetDir(assetPath: String, dstDir: File) {
        val entries = assets.list(assetPath) ?: return
        if (entries.isEmpty()) {
            dstDir.parentFile?.mkdirs()
            assets.open(assetPath).use { input ->
                dstDir.outputStream().use { output -> input.copyTo(output) }
            }
        } else {
            dstDir.mkdirs()
            for (name in entries) {
                copyAssetDir("$assetPath/$name", File(dstDir, name))
            }
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        goForeground()
        return START_STICKY
    }

    override fun onTaskRemoved(rootIntent: Intent?) {
        // Keep AccessibilityService alive in foreground when the user swipes the main app away
        goForeground()
        super.onTaskRemoved(rootIntent)
    }

    override fun onUnbind(intent: Intent?): Boolean {
        runCatching { unregisterReceiver(screenOffReceiver) }
        controlOverlay?.destroyAll()
        controlOverlay = null
        stopVoice()
        server?.shutdown()
        serviceLog?.stop("unbind")
        return super.onUnbind(intent)
    }

    override fun onDestroy() {
        if (instance === this) instance = null
        runCatching { unregisterReceiver(screenOffReceiver) }
        controlOverlay?.destroyAll()
        controlOverlay = null
        stopVoice()
        server?.shutdown()
        serviceLog?.stop("destroy")
        val cb = torchCallback
        if (cb != null) {
            try {
                getSystemService(CameraManager::class.java)!!.unregisterTorchCallback(cb)
            } catch (ignored: RuntimeException) {
                // 服务正在停
            }
        }
        shots.shutdownNow()
        super.onDestroy()
    }

    /** 处理一条命令（在 CommandServer 的线程里调）。 */
    internal fun command(req: JSONObject): JSONObject {
        var out = JSONObject()
        val token = this.token
        if (token == null || token != req.optString("token")) {
            return out.put("ok", false).put("error", "token")
        }
        val cmd = req.optString("cmd")
        val screen = screenBounds()
        val t0 = SystemClock.elapsedRealtimeNanos()
        when (cmd) {
            "ping" -> out.put("ok", true).put("version", VERSION).put("sdk", Build.VERSION.SDK_INT)
                .put("width", screen.width()).put("height", screen.height())
                .put("foreground", foreground).put("foreground_error", foregroundError)
                .put("up_s", (SystemClock.elapsedRealtime() - startedAt) / 1000)
            "dump" -> {
                val idle = req.optJSONObject("idle")
                if (idle != null) {
                    out.put("idle", settle(idle))
                }
                val (root, from) = activeRoot()
                val xml = TreeDumper.dump(root, screen.width(), screen.height(), rotation())
                out.put("ok", root != null).put("xml", xml)
                describeRoot(from, out)
            }
            "dump_all" -> {
                val xml = TreeDumper.dumpAll(othersWindows(), screen.width(), screen.height(), rotation())
                out.put("ok", true).put("xml", xml)
            }
            "tap" -> {   // 长按也走这里：duration 给 600 左右
                out.put("ok", stroke(req.getInt("x"), req.getInt("y"), req.getInt("x"), req.getInt("y"),
                    req.optLong("duration", 50)))
                settleAfter(req, out)
            }
            "swipe" -> {   // 滚动、拨滚轮：从 (x1, y1) 划到 (x2, y2)，用 duration 毫秒
                out.put("ok", stroke(req.getInt("x1"), req.getInt("y1"), req.getInt("x2"), req.getInt("y2"),
                    req.optLong("duration", 300)))
                settleAfter(req, out)
            }
            "back" -> {
                out.put("ok", performGlobalAction(GLOBAL_ACTION_BACK))
                settleAfter(req, out)
            }
            "home" -> {
                out.put("ok", performGlobalAction(GLOBAL_ACTION_HOME))
                settleAfter(req, out)
            }
            "open" -> {   // 打开 App：component 是「包名/入口」，和 adb shell am start -n 一样
                val component = req.optString("component")
                val flags = Sys.flags(req)   // 0.6.1：clear_task（和 am start --activity-clear-task 一样，从主页重开）、clear_top
                appStart.arm { open(this, component, flags) }
                val error = open(this, component, flags)
                out.put("ok", error == null)
                if (error != null) {
                    out.put("error", error)
                }
                settleAfter(req, out)
            }
            "type" -> {
                type(req, out)
                settleAfter(req, out)
            }
            "find" -> {   // 按条件找控件（sel，见 Selector），回找到几个、前 limit 个（默认 20）
                val ns = nodes(req, screen)
                val hits = Selector.find(ns, req.optJSONObject("sel"), screen.width(), screen.height())
                out.put("ok", true).put("count", hits.size).put("total", ns.size)
                    .put("nodes", Selector.toJson(hits, req.optInt("limit", 20)))
            }
            "wait" -> waitFor(req, screen, out)
            "click" -> {
                click(req, screen, out)
                settleAfter(req, out)
            }
            "scroll" -> {
                scroll(req, screen, out)
                settleAfter(req, out)
            }
            "progress" -> {
                progress(req, screen, out)
                settleAfter(req, out)
            }
            "current" -> {
                current(out)
                out.put("ok", true)
            }
            "snapshot" -> snapshot(req, screen, out)
            "global" -> {   // 系统的全局动作：back、home、recents、notifications、quick_settings、lock_screen、screenshot……
                val id = globalAction(req.optString("name"))
                if (id < 0) {
                    out.put("ok", false).put("error", "不认得的全局动作：" + req.optString("name"))
                } else {
                    out.put("ok", performGlobalAction(id))
                    settleAfter(req, out)
                }
            }
            "media" -> out = Sys.media(this, req.optString("key", "state"))
            "volume" -> out = Sys.volume(this, req)
            "ringer" -> out = Sys.ringer(this, req)
            "torch" -> out = Sys.torch(this, req.optString("op", "get"))
            "battery" -> out = Sys.battery(this)
            "storage" -> out = Sys.storage(this)
            "info" -> out = Sys.info()
            "clock" -> out = Sys.clock(req)
            "network" -> out = Sys.network(this)
            "setting" -> out = Sys.setting(this, req.optString("ns", "system"), req.optString("key"))
            "kill_bg" -> out = Sys.killBackground(this, req.optString("package"))
            "intent" -> {
                appStart.arm { Sys.intent(this, req) }
                out = Sys.intent(this, req)
                settleAfter(req, out)
            }
            "settle" -> out.put("ok", true).put("settle", settle(req))   // 等画面停稳：min_ms、quiet_ms、timeout_ms、ignore（不看哪几个包的事件）
            "probe" -> out = probe.run(req)
            "drag" -> {   // 0.6.1：按住、沿着几个点慢慢挪、停一下再松手（拨滚轮，代替 adb 的 input motionevent）
                drag(req, out)
                settleAfter(req, out)
            }
            "screen" -> out = Sys.screen(this)
            "close_app" -> closeApp(req, screen, out)
            "alarm" -> out = Sys.nextAlarm(this)
            "log" -> out = serviceLog?.command(req) ?: JSONObject().put("ok", false).put("error", "日志没起来")
            "data" -> {
                out = serviceLog?.dataCommand(req) ?: JSONObject().put("ok", false).put("error", "日志没起来")
                if (req.optString("op") == "reload") l0.reload()   // L0 的说法表、技能也换上新的
            }
            // 10/29～10/31：L0 和会话层搬进手机（L0Host）。say 说一句话，parse 说法表逐句认，l0 看数据读上没有
            "say" -> out = l0.say(req)
            "parse" -> out = l0.parse(req)
            "l0" -> out = l0.status()
            "l1" -> out = l0.l1Command(req)   // 11/1～11/2：自训 L1 搬进手机（问答 179）
            // 11/3～11/6：L2 循环搬进手机。turn 取交给 L2 的那一次的结果；keys 设模型的 key；l2 看状态、逐句对照
            "turn" -> out = l0.turn(req)
            "keys" -> out = l0.keys(req)
            "l2" -> out = l0.l2(req)
            "media_sessions" -> out = Sys.mediaSessions(this)
            "voice" -> out = voice?.command(req) ?: JSONObject().put("ok", false).put("error", "语音没起来")   // 11/7～11/9
            "calendar" -> out = Sys.calendar(this, req)
            "windows" -> out.put("ok", true).put("windows", windowList())
            "screenshot" -> screenshot(req.optInt("max_side", 0), req.optString("format", "png"), req.optInt("quality", 90), out)
            "apps" -> {
                val apps = JSONArray()
                for (row in Apps.launcher(this)) {
                    apps.put(JSONArray().put(row[0]).put(row[1]).put(row[2]))
                }
                out.put("ok", true).put("apps", apps)
            }
            "events" -> {   // 最近一次事件的时间、类型、总数；给了 since（uptimeMillis）再列出那以后的事件
                val e = events.describe(req.optLong("since", -1), req.optInt("limit", 500))
                out.put("ok", true)
                val keys = e.keys()
                while (keys.hasNext()) {
                    val k = keys.next()
                    out.put(k, e.get(k))
                }
            }
            else -> out.put("ok", false).put("error", "unknown cmd: $cmd")
        }
        return out.put("ms", (SystemClock.elapsedRealtimeNanos() - t0) / 1e6)
    }

    /**
     * 按截图等画面停稳（0.4，问答 101）：先等 min_ms（默认 200），再连着截图（两张至少隔 340 毫秒），相邻两张缩小、
     * 转灰度以后几乎一样（亮度差超过 16 的像素不到 tol，默认 0.003，和实验端 agent/device.py 的 same_screen 一样）就算停稳；
     * 到 timeout_ms（默认 2000）还在变就不等了。回停稳了没有、等了多久、截了几张、最后两张差多少；
     * shot 不为 false 时把最后那一帧缩到长边 max_side（默认 1024）、JPEG（quality 默认 90）一起回，电脑不用再截一次。
     */
    private fun settlePixels(s: JSONObject): JSONObject {
        val start = SystemClock.uptimeMillis()
        val timeout = s.optLong("timeout_ms", 2000)
        val tol = s.optDouble("tol", 0.003)
        val side = s.optInt("max_side", 1024)
        val wait = start + s.optLong("min_ms", 200) - SystemClock.uptimeMillis()
        if (wait > 0) {
            Thread.sleep(wait)
        }
        val error = intArrayOf(0)
        var prev = capture(side, error)
        var cur: Bitmap? = null
        var prevGray = if (prev == null) null else thumbGray(prev)
        var n = if (prev == null) 0 else 1
        var settled = false
        var last = -1.0
        while (prev != null) {
            val next = capture(side, error) ?: break
            cur = next
            n++
            val g = thumbGray(next)
            last = diffRatio(prevGray, g)
            if (last < tol) {
                settled = true
                break
            }
            if (SystemClock.uptimeMillis() - start >= timeout) {
                break
            }
            prev.recycle()
            prev = next
            prevGray = g
            cur = null
        }
        val out = JSONObject().put("how", "pixels").put("settled", settled)
            .put("waited_ms", SystemClock.uptimeMillis() - start).put("shots", n).put("last_ratio", last)
        val fin = cur ?: prev
        if (fin == null) {
            out.put("error", "截图失败").put("code", error[0])
        } else if (s.optBoolean("shot", true)) {
            val buf = ByteArrayOutputStream(1 shl 18)
            fin.compress(Bitmap.CompressFormat.JPEG, s.optInt("quality", 90), buf)
            out.put("format", "jpeg").put("width", fin.width).put("height", fin.height)
                .put("data", Base64.encodeToString(buf.toByteArray(), Base64.NO_WRAP))
        }
        if (prev != null && prev !== fin) {
            prev.recycle()
        }
        fin?.recycle()
        return out
    }

    /**
     * 截一张：等够和上一张的间隔（340 毫秒），缩到长边 maxSide（0 不缩），回软件位图；截不了回 null，错误码放进 error[0]
     * （系统的错误码；-2 是 5 秒没回来）。不让截图的页面（FLAG_SECURE）截出来那块是黑的。
     */
    fun capture(maxSide: Int, error: IntArray): Bitmap? = voice?.button?.concealed { captureRaw(maxSide, error) } ?: captureRaw(maxSide, error)

    private fun captureRaw(maxSide: Int, error: IntArray): Bitmap? {
        val wait = lastShotAt + 340 - SystemClock.uptimeMillis()
        if (wait > 0) {
            Thread.sleep(wait)
        }
        lastShotAt = SystemClock.uptimeMillis()
        val done = CountDownLatch(1)
        val shot = arrayOfNulls<Bitmap>(1)
        takeScreenshot(Display.DEFAULT_DISPLAY, shots, object : TakeScreenshotCallback {
            override fun onSuccess(result: ScreenshotResult) {
                val buffer = result.hardwareBuffer
                val hw = Bitmap.wrapHardwareBuffer(buffer, result.colorSpace)
                if (hw != null) {
                    val soft = hw.copy(Bitmap.Config.ARGB_8888, false)
                    hw.recycle()
                    if (soft != null) {
                        shot[0] = scale(soft, maxSide)
                    }
                }
                buffer.close()
                done.countDown()
            }

            override fun onFailure(errorCode: Int) {
                error[0] = errorCode
                done.countDown()
            }
        })
        if (!done.await(5, TimeUnit.SECONDS)) {
            error[0] = -2
            return null
        }
        return shot[0]
    }

    /** 动作做成了、请求里带了 settle，就顺带等画面停稳，结果放进回复的 settle。 */
    private fun settleAfter(req: JSONObject, out: JSONObject) {
        val s = req.optJSONObject("settle")
        if (s != null && out.optBoolean("ok")) {
            out.put("settle", settle(s))
        }
    }

    /**
     * 照参数等画面停稳。how 默认 pixels（0.4 起，见 settlePixels）；how 为 events 时看界面事件（见 Events.settle）：
     * min_ms 默认 0，quiet_ms 默认 300，timeout_ms 默认 2000，ignore 是不看的包名；
     * from_now 默认 true（做完动作以后等），dump 的 idle 由电脑传 false（从最近一个事件算）。
     */
    private fun settle(s: JSONObject): JSONObject {
        if ("events" != s.optString("how", "pixels")) {
            return settlePixels(s)
        }
        val ignore = HashSet<String>()
        val ig = s.optJSONArray("ignore")
        if (ig != null) {
            for (i in 0 until ig.length()) {
                ignore.add(ig.optString(i))
            }
        }
        return events.settle(s.optLong("min_ms", 0), s.optLong("quiet_ms", 300), s.optLong("timeout_ms", 2000),
            s.optBoolean("from_now", true), ignore)
    }

    /**
     * 屏幕上的窗口，从底下一层到最上一层：类型（1 应用、2 输入法、3 系统、4 无障碍浮层、5 分屏分隔条）、层、范围、
     * 是不是活动窗口（用户正在用的）、有没有焦点、根控件的包名、标题。实验端用它找键盘的上沿、看前台是哪个 App，
     * 比 adb shell dumpsys window 快。
     */
    private fun windowList(): JSONArray {
        val list = JSONArray()
        val r = Rect()
        for (w in othersWindows().sortedBy { it.layer }) {
            w.getBoundsInScreen(r)
            val pkg = w.root?.packageName
            list.put(JSONObject().put("type", w.type).put("layer", w.layer)
                .put("bounds", JSONArray().put(r.left).put(r.top).put(r.right).put(r.bottom))
                .put("active", w.isActive).put("focused", w.isFocused)
                .put("package", pkg?.toString() ?: "")
                .put("title", w.title?.toString() ?: ""))
        }
        return list
    }

    /**
     * 拖（0.6.1，代替实验端 agent/device.py 的 _drag：adb input motionevent 按下、分几步挪、停 0.3 秒再松手）：
     * points 是 [[x, y], ...] 至少两个点，按下以后沿着它们用 move_ms 毫秒挪过去，在终点停 hold_ms 毫秒（默认 300）再松手：
     * 松手时速度是 0，滚轮不会甩出去（swipe 是匀速划过去，松手那一下会甩）。两段手势用 continueStroke 接上，手指中间不抬。
     */
    private fun drag(req: JSONObject, out: JSONObject) {
        val pts = req.optJSONArray("points")
        if (pts == null || pts.length() < 2) {
            out.put("ok", false).put("error", "points 至少要两个点")
            return
        }
        val path = Path()
        for (i in 0 until pts.length()) {
            val p = pts.getJSONArray(i)
            val x = p.getDouble(0).toFloat()
            val y = p.getDouble(1).toFloat()
            if (i == 0) path.moveTo(x, y) else path.lineTo(x, y)
        }
        val last = pts.getJSONArray(pts.length() - 1)
        val moveMs = Math.max(1L, req.optLong("move_ms", 400))
        val holdMs = Math.max(1L, req.optLong("hold_ms", 300))
        val move = GestureDescription.StrokeDescription(path, 0, moveMs, true)
        val hold = Path().apply {
            moveTo(last.getDouble(0).toFloat(), last.getDouble(1).toFloat())
            lineTo(last.getDouble(0).toFloat(), last.getDouble(1).toFloat())
        }
        val ok1 = gesture(GestureDescription.Builder().addStroke(move).build(), moveMs)
        val ok2 = ok1 && gesture(GestureDescription.Builder().addStroke(move.continueStroke(hold, 0, holdMs, false)).build(), holdMs)
        out.put("ok", ok2)
        if (!ok2) {
            out.put("error", if (ok1) "停住那一段没做成" else "挪的那一段没做成")
        }
    }

    /**
     * 关掉一个 App（0.6.1，代替 adb 的 am force-stop：普通 App 没有强停别人的权限，系统给的「清后台」又杀不掉带后台服务的，
     * 比如在放书的番茄畅听）：照人自己关 App 的做法，打开最近任务，按 App 的名字（卡片的描述）找到卡片往上划掉，核对卡片没了，
     * 回桌面。package 是包名（名字照桌面上的取），也可以直接给 label。最近任务里没有它（本来就没开着）回 ok: false、running: false。
     */
    private fun closeApp(req: JSONObject, screen: Rect, out: JSONObject) {
        val pkg = req.optString("package")
        val label = req.optString("label").ifEmpty {
            try {
                packageManager.getApplicationLabel(packageManager.getApplicationInfo(pkg, 0)).toString()
            } catch (e: PackageManager.NameNotFoundException) {
                ""
            }
        }
        if (label.isEmpty()) {
            out.put("ok", false).put("error", "不知道这个 App 叫什么：$pkg")
            return
        }
        performGlobalAction(GLOBAL_ACTION_RECENTS)
        val card = JSONObject().put("text", label).put("cls", "FrameLayout").put("clickable", true)
        val f = poll(JSONObject(), screen, card, 2000, false)
        if (f.hits.isEmpty()) {
            performGlobalAction(GLOBAL_ACTION_HOME)
            out.put("ok", false).put("running", false).put("error", "最近任务里没有「$label」")
            return
        }
        val n = f.hits[0]
        stroke(n.cx(), n.cy(), n.cx(), Math.max(1, screen.height() / 40), 220)
        val gone = poll(JSONObject(), screen, card, 1500, true).hits.isEmpty()
        performGlobalAction(GLOBAL_ACTION_HOME)
        out.put("ok", gone).put("label", label)
        if (!gone) {
            out.put("error", "划了一下，卡片还在")
        }
    }

    /** 发一个手势，等系统说做完了（最多 duration + 3 秒）。 */
    private fun gesture(g: GestureDescription, duration: Long): Boolean = voice?.button?.concealed { gestureRaw(g, duration) } ?: gestureRaw(g, duration)

    private fun gestureRaw(g: GestureDescription, duration: Long): Boolean {
        val done = CountDownLatch(1)
        val ok = booleanArrayOf(false)
        val sent = dispatchGesture(g, object : GestureResultCallback() {
            override fun onCompleted(description: GestureDescription?) {
                ok[0] = true
                done.countDown()
            }

            override fun onCancelled(description: GestureDescription?) {
                done.countDown()
            }
        }, null)
        return sent && done.await(duration + 3000, TimeUnit.MILLISECONDS) && ok[0]
    }

    /** 一笔手势：从 (x1, y1) 到 (x2, y2)（起点终点一样就是按一下），用 duration 毫秒；等系统说做完了才返回，最多等 duration + 3 秒。 */
    private fun stroke(x1: Int, y1: Int, x2: Int, y2: Int, duration: Long): Boolean =
        voice?.button?.concealed { strokeRaw(x1, y1, x2, y2, duration) } ?: strokeRaw(x1, y1, x2, y2, duration)

    private fun strokeRaw(x1: Int, y1: Int, x2: Int, y2: Int, duration: Long): Boolean {
        val path = Path()
        path.moveTo(x1.toFloat(), y1.toFloat())
        if (x2 != x1 || y2 != y1) {
            path.lineTo(x2.toFloat(), y2.toFloat())
        }
        val gesture = GestureDescription.Builder()
            .addStroke(GestureDescription.StrokeDescription(path, 0, Math.max(1L, duration)))
            .build()
        val done = CountDownLatch(1)
        val ok = booleanArrayOf(false)
        val sent = dispatchGesture(gesture, object : GestureResultCallback() {
            override fun onCompleted(description: GestureDescription?) {
                ok[0] = true
                done.countDown()
            }

            override fun onCancelled(description: GestureDescription?) {
                done.countDown()
            }
        }, null)
        return sent && done.await(duration + 3000, TimeUnit.MILLISECONDS) && ok[0]
    }

    /**
     * 往有输入焦点的输入框里填字，替换原有的（和实验端的 type 一样）；enter 为 true 时再按输入法的确认键（搜索、发送那个）。
     * 先用 ACTION_SET_TEXT；不认它的输入框（有的自绘、网页里的）退回剪贴板粘贴：先全选再粘贴。
     * 不用输入法、不模拟按键，所以不会被百度输入法当拼音截走（实验端为此装了 ADBKeyboard，问答 33）。
     * wait_ms 大于 0 时，输入框还没拿到焦点就每 0.1 秒再找一次，最多等这么久（刚点了搜索框，搜索页还在打开）。
     * 0.5：给了 sel（条件，见 Selector）就往找到的那一个输入框里填（只找到一个才填），先让它拿到焦点，不用先点它。
     */
    private fun type(req: JSONObject, out: JSONObject) {
        val text = req.optString("text")
        val enter = req.optBoolean("enter", false)
        val waitMs = req.optLong("wait_ms", 0)
        val node: AccessibilityNodeInfo?
        val sel = req.optJSONObject("sel")
        val until = SystemClock.uptimeMillis() + waitMs
        if (sel != null) {
            val screen = screenBounds()
            var hits = Selector.find(nodes(req, screen), sel, screen.width(), screen.height())
            while (hits.isEmpty() && SystemClock.uptimeMillis() < until) {
                Thread.sleep(100)
                hits = Selector.find(nodes(req, screen), sel, screen.width(), screen.height())
            }
            if (hits.size != 1) {
                out.put("ok", false).put("error", if (hits.isEmpty()) "没找到这个输入框" else "找到不止一个输入框")
                    .put("count", hits.size)
                return
            }
            node = hits[0].info
            if (!node.isFocused) {
                node.performAction(AccessibilityNodeInfo.ACTION_FOCUS)
            }
        } else {
            var focus = findFocus(AccessibilityNodeInfo.FOCUS_INPUT)
            while (focus == null && SystemClock.uptimeMillis() < until) {
                Thread.sleep(100)
                focus = findFocus(AccessibilityNodeInfo.FOCUS_INPUT)
            }
            node = focus
        }
        if (node == null) {
            out.put("ok", false).put("error", "没有有焦点的输入框")
            return
        }
        val args = Bundle()
        args.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, text)
        var ok = node.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args)
        var how = "set_text"
        if (!ok) {
            getSystemService(ClipboardManager::class.java)!!.setPrimaryClip(ClipData.newPlainText("mobile use", text))
            val old: CharSequence? = if (node.isShowingHintText) null else node.text
            val range = Bundle()
            range.putInt(AccessibilityNodeInfo.ACTION_ARGUMENT_SELECTION_START_INT, 0)
            range.putInt(AccessibilityNodeInfo.ACTION_ARGUMENT_SELECTION_END_INT, old?.length ?: 0)
            node.performAction(AccessibilityNodeInfo.ACTION_SET_SELECTION, range)
            ok = node.performAction(AccessibilityNodeInfo.ACTION_PASTE)
            how = "paste"
        }
        out.put("ok", ok).put("how", how)
        if (ok && enter) {
            out.put("enter", node.performAction(AccessibilityAction.ACTION_IME_ENTER.id))
        }
    }

    /**
     * 自己截一张图（Android 11 起的 takeScreenshot，不用 adb screencap）。max_side 大于 0 时在手机上先缩小（给模型的图长边是 1024），
     * 省下编码和传输；format 是 png 或 jpeg。系统限制截图的间隔（太密会报错），不让截图的页面（FLAG_SECURE）也会报错，错误码原样回给电脑。
     */
    private fun screenshot(maxSide: Int, format: String, quality: Int, out: JSONObject) {
        val error = intArrayOf(-1)
        val t0 = SystemClock.elapsedRealtime()
        val bmp = capture(maxSide, error)   // 0.4：等够和上一张的间隔再截，不再被系统拒
        if (bmp == null) {
            out.put("ok", false).put("error", if (error[0] == -2) "截图 5 秒没回来" else "截图失败").put("code", error[0])
            return
        }
        val t1 = SystemClock.elapsedRealtime()
        val jpeg = "jpeg" == format || "jpg" == format
        val buf = ByteArrayOutputStream(1 shl 20)
        bmp.compress(if (jpeg) Bitmap.CompressFormat.JPEG else Bitmap.CompressFormat.PNG, quality, buf)
        val t2 = SystemClock.elapsedRealtime()
        out.put("ok", true).put("format", if (jpeg) "jpeg" else "png").put("width", bmp.width).put("height", bmp.height)
            .put("capture_ms", t1 - t0).put("encode_ms", t2 - t1).put("bytes", buf.size())
            .put("data", Base64.encodeToString(buf.toByteArray(), Base64.NO_WRAP))
        bmp.recycle()
    }

    /**
     * 常驻前台：通知栏挂一条「正在运行」（问答 87：ColorOS 只在亮屏时把无障碍服务当前台，息屏后降成缓存进程、冻住，
     * 被后台清理杀掉，设置里还显示开着）。成没成、被拒的原因记下来，ping 里报给电脑；息屏扛不扛得住要在手机上实测。
     */
    /** 听的时候前台服务带上「麦克风」这一类（安卓 14 起后台录音要这样），不听了去掉。 */
    internal fun micForeground(on: Boolean) {
        if (Build.VERSION.SDK_INT < 34 || micFg == on) return
        micFg = on
        goForeground()
    }

    @Volatile
    private var micFg = false

    private fun goForeground() {
        try {
            val nm = getSystemService(NotificationManager::class.java)!!
            nm.createNotificationChannel(NotificationChannel(CHANNEL, getString(R.string.channel_name),
                NotificationManager.IMPORTANCE_LOW))
            val n = Notification.Builder(this, CHANNEL)
                .setSmallIcon(android.R.drawable.ic_menu_view)
                .setContentTitle(getString(R.string.notify_title))
                .setContentText(getString(R.string.notify_text))
                .setOngoing(true)
                .build()
            if (Build.VERSION.SDK_INT >= 34) {
                val mic = if (micFg && checkSelfPermission(android.Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
                    ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE
                } else 0
                try {
                    startForeground(1, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE or mic)
                } catch (e: RuntimeException) {   // 后台不让带麦克风（没有看得见的窗口时）：照旧只挂 specialUse，录音那边会发现听不到
                    if (mic == 0) throw e
                    foregroundError = "mic: $e"
                    startForeground(1, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
                }
            } else {
                startForeground(1, n)
            }
            foreground = true
        } catch (e: RuntimeException) {
            foregroundError = e.toString()
            Log.w(TAG, "startForeground: $e")
        }
    }

    // ---------------------------------------------------------------- 0.5：按条件找控件、等、点、滚，当前界面，快照

    /** 要在哪些窗口里找：默认活动窗口（和 dump 一样）；windows 为 all 时所有窗口，从底下一层到最上一层（和 dump_all 一样）。 */
    private fun nodes(req: JSONObject, screen: Rect): List<Selector.N> {
        val roots = ArrayList<AccessibilityNodeInfo?>()
        if ("all" == req.optString("windows")) {
            for (w in othersWindows().sortedBy { it.layer }) {
                roots.add(w.root)
            }
        } else {
            roots.add(activeRoot().first)
        }
        return Selector.flatten(roots, screen.width(), screen.height())
    }

    /** 一次找的结果：摊平的所有控件（往上找能点的外层要用）、找到的、等了多久。 */
    private class Found(val all: List<Selector.N>, val hits: List<Selector.N>, val waited: Long)

    /** 每 interval_ms（默认 100）找一次，找到 sel（gone 为 true 时是等它没了）就回，最多等 timeout_ms。 */
    private fun poll(req: JSONObject, screen: Rect, sel: JSONObject?, timeoutMs: Long, gone: Boolean): Found {
        val start = SystemClock.uptimeMillis()
        val interval = Math.max(20L, req.optLong("interval_ms", 100))
        while (true) {
            val all = nodes(req, screen)
            val hits = Selector.find(all, sel, screen.width(), screen.height())
            val now = SystemClock.uptimeMillis()
            if (gone == hits.isEmpty() || now - start >= timeoutMs) {
                return Found(all, hits, now - start)
            }
            Thread.sleep(interval)
        }
    }

    private fun waitFor(req: JSONObject, screen: Rect, out: JSONObject) {
        val gone = req.optBoolean("gone", false)
        val f = poll(req, screen, req.optJSONObject("sel"), req.optLong("timeout_ms", 1500), gone)
        out.put("ok", gone == f.hits.isEmpty()).put("count", f.hits.size).put("waited_ms", f.waited)
            .put("nodes", Selector.toJson(f.hits, req.optInt("limit", 5)))
    }

    /**
     * 对控件发点击（问答 116：读屏开着时按坐标点不开，要直接对控件发点击）。先等 sel 出现（timeout_ms，默认 0 不等）；
     * 没写 index、又找到不止一个时不点（unique 默认 true），回找到的几个；给了 expect_bounds（电脑上过闸门时看的那个控件的范围）
     * 而找到的不在那儿，也不点。控件自己不能点的往上找能点的外层（Selector.clickTarget）。how：auto（默认，先发点击动作，
     * 系统说没做成再按坐标点它的中心）、action（只发动作）、tap（只按坐标）。long 为 true 是长按。
     */
    private fun click(req: JSONObject, screen: Rect, out: JSONObject) {
        val sel = req.optJSONObject("sel")
        val f = poll(req, screen, sel, req.optLong("timeout_ms", 0), false)
        val hits = f.hits
        out.put("waited_ms", f.waited).put("count", hits.size)
        if (hits.isEmpty()) {
            out.put("ok", false).put("error", "没找到")
            return
        }
        if ((sel == null || !sel.has("index")) && req.optBoolean("unique", true) && hits.size > 1) {
            out.put("ok", false).put("error", "找到不止一个").put("nodes", Selector.toJson(hits, 5))
            return
        }
        val n = hits[0]
        val eb = req.optJSONArray("expect_bounds")
        if (eb != null && (eb.optInt(0) != n.b.left || eb.optInt(1) != n.b.top || eb.optInt(2) != n.b.right ||
                eb.optInt(3) != n.b.bottom)) {
            out.put("ok", false).put("error", "位置变了").put("node", n.toJson())
            return
        }
        val target = Selector.clickTarget(f.all, n)
        val how = req.optString("how", "auto")
        val longClick = req.optBoolean("long", false)
        var ok = false
        var used = ""
        if (how != "tap") {
            ok = target.info.performAction(
                if (longClick) AccessibilityNodeInfo.ACTION_LONG_CLICK else AccessibilityNodeInfo.ACTION_CLICK)
            used = "action"
        }
        if (!ok && how != "action") {
            ok = stroke(n.cx(), n.cy(), n.cx(), n.cy(), if (longClick) 800L else 50L)
            used = "tap"
        }
        out.put("ok", ok).put("how", used).put("node", n.toJson()).put("target", target.toJson())
    }

    /**
     * 滚动：sel 找到的那个（没给就是这一页能滚动的里面积最大的），dir 是想看的内容在哪边（down、up、left、right，
     * 和动作格式里 scroll 的 direction 一样），times 次（默认 1，滚不动了就停）。先用方向明确的滚动动作，控件不认再用前进、后退。
     */
    private fun scroll(req: JSONObject, screen: Rect, out: JSONObject) {
        val all = nodes(req, screen)
        val sel = req.optJSONObject("sel")
        val n = if (sel != null) {
            Selector.find(all, sel, screen.width(), screen.height()).firstOrNull()
        } else {
            Selector.largestScrollable(all)
        }
        if (n == null) {
            out.put("ok", false).put("error", "没有能滚动的")
            return
        }
        val dir = req.optString("dir", "down")
        val a = when (dir) {
            "up" -> AccessibilityAction.ACTION_SCROLL_UP
            "left" -> AccessibilityAction.ACTION_SCROLL_LEFT
            "right" -> AccessibilityAction.ACTION_SCROLL_RIGHT
            else -> AccessibilityAction.ACTION_SCROLL_DOWN
        }
        val fallback = if (dir == "up" || dir == "left") AccessibilityNodeInfo.ACTION_SCROLL_BACKWARD
        else AccessibilityNodeInfo.ACTION_SCROLL_FORWARD
        val times = Math.max(1, req.optInt("times", 1))
        var done = 0
        for (i in 0 until times) {
            val ok = if (n.info.actionList.contains(a)) n.info.performAction(a.id) else n.info.performAction(fallback)
            if (!ok) {
                break
            }
            done++
            if (i < times - 1) {
                Thread.sleep(req.optLong("gap_ms", 350))
            }
        }
        out.put("ok", done > 0).put("done", done).put("node", n.toJson())
    }

    /**
     * 拨滑块（亮度、音量、字体大小这类）：sel 找到的那一个（只找到一个才拨），value 是 0～1 的比例（按滑块自己的最小、最大值算），
     * 或者 raw 给滑块上的原值。用无障碍的「设进度」动作，不用拖；回拨之前、之后的值和范围。
     * 回话里的数照 Java 版的写法：min、max、before 是 float 放宽成 double 写的，after 是 float 装箱写的。
     */
    private fun progress(req: JSONObject, screen: Rect, out: JSONObject) {
        val hits = Selector.find(nodes(req, screen), req.optJSONObject("sel"), screen.width(), screen.height())
        if (hits.size != 1) {
            out.put("ok", false).put("error", if (hits.isEmpty()) "没找到这个滑块" else "找到不止一个").put("count", hits.size)
            return
        }
        val n = hits[0].info
        val r = n.rangeInfo
        if (r == null) {
            out.put("ok", false).put("error", "这个控件不是滑块（没有范围）")
            return
        }
        val min = r.min
        val max = r.max
        val before = r.current
        val v = if (req.has("raw")) req.optDouble("raw").toFloat()
        else min + (max - min) * Math.max(0.0, Math.min(1.0, req.optDouble("value"))).toFloat()
        val args = Bundle()
        args.putFloat(AccessibilityNodeInfo.ACTION_ARGUMENT_PROGRESS_VALUE, v)
        val ok = n.performAction(AccessibilityAction.ACTION_SET_PROGRESS.id, args)
        n.refresh()
        val after = n.rangeInfo
        out.put("ok", ok).put("min", min.toDouble()).put("max", max.toDouble()).put("before", before.toDouble())
            .put("after", after?.current ?: JSONObject.NULL).put("node", hits[0].toJson())
    }

    /** 当前界面：最近一次换到的 Activity（包名、类名、多久以前）、最近一次窗口切换的类名、活动窗口的包名、最近用过的 App。 */
    private fun current(out: JSONObject) {
        val active = activeRoot().first?.packageName
        // 界面事件没跟上时以活动窗口为准（0.7.1，问答 178）：番茄畅听在最近任务里被划掉、重开以后，V0 一条它的窗口事件也没收到，
        // current 一直停在桌面（系统的前台早就是番茄的播放页了）。活动窗口是 App 的窗口、包名和记下的不一样，就换成它
        // （这时不知道 Activity 的名字，回空，from 写 windows）。拉下的通知栏、权限框这类不是 App 窗口，照旧回记下的那个
        val win = try {
            windows.firstOrNull { it.isActive }
        } catch (e: RuntimeException) {
            null
        }
        val winPkg = if (win?.type == AccessibilityWindowInfo.TYPE_APPLICATION) win.root?.packageName?.toString().orEmpty() else ""
        synchronized(currentLock) {
            if (winPkg.isNotEmpty() && winPkg != curPackage) {
                curPackage = winPkg
                curActivity = ""
                curAt = SystemClock.uptimeMillis()
                recentPackages.remove(winPkg)
                recentPackages.addFirst(winPkg)
                out.put("from", "windows")
            }
            out.put("package", curPackage).put("activity", curActivity).put("window_class", curWindowClass)
                .put("since_ms", if (curAt == 0L) -1L else SystemClock.uptimeMillis() - curAt)
                .put("active_package", active?.toString() ?: "")
                .put("recent", JSONArray(recentPackages))
                .put("app_start", appStart.last ?: JSONObject.NULL)
        }
    }

    /** 快照（勘察页面用）：活动窗口和所有窗口的控件树、当前界面、App 版本、截图（shot 为 false 不截，max_side 默认 0 不缩）。 */
    private fun snapshot(req: JSONObject, screen: Rect, out: JSONObject) {
        val (root, from) = activeRoot()
        describeRoot(from, out)
        out.put("xml", TreeDumper.dump(root, screen.width(), screen.height(), rotation()))
            .put("xml_all", TreeDumper.dumpAll(othersWindows(), screen.width(), screen.height(), rotation()))
        current(out)
        val pkg = out.optString("active_package")
        try {
            @Suppress("DEPRECATION")
            out.put("version", packageManager.getPackageInfo(pkg, 0).versionName)
        } catch (e: PackageManager.NameNotFoundException) {
            out.put("version", "")
        } catch (e: RuntimeException) {
            out.put("version", "")
        }
        out.put("time_ms", System.currentTimeMillis())
        if (req.optBoolean("shot", true)) {
            val error = intArrayOf(-1)
            val bmp = capture(req.optInt("max_side", 0), error)
            if (bmp != null) {
                val buf = ByteArrayOutputStream(1 shl 20)
                bmp.compress(Bitmap.CompressFormat.JPEG, req.optInt("quality", 90), buf)
                out.put("shot", Base64.encodeToString(buf.toByteArray(), Base64.NO_WRAP))
                bmp.recycle()
            } else {
                out.put("shot_error", error[0])
            }
        }
        out.put("ok", root != null)
    }

    /** 所有窗口，去掉自己的悬浮按钮（11/7～11/9）。 */
    private fun othersWindows(): List<AccessibilityWindowInfo> = windows.filter { w ->
        !(w.type == AccessibilityWindowInfo.TYPE_ACCESSIBILITY_OVERLAY && w.root?.packageName == packageName)
    }

    /**
     * 活动窗口的根（0.6.1，问答 174）：先问系统要；要不到（窗口正在切、不让读的窗口）就到窗口列表里找标着「活动」的那个、
     * 再不行找有焦点的那个，拿它的根。回 (根, 从哪来：active / windows / none)。不退到底下别的窗口去读：
     * 系统权限框这类读不到的窗口挡在上面时，读底下的 App 会以为框不在、隔着框去点。
     */
    private fun activeRoot(): Pair<AccessibilityNodeInfo?, String> {
        rootInActiveWindow?.let { return it to "active" }
        val ws = try {
            windows
        } catch (e: RuntimeException) {
            emptyList()
        }
        val w = ws.firstOrNull { it.isActive } ?: ws.firstOrNull { it.isFocused }
        w?.root?.let { return it to "windows" }
        return null to "none"
    }

    /**
     * 根是从窗口列表里找来的，回话里记 root_from: windows；读不到时把活动窗口是什么写进 active_window
     * （类型、层、范围、标题：系统权限框的标题就是「允许“某 App”使用麦克风?」，技能拿它说清是谁要什么权限、交还）。
     */
    private fun describeRoot(from: String, out: JSONObject) {
        if (from == "windows") {
            out.put("root_from", "windows")
        } else if (from == "none") {
            val ws = try {
                windows
            } catch (e: RuntimeException) {
                emptyList()
            }
            val w = ws.firstOrNull { it.isActive } ?: ws.firstOrNull { it.isFocused }
            if (w != null) {
                val r = Rect()
                w.getBoundsInScreen(r)
                out.put("active_window", JSONObject().put("type", w.type).put("layer", w.layer)
                    .put("bounds", JSONArray().put(r.left).put(r.top).put(r.right).put(r.bottom))
                    .put("title", w.title?.toString() ?: ""))
            }
        }
    }

    /** 屏幕的像素大小（和 adb shell wm size 一样）。取不到窗口信息时退回去读 Display。 */
    @Suppress("DEPRECATION")
    private fun screenBounds(): Rect = try {
        getSystemService(WindowManager::class.java)!!.maximumWindowMetrics.bounds
    } catch (e: RuntimeException) {
        val m = DisplayMetrics()
        getSystemService(DisplayManager::class.java)!!.getDisplay(Display.DEFAULT_DISPLAY)!!.getRealMetrics(m)
        Rect(0, 0, m.widthPixels, m.heightPixels)
    }

    private fun rotation(): Int =
        getSystemService(DisplayManager::class.java)!!.getDisplay(Display.DEFAULT_DISPLAY)?.rotation ?: 0

    /** 随机口令，写进 App 自己的目录（files/token）：别的 App 读不到，电脑用 adb shell run-as com.mobileuse.v0 cat files/token 读。 */
    private fun newToken(): String {
        val b = ByteArray(16)
        SecureRandom().nextBytes(b)
        val sb = StringBuilder()
        for (x in b) {
            sb.append(String.format("%02x", x))
        }
        val t = sb.toString()
        try {
            openFileOutput("token", Context.MODE_PRIVATE).use { it.write(t.toByteArray(StandardCharsets.UTF_8)) }
        } catch (e: IOException) {
            Log.e(TAG, "write token: $e")
        }
        Log.i(TAG, "token written to " + File(filesDir, "token"))
        return t
    }

    companion object {
        /** 正在跑的服务（设置页改了语音的设置要通知它；服务没开是 null）。 */
        @Volatile
        internal var instance: V0Service? = null

        const val TAG = "MobileUseV0"
        const val PORT = 8765
        const val VERSION = "0.10.0"
        private const val CHANNEL = "v0"

        /**
         * 打开 App（和 adb shell am start -n 一样：只给入口、加 NEW_TASK，已经开着的就切到前台）。
         * 无障碍服务被系统绑着，可以从后台打开别的 App 的界面。成功回 null，不成回原因。
         */
        fun open(ctx: Context, component: String, flags: Int = 0): String? {
            val cn = ComponentName.unflattenFromString(component) ?: return "入口写得不对：$component"
            return try {
                ctx.startActivity(Intent().setComponent(cn).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or flags))
                null
            } catch (e: RuntimeException) {   // 找不到这个界面、没权限打开
                e.toString()
            }
        }

        private fun scale(b: Bitmap, maxSide: Int): Bitmap {
            val side = Math.max(b.width, b.height)
            if (maxSide <= 0 || side <= maxSide) {
                return b
            }
            val s = maxSide.toFloat() / side
            val small = Bitmap.createScaledBitmap(b, Math.round(b.width * s), Math.round(b.height * s), true)
            b.recycle()
            return small
        }

        /** 比画面用的小图：缩到长边 346（实验端 change_ratio 缩到八分之一，一加 15 上也是这么大），转灰度，每个像素一个字节。 */
        private fun thumbGray(b: Bitmap): ByteArray {
            val s = 346f / Math.max(b.width, b.height)
            val t = Bitmap.createScaledBitmap(b, Math.max(1, Math.round(b.width * s)),
                Math.max(1, Math.round(b.height * s)), true)
            val px = IntArray(t.width * t.height)
            t.getPixels(px, 0, t.width, 0, 0, t.width, t.height)
            if (t !== b) {
                t.recycle()
            }
            val g = ByteArray(px.size)
            for (i in px.indices) {
                val c = px[i]
                g[i] = ((((c shr 16) and 0xff) * 299 + ((c shr 8) and 0xff) * 587 + (c and 0xff) * 114) / 1000).toByte()
            }
            return g
        }

        /** 两张灰度小图之间亮度差超过 16 的像素占多少（0～1）；大小不一样算全变了。 */
        private fun diffRatio(a: ByteArray?, b: ByteArray?): Double {
            if (a == null || b == null || a.size != b.size) {
                return 1.0
            }
            var n = 0
            for (i in a.indices) {
                if (Math.abs((a[i].toInt() and 0xff) - (b[i].toInt() and 0xff)) > 16) {
                    n++
                }
            }
            return n.toDouble() / a.size
        }

        private fun globalAction(name: String): Int = when (name) {
            "back" -> AccessibilityService.GLOBAL_ACTION_BACK
            "home" -> AccessibilityService.GLOBAL_ACTION_HOME
            "recents" -> AccessibilityService.GLOBAL_ACTION_RECENTS
            "notifications" -> AccessibilityService.GLOBAL_ACTION_NOTIFICATIONS
            "quick_settings" -> AccessibilityService.GLOBAL_ACTION_QUICK_SETTINGS
            "power_dialog" -> AccessibilityService.GLOBAL_ACTION_POWER_DIALOG
            "split_screen" -> AccessibilityService.GLOBAL_ACTION_TOGGLE_SPLIT_SCREEN
            "lock_screen" -> AccessibilityService.GLOBAL_ACTION_LOCK_SCREEN
            "screenshot" -> AccessibilityService.GLOBAL_ACTION_TAKE_SCREENSHOT
            "dismiss_shade" -> if (Build.VERSION.SDK_INT >= 31) AccessibilityService.GLOBAL_ACTION_DISMISS_NOTIFICATION_SHADE else -1
            else -> -1
        }
    }
}
