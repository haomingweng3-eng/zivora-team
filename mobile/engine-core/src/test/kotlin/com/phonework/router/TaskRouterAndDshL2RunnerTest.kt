package com.phonework.router

import com.phonework.l2.DshL2Runner
import com.phonework.l2.L2ModelTurn
import com.phonework.l2.L2PlannerClient
import com.phonework.l2.PhoneDriver
import com.phonework.l2.PhoneSkill
import com.phonework.l2.PhoneSkillStore
import com.phonework.l2.SafetyGate
import com.phonework.l2.ScreenElement
import com.phonework.l2.ScreenObservation
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNotNull
import kotlin.test.assertTrue

class TaskRouterAndDshL2RunnerTest {

    @Test
    fun `task router cleanly separates phone L0-L1, phone L2, cloud VM, and hybrid`() {
        val r1 = TaskRouter.route(RouterInput("帮我设一个明天早上8点的闹钟"))
        assertEquals(ExecutionRoute.PHONE_L0_L1, r1.route)

        val r2 = TaskRouter.route(RouterInput("打开美团找附近高分轻食并加购"))
        assertEquals(ExecutionRoute.PHONE_L2, r2.route)

        val r3 = TaskRouter.route(RouterInput("把今天的训练日志整理成 PDF 发给训练计划"))
        assertEquals(ExecutionRoute.CLOUD_VM, r3.route)
        assertEquals("bot-training", r3.targetBotId)

        val r4 = TaskRouter.route(RouterInput("把微信群里的实验通知整理成准备清单文档，顺便把截止时间写进日历"))
        assertEquals(ExecutionRoute.HYBRID, r4.route)
        assertEquals(3, r4.subtasks.size)
        assertEquals(ExecutionRoute.PHONE_L2, r4.subtasks[0].target)
        assertEquals(ExecutionRoute.CLOUD_VM, r4.subtasks[1].target)
        assertEquals(ExecutionRoute.PHONE_L0_L1, r4.subtasks[2].target)

        val r5 = TaskRouter.route(RouterInput("在手机上打开12306找南京到济南的票"))
        assertEquals(ExecutionRoute.PHONE_L2, r5.route)

        val r6 = TaskRouter.route(RouterInput("打开12306去找南京到济南的高铁票"))
        assertEquals(ExecutionRoute.PHONE_L2, r6.route)

        val r7 = TaskRouter.route(RouterInput("在电脑打开浏览器"))
        assertEquals(ExecutionRoute.CLOUD_VM, r7.route)

        val r8 = TaskRouter.route(RouterInput("登录知乎"))
        assertEquals(ExecutionRoute.CLOUD_VM, r8.route)

        val r9 = TaskRouter.route(RouterInput("查明天南京到济南的高铁票"))
        assertEquals(ExecutionRoute.CLOUD_VM, r9.route)
    }

    @Test
    fun `DshL2Runner completes multi-step plan, handles steering, and drafts skill`() {
        val frames = listOf(
            ScreenObservation("s1", "main", "com.android.launcher", elements = emptyList()),
            ScreenObservation(
                "s2", "main", "com.sankuai.meituan",
                elements = listOf(ScreenElement(1, "搜索", role = "input", editable = true, clickable = true))
            ),
            ScreenObservation(
                "s3", "main", "com.sankuai.meituan",
                elements = listOf(ScreenElement(1, "搜索", role = "input", editable = true, clickable = true))
            ),
            ScreenObservation(
                "s4", "main", "com.sankuai.meituan",
                elements = listOf(
                    ScreenElement(1, "销量", role = "tab"),
                    ScreenElement(2, "绿野轻食", role = "item", clickable = true),
                )
            ),
            ScreenObservation(
                "s5", "main", "com.sankuai.meituan",
                elements = listOf(ScreenElement(1, "已打开店铺", role = "heading"))
            ),
        )
        var idx = 0
        val driver = object : PhoneDriver {
            override fun readScreen(surface: String) = frames[idx]
            override fun openApp(app: String, surface: String) = true
            override fun openUrl(url: String, surface: String) = true
            override fun tap(element: ScreenElement, longPress: Boolean, surface: String) = true
            override fun typeText(text: String, target: ScreenElement?, submit: Boolean, surface: String) = true
            override fun scroll(dir: String, target: ScreenElement?, surface: String) = true
            override fun pressKey(key: String, surface: String) = true
            override fun waitNextObservation(surface: String, maxWaitMs: Long): ScreenObservation {
                if (idx < frames.lastIndex) idx++
                return frames[idx]
            }
        }

        val receivedSteers = mutableListOf<String>()
        var turnNum = 0
        val planner = object : L2PlannerClient {
            override fun nextTurn(
                goal: String,
                currentScreen: ScreenObservation,
                history: List<String>,
                activeSkills: List<PhoneSkill>,
                steers: List<String>,
            ): L2ModelTurn {
                receivedSteers.addAll(steers)
                turnNum++
                return if (turnNum == 1) {
                    L2ModelTurn.CallRunPlan(
                        thought = "批量打开美团、搜索并点进高分店铺",
                        planJson = """
                            {
                              "steps": [
                                {"do": "open", "app": "com.sankuai.meituan"},
                                {"do": "tap", "on": {"text": "搜索", "role": "input"}},
                                {"do": "type", "text": "轻食", "submit": true, "expect": {"exists": {"text": "销量", "role": "tab"}}},
                                {"do": "tap", "on": {"text": "绿野轻食"}}
                              ]
                            }
                        """.trimIndent()
                    )
                } else {
                    L2ModelTurn.Done("已为你打开美团高分店铺「绿野轻食」。")
                }
            }
        }

        val skillStore = PhoneSkillStore()
        val runner = DshL2Runner(driver, planner, SafetyGate(), skillStore)
        runner.injectSteer("只要评分 4.8 以上的")

        val result = runner.run("打开美团找一家高分轻食店", AtomicBoolean(false))
        assertEquals("done", result["end"])
        assertEquals(4, result["steps_count"])
        assertNotNull(result["skill_draft_id"])
        assertTrue(receivedSteers.contains("只要评分 4.8 以上的"))
        assertEquals(1, skillStore.all().size)
    }
}
