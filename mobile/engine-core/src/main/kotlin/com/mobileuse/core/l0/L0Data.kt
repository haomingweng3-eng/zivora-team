package com.mobileuse.core.l0

import com.mobileuse.core.data.DataDir
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import java.io.File

/**
 * L0 要用的数据文件（电脑上 experiments/v0/push_data.py 从 agent/l0data 转的 JSON，推进 App 的 files/data）：
 * 说法表（phrases.json、words.json、skills 目录下的 JSON）、页面地图（pages 目录下的 JSON）、弹窗规则（popups.json）、拼音（pinyin.json）。
 * 读一次存着；推了新数据（data reload）就换一份新的。
 */
class L0Data(val phrases: Phrases.Data, val skills: List<Map<String, Any?>>, val pages: Map<String, Map<String, Any?>>,
             val popups: List<Map<String, Any?>>, val words: Map<String, Any?>, val version: String) {
    companion object {
        private val json = Json { isLenient = false }

        private fun read(f: File): JsonElement = json.parseToJsonElement(f.readText())

        /** 从一个目录读（手机上是 files/data，电脑上的测试是 push_data.py --out 转好的目录）。 */
        fun load(root: File): L0Data {
            val words = read(File(root, "words.json")).py().asMap()
            val phrases = read(File(root, "phrases.json")).py().asList()
            val skills = (File(root, "skills").listFiles { f -> f.name.endsWith(".json") } ?: emptyArray())
                .sortedBy { it.name }
                .flatMap { f -> read(f).py().let { if (it is List<*>) it.map { x -> x.asMap() } else listOf(it.asMap()) } }
            val pages = LinkedHashMap<String, Map<String, Any?>>()
            for (f in (File(root, "pages").listFiles { f -> f.name.endsWith(".json") } ?: emptyArray()).sortedBy { it.name }) {
                val m = read(f).py().asMap()
                pages[(m["app"] as String?) ?: f.name.removeSuffix(".json")] = m
            }
            val popups = File(root, "popups.json").let { if (it.exists()) read(it).py().asList().map { x -> x.asMap() } else emptyList() }
            val pinyin = File(root, "pinyin.json").takeIf { it.exists() }?.let {
                val p = read(it).py().asMap()
                Pinyin(p["chars"].asMap().mapValues { e -> e.value as String }, p["phrases"].asMap().mapValues { e -> e.value as String })
            }
            val data = Phrases.Data(phrases, skills, words, Cities.ZONES.keys, pinyin)
            return L0Data(data, skills, pages, popups, words, DataDir(root).version())
        }
    }
}

/** 城市 → 时区（只认这张表里的；一个国家有好几个时区的不认）。agent/l0_general.py 的 CITIES，顺序照抄（说法表的词典照它）。 */
object Cities {
    val ZONES: Map<String, String> = linkedMapOf(
        "纽约" to "America/New_York", "华盛顿" to "America/New_York", "波士顿" to "America/New_York", "多伦多" to "America/Toronto",
        "芝加哥" to "America/Chicago", "洛杉矶" to "America/Los_Angeles", "旧金山" to "America/Los_Angeles",
        "西雅图" to "America/Los_Angeles", "温哥华" to "America/Vancouver", "夏威夷" to "Pacific/Honolulu", "檀香山" to "Pacific/Honolulu",
        "墨西哥城" to "America/Mexico_City", "圣保罗" to "America/Sao_Paulo", "布宜诺斯艾利斯" to "America/Argentina/Buenos_Aires",
        "伦敦" to "Europe/London", "英国" to "Europe/London", "巴黎" to "Europe/Paris", "法国" to "Europe/Paris", "柏林" to "Europe/Berlin",
        "德国" to "Europe/Berlin", "罗马" to "Europe/Rome", "意大利" to "Europe/Rome", "马德里" to "Europe/Madrid", "西班牙" to "Europe/Madrid",
        "阿姆斯特丹" to "Europe/Amsterdam", "布鲁塞尔" to "Europe/Brussels", "苏黎世" to "Europe/Zurich", "维也纳" to "Europe/Vienna",
        "斯德哥尔摩" to "Europe/Stockholm", "雅典" to "Europe/Athens", "莫斯科" to "Europe/Moscow", "伊斯坦布尔" to "Europe/Istanbul",
        "开罗" to "Africa/Cairo", "埃及" to "Africa/Cairo", "约翰内斯堡" to "Africa/Johannesburg", "迪拜" to "Asia/Dubai",
        "多哈" to "Asia/Qatar", "利雅得" to "Asia/Riyadh", "德黑兰" to "Asia/Tehran", "新德里" to "Asia/Kolkata", "孟买" to "Asia/Kolkata",
        "印度" to "Asia/Kolkata", "曼谷" to "Asia/Bangkok", "泰国" to "Asia/Bangkok", "河内" to "Asia/Ho_Chi_Minh",
        "胡志明市" to "Asia/Ho_Chi_Minh", "越南" to "Asia/Ho_Chi_Minh", "新加坡" to "Asia/Singapore", "吉隆坡" to "Asia/Kuala_Lumpur",
        "雅加达" to "Asia/Jakarta", "马尼拉" to "Asia/Manila", "东京" to "Asia/Tokyo", "大阪" to "Asia/Tokyo", "日本" to "Asia/Tokyo",
        "首尔" to "Asia/Seoul", "韩国" to "Asia/Seoul", "悉尼" to "Australia/Sydney", "墨尔本" to "Australia/Melbourne",
        "布里斯班" to "Australia/Brisbane", "珀斯" to "Australia/Perth", "奥克兰" to "Pacific/Auckland", "惠灵顿" to "Pacific/Auckland",
        "新西兰" to "Pacific/Auckland", "香港" to "Asia/Hong_Kong", "澳门" to "Asia/Macau", "台北" to "Asia/Taipei",
    )
}
