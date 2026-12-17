package com.phonework.l2

import java.util.concurrent.atomic.AtomicBoolean
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertTrue

internal class FakePhoneDriver(private val frames: MutableList<ScreenObservation>) : PhoneDriver {
    var cursor = 0
    val actions = mutableListOf<String>()

    private fun current(): ScreenObservation = frames[cursor.coerceIn(0, frames.lastIndex)]
    private fun advance(): ScreenObservation {
        if (cursor < frames.lastIndex) cursor++
        return current()
    }

    override fun readScreen(surface: String): ScreenObservation = current()
    override fun openApp(app: String, surface: String): Boolean {
        actions.add("open:$app")
        return true
    }
    override fun openUrl(url: String, surface: String): Boolean {
        actions.add("url:$url")
        return true
    }
    override fun tap(element: ScreenElement, longPress: Boolean, surface: String): Boolean {
        actions.add("tap:${element.label}")
        return true
    }
    override fun typeText(text: String, target: ScreenElement?, submit: Boolean, surface: String): Boolean {
        actions.add("type:$text:submit=$submit")
        return true
    }
    override fun scroll(dir: String, target: ScreenElement?, surface: String): Boolean {
        actions.add("scroll:$dir")
        return true
    }
    override fun pressKey(key: String, surface: String): Boolean {
        actions.add("key:$key")
        return true
    }
    override fun waitNextObservation(surface: String, maxWaitMs: Long): ScreenObservation = advance()
}

class PhonePlanParserAndRunnerTest {

    @Test
    fun `tool catalog remains fixed and exposes run and handoff`() {
        val names = PhoneToolCatalog.tools.map { it.name }.toSet()
        assertEquals(14, names.size)
        assertTrue(PhoneToolCatalog.RUN in names)
        assertTrue(PhoneToolCatalog.HANDOFF in names)
        assertTrue(PhoneToolCatalog.COLLECT in names)
    }

    @Test
    fun `parser enforces strict schema boundaries and collects non-fatal warnings`() {
        val plan = PhonePlanParser.parse(
            """
            {
              "screen": "main",
              "extra_meta": "ignored",
              "steps": [
                {"do": "open", "app": "com.sankuai.meituan"},
                {"do": "collect", "on": {"role": "list"}, "max_pages": 99, "until": "底线"}
              ]
            }
            """.trimIndent()
        )
        assertEquals(2, plan.steps.size)
        val collect = plan.steps[1] as PlanStep.Collect
        assertEquals(30, collect.maxPages)
        assertTrue(plan.warnings.any { it.contains("extra_meta") })
        assertTrue(plan.warnings.any { it.contains("max_pages") })

        // Reject mixed ByRef and ByLiteral selector
        assertFailsWith<PlanParseException> {
            PhonePlanParser.parse("""{"steps":[{"do":"tap","on":{"screen":"s1","id":1,"text":"搜索"}}]}""")
        }
        // Reject background prefix on main screen plan
        assertFailsWith<PlanParseException> {
            PhonePlanParser.parse("""{"screen":"main","steps":[{"do":"tap","on":{"screen":"b2","id":1}}]}""")
        }
    }

    @Test
    fun `runner auto-dismisses splash popup, executes batch steps, and collects list`() {
        val f0 = ScreenObservation("s1", "main", "com.android.launcher", elements = emptyList())
        val f1Popup = ScreenObservation(
            "s2", "main", "com.sankuai.meituan",
            elements = listOf(ScreenElement(1, "跳过广告", role = "button", clickable = true))
        )
        val f2Home = ScreenObservation(
            "s3", "main", "com.sankuai.meituan",
            elements = listOf(ScreenElement(1, "搜索", role = "input", editable = true, clickable = true))
        )
        val f3Results = ScreenObservation(
            "s4", "main", "com.sankuai.meituan",
            elements = listOf(
                ScreenElement(1, "综合", role = "tab"),
                ScreenElement(2, "商品列表", role = "list"),
                ScreenElement(3, "轻食沙拉 4.9分", role = "item", listId = 2),
                ScreenElement(4, "牛油果鸡胸碗 4.8分", role = "item", listId = 2),
            )
        )

        val driver = FakePhoneDriver(mutableListOf(f0, f1Popup, f2Home, f3Results))
        val runner = PhonePlanRunner(driver, SafetyGate())

        val plan = PhonePlanParser.parse(
            """
            {
              "steps": [
                {"do": "open", "app": "com.sankuai.meituan"},
                {"do": "tap", "on": {"text": "搜索", "role": "input"}},
                {"do": "type", "text": "高分轻食", "submit": true, "expect": {"exists": {"text": "综合", "role": "tab"}}},
                {"do": "tap", "on": {"text": "不存在的可选按钮"}, "optional": true},
                {"do": "collect", "on": {"role": "list"}, "max_pages": 2, "until": "牛油果"}
              ]
            }
            """.trimIndent()
        )

        val res = runner.execute(plan, AtomicBoolean(false))
        assertEquals(PlanOutcome.COMPLETED, res.outcome)
        assertEquals(listOf("跳过广告"), res.dismissedPopups)
        assertTrue(res.collectedItems.any { it.contains("轻食沙拉") })
        assertTrue(res.collectedItems.any { it.contains("牛油果鸡胸碗") })
        assertTrue(driver.actions.contains("tap:跳过广告"))
        assertTrue(driver.actions.contains("type:高分轻食:submit=true"))
    }

    @Test
    fun `runner refuses ambiguous targets instead of guessing`() {
        val ambiguousScreen = ScreenObservation(
            "s1", "main", "com.example.app",
            elements = listOf(
                ScreenElement(1, "详情", role = "button", clickable = true),
                ScreenElement(2, "详情", role = "button", clickable = true),
            )
        )
        val runner = PhonePlanRunner(FakePhoneDriver(mutableListOf(ambiguousScreen)))
        val plan = PhonePlanParser.parse("""{"steps":[{"do":"tap","on":{"text":"详情"}}]}""")
        val res = runner.execute(plan)
        assertEquals(PlanOutcome.AMBIGUOUS, res.outcome)
        assertEquals(2, res.candidates.size)
    }
}
