package com.mobileuse.v0

import com.k2fsa.sherpa.onnx.FeatureConfig
import com.k2fsa.sherpa.onnx.OfflineModelConfig
import com.k2fsa.sherpa.onnx.OfflineRecognizer
import com.k2fsa.sherpa.onnx.OfflineRecognizerConfig
import com.k2fsa.sherpa.onnx.OfflineSenseVoiceModelConfig
import com.k2fsa.sherpa.onnx.SileroVadModelConfig
import com.k2fsa.sherpa.onnx.Vad
import com.k2fsa.sherpa.onnx.VadModelConfig
import java.io.File

/**
 * 手机上的离线听写（项目计划 11/7～11/9；sherpa-onnx 1.13.8，ONNX Runtime 静态链接在它自己的库里，和自训 L1 用的那份不打架）。
 * 模型是 SenseVoice 的 int8 版：10/27 在电脑上拿你录的 108 句筛了五个，它字错率最低（1.07%，experiments/voice/stt_offline.py）。
 * 模型推在 files/asr/<名字>/（model.int8.onnx、tokens.txt），files/asr/current 写着用哪个；断句用的 silero VAD 在 files/asr/silero_vad.onnx
 * （experiments/v0/push_asr.py 推）。整句说完再认（不是边说边认）：一句几秒的话手机上一百多毫秒认完。
 */
internal class OfflineStt private constructor(val name: String, private val rec: OfflineRecognizer, val loadMs: Long) {
    /** 认一整段（16 kHz、-1～1 的浮点）。回认出来的字（标点照模型给的）。 */
    @Synchronized
    fun decode(samples: FloatArray): String {
        val s = rec.createStream()
        try {
            s.acceptWaveform(samples, Mic.RATE)
            rec.decode(s)
            return rec.getResult(s).text.trim()
        } finally {
            s.release()
        }
    }

    @Synchronized
    fun release() = rec.release()

    companion object {
        fun root(dir: File) = File(dir, "asr")

        /** 推了哪个模型（files/asr/current），没推回 null。 */
        fun current(filesDir: File): File? {
            val name = File(root(filesDir), "current").takeIf { it.exists() }?.readText()?.trim()
            return if (name.isNullOrEmpty()) null else File(root(filesDir), name).takeIf { it.isDirectory }
        }

        fun load(dir: File, threads: Int = 2): OfflineStt {
            val t0 = System.nanoTime()
            val cfg = OfflineRecognizerConfig(
                featConfig = FeatureConfig(sampleRate = Mic.RATE, featureDim = 80),
                modelConfig = OfflineModelConfig(
                    senseVoice = OfflineSenseVoiceModelConfig(model = File(dir, "model.int8.onnx").path, language = "zh",
                        useInverseTextNormalization = true),
                    tokens = File(dir, "tokens.txt").path, numThreads = threads, provider = "cpu",
                ),
            )
            val rec = OfflineRecognizer(null, cfg)
            return OfflineStt("sherpa-onnx/${dir.name}", rec, (System.nanoTime() - t0) / 1_000_000)
        }

        /**
         * 断句的 VAD：说完以后停够 silenceMs 毫秒算说完（念的时候听「停」用短一点的）。silero 一次看 512 个点（32 毫秒）；
         * 不到 0.25 秒的声音（提示音、咳一声）不算说话；一段最长 20 秒。
         */
        fun vad(filesDir: File, silenceMs: Int): Vad? {
            val f = File(root(filesDir), "silero_vad.onnx").takeIf { it.exists() } ?: return null
            return Vad(null, VadModelConfig(
                sileroVadModelConfig = SileroVadModelConfig(model = f.path, threshold = 0.5f, minSilenceDuration = silenceMs / 1000f,
                    minSpeechDuration = 0.25f, windowSize = 512, maxSpeechDuration = 20f),
                sampleRate = Mic.RATE, numThreads = 1, provider = "cpu",
            ))
        }
    }
}
