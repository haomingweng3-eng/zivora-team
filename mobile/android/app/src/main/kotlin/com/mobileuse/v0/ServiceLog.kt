package com.mobileuse.v0

import com.phonework.grokbot.phone.PhoneWorkPrefs

import android.content.Context
import android.content.SharedPreferences
import android.os.Build
import android.util.Log
import com.mobileuse.core.data.DataDir
import com.mobileuse.core.log.Device
import com.mobileuse.core.log.Hop
import com.mobileuse.core.log.Input
import com.mobileuse.core.log.Outcome
import com.mobileuse.core.log.PrivateApps
import com.mobileuse.core.log.RunLog
import com.mobileuse.core.log.TestTag
import com.mobileuse.core.log.Ver
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.concurrent.Executors
import java.util.concurrent.ScheduledExecutorService
import java.util.concurrent.TimeUnit

/**
 * 服务的日志（问答 174；格式见 docs/architecture/logging.md，写日志的是 core 的 RunLog）。
 * 现在记的是事：服务起来（上次是不是好好停的）、停下、没接住的错；每分钟一次心跳。一次次操控等会话层搬进手机（10/29～10/31）再记。
 * 日志在 App 自己的 files/log 里；「不记原文的 App」清单读推过来的 files/data/privacy.json，没推过就用 core 里的底线清单。
 * 数据文件（files/data，电脑上 experiments/v0/push_data.py 推）也在这里管：data 命令看版本、推完让它重新读，记一件 data_update。
 * 日志出了错不能让服务起不来：起日志、记事都包在 runCatching 里。
 * 一个进程一份（get）：服务和设置页（SettingsActivity）用同一个 RunLog，免得两边同时写同一批文件。
 * 设置（日志上限、录音开关）在 settings 里，模型的 key 在 secrets 里（都是 App 自己的，别的 App 读不到；12 月加密）。
 */
internal class ServiceLog private constructor(private val ctx: Context) {
    val data = DataDir(File(ctx.filesDir, "data"))

    // 清单从哪来：data（推过来的）或 fallback（底线清单）。要在 log 之前声明：log 初始化时 privacy() 会改它
    private var privacySource = "fallback"
    val log = RunLog(File(ctx.filesDir, "log"), { Ver(appVersion(), data.version()) }, privacy())

    // 现在用着的数据文件的清单（data reload 时和新的比，记哪些文件变了）
    private var manifest = data.manifest()
    val settings: SharedPreferences = ctx.getSharedPreferences("settings", Context.MODE_PRIVATE)
    val secrets: SharedPreferences = ctx.getSharedPreferences("secrets", Context.MODE_PRIVATE)

    init {
        log.capBytes = capMb().toLong() shl 20
    }

    private var heartbeat: ScheduledExecutorService? = null

    @Volatile
    private var stopped = true

    /** 服务起来（每次服务连上都调；同一个进程里服务停了又起，接着用这一份）。 */
    @Synchronized
    fun start() {
        installCrashHandler(log)
        val rom = Sys.prop("persist.sys.oplus.ota_ver_display").ifEmpty { Build.DISPLAY }
        val installed = runCatching { ctx.packageManager.getPackageInfo(ctx.packageName, 0).lastUpdateTime }.getOrNull()
        log.serviceStart(Device(Build.MODEL, rom, Build.VERSION.SDK_INT), installed)
        stopped = false
        heartbeat?.shutdownNow()
        heartbeat = Executors.newSingleThreadScheduledExecutor { r -> Thread(r, "v0-alive").apply { isDaemon = true } }.also {
            it.scheduleWithFixedDelay({ runCatching { log.touchAlive() } }, 60, 60, TimeUnit.SECONDS)
        }
    }

    /** 停下（onUnbind 先到、onDestroy 后到，只记一次）。 */
    @Synchronized
    fun stop(why: String) {
        if (stopped) {
            return
        }
        stopped = true
        runCatching { log.serviceStop(why) }.onFailure { Log.w(V0Service.TAG, "log stop: $it") }
        heartbeat?.shutdownNow()
        heartbeat = null
    }

    // ---------------------------------------------------------------- 设置（设置页改，问答 174）

    fun capMb(): Int = settings.getInt("log_cap_mb", 300)

    fun setCapMb(mb: Int) {
        val old = capMb()
        if (old == mb) return
        settings.edit().putInt("log_cap_mb", mb).apply()
        log.capBytes = mb.toLong() shl 20
        log.event("settings", { it.copy(key = "log_cap_mb", from = old.toString(), to = mb.toString()) })
        log.trim()
    }

    fun recordAudio(): Boolean = settings.getBoolean("record_audio", false)

    fun setRecordAudio(on: Boolean) {
        if (recordAudio() == on) return
        settings.edit().putBoolean("record_audio", on).apply()
        log.event("settings", { it.copy(key = "record_audio", from = (!on).toString(), to = on.toString()) })
    }

    /** 语音的几项设置（11/7～11/9，Voice 读）：voice_engine、voice_button、voice_barge_in、voice_silence_ms。改了记一件 settings。 */
    fun setVoice(key: String, value: Any) {
        val old = settings.all[key]
        if (old == value) return
        val e = settings.edit()
        when (value) {
            is Boolean -> e.putBoolean(key, value)
            is Int -> e.putInt(key, value)
            else -> e.putString(key, value.toString())
        }
        e.commit()
        log.event("settings", { it.copy(key = key, from = old?.toString(), to = value.toString()) })
    }

    fun hasKey(name: String): Boolean = getKey(name) != null

    /** 模型的 key（L2 调模型用，11/3～11/6）；没设回 null。 */
    fun getKey(name: String): String? = PhoneWorkPrefs.readSecret(secrets, name).ifEmpty { null }

    /** 存一个模型的 key；日志只记「设了」「清了」，值不进日志（docs/architecture/logging.md 第三节）。 */
    fun setKey(name: String, value: String) {
        val v = value.trim()
        val had = hasKey(name)
        PhoneWorkPrefs.putSecret(secrets, name, v)
        log.event("settings", { it.copy(key = name, from = if (had) "set" else null, to = if (v.isEmpty()) "cleared" else "set") })
    }

    /**
     * log 命令（电脑上查日志用）：op 为 status（目录、多大、有哪几天、最后一次操控）；test_turn 记一条测试用的操控
     * （text 是那句话，run、case 是测试的标记），回它的 id，拉回电脑核对格式、看写没写上。
     */
    fun command(req: JSONObject): JSONObject = when (req.optString("op", "status")) {
        "status" -> JSONObject().put("ok", true).put("dir", log.dir.path).put("bytes", log.size())
            .put("days", JSONArray(log.dayFiles().map { it.name })).put("last_turn", log.lastTurnId() ?: JSONObject.NULL)
            .put("data", data.version()).put("privacy", privacySource)
        "test_turn" -> {
            val r = log.begin(Input("text", text = req.optString("text", "测试")),
                test = TestTag("v0", req.optString("run", "manual"), req.optString("case").ifEmpty { null }))
            r.hop(Hop("session", "take", kind = "test"))
            r.by = "session"
            val t = r.finish(Outcome("answered", reply = "记下了。"))
            JSONObject().put("ok", true).put("id", t.id).put("redacted", t.privacy.redacted)
        }
        else -> JSONObject().put("ok", false).put("error", "不认得的 op：" + req.optString("op"))
    }

    /**
     * data 命令：op 为 status（数据文件的版本、什么时候转的、git 提交、几个文件）；reload（电脑推完新的以后调：重新读，
     * 换上新的打码清单，版本变了记一件 data_update，回变了哪些文件）。以后 L0 的说法表、技能也在 reload 时换。
     */
    @Synchronized
    fun dataCommand(req: JSONObject): JSONObject {
        val op = req.optString("op", "status")
        if (op == "reload") {
            val old = manifest
            val new = data.manifest()
            log.privacy = privacy()
            manifest = new
            val changed = DataDir.changed(old, new)
            if (old?.version != new?.version) {
                log.event("data_update", { it.copy(from = old?.version, to = new?.version ?: DataDir.NONE, files = changed) })
            }
            return status().put("changed", JSONArray(changed))
        }
        return if (op == "status") status() else JSONObject().put("ok", false).put("error", "不认得的 op：$op")
    }

    private fun status(): JSONObject {
        val m = manifest
        return JSONObject().put("ok", true).put("version", data.version()).put("built", m?.built ?: JSONObject.NULL)
            .put("git", m?.git ?: JSONObject.NULL).put("files", m?.files?.size ?: 0).put("privacy", privacySource)
    }

    private fun privacy(): PrivateApps {
        val p = data.privacy()
        privacySource = if (p != null) "data" else "fallback"
        if (p == null && data.version() != DataDir.NONE) {
            Log.w(V0Service.TAG, "推过数据文件，privacy.json 却读不了，用底线清单")
        }
        return p ?: PrivateApps.FALLBACK
    }

    private fun appVersion(): String = try {
        ctx.packageManager.getPackageInfo(ctx.packageName, 0).versionName ?: "?"
    } catch (e: Exception) {
        "?"
    }

    companion object {
        @Volatile
        private var shared: ServiceLog? = null

        /** 这个进程里的那一份（第一次用时建）。 */
        fun get(ctx: Context): ServiceLog = shared ?: synchronized(this) {
            shared ?: ServiceLog(ctx.applicationContext).also { shared = it }
        }

        @Volatile
        private var current: RunLog? = null
        private var installed = false

        /** 没接住的错先记一件 crash，再交给原来的处理（系统照样把进程关掉）。只装一次，记到最新的那个日志里。 */
        @Synchronized
        private fun installCrashHandler(log: RunLog) {
            current = log
            if (installed) {
                return
            }
            installed = true
            val prev = Thread.getDefaultUncaughtExceptionHandler()
            Thread.setDefaultUncaughtExceptionHandler { t, e ->
                runCatching { current?.crash(t.name, e) }
                prev?.uncaughtException(t, e)
            }
        }
    }
}
