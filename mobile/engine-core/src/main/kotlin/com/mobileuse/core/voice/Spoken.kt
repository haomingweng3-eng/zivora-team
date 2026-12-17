package com.mobileuse.core.voice

import com.mobileuse.core.l0.Dev
import com.mobileuse.core.l0.Env
import com.mobileuse.core.l0.PageMap
import com.mobileuse.core.l0.Sel
import com.mobileuse.core.l0.Ui

/**
 * 一句话做完以后念给你听的那句（项目计划 11/7～11/9：交还时念清楚停在哪、为什么）。
 * - 做完的、会话层自己回的：照原话念；
 * - 交还的：原话一般已经说了为什么（L2 的提示词要它说清停在哪、为什么、你接下来做什么，闸门、L0 的也是），
 *   原话里没提现在在哪个 App 的，补一句「现在停在某某」；原话是空的，按 reason 说为什么；
 * - 停下的、没做成的：说没做成、为什么，再说现在停在哪（没做成时手机往往停在半路上）。
 */
object Spoken {
    /** 现在停在哪：App 的名字，页面地图认得的再加上页名（「高德地图的路线页」）。 */
    class Place(val app: String, val page: String?) {
        override fun toString(): String = if (page.isNullOrEmpty()) app else "${app}的$page"
    }

    /** reason → 念给你听的为什么（和循环、闸门里的 reason 一样，见 docs/architecture/logging.md 第四节）。 */
    val WHY: Map<String, String> = mapOf(
        "payment" to "要付钱，得你自己确认",
        "login" to "要登录",
        "verification" to "要输验证码或者拖滑块",
        "permission" to "系统在问要不要给权限",
        "agreement" to "要同意协议",
        "irreversible" to "这一步做了改不回来，要你确认",
        "financial_app" to "银行、支付这类 App 我不碰",
        "private_app" to "这个 App 我不碰",
        "app_disallowed" to "这个 App 不让我操作",
        "risk_warning" to "App 弹了风险提示，要你自己看",
        "unverifiable" to "我核对不了做没做成",
        "secure_screen" to "这一页不让截图，我看不见",
        "max_steps" to "走了很多步还没做完",
        "stuck" to "点了没反应，一直在绕",
        "api_error" to "连不上模型",
        "account_error" to "模型的账号出了问题",
        "device_error" to "读不了屏幕",
        "no_window" to "读不了屏幕",
        "crash" to "程序出错了",
        "invalid" to "模型的回答我看不懂",
        "not_found" to "没找到要点的地方",
        "no_model" to "这句要模型来做，可模型没开",
    )

    /** 念哪句：status 是这一句怎么结束的（Session.Turn 的 status，交给 L2 的是循环的 end）。 */
    fun reply(status: String, message: String, reason: String?, where: Place?): String {
        val msg = message.trim()
        val at = where?.let { "现在停在$it。" }.orEmpty()
        return when (status) {
            "done" -> end(msg.ifEmpty { "做好了" })
            "repeat", "busy", "answered", "unknown", "handover" -> end(msg.ifEmpty { "这句我还不会做" })
            "handback" -> {
                val head = end(msg.ifEmpty { WHY[reason]?.let { "这一步交给你：$it" } ?: "这一步交给你" })
                if (where != null && where.app !in head) head + at else head
            }
            "stopped" -> end(msg.ifEmpty { "停下了" }) + at
            "unverified" -> "我不确定做成了没有。" + (if (msg.isNotEmpty()) end(msg) else "") + at
            else -> "没做成" + (WHY[reason ?: status]?.let { "：$it" } ?: "") + "。" + (if (msg.isNotEmpty()) end(msg) else "") + at
        }
    }

    /** 现在停在哪（读一次当前界面；有页面地图的 App 再读一次控件树认页）。读不出来回 null。 */
    fun where(env: Env): Place? = try {
        val cur = Ui(env).current()
        val pkg = cur.pkg
        when {
            pkg.isEmpty() -> null
            "launcher" in pkg.lowercase() -> Place("桌面", null)
            else -> {
                val app = Dev.labels(env.phone).entries.firstOrNull { it.value == pkg }?.key ?: pkg
                val page = if (pkg in env.data.pages) runCatching {
                    PageMap.load(env.data, pkg).which(Sel.parse(Dev.dumpUi(env.phone)), cur.activity, env.phone.width, env.phone.height)
                }.getOrNull() else null
                Place(app, page)
            }
        }
    } catch (e: Exception) {
        null
    }

    private fun end(s: String): String = if (s.isEmpty() || s.last() in "。！？!?…」”") s else "$s。"
}
