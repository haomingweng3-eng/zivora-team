package com.mobileuse.core.l0

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import java.time.DayOfWeek
import java.time.LocalDate
import java.time.ZoneId
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter
import java.time.temporal.ChronoUnit

/**
 * 认出来的指令（agent/l0.py 的 Plan）：哪个入口、参数、入口之后还要模型做的、整理以后的话、谁认的（table 说法表，l1 是 L1）。
 * 参数的值照 Python 的类型：String、Int、Double、Boolean、null、ZonedDateTime（闹钟、日程的时刻）、List、Map。
 */
data class Plan(
    val skill: String,
    val slots: MutableMap<String, Any?> = linkedMapOf(),
    var rest: String = "",
    var said: String = "",
    var by: String = "",
) {
    fun str(key: String): String = slots[key]?.let { Py.str(it) } ?: ""
    fun int(key: String): Int = (slots[key] as Number).toInt()
    fun dbl(key: String): Double = (slots[key] as Number).toDouble()
    fun bool(key: String): Boolean? = slots[key] as Boolean?
    fun time(key: String): ZonedDateTime = slots[key] as ZonedDateTime
}

/** 北京时间（手机上的作品也照它算：用户在国内）。 */
val BEIJING: ZoneId = ZoneId.of("Asia/Shanghai")

/** 数字、时间、时长的换算（agent/l0.py 前半）。认时间的规矩（拿不准就不认）见那个文件的开头。 */
object L0Time {
    private val CN = mapOf('零' to 0, '〇' to 0, '一' to 1, '二' to 2, '两' to 2, '三' to 3, '四' to 4, '五' to 5, '六' to 6,
        '七' to 7, '八' to 8, '九' to 9)
    const val NUM = "(?:\\d{1,3}|[零〇一二两三四五六七八九十百]{1,5})"
    private const val CN_CHARS = "零〇一二两三四五六七八九十百"

    /** 「7」→ 7、「七」→ 7、「十五」→ 15、「二十三」→ 23、「一百二十」→ 120、「零五」→ 5；认不出回 null。 */
    fun cnNumber(s: String?): Int? {
        if (s.isNullOrEmpty()) return null
        if (Py.isDigits(s)) return s.toBigInteger().let { if (it.bitLength() < 31) it.toInt() else null }
        if (s.any { it !in CN_CHARS }) return null
        var total = 0
        var num = 0
        for (c in s) {
            when (c) {
                in CN -> num = CN.getValue(c)
                '十' -> {
                    total += (if (num == 0) 1 else num) * 10
                    num = 0
                }
                '百' -> {
                    total += (if (num == 0) 1 else num) * 100
                    num = 0
                }
            }
        }
        return total + num
    }

    private val WEEK = mapOf('一' to 0, '二' to 1, '三' to 2, '四' to 3, '五' to 4, '六' to 5, '日' to 6, '天' to 6)

    /** 周一是 0（Python 的 weekday()）。 */
    fun weekday(t: ZonedDateTime): Int = t.dayOfWeek.value - 1
    fun weekday(d: LocalDate): Int = d.dayOfWeek.value - 1

    private val FIXED = mapOf("今天" to 0, "今早" to 0, "今晚" to 0, "今儿" to 0, "明天" to 1, "明早" to 1, "明晚" to 1, "明儿" to 1,
        "后天" to 2, "大后天" to 3)
    private val WEEKDAY_RX = Py.re("(下)?(?:周|星期|礼拜)([一二三四五六日天])")
    private val DOM_RX = Py.re("(?:($NUM)月)?($NUM)[日号]")

    /** 日子 → 离今天几天（0 是今天）；说的是哪年哪月哪号的，日子过了回 null。 */
    fun dayOffset(day: String?, now: ZonedDateTime): Int? {
        if (day == null) return null
        FIXED[day]?.let { return it }
        Py.fullmatch(WEEKDAY_RX, day)?.let { m ->
            val want = WEEK.getValue(m.group(2)[0])
            return if (m.group(1) != null) (7 - weekday(now)) + want else Math.floorMod(want - weekday(now), 7)
        }
        Py.fullmatch(DOM_RX, day)?.let { m ->
            val month = if (m.group(1) != null) cnNumber(m.group(1)) else now.monthValue
            val dom = cnNumber(m.group(2))
            if (month == null || dom == null) return null
            val target = try {
                LocalDate.of(now.year, month, dom)
            } catch (e: java.time.DateTimeException) {
                return null
            }
            val delta = ChronoUnit.DAYS.between(now.toLocalDate(), target).toInt()
            return if (delta >= 0) delta else null
        }
        return null
    }

    /** 说的钟点加上上午下午 → 24 小时制；拿不准的回 null。 */
    fun hour24(hour: Int?, period: String?): Int? {
        if (hour == null || hour > 24) return null
        return when (period) {
            "凌晨" -> if (hour == 12) 0 else if (hour <= 5) hour else null
            "清晨", "早上", "早晨", "上午", "早" -> if (hour in 1..12) hour else null
            "中午" -> if (hour == 11 || hour == 12) hour else if (hour == 1 || hour == 2) hour + 12 else null
            "下午", "傍晚" -> if (hour in 1..11) hour + 12 else if (hour == 12) 12 else null
            "晚上", "夜里", "夜间", "晚" -> if (hour in 6..11) hour + 12 else null
            else -> if (hour in 6..11 || hour in 13..23) hour else if (hour == 12) 12 else null
        }
    }

    /** 从 day、period、hour、half、quarter、minute 算出具体的时刻；拿不准、已经过了的回 null。 */
    fun whenFrom(groups: Map<String, Any?>, now: ZonedDateTime, needDay: Boolean = false): ZonedDateTime? {
        val day = groups["day"] as String?
        var period = groups["period"] as String?
        if ((day == "今早" || day == "明早") && period.isNullOrEmpty()) period = "早上"
        if ((day == "今晚" || day == "明晚") && period.isNullOrEmpty()) period = "晚上"
        var hour = hour24(cnNumber(groups["hour"] as String?), period) ?: return null
        val minute: Int? = when {
            Py.truthy(groups["half"]) -> 30
            Py.truthy(groups["quarter"]) -> if (groups["quarter"] == "一刻") 15 else 45
            Py.truthy(groups["minute"]) -> cnNumber(groups["minute"] as String)
            else -> 0
        }
        if (minute == null || minute !in 0..59 || hour == 24 && minute != 0) return null
        hour %= 24
        if (day == null) {
            if (needDay) return null
            val t = now.withHour(hour).withMinute(minute).withSecond(0).withNano(0)
            return if (t.isAfter(now.plusMinutes(1))) t else t.plusDays(1)
        }
        if (now.hour < 5 && day in setOf("明天", "明早", "明晚", "明儿", "今晚")) return null
        val offset = dayOffset(day, now) ?: return null
        val t = now.plusDays(offset.toLong()).withHour(hour).withMinute(minute).withSecond(0).withNano(0)
        return if (t.isAfter(now.plusMinutes(1))) t else null
    }

    private val DUR = Py.re("(?:(?P<h>$NUM)个?(?P<hh>半)?(?:小时|钟头))?(?:(?P<m>$NUM)分(?:钟)?(?P<mh>半)?)?(?:(?P<s>$NUM)秒钟?)?")

    /** 时长 → 秒：「10分钟」「半小时」「一个半小时」「1小时20分钟」「一分半」「90秒」。认不出、超出 1 秒～24 小时的回 null。 */
    fun secondsFrom(text0: String): Int? {
        val text = if (text0.endsWith("个钟")) text0.replace("个钟", "个钟头") else text0
        if (text == "半小时" || text == "半个小时" || text == "半个钟头") return 1800
        val m = Py.fullmatch(DUR, text) ?: return null
        if (listOf("h", "m", "s").none { !m.group(it).isNullOrEmpty() }) return null
        var sec = 0L
        if (!m.group("h").isNullOrEmpty()) {
            val h = cnNumber(m.group("h")) ?: return null
            sec += h * 3600L + if (!m.group("hh").isNullOrEmpty()) 1800 else 0
        }
        if (!m.group("m").isNullOrEmpty()) {
            val mi = cnNumber(m.group("m")) ?: return null
            sec += mi * 60L + if (!m.group("mh").isNullOrEmpty()) 30 else 0
        }
        if (!m.group("s").isNullOrEmpty()) {
            val s = cnNumber(m.group("s")) ?: return null
            sec += s
        }
        return if (sec in 1 until 86400) sec.toInt() else null
    }

    private val HM: DateTimeFormatter = DateTimeFormatter.ofPattern("HH:mm")
    const val WEEK_NAMES = "一二三四五六日"

    /** 给用户听的时刻：「明天（10月8日 周四）07:00」。 */
    fun sayTime(t: ZonedDateTime, now: ZonedDateTime): String {
        val days = ChronoUnit.DAYS.between(now.toLocalDate(), t.toLocalDate()).toInt()
        val head = mapOf(0 to "今天", 1 to "明天", 2 to "后天")[days] ?: ""
        val week = WEEK_NAMES[weekday(t)]
        return if (head.isNotEmpty()) "$head（${t.monthValue}月${t.dayOfMonth}日 周$week）${t.format(HM)}"
        else "${t.monthValue}月${t.dayOfMonth}日（周$week）${t.format(HM)}"
    }

    fun saySeconds(sec: Int): String {
        val h = sec / 3600
        val m = sec % 3600 / 60
        val s = sec % 60
        return listOf(if (h != 0) "$h 小时" else "", if (m != 0) "$m 分钟" else "", if (s != 0) "$s 秒" else "").joinToString("")
            .ifEmpty { "0 秒" }
    }

    fun hm(t: ZonedDateTime): String = t.format(HM)

    @Suppress("unused")
    private val MONDAY = DayOfWeek.MONDAY
}

/** 整理指令（记日志、回给用户、Plan.said 用）：全角标点换半角，中文、数字之间的空格去掉，去掉「请」「帮我」「一下」「吧」这类客气话。 */
object Normalize {
    private val HEAD = Py.re("^(?:请你?|麻烦你?|你?帮我|帮忙|给我|替我|能不能|能否|可不可以|可以|能|你)+")
    private val TAIL = Py.re("(?:吧|一下子?|好吗|好不好|可以吗|行吗|吗|呢|谢谢|谢了|呗|啊|呀|哦|喔|嘛)*[。.!！~～?？,，]*$")
    private val SPACES = Py.re("\\s+")
    private val GLUE = Py.re("(?<=[一-鿿\\d,:;?()「」“”])\\s+|\\s+(?=[一-鿿\\d,:;?()「」“”])")

    fun normalize(text: String): String {
        var t = Py.strip(text)
        for ((a, b) in listOf("：" to ":", "，" to ",", "；" to ";", "？" to "?", "（" to "(", "）" to ")", "、" to ",")) {
            t = t.replace(a, b)
        }
        t = Py.sub(SPACES, " ", t)
        t = Py.sub(GLUE, "", t)
        t = Py.sub(HEAD, "", t)
        t = Py.sub(TAIL, "", t)
        return Py.strip(t, " ,")
    }
}

/** JSON（推到手机的数据文件、电脑发来的命令）→ Python 那样的值：字符串、整数、小数、真假、空、列表、字典（键按原来的先后）。 */
fun JsonElement.py(): Any? = when (this) {
    is JsonNull -> null
    is JsonPrimitive -> when {
        isString -> content
        booleanOrNull != null -> booleanOrNull
        content.any { it == '.' || it == 'e' || it == 'E' } -> content.toDouble()
        else -> content.toLong().let { if (it in Int.MIN_VALUE..Int.MAX_VALUE) it.toInt() else it }
    }
    is JsonArray -> map { it.py() }
    is JsonObject -> LinkedHashMap<String, Any?>().also { m -> for ((k, v) in this) m[k] = v.py() }
}

/** 反过来：Python 那样的值 → JSON（回给电脑、记日志）。时刻写成带时区的 ISO（和 Python 的 isoformat 一样）。 */
fun toJson(v: Any?): JsonElement = when (v) {
    null -> JsonNull
    is JsonElement -> v
    is String -> JsonPrimitive(v)
    is Boolean -> JsonPrimitive(v)
    is Int -> JsonPrimitive(v)
    is Long -> JsonPrimitive(v)
    is Double -> JsonPrimitive(v)
    is Float -> JsonPrimitive(v.toDouble())
    is ZonedDateTime -> JsonPrimitive(v.format(DateTimeFormatter.ISO_OFFSET_DATE_TIME))
    is Pair<*, *> -> JsonArray(listOf(toJson(v.first), toJson(v.second)))
    is Map<*, *> -> JsonObject(LinkedHashMap<String, JsonElement>().also { m -> for ((k, x) in v) m[k.toString()] = toJson(x) })
    is Iterable<*> -> JsonArray(v.map { toJson(it) })
    is Array<*> -> JsonArray(v.map { toJson(it) })
    else -> JsonPrimitive(v.toString())
}

@Suppress("UNCHECKED_CAST")
fun Any?.asMap(): Map<String, Any?> = (this as? Map<String, Any?>) ?: emptyMap()

fun Any?.asList(): List<Any?> = (this as? List<Any?>) ?: emptyList()

/** 列表里的每一项照 str() 转成字符串（YAML 里写成数的词，Python 那边也是 map(str, …)）。 */
fun Any?.strList(): List<String> = asList().map { Py.str(it) }
