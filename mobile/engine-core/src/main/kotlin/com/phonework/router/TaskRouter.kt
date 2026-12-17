package com.phonework.router

/**
 * End-cloud Task Router deciding whether a user utterance executes on:
 * - PHONE_L0_L1: Fast deterministic local Android execution (< 30ms parse via mobile-use L0/OwnL1)
 * - PHONE_L2:    Complex/unknown third-party phone App execution (dsh-Go inspired DshL2Runner)
 * - CLOUD_VM:    Persistent Cloud Computer (phone-workspace-agent / Grok Bot VM)
 * - HYBRID:      Cross-device pipeline (Phone capture/calendar <-> Cloud VM docs/email)
 */
enum class ExecutionRoute {
    PHONE_L0_L1,
    PHONE_L2,
    CLOUD_VM,
    HYBRID,
}

data class RouterInput(
    val text: String,
    val currentBotId: String = "bot-guide",
    val hasAttachments: Boolean = false,
    val installedPhoneApps: Set<String> = DEFAULT_PHONE_APPS,
    val localL0L1MatchedSkill: String? = null,
    val localL0L1Confidence: Double = 0.0,
) {
    companion object {
        val DEFAULT_PHONE_APPS = setOf(
            "微信", "美团", "淘宝", "拼多多", "小红书", "抖音", "高德地图", "高德",
            "滴滴", "支付宝", "铁路12306", "12306", "携程", "去哪儿", "飞猪",
            "京东", "饿了么", "大众点评", "哔哩哔哩", "B站", "知乎", "微博", "QQ",
        )
    }
}

data class SubtaskStep(
    val order: Int,
    val target: ExecutionRoute,
    val summary: String,
)

data class RouteDecision(
    val route: ExecutionRoute,
    val confidence: Double,
    val reason: String,
    val targetBotId: String,
    val subtasks: List<SubtaskStep> = emptyList(),
)

object TaskRouter {
    private val L0_FAST_KEYWORDS = Regex("闹钟|倒计时|计时器|手电筒|音量|亮度|电量|农历|导航到|导航去|打开设置|念一下|读屏")
    private val CALENDAR_KEYWORD = Regex("日历|日程|提醒我")
    private val EXPLICIT_CLOUD_KEYWORDS = Regex("在电脑上|在云电脑|用电脑|云端电脑|电脑上|电脑里|云浏览器", RegexOption.IGNORE_CASE)
    private val EXPLICIT_PHONE_KEYWORDS = Regex("在手机上|用手机|手机上|手机里|手机打开|本机打开|在安卓上", RegexOption.IGNORE_CASE)
    private val CLOUD_LOGIN_KEYWORDS = Regex("登录|登入|注册|扫码|二维码|账号密码|密码箱|验证码", RegexOption.IGNORE_CASE)
    private val CLOUD_KEYWORDS = Regex("pdf|word|excel|ppt|做表|表格|文档|报告|清单|邮件草稿|发邮件|邮件|邮箱|网页|网站|代码|脚本|训练|显存|loss|watchdog|调研|比价表|定时盯|后台监控", RegexOption.IGNORE_CASE)
    private val PHONE_COMPLEX_KEYWORDS = Regex("加购|下单|点外卖|打车|发微信|微信群|朋友圈|点赞|评论|收藏|在手机上|用手机|手机打开|查订单|回微信")

    fun route(input: RouterInput): RouteDecision {
        val text = input.text.trim()

        val explicitCloud = EXPLICIT_CLOUD_KEYWORDS.containsMatchIn(text)
        val explicitPhone = EXPLICIT_PHONE_KEYWORDS.containsMatchIn(text)
        if (explicitCloud && !explicitPhone) {
            return RouteDecision(
                route = ExecutionRoute.CLOUD_VM,
                confidence = 0.96,
                reason = "用户明确指定在电脑/云电脑端执行",
                targetBotId = input.currentBotId,
            )
        }
        if (CLOUD_LOGIN_KEYWORDS.containsMatchIn(text) && !explicitPhone) {
            return RouteDecision(
                route = ExecutionRoute.CLOUD_VM,
                confidence = 0.94,
                reason = "登录/注册/扫码操作默认在云电脑持久浏览器中完成",
                targetBotId = input.currentBotId,
            )
        }

        // Step 0: Zero-latency local L0/OwnL1 hit -> always run locally on Phone L0/L1
        if (input.localL0L1MatchedSkill != null && input.localL0L1Confidence >= 0.85 && !CLOUD_KEYWORDS.containsMatchIn(text)) {
            return RouteDecision(
                route = ExecutionRoute.PHONE_L0_L1,
                confidence = input.localL0L1Confidence,
                reason = "本地 L0/L1 高置信度命中技能 ${input.localL0L1MatchedSkill}，本机极速执行",
                targetBotId = input.currentBotId,
            )
        }

        val mentionsPhoneApp = input.installedPhoneApps.any { text.contains(it) }
        val wantsL0Fast = L0_FAST_KEYWORDS.containsMatchIn(text) || CALENDAR_KEYWORD.containsMatchIn(text)
        val wantsPhoneL2 = mentionsPhoneApp || PHONE_COMPLEX_KEYWORDS.containsMatchIn(text)
        val wantsCloud = input.hasAttachments || CLOUD_KEYWORDS.containsMatchIn(text)

        // Hybrid pipeline: needs BOTH phone action (app/calendar) AND cloud VM artifact/document work
        if (wantsCloud && (wantsPhoneL2 || CALENDAR_KEYWORD.containsMatchIn(text))) {
            val subtasks = buildList {
                var step = 1
                if (wantsPhoneL2) {
                    add(SubtaskStep(step++, ExecutionRoute.PHONE_L2, "在手机本地 App 读取上下文或通知"))
                }
                add(SubtaskStep(step++, ExecutionRoute.CLOUD_VM, "在云端电脑整理资料、生成文档/邮件草稿"))
                if (CALENDAR_KEYWORD.containsMatchIn(text)) {
                    add(SubtaskStep(step, ExecutionRoute.PHONE_L0_L1, "经确认后写入手机本机日历"))
                }
            }
            return RouteDecision(
                route = ExecutionRoute.HYBRID,
                confidence = 0.91,
                reason = "任务同时涉及手机本地能力与云端电脑文档/长任务，启用端云协同流水线",
                targetBotId = input.currentBotId,
                subtasks = subtasks,
            )
        }

        // Pure Phone L2 (unknown/multi-step third-party App interaction)
        if (wantsPhoneL2) {
            return RouteDecision(
                route = ExecutionRoute.PHONE_L2,
                confidence = 0.90,
                reason = "涉及手机第三方应用界面交互，交给 dsh-Go 架构 DshL2Runner 执行",
                targetBotId = input.currentBotId,
            )
        }

        // Pure Phone L0/L1 fast deterministic action
        if (wantsL0Fast) {
            return RouteDecision(
                route = ExecutionRoute.PHONE_L0_L1,
                confidence = 0.93,
                reason = "命中系统原生能力（闹钟/日历/导航/设备控制），走手机 L0/L1 极速通道",
                targetBotId = input.currentBotId,
            )
        }

        // Default to Cloud Computer (Grok Bot VM)
        val inferredBot = when {
            text.contains("训练") || text.contains("loss") || text.contains("map") -> "bot-training"
            text.contains("机票") || text.contains("酒店") || text.contains("行程") -> "bot-travel"
            text.contains("发票") || text.contains("报销") || text.contains("账单") -> "bot-finance"
            else -> input.currentBotId
        }
        return RouteDecision(
            route = ExecutionRoute.CLOUD_VM,
            confidence = 0.88,
            reason = "长耗时、文档处理或持续云端任务，交给 Grok Bot 云端电脑工作区推进",
            targetBotId = inferredBot,
        )
    }
}
