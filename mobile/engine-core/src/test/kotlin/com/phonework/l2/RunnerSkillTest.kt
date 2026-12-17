package com.phonework.l2

import java.util.concurrent.atomic.AtomicBoolean
import kotlin.test.*

class RunnerSkillTest {
    private val screen = ScreenObservation("s", "main", "app.maps", elements = emptyList())
    private val store = PhoneSkillStore()
    private val stop = AtomicBoolean()
    private var turns = ArrayDeque<L2ModelTurn>()
    private var context = emptyList<PhoneSkill>()
    private val planner = object : L2PlannerClient {
        override fun nextTurn(goal: String, currentScreen: ScreenObservation, history: List<String>,
                              activeSkills: List<PhoneSkill>, steers: List<String>): L2ModelTurn {
            context = activeSkills
            return turns.removeFirstOrNull() ?: throw java.io.IOException("offline")
        }
    }
    private val runner = DshL2Runner(FakePhoneDriver(mutableListOf(screen)), planner, skillStore = store)
    private val goal = "搜索「公园」路线"
    private val plan = L2ModelTurn.CallRunPlan("""{"steps":[
        {"do":"open","app":"app.maps"},{"do":"key","key":"back"},{"do":"open","app":"app.maps"}
    ]}""")

    @Test
    fun draftsAndPrioritizesMatchingTemplate() {
        val other = store.draftFromCompletedTask("打开收藏夹", screen.packageName,
            List(3) { StepRecord(it, "open", "app.maps") })!!
        store.acceptDraft(other.id)
        turns.addAll(listOf(plan, L2ModelTurn.Done("完成")))
        val first = runner.run(goal, stop)
        assertEquals(emptyList<String>(), first["matched_skill_ids"])
        val id = assertIs<String>(first["drafted_skill_id"])
        assertEquals(SkillStatus.PENDING_DRAFT, store.get(id)?.status)
        assertTrue(store.matchForGoal(goal).isEmpty())
        store.acceptDraft(id)
        turns.addAll(listOf(plan, L2ModelTurn.Done("完成")))
        val result = runner.run("搜索「学校」路线", stop)
        assertEquals(listOf(id), result["matched_skill_ids"])
        assertNull(result["drafted_skill_id"])
        assertEquals(id, context.first().id)
        assertEquals(SkillStatus.ACTIVE, store.get(id)?.status)
        assertEquals(emptyList<Boolean>(), store.get(other.id)?.recentOutcomes)
        val prompt = OpenAiCompatL2Planner({ L2ApiConfig() })
            .buildUserMessage(goal, screen, emptyList(), context, emptyList())
        assertContains(prompt, "参数：关键词")
        assertContains(prompt, context.first().replayStepsTemplate.joinToString(" → "))
        val restored = PhoneSkillStore()
        restored.loadJson(store.serializeJson())
        assertEquals(store.all(), restored.all())
    }

    @Test
    fun skipsNetworkErrorsAndCancellationThenDisablesAfterThreeFailures() {
        val draft = store.draftFromCompletedTask(goal, screen.packageName,
            List(3) { StepRecord(it, "tap", "搜索") })!!
        store.acceptDraft(draft.id)
        assertEquals("api_error", runner.run(goal, stop)["end"])
        assertEquals("stopped", runner.run(goal, AtomicBoolean(true))["end"])
        for (reason in listOf("user_cancelled", "missing_api_key", "network_error")) {
            turns.add(L2ModelTurn.CallHandoff(reason, "暂停"))
            assertEquals(reason, runner.run(goal, stop)["reason"])
        }
        assertTrue(store.get(draft.id)!!.recentOutcomes.isEmpty())
        repeat(3) {
            turns.add(L2ModelTurn.CallHandoff("not_found", "找不到入口"))
            assertEquals("handback", runner.run(goal, stop)["end"])
        }
        assertEquals(SkillStatus.DISABLED, store.get(draft.id)?.status)
        assertTrue(store.matchForGoal(goal).isEmpty())
    }
}
