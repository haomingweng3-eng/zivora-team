package com.phonework.l2

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.longOrNull

class PlanParseException(message: String) : IllegalArgumentException(message)

/**
 * Strict model-input boundary parser for `run` tool JSON plans (aligned with dsh-Go `phone-runtime.md`).
 */
object PhonePlanParser {
    private val json = Json { ignoreUnknownKeys = false; isLenient = false }
    private val screenRefRegex = Regex("^([sb])([1-9][0-9]*)$")

    fun parse(rawJson: String): PhonePlan {
        val root = try {
            json.parseToJsonElement(rawJson)
        } catch (e: Exception) {
            throw PlanParseException("计划 JSON 无法解析：${e.message}")
        }
        if (root !is JsonObject) throw PlanParseException("计划顶层必须是 JSON 对象")
        return parseObject(root)
    }

    fun parseObject(root: JsonObject): PhonePlan {
        val warnings = mutableListOf<String>()
        val allowedTop = setOf("steps", "screen")
        warnUnknown(root, allowedTop, "plan", warnings)

        val screen = root["screen"]?.asStrictString("plan.screen") ?: "main"
        if (screen != "main" && screen != "background") {
            throw PlanParseException("screen 仅支持 main 或 background，收到：$screen")
        }
        val expectedPrefix = if (screen == "background") "b" else "s"

        val stepsEl = root["steps"] ?: throw PlanParseException("缺少必填字段 steps")
        if (stepsEl !is JsonArray || stepsEl.isEmpty()) {
            throw PlanParseException("steps 必须是非空数组")
        }
        if (stepsEl.size > 30) {
            throw PlanParseException("单次计划步骤过多（最多 30 步），收到 ${stepsEl.size}")
        }

        val parsedSteps = stepsEl.mapIndexed { idx, el ->
            if (el !is JsonObject) throw PlanParseException("steps[$idx] 必须是对象")
            parseStep(el, "steps[$idx]", expectedPrefix, warnings)
        }

        return PhonePlan(screen = screen, steps = parsedSteps, warnings = warnings)
    }

    private fun parseStep(
        obj: JsonObject,
        path: String,
        expectedPrefix: String,
        warnings: MutableList<String>,
    ): PlanStep {
        val doOp = obj["do"]?.asStrictString("$path.do")
            ?: throw PlanParseException("$path 缺少必填字段 do")
        val optional = obj["optional"]?.asStrictBool("$path.optional") ?: false
        val rawTimeout = obj["timeout_ms"]?.asStrictLong("$path.timeout_ms")
        val timeoutMs = rawTimeout?.let {
            val clamped = it.coerceIn(200L, 30_000L)
            if (clamped != it) warnings.add("$path.timeout_ms=$it 已夹至 $clamped (200..30000)")
            clamped
        }
        val expect = obj["expect"]?.let {
            if (it !is JsonObject) throw PlanParseException("$path.expect 必须是对象")
            parseCondition(it, "$path.expect", expectedPrefix, warnings)
        }

        val common = setOf("do", "expect", "optional", "timeout_ms")

        return when (doOp) {
            "open" -> {
                warnUnknown(obj, common + setOf("app", "url", "query"), path, warnings)
                val app = obj["app"]?.asStrictString("$path.app")?.trim()?.ifEmpty { null }
                val url = obj["url"]?.asStrictString("$path.url")?.trim()?.ifEmpty { null }
                if ((app == null) == (url == null)) {
                    throw PlanParseException("$path (open) 必须在 app 和 url 中二选一")
                }
                val query = obj["query"]?.asStrictString("$path.query")?.trim()
                if (query != null && (app == null || query.isBlank() || query.length > 160 || query.any { it.isISOControl() }))
                    throw PlanParseException("$path 搜索需要目标应用和有效的短关键词")
                PlanStep.Open(app = app, url = url, query = query, expect = expect, optional = optional, timeoutMs = timeoutMs)
            }
            "tap" -> {
                warnUnknown(obj, common + setOf("on", "long"), path, warnings)
                val on = parseSelector(obj["on"], "$path.on", expectedPrefix, warnings)
                val longPress = obj["long"]?.asStrictBool("$path.long") ?: false
                PlanStep.Tap(on = on, longPress = longPress, expect = expect, optional = optional, timeoutMs = timeoutMs)
            }
            "type" -> {
                warnUnknown(obj, common + setOf("text", "on", "submit"), path, warnings)
                val text = obj["text"]?.asStrictString("$path.text")
                    ?: throw PlanParseException("$path (type) 缺少必填字段 text")
                val on = obj["on"]?.let { parseSelector(it, "$path.on", expectedPrefix, warnings) }
                val submit = obj["submit"]?.asStrictBool("$path.submit") ?: false
                PlanStep.Type(text = text, on = on, submit = submit, expect = expect, optional = optional, timeoutMs = timeoutMs)
            }
            "scroll" -> {
                warnUnknown(obj, common + setOf("dir", "on"), path, warnings)
                val dir = obj["dir"]?.asStrictString("$path.dir")
                    ?: throw PlanParseException("$path (scroll) 缺少必填字段 dir")
                if (dir !in PhoneToolCatalog.DIRECTIONS) {
                    throw PlanParseException("$path.dir 仅支持 ${PhoneToolCatalog.DIRECTIONS}，收到 $dir")
                }
                val on = obj["on"]?.let { parseSelector(it, "$path.on", expectedPrefix, warnings) }
                PlanStep.Scroll(dir = dir, on = on, expect = expect, optional = optional, timeoutMs = timeoutMs)
            }
            "key" -> {
                warnUnknown(obj, common + setOf("key"), path, warnings)
                val key = obj["key"]?.asStrictString("$path.key")
                    ?: throw PlanParseException("$path (key) 缺少必填字段 key")
                if (key !in PhoneToolCatalog.KEYS) {
                    throw PlanParseException("$path.key 仅支持 ${PhoneToolCatalog.KEYS}，收到 $key")
                }
                PlanStep.Key(key = key, expect = expect, optional = optional, timeoutMs = timeoutMs)
            }
            "wait" -> {
                warnUnknown(obj, common + setOf("until"), path, warnings)
                val untilEl = obj["until"]
                if (untilEl !is JsonObject) throw PlanParseException("$path (wait) 缺少条件对象 until")
                val until = parseCondition(untilEl, "$path.until", expectedPrefix, warnings)
                PlanStep.Wait(until = until, expect = expect, optional = optional, timeoutMs = timeoutMs)
            }
            "collect" -> {
                warnUnknown(obj, common + setOf("on", "max_pages", "until"), path, warnings)
                val on = parseSelector(obj["on"], "$path.on", expectedPrefix, warnings)
                val rawMaxPages = obj["max_pages"]?.asStrictInt("$path.max_pages") ?: 5
                val maxPages = rawMaxPages.coerceIn(1, 30)
                if (maxPages != rawMaxPages) {
                    warnings.add("$path.max_pages=$rawMaxPages 已夹至 $maxPages (1..30)")
                }
                val until = obj["until"]?.asStrictString("$path.until")?.trim()?.ifEmpty { null }
                PlanStep.Collect(on = on, maxPages = maxPages, until = until, expect = expect, optional = optional, timeoutMs = timeoutMs)
            }
            "read" -> {
                warnUnknown(obj, common, path, warnings)
                PlanStep.Read(expect = expect, optional = optional, timeoutMs = timeoutMs)
            }
            else -> throw PlanParseException("$path 不支持的 do 动作：$doOp")
        }
    }

    private fun parseSelector(
        el: JsonElement?,
        path: String,
        expectedPrefix: String,
        warnings: MutableList<String>,
    ): TargetSelector {
        if (el !is JsonObject) throw PlanParseException("$path 必须是选择器对象")

        val hasRefKeys = el.containsKey("screen") || el.containsKey("id")
        val hasLitKeys = listOf("text", "desc", "view_id", "role", "in", "index").any { el.containsKey(it) }
        if (hasRefKeys && hasLitKeys) {
            throw PlanParseException("$path 编号选择器与字面选择器互斥，不能混用")
        }

        if (hasRefKeys) {
            warnUnknown(el, setOf("screen", "id"), path, warnings)
            val screen = el["screen"]?.asStrictString("$path.screen")
                ?: throw PlanParseException("$path 缺少 screen")
            val match = screenRefRegex.matchEntire(screen)
                ?: throw PlanParseException("$path.screen 格式非法：$screen（应如 s7 或 b2）")
            if (match.groupValues[1] != expectedPrefix) {
                throw PlanParseException("$path.screen=$screen 与计划屏幕前缀 $expectedPrefix 不一致")
            }
            val id = el["id"]?.asStrictInt("$path.id")
                ?: throw PlanParseException("$path 缺少正整数 id")
            if (id < 1) throw PlanParseException("$path.id 必须 >= 1")
            return TargetSelector.ByRef(screen = screen, id = id)
        }

        warnUnknown(el, setOf("text", "desc", "view_id", "role", "in", "index"), path, warnings)
        val text = el["text"]?.asStrictString("$path.text")
        val desc = el["desc"]?.asStrictString("$path.desc")
        val viewId = el["view_id"]?.asStrictString("$path.view_id")
        val role = el["role"]?.asStrictString("$path.role")
        val index = el["index"]?.asStrictInt("$path.index")
        if (index != null && index < 0) throw PlanParseException("$path.index 必须 >= 0")
        if (text == null && desc == null && viewId == null && role == null) {
            throw PlanParseException("$path 字面选择器至少需提供 text/desc/view_id/role 之一")
        }
        val inContainer = el["in"]?.let { parseSelector(it, "$path.in", expectedPrefix, warnings) }
        return TargetSelector.ByLiteral(text, desc, viewId, role, inContainer, index)
    }

    private fun parseCondition(
        obj: JsonObject,
        path: String,
        expectedPrefix: String,
        warnings: MutableList<String>,
    ): PlanCondition {
        if (obj.size != 1) {
            throw PlanParseException("$path 条件对象必须且只能包含一个运算符，收到 ${obj.keys}")
        }
        val (op, value) = obj.entries.first()
        return when (op) {
            "exists" -> PlanCondition.Exists(parseSelector(value, "$path.exists", expectedPrefix, warnings))
            "gone" -> PlanCondition.Gone(parseSelector(value, "$path.gone", expectedPrefix, warnings))
            "app" -> PlanCondition.AppIs(value.asStrictString("$path.app"))
            "changed" -> {
                if (value.asStrictBool("$path.changed") != true) {
                    throw PlanParseException("$path.changed 仅支持 true")
                }
                PlanCondition.Changed
            }
            "text_equals" -> {
                if (value !is JsonObject) throw PlanParseException("$path.text_equals 必须是对象")
                warnUnknown(value, setOf("on", "text"), "$path.text_equals", warnings)
                val on = parseSelector(value["on"], "$path.text_equals.on", expectedPrefix, warnings)
                val text = value["text"]?.asStrictString("$path.text_equals.text")
                    ?: throw PlanParseException("$path.text_equals 缺少 text")
                PlanCondition.TextEquals(on, text)
            }
            "any", "all" -> {
                if (value !is JsonArray || value.isEmpty()) {
                    throw PlanParseException("$path.$op 必须是非空条件数组")
                }
                val children = value.mapIndexed { idx, child ->
                    if (child !is JsonObject) throw PlanParseException("$path.$op[$idx] 必须是条件对象")
                    parseCondition(child, "$path.$op[$idx]", expectedPrefix, warnings)
                }
                if (op == "any") PlanCondition.AnyOf(children) else PlanCondition.AllOf(children)
            }
            else -> throw PlanParseException("$path 不支持的条件运算符：$op")
        }
    }

    private fun warnUnknown(obj: JsonObject, allowed: Set<String>, path: String, warnings: MutableList<String>) {
        val extras = obj.keys - allowed
        if (extras.isNotEmpty()) {
            warnings.add("$path 忽略未知字段(${extras.size}): ${extras.take(6).joinToString(",")}")
        }
    }

    private fun JsonElement.asStrictString(path: String): String {
        val p = this as? JsonPrimitive ?: throw PlanParseException("$path 必须是字符串")
        if (!p.isString) throw PlanParseException("$path 必须是字符串（不做隐式转换）")
        return p.content
    }

    private fun JsonElement.asStrictBool(path: String): Boolean {
        val p = this as? JsonPrimitive ?: throw PlanParseException("$path 必须是布尔值")
        if (p.isString) throw PlanParseException("$path 必须是布尔值（不做字符串转换）")
        return p.booleanOrNull ?: throw PlanParseException("$path 必须是布尔值")
    }

    private fun JsonElement.asStrictInt(path: String): Int {
        val p = this as? JsonPrimitive ?: throw PlanParseException("$path 必须是整数")
        if (p.isString) throw PlanParseException("$path 必须是整数（不做字符串转换）")
        return p.intOrNull ?: throw PlanParseException("$path 必须是整数")
    }

    private fun JsonElement.asStrictLong(path: String): Long {
        val p = this as? JsonPrimitive ?: throw PlanParseException("$path 必须是整数")
        if (p.isString) throw PlanParseException("$path 必须是整数（不做字符串转换）")
        return p.longOrNull ?: throw PlanParseException("$path 必须是整数")
    }
}
