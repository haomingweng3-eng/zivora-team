package com.phonework.l2

import java.util.concurrent.atomic.AtomicBoolean

// Select evidence from one visible control. Never join a name from one
// result to the value from another or pass unseen surrounding text upstream.
internal fun visibleEvidence(screen: ScreenObservation, goal: String, answer: String): List<String> {
    val quotes = Regex("""[「“《"]([^」”》"\n]{2,160})[」”》"]""").findAll(answer)
        .map { it.groupValues[1].trim() }.filter { it.isNotEmpty() && !goal.contains(it) }.distinct().toList()
    return screen.elements.asSequence().filterNot { it.editable || it.isPassword }
        .map { it.label.trim() }.filter { it.length >= 2 && !goal.contains(it) }
        .map { label ->
            if (label.length in 4..160 && label in answer) listOf(label)
            else quotes.filter { part ->
                val index = label.indexOf(part)
                index >= 0 && (!part.first().isDigit() || index == 0 ||
                    (!label[index-1].isDigit() && label[index-1] != '.')) &&
                    (!part.last().isDigit() || index+part.length == label.length ||
                    (!label[index+part.length].isDigit() && label[index+part.length] != '.'))
            }.take(4)
        }
        .filter { parts -> parts.any { it.length >= 4 && it.any(Char::isLetter) } }
        .maxByOrNull { parts -> parts.sumOf { it.length } }.orEmpty()
}

/**
 * Abstraction for the LLM planner driving DshL2Runner tool calls.
 * Implementations can call DeepSeek / Qwen / OpenAI-compatible APIs via OkHttp.
 */
sealed class L2ModelTurn {
    data class CallRunPlan(val planJson: String, val thought: String = "") : L2ModelTurn()
    data class CallApps(val query: String = "", val thought: String = "") : L2ModelTurn()
    data class TextOnly(val thought: String) : L2ModelTurn()
    data class CallHandoff(val reason: String, val message: String) : L2ModelTurn()
    data class Done(val message: String) : L2ModelTurn()
}

interface L2PlannerClient {
    fun nextTurn(
        goal: String,
        currentScreen: ScreenObservation,
        history: List<String>,
        activeSkills: List<PhoneSkill>,
        steers: List<String>,
    ): L2ModelTurn
}

/**
 * Drop-in replacement for `morning-cml/mobile-use`'s `com.mobileuse.core.l2.Loop`.
 *
 * Signature matches `Session.kt:25` (`runModel`):
 *   `(text: String, stop: AtomicBoolean, prior: List<Pair<Map<String, Any?>, String>>) -> Map<String, Any?>`
 */
class DshL2Runner(
    private val driver: PhoneDriver,
    private val planner: L2PlannerClient,
    private val safetyGate: SafetyGate = SafetyGate(),
    private val skillStore: PhoneSkillStore = PhoneSkillStore(),
    private val maxTurns: Int? = null,
    private val recordAction: ((String,String) -> Unit)? = null,
) {
    private val planRunner = PhonePlanRunner(driver, safetyGate)
    private val pendingSteers = mutableListOf<String>()

    @Synchronized
    fun injectSteer(instruction: String) {
        if (instruction.isNotBlank()) pendingSteers.add(instruction.trim())
    }

    @Synchronized
    private fun drainSteers(): List<String> {
        val copy = pendingSteers.toList()
        pendingSteers.clear()
        return copy
    }

    fun run(
        goal: String,
        stop: AtomicBoolean,
        prior: List<Pair<Map<String, Any?>, String>> = emptyList(),
        onProgress: ((String) -> Unit)? = null,
    ): Map<String, Any?> {
        safetyGate.resetRound()
        val history = prior.map { (_, desc) -> "前置上下文：$desc" }.toMutableList()
        val allStepRecords = mutableListOf<StepRecord>()
        val collectedAll = mutableListOf<String>()

        var currentScreen = driver.readScreen("main").also { planRunner.rememberObservation(it) }
        val matchedSkills = skillStore.matchForGoal(goal, currentScreen.packageName)
        val contextSkills = (matchedSkills + skillStore.activeForContext()).distinctBy { it.id }
        fun finish(end: String, message: String, reason: String? = null): Map<String, Any?> {
            if (stop.get() && end != "stopped") return finish("stopped", "已按你的要求停下。")
            val succeeded = end == "done"
            val excluded = reason in setOf("user_cancelled", "user_canceled", "cancelled", "canceled",
                "network_error", "api_error", "missing_api_key", "model_error")
            if (succeeded || (!excluded && end in setOf("handback", "unverified", "max_steps"))) {
                matchedSkills.forEach { skillStore.recordGradableRun(it.id, succeeded) }
            }
            val draft = if (succeeded) skillStore.draftFromCompletedTask(
                goal, currentScreen.packageName, allStepRecords, usedExistingSkill = matchedSkills.isNotEmpty()
            ) else null
            return linkedMapOf(
                "end" to end,
                "message" to message,
                "reason" to reason,
                "steps_count" to allStepRecords.size,
                "collected" to collectedAll,
                "matched_skill_ids" to matchedSkills.map { it.id },
                "drafted_skill_id" to draft?.id,
                "skill_draft_id" to draft?.id,
                "skill_draft_title" to draft?.title,
            )
        }

        val installedApps = runCatching { driver.listApps() }.getOrDefault(emptyList())
        if (installedApps.isNotEmpty()) {
            history.add("本机已装常用应用（可直接 open）：${installedApps.take(45).joinToString("、")}")
        }
        var textOnlyRetries = 0
        var stalled = 0
        var lastPlanKey = ""

        val recentScreens = ArrayDeque<Int>()
        var turnIdx = 0
        while (maxTurns == null || turnIdx < maxTurns) {
            turnIdx++
            if (stop.get()) {
                return finish("stopped", "已按你的要求停下。")
            }

            val steers = drainSteers()
            if (steers.isNotEmpty()) {
                steers.forEach { history.add("用户中途插话：$it") }
            }

            if (steers.isNotEmpty()) recentScreens.clear()
            val fingerprint = currentScreen.elements.map { listOf(it.viewId,it.label,it.desc) }.hashCode() to currentScreen.packageName
            val key = fingerprint.hashCode()
            if (recentScreens.count { it == key } >= 4) {
                val blocker = detectBlocker(currentScreen)
                if (blocker != null) {
                    return finish("handback", blocker.second, reason = blocker.first)
                }
                return finish("handback", "反复回到同一页面，暂时没有新进展。"+collectedAll.distinct().takeLast(8).joinToString("，"))
            }
            recentScreens.addLast(key)
            if (recentScreens.size > 10) recentScreens.removeFirst()
            if (history.size > 48) history.subList(1, history.size - 40).clear()
            val decision = try {
                planner.nextTurn(
                    goal = goal,
                    currentScreen = currentScreen,
                    history = history,
                    activeSkills = contextSkills,
                    steers = steers,
                )
            } catch (e: Exception) {
                return finish("api_error", "规划模型调用失败：${e.message}")
            }

            if (stop.get()) return finish("stopped", "已按你的要求停下。")
            when (decision) {
                is L2ModelTurn.Done -> {
                    // Only echo text already present in the proposed answer. This
                    // corroborates visible labels, never a transaction or delivery.
                    val visible = visibleEvidence(currentScreen, goal, decision.message)
                    return finish("done", decision.message) +
                        ("visible_matches" to visible)
                }

                is L2ModelTurn.CallApps -> {
                    onProgress?.invoke("查询已安装应用")
                    val apps = runCatching { driver.listApps(decision.query) }.getOrDefault(emptyList())
                    val summary = if (apps.isEmpty()) "未找到匹配「${decision.query}」的应用" else apps.take(40).joinToString("、")
                    history.add("第 $turnIdx 轮查询应用(${decision.query})：$summary")
                }

                is L2ModelTurn.TextOnly -> {
                    textOnlyRetries++
                    if (textOnlyRetries >= 2 && allStepRecords.isNotEmpty()) {
                        return finish("unverified", "已操作，但没有确认任务完成。")
                    }
                    history.add("第 $turnIdx 轮警告：你只输出了文字而未调用任何操作工具。禁止只做口头规划！请立刻调用 open / tap / type / scroll / key / run 工具真正操作手机；只有当任务已在手机上实际完成后才调用 done。")
                }

                is L2ModelTurn.CallHandoff -> {
                    return finish(
                        end = "handback",
                        message = decision.message,
                        reason = decision.reason,
                    )
                }

                is L2ModelTurn.CallRunPlan -> {
                    val planKey = "$key::${decision.planJson.trim()}"
                    if (planKey == lastPlanKey && stalled > 0) {
                        val blocker = detectBlocker(currentScreen)
                        if (blocker != null) {
                            return finish("handback", blocker.second, reason = blocker.first)
                        }
                        history.add("第 $turnIdx 轮提示：上一步相同操作未引起页面变化，请换用滑动、返回或选择其他可见控件；若遇到登录或验证码，请直接调用 handoff 交回用户。")
                        stalled++
                        if (stalled >= 3) {
                            return finish("handback", "页面连续多次没有可确认的进展，请检查当前应用。")
                        }
                        continue
                    }
                    lastPlanKey = planKey
                    if (decision.thought.isNotBlank()) onProgress?.invoke(decision.thought)
                    val plan = try {
                        PhonePlanParser.parse(decision.planJson)
                    } catch (e: PlanParseException) {
                        history.add("第 $turnIdx 轮计划格式有误：${e.message}，请修正后重试。")
                        continue
                    }

                    val res = planRunner.execute(plan, stop) { _, summary ->
                        onProgress?.invoke(summary)
                    }
                    allStepRecords.addAll(res.stepRecords)
                    val changes=res.finalScreen?.let { observedChanges(currentScreen,it) }.orEmpty()
                    val executed=res.stepRecords.filterNot { it.skippedOptional }.joinToString(" → ") { step ->
                        if(step.action=="tap") "点击「"+SafetyGate.redactSensitiveText(step.targetDesc).take(38)+"」" else step.action
                    }
                    res.stepRecords.filterNot { it.skippedOptional }.forEach {
                        recordAction?.invoke(it.action, res.finalScreen?.packageName ?: currentScreen.packageName)
                    }
                    collectedAll.addAll(res.collectedItems)
                    res.finalScreen?.let {
                        currentScreen = it
                    }

                    if(res.outcome in setOf(PlanOutcome.NOT_FOUND,PlanOutcome.AMBIGUOUS,PlanOutcome.TIMEOUT,PlanOutcome.ERROR) ||
                        (res.outcome==PlanOutcome.COMPLETED && res.stepRecords.all { it.action=="read" })){
                        val fresh=driver.readScreen("main")
                        stalled=if(fresh.elements==currentScreen.elements && fresh.packageName==currentScreen.packageName) stalled+1 else 0
                        currentScreen=fresh
                        planRunner.rememberObservation(fresh)
                        if(stalled>0)history.add("同一页面没有变化，不要再读屏。换一种操作；若有普通广告浮层，尝试关闭它。")
                        if(stalled>=2){
                            val blocker = detectBlocker(fresh)
                            if (blocker != null) return finish("handback", blocker.second, reason = blocker.first)
                        }
                        if(stalled>=3)return finish("handback","页面连续三次没有可确认的进展，请检查当前应用。")
                    }else stalled=0
                    when (res.outcome) {
                        PlanOutcome.CANCELLED -> {
                            return finish("stopped", res.message)
                        }
                        PlanOutcome.HANDBACK, PlanOutcome.SAFETY_BLOCKED -> {
                            return finish(
                                end = "handback",
                                message = res.message,
                                reason = res.handbackReason,
                            )
                        }
                        PlanOutcome.COMPLETED -> {
                            val popupNote = if (res.dismissedPopups.isNotEmpty()) {
                                "（期间本机自动跳过弹窗：${res.dismissedPopups.joinToString("、")}）"
                            } else ""
                            history.add("第 $turnIdx 轮实际执行 $executed$popupNote。$changes")
                            if (res.collectedItems.isNotEmpty()) {
                                history.add("采集结果：${res.collectedItems.take(20).joinToString(" | ")}")
                            }
                        }
                        PlanOutcome.NOT_FOUND, PlanOutcome.AMBIGUOUS, PlanOutcome.EXPECT_FAILED, PlanOutcome.TIMEOUT, PlanOutcome.ERROR -> {
                            val candNote = if (res.candidates.isNotEmpty()) " 候选：${res.candidates.joinToString(", ")}" else ""
                            history.add("第 $turnIdx 轮实际执行 $executed 后在步骤 ${res.stoppedAt} 中止（${res.outcome}）：${res.message}$candNote。$changes")
                        }
                    }
                }
            }
        }

        return finish("max_steps", "已达到最大规划轮次（$maxTurns 轮），任务尚未完全结束。")
    }

    // A command count loses the distinction between changing a value and undoing it.
    // Compare only unambiguous UI fields, never expose an editable value in history.
    private fun observedChanges(before:ScreenObservation, after:ScreenObservation):String {
        if (before.packageName!=after.packageName) return ""
        fun values(s:ScreenObservation)=s.elements.filter { !it.editable && !it.isPassword && it.viewId.isNotBlank() }
            .groupBy { it.viewId }.mapNotNull { (key,items)-> items.singleOrNull()?.let { key to it.label } }.toMap()
        val prior=values(before)
        return values(after).mapNotNull { (key,new) ->
            val old=prior[key] ?: return@mapNotNull null
            if(old==new)null else key+" "+SafetyGate.redactSensitiveText(old).take(48)+" → "+SafetyGate.redactSensitiveText(new).take(48)
        }.take(5).joinToString("，")
    }

    private fun detectBlocker(screen: ScreenObservation): Pair<String, String>? {
        val visible = screen.elements.asSequence()
            .filterNot { it.isPassword }
            .map { "${it.label} ${it.desc}".trim() }
            .filter { it.isNotEmpty() }
            .joinToString(" ")
        if (visible.isEmpty()) return null
        val captchaHints = listOf("滑块验证", "安全验证", "人机验证", "拖动滑块", "拼图验证", "点击验证", "行为验证")
        if (captchaHints.any { visible.contains(it) }) {
            return "captcha_required" to "当前页面出现安全验证/人机校验，请你在手机上手动完成验证后再交还给我继续。"
        }
        val paymentHints = listOf("确认付款", "立即支付", "输入支付密码", "指纹支付", "刷脸支付", "免密支付")
        if (paymentHints.any { visible.contains(it) }) {
            return "payment_confirmation_required" to "已到达支付确认页面，涉及资金操作由你亲自核对并完成。"
        }
        val loginHints = listOf("验证码登录", "手机号登录", "密码登录", "请先登录", "一键登录", "微信登录", "短信验证码", "账号登录")
        if (loginHints.any { visible.contains(it) }) {
            return "login_required" to "当前应用需要登录或输入验证码，请你在手机上完成登录后再告诉我继续。"
        }
        return null
    }
}
