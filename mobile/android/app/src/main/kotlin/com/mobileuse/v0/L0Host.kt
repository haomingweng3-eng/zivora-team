package com.mobileuse.v0

import com.mobileuse.core.l0.Env
import com.mobileuse.core.l0.L0Data
import com.mobileuse.core.l0.Outcome as L0Outcome
import com.mobileuse.core.l0.Parity
import com.mobileuse.core.l0.Phone
import com.mobileuse.core.l0.Phrases
import com.mobileuse.core.l0.Plan
import com.mobileuse.core.l0.Session
import com.mobileuse.core.l0.toJson
import com.mobileuse.core.l1.L1Parity
import com.mobileuse.core.l1.OwnL1
import com.mobileuse.core.l2.L2Device
import com.mobileuse.core.l2.L2Parity
import com.mobileuse.core.l2.Llm
import com.mobileuse.core.l2.Loop
import com.mobileuse.core.log.Hop
import com.mobileuse.core.log.Input
import com.mobileuse.core.log.ModelCall
import com.mobileuse.core.log.Outcome
import com.mobileuse.core.log.Stt
import com.mobileuse.core.log.TestTag
import com.mobileuse.core.log.TurnGate
import com.mobileuse.core.log.TurnMs
import com.mobileuse.core.log.TurnRecorder
import com.mobileuse.core.log.Where
import com.mobileuse.core.voice.Spoken
import com.phonework.adapter.MobileUseV0CommandBus
import com.phonework.adapter.MobileUseV0PhoneDriver
import com.phonework.grokbot.phone.PhoneWorkPrefs
import com.phonework.l2.DshL2Runner
import com.phonework.l2.L2ApiConfig
import com.phonework.l2.OpenAiCompatL2Planner
import com.phonework.l2.PhoneSkillStore
import com.phonework.l2.SafetyGate
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.put
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.time.ZonedDateTime
import java.util.concurrent.atomic.AtomicBoolean

/**
 * 手机上的 L0 和会话层（项目计划 10/29～10/31：从电脑上的 Python 搬进手机，代码在 core 的 com.mobileuse.core.l0）。
 * - 数据文件（说法表、技能、页面地图、弹窗规则、拼音）从 files/data 读，推了新的（data reload）就换；
 * - 会话只有一个（你一句接一句地说）；每句话记一条操控（docs/architecture/logging.md），碰了微信、短信、支付这类的整条打码；
 * - L0 动手机直接调服务里的命令（LocalPhone，不走网络），和电脑经端口转发调的是同一套命令。
 * 命令（电脑上的实验端「让成品做题、试技能」用，见 experiments/v0/product.py）：
 *   say：{text, avoid?（测试时不碰的包名）, test?（{run, case}，记进日志的测试标记）, new_session?} → 这一句的结果；
 *   parse：{cases, apps} → 说法表逐句认的结果（和电脑上 Python 的比，experiments/v0/check_parity.py）；
 *   l0：{op: status}；
 *   l1：{op: status / reload / enable（on）/ ask（texts, apps, now, session）}（11/1～11/2：自训 L1 搬进手机，问答 179）。
 * L1：模型推在 files/l1/<名字>（experiments/v0/push_l1.py），files/l1/current 写着用哪个；服务起来时在后台读进来，
 * 说法表认不出的句子会话层问它（com.mobileuse.core.l1.OwnL1，ONNX Runtime 在手机上跑）。
 * 语音（11/7～11/9）：Voice 听写出来的一句走 sayVoice，和 say 走同一个会话；结果念给你听（Spoken 拼念哪句：交还、没做成时补上
 * 停在哪、为什么），念完才把这一次记进日志（ms 里记上听写、开口、念了多久、从叫醒到说完）。
 */
internal class L0Host(private val service: V0Service) {
    /** 一次只发一条命令：L2 在后台读控件树，主线程同时在截图、动手（电脑那边 V0 的连接也是一把锁）。 */
    val phone: Phone = LockedPhone(LocalPhone(service))
    private var data: L0Data? = null
    private var session: Session? = null
    private var loadError: String? = null

    @Synchronized
    fun env(): Env {
        val d = data ?: run {
            val root = File(service.filesDir, "data")
            try {
                L0Data.load(root).also {
                    Phrases.data = it.phrases
                    data = it
                    loadError = null
                }
            } catch (e: Exception) {
                loadError = e.toString()
                throw IllegalStateException("数据文件读不了（先用 experiments/v0/push_data.py 推一份）：$e")
            }
        }
        return Env(phone, d)
    }

    /** 推了新数据：下次用时重新读，会话照旧（刚念过的列表作废）。正在做事的会话不换。 */
    @Synchronized
    fun reload() {
        data = null
        llm = null
        session?.lastList = null
        if (session?.busy != true) session = session?.let { newSession(it.avoid) }
    }

    private fun newSession(avoid: Set<String>): Session =
        Session(env(), avoid, l1 = l1(), runModel = ::runModel, onModelStart = ::modelStart, onModelDone = ::modelDone)

    @Synchronized
    private fun session(avoid: Set<String>?, fresh: Boolean): Session {
        val s = session
        if (s != null && s.busy) return s   // 交给模型的事还在后台做：照旧用这个会话（「停」要打断它）
        env()
        val l1 = l1()
        if (s == null || fresh || (avoid != null && avoid != s.avoid) || s.l1 !== l1) {
            return newSession(avoid ?: s?.avoid ?: emptySet()).also {
                if (s != null && !fresh) {
                    it.lastList = s.lastList
                    it.lastMessage = s.lastMessage
                }
                session = it
            }
        }
        return s
    }

    fun status(): JSONObject {
        val d = data
        return JSONObject().put("ok", true).put("loaded", d != null).put("data", d?.version ?: JSONObject.NULL)
            .put("error", loadError ?: JSONObject.NULL).put("skills", d?.skills?.size ?: 0).put("pages", d?.pages?.size ?: 0)
            .put("pinyin", d?.phrases?.pinyin != null).put("l1", l1Status())
    }

    /**
     * 说一句话（电脑发来的字）：过会话层、L0、L1，认不出的交给 L2，记一条操控，回这一句的结果。
     * wait 为 false 时交给 L2 的事在后台做，马上回 status 为 running 和这一次的 turn_id，电脑拿 turn 命令来取结果；
     * direct 为 true 时不过会话层、L0、L1，直接交给 L2（量「关着 L0」的数用）；max_steps 是 L2 最多走几步（默认 15）。
     */
    fun say(req: JSONObject, grant: AppGrant? = null): JSONObject {
        val text = req.optString("text")
        val avoid = req.optJSONArray("avoid")?.let { a -> (0 until a.length()).map { a.getString(it) }.toSet() }
        val ses = session(avoid, req.optBoolean("new_session", false))
        val log = ServiceLog.get(service).log
        val t = req.optJSONObject("test")
        val test = t?.let { TestTag(it.optString("by", "product"), it.optString("run", "manual"), it.optString("case").ifEmpty { null }) }
        val fg = runCatching { phone.req("current") }.getOrNull()
        val rec = log.begin(Input("text", text = text), fg = Where(pkg = (fg?.get("package") as String?)?.ifEmpty { null },
            activity = (fg?.get("activity") as String?)?.ifEmpty { null }), test = test)
        val direct = req.optBoolean("direct", false)
        synchronized(this) {
            pending = Pending(rec, direct, req.optInt("max_steps", 15), grant=grant)
        }
        val turn = try {
            ses.say(text, req.optBoolean("wait", true), direct)
        } catch (e: Exception) {
            rec.hop(Hop("session", "error", err = e.toString().take(300)))
            rec.finish(Outcome("failed", reason = "device_error", reply = "出错了：$e"))
            return JSONObject().put("ok", false).put("error", e.toString()).put("turn_id", rec.id)
        }
        if (turn.status == "running") return JSONObject().put("ok", true).put("status", "running").put("turn_id", rec.id)
        if (turn.by == "model") return synchronized(finished) { finished[rec.id] } ?: JSONObject().put("ok", false).put("turn_id", rec.id)
        record(rec, turn)
        val out = toOrg(toJson(turn.toMap())) as JSONObject
        return out.put("ok", true).put("turn_id", rec.id)
    }

    // ---------------------------------------------------------------- 语音（11/7～11/9）

    /** 念给你听（Voice 实现）：final 为 false 是交给 L2 时先回的那句。onDone 在念完以后回；没念（你又开口了）回 null。 */
    internal interface VoiceOut {
        fun say(text: String, final: Boolean, onDone: (Speaker.Spoke?) -> Unit)
    }

    /** 说的这一句：往哪念、听写用了多久、从叫醒到说完多久、头一次开口的时刻（elapsedRealtime）。 */
    private class VoiceTurn(val out: VoiceOut, val sttMs: Long?, val listenMs: Long?) {
        @Volatile
        var firstVoiceAt: Long? = null
    }

    /** 正在做事（交给 L2 的事还在后台做）。 */
    fun busy(): Boolean = session?.busy == true

    /** 这句是不是让停（念的时候、做事的时候听到的短句，Voice 拿它判断要不要打断）。 */
    fun isStop(text: String): Boolean = runCatching { session(null, false).sessionKind(text) == "stop" }.getOrDefault(false)

    /** 云上听写用的模型客户端（和 L2 同一份清单、同一个 key）。 */
    fun voiceLlm(): Llm? = runCatching { llm() }.getOrNull()

    /**
     * 你说的一句（Voice 听写出来的）：和 say 一样过会话层、L0、L1，认不出的交给 L2（在后台做，先回一句「好的，我看看」）。
     * startMs 是你说完的那一刻（日志的 t）；listenMs 是从叫醒到说完。
     */
    fun sayVoice(text: String, stt: Stt, startMs: Long, listenMs: Long?, out: VoiceOut) {
        val log = ServiceLog.get(service).log
        val fg = runCatching { phone.req("current") }.getOrNull()
        val rec = log.begin(Input("voice", stt = stt, text = text), fg = Where(pkg = (fg?.get("package") as String?)?.ifEmpty { null },
            activity = (fg?.get("activity") as String?)?.ifEmpty { null }), startMs = startMs)
        val v = VoiceTurn(out, stt.ms, listenMs)
        val turn = try {
            val ses = session(emptySet(), false)   // 你自己说的：不带电脑上测试时「不碰哪些 App」的名单
            synchronized(this) {
                pending = Pending(rec, false, 15, v)
            }
            ses.say(text, false)
        } catch (e: Exception) {
            rec.hop(Hop("session", "error", err = e.toString().take(300)))
            val reply = "出错了：${e.message ?: e}"
            speakThen(rec, v, reply) { ms -> rec.finish(Outcome("failed", reason = "device_error", reply = reply), ms) }
            return
        }
        if (turn.status == "running") {   // 交给 L2 了：先回一句，做完了 modelDone 再念结果
            out.say(Voice.ACK, false) { s -> if (s != null && v.firstVoiceAt == null) v.firstVoiceAt = s.startedAt }
            return
        }
        val reply = Spoken.reply(turn.status, turn.message, turn.outcome?.reason, if (needsWhere(turn.status)) Spoken.where(env()) else null)
        speakThen(rec, v, reply) { ms -> record(rec, turn, reply, ms) }
    }

    /** 念 reply，念完（或被打断、没念）以后算好这一次的耗时交给 finish。 */
    private fun speakThen(rec: TurnRecorder, v: VoiceTurn, reply: String, finish: (TurnMs) -> Unit) {
        v.out.say(reply, true) { s ->
            val total = s?.let { epochOf(it.startedAt) - rec.startMs } ?: rec.elapsed()
            val first = (v.firstVoiceAt ?: s?.startedAt)?.let { epochOf(it) - rec.startMs }
            runCatching { finish(TurnMs(total = total, stt = v.sttMs, speak = s?.ms, firstVoice = first, listen = v.listenMs)) }
        }
    }

    /** 交还、停下、没做成时才念「停在哪」（要读一次当前界面）。 */
    private fun needsWhere(status: String) = status !in setOf("done", "repeat", "busy", "answered", "unknown", "handover")

    private fun epochOf(elapsed: Long): Long = System.currentTimeMillis() - (android.os.SystemClock.elapsedRealtime() - elapsed)

    /** 走过的几层（会话层、L1、L0）记进这一次；L0 做了的几下记成步。交给模型的，在 L2 动手之前记（步的先后才对）。 */
    private fun recordRoute(rec: com.mobileuse.core.log.TurnRecorder, plan: Plan?, o: L0Outcome?, l1: Map<String, Any?>?, sessionTook: String?) {
        if (sessionTook != null && l1 == null) rec.hop(Hop("session", "take", kind = sessionTook)) else rec.hop(Hop("session", "pass"))
        if (l1 != null) {   // 说法表认不出，问了 L1（问答 179：认的结果都记下来，认错的以后拿去再训）
            rec.hop(Hop("l0", "pass"))
            recordL1(rec, l1)
        }
        if (plan != null && (l1 == null || plan.skill != "session")) {
            val result = when {
                o == null -> "pass"
                o.status == "handover" -> "handover"
                else -> "take"
            }
            if (l1 == null || result == "handover") {   // L1 认的交给 L0 做：做到一半交给模型的，L0 再记一项
                rec.hop(Hop("l0", result, skill = if (plan.skill == "skill") plan.slots["id"]?.toString() else plan.skill,
                    slots = toJson(plan.slots.filterKeys { it != "id" }).jsonObject, kind = plan.by))
            }
        } else if (sessionTook == null && l1 == null) {
            rec.hop(Hop("l0", "pass"))
        }
        o?.commands?.forEach { rec.step("l0", buildJsonObject { put("action", "l0") }, ok = !it.startsWith("没"), note = it) }
    }

    private fun record(rec: com.mobileuse.core.log.TurnRecorder, turn: Session.Turn, reply: String = turn.message, ms: TurnMs? = null) {
        val plan = turn.plan
        recordRoute(rec, plan, turn.outcome, turn.l1, if (turn.by == "session") turn.status else null)
        rec.by = if (turn.by == "l0" && turn.outcome?.status == "handover") "l0" else turn.by
        rec.skill = plan?.let { if (it.skill == "skill") it.slots["id"]?.toString() else it.skill }
        val o: L0Outcome? = turn.outcome
        if (o?.status == "handback" && o.checked.contains("闸门")) rec.gate(TurnGate(o.reason ?: "", text = o.message))
        val status = when (turn.status) {
            "done", "handback", "stopped", "unknown" -> turn.status
            "repeat", "busy" -> "answered"
            "handover" -> "failed"
            else -> "unknown"
        }
        val reason = when (turn.status) {
            "handback" -> o?.reason
            "handover" -> "no_model"
            else -> null
        }
        val outcome = Outcome(status, reason = reason, reply = reply, checked = o?.checked?.ifEmpty { null })
        if (ms != null) rec.finish(outcome, ms) else rec.finish(outcome)
    }

    private fun recordL1(rec: com.mobileuse.core.log.TurnRecorder, l1: Map<String, Any?>) {
        val d = l1["decision"] as String?
        val skill = l1["skill"] as String?
        @Suppress("UNCHECKED_CAST")
        val slots = l1["slots"] as Map<String, Any?>?
        val ms = (l1["ms"] as Number?)?.toLong()
        val result = when (d) {
            "take", "unsure", "error" -> d
            else -> "pass"   // none（说不是一步能做完的）、unfit（认出来了，参数在手机上对不上）
        }
        rec.hop(Hop("l1", result, kind = if (d == "none" || d == "unfit") d else null,
            skill = if (skill == "skill") slots?.get("id")?.toString() else skill,
            slots = slots?.let { toJson(it.filterKeys { k -> k != "id" }).jsonObject }, model = l1["model"] as String?,
            conf = (l1["conf"] as Number?)?.toDouble(), tier = l1["tier"] as String?, threshold = (l1["threshold"] as Number?)?.toDouble(),
            ms = ms, cost = 0.0, err = (l1["reason"] ?: l1["error"]) as String?))
        rec.model(ModelCall("l1", (l1["model"] as String?) ?: "own", ms = ms, ok = d != "error", err = l1["error"] as String?,
            out = l1["output"]?.let { toJson(mapOf("intent" to l1["intent"], "out" to it)).toString() }))
    }

    // ---------------------------------------------------------------- L2（11/3～11/6 搬进手机）

    /** 正在说的这一句：记日志用的、要不要绕过 L0、L2 最多几步、说的（语音来的才有）。交给模型时（modelStart）挪到 model。 */
    private class Pending(val rec: TurnRecorder, val direct: Boolean, val maxSteps: Int, val voice: VoiceTurn? = null, val grant: AppGrant? = null)

    private var pending: Pending? = null
    @Volatile
    private var model: Pending? = null

    /** 交给 L2 的那几句做完的结果（电脑拿 turn 命令来取），留最近 30 次。 */
    private val finished = object : LinkedHashMap<String, JSONObject>() {
        override fun removeEldestEntry(eldest: MutableMap.MutableEntry<String, JSONObject>?) = size > 30
    }

    private val images by lazy { AndroidImages() }
    @Volatile
    private var llm: Llm? = null

    /** 模型清单（files/data/models.json，push_data.py 推的）和 key（设置页里填的，或者 push_keys.py 推的）。 */
    @Synchronized
    private fun llm(): Llm? {
        llm?.let { return it }
        val f = File(service.filesDir, "data/models.json")
        if (!f.exists()) return null
        val sl = ServiceLog.get(service)
        return Llm(f.readText(), keys = { env -> KEY_NAMES[env]?.let { sl.getKey(it) } }).also { llm = it }
    }

    private fun modelStart(plan: Plan?, out: L0Outcome?, l1: Map<String, Any?>?) {
        val p = synchronized(this) { pending } ?: return
        model = p
        recordRoute(p.rec, plan, out, l1, null)
        p.rec.hop(Hop("l2", "take"))
        p.rec.by = "l2"
        p.rec.skill = plan?.let { if (it.skill == "skill") it.slots["id"]?.toString() else it.skill }
    }

    /** dsh-Go self-evolving mobile skill store (L2 -> L0/L1 feedback loop). */
    val dshSkillStore = PhoneSkillStore()

    @Volatile
    private var activeDshRunner: DshL2Runner? = null

    fun injectL2Steer(instruction: String) {
        activeDshRunner?.injectSteer(instruction)
    }

    fun stopActive() {
        runCatching {
            val s = session ?: return
            if (s.busy) s.say("停", wait = false)
        }
        service.controlOverlay?.hideCapsule()
    }

    /**
     * 交给 L2：默认走 dsh-Go 架构的 [DshL2Runner]（17 固定工具 + PhonePlan 批量执行 + SafetyGate 确认卡 + 技能自沉淀），
     * 也可在设置页切回原版 mobile-use `Loop` 对照测试。
     */
    private fun runModel(text: String, stop: AtomicBoolean, prior: List<Pair<Map<String, Any?>, String>>): Map<String, Any?> {
        val engineMode = PhoneWorkPrefs.loadL2Engine(service)
        if (model?.grant != null || engineMode != "legacy") {
            return runDshL2(text, stop, prior)
        }
        val p = model
        val m = llm() ?: return linkedMapOf("end" to "account_error", "message" to "手机上还没有模型清单（先推数据文件），这句我还做不了。",
            "steps" to emptyList<Any>())
        if (!ServiceLog.get(service).hasKey(KEY_NAMES.getValue("DASHSCOPE"))) {
            return linkedMapOf("end" to "account_error", "message" to "还没设模型的 key（设置页里填），这句我还做不了。", "steps" to emptyList<Any>())
        }
        val ses = session
        val loop = Loop(L2Device(phone, images), m, avoid = ses?.avoid ?: emptySet(), skillsEnv = if (p?.direct == true) null else env(),
            log = p?.rec, maxSteps = p?.maxSteps ?: 15)
        return loop.run(text, stop, prior)
    }

    private fun runDshL2(text: String, stop: AtomicBoolean, prior: List<Pair<Map<String, Any?>, String>>): Map<String, Any?> {
        val overlay = service.controlOverlay
        overlay?.showCapsule("Zivora · 正在操作手机", "正在规划：$text")
        return try {
            val active=model
            val grant=active?.grant
            val planner = OpenAiCompatL2Planner(oneApp = grant != null, configProvider = provider@{
                if (grant!=null) return@provider grant.provider()
                val cfg = PhoneWorkPrefs.loadL2Config(service)
                if (cfg.apiKey.isNotBlank()) {
                    cfg
                } else {
                    // Fallback to mobile-use ServiceLog DashScope key if user set it in SettingsActivity
                    val dsKey = ServiceLog.get(service).getKey(KEY_NAMES.getValue("DASHSCOPE")).orEmpty()
                    if (dsKey.isNotBlank()) {
                        L2ApiConfig(
                            baseUrl = "https://dashscope.aliyuncs.com/compatible-mode/v1",
                            model = "qwen-plus",
                            apiKey = dsKey,
                        )
                    } else {
                        cfg
                    }
                }
            })
            val v0Bus = object : MobileUseV0CommandBus {
                override fun req(cmd: String, args: Map<String, Any?>): Map<String, Any?> = phone.req(cmd, args)
                override fun apps(): List<Triple<String, String, String>> = phone.apps()
                override fun screenWidth(): Int = phone.width
                override fun screenHeight(): Int = phone.height
            }
            val gate = SafetyGate(
                policy = if(grant!=null) com.phonework.l2.ConfirmPolicy.ASK_EVERY_TIME else PhoneWorkPrefs.loadConfirmPolicy(service),
                prompter = overlay,
            )
            val runner = DshL2Runner(
                driver = MobileUseV0PhoneDriver(grant?.limit(v0Bus) ?: v0Bus),
                planner = planner,
                safetyGate = gate,
                skillStore = if(grant!=null) PhoneSkillStore() else dshSkillStore,
                recordAction = { op,pkg -> active?.rec?.step("l2", buildJsonObject { put("op",op) }, true, where=Where(pkg=pkg)) },
            )
            activeDshRunner = runner
            val result = runner.run(text, stop, if(grant!=null) emptyList() else prior) { stepNote ->
                overlay?.showCapsule("Zivora · 正在操作手机", stepNote)
            }
            val end = (result["end"] as? String) ?: "done"
            val msg = (result["message"] as? String).orEmpty()
            overlay?.showCapsule(
                if (end == "done") "Zivora · 已完成" else "Zivora · 已暂停",
                msg.ifEmpty { "任务已结束" },
            )
            result
        } catch (e: AppGrant.LeftApp) {
            linkedMapOf("end" to "handback","reason" to "outside_selected_app","message" to e.reason)
        } finally {
            activeDshRunner = null
            overlay?.dismissResultSoon()
        }
    }

    /** L2 做完了（后台做的也一样）：记完这一次，结果存起来给电脑取。 */
    private fun modelDone(turn: Session.Turn) {
        val p = model ?: return
        model = null
        val rec = p.rec
        val r = turn.result
        val end = (r["end"] as String?) ?: turn.status
        val status = when (end) {
            "done", "handback", "stopped" -> end
            else -> "failed"
        }
        val reason = when (end) {
            "handback" -> r["reason"] as String?
            "done", "stopped" -> null
            else -> end   // max_steps、stuck、unverified、invalid、device_error、api_error、account_error、crash
        }
        val v = p.voice
        if (v != null) {   // 说的：念结果，念完再记
            if (end == "stopped") {   // 你说「停」停下的：「停」那一句已经念了「停下了」，这里不再念
                runCatching {
                    rec.finish(Outcome(status, reply = turn.message), TurnMs(total = rec.elapsed(), stt = v.sttMs, listen = v.listenMs,
                        firstVoice = v.firstVoiceAt?.let { epochOf(it) - rec.startMs }))
                }
            } else {
                val reply = Spoken.reply(end, turn.message, r["reason"] as String?, if (needsWhere(end)) Spoken.where(env()) else null)
                speakThen(rec, v, reply) { ms -> rec.finish(Outcome(status, reason = reason, reply = reply), ms) }
            }
            synchronized(finished) {
                finished[rec.id] = (toOrg(toJson(turn.toMap())) as JSONObject).put("ok", true).put("turn_id", rec.id).put("status", "done")
            }
            return
        }
        val logged = runCatching { rec.finish(Outcome(status, reason = reason, reply = turn.message)) }.getOrNull()
        val out = (toOrg(toJson(turn.toMap())) as JSONObject).put("ok", true).put("turn_id", rec.id).put("status", "done")
        if (logged != null) out.put("redacted", logged.privacy.redacted)
        synchronized(finished) { finished[rec.id] = out }
    }

    /** turn 命令：{id} → 交给 L2 的那一次做完了没有；做完了回和 say 一样的结果。 */
    fun turn(req: JSONObject): JSONObject {
        val id = req.optString("id")
        synchronized(finished) { finished[id] }?.let { return it }
        if (model?.rec?.id == id && session?.busy == true) {
            return JSONObject().put("ok", true).put("status", "running").put("turn_id", id)
        }
        return JSONObject().put("ok", false).put("error", "不认得这一次：$id")
    }

    /** keys 命令（电脑上 experiments/v0/push_keys.py 用，只走 USB）：op 为 status（哪几个设了）、set（keys: {名字: 值}）。 */
    fun keys(req: JSONObject): JSONObject {
        val sl = ServiceLog.get(service)
        if (req.optString("op", "status") == "set") {
            val k = req.optJSONObject("keys") ?: JSONObject()
            for (name in k.keys()) if (name in KEY_NAMES.values) sl.setKey(name, k.getString(name))
        }
        return JSONObject().put("ok", true).also { o -> for (n in KEY_NAMES.values) o.put(n, sl.hasKey(n)) }
    }

    /**
     * l2 命令：op 为 status（模型清单、key、主力）；parity（逐句对照，experiments/l2/check_parity.py 发过来：
     * kind 是 parse / gate / prompt，cases 照 export_parity.py 导出的写法，gate、prompt 的控件树原文放在 xmls {路径: 原文}）。
     */
    fun l2(req: JSONObject): JSONObject {
        when (req.optString("op", "status")) {
            "parity" -> {
                val kind = req.getString("kind")
                // 用例整段当字符串传（cases_json）：安卓的 org.json 读进来再写出去会把 442.0 写成 442，比的就不是原样了
                val cases = Json.parseToJsonElement(req.optString("cases_json").ifEmpty { req.getJSONArray("cases").toString() }).jsonArray
                val xmls = req.optJSONObject("xmls") ?: JSONObject()
                val w = req.optInt("w", 1272)
                val h = req.optInt("h", 2772)
                val dev = if (kind == "gate") L2Parity.device(w, h, Json.parseToJsonElement(req.getJSONArray("apps").toString())) else null
                val data = if (kind == "prompt") env().data else null
                val out = JSONArray()
                val t0 = System.nanoTime()
                for (c in cases) {
                    val o = c.jsonObject
                    val got = when (kind) {
                        "parse" -> L2Parity.parse((o["text"] as kotlinx.serialization.json.JsonPrimitive).content)
                        "gate" -> L2Parity.gate(o, xmls.getString((o["xml"] as kotlinx.serialization.json.JsonPrimitive).content), dev!!)
                        else -> L2Parity.prompt(o, data, w, h) { xmls.getString(it) }
                    }
                    out.put(toOrg(got))
                }
                return JSONObject().put("ok", true).put("results", out).put("ms", (System.nanoTime() - t0) / 1e6)
            }
        }
        val sl = ServiceLog.get(service)
        val m = runCatching { llm() }.getOrNull()
        return JSONObject().put("ok", true).put("models", m != null).put("main", Loop.MAIN).put("verifier", Loop.VERIFIER).put("backup", Loop.BACKUP)
            .put("keys", JSONObject().also { o -> for (n in KEY_NAMES.values) o.put(n, sl.hasKey(n)) })
            .put("busy", session?.busy == true)
    }

    // ---------------------------------------------------------------- L1（11/1～11/2 搬进手机，问答 179）

    private val l1Root get() = File(service.filesDir, "l1")
    @Volatile
    private var l1Model: OwnL1? = null
    @Volatile
    private var l1Error: String? = null
    @Volatile
    private var l1Loading: Thread? = null
    @Volatile
    private var l1On = true
    @Volatile
    private var l1LoadedAt = 0L

    /** 后台把 L1 读进来（服务起来时一次；推了新模型 l1 reload 再一次）。files/l1/current 写着用哪个模型。 */
    @Synchronized
    fun loadL1Async(): Thread {
        l1Loading?.let { if (it.isAlive) return it }
        return Thread({
            val old = l1Model
            try {
                val name = File(l1Root, "current").takeIf { it.exists() }?.readText()?.trim()
                if (name.isNullOrEmpty()) {
                    l1Error = "没推 L1 模型（experiments/v0/push_l1.py）"
                    l1Model = null
                } else {
                    l1Model = OwnL1(File(l1Root, name))
                    l1Error = null
                    l1LoadedAt = System.currentTimeMillis()
                }
            } catch (e: Throwable) {
                l1Error = e.toString().take(300)
                l1Model = null
            }
            if (old != null && old !== l1Model) runCatching { old.close() }
        }, "l1-load").also {
            l1Loading = it
            it.isDaemon = true
            it.start()
        }
    }

    /** 现在用的 L1：还在读就等它读完（最多 30 秒）；关了、没推、读不了回 null。 */
    private fun l1(): OwnL1? {
        if (!l1On) return null
        (l1Loading ?: loadL1Async()).join(30_000)
        return l1Model
    }

    fun l1Command(req: JSONObject): JSONObject {
        when (req.optString("op", "status")) {
            "reload" -> {
                synchronized(this) { l1Loading = null }
                loadL1Async().join(60_000)
            }
            "enable" -> l1On = req.optBoolean("on", true)
            "ask" -> {
                env()
                val m = l1() ?: return JSONObject().put("ok", false).put("error", l1Error ?: "L1 关着")
                val apps = req.optJSONObject("apps")?.let { a -> a.keys().asSequence().associateWith { a.getString(it) } } ?: emptyMap()
                val now = req.optString("now").ifEmpty { null }?.let { ZonedDateTime.parse(it) }
                    ?: ZonedDateTime.now(com.mobileuse.core.l0.BEIJING)
                val kind = req.optString("session", "listed")
                val texts = req.getJSONArray("texts")
                val out = JSONArray()
                val t0 = System.nanoTime()
                for (i in 0 until texts.length()) out.put(toOrg(L1Parity.run(m, texts.getString(i), apps, now, kind)))
                return JSONObject().put("ok", true).put("results", out).put("ms", (System.nanoTime() - t0) / 1e6)
            }
        }
        return l1Status()
    }

    private fun l1Status(): JSONObject {
        val m = l1Model
        val mem = android.os.Debug.MemoryInfo().also { android.os.Debug.getMemoryInfo(it) }
        return JSONObject().put("ok", true).put("on", l1On).put("loaded", m != null).put("loading", l1Loading?.isAlive == true)
            .put("model", m?.name ?: JSONObject.NULL).put("load_ms", m?.loadMs ?: JSONObject.NULL)
            .put("t95", m?.t95 ?: JSONObject.NULL).put("t98", m?.t98 ?: JSONObject.NULL).put("error", l1Error ?: JSONObject.NULL)
            .put("pss_kb", mem.totalPss).put("native_heap_kb", android.os.Debug.getNativeHeapAllocatedSize() / 1024)
            .put("loaded_at", l1LoadedAt)
    }

    /** 说法表逐句认（和电脑上 Python 认的比）：cases 和 export_parity.py 导出的一样（可以不带 want）。 */
    fun parse(req: JSONObject): JSONObject {
        env()
        val apps = req.getJSONObject("apps")
        val sets = Json.parseToJsonElement(apps.toString()).jsonObject.mapValues { (_, v) ->
            v.jsonObject.mapValues { (it.value as kotlinx.serialization.json.JsonPrimitive).content }
        }
        val cases = req.getJSONArray("cases")
        val out = JSONArray()
        val t0 = System.nanoTime()
        for (i in 0 until cases.length()) {
            val c = Json.parseToJsonElement(cases.getJSONObject(i).toString()).jsonObject
            val got = Parity.run(c, sets.getValue((c["apps"] as kotlinx.serialization.json.JsonPrimitive).content))
            out.put(JSONObject(got.toString()))
        }
        return JSONObject().put("ok", true).put("results", out).put("ms", (System.nanoTime() - t0) / 1e6)
    }

    companion object {
        /** 模型的环境名（models.json 里 provider 的 env）→ 设置里存 key 的名字。 */
        val KEY_NAMES = mapOf("DASHSCOPE" to "dashscope_key", "DEEPSEEK" to "deepseek_key")

        /** Kotlin 那边的 JSON（kotlinx）→ org.json。 */
        fun toOrg(e: kotlinx.serialization.json.JsonElement): Any = when (e) {
            is JsonObject -> JSONObject().also { o -> for ((k, v) in e) o.put(k, toOrg(v)) }
            is kotlinx.serialization.json.JsonArray -> JSONArray().also { a -> e.forEach { a.put(toOrg(it)) } }
            is kotlinx.serialization.json.JsonNull -> JSONObject.NULL
            is kotlinx.serialization.json.JsonPrimitive -> when {
                e.isString -> e.content
                e.content == "true" -> true
                e.content == "false" -> false
                e.content.any { it == '.' || it == 'e' || it == 'E' } -> e.content.toDouble()
                else -> e.content.toLong().let { if (it in Int.MIN_VALUE..Int.MAX_VALUE) it.toInt() else it }
            }
        }

        /** org.json → Python 那样的值（core 里的 L0 用）。 */
        fun fromOrg(v: Any?): Any? = when (v) {
            null, JSONObject.NULL -> null
            is JSONObject -> LinkedHashMap<String, Any?>().also { m -> for (k in v.keys()) m[k] = fromOrg(v.opt(k)) }
            is JSONArray -> (0 until v.length()).map { fromOrg(v.opt(it)) }
            else -> v
        }

        /** Python 那样的值 → org.json（发命令给服务用）。 */
        fun orgOf(v: Any?): Any = when (v) {
            null -> JSONObject.NULL
            is Map<*, *> -> JSONObject().also { o -> for ((k, x) in v) o.put(k.toString(), orgOf(x)) }
            is Iterable<*> -> JSONArray().also { a -> v.forEach { a.put(orgOf(it)) } }
            is Array<*> -> JSONArray().also { a -> v.forEach { a.put(orgOf(it)) } }
            is Pair<*, *> -> JSONArray().put(orgOf(v.first)).put(orgOf(v.second))
            else -> v
        }
    }
}

/** 一次只让一条命令进去（L2 后台读控件树的线程、技能、循环的主线程都走它）。 */
internal class LockedPhone(private val p: Phone) : Phone {
    override val width: Int get() = p.width
    override val height: Int get() = p.height
    private val lock = Any()

    override fun req(cmd: String, args: Map<String, Any?>): Map<String, Any?> = synchronized(lock) { p.req(cmd, args) }

    override fun apps(): List<Triple<String, String, String>> = p.apps()
}

/** L0 在手机上直接调服务里的命令（不走网络、不要口令以外的东西）：写法和电脑经端口转发发的一样。 */
internal class LocalPhone(private val s: V0Service) : Phone {
    override val width: Int get() = s.screenSize().first
    override val height: Int get() = s.screenSize().second
    private var apps: List<Triple<String, String, String>> = emptyList()
    private var appsAt = 0L

    override fun req(cmd: String, args: Map<String, Any?>): Map<String, Any?> {
        val j = L0Host.orgOf(args) as JSONObject
        j.put("cmd", cmd)
        @Suppress("UNCHECKED_CAST")
        return L0Host.fromOrg(s.local(j)) as Map<String, Any?>
    }

    /** 桌面上能打开的 App（30 秒内用上一次读的）：名字去掉两头的空白，没名字的不要（和电脑上读 V0 的 App 清单一样）。 */
    @Synchronized
    override fun apps(): List<Triple<String, String, String>> {
        val now = android.os.SystemClock.elapsedRealtime()
        if (apps.isEmpty() || now - appsAt > 30_000) {
            apps = Apps.launcher(s).map { Triple(it[0].trim(), it[1], "${it[1]}/${it[2]}") }.filter { it.first.isNotEmpty() }
            appsAt = now
        }
        return apps
    }
}
