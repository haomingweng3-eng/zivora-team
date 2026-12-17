package com.phonework.grokbot

import android.Manifest
import android.annotation.SuppressLint
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.ComponentName
import android.content.ContentValues
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.media.AudioManager
import android.media.AudioFocusRequest
import android.media.AudioAttributes
import android.os.Build
import android.os.Bundle
import android.os.Environment
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.provider.MediaStore
import android.provider.Settings
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import com.getcapacitor.JSArray
import com.getcapacitor.JSObject
import com.getcapacitor.Plugin
import com.getcapacitor.PluginCall
import com.getcapacitor.PluginMethod
import com.getcapacitor.annotation.CapacitorPlugin
import com.mobileuse.v0.ServiceLog
import com.mobileuse.v0.Speaker
import com.mobileuse.v0.OfflineStt
import com.mobileuse.v0.Mic
import com.mobileuse.v0.SettingsActivity
import com.mobileuse.v0.V0Service
import com.phonework.grokbot.phone.PhoneWorkPrefs
import com.phonework.l2.ConfirmPolicy
import com.phonework.router.ExecutionRoute
import com.phonework.router.RouterInput
import com.phonework.router.TaskRouter
import org.json.JSONObject
import java.util.concurrent.Executors

/**
 * Full-power Capacitor bridge directly wired into `morning-cml/mobile-use`'s real
 * [V0Service] (6901-phrase L0 + 14 App YAML skills + OwnL1 ONNX + Voice + FloatButton)
 * fused with our `dsh-Go` [com.phonework.l2.DshL2Runner].
 */
@CapacitorPlugin(name = "MobileUseBridge")
class MobileUseBridgePlugin : Plugin() {
    private val worker = Executors.newSingleThreadExecutor()
    private val phoneWorker = Executors.newSingleThreadExecutor()
    private val phoneBusy = java.util.concurrent.atomic.AtomicBoolean(false)
    private val receipts = object : LinkedHashMap<String, JSObject>() {
        override fun removeEldestEntry(eldest: MutableMap.MutableEntry<String, JSObject>?) = size > 100
    }
    private val voiceHandler = Handler(Looper.getMainLooper())
    private var speaker: Speaker? = null
    private var speechId = 0
    private var focus: AudioFocusRequest? = null
    private var background = false

    private fun interruptAudio() {
        releaseVoice()
        bridge.triggerWindowJSEvent("phonework-audio-interrupted", "{}")
    }

    @PluginMethod
    fun beginVoiceCall(call: PluginCall) {
        voiceHandler.post {
            val audio = context.getSystemService(AudioManager::class.java)
            val request = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)
                .setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
                .setOnAudioFocusChangeListener({ change ->
                    if (change < 0 && focus != null) interruptAudio()
                }, voiceHandler).build()
            val granted = !background && (focus != null || runCatching {
                audio.requestAudioFocus(request) == AudioManager.AUDIOFOCUS_REQUEST_GRANTED
            }.getOrDefault(false))
            if (granted && focus == null) focus = request
            call.resolve(JSObject().put("ok", granted))
        }
    }

    override fun handleOnPause() {
        background = true
        interruptAudio()
        super.handleOnPause()
    }

    override fun handleOnResume() {
        background = false
        super.handleOnResume()
    }
    private var stopDictation: (() -> Unit)? = null
    private var recognizer: OfflineStt? = null

    @PluginMethod
    fun transcribeOffline(call: PluginCall) {
        val dir = OfflineStt.current(context.filesDir)
        if (dir == null) {
            call.resolve(JSObject().put("text", ""))
            return
        }
        worker.execute {
            try {
                val pcm = android.util.Base64.decode(call.getString("pcm").orEmpty(), android.util.Base64.DEFAULT)
                require(pcm.size <= 960000)
                val rec = recognizer ?: OfflineStt.load(dir).also { recognizer = it }
                val text = rec.decode(Mic.toFloat(Mic.fromBytes(pcm)))
                call.resolve(JSObject().put("text", text))
            } catch (e: Exception) {
                call.reject("离线听写失败", e)
            }
        }
    }

    @PluginMethod
    fun speakText(call: PluginCall) {
        val text = call.getString("text").orEmpty()
        voiceHandler.post {
            if (background) return@post call.resolve(JSObject().put("ok", false))
            val id = ++speechId
            val output = speaker ?: Speaker(context).also { speaker = it }
            fun speakWhenReady(attempt: Int) {
                if (id != speechId) {
                    call.resolve(JSObject().put("ok", false))
                } else if (!output.ready && attempt < 20) {
                    voiceHandler.postDelayed({ speakWhenReady(attempt + 1) }, 80L)
                } else {
                    output.speak(text) { result ->
                        call.resolve(JSObject().put("ok", !result.interrupted))
                    }
                }
            }
            speakWhenReady(0)
        }
    }

    @PluginMethod
    fun stopSpeaking(call: PluginCall) {
        voiceHandler.post {
            speechId++
            speaker?.stop()
            call.resolve()
        }
    }

    @PluginMethod
    fun stopListening(call: PluginCall) {
        voiceHandler.post {
            stopDictation?.invoke()
            call.resolve()
        }
    }

    private fun releaseVoice() {
        focus?.let { context.getSystemService(AudioManager::class.java).abandonAudioFocusRequest(it) }
        focus = null
        speechId++
        stopDictation?.invoke()
        speaker?.shutdown()
        speaker = null
        worker.execute { recognizer?.release(); recognizer = null }
    }

    @PluginMethod
    fun endVoiceCall(call: PluginCall) {
        voiceHandler.post {
            releaseVoice()
            call.resolve()
        }
    }

    override fun handleOnDestroy() {
        releaseVoice()
        phoneWorker.shutdown()
        super.handleOnDestroy()
    }

    @PluginMethod
    fun getStatus(call: PluginCall) {
        val svc = V0Service.instance
        val cfg = PhoneWorkPrefs.loadL2Config(context)
        val sl = runCatching { ServiceLog.get(context) }.getOrNull()
        val l0Status = runCatching { svc?.l0?.status() }.getOrNull()
        val l1Obj = l0Status?.optJSONObject("l1")
        val hasAnyKey = cfg.apiKey.isNotBlank() || (sl?.hasKey("dashscope_key") == true) || (sl?.hasKey("deepseek_key") == true)

        val pm = context.getSystemService(PowerManager::class.java)
        val batteryIgnored = pm?.isIgnoringBatteryOptimizations(context.packageName) == true
        val notifGranted = Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU ||
            ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED
        val enabledServices = runCatching {
            Settings.Secure.getString(context.contentResolver, Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES).orEmpty()
        }.getOrDefault("")
        val settingOn = enabledServices.contains(context.packageName)

        val ret = JSObject().apply {
            put("appVersion", context.packageManager.getPackageInfo(context.packageName, 0).versionName)
            put("accessibilityEnabled", svc != null)
            put("accessibilitySettingOn", settingOn)
            put("batteryOptimizationIgnored", batteryIgnored)
            put("notificationsGranted", notifGranted)
            put("v0Connected", svc != null)
            put("l0Loaded", l0Status?.optBoolean("loaded", false) == true)
            put("l0SkillsCount", l0Status?.optInt("skills", 0) ?: 0)
            put("l0PagesCount", l0Status?.optInt("pages", 0) ?: 0)
            put("l1Loaded", l1Obj?.optBoolean("loaded", false) == true)
            put("dshL2Ready", svc != null && hasAnyKey)
            put("hasApiKey", hasAnyKey)
            put("floatOrbVisible", svc?.voice?.buttonOn() == true)
            put("orbEnabled", sl?.settings?.getBoolean("voice_button", true) ?: PhoneWorkPrefs.isOrbEnabled(context))
            put("isRunningL2", phoneBusy.get() || svc?.l0?.busy() == true)
            put("baseUrl", cfg.baseUrl)
            put("model", cfg.model)
            put("l2Engine", PhoneWorkPrefs.loadL2Engine(context))
            put("confirmPolicy", PhoneWorkPrefs.loadConfirmPolicy(context).name)
        }
        call.resolve(ret)
    }

    @PluginMethod
    fun saveL2Config(call: PluginCall) {
        val baseUrl = call.getString("baseUrl")
        val model = call.getString("model")
        val apiKey = call.getString("apiKey")
        val policyStr = call.getString("confirmPolicy")
        val l2Engine = call.getString("l2Engine")

        PhoneWorkPrefs.saveL2Config(context, baseUrl, model, apiKey)
        // Mirror key into mobile-use ServiceLog using exact L0Host.KEY_NAMES so CloudStt & legacy Loop work seamlessly!
        if (!apiKey.isNullOrBlank()) {
            val trimmedKey = apiKey.trim()
            val url = baseUrl.orEmpty()
            runCatching {
                val sl = ServiceLog.get(context)
                when {
                    url.contains("dashscope", ignoreCase = true) -> sl.setKey("dashscope_key", trimmedKey)
                    url.contains("deepseek", ignoreCase = true) -> sl.setKey("deepseek_key", trimmedKey)
                }
                V0Service.instance?.l0?.reload()
            }
        }
        if (!policyStr.isNullOrBlank()) {
            runCatching { ConfirmPolicy.valueOf(policyStr) }
                .onSuccess { PhoneWorkPrefs.saveConfirmPolicy(context, it) }
        }
        if (!l2Engine.isNullOrBlank()) {
            PhoneWorkPrefs.saveL2Engine(context, l2Engine)
        }

        val saved = PhoneWorkPrefs.loadL2Config(context)
        call.resolve(
            JSObject().apply {
                put("ok", true)
                put("baseUrl", saved.baseUrl)
                put("model", saved.model)
                put("hasApiKey", saved.apiKey.isNotBlank())
                put("l2Engine", PhoneWorkPrefs.loadL2Engine(context))
                put("confirmPolicy", PhoneWorkPrefs.loadConfirmPolicy(context).name)
            }
        )
    }

    @PluginMethod
    fun setOrbVisible(call: PluginCall) {
        val enabled = call.getBoolean("enabled", true) ?: true
        PhoneWorkPrefs.setOrbEnabled(context, enabled)
        runCatching {
            val sl = ServiceLog.get(context)
            sl.setVoice("voice_button", enabled)
            val voice = V0Service.instance?.voice
            if (enabled) voice?.showButton() else voice?.button?.hide()
        }
        call.resolve(JSObject().put("ok", true).put("orbEnabled", enabled))
    }

    private fun launchAccessibilitySettings() {
        val comp = ComponentName(context, V0Service::class.java).flattenToString()
        val detail = Intent("android.settings.ACCESSIBILITY_DETAILS_SETTINGS")
            .putExtra(Intent.EXTRA_COMPONENT_NAME, comp)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        try {
            context.startActivity(detail)
        } catch (_: RuntimeException) {
            val fallback = Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            context.startActivity(fallback)
        }
    }

    @PluginMethod
    fun openAccessibilitySettings(call: PluginCall) {
        launchAccessibilitySettings()
        call.resolve(JSObject().put("ok", true))
    }

    /**
     * One-tap shortcut from Home screen:
     * - If AccessibilityService is running: immediately shows (or toggles) the system-wide floating mic orb.
     * - If AccessibilityService is off: pre-enables voice_button=true and jumps straight to V0Service's toggle page.
     */
    @PluginMethod
    fun toggleFloatingMic(call: PluginCall) {
        val svc = V0Service.instance
        if (svc == null) {
            PhoneWorkPrefs.setOrbEnabled(context, true)
            runCatching { ServiceLog.get(context).setVoice("voice_button", true) }
            launchAccessibilitySettings()
            call.resolve(JSObject().put("ok", true).put("action", "opened_accessibility").put("visible", false))
            return
        }
        val sl = ServiceLog.get(context)
        val currentlyOn = sl.settings.getBoolean("voice_button", true) && svc.voice?.buttonOn() == true
        val next = !currentlyOn
        PhoneWorkPrefs.setOrbEnabled(context, next)
        sl.setVoice("voice_button", next)
        val voice = svc.voice
        if (next) voice?.showButton() else voice?.button?.hide()
        call.resolve(JSObject().put("ok", true).put("action", if (next) "shown" else "hidden").put("visible", next))
    }

    @PluginMethod
    fun openMobileUseSettings(call: PluginCall) {
        val intent = Intent(context, SettingsActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        context.startActivity(intent)
        call.resolve(JSObject().put("ok", true))
    }

    @SuppressLint("BatteryLife")
    @PluginMethod
    fun requestIgnoreBatteryOptimization(call: PluginCall) {
        val pm = context.getSystemService(PowerManager::class.java)
        if (pm?.isIgnoringBatteryOptimizations(context.packageName) == true) {
            call.resolve(JSObject().put("ok", true).put("alreadyIgnored", true))
            return
        }
        val launched = runCatching {
            val intent = Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS).apply {
                data = Uri.parse("package:${context.packageName}")
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            }
            context.startActivity(intent)
            true
        }.getOrElse {
            runCatching {
                val fallback = Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                context.startActivity(fallback)
                true
            }.getOrDefault(false)
        }
        call.resolve(JSObject().put("ok", launched).put("alreadyIgnored", false))
    }

    @PluginMethod
    fun openAppDetailsSettings(call: PluginCall) {
        val intent = Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS).apply {
            data = Uri.parse("package:${context.packageName}")
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        context.startActivity(intent)
        call.resolve(JSObject().put("ok", true))
    }

    @PluginMethod
    fun dispatchText(call: PluginCall) {
        val text = call.getString("text", "")?.trim().orEmpty()
        val botId = call.getString("botId", "bot-guide") ?: "bot-guide"
        val forcePhone = call.getBoolean("forcePhone", false) == true
        if (text.isEmpty()) {
            call.reject("text is required")
            return
        }

        val decision = TaskRouter.route(RouterInput(text = text, currentBotId = botId))
        val svc = V0Service.instance

        if (forcePhone || decision.route != ExecutionRoute.CLOUD_VM) {
            val id = call.getString("command_id")?.takeIf { it.isNotBlank() } ?: java.util.UUID.randomUUID().toString()
            fun progress(state: String) {
                notifyListeners("phoneProgress", JSObject().apply {
                    put("command_id", id)
                    put("status", state)
                })
            }
            fun finish(state: String, message: String, by: String = "", turnId: String = "") {
                val result = JSObject().apply {
                    put("command_id", id)
                    put("status", state)
                    put("turn_id", turnId)
                    put("route", if (by == "l0" || by == "session") "phone_l0_l1" else "phone_l2")
                    put("confidence", decision.confidence)
                    put("reason", message)
                    put("targetBotId", decision.targetBotId)
                }
                synchronized(receipts) { receipts[id] = result }
                call.resolve(result)
            }
            synchronized(receipts) { receipts[id] }?.let {
                call.resolve(it)
                return
            }
            if (svc == null) {
                call.resolve(JSObject().apply {
                    put("command_id", id)
                    put("status", "needs_permission")
                    put("route", "phone_l2")
                    put("confidence", decision.confidence)
                    put("reason", "请先开启 Grok Bot 无障碍服务")
                    put("targetBotId", decision.targetBotId)
                })
                return
            }
            if (!phoneBusy.compareAndSet(false, true)) {
                call.resolve(JSObject().apply {
                    put("command_id", id)
                    put("status", "failed")
                    put("reason", "手机正在执行其他任务，请稍后重试")
                })
                return
            }
            progress("accepted")
            phoneWorker.execute {
                try {
                    progress("running")
                    fun JSONObject?.safeStr(key: String): String =
                        if (this == null || isNull(key)) "" else optString(key, "")
                    // Strip explicit device-routing prefix ("在手机上/用手机/帮我在手机上") so L0/L1/L2 match cleanly.
                    val normalizedPhoneText = text
                        .replace(Regex("^(请|帮我|麻烦)?(在手机上|用手机|手机上|手机里|在安卓上|用本机|本机)(帮我)?"), "")
                        .trim()
                        .ifBlank { text }
                    // Run on a dedicated worker. L2 returns its actual outcome in result.end.
                    val reply = svc.l0.say(JSONObject().put("text", normalizedPhoneText).put("wait", true))
                    val by = reply.safeStr("by")
                    val result = reply.optJSONObject("result")
                    val detail = reply.safeStr("message").ifBlank { reply.safeStr("error") }
                    val reason = result.safeStr("reason") + reply.optJSONObject("outcome").safeStr("reason")
                    val modelEnd = result?.takeIf { !it.isNull("end") }?.optString("end")
                    val state = phoneTerminalState(
                        reply.optBoolean("ok", false), by, reply.safeStr("status"),
                        modelEnd, V0Service.instance != null, reason + detail
                    )
                    val message = when (state) {
                        "succeeded" -> detail.ifBlank { "手机已完成操作" }
                        "needs_permission" -> detail.ifBlank { "请检查无障碍服务及应用权限" }
                        "cancelled" -> detail.ifBlank { "手机任务已取消" }
                        "unknown" -> detail.ifBlank { "手机未确认结果，请先检查手机" }
                        else -> detail.ifBlank { "手机任务执行失败" }
                    }
                    finish(state, message, by, reply.safeStr("turn_id"))
                } catch (_: SecurityException) {
                    finish("needs_permission", "手机权限不足，请检查授权")
                } catch (_: Exception) {
                    finish("unknown", "手机任务中断，未能确认结果")
                } finally {
                    phoneBusy.set(false)
                }
            }
            return
        }

        val routeWire = when (decision.route) {
            ExecutionRoute.PHONE_L0_L1 -> "phone_l0_l1"
            ExecutionRoute.PHONE_L2 -> "phone_l2"
            ExecutionRoute.CLOUD_VM -> "cloud_vm"
            ExecutionRoute.HYBRID -> "hybrid"
        }

        val res = JSObject().apply {
            put("route", routeWire)
            put("confidence", decision.confidence)
            put(
                "reason",
                if (decision.route != ExecutionRoute.CLOUD_VM && svc == null) {
                    "请先在「设置 → Android 无障碍服务」开启 Grok Bot 手机操控"
                } else {
                    decision.reason
                }
            )
            put("targetBotId", decision.targetBotId)
            if (decision.subtasks.isNotEmpty()) {
                val arr = JSArray()
                decision.subtasks.forEach { st ->
                    arr.put(
                        JSObject().apply {
                            put("order", st.order)
                            put("target", st.target.name.lowercase())
                            put("summary", st.summary)
                        }
                    )
                }
                put("subtasks", arr)
            }
        }
        call.resolve(res)
    }

    @PluginMethod
    fun wakeVoice(call: PluginCall) {
        val voice = V0Service.instance?.voice
        if (voice != null) {
            voice.wake("ui_button")
            call.resolve(JSObject().put("ok", true))
        } else {
            call.resolve(JSObject().put("ok", false))
        }
    }

    @PluginMethod
    fun stopCurrentTask(call: PluginCall) {
        V0Service.instance?.l0?.stopActive()
        call.resolve(JSObject().put("ok", true))
    }

    @PluginMethod
    fun injectSteer(call: PluginCall) {
        val instruction = call.getString("instruction", "")?.trim().orEmpty()
        V0Service.instance?.l0?.injectL2Steer(instruction)
        call.resolve(JSObject().put("ok", true))
    }

    @PluginMethod
    fun resolveSafetyGate(call: PluginCall) {
        call.resolve(JSObject().put("ok", true))
    }

    @PluginMethod
    fun localChats(call: PluginCall) {
        worker.execute {
            runCatching {
                val prefs = context.getSharedPreferences("phonework_local_chats", 0)
                val key = "conversations.v1"
                val value = call.getString("value")
                if (value == null) {
                    val data = PhoneWorkPrefs.readSecret(prefs, key)
                    check(data.isNotEmpty() || !prefs.contains("enc.$key"))
                    call.resolve(JSObject().put("value", data))
                } else {
                    PhoneWorkPrefs.putSecret(prefs, key, value)
                    call.resolve(JSObject())
                }
            }.onFailure { call.reject("无法读写加密的本机对话") }
        }
    }

    @PluginMethod
    fun connection(call: PluginCall) {
        worker.execute {
            runCatching {
                call.getString("value")?.let { PhoneWorkPrefs.saveConnection(context, it) }
                call.resolve(JSObject().put("value", PhoneWorkPrefs.connection(context)))
            }.onFailure { call.reject("无法使用系统密钥库") }
        }
    }

    @PluginMethod
    fun consumeInbound(call: PluginCall) {
        val intent = (activity as? MainActivity)?.nextInbound() ?: return call.resolve(JSObject())
        worker.execute {
            runCatching {
                if (intent.action == "com.phonework.grokbot.NOTICE") {
                    val key = intent.getStringExtra("notice") ?: error("missing notification")
                    val data = context.getSharedPreferences("notice", 0).getString(key, null)
                    call.resolve(if (data == null) JSObject() else JSObject(data))
                    return@runCatching
                }
                val uris = linkedSetOf<Uri>()
                if (intent.action == Intent.ACTION_SEND_MULTIPLE) {
                    intent.getParcelableArrayListExtra<Uri>(Intent.EXTRA_STREAM)?.let { uris.addAll(it) }
                } else intent.getParcelableExtra<Uri>(Intent.EXTRA_STREAM)?.let { uris.add(it) }
                intent.clipData?.let { clip ->
                    for (i in 0 until clip.itemCount) clip.getItemAt(i).uri?.let { uris.add(it) }
                }
                val files = JSArray()
                val resolver = context.contentResolver
                for (uri in uris) {
                    require(uri.scheme == "content" && uri.authority != context.packageName + ".fileprovider")
                    val name = resolver.query(uri, arrayOf("_display_name"), null, null, null)?.use {
                        if (it.moveToFirst()) it.getString(0) else null
                    } ?: "share"
                    files.put(JSObject().put("uri", uri.toString()).put("name", name.substringAfterLast('/'))
                        .put("type", resolver.getType(uri) ?: "application/octet-stream"))
                }
                val text = intent.getCharSequenceExtra(Intent.EXTRA_TEXT)?.toString()
                    ?: intent.getCharSequenceArrayListExtra(Intent.EXTRA_TEXT)?.joinToString("\n").orEmpty()
                call.resolve(JSObject().put("kind", "share").put("text", text).put("files", files))
            }.onFailure { call.reject("分享内容无法读取，请重新分享") }
        }
    }

    @PluginMethod
    fun showSystemNotification(call: PluginCall) {
        val title = call.getString("title", "Grok Bot 云端进展") ?: "Grok Bot 云端进展"
        val body = call.getString("body", "") ?: ""
        val ok = runCatching {
            val nm = context.getSystemService(NotificationManager::class.java) ?: error("no service")
            val key = call.getString("host").orEmpty() + "#" + call.getString("id").orEmpty()
            val prefs = context.getSharedPreferences("notice", 0)
            if (prefs.contains(key)) return@runCatching true
            check(nm.areNotificationsEnabled())
            val channelId = "grokbot_cloud_alerts"
            nm.createNotificationChannel(
                NotificationChannel(channelId, "云端电脑进展与审批提醒", NotificationManager.IMPORTANCE_HIGH)
            )
            check(nm.getNotificationChannel(channelId).importance != NotificationManager.IMPORTANCE_NONE)
            val launchIntent = Intent(context, MainActivity::class.java).apply {
                action = "com.phonework.grokbot.NOTICE"
                data = Uri.fromParts("phonework", key, null)
                putExtra("notice", key)
                addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
            }
            val pi = PendingIntent.getActivity(
                context,
                2001,
                launchIntent,
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
            )
            val notif = Notification.Builder(context, channelId)
                .setSmallIcon(android.R.drawable.ic_dialog_info)
                .setContentTitle(title)
                .setContentText(body)
                .setStyle(Notification.BigTextStyle().bigText(body))
                .setAutoCancel(true)
                .setOnlyAlertOnce(true)
                .setContentIntent(pi)
                .build()
            nm.notify(key, 2001, notif)
            val edit = prefs.edit()
            val history = prefs.getString("index", "").orEmpty().split("\n").filter { it.isNotBlank() } + key
            history.dropLast(256).forEach { edit.remove(it) }
            val target = JSObject().put("kind", "notice")
            for (field in listOf("host", "id", "bot_id", "thread_id", "target_message_id")) {
                target.put(field, call.getString(field).orEmpty())
            }
            edit.putString("index", history.takeLast(256).joinToString("\n")).putString(key, target.toString()).commit()
        }.getOrDefault(false)
        call.resolve(JSObject().put("ok", ok))
    }

    /**
     * In-chat voice dictation (replaces floating mic orb): uses Android native SpeechRecognizer
     * so users can speak directly inside any conversation with zero extra overlay clutter.
     */
    @PluginMethod
    fun dictateOnce(call: PluginCall) {
        if (ContextCompat.checkSelfPermission(context, Manifest.permission.RECORD_AUDIO)
            != PackageManager.PERMISSION_GRANTED
        ) {
            activity?.let {
                ActivityCompat.requestPermissions(it, arrayOf(Manifest.permission.RECORD_AUDIO), 1002)
            }
            call.resolve(JSObject().put("ok", false).put("error", "请先允许麦克风权限后再点一次说话"))
            return
        }

        Handler(Looper.getMainLooper()).post {
            stopDictation?.invoke()
            if (background || !SpeechRecognizer.isRecognitionAvailable(context)) {
                call.resolve(JSObject().put("ok", false).put("error", "听写不可用，请检查语音服务或用键盘输入"))
                return@post
            }

            var settled = false
            val sr = runCatching { SpeechRecognizer.createSpeechRecognizer(context) }.getOrElse {
                call.resolve(JSObject().put("ok", false).put("error", "无法创建听写服务"))
                return@post
            }
            fun finish(obj: JSObject) {
                if (settled) return
                settled = true
                stopDictation = null
                runCatching { sr.destroy() }
                call.resolve(obj)
            }

            stopDictation = {
                runCatching { sr.cancel() }
                finish(JSObject().put("ok", false))
            }
            sr.setRecognitionListener(object : RecognitionListener {
                override fun onReadyForSpeech(params: Bundle?) {}
                override fun onBeginningOfSpeech() {}
                override fun onRmsChanged(rmsdB: Float) {}
                override fun onBufferReceived(buffer: ByteArray?) {}
                override fun onEndOfSpeech() {}
                override fun onPartialResults(partialResults: Bundle?) {}
                override fun onEvent(eventType: Int, params: Bundle?) {}
                override fun onError(error: Int) {
                    finish(JSObject().put("ok", false).put("error", "未听清楚，请再点一次麦克风重试（code=$error）"))
                }
                override fun onResults(results: Bundle?) {
                    val text = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull().orEmpty().trim()
                    finish(JSObject().put("ok", text.isNotEmpty()).put("text", text))
                }
            })

            val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
                putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                putExtra(RecognizerIntent.EXTRA_LANGUAGE, "zh-CN")
                putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, false)
                putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1)
            }
            runCatching { sr.startListening(intent) }.onFailure {
                finish(JSObject().put("ok", false).put("error", "启动麦克风失败：${it.message}"))
            }
        }
    }

    @PluginMethod
    fun downloadAndOpenFile(call: PluginCall) = downloadMedia(call, false)

    @PluginMethod
    fun saveImageToGallery(call: PluginCall) = downloadMedia(call, true)

    private fun downloadMedia(call: PluginCall, gallery: Boolean) {
        val url = call.getString("url").orEmpty()
        val token = call.getString("authToken").orEmpty()
        val name = File(call.getString("filename").orEmpty()).name
            .replace(Regex("""[\\/:*?"<>|\p{Cntrl}]"""), "_").trim('.', ' ')
            .ifBlank { if (gallery) "grokbot.jpg" else "grokbot.bin" }
        worker.execute {
            try {
                val connection = (URL(url).openConnection() as HttpURLConnection).apply {
                    connectTimeout = 15_000
                    readTimeout = 60_000
                    instanceFollowRedirects = false
                    if (token.isNotBlank()) setRequestProperty("Authorization", "Bearer $token")
                }
                val resolver = context.contentResolver
                val uri: Uri
                val mime: String
                val directory = if (gallery) Environment.DIRECTORY_PICTURES else Environment.DIRECTORY_DOWNLOADS
                try {
                    check(connection.responseCode in 200..299) { "下载失败 HTTP ${connection.responseCode}" }
                    mime = call.getString("mimeType")?.takeIf { it.isNotBlank() }
                        ?: connection.contentType?.substringBefore(';')
                        ?: if (gallery) "image/jpeg" else "application/octet-stream"
                    val collection = if (gallery) MediaStore.Images.Media.EXTERNAL_CONTENT_URI
                        else MediaStore.Downloads.EXTERNAL_CONTENT_URI
                    val values = ContentValues().apply {
                        put(MediaStore.MediaColumns.DISPLAY_NAME, name)
                        put(MediaStore.MediaColumns.MIME_TYPE, mime)
                        put(MediaStore.MediaColumns.RELATIVE_PATH, "$directory/GrokBot")
                        put(MediaStore.MediaColumns.IS_PENDING, 1)
                    }
                    uri = resolver.insert(collection, values) ?: error("无法创建文件")
                    try {
                        connection.inputStream.use { input ->
                            val output = resolver.openOutputStream(uri) ?: error("无法写入文件")
                            output.use { input.copyTo(it) }
                        }
                        values.clear()
                        values.put(MediaStore.MediaColumns.IS_PENDING, 0)
                        check(resolver.update(uri, values, null, null) > 0) { "文件保存失败" }
                    } catch (e: Exception) {
                        resolver.delete(uri, null, null)
                        throw e
                    }
                } finally {
                    connection.disconnect()
                }
                if (gallery) {
                    call.resolve(JSObject().put("ok", true).put("filename", name))
                    return@execute
                }
                // Use the final name assigned by MediaStore on collisions.
                val shared = runCatching {
                    resolver.query(uri, arrayOf(MediaStore.MediaColumns.DISPLAY_NAME), null, null, null)?.use {
                        if (!it.moveToFirst()) return@use null
                        val file = File(Environment.getExternalStoragePublicDirectory(directory), "GrokBot/" + it.getString(0))
                        if (!file.isFile) return@use null
                        FileProvider.getUriForFile(context, context.packageName + ".fileprovider", file)
                    }
                }.getOrNull() ?: uri
                activity.runOnUiThread {
                    try {
                        val view = Intent(Intent.ACTION_VIEW).setDataAndType(shared, mime)
                            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                        val send = Intent(Intent.ACTION_SEND).setType(mime)
                            .putExtra(Intent.EXTRA_STREAM, shared)
                            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                        val chooser = Intent.createChooser(send, "打开或分享").apply {
                            putExtra(Intent.EXTRA_INITIAL_INTENTS, arrayOf(view))
                        }
                        activity.startActivity(chooser)
                        call.resolve(JSObject().put("ok", true))
                    } catch (e: Exception) {
                        call.reject("已下载到 Download/GrokBot，未找到可用应用", e)
                    }
                }
            } catch (e: Exception) {
                call.reject(e.message ?: "下载失败", e)
            }
        }
    }
}
