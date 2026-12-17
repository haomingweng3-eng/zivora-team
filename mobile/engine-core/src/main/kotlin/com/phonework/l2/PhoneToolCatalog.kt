package com.phonework.l2

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/**
 * Fixed MCP tool catalog ported from dsh-Go (`PhoneToolCatalog.kt`).
 *
 * INVARIANT: Tool names, descriptions, and JSON schemas MUST remain completely fixed
 * regardless of current permission toggles so LLM prefix KV-cache is never invalidated.
 * Unavailable permissions return an actionable message at call time instead.
 */
object PhoneToolCatalog {
    const val APPS = "apps"
    const val OPEN = "open"
    const val INTENT = "intent"
    const val CALENDAR_LIST = "calendar_list"
    const val NOTIFY = "notify"
    const val CLIPBOARD = "clipboard"
    const val SCREEN = "screen"
    const val COLLECT = "collect"
    const val TAP = "tap"
    const val TYPE = "type"
    const val SCROLL = "scroll"
    const val KEY = "key"
    const val RUN = "run"
    const val HANDOFF = "handoff"

    val INTENT_KINDS = listOf("alarm", "timer", "calendar", "dial", "sms_draft", "share", "navigate", "settings")
    val KEYS = listOf("back", "home", "recents", "notifications")
    val DIRECTIONS = listOf("up", "down", "left", "right")
    val ROLE_ALIASES = setOf(
        "button", "input", "list", "tab", "text", "image", "heading",
        "switch", "checkbox", "radio", "slider", "combobox", "link", "item"
    )

    data class ToolDef(
        val name: String,
        val description: String,
        val properties: JsonObject,
        val required: List<String> = emptyList(),
    ) {
        fun toMcpSchema(): JsonObject = buildJsonObject {
            put("name", name)
            put("description", description)
            put("inputSchema", buildJsonObject {
                put("type", "object")
                put("properties", properties)
                if (required.isNotEmpty()) {
                    put("required", buildJsonArray { required.forEach { add(JsonPrimitive(it)) } })
                }
                put("additionalProperties", false)
            })
        }
    }

    private fun str(desc: String) = buildJsonObject {
        put("type", "string")
        put("description", desc)
    }

    private fun bool(desc: String) = buildJsonObject {
        put("type", "boolean")
        put("description", desc)
    }

    private fun integer(desc: String) = buildJsonObject {
        put("type", "integer")
        put("description", desc)
    }

    private fun enumStr(values: List<String>, desc: String) = buildJsonObject {
        put("type", "string")
        put("enum", buildJsonArray { values.forEach { add(JsonPrimitive(it)) } })
        put("description", desc)
    }

    val tools: List<ToolDef> = listOf(
        ToolDef(
            APPS,
            "列出手机上可打开的应用（名称与包名）。",
            buildJsonObject { put("query", str("按应用名或包名过滤，可省略")) },
        ),
        ToolDef(
            OPEN,
            "打开指定应用或链接（app 与 url 二选一）。background=true 表示在 Android 14+ 后台虚拟屏打开。",
            buildJsonObject {
                put("app", str("包名或应用名称"))
                put("query", str("可选，仅配合 app 搜索公开关键词，不能用于发送、下单等操作"))
                put("url", str("网页或深链"))
                put("background", bool("是否在后台屏运行"))
            },
        ),
        ToolDef(
            INTENT,
            "优先通过系统原生 Intent 完成事务（闹钟、计时、日历、拨号、分享、导航、系统设置），能直达就不点 UI。",
            buildJsonObject {
                put("kind", enumStr(INTENT_KINDS, "事务类型"))
                put("hour", integer("时 0-23"))
                put("minute", integer("分 0-59"))
                put("message", str("闹钟/计时标签"))
                put("title", str("日程标题"))
                put("begin", str("开始时间 ISO-8601"))
                put("destination", str("导航目的地"))
                put("text", str("分享或短信文本"))
            },
            required = listOf("kind"),
        ),
        ToolDef(
            CALENDAR_LIST,
            "读取手机本机日历指定日期范围内的日程。",
            buildJsonObject {
                put("from", str("起始日期 YYYY-MM-DD"))
                put("to", str("结束日期 YYYY-MM-DD"))
            },
        ),
        ToolDef(
            NOTIFY,
            "向用户推送一条手机进度或结果通知。",
            buildJsonObject {
                put("title", str("通知标题"))
                put("body", str("通知正文"))
            },
            required = listOf("title", "body"),
        ),
        ToolDef(
            CLIPBOARD,
            "读取或写入手机剪贴板（写入用于跨 App 传递长文本）。",
            buildJsonObject {
                put("op", enumStr(listOf("read", "write"), "操作类型"))
                put("text", str("写入的文本"))
            },
            required = listOf("op"),
        ),
        ToolDef(
            SCREEN,
            "读取当前屏幕的脱敏无障碍语义树（缺失文字自动用端侧 OCR 补全），返回带屏幕号 sN 与元素编号的观察。",
            buildJsonObject {
                put("screen", enumStr(listOf("main", "background"), "读取主屏或后台屏"))
                put("include_screenshot", bool("仅在视觉歧义时附带缩略截图"))
            },
        ),
        ToolDef(
            COLLECT,
            "对列表容器执行有界翻页采集（1-30 页），自动去重并在命中 until 停止词时提前结束。",
            buildJsonObject {
                put("text", str("列表或其内部定位文字"))
                put("max_pages", integer("最多翻页数 1-30，默认 5"))
                put("until", str("出现即停止采集的子串"))
            },
        ),
        ToolDef(
            TAP,
            "点击或长按唯一目标控件（支持 screen+id 编号或精确文字匹配，歧义时拒绝盲点）。",
            buildJsonObject {
                put("screen", str("屏幕号，如 s7"))
                put("id", integer("目标元素编号"))
                put("text", str("精确匹配可见文字"))
                put("long", bool("是否长按"))
            },
        ),
        ToolDef(
            TYPE,
            "在焦点输入框或指定输入框中替换输入文本，可选 submit=true 提交搜索。",
            buildJsonObject {
                put("text", str("要输入的文本"))
                put("screen", str("屏幕号，可省略"))
                put("id", integer("输入框编号，可省略"))
                put("submit", bool("是否自动提交回车或点搜索"))
            },
            required = listOf("text"),
        ),
        ToolDef(
            SCROLL,
            "沿指定方向滚动列表或当前页面。",
            buildJsonObject {
                put("dir", enumStr(DIRECTIONS, "滚动方向"))
                put("screen", str("屏幕号，可省略"))
                put("id", integer("目标容器编号，可省略"))
            },
            required = listOf("dir"),
        ),
        ToolDef(
            KEY,
            "执行系统全局按键（返回、回桌面、最近任务、通知栏）。",
            buildJsonObject { put("key", enumStr(KEYS, "系统按键")) },
            required = listOf("key"),
        ),
        ToolDef(
            RUN,
            "批量顺序执行可预见的连续步骤（open/tap/type/scroll/key/wait/collect/read），每步可带 expect 后置条件与 optional:true 容错跳过；等待期间本机自动点掉低风险广告/升级弹窗。",
            buildJsonObject {
                put("screen", enumStr(listOf("main", "background"), "固定执行屏幕，默认 main"))
                put("steps", buildJsonObject {
                    put("type", "array")
                    put("description", "顺序执行步骤数组，每步含 do 字段（open/tap/type/scroll/key/wait/collect/read）及对应参数")
                    put("items", buildJsonObject {
                        put("type", "object")
                        put("properties", buildJsonObject {
                            put("do", enumStr(listOf("open", "tap", "type", "scroll", "key", "wait", "collect", "read"), "动作类型"))
                            put("app", str("do=open 时的应用名或包名"))
                            put("query", str("可选，仅配合 app 搜索公开关键词，不能用于发送、下单等操作"))
                            put("url", str("do=open 时的网址"))
                            put("on", buildJsonObject {
                                put("type", "object")
                                put("description", "目标选择器：{\"screen\":\"s1\",\"id\":3} 或 {\"text\":\"按钮文字\"}")
                            })
                            put("text", str("do=type 时要输入的文字"))
                            put("submit", bool("do=type 时是否提交回车"))
                            put("dir", enumStr(DIRECTIONS, "do=scroll 时的滚动方向"))
                            put("key", enumStr(KEYS, "do=key 时的按键"))
                            put("optional", bool("找不到元素时是否跳过不报错"))
                        })
                        put("required", buildJsonArray { add(JsonPrimitive("do")) })
                    })
                })
            },
            required = listOf("steps"),
        ),
        ToolDef(
            HANDOFF,
            "遇到密码、验证码、人工登录、付款确认或需要用户拍板时，保留当前现场并交还用户。",
            buildJsonObject {
                put("reason", str("交还原因分类：login / captcha / payment / permission / user_decision"))
                put("message", str("向用户清晰说明当前进度以及需要用户做什么"))
            },
            required = listOf("reason", "message"),
        ),
    )

    fun toMcpToolsArray(): JsonArray = buildJsonArray {
        tools.forEach { add(it.toMcpSchema()) }
    }
}
