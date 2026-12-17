package com.phonework.l2

import java.util.concurrent.atomic.AtomicBoolean

/**
 * Platform driver interface bridging PhonePlanRunner directly to `morning-cml/mobile-use`'s
 * `LocalPhone` / `V0Service` (or a mock driver in JVM unit tests).
 */
interface PhoneDriver {
    fun readScreen(surface: String = "main"): ScreenObservation
    fun resolvePackage(app: String): String? = app
    fun searchApp(pkg: String, query: String): Boolean = false
    fun openApp(app: String, surface: String = "main"): Boolean
    fun openUrl(url: String, surface: String = "main"): Boolean
    fun tap(element: ScreenElement, longPress: Boolean = false, surface: String = "main"): Boolean
    fun typeText(text: String, target: ScreenElement?, submit: Boolean, surface: String = "main"): Boolean
    fun scroll(dir: String, target: ScreenElement?, surface: String = "main"): Boolean
    fun pressKey(key: String, surface: String = "main"): Boolean
    fun waitNextObservation(surface: String = "main", maxWaitMs: Long = 350L): ScreenObservation
    fun listApps(query: String = ""): List<String> = emptyList()
}

/**
 * Executes a validated declarative [PhonePlan] locally step-by-step.
 * Mirrors dsh-Go's `phone/runtime/` contract:
 * - Every action goes through [SafetyGate] first.
 * - `ByRef` selectors only resolve against the last 2 full observations (prevents stale-frame taps).
 * - Low-risk popups ("跳过", "以后再说", "我知道了") are automatically dismissed while waiting (max 3/step).
 * - Never guesses on 0 matches (`NOT_FOUND`) or >1 matches without index (`AMBIGUOUS`).
 */
class PhonePlanRunner(
    private val driver: PhoneDriver,
    private val safetyGate: SafetyGate = SafetyGate(),
    private val autoDismissPopups: Boolean = true,
) {
    private val recentScreens = ArrayDeque<ScreenObservation>(2)

    fun rememberObservation(obs: ScreenObservation) {
        if (recentScreens.lastOrNull()?.screenId == obs.screenId) {
            recentScreens.removeLast()
        } else if (recentScreens.size >= 2) {
            recentScreens.removeFirst()
        }
        recentScreens.addLast(obs)
    }

    fun execute(
        plan: PhonePlan,
        stopFlag: AtomicBoolean = AtomicBoolean(false),
        onProgress: ((stepIndex: Int, summary: String) -> Unit)? = null,
    ): PhonePlanResult {
        val surface = plan.screen
        var current = driver.readScreen(surface).also { rememberObservation(it) }
        val records = mutableListOf<StepRecord>()
        val collected = linkedSetOf<String>()
        val dismissedAll = mutableListOf<String>()

        for ((idx, step) in plan.steps.withIndex()) {
            if (stopFlag.get()) {
                return PhonePlanResult(
                    outcome = PlanOutcome.CANCELLED,
                    message = "任务已被用户或熄屏中断。",
                    completedSteps = records.size,
                    stoppedAt = idx,
                    stepRecords = records,
                    collectedItems = collected.toList(),
                    dismissedPopups = dismissedAll,
                    finalScreen = current,
                    warnings = plan.warnings,
                )
            }

            val beforeFingerprint = current.fingerprint()
            var stepPopupsDismissed = 0

            // Handle optional popup auto-dismiss before locating target if needed
            when (step) {
                is PlanStep.Read -> {
                    onProgress?.invoke(idx, "读取当前屏幕")
                    current = driver.readScreen(surface).also { rememberObservation(it) }
                    records.add(StepRecord(idx, "read", current.packageName))
                }

                is PlanStep.Open -> {
                    val targetDesc = step.app ?: step.url ?: ""
                    onProgress?.invoke(idx, "打开 $targetDesc")
                    val pkg = step.app?.let(driver::resolvePackage)
                    if (step.app != null && pkg == null) {
                        return PhonePlanResult(PlanOutcome.NOT_FOUND, "未找到唯一的应用，先用 apps 核对包名。",
                            records.size, idx, records, finalScreen = current)
                    }
                    val safety = safetyGate.checkAction(current, "open", targetPackageOverride = pkg)
                    checkSafety(safety, idx, records, collected, dismissedAll, current, plan.warnings)?.let { return it }

                    val direct = step.query != null && surface == "main" && pkg != null && driver.searchApp(pkg, step.query)
                    val ok = if (pkg != null) {
                        direct || (step.query != null && current.packageName == pkg) || driver.openApp(pkg, surface)
                    } else {
                        driver.openUrl(step.url!!, surface)
                    }
                    if (!ok) {
                        return PhonePlanResult(
                            outcome = PlanOutcome.ERROR,
                            message = "无法打开目标：$targetDesc",
                            completedSteps = records.size,
                            stoppedAt = idx,
                            stepRecords = records,
                            collectedItems = collected.toList(),
                            dismissedPopups = dismissedAll,
                            finalScreen = current,
                            warnings = plan.warnings,
                        )
                    }
                    current = driver.waitNextObservation(surface).also { rememberObservation(it) }
                    if (step.query != null && pkg != null) {
                        // The first tree can still belong to the launcher or a previous result.
                        val start = System.nanoTime()
                        val timeout = (step.timeoutMs ?: 2200L).coerceIn(0L, 5000L)
                        fun matched() = current.packageName == pkg && current.fingerprint() != beforeFingerprint && current.elements.any {
                            !it.isPassword && !it.editable && it.label.contains(step.query, ignoreCase = true)
                        }
                        while (!stopFlag.get() && !matched() && (direct || current.packageName != pkg)
                            && (System.nanoTime() - start) / 1_000_000 < timeout) {
                            if (safetyGate.checkAction(current, "read") is SafetyDecision.Handback) break
                            current = driver.waitNextObservation(surface, 250L).also { rememberObservation(it) }
                        }
                        if (stopFlag.get()) return PhonePlanResult(PlanOutcome.CANCELLED, "已停止。", records.size, idx, records)
                        if (!direct || !matched()) {
                            return PhonePlanResult(PlanOutcome.EXPECT_FAILED,
                                "未核实搜索结果。检查当前应用和搜索控件，依照页面继续，不重复直达。",
                                records.size, idx, records, finalScreen = current)
                        }
                        records.add(StepRecord(idx, "search", targetDesc))
                    } else records.add(StepRecord(idx, "open", targetDesc))
                }

                is PlanStep.Tap -> {
                    val res = resolveWithPopupRetry(step.on, current, surface, stepPopupsDismissed, dismissedAll)
                    current = res.screen
                    stepPopupsDismissed = res.popupsDismissed

                    when (res.resolution) {
                        is Resolution.NotFound -> {
                            if (step.optional) {
                                records.add(StepRecord(idx, "tap", "optional-skipped", skippedOptional = true, dismissedPopups = stepPopupsDismissed))
                                continue
                            }
                            return PhonePlanResult(
                                outcome = PlanOutcome.NOT_FOUND,
                                message = "第 ${idx + 1} 步未找到点击目标：${step.on}",
                                completedSteps = records.size,
                                stoppedAt = idx,
                                stepRecords = records,
                                collectedItems = collected.toList(),
                                dismissedPopups = dismissedAll,
                                finalScreen = current,
                                warnings = plan.warnings,
                            )
                        }
                        is Resolution.Ambiguous -> {
                            return PhonePlanResult(
                                outcome = PlanOutcome.AMBIGUOUS,
                                message = "第 ${idx + 1} 步点击目标有多个候选项，拒绝盲点。",
                                completedSteps = records.size,
                                stoppedAt = idx,
                                stepRecords = records,
                                collectedItems = collected.toList(),
                                dismissedPopups = dismissedAll,
                                candidates = res.resolution.candidates.map { "#${it.id}[${it.role}] ${it.label}" },
                                finalScreen = current,
                                warnings = plan.warnings,
                            )
                        }
                        is Resolution.Found -> {
                            val target = res.resolution.element
                            onProgress?.invoke(idx, "点击「${target.label}」")
                            val safety = safetyGate.checkAction(current, "tap", target)
                            checkSafety(safety, idx, records, collected, dismissedAll, current, plan.warnings)?.let { return it }

                            val tapped = driver.tap(target, step.longPress, surface)
                            current = driver.waitNextObservation(surface).also { rememberObservation(it) }
                            if (!tapped) {
                                return PhonePlanResult(
                                    outcome = PlanOutcome.ERROR,
                                    message = "第 ${idx + 1} 步点击「${target.label}」未生效",
                                    completedSteps = records.size,
                                    stoppedAt = idx,
                                    stepRecords = records,
                                    collectedItems = collected.toList(),
                                    dismissedPopups = dismissedAll,
                                    finalScreen = current,
                                    warnings = plan.warnings,
                                )
                            }
                            records.add(StepRecord(idx, "tap", target.label, dismissedPopups = stepPopupsDismissed))
                        }
                    }
                }

                is PlanStep.Type -> {
                    var target: ScreenElement? = null
                    if (step.on != null) {
                        val res = resolveWithPopupRetry(step.on, current, surface, stepPopupsDismissed, dismissedAll)
                        current = res.screen
                        stepPopupsDismissed = res.popupsDismissed
                        when (res.resolution) {
                            is Resolution.NotFound -> {
                                if (step.optional) {
                                    records.add(StepRecord(idx, "type", "optional-skipped", skippedOptional = true))
                                    continue
                                }
                                return PhonePlanResult(
                                    outcome = PlanOutcome.NOT_FOUND,
                                    message = "第 ${idx + 1} 步未找到输入框：${step.on}",
                                    completedSteps = records.size,
                                    stoppedAt = idx,
                                    stepRecords = records,
                                    collectedItems = collected.toList(),
                                    dismissedPopups = dismissedAll,
                                    finalScreen = current,
                                    warnings = plan.warnings,
                                )
                            }
                            is Resolution.Ambiguous -> {
                                return PhonePlanResult(
                                    outcome = PlanOutcome.AMBIGUOUS,
                                    message = "第 ${idx + 1} 步输入框存在歧义。",
                                    completedSteps = records.size,
                                    stoppedAt = idx,
                                    stepRecords = records,
                                    collectedItems = collected.toList(),
                                    dismissedPopups = dismissedAll,
                                    candidates = res.resolution.candidates.map { "#${it.id}[${it.role}] ${it.label}" },
                                    finalScreen = current,
                                    warnings = plan.warnings,
                                )
                            }
                            is Resolution.Found -> target = res.resolution.element
                        }
                    }

                    onProgress?.invoke(idx, "输入内容")
                    val safety = safetyGate.checkAction(current, "type", target)
                    checkSafety(safety, idx, records, collected, dismissedAll, current, plan.warnings)?.let { return it }

                    val accepted = driver.typeText(step.text, target, step.submit, surface)
                    current = driver.waitNextObservation(surface).also { rememberObservation(it) }
                    if (!accepted) return PhonePlanResult(PlanOutcome.ERROR,
                        "输入未获系统确认，请核对页面变化。", records.size, idx, records,
                        collectedItems = collected.toList(), dismissedPopups = dismissedAll, finalScreen = current)
                    records.add(StepRecord(idx, "type", target?.label ?: "focused-input", dismissedPopups = stepPopupsDismissed))
                }

                is PlanStep.Scroll -> {
                    var target: ScreenElement? = null
                    if (step.on != null) {
                        when (val r = resolveSelector(step.on, current)) {
                            is Resolution.Found -> target = r.element
                            is Resolution.NotFound -> if (step.optional) {
                                records.add(StepRecord(idx, "scroll", "optional-skipped", skippedOptional = true))
                                continue
                            } else {
                                return PhonePlanResult(
                                    outcome = PlanOutcome.NOT_FOUND,
                                    message = "第 ${idx + 1} 步未找到滚动容器",
                                    completedSteps = records.size,
                                    stoppedAt = idx,
                                    stepRecords = records,
                                    collectedItems = collected.toList(),
                                    dismissedPopups = dismissedAll,
                                    finalScreen = current,
                                    warnings = plan.warnings,
                                )
                            }
                            is Resolution.Ambiguous -> return PhonePlanResult(
                                outcome = PlanOutcome.AMBIGUOUS,
                                message = "第 ${idx + 1} 步滚动容器有歧义",
                                completedSteps = records.size,
                                stoppedAt = idx,
                                stepRecords = records,
                                collectedItems = collected.toList(),
                                dismissedPopups = dismissedAll,
                                candidates = r.candidates.map { "#${it.id}[${it.role}] ${it.label}" },
                                finalScreen = current,
                                warnings = plan.warnings,
                            )
                        }
                    }
                    onProgress?.invoke(idx, "向 ${step.dir} 滚动")
                    val accepted = driver.scroll(step.dir, target, surface)
                    current = driver.waitNextObservation(surface).also { rememberObservation(it) }
                    if (!accepted) return PhonePlanResult(PlanOutcome.ERROR,
                        "滚动未获系统确认，请核对页面变化。", records.size, idx, records,
                        collectedItems = collected.toList(), dismissedPopups = dismissedAll, finalScreen = current)
                    records.add(StepRecord(idx, "scroll", step.dir))
                }

                is PlanStep.Key -> {
                    onProgress?.invoke(idx, "系统按键 ${step.key}")
                    val accepted = driver.pressKey(step.key, surface)
                    current = driver.waitNextObservation(surface).also { rememberObservation(it) }
                    if (!accepted) return PhonePlanResult(PlanOutcome.ERROR,
                        "按键未获系统确认，请核对页面变化。", records.size, idx, records,
                        collectedItems = collected.toList(), dismissedPopups = dismissedAll, finalScreen = current)
                    records.add(StepRecord(idx, "key", step.key))
                }

                is PlanStep.Wait -> {
                    onProgress?.invoke(idx, "等待条件成立")
                    val waitOutcome = waitForCondition(step.until, beforeFingerprint, current, surface, step.timeoutMs ?: 8_000L, stepPopupsDismissed, dismissedAll, stopFlag)
                    current = waitOutcome.screen
                    stepPopupsDismissed = waitOutcome.popupsDismissed
                    if (!waitOutcome.matched) {
                        return PhonePlanResult(
                            outcome = PlanOutcome.EXPECT_FAILED,
                            message = "第 ${idx + 1} 步等待条件超时未成立。",
                            completedSteps = records.size,
                            stoppedAt = idx,
                            stepRecords = records,
                            collectedItems = collected.toList(),
                            dismissedPopups = dismissedAll,
                            finalScreen = current,
                            warnings = plan.warnings,
                        )
                    }
                    records.add(StepRecord(idx, "wait", "condition-met", dismissedPopups = stepPopupsDismissed))
                }

                is PlanStep.Collect -> {
                    onProgress?.invoke(idx, "采集列表内容（最多 ${step.maxPages} 页）")
                    val listRes = resolveSelector(step.on, current)
                    if (listRes is Resolution.NotFound) {
                        return PhonePlanResult(
                            outcome = PlanOutcome.NOT_FOUND,
                            message = "第 ${idx + 1} 步未找到待采集列表：${step.on}",
                            completedSteps = records.size,
                            stoppedAt = idx,
                            stepRecords = records,
                            collectedItems = collected.toList(),
                            dismissedPopups = dismissedAll,
                            finalScreen = current,
                            warnings = plan.warnings,
                        )
                    }
                    val container = (listRes as? Resolution.Found)?.element
                    var hitUntil = false
                    for (page in 1..step.maxPages) {
                        if (stopFlag.get()) break
                        val pageBefore = current.fingerprint()
                        val items = current.elements
                            .filter { el ->
                                el.label.isNotBlank() &&
                                    (container == null || el.listId == container.id || el.parentId == container.id || el.role == "item" || el.role == "text")
                            }
                            .map { SafetyGate.redactSensitiveText(it.label.trim()) }
                        for (item in items) {
                            collected.add(item)
                            if (step.until != null && item.contains(step.until)) {
                                hitUntil = true
                                break
                            }
                        }
                        if (hitUntil || page == step.maxPages) break
                        driver.scroll("down", container, surface)
                        val nextObs = driver.waitNextObservation(surface).also { rememberObservation(it) }
                        if (nextObs.fingerprint() == pageBefore) {
                            current = nextObs
                            break
                        }
                        current = nextObs
                    }
                    records.add(StepRecord(idx, "collect", "采集 ${collected.size} 条"))
                }
            }

            // Evaluate step postcondition (`expect`)
            val expectCond = step.expect
            if (expectCond != null) {
                val expectRes = waitForCondition(
                    cond = expectCond,
                    beforeFingerprint = beforeFingerprint,
                    initialScreen = current,
                    surface = surface,
                    timeoutMs = step.timeoutMs ?: 8_000L,
                    alreadyDismissed = stepPopupsDismissed,
                    dismissedLog = dismissedAll,
                    stopFlag = stopFlag,
                )
                current = expectRes.screen
                if (!expectRes.matched) {
                    return PhonePlanResult(
                        outcome = PlanOutcome.EXPECT_FAILED,
                        message = "第 ${idx + 1} 步执行完毕，但后置条件 expect 未在超时内成立。",
                        completedSteps = records.size,
                        stoppedAt = idx,
                        stepRecords = records,
                        collectedItems = collected.toList(),
                        dismissedPopups = dismissedAll,
                        finalScreen = current,
                        warnings = plan.warnings,
                    )
                }
            }
        }

        return PhonePlanResult(
            outcome = PlanOutcome.COMPLETED,
            message = "完成 ${records.size} 步。",
            completedSteps = records.size,
            stepRecords = records,
            collectedItems = collected.toList(),
            dismissedPopups = dismissedAll,
            finalScreen = current,
            warnings = plan.warnings,
        )
    }

    private fun checkSafety(
        decision: SafetyDecision,
        idx: Int,
        records: List<StepRecord>,
        collected: Set<String>,
        dismissedAll: List<String>,
        current: ScreenObservation,
        warnings: List<String>,
    ): PhonePlanResult? = when (decision) {
        is SafetyDecision.Allow -> null
        is SafetyDecision.Handback -> PhonePlanResult(
            outcome = PlanOutcome.HANDBACK,
            message = decision.userMessage,
            completedSteps = records.size,
            stoppedAt = idx,
            stepRecords = records,
            collectedItems = collected.toList(),
            dismissedPopups = dismissedAll,
            finalScreen = current,
            warnings = warnings,
            handbackReason = decision.reason,
        )
        is SafetyDecision.RequireConfirm -> PhonePlanResult(
            outcome = PlanOutcome.SAFETY_BLOCKED,
            message = "等待你确认：${decision.actionSummary}",
            completedSteps = records.size,
            stoppedAt = idx,
            stepRecords = records,
            collectedItems = collected.toList(),
            dismissedPopups = dismissedAll,
            finalScreen = current,
            warnings = warnings,
            handbackReason = decision.riskTag,
        )
    }

    private data class RetryResolve(
        val resolution: Resolution,
        val screen: ScreenObservation,
        val popupsDismissed: Int,
    )

    private fun resolveWithPopupRetry(
        selector: TargetSelector,
        initial: ScreenObservation,
        surface: String,
        alreadyDismissed: Int,
        dismissedLog: MutableList<String>,
    ): RetryResolve {
        var screen = initial
        var dismissed = alreadyDismissed
        var res = resolveSelector(selector, screen)
        while (res is Resolution.NotFound && autoDismissPopups && dismissed < MAX_POPUP_DISMISS_PER_STEP) {
            val popup = findLowRiskPopup(screen) ?: break
            driver.tap(popup, false, surface)
            dismissed++
            dismissedLog.add(popup.label)
            screen = driver.waitNextObservation(surface).also { rememberObservation(it) }
            res = resolveSelector(selector, screen)
        }
        return RetryResolve(res, screen, dismissed)
    }

    private data class WaitResult(
        val matched: Boolean,
        val screen: ScreenObservation,
        val popupsDismissed: Int,
    )

    private fun waitForCondition(
        cond: PlanCondition,
        beforeFingerprint: String,
        initialScreen: ScreenObservation,
        surface: String,
        timeoutMs: Long,
        alreadyDismissed: Int,
        dismissedLog: MutableList<String>,
        stopFlag: AtomicBoolean,
    ): WaitResult {
        var screen = initialScreen
        var dismissed = alreadyDismissed
        val deadline = System.currentTimeMillis() + timeoutMs
        var attempts = 0
        val maxMockAttempts = 4

        while (!stopFlag.get()) {
            if (evaluateCondition(cond, beforeFingerprint, screen)) {
                return WaitResult(true, screen, dismissed)
            }
            if (autoDismissPopups && dismissed < MAX_POPUP_DISMISS_PER_STEP) {
                val popup = findLowRiskPopup(screen)
                if (popup != null) {
                    driver.tap(popup, false, surface)
                    dismissed++
                    dismissedLog.add(popup.label)
                    screen = driver.waitNextObservation(surface).also { rememberObservation(it) }
                    continue
                }
            }
            attempts++
            if (System.currentTimeMillis() >= deadline || attempts >= maxMockAttempts) {
                return WaitResult(false, screen, dismissed)
            }
            val next = driver.waitNextObservation(surface, minOf(300L, maxOf(1L, deadline - System.currentTimeMillis())))
            rememberObservation(next)
            screen = next
        }
        return WaitResult(false, screen, dismissed)
    }

    private fun findLowRiskPopup(screen: ScreenObservation): ScreenElement? =
        screen.elements.firstOrNull { el ->
            el.label.trim() in LOW_RISK_POPUP_LABELS &&
                (el.clickable || el.role == "button" || el.role == "text")
        }

    fun evaluateCondition(cond: PlanCondition, beforeFingerprint: String, screen: ScreenObservation): Boolean =
        when (cond) {
            is PlanCondition.Exists -> matchesSelector(cond.selector, screen).isNotEmpty()
            is PlanCondition.Gone -> screen.complete && matchesSelector(cond.selector, screen).isEmpty()
            is PlanCondition.AppIs -> screen.packageName == cond.packageName
            is PlanCondition.Changed -> screen.fingerprint() != beforeFingerprint
            is PlanCondition.TextEquals -> {
                val res = resolveSelector(cond.selector, screen)
                if (res !is Resolution.Found) false
                else if (res.element.isPassword) false
                else if (res.element.editable) {
                    val actual = if (res.element.showingHint) "" else res.element.inputValue
                    actual == cond.text
                } else {
                    res.element.label == cond.text
                }
            }
            is PlanCondition.AnyOf -> cond.items.any { evaluateCondition(it, beforeFingerprint, screen) }
            is PlanCondition.AllOf -> cond.items.all { evaluateCondition(it, beforeFingerprint, screen) }
        }

    sealed class Resolution {
        data class Found(val element: ScreenElement) : Resolution()
        data object NotFound : Resolution()
        data class Ambiguous(val candidates: List<ScreenElement>) : Resolution()
    }

    fun resolveSelector(selector: TargetSelector, screen: ScreenObservation): Resolution {
        val matches = matchesSelector(selector, screen)
        if (matches.isEmpty()) return Resolution.NotFound
        if (selector is TargetSelector.ByLiteral && selector.index != null) {
            if (!screen.complete) return Resolution.Ambiguous(matches)
            val el = matches.getOrNull(selector.index) ?: return Resolution.NotFound
            return Resolution.Found(el)
        }
        return if (matches.size == 1) Resolution.Found(matches.first()) else Resolution.Ambiguous(matches)
    }

    private fun matchesSelector(selector: TargetSelector, screen: ScreenObservation): List<ScreenElement> {
        return when (selector) {
            is TargetSelector.ByRef -> {
                val srcObs = recentScreens.firstOrNull { it.screenId == selector.screen } ?: return emptyList()
                val orig = srcObs.elements.firstOrNull { it.id == selector.id } ?: return emptyList()
                // Exact id match if same screen, else relocate strictly by unique identity on complete frame
                if (screen.screenId == srcObs.screenId) {
                    listOfNotNull(screen.elements.firstOrNull { it.id == selector.id })
                } else if (screen.complete && srcObs.complete) {
                    screen.elements.filter {
                        it.role == orig.role && it.label == orig.label && it.viewId == orig.viewId
                    }
                } else {
                    emptyList()
                }
            }
            is TargetSelector.ByLiteral -> {
                var pool = screen.elements
                if (selector.inContainer != null) {
                    val containerRes = resolveSelector(selector.inContainer, screen)
                    if (containerRes !is Resolution.Found) return emptyList()
                    val cid = containerRes.element.id
                    pool = pool.filter { it.parentId == cid || it.listId == cid }
                }
                val exact = pool.filter { el ->
                    (selector.text == null || el.label == selector.text || el.desc == selector.text) &&
                        (selector.desc == null || el.desc == selector.desc) &&
                        (selector.viewId == null || el.viewId == selector.viewId || el.viewId.endsWith(":id/${selector.viewId}")) &&
                        (selector.role == null || el.role == selector.role)
                }
                if (exact.isNotEmpty() || selector.text == null || selector.text.length < 2) {
                    exact
                } else {
                    pool.filter { el ->
                        (el.label.contains(selector.text, ignoreCase = true) || el.desc.contains(selector.text, ignoreCase = true)) &&
                            (selector.desc == null || el.desc == selector.desc) &&
                            (selector.viewId == null || el.viewId == selector.viewId || el.viewId.endsWith(":id/${selector.viewId}")) &&
                            (selector.role == null || el.role == selector.role)
                    }
                }
            }
        }
    }

    companion object {
        const val MAX_POPUP_DISMISS_PER_STEP = 3
        val LOW_RISK_POPUP_LABELS = setOf(
            "跳过", "跳过广告", "以后再说", "我知道了", "暂不更新", "稍后再说", "关闭", "忽略"
        )
    }
}
