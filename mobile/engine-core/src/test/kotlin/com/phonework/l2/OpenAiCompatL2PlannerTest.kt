package com.phonework.l2

import com.phonework.adapter.MobileUseV0CommandBus
import com.phonework.adapter.MobileUseV0PhoneDriver
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertTrue

class OpenAiCompatL2PlannerTest {

    @Test
    fun `missing api key cleanly hands back instead of crashing`() {
        val planner = OpenAiCompatL2Planner(configProvider = { L2ApiConfig(apiKey = "") })
        val obs = ScreenObservation("s1", "main", "com.android.launcher", elements = emptyList())
        val turn = planner.nextTurn("打开美团", obs, emptyList(), emptyList(), emptyList())
        assertIs<L2ModelTurn.CallHandoff>(turn)
        assertEquals("missing_api_key", turn.reason)
    }

    @Test
    fun `parses OpenAI tool_calls for run, handoff, done, and single-step tap wrapping`() {
        val runBody = """
            {
              "choices": [{
                "message": {
                  "content": "先打开美团搜索轻食",
                  "tool_calls": [{
                    "id": "call_1",
                    "type": "function",
                    "function": {
                      "name": "run",
                      "arguments": "{\"steps\":[{\"do\":\"open\",\"app\":\"com.sankuai.meituan\"}]}"
                    }
                  }]
                }
              }]
            }
        """.trimIndent()
        val t1 = OpenAiCompatL2Planner.parseCompletionResponse(runBody)
        assertIs<L2ModelTurn.CallRunPlan>(t1)
        assertEquals("先打开美团搜索轻食", t1.thought)
        val parsed = PhonePlanParser.parse(t1.planJson)
        assertEquals(1, parsed.steps.size)

        val handoffBody = """
            {
              "choices": [{
                "message": {
                  "content": null,
                  "tool_calls": [{
                    "id": "call_2",
                    "type": "function",
                    "function": {
                      "name": "handoff",
                      "arguments": "{\"reason\":\"login\",\"message\":\"请完成短信验证码登录\"}"
                    }
                  }]
                }
              }]
            }
        """.trimIndent()
        val t2 = OpenAiCompatL2Planner.parseCompletionResponse(handoffBody)
        assertIs<L2ModelTurn.CallHandoff>(t2)
        assertEquals("login", t2.reason)
        assertTrue(t2.message.contains("验证码"))

        val tapBody = """
            {
              "choices": [{
                "message": {
                  "content": "",
                  "tool_calls": [{
                    "id": "call_3",
                    "type": "function",
                    "function": {
                      "name": "tap",
                      "arguments": "{\"screen\":\"s3\",\"id\":5}"
                    }
                  }]
                }
              }]
            }
        """.trimIndent()
        val t3 = OpenAiCompatL2Planner.parseCompletionResponse(tapBody)
        assertIs<L2ModelTurn.CallRunPlan>(t3)
        val p3 = PhonePlanParser.parse(t3.planJson)
        assertIs<PlanStep.Tap>(p3.steps.first())

        val doneBody = """
            {
              "choices": [{
                "message": {
                  "content": "",
                  "tool_calls": [{
                    "id": "call_4",
                    "type": "function",
                    "function": {
                      "name": "done",
                      "arguments": "{\"message\":\"已为你找到评分 4.9 的轻食店。\"}"
                    }
                  }]
                }
              }]
            }
        """.trimIndent()
        val t4 = OpenAiCompatL2Planner.parseCompletionResponse(doneBody)
        assertIs<L2ModelTurn.Done>(t4)
        assertTrue(t4.message.contains("4.9"))
    }

    @Test
    fun `prompt includes active skills and steers while keeping tool list static`() {
        val planner = OpenAiCompatL2Planner(configProvider = { L2ApiConfig(apiKey = "sk-test") })
        val skill = PhoneSkill(
            id = "phone-meituan-search",
            title = "美团搜轻食",
            appPackage = "com.sankuai.meituan",
            status = SkillStatus.ACTIVE,
            markdownBody = "",
            parameters = emptyList(),
            replayStepsTemplate = emptyList(),
        )
        val obs = ScreenObservation(
            "s1", "main", "com.sankuai.meituan",
            elements = listOf(ScreenElement(1, "卡号 6222021234567890123", role = "text"))
        )
        val msg = planner.buildUserMessage("找轻食", obs, listOf("已打开美团"), listOf(skill), listOf("不要香菜"))
        assertTrue(msg.contains("不要香菜"))
        assertTrue(msg.contains("phone-meituan-search"))
        assertTrue(msg.contains("[卡号已打码]"))
        assertEquals(15, OpenAiCompatL2Planner.FIXED_OPENAI_TOOLS.size)
    }

    @Test
    fun `plain text planning reply returns TextOnly instead of Done and apps tool returns CallApps`() {
        val textOnlyBody = """
            {
              "choices": [{
                "message": {
                  "content": "我计划先打开美团，然后点击搜索框输入咖啡。"
                }
              }]
            }
        """.trimIndent()
        val t1 = OpenAiCompatL2Planner.parseCompletionResponse(textOnlyBody)
        assertIs<L2ModelTurn.TextOnly>(t1)

        val appsBody = """
            {
              "choices": [{
                "message": {
                  "content": "",
                  "tool_calls": [{
                    "id": "call_apps",
                    "type": "function",
                    "function": {
                      "name": "apps",
                      "arguments": "{\"query\":\"美团\"}"
                    }
                  }]
                }
              }]
            }
        """.trimIndent()
        val t2 = OpenAiCompatL2Planner.parseCompletionResponse(appsBody)
        assertIs<L2ModelTurn.CallApps>(t2)
        assertEquals("美团", t2.query)
    }

    @Test
    fun `MobileUseV0PhoneDriver resolves app component, filters empty nodes, and maps V0 params`() {
        val calls = mutableListOf<Pair<String, Map<String, Any?>>>()
        val fakeBus = object : MobileUseV0CommandBus {
            override fun apps() = listOf(
                Triple("美团", "com.sankuai.meituan", "com.sankuai.meituan/com.meituan.MainActivity"),
                Triple("微信", "com.tencent.mm", "com.tencent.mm/com.tencent.mm.ui.LauncherUI"),
            )

            override fun req(cmd: String, args: Map<String, Any?>): Map<String, Any?> {
                calls.add(cmd to args)
                return when (cmd) {
                    "current" -> mapOf("package" to "com.sankuai.meituan", "activity" to "MainActivity")
                    "find" -> mapOf(
                        "ok" to true,
                        "nodes" to listOf(
                            mapOf("cls" to "android.widget.FrameLayout", "text" to "", "desc" to "", "bounds" to listOf(0, 0, 1080, 2400)),
                            mapOf("cls" to "android.widget.Button", "text" to "搜索", "clickable" to true, "bounds" to listOf(100, 200, 300, 280)),
                        )
                    )
                    "click" -> mapOf("ok" to false) // node is no longer actionable
                    else -> mapOf("ok" to true)
                }
            }
        }
        val driver = MobileUseV0PhoneDriver(fakeBus)
        assertTrue(driver.openApp("美团"))
        assertEquals("com.sankuai.meituan/com.meituan.MainActivity", calls.last().second["component"])

        val screen = driver.readScreen()
        assertEquals(1, screen.elements.size)
        assertEquals("搜索", screen.elements.first().label)
        assertEquals("100,200,300,280", screen.elements.first().bounds)

        // A stale selector must never trigger an unverified coordinate tap.
        assertTrue(!driver.tap(screen.elements.first()))
        assertEquals("click", calls.last().first)
        assertEquals(true, calls.last().second["unique"])
        assertTrue(calls.none { it.first == "tap" })

        assertTrue(driver.pressKey("back"))
        assertEquals("global", calls.last().first)
        assertEquals("back", calls.last().second["name"])
    }

    @Test
    fun searchChecksDestinationAndRejectsBareInput() {
        val pkg = "tv.danmaku.bili"
        var inputOnly = true
        var screenText = "搜索"
        var intents = 0
        val driver = MobileUseV0PhoneDriver(object : MobileUseV0CommandBus {
            override fun apps() = listOf(Triple("视频", pkg, "$pkg/.Start"),
                Triple("视频剪辑","test.editor","test.editor/.Start"))
            override fun req(cmd:String, args:Map<String,Any?>):Map<String,Any?> = when(cmd) {
                "current" -> mapOf("package" to pkg)
                "intent" -> {
                    intents++
                    screenText = "a&b"
                    assertEquals(pkg,args["pkg"])
                    assertEquals("bilibili://search?keyword=a%26b", args["data"])
                    mapOf("ok" to true)
                }
                "find" -> mapOf("nodes" to listOf(mapOf("text" to screenText, "editable" to inputOnly)))
                else -> mapOf("ok" to true)
            }
        })
        assertEquals(null,driver.resolvePackage("视"))
        val plan = PhonePlanParser.parse("""{"steps":[{"do":"open","app":"视频","query":"a&b","timeout_ms":1}]}""")
        val runner = PhonePlanRunner(driver)
        assertEquals(PlanOutcome.EXPECT_FAILED,runner.execute(plan).outcome)
        inputOnly = false
        screenText = "另一个页面"
        assertEquals(PlanOutcome.COMPLETED,runner.execute(plan).outcome)
        assertEquals(PlanOutcome.EXPECT_FAILED,runner.execute(plan).outcome)
        assertEquals(3,intents)
        assertEquals(null,SearchRoute.intent("test.editor","a&b"))
    }
    @Test
    fun evidenceComesFromOneResultAndExcludesInput() {
        val page = ScreenObservation("s1", packageName="test", elements=listOf(
            ScreenElement(1, "海边民宿", editable=true),
            ScreenElement(2, "听潮小院双床房 189元 含早餐"),
            ScreenElement(3, "山景房 89元"),
            ScreenElement(4, "秘密数据", isPassword=true)
        ))
        val evidence = visibleEvidence(page,"搜索海边民宿","「海边民宿」「听潮小院双床房」「189元」「秘密数据」")
        assertEquals(listOf("听潮小院双床房","189元"), evidence)
        assertEquals(listOf("听潮小院双床房"), visibleEvidence(page,"搜索海边民宿","「听潮小院双床房」「89元」"))
        assertTrue(visibleEvidence(page,"搜索海边民宿","找到「海边民宿」").isEmpty())
    }
}
