package com.mobileuse.core.l1

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import java.io.File

/**
 * 自训 L1 的分词（mmBERT 的分词器，照 HF tokenizers 的写法；电脑上 experiments/l1/trim_vocab.py 的 Bpe 是同一个写法，
 * 两边都拿 HF 逐句核对过）：
 * - 空格换成 ▁；句首不是 ▁ 就补一个（补的 ▁ 算在第一个字上）；在每个 ▁ 前面切开，▁ 跟着后面那段；
 * - 每段做 BPE：按字（码位）一个个查词表，查不到的拆成 UTF-8 字节（<0xE4> 这样的字块）；再反复把相邻两个合并，
 *   每次挑合并规则里排得最前的那一对，排名一样挑靠左的；
 * - 前后加 <bos>、<eos>；超过 maxLen 的从后面截掉（截到 maxLen - 2 个再加这两个）。
 * 位置（offsets）是原话里的码位下标 [起, 止)，<bos>、<eos> 是 (0, 0)，和 Python 的 return_offsets_mapping 一样。
 */
class Bpe(private val vocab: Map<String, Int>, merges: List<Pair<String, String>>, private val maxLen: Int) {
    private val bos = vocab.getValue("<bos>")
    private val eos = vocab.getValue("<eos>")
    private val unk = vocab.getValue("<unk>")
    private val bytes = IntArray(256) { vocab["<0x%02X>".format(it)] ?: -1 }

    /** (左 id, 右 id) → (排名, 合出来的 id)；同一对写了两次的，后面的算数（和 HF 一样）。 */
    private val rank = HashMap<Long, Long>(merges.size * 2)

    init {
        merges.forEachIndexed { i, (a, b) ->
            val ia = vocab[a] ?: return@forEachIndexed
            val ib = vocab[b] ?: return@forEachIndexed
            val c = vocab[a + b] ?: return@forEachIndexed
            rank[key(ia, ib)] = (i.toLong() shl 32) or c.toLong()
        }
    }

    class Enc(val ids: LongArray, val offsets: List<IntArray>, val tokens: Int)

    private fun key(a: Int, b: Int): Long = (a.toLong() shl 32) or (b.toLong() and 0xffffffffL)

    private class Sym(var id: Int, val start: Int, var end: Int)

    fun encode(text: String): Enc {
        val cps = text.codePoints().toArray()
        val ids = ArrayList<Long>()
        val offs = ArrayList<IntArray>()
        ids.add(bos.toLong()); offs.add(intArrayOf(0, 0))
        if (cps.isNotEmpty()) {
            // 规整、切段：(字, 原话里第几个字)
            val chars = ArrayList<Pair<Int, Int>>(cps.size + 1)
            for (i in cps.indices) chars.add((if (cps[i] == ' '.code) META else cps[i]) to i)
            if (chars[0].first != META) chars.add(0, META to 0)
            var at = 0
            while (at < chars.size) {
                var end = at + 1
                while (end < chars.size && chars[end].first != META) end++
                word(chars.subList(at, end), ids, offs)
                at = end
            }
        }
        val n = ids.size - 1
        if (n > maxLen - 2) {
            while (ids.size > maxLen - 1) {
                ids.removeAt(ids.size - 1); offs.removeAt(offs.size - 1)
            }
        }
        ids.add(eos.toLong()); offs.add(intArrayOf(0, 0))
        return Enc(ids.toLongArray(), offs, ids.size)
    }

    private fun word(piece: List<Pair<Int, Int>>, ids: MutableList<Long>, offs: MutableList<IntArray>) {
        val syms = ArrayList<Sym>(piece.size * 2)
        for ((k, ch) in piece.withIndex()) {
            val s = String(Character.toChars(ch.first))
            val id = vocab[s]
            if (id != null) {
                syms.add(Sym(id, k, k + 1))
                continue
            }
            val bs = s.toByteArray(Charsets.UTF_8)
            if (bs.all { bytes[it.toInt() and 0xff] >= 0 }) {
                for (b in bs) syms.add(Sym(bytes[b.toInt() and 0xff], k, k + 1))
            } else if (syms.isNotEmpty() && syms.last().id == unk) {   // 认不得又拆不成字节的，连着的并成一个 <unk>
                syms.last().end = k + 1
            } else {
                syms.add(Sym(unk, k, k + 1))
            }
        }
        while (syms.size > 1) {
            var best = Long.MAX_VALUE
            var at = -1
            for (i in 0 until syms.size - 1) {
                val r = rank[key(syms[i].id, syms[i + 1].id)] ?: continue
                if (r ushr 32 < best ushr 32 || at < 0) {
                    best = r
                    at = i
                }
            }
            if (at < 0) break
            val a = syms[at]
            a.id = (best and 0xffffffffL).toInt()
            a.end = syms[at + 1].end
            syms.removeAt(at + 1)
        }
        for (s in syms) {
            ids.add(s.id.toLong())
            offs.add(intArrayOf(piece[s.start].second, piece[s.end - 1].second + 1))
        }
    }

    companion object {
        const val META = 0x2581   // ▁

        /** 读 tokenizer.json（裁过词表的那份，几 MB）。 */
        fun load(file: File, maxLen: Int): Bpe {
            val j = Json.parseToJsonElement(file.readText()).jsonObject
            val model = j["model"]!!.jsonObject
            val vocab = HashMap<String, Int>()
            for ((k, v) in model["vocab"]!!.jsonObject) vocab[k] = v.jsonPrimitive.int
            val merges = model["merges"]!!.jsonArray.map {
                val p = it.jsonArray
                p[0].jsonPrimitive.content to p[1].jsonPrimitive.content
            }
            return Bpe(vocab, merges, maxLen)
        }
    }
}
