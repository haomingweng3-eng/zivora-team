package com.phonework.l2

import java.util.concurrent.atomic.AtomicBoolean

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
    private val maxTurns: Int = 8,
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
        var lastPackage = ""

        var currentScreen = driver.readScreen("main").also { planRunner.rememberObservation(it) }
        lastPackage = currentScreen.packageName
        val installedApps = runCatching { driver.listApps() }.getOrDefault(emptyList())
        if (installedApps.isNotEmpty()) {
            history.add("本机已装常用应用（可直接 open）：${installedApps.take(45).joinToString("、")}")
        }
        var textOnlyRetries = 0

        for (turnIdx in 1..maxTurns) {
            if (stop.get()) {
                return buildResult("stopped", "已按你的要求停下。", allStepRecords, collectedAll, null)
            }

            val steers = drainSteers()
            if (steers.isNotEmpty()) {
                steers.forEach { history.add("用户中途插话：$it") }
            }

            val decision = try {
                planner.nextTurn(
                    goal = goal,
                    currentScreen = currentScreen,
                    history = history,
                    activeSkills = skillStore.activeForContext(),
                    steers = steers,
                )
            } catch (e: Exception) {
                return buildResult("api_error", "规划模型调用失败：${e.message}", allStepRecords, collectedAll, null)
            }

            when (decision) {
                is L2ModelTurn.Done -> {
                    val draft = skillStore.draftFromCompletedTask(goal, lastPackage, allStepRecords)
                    return buildResult("done", decision.message, allStepRecords, collectedAll, draft)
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
                        val draft = skillStore.draftFromCompletedTask(goal, lastPackage, allStepRecords)
                        return buildResult("done", decision.thought.ifEmpty { "已完成操作。" }, allStepRecords, collectedAll, draft)
                    }
                    history.add("第 $turnIdx 轮警告：你只输出了文字而未调用任何操作工具。禁止只做口头规划！请立刻调用 open / tap / type / scroll / key / run 工具真正操作手机；只有当任务已在手机上实际完成后才调用 done。")
                }

                is L2ModelTurn.CallHandoff -> {
                    return buildResult(
                        end = "handback",
                        message = decision.message,
                        steps = allStepRecords,
                        collected = collectedAll,
                        draft = null,
                        reason = decision.reason,
                    )
                }

                is L2ModelTurn.CallRunPlan -> {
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
                    collectedAll.addAll(res.collectedItems)
                    res.finalScreen?.let {
                        currentScreen = it
                        lastPackage = it.packageName
                    }

                    when (res.outcome) {
                        PlanOutcome.CANCELLED -> {
                            return buildResult("stopped", res.message, allStepRecords, collectedAll, null)
                        }
                        PlanOutcome.HANDBACK, PlanOutcome.SAFETY_BLOCKED -> {
                            return buildResult(
                                end = "handback",
                                message = res.message,
                                steps = allStepRecords,
                                collected = collectedAll,
                                draft = null,
                                reason = res.handbackReason,
                            )
                        }
                        PlanOutcome.COMPLETED -> {
                            val popupNote = if (res.dismissedPopups.isNotEmpty()) {
                                "（期间本机自动跳过弹窗：${res.dismissedPopups.joinToString("、")}）"
                            } else ""
                            history.add("第 $turnIdx 轮批量执行完成 ${res.completedSteps} 步$popupNote。")
                            if (res.collectedItems.isNotEmpty()) {
                                history.add("采集结果：${res.collectedItems.take(20).joinToString(" | ")}")
                            }
                        }
                        PlanOutcome.NOT_FOUND, PlanOutcome.AMBIGUOUS, PlanOutcome.EXPECT_FAILED, PlanOutcome.TIMEOUT, PlanOutcome.ERROR -> {
                            val candNote = if (res.candidates.isNotEmpty()) " 候选：${res.candidates.joinToString(", ")}" else ""
                            history.add("第 $turnIdx 轮在步骤 ${res.stoppedAt} 中止（${res.outcome}）：${res.message}$candNote")
                        }
                    }
                }
            }
        }

        return buildResult("max_steps", "已达到最大规划轮次（$maxTurns 轮），任务尚未完全结束。", allStepRecords, collectedAll, null)
    }

    private fun buildResult(
        end: String,
        message: String,
        steps: List<StepRecord>,
        collected: List<String>,
        draft: PhoneSkill?,
        reason: String? = null,
    ): Map<String, Any?> = linkedMapOf(
        "end" to end,
        "message" to message,
        "reason" to reason,
        "steps_count" to steps.size,
        "collected" to collected,
        "skill_draft_id" to draft?.id,
        "skill_draft_title" to draft?.title,
    )
}
