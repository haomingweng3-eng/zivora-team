package com.mobileuse.core.l0

/**
 * 拼音（说法表认「听错了一个同音字」用；Python 那边是 pypinyin 0.55 的 lazy_pinyin）。
 * 手机上没有 pypinyin：电脑推数据时导出一份 pinyin.json（experiments/v0/push_data.py）：chars 是每个字单念的读音（不带声调），
 * phrases 是 pypinyin 词库里的全部词（4.7 万个）和整词的读音。切词照 pypinyin 的做法：
 * 1. 先按是不是汉字切成几段（RE_HANS 的几个区间；不是汉字的几个字连在一起算一段，原样当一个「读音」：「QQ音乐」→ QQ yin yue）；
 * 2. 汉字那几段用词库严格地正向最大匹配（pypinyin.seg.mmseg 的 Seg(no_non_phrases=True)）：
 *    从头一个字一个字往后加，加到不再是任何词的开头为止，取中间最后一个整词；一个整词都没有就只取第一个字；
 * 3. 词库里的词照整词的读音，别的逐字念。
 */
class Pinyin(private val chars: Map<String, String>, private val phrases: Map<String, String>) {
    private val prefixes: Set<String> by lazy {
        HashSet<String>().also { s -> for (p in phrases.keys) for (i in 1..p.length) s.add(p.substring(0, i)) }
    }

    fun of(text: String): String {
        val out = mutableListOf<String>()
        var i = 0
        while (i < text.length) {
            val han = isHan(text[i])
            var j = i
            while (j < text.length && isHan(text[j]) == han) j++
            val run = text.substring(i, j)
            if (han) {
                for (w in cut(run)) out.add(phrases[w] ?: w.map { chars[it.toString()] ?: it.toString() }.joinToString(" "))
            } else {
                out.add(run)
            }
            i = j
        }
        return out.joinToString(" ")
    }

    private fun cut(text: String): List<String> {
        val out = mutableListOf<String>()
        var remain = text
        while (remain.isNotEmpty()) {
            var lastValid = ""
            var broke = false
            for (index in remain.indices) {
                val word = remain.substring(0, index + 1)
                if (word in prefixes) {
                    if (word in phrases) lastValid = word
                } else {
                    if (lastValid.isNotEmpty()) {
                        out.add(lastValid)
                        remain = remain.substring(lastValid.length)
                    } else {
                        out.add(remain.substring(0, 1))
                        remain = remain.substring(1)
                    }
                    broke = true
                    break
                }
            }
            if (!broke) {
                if (lastValid.isNotEmpty()) {
                    out.add(lastValid)
                    remain = remain.substring(lastValid.length)
                } else {
                    if (remain in phrases) out.add(remain) else remain.forEach { out.add(it.toString()) }
                    break
                }
            }
        }
        return out
    }

    companion object {
        /** pypinyin 的 RE_HANS（基本平面里的几个区间）。 */
        fun isHan(c: Char): Boolean = c == '\u3007' || c in '\ue815'..'\ue864' || c == '\ufa18' ||
            c in '\u3400'..'\u4dbf' || c in '\u4e00'..'\u9fff' || c in '\uf900'..'\ufaff'
    }
}
