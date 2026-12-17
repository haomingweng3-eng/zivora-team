package com.mobileuse.core.l1

import com.mobileuse.core.l0.Phrases
import java.time.ZonedDateTime

/**
 * 会话层、L0 问 L1 的接口（说法表认不出的一句话问它）：回的结果见 OwnL1.recognize（decision、plan、conf、threshold……）。
 * 单独一个接口，L0 和会话层不用直接碰 ONNX Runtime（电脑上的测试不带模型也能跑）。
 */
fun interface Recognizer {
    fun recognize(said: String, apps: Map<String, String>, session: Phrases.SessionView?, inSession: Boolean,
                  now: ZonedDateTime): Map<String, Any?>
}
