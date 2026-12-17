package com.phonework.l2

/**
 * Data models for the dsh-Go inspired declarative PhonePlan runtime v1.
 */
data class ScreenElement(
    val id: Int,
    val label: String,
    val desc: String = "",
    val viewId: String = "",
    val role: String = "item",
    val clickable: Boolean = false,
    val editable: Boolean = false,
    val isPassword: Boolean = false,
    val showingHint: Boolean = false,
    val inputValue: String? = null,
    val parentId: Int? = null,
    val listId: Int? = null,
    val bounds: String = "",
)

data class ScreenObservation(
    val screenId: String,          // e.g. "s1", "s2" (main) or "b1" (background)
    val surface: String = "main",  // "main" or "background"
    val packageName: String,
    val activityName: String = "",
    val windowTitle: String = "",
    val complete: Boolean = true,
    val elements: List<ScreenElement>,
) {
    fun fingerprint(): String =
        "$packageName|$activityName|${elements.joinToString(";") { "${it.role}:${it.label}:${it.viewId}" }}"

    fun toPromptSummary(): String = buildString {
        appendLine("屏幕: $screenId ($surface) | 应用: $packageName${if (windowTitle.isNotEmpty()) " | 窗口: $windowTitle" else ""}")
        for (el in elements) {
            val safeLabel = SafetyGate.redactSensitiveText(el.label)
            val roleTag = "[${el.role}]"
            val idPart = if (el.viewId.isNotEmpty()) " vid=${el.viewId}" else ""
            val valPart = if (el.editable && !el.isPassword && el.inputValue != null) " val=\"${SafetyGate.redactSensitiveText(el.inputValue)}\"" else ""
            appendLine("#${el.id} $roleTag \"$safeLabel\"$idPart$valPart")
        }
    }.trimEnd()
}

sealed class TargetSelector {
    data class ByRef(val screen: String, val id: Int) : TargetSelector()
    data class ByLiteral(
        val text: String? = null,
        val desc: String? = null,
        val viewId: String? = null,
        val role: String? = null,
        val inContainer: TargetSelector? = null,
        val index: Int? = null,
    ) : TargetSelector()
}

sealed class PlanCondition {
    data class Exists(val selector: TargetSelector) : PlanCondition()
    data class Gone(val selector: TargetSelector) : PlanCondition()
    data class AppIs(val packageName: String) : PlanCondition()
    data object Changed : PlanCondition()
    data class TextEquals(val selector: TargetSelector, val text: String) : PlanCondition()
    data class AnyOf(val items: List<PlanCondition>) : PlanCondition()
    data class AllOf(val items: List<PlanCondition>) : PlanCondition()
}

sealed class PlanStep {
    abstract val expect: PlanCondition?
    abstract val optional: Boolean
    abstract val timeoutMs: Long?

    data class Open(
        val app: String? = null,
        val url: String? = null,
        val query: String? = null,
        override val expect: PlanCondition? = null,
        override val optional: Boolean = false,
        override val timeoutMs: Long? = null,
    ) : PlanStep()

    data class Tap(
        val on: TargetSelector,
        val longPress: Boolean = false,
        override val expect: PlanCondition? = null,
        override val optional: Boolean = false,
        override val timeoutMs: Long? = null,
    ) : PlanStep()

    data class Type(
        val text: String,
        val on: TargetSelector? = null,
        val submit: Boolean = false,
        override val expect: PlanCondition? = null,
        override val optional: Boolean = false,
        override val timeoutMs: Long? = null,
    ) : PlanStep()

    data class Scroll(
        val dir: String,
        val on: TargetSelector? = null,
        override val expect: PlanCondition? = null,
        override val optional: Boolean = false,
        override val timeoutMs: Long? = null,
    ) : PlanStep()

    data class Key(
        val key: String,
        override val expect: PlanCondition? = null,
        override val optional: Boolean = false,
        override val timeoutMs: Long? = null,
    ) : PlanStep()

    data class Wait(
        val until: PlanCondition,
        override val expect: PlanCondition? = null,
        override val optional: Boolean = false,
        override val timeoutMs: Long? = null,
    ) : PlanStep()

    data class Collect(
        val on: TargetSelector,
        val maxPages: Int = 5,
        val until: String? = null,
        override val expect: PlanCondition? = null,
        override val optional: Boolean = false,
        override val timeoutMs: Long? = null,
    ) : PlanStep()

    data class Read(
        override val expect: PlanCondition? = null,
        override val optional: Boolean = false,
        override val timeoutMs: Long? = null,
    ) : PlanStep()
}

data class PhonePlan(
    val screen: String = "main",
    val steps: List<PlanStep>,
    val warnings: List<String> = emptyList(),
)

enum class PlanOutcome {
    COMPLETED,
    NOT_FOUND,
    AMBIGUOUS,
    EXPECT_FAILED,
    SAFETY_BLOCKED,
    HANDBACK,
    TIMEOUT,
    CANCELLED,
    ERROR,
}

data class StepRecord(
    val index: Int,
    val action: String,
    val targetDesc: String = "",
    val skippedOptional: Boolean = false,
    val dismissedPopups: Int = 0,
)

data class PhonePlanResult(
    val outcome: PlanOutcome,
    val message: String,
    val completedSteps: Int,
    val stoppedAt: Int? = null,
    val stepRecords: List<StepRecord> = emptyList(),
    val collectedItems: List<String> = emptyList(),
    val dismissedPopups: List<String> = emptyList(),
    val candidates: List<String> = emptyList(),
    val finalScreen: ScreenObservation? = null,
    val warnings: List<String> = emptyList(),
    val handbackReason: String? = null,
)
