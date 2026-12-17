package com.phonework.grokbot

import ai.onnxruntime.OnnxTensor
import ai.onnxruntime.OrtEnvironment
import ai.onnxruntime.OrtSession
import android.content.Context
import android.util.LruCache
import java.text.Normalizer
import kotlin.math.sqrt

/** BGE WordPiece vectors. Interact at query time so a long request retains its subject. */
internal class PersonalMemory(context: Context) {
    private val env = OrtEnvironment.getEnvironment()
    private val vocab = context.assets.open("semantic/vocab.txt").bufferedReader().useLines {
        it.withIndex().associate { (i, token) -> token to i.toLong() }
    }
    private val session = OrtSession.SessionOptions().use { options ->
        options.setIntraOpNumThreads(2)
        context.assets.open("semantic/bge.onnx").use { env.createSession(it.readBytes(), options) }
    }
    private val cache = object : LruCache<String, Array<FloatArray>>(16 * 1024 * 1024) {
        override fun sizeOf(key: String, value: Array<FloatArray>) =
            2 * key.length + value.sumOf { 16 + 4 * it.size }
    }
    private val basic = Regex("""[\p{IsHan}]|[a-z0-9]+|[^\s\p{Z}]""")

    private fun tokens(input: String): LongArray {
        val ids = mutableListOf(vocab.getValue("[CLS]"))
        val text = Normalizer.normalize(input.lowercase(), Normalizer.Form.NFD).replace(Regex("\\p{Mn}+"), "")
        for (m in basic.findAll(text)) {
            val word = m.value
            val pieces = mutableListOf<Long>()
            var pos = 0
            while (pos < word.length) {
                var stop = minOf(word.length, pos + 100)
                var id: Long? = null
                while (stop > pos) {
                    id = vocab[(if (pos > 0) "##" else "") + word.substring(pos, stop)]
                    if (id != null) break
                    stop--
                }
                if (id == null) {
                    pieces.clear()
                    pieces.add(vocab.getValue("[UNK]"))
                    break
                }
                pieces.add(id)
                pos = stop
            }
            ids.addAll(pieces.take(255 - ids.size))
            if (ids.size >= 255) break
        }
        ids.add(vocab.getValue("[SEP]"))
        return ids.toLongArray()
    }

    private fun encode(text: String): Array<FloatArray> {
        cache.get(text)?.let { return it }
        val ids = tokens(text)
        fun tensor(data: LongArray) = OnnxTensor.createTensor(env, arrayOf(data))
        val inputs = mapOf("input_ids" to tensor(ids), "attention_mask" to tensor(LongArray(ids.size){1L}),
            "token_type_ids" to tensor(LongArray(ids.size)))
        try {
            session.run(inputs).use { result ->
                val output = result[0] as OnnxTensor
                val dim = output.info.shape.last().toInt()
                val data = output.floatBuffer
                data.position(dim) // skip CLS and the final SEP
                val vectors = Array(ids.size - 2) {
                    val v = FloatArray(dim)
                    data.get(v)
                    var sq = 0f
                    for (x in v) sq += x*x
                    val scale = 1f / sqrt(sq.coerceAtLeast(1e-12f))
                    for (i in v.indices) v[i] *= scale
                    v
                }
                cache.put(text, vectors)
                return vectors
            }
        } finally { inputs.values.forEach { it.close() } }
    }

    fun score(query: String, docs: List<String>): List<Double> {
        if (docs.isEmpty()) return emptyList()
        val q = encode(query)
        // Mean MaxSim on native BGE states, not ColBERT weights or a learned projection.
        return docs.map { doc ->
            val d = encode(doc)
            if (d.isEmpty() || q.isEmpty()) return@map 0.0
            var sum = 0.0
            for (a in q) {
                var best = -1f
                for (b in d) {
                    var dot = 0f
                    for (i in a.indices) dot += a[i] * b[i]
                    if (dot > best) best = dot
                }
                sum += best
            }
            sum / q.size
        }
    }

    fun close() { cache.evictAll(); session.close() }
}
