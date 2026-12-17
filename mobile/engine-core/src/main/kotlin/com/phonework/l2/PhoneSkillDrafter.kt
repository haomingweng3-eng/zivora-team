package com.phonework.l2

import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json

/**
 * Self-evolving mobile skill drafter & lifecycle store ported from dsh-Go (`phone/skills/`).
 *
 * When L2 solves a complex/unknown task cleanly (>= 3 accepted steps, no handback/cancel):
 * 1. Drafts a 5-section natural language skill document with redacted/parameterized entities.
 * 2. Enters PENDING_DRAFT -> user accepts -> TRIAL -> 1 real success -> ACTIVE.
 * 3. If 3 of the last 5 gradable uses fail -> auto DISABLED.
 * 4. Stable ACTIVE skills compile into deterministic parameterized replay plans to accelerate L0/L1.
 */
enum class SkillStatus {
    PENDING_DRAFT,
    TRIAL,
    ACTIVE,
    DISABLED,
}

@Serializable
data class PhoneSkill(
    val id: String,               // e.g. "phone-meituan-order"
    val title: String,
    val appPackage: String,
    val status: SkillStatus,
    val markdownBody: String,
    val parameters: List<String>,
    val replayStepsTemplate: List<String>,
    val recentOutcomes: List<Boolean> = emptyList(), // true=success, false=failure (gradable runs only)
)

class PhoneSkillStore {
    private val skills = linkedMapOf<String, PhoneSkill>()

    fun all(): List<PhoneSkill> = skills.values.toList()
    fun get(id: String): PhoneSkill? = skills[id]

    fun serializeJson(): String = Json.encodeToString(all())

    fun loadJson(json: String) {
        val restored = Json.decodeFromString<List<PhoneSkill>>(json)
        skills.clear()
        restored.associateByTo(skills) { it.id }
    }

    // A package alone is insufficient evidence to grade a skill. Prefer a single
    // matching template, even when the task starts on the launcher.
    fun matchForGoal(goal: String, currentPackage: String = ""): List<PhoneSkill> {
        fun normalize(text: String) = text.lowercase().filterNot { it.isWhitespace() }
        val target = normalize(parameterizeText(goal, mutableListOf()))
        if (target.isEmpty()) return emptyList()
        return activeForContext(Int.MAX_VALUE).mapNotNull { skill ->
            val title = normalize(skill.title)
            if (title.isEmpty() || title !in target) return@mapNotNull null
            if (title != target && title.length < 3) return@mapNotNull null
            skill to title.length
        }.sortedWith(compareByDescending<Pair<PhoneSkill, Int>> { it.second }
            .thenByDescending { it.first.appPackage == currentPackage })
            .take(1).map { it.first }
    }

    fun activeForContext(maxItems: Int = 40): List<PhoneSkill> =
        skills.values
            .filter { it.status == SkillStatus.ACTIVE || it.status == SkillStatus.TRIAL }
            .take(maxItems)

    /**
     * Draft a new skill from a completed L2 execution trace if it meets dsh-Go rules:
     * - outcome == COMPLETED
     * - >= 3 accepted non-skipped steps
     * - no existing active skill already solved this run
     */
    fun draftFromCompletedTask(
        goal: String,
        appPackage: String,
        records: List<StepRecord>,
        usedExistingSkill: Boolean = false,
    ): PhoneSkill? {
        if (usedExistingSkill) return null
        val effectiveSteps = records.filter { !it.skippedOptional && it.action != "read" }
        if (effectiveSteps.size < 3) return null

        val params = mutableListOf<String>()
        val sanitizedGoal = parameterizeText(goal, params)
        val slug = buildSlug(appPackage, effectiveSteps.firstOrNull()?.action ?: "task")
        val baseId = "phone-$slug"
        // Different goals often start with the same open action.
        var id = baseId
        var suffix = 2
        while (id in skills && skills[id]?.title != sanitizedGoal.take(32)) {
            id = "$baseId-${suffix++}"
        }

        val stepsSection = effectiveSteps.mapIndexed { i, step ->
            "${i + 1}. 执行 `${step.action}` → ${parameterizeText(step.targetDesc, params)}"
        }.joinToString("\n")

        val md = buildString {
            appendLine("# $id: $sanitizedGoal")
            appendLine()
            appendLine("## 入口")
            appendLine("- 目标应用：`$appPackage`")
            appendLine()
            appendLine("## 步骤")
            appendLine(stepsSection)
            appendLine()
            appendLine("## 容易出错的地方")
            appendLine("- 遇到开屏广告或升级弹窗时使用 optional 跳过。")
            appendLine()
            appendLine("## 怎样算办成")
            appendLine("- 到达预期结果页且核心后置条件 `expect` 成立。")
            appendLine()
            appendLine("## 什么时候停下交给你")
            appendLine("- 遇到登录、验证码、密码框或最终付款确认按钮时立即交还。")
        }

        val draft = PhoneSkill(
            id = id,
            title = sanitizedGoal.take(32),
            appPackage = appPackage,
            status = SkillStatus.PENDING_DRAFT,
            markdownBody = md,
            parameters = params.distinct(),
            replayStepsTemplate = effectiveSteps.map { "${it.action}:${parameterizeText(it.targetDesc, mutableListOf())}" },
        )
        // Do not overwrite an already accepted/active skill silently
        if (skills[id]?.status in setOf(SkillStatus.TRIAL, SkillStatus.ACTIVE)) {
            return null
        }
        skills[id] = draft
        return draft
    }

    fun acceptDraft(id: String): PhoneSkill? {
        val s = skills[id] ?: return null
        if (s.status != SkillStatus.PENDING_DRAFT) return s
        val updated = s.copy(status = SkillStatus.TRIAL)
        skills[id] = updated
        return updated
    }

    fun discardDraft(id: String): Boolean {
        val s = skills[id] ?: return false
        if (s.status != SkillStatus.PENDING_DRAFT) return false
        skills.remove(id)
        return true
    }

    /**
     * Record a gradable real-world outcome (model/network errors or user cancels must NOT call this).
     */
    fun recordGradableRun(id: String, succeeded: Boolean): PhoneSkill? {
        val s = skills[id] ?: return null
        val history = (s.recentOutcomes + succeeded).takeLast(5)
        val nextStatus = when {
            s.status == SkillStatus.TRIAL && succeeded -> SkillStatus.ACTIVE
            history.count { !it } >= 3 -> SkillStatus.DISABLED
            else -> s.status
        }
        val updated = s.copy(status = nextStatus, recentOutcomes = history)
        skills[id] = updated
        return updated
    }

    fun restoreDisabled(id: String): PhoneSkill? {
        val s = skills[id] ?: return null
        val updated = s.copy(status = SkillStatus.TRIAL, recentOutcomes = emptyList())
        skills[id] = updated
        return updated
    }

    companion object {
        private val QUOTED_RE = Regex("[\"“”'「」]([^\"“”'「」]{1,32})[\"“”'「」]")
        private val AMOUNT_RE = Regex("(?:¥|\\$|￥)?\\d+(?:\\.\\d+)?(?:元|块)?")

        private fun parameterizeText(raw: String, outParams: MutableList<String>): String {
            var text = SafetyGate.redactSensitiveText(raw)
            text = QUOTED_RE.replace(text) {
                outParams.add("关键词")
                "<关键词>"
            }
            text = AMOUNT_RE.replace(text) {
                outParams.add("数值")
                "<数值>"
            }
            return text
        }

        private fun buildSlug(appPackage: String, action: String): String {
            val shortApp = appPackage.substringAfterLast('.').lowercase().replace(Regex("[^a-z0-9]"), "")
            val cleanAction = action.lowercase().replace(Regex("[^a-z0-9]"), "")
            return "${shortApp.ifEmpty { "app" }}-${cleanAction.ifEmpty { "flow" }}"
        }
    }
}
