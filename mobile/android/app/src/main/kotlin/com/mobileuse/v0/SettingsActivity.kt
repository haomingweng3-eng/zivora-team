package com.mobileuse.v0

import android.app.Activity
import android.app.AlertDialog
import android.content.ComponentName
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Bundle
import android.provider.Settings
import android.text.InputType
import android.util.TypedValue
import android.view.View
import android.view.WindowInsets
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.RadioButton
import android.widget.RadioGroup
import android.widget.ScrollView
import android.widget.Switch
import android.widget.TextView
import android.widget.Toast
import com.phonework.grokbot.R

/**
 * 设置页（问答 174；项目计划 10/26～10/28 那格）：服务开没开、权限、语音（11/7～11/9）、模型的 key、日志（上限、录音、删记录）。
 * 入口：桌面上的「mobile use V0」图标（问答 176），或者 设置 → 无障碍 → mobile use V0 → 设置（无障碍服务配置里的 settingsActivity）。
 * 权限（问答 176，10/26 你给了）：日历（建日程直接写进本机日历）、通知使用权（只看在放什么）。
 * 只用系统自带的控件：字号跟着系统走，读屏能一项项念；标题标成「标题」，读屏能按标题跳。
 * 日志和服务用同一份（ServiceLog.get）。
 */
class SettingsActivity : Activity() {
    private lateinit var log: ServiceLog
    private lateinit var status: TextView
    private lateinit var logInfo: TextView
    private lateinit var keyState: TextView
    private lateinit var permState: TextView
    private lateinit var voiceState: TextView

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        title = getString(R.string.settings_title)
        log = ServiceLog.get(this)
        setContentView(build())
    }

    override fun onResume() {
        super.onResume()
        refresh()
    }

    private fun dp(v: Int) = TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v.toFloat(), resources.displayMetrics).toInt()

    private fun build(): View {
        val col = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(16), dp(12), dp(16), dp(32))
            // 打开时焦点停在这一列上，不让输入框抢走（抢走了页面会往下滚，顶上的状态被挡住、键盘也弹出来）
            isFocusableInTouchMode = true
            descendantFocusability = LinearLayout.FOCUS_BEFORE_DESCENDANTS
        }
        fun heading(text: String) = col.addView(TextView(this).apply {
            this.text = text
            setTextAppearance(android.R.style.TextAppearance_DeviceDefault_Large)
            isAccessibilityHeading = true
            setPadding(0, dp(20), 0, dp(6))
        })
        fun para(): TextView = TextView(this).apply {
            setTextAppearance(android.R.style.TextAppearance_DeviceDefault_Medium)
            setPadding(0, dp(4), 0, dp(4))
        }.also { col.addView(it) }
        fun button(text: String, onClick: () -> Unit) = col.addView(Button(this).apply {
            this.text = text
            setOnClickListener { onClick() }
        })

        col.addView(TextView(this).apply {   // 自己写标题（不用系统的标题栏，见 build 末尾）
            text = getString(R.string.settings_title)
            setTextAppearance(android.R.style.TextAppearance_DeviceDefault_Large)
            setTextSize(TypedValue.COMPLEX_UNIT_PX, textSize * 1.3f)
            isAccessibilityHeading = true
        })
        heading("现在的状态")
        status = para()

        heading("权限")
        permState = para()
        button("允许读写日历（建日程用）") {
            if (calendarGranted()) say("日历已经允许了。") else requestPermissions(CALENDAR, 1)
        }
        button("打开「通知使用权」的设置（只用来看在放什么）") {
            val detail = Intent(Settings.ACTION_NOTIFICATION_LISTENER_DETAIL_SETTINGS)
                .putExtra(Settings.EXTRA_NOTIFICATION_LISTENER_COMPONENT_NAME, MediaListener.component(this).flattenToString())
            try {
                startActivity(detail)
            } catch (e: RuntimeException) {   // 有的系统没有单个 App 的那一页，打开总的列表
                startActivity(Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS))
            }
        }

        heading("语音")
        voiceState = para()
        button("允许用麦克风（叫醒以后听你说话）") {
            if (micGranted()) say("麦克风已经允许了。") else requestPermissions(arrayOf(android.Manifest.permission.RECORD_AUDIO), 2)
        }
        para().text = "听写用哪种"
        val engines = listOf("cloud" to "云上听写（百炼的实时版，最准；断网时自动换手机上的）", "offline" to "手机上听写（不联网、快一点，偶尔听错字）")
        val engineGroup = RadioGroup(this).apply { orientation = RadioGroup.VERTICAL }
        val nowEngine = V0Service.instance?.voice?.engine() ?: log.settings.getString("voice_engine", "cloud")
        for ((k, label) in engines) {
            engineGroup.addView(RadioButton(this).apply {
                id = View.generateViewId()
                text = label
                tag = k
                isChecked = nowEngine == k
            })
        }
        engineGroup.setOnCheckedChangeListener { g, checkedId ->
            val k = g.findViewById<RadioButton>(checkedId)?.tag as? String ?: return@setOnCheckedChangeListener
            log.setVoice("voice_engine", k)
            voiceChanged()
        }
        col.addView(engineGroup)
        col.addView(Switch(this).apply {
            text = "屏幕边上显示悬浮按钮（点一下说话；按住能拖到别处）"
            isChecked = log.settings.getBoolean("voice_button", true)
            setPadding(0, dp(12), 0, dp(12))
            setOnCheckedChangeListener { _, on ->
                log.setVoice("voice_button", on)
                voiceChanged()
            }
        })
        col.addView(Switch(this).apply {
            text = "在念、在做事的时候说「停」能打断（这时麦克风一直开着，只在手机上认，不往外发）"
            isChecked = log.settings.getBoolean("voice_barge_in", true)
            setPadding(0, dp(12), 0, dp(12))
            setOnCheckedChangeListener { _, on ->
                log.setVoice("voice_barge_in", on)
                voiceChanged()
            }
        })
        para().text = "说完以后停多久算说完（说话常停顿的选长一点）"
        val silenceGroup = RadioGroup(this).apply { orientation = RadioGroup.VERTICAL }
        for (ms in listOf(500, 700, 1000)) {
            silenceGroup.addView(RadioButton(this).apply {
                id = View.generateViewId()
                text = "%.1f 秒".format(ms / 1000.0)
                tag = ms
                isChecked = log.settings.getInt("voice_silence_ms", 700) == ms
            })
        }
        silenceGroup.setOnCheckedChangeListener { g, checkedId ->
            val ms = g.findViewById<RadioButton>(checkedId)?.tag as? Int ?: return@setOnCheckedChangeListener
            log.setVoice("voice_silence_ms", ms)
            voiceChanged()
        }
        col.addView(silenceGroup)
        button("试听一句") {
            val v = V0Service.instance?.voice
            if (v == null) say("服务没开，念不了。") else Thread { v.command(org.json.JSONObject().put("op", "speak")
                .put("text", "你好，我是 mobile use。点一下按钮，就可以跟我说话。")) }.start()
        }
        para().text = "也可以用系统的无障碍按钮或者音量键快捷方式叫醒：在下面打开的那页里点「快捷方式」，选上「无障碍按钮」或者「音量键」。"
        button("打开 mobile use V0 的无障碍设置") {
            val detail = Intent("android.settings.ACCESSIBILITY_DETAILS_SETTINGS")   // 系统的这一页没放进公开的 SDK 常量
                .putExtra(Intent.EXTRA_COMPONENT_NAME, ComponentName(this, V0Service::class.java).flattenToString())
            try {
                startActivity(detail)
            } catch (e: RuntimeException) {   // 有的系统没有单个服务的那一页，打开总的无障碍设置
                startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))
            }
        }

        heading("模型的 key")
        keyState = para()
        val keys = listOf("dashscope_key" to "百炼（千问）的 API Key", "deepseek_key" to "DeepSeek 的 API Key")
        val edits = keys.map { (name, label) ->
            val tv = para().apply { text = label }
            val e = EditText(this).apply {
                hint = "粘贴到这里；留空是不改"
                inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
                id = View.generateViewId()
            }
            tv.labelFor = e.id
            col.addView(e)
            name to e
        }
        button("保存 key") {
            var n = 0
            for ((name, e) in edits) {
                if (e.text.isNotBlank()) {
                    log.setKey(name, e.text.toString())
                    e.setText("")
                    n++
                }
            }
            say(if (n == 0) "没有填新的 key，什么也没改。" else "存好了 $n 个 key。")
            refresh()
        }

        heading("使用记录（日志）")
        logInfo = para()
        para().text = "记录的上限：超了先删最旧的截图，再删最旧那天的记录"
        val caps = listOf(100, 300, 500)
        val group = RadioGroup(this).apply { orientation = RadioGroup.VERTICAL }
        for (mb in caps) {
            group.addView(RadioButton(this).apply {
                id = View.generateViewId()
                text = "$mb MB"
                tag = mb
                isChecked = log.capMb() == mb
            })
        }
        group.setOnCheckedChangeListener { g, checkedId ->
            val mb = g.findViewById<RadioButton>(checkedId)?.tag as? Int ?: return@setOnCheckedChangeListener
            log.setCapMb(mb)
            refresh()
        }
        col.addView(group)
        col.addView(Switch(this).apply {
            text = "存下我说的话的录音（默认不存；微信、短信、支付这类不管开没开都不存）"
            isChecked = log.recordAudio()
            setPadding(0, dp(12), 0, dp(12))
            setOnCheckedChangeListener { _, on -> log.setRecordAudio(on) }
        })
        button("删掉最后一条记录") {
            val id = log.log.lastTurnId()
            if (id == null) {
                say("还没有记录。")
            } else {
                log.log.deleteTurn(id)
                say("删掉了最后一条记录。")
            }
            refresh()
        }
        button("删掉全部记录") {
            AlertDialog.Builder(this)
                .setTitle("删掉全部使用记录？")
                .setMessage("所有说过的话、做过的步骤、截图、录音都删掉，删了找不回来。")
                .setPositiveButton("删掉") { _, _ ->
                    val n = log.log.clearAll()
                    say("删掉了 $n 条记录。")
                    refresh()
                }
                .setNegativeButton("不删", null)
                .show()
        }

        heading("说明")
        para().text = "这是 mobile use 的技术验证版。微信、短信、支付、银行这类 App 里看到的字和截图不进记录。" +
            "记录只存在这台手机上，连着电脑时才拉回去分析。"

        // 安卓 15 起目标版本 35 以上的 App 一律「画到边缘」：页面从屏幕最顶上画，状态栏、导航栏会盖住内容。
        // 不用系统的标题栏（主题是 NoActionBar），照系统栏的实际高度留边
        return ScrollView(this).apply {
            addView(col)
            clipToPadding = false
            setOnApplyWindowInsetsListener { v, insets ->
                val bars = insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout())
                v.setPadding(bars.left, bars.top, bars.right, bars.bottom)
                insets
            }
        }
    }

    private fun refresh() {
        val on = Settings.Secure.getString(contentResolver, Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES)
            ?.contains("$packageName/") == true
        val ver = runCatching { packageManager.getPackageInfo(packageName, 0).versionName }.getOrNull() ?: "?"
        status.text = (if (on) "服务开着。" else "服务关着：到 设置 → 无障碍 → 已下载的应用 里打开「mobile use V0」。") +
            "\n版本 $ver；数据文件 ${log.data.version()}。"
        permState.text = "日历：" + (if (calendarGranted()) "已允许" else "还没允许") + "；通知使用权：" +
            (if (MediaListener.granted(this)) "已打开" else "还没打开") + "。\n通知使用权只用来看现在在放什么、「下一集」该发给哪个 App，不读通知的内容。"
        val v = V0Service.instance?.voice?.status()
        val off = v?.optJSONObject("offline")
        voiceState.text = "麦克风：" + (if (micGranted()) "已允许" else "还没允许") + "。\n" +
            (if (v == null) "服务没开。" else "现在用" + (if (v.optString("engine") == "offline") "手机上听写" else "云上听写") + "；手机上的听写模型：" +
                (if (off?.optBoolean("loaded") == true) "读进来了" else if (off?.optBoolean("loading") == true) "正在读" else "没读进来") +
                "；悬浮按钮：" + (if (v.optBoolean("button_shown")) "显示着" else "藏着") + "。")
        keyState.text = listOf("dashscope_key" to "百炼", "deepseek_key" to "DeepSeek")
            .joinToString("；") { (k, n) -> "$n：" + if (log.hasKey(k)) "设好了" else "还没设" } + "。"
        val bytes = log.log.size()
        val days = log.log.dayFiles().size
        logInfo.text = "现在存了 ${days} 天的记录，占 ${human(bytes)}，上限 ${log.capMb()} MB。"
    }

    private fun micGranted(): Boolean = checkSelfPermission(android.Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

    /** 语音的设置改了：让服务换上（显示 / 藏起按钮、读听写模型），等一下再刷新状态。 */
    private fun voiceChanged() {
        V0Service.instance?.voice?.applySettings()
        status.postDelayed({ refresh() }, 500)
    }

    private fun calendarGranted(): Boolean = CALENDAR.all { checkSelfPermission(it) == PackageManager.PERMISSION_GRANTED }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == 2) say(if (micGranted()) "麦克风允许了。" else "麦克风没有允许。")
        else say(if (calendarGranted()) "日历允许了。" else "日历没有允许。")
        refresh()
    }

    private fun human(b: Long): String = when {
        b < 1024 -> "$b 字节"
        b < 1024 * 1024 -> "%.1f KB".format(b / 1024.0)
        else -> "%.1f MB".format(b / 1024.0 / 1024.0)
    }

    /** 屏幕上弹一下（读屏开着时会念出来）。 */
    private fun say(text: String) {
        Toast.makeText(this, text, Toast.LENGTH_SHORT).show()
    }

    private companion object {
        val CALENDAR = arrayOf(android.Manifest.permission.READ_CALENDAR, android.Manifest.permission.WRITE_CALENDAR)
    }
}
