package com.mobileuse.core.log

import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull

/**
 * 「不记原文的 App」和打码（问答 174；docs/architecture/logging.md 第三节，项目计划第二节第 20、25 条）。
 * 清单是 agent/l0data/privacy.yaml（电脑推到手机时转成 JSON），这里收 {包名: 名字}。
 * 电脑上的 agent/runlog.py 的 audit 照同样的规则查，改一边要改另一边。
 */
class PrivateApps(private val apps: Map<String, String>) {
    private val byName = apps.entries.associate { (pkg, name) -> name to pkg }

    /** 一个值是不是「不记原文的 App」：包名或者名字都认，回包名。 */
    fun pkgOf(value: String?): String? = when {
        value == null -> null
        value in apps -> value
        else -> byName[value]
    }

    /** 这一次碰了哪几个：说话时在的、每一步在的、动作里要打开的、认出来的参数里的。 */
    fun touched(turn: Turn): Set<String> {
        val hit = sortedSetOf<String>()
        fun see(v: String?) {
            pkgOf(v)?.let { hit.add(it) }
        }
        see(turn.fg?.pkg)
        for (s in turn.steps) {
            see(s.where?.pkg)
            s.act.values.forEach { see(it.str()) }
        }
        for (h in turn.route) {
            h.slots?.values?.forEach { see(it.str()) }
        }
        return hit
    }

    /** 碰了就整条打码；没碰原样回。 */
    fun apply(turn: Turn): Turn {
        val hit = touched(turn)
        return if (hit.isEmpty()) turn else redact(turn, hit)
    }

    companion object {
        const val MASK = "〈略〉"

        /**
         * 数据文件还没推到手机上时用的底线清单（不能因为没推数据就不打码）：聊天、短信、支付。
         * 全的在 agent/l0data/privacy.yaml；这里每一个都得在那份里（experiments/v0/test_logformat.py 查）。
         */
        val FALLBACK = PrivateApps(mapOf(
            "com.tencent.mm" to "微信",
            "com.tencent.mobileqq" to "QQ",
            "com.tencent.androidqqmail" to "QQ邮箱",
            "com.android.mms" to "短信",
            "com.eg.android.AlipayGphone" to "支付宝",
            "com.unionpay" to "云闪付",
            "com.finshell.wallet" to "钱包",
        ))

        private fun JsonElement.str(): String? = (this as? JsonPrimitive)?.takeIf { it.isString }?.contentOrNull

        /** 字都去掉：动作只留动作名和不是字的值，参数的值换成〈略〉，截图、录音、念给你的话、模型的输出都不留。 */
        fun redact(turn: Turn, apps: Set<String>): Turn {
            fun mask(o: JsonObject?): JsonObject? = o?.let {
                JsonObject(it.mapValues { (k, v) -> if (k != "action" && v is JsonPrimitive && v.isString) JsonPrimitive(MASK) else v })
            }
            val input = turn.input
            return turn.copy(
                input = input.copy(
                    text = "", audio = null, stt = input.stt?.copy(text = ""),
                    chars = input.chars ?: input.text.length,
                ),
                route = turn.route.map { h -> h.copy(slots = h.slots?.let { s -> JsonObject(s.mapValues { JsonPrimitive(MASK) }) }) },
                steps = turn.steps.map { s ->
                    s.copy(act = mask(s.act)!!, target = s.target?.copy(text = "", desc = ""), shot = null, note = "")
                },
                models = turn.models.map { it.copy(out = if (it.out == null) null else "") },
                gate = turn.gate?.copy(text = ""),
                outcome = turn.outcome.copy(reply = "", checked = null),
                privacy = PrivacyMark(true, (turn.privacy.apps + apps).distinct().sorted()),
            )
        }
    }
}
