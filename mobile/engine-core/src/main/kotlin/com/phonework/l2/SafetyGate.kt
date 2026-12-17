package com.phonework.l2

/**
 * Unified SafetyGate fusing `morning-cml/mobile-use` (Safety.kt) and `ccch1mneyyy/dsh-Go` (SafetyGate.kt).
 *
 * Non-negotiable invariants:
 * 1. Payment/banking apps, password/OTP inputs, and OS permission dialogs ALWAYS hand back to user.
 * 2. High-impact actions (send message, submit order, delete, install) require explicit 3-tier confirmation.
 * 3. Bank card numbers and national IDs are redacted BEFORE screen text ever reaches an LLM.
 */
enum class ConfirmPolicy {
    ASK_EVERY_TIME,
    ONCE_PER_TASK,
    ALWAYS_ALLOW,
}

enum class ConfirmChoice {
    ALLOW_ONCE,
    ALLOW_FOR_ROUND,
    CANCEL,
}

sealed class SafetyDecision {
    data object Allow : SafetyDecision()
    data class RequireConfirm(
        val actionSummary: String,
        val appPackage: String,
        val riskTag: String,
    ) : SafetyDecision()

    data class Handback(
        val reason: String,
        val userMessage: String,
    ) : SafetyDecision()
}

interface ConfirmationPrompter {
    fun prompt(request: SafetyDecision.RequireConfirm): ConfirmChoice
}

class SafetyGate(
    var policy: ConfirmPolicy = ConfirmPolicy.ASK_EVERY_TIME,
    val blockedPackages: Set<String> = DEFAULT_BLOCKED_PACKAGES,
    val guardedPackages: Set<String> = DEFAULT_GUARDED_PACKAGES,
    val prompter: ConfirmationPrompter? = null,
) {
    private val roundAllowedApps = mutableSetOf<String>()

    fun resetRound() {
        roundAllowedApps.clear()
    }

    fun checkAction(
        screen: ScreenObservation,
        action: String,
        target: ScreenElement? = null,
        targetPackageOverride: String? = null,
    ): SafetyDecision {
        val pkg = targetPackageOverride ?: screen.packageName

        // 1. Hard Redline: Banking & payment apps are strictly off-limits
        if (pkg in blockedPackages) {
            return SafetyDecision.Handback(
                reason = "blocked_financial_app",
                userMessage = "涉及金融或支付应用（$pkg），为保护资金安全已交还给你本人操作。",
            )
        }

        // 2. Hard Redline: System permission / installer / security dialogs
        if (pkg in SYSTEM_SECURITY_PACKAGES || PERMISSION_TITLE_RE.containsMatchIn(screen.windowTitle)) {
            return SafetyDecision.Handback(
                reason = "system_permission_dialog",
                userMessage = "检测到系统权限或安全确认弹窗（${screen.windowTitle.ifEmpty { pkg }}），需要你亲自确认。",
            )
        }

        // 3. Hard Redline: Password / OTP / Payment target elements
        if (target != null) {
            if (target.isPassword || PASSWORD_OR_OTP_RE.containsMatchIn(target.label + " " + target.desc)) {
                return SafetyDecision.Handback(
                    reason = "password_or_otp",
                    userMessage = "检测到密码或验证码输入框，请由你本人输入完成后点「继续」。",
                )
            }
            if (PAYMENT_KEYWORD_RE.containsMatchIn(target.label + " " + target.desc)) {
                return SafetyDecision.Handback(
                    reason = "payment_confirmation",
                    userMessage = "检测到付款或下单确认按钮（“${target.label}”），已暂停并交还给你核对付款。",
                )
            }
        }

        // 4. Sensitive actions requiring 3-tier confirmation (send / delete / add-to-cart / guarded apps)
        val isSensitiveTap = action == "tap" && target != null &&
            SENSITIVE_ACTION_RE.containsMatchIn(target.label + " " + target.desc)
        val isGuardedInteraction = pkg in guardedPackages && action in setOf("tap", "type")

        if (isSensitiveTap || isGuardedInteraction) {
            if (policy == ConfirmPolicy.ALWAYS_ALLOW) return SafetyDecision.Allow
            if (policy == ConfirmPolicy.ONCE_PER_TASK && pkg in roundAllowedApps) return SafetyDecision.Allow
            if (pkg in roundAllowedApps) return SafetyDecision.Allow

            val summary = if (target != null) {
                "在 $pkg 中执行 $action：「${redactSensitiveText(target.label)}」"
            } else {
                "在 $pkg 中执行 $action"
            }
            val req = SafetyDecision.RequireConfirm(
                actionSummary = summary,
                appPackage = pkg,
                riskTag = if (isSensitiveTap) "sensitive_action" else "guarded_app",
            )

            val choice = prompter?.prompt(req) ?: return req
            return when (choice) {
                ConfirmChoice.ALLOW_ONCE -> SafetyDecision.Allow
                ConfirmChoice.ALLOW_FOR_ROUND -> {
                    roundAllowedApps.add(pkg)
                    SafetyDecision.Allow
                }
                ConfirmChoice.CANCEL -> SafetyDecision.Handback(
                    reason = "user_cancelled",
                    userMessage = "你取消了本次操作（$summary）。",
                )
            }
        }

        return SafetyDecision.Allow
    }

    companion object {
        val DEFAULT_BLOCKED_PACKAGES = setOf(
            "com.eg.android.AlipayGphone",
            "com.unionpay",
            "com.icbc",
            "com.chinamworld.main",
            "cmb.pb",
        )

        val DEFAULT_GUARDED_PACKAGES = setOf(
            "com.tencent.mm",          // 微信默认敏感
            "com.android.mms",         // 短信
        )

        private val SYSTEM_SECURITY_PACKAGES = setOf(
            "com.google.android.permissioncontroller",
            "com.android.permissioncontroller",
            "com.android.packageinstaller",
            "com.oplus.securitypermission",
        )

        private val PERMISSION_TITLE_RE = Regex("允许.+使用|权限|安装未知应用")
        private val PASSWORD_OR_OTP_RE = Regex("密码|验证码|口令|支付密码|PIN|OTP|password", RegexOption.IGNORE_CASE)
        private val PAYMENT_KEYWORD_RE = Regex("立即支付|确认付款|去结算|提交订单|确认支付|免密支付|转账|发红包")
        private val SENSITIVE_ACTION_RE = Regex("发送|发布|删除|清空|注销|卸载|加入购物车|加购|下单|提交")

        private val BANK_CARD_RE = Regex("\\b(?:\\d[ -]?){16,19}\\b")
        private val CN_ID_RE = Regex("\\b[1-9]\\d{5}(?:19|20)\\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\\d|3[01])\\d{3}[0-9Xx]\\b")
        private val PHONE_RE = Regex("\\b1[3-9]\\d{9}\\b")

        fun redactSensitiveText(raw: String): String {
            var s = CN_ID_RE.replace(raw, "[身份证已打码]")
            s = BANK_CARD_RE.replace(s, "[卡号已打码]")
            s = PHONE_RE.replace(s) { m -> "${m.value.take(3)}****${m.value.takeLast(4)}" }
            return s
        }
    }
}
