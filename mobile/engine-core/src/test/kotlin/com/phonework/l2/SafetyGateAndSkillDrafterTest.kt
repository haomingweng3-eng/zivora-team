package com.phonework.l2

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertNotNull
import kotlin.test.assertTrue

class SafetyGateAndSkillDrafterTest {

    @Test
    fun `safety gate hard-blocks financial apps, passwords, and payment buttons`() {
        val gate = SafetyGate(policy = ConfirmPolicy.ALWAYS_ALLOW)

        val alipayScreen = ScreenObservation("s1", "main", "com.eg.android.AlipayGphone", elements = emptyList())
        val d1 = gate.checkAction(alipayScreen, "tap")
        assertIs<SafetyDecision.Handback>(d1)
        assertEquals("blocked_financial_app", d1.reason)

        val shopScreen = ScreenObservation("s2", "main", "com.sankuai.meituan", elements = emptyList())
        val payBtn = ScreenElement(1, "立即支付 ¥38.5", role = "button", clickable = true)
        val d2 = gate.checkAction(shopScreen, "tap", payBtn)
        assertIs<SafetyDecision.Handback>(d2)
        assertEquals("payment_confirmation", d2.reason)

        val pwdInput = ScreenElement(2, "登录密码", role = "input", editable = true, isPassword = true)
        val d3 = gate.checkAction(shopScreen, "type", pwdInput)
        assertIs<SafetyDecision.Handback>(d3)
        assertEquals("password_or_otp", d3.reason)
    }

    @Test
    fun `safety gate redacts sensitive bank cards, IDs, and phone numbers`() {
        val raw = "卡号 6222021234567890123，身份证 31010119980512123X，手机 13812345678"
        val redacted = SafetyGate.redactSensitiveText(raw)
        assertTrue(redacted.contains("[卡号已打码]"))
        assertTrue(redacted.contains("[身份证已打码]"))
        assertTrue(redacted.contains("138****5678"))
    }

    @Test
    fun `safety gate supports three-tier confirmation and round allowlist`() {
        var promptCalls = 0
        val gate = SafetyGate(
            policy = ConfirmPolicy.ASK_EVERY_TIME,
            prompter = object : ConfirmationPrompter {
                override fun prompt(request: SafetyDecision.RequireConfirm): ConfirmChoice {
                    promptCalls++
                    return ConfirmChoice.ALLOW_FOR_ROUND
                }
            }
        )
        val wechat = ScreenObservation("s1", "main", "com.tencent.mm", elements = emptyList())
        val sendBtn = ScreenElement(1, "发送", role = "button", clickable = true)

        assertIs<SafetyDecision.Allow>(gate.checkAction(wechat, "tap", sendBtn))
        assertIs<SafetyDecision.Allow>(gate.checkAction(wechat, "tap", sendBtn))
        assertEquals(1, promptCalls) // 2nd tap in same round allowed without re-prompting
    }

    @Test
    fun `skill drafter lifecycle transitions from draft to trial, active, and auto-disabled`() {
        val store = PhoneSkillStore()
        val steps = listOf(
            StepRecord(0, "open", "com.sankuai.meituan"),
            StepRecord(1, "tap", "搜索"),
            StepRecord(2, "type", "「轻食沙拉」"),
            StepRecord(3, "tap", "加入购物车"),
        )

        val draft = store.draftFromCompletedTask("在美团搜「轻食沙拉」并加购 35元", "com.sankuai.meituan", steps)
        assertNotNull(draft)
        assertEquals(SkillStatus.PENDING_DRAFT, draft.status)
        assertTrue(draft.markdownBody.contains("<关键词>"))
        assertTrue(draft.markdownBody.contains("<数值>"))

        val trial = store.acceptDraft(draft.id)
        assertEquals(SkillStatus.TRIAL, trial?.status)

        val active = store.recordGradableRun(draft.id, succeeded = true)
        assertEquals(SkillStatus.ACTIVE, active?.status)

        // 3 failures out of last 5 gradable runs -> auto DISABLED
        store.recordGradableRun(draft.id, succeeded = false)
        store.recordGradableRun(draft.id, succeeded = false)
        val disabled = store.recordGradableRun(draft.id, succeeded = false)
        assertEquals(SkillStatus.DISABLED, disabled?.status)

        val restored = store.restoreDisabled(draft.id)
        assertEquals(SkillStatus.TRIAL, restored?.status)
    }
}
