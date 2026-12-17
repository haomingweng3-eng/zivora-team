package com.mobileuse.core.log

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject

/*
 * 日志里的记录（问答 174）。字段的意思见 docs/architecture/logging.md，机器校验用 agent/log_schema.json，电脑上读的是 agent/runlog.py：
 * 三处改一处要一起改。参数的先后就是写出来的 JSON 里的先后，照说明里的表排。
 * 可以没有的字段默认 null，写的时候不写出来（explicitNulls = false）；耗时是整数毫秒，钱是元。
 */

/** 写日志、读回来用的 JSON：默认值照写（v、type），null 不写，读的时候不认得的字段跳过（以后加字段，旧的读得了新的）。 */
val LogJson = Json {
    encodeDefaults = true
    explicitNulls = false
    ignoreUnknownKeys = true
}

@Serializable
data class Ver(val app: String, val data: String)

/** 测试跑出来的记录才有（报告默认不算）：哪个测试脚本、哪一次跑、哪一道题。 */
@Serializable
data class TestTag(val by: String, val run: String, val case: String? = null)

@Serializable
data class Where(val pkg: String? = null, val activity: String? = null, val page: String? = null)

@Serializable
data class Stt(val engine: String, val text: String, val ms: Long? = null)

/** 你说的话：via 是 voice（说的）或 text（电脑发来的）。打码时 text、stt.text 写成空串，chars 记原来几个字。 */
@Serializable
data class Input(
    val via: String,
    val audio: String? = null,
    val stt: Stt? = null,
    val text: String,
    val chars: Int? = null,
)

/** 走过的一层：layer 是 session / l0 / l1 / l2；result 是 take / pass / unsure / handover / error。 */
@Serializable
data class Hop(
    val layer: String,
    val result: String,
    val kind: String? = null,
    val skill: String? = null,
    val slots: JsonObject? = null,
    val model: String? = null,
    val conf: Double? = null,
    val tier: String? = null,
    val threshold: Double? = null,
    val ms: Long? = null,
    val cost: Double? = null,
    val err: String? = null,
)

/** 点到、填到的控件。 */
@Serializable
data class Target(
    val text: String = "",
    val desc: String = "",
    val id: String = "",
    val cls: String = "",
    val bounds: List<Int>? = null,
)

@Serializable
data class StepMs(val observe: Long? = null, val think: Long? = null, val act: Long? = null, val settle: Long? = null)

@Serializable
data class StepGate(val rule: String, val blocked: Boolean)

/** 一步：i 从 1 起，at 是离这次操控开始多少毫秒，by 是 l0 / l2 / session，act 是动作（L2 的照 agent/schema.json 原样）。 */
@Serializable
data class Step(
    val i: Int,
    val at: Long,
    val by: String,
    val where: Where? = null,
    val act: JsonObject,
    val target: Target? = null,
    val ok: Boolean,
    val err: String? = null,
    val ms: StepMs? = null,
    val shot: String? = null,
    val model: Int? = null,
    val gate: StepGate? = null,
    val note: String = "",
)

@Serializable
data class Tok(
    @SerialName("in") val input: Long? = null,
    val cached: Long? = null,
    val out: Long? = null,
    val reasoning: Long? = null,
)

/** 一次调模型：role 是 l1 / l2 / verify / pay_check / verify_order / backup / stt；out 是输出原文（想的过程不存）。 */
@Serializable
data class ModelCall(
    val role: String,
    val model: String,
    val ms: Long? = null,
    val ttft: Long? = null,
    val tok: Tok? = null,
    val cost: Double? = null,
    val ok: Boolean,
    val err: String? = null,
    val out: String? = null,
)

/** 闸门拦下的那一下：哪条规则、第几步、「我本来要点……」。 */
@Serializable
data class TurnGate(val rule: String, val step: Int? = null, val text: String = "")

/**
 * 怎么结束的：status 是 done / handback / failed / stopped / interrupted / answered / unknown；
 * reason 是交还、没做成的原因（payment、login、stuck、killed……）；reply 是最后跟你说的话。
 */
@Serializable
data class Outcome(
    val status: String,
    val reason: String? = null,
    val reply: String = "",
    val checked: String? = null,
)

@Serializable
data class TurnMs(
    val total: Long? = null,
    val stt: Long? = null,
    val route: Long? = null,
    val act: Long? = null,
    val model: Long? = null,
    val speak: Long? = null,
    @SerialName("first_voice") val firstVoice: Long? = null,
    /** 从叫醒到说完（11/7～11/9 语音）：叫醒到听到结果 = listen + first_voice。电脑发来的字没有。 */
    val listen: Long? = null,
)

@Serializable
data class PrivacyMark(val redacted: Boolean = false, val apps: List<String> = emptyList())

/** 一次操控：你说一句话，到我回你最后那句话。 */
@Serializable
data class Turn(
    val v: Int = FORMAT_VERSION,
    val type: String = "turn",
    val id: String,
    val t: String,
    val test: TestTag? = null,
    val ver: Ver,
    val input: Input,
    val fg: Where? = null,
    val route: List<Hop> = emptyList(),
    val by: String = "none",
    val skill: String? = null,
    val steps: List<Step> = emptyList(),
    val models: List<ModelCall> = emptyList(),
    val gate: TurnGate? = null,
    val outcome: Outcome,
    val ms: TurnMs = TurnMs(),
    val about: String? = null,
    val privacy: PrivacyMark = PrivacyMark(),
)

@Serializable
data class Device(val model: String, val rom: String, val sdk: Int)

/** service_start 时：上次是不是好好停的（记了 service_stop）、最后一次心跳、最后记的那件事、是不是刚装了新版本。 */
@Serializable
data class Prev(
    val clean: Boolean,
    @SerialName("last_alive") val lastAlive: String? = null,
    @SerialName("last_event") val lastEvent: String? = null,
    val updated: Boolean? = null,
)

/** 一件事：kind 是 service_start / service_stop / crash / data_update / settings / log_cleared / trimmed，各自另有几个字段。 */
@Serializable
data class Event(
    val v: Int = FORMAT_VERSION,
    val type: String = "event",
    val id: String,
    val t: String,
    val test: TestTag? = null,
    val ver: Ver,
    val kind: String,
    val device: Device? = null,
    val prev: Prev? = null,
    val why: String? = null,
    val thread: String? = null,
    val error: String? = null,
    val stack: List<String>? = null,
    val from: String? = null,
    val to: String? = null,
    val files: List<String>? = null,
    val key: String? = null,
    val scope: String? = null,
    val turns: Int? = null,
    val freed: Long? = null,
    val removed: List<String>? = null,
)

const val FORMAT_VERSION = 1
