package com.mobileuse.core.l0

import java.time.ZonedDateTime
import java.util.concurrent.atomic.AtomicBoolean

/**
 * 会话（agent/session.py 搬过来的）：用户一句接一句地说，作品要记得上一句。
 * - 「点第三个」接着刚念过的列表（「念这一页」把念过的存进 lastList，翻页、做了别的事以后作废）；
 * - 「再说一遍」「刚才说的什么」：把上一句的结果再说一遍；
 * - 「停」「别做了」：正在做的事马上停下；没在做事时，有东西在放就当「暂停」，没有就回一句；
 * - 一件事正在做的时候又说了别的：先回一句「还在做上一件事」（打断要说「停」）。
 * 一句话先过这里自己的几句，再过 L0；L0 做完、交还的就结束；L0 不认的、到了地方要接着做的，交给模型（runModel）。
 * 开着 L1（l1：手机上的自训 L1，11/1～11/2 搬进来，问答 179）时，说法表认不出的问 L1，有把握的交给 L0 做；正在做事时说的话
 * 说法表认不出是「停」，也问一下 L1 是不是让停（和电脑上 agent/session.py 一样）。
 * 11/3～11/6 起交给模型的就是手机上的 L2 循环（com.mobileuse.core.l2.Loop）；没给模型（runModel 为 null）时认不出的回
 * 「这句还不会直接做」，交给模型的回 handover 和说明（实验端拿这个判定 L0 做到了哪）。
 * 交给模型的事可以在后台做（say 的 wait 为 false）：做完调 onModelDone（记日志、回给电脑）；开始做之前调 onModelStart
 * （先把会话层、L0、L1 这几层记进日志，L2 的每一步跟在后面）。
 */
class Session(
    val env: Env,
    avoid: Collection<String> = emptyList(),
    val now: () -> ZonedDateTime = { ZonedDateTime.now(BEIJING) },
    /** 交给模型：(话, 停没停, 前面做过的 [(动作, 说明)]) → {end, message, …}（和电脑上的 run_task 一样）。 */
    val runModel: ((String, AtomicBoolean, List<Pair<Map<String, Any?>, String>>) -> Map<String, Any?>)? = null,
    /** 认说法的 L1（com.mobileuse.core.l1.OwnL1）；不给就不问 L1。 */
    val l1: com.mobileuse.core.l1.Recognizer? = null,
    /** 交给模型之前：(说法表或 L1 认的 Plan, L0 做到一半的结果, L1 怎么认的)。 */
    val onModelStart: ((Plan?, Outcome?, Map<String, Any?>?) -> Unit)? = null,
    /** 交给模型的事做完了（后台做的也一样）：这一句的 Turn。 */
    val onModelDone: ((Turn) -> Unit)? = null,
) : Phrases.SessionView, ListHolder {
    val avoid: Set<String> = avoid.toSet()
    var lastMessage = ""
    override var lastList: List<Map<String, Any?>>? = null
    override var lastListPackage: String? = null
    val turns = mutableListOf<Turn>()
    var waiting: String? = null
    private var task: Thread? = null
    private val stop = AtomicBoolean(false)
    @Volatile
    private var result: Map<String, Any?>? = null

    class Turn(
        val said: String,
        val status: String,     // done / handback / handover / stopped / repeat / busy / unknown / running / 模型的 end
        val message: String,
        val by: String,         // session / l0 / model
        val skill: String = "",
        val outcome: Outcome? = null,
        val seconds: Double = 0.0,
        val result: Map<String, Any?> = emptyMap(),
        val plan: Plan? = null,
        /** 这一句问过 L1 的话，L1 认的结果（OwnL1.recognize）。 */
        val l1: Map<String, Any?>? = null,
    ) {
        fun toMap(): Map<String, Any?> = linkedMapOf("said" to said, "status" to status, "message" to message, "by" to by, "skill" to skill,
            "outcome" to outcome?.toMap(), "seconds" to seconds, "result" to result,
            "plan" to plan?.let { linkedMapOf("skill" to it.skill, "slots" to it.slots, "rest" to it.rest, "said" to it.said, "by" to it.by) },
            "l1" to l1?.filterKeys { it != "plan" })
    }

    val busy: Boolean get() = task?.isAlive == true

    /** 记这一句（会话的线程和后台做事的线程都会记：用一把单独的锁，不和 say 的锁套在一起）。 */
    private val turnLock = Any()

    private fun turn(said: String, status: String, message: String, by: String, t0: Double, skill: String = "", outcome: Outcome? = null,
                     result: Map<String, Any?> = emptyMap(), remember: Boolean = true, plan: Plan? = null, l1: Map<String, Any?>? = null): Turn {
        val t = Turn(said, status, message, by, skill, outcome, Clock.mono() - t0, result, plan, l1)
        synchronized(turnLock) {
            turns.add(t)
            if (turns.size > 50) turns.removeAt(0)
            if (remember && message.isNotEmpty()) lastMessage = message
        }
        return t
    }

    /** 前台是哪个 App 的包名（说法表里写了 fg 的技能要看）。 */
    override fun foreground(): String? = Ui(env).current().pkg.ifEmpty { null }

    private fun apps(): Map<String, String> = try {
        Dev.labels(env.phone)
    } catch (e: Exception) {
        emptyMap()
    }

    /** 这句是不是会话自己的：「再说一遍」回 repeat，「停」回 stop，都不是回 null（只看说法表）。 */
    fun sessionKind(text: String, at: ZonedDateTime = now()): String? {
        val r = Phrases.recognize(text, at, null, null, inSession = true, wantNear = false)
        return r.plan?.takeIf { it.skill == "session" }?.slots?.get("kind") as String?
    }

    /**
     * 用户说了一句话，回 Turn。wait 为 false 时交给模型的事在后台做（能被「停」打断），马上回 status 为 running 的 Turn。
     * direct 为 true 时不过会话层、L0、L1，直接交给模型（实验端量「关着 L0」的数用；正在做事时照样先回「还在做上一件事」）。
     */
    @Synchronized
    fun say(text: String, wait: Boolean = true, direct: Boolean = false): Turn {
        val t0 = Clock.mono()
        if (direct && runModel != null) {
            if (busy) return turn(text, "busy", "我还在做上一件事；要停下就说「停」。", "session", t0, remember = false)
            waiting = null
            lastList = null
            return startModel(text, t0, emptyList(), wait, null, null, null)
        }
        val t = Normalize.normalize(text)
        val kind = sessionKind(text)
        if (kind == "repeat") return turn(text, "repeat", lastMessage.ifEmpty { "刚才还没说过什么。" }, "session", t0, remember = false)
        if (kind == "stop" && busy) return stopNow(text, t0)
        if (kind == "stop") {
            if (Py.fullmatch(PAUSE_TOO, t) != null) {   // 没在做事：有东西在放就当「暂停」
                val at = now()
                val plan = L0.parse("暂停", at, apps(), this, inSession = true)
                val out = if (plan != null) L0.execute(plan, env, at, avoid, this) else null
                if (out != null && out.status == "done") return turn(text, "done", out.message, "l0", t0, plan!!.skill, out, plan = plan)
            }
            return turn(text, "done", "好的。现在没在做事。", "session", t0)
        }
        if (busy) {
            if (l1 != null) {   // 说法表认不出是「停」：问一下 L1 是不是让停（「那个先放一放」）
                val r = l1.recognize(text, apps(), this, true, now())
                val p = r["plan"] as Plan?
                if (p != null && p.skill == "session" && p.slots["kind"] == "stop") return stopNow(text, t0, r)
            }
            return turn(text, "busy", "我还在做上一件事；要停下就说「停」。", "session", t0, remember = false)
        }
        if (waiting != null && Py.fullmatch(CONTINUE, t) != null) {
            return turn(text, "unknown", "上一件事（$waiting）交还以后接着做，这个功能还没做好，请再说一遍要做什么。", "session", t0)
        }
        waiting = null
        val at = now()
        val info = HashMap<String, Any?>()
        val plan = L0.parse(text, at, apps(), this, inSession = true, info = info, l1 = l1)
        @Suppress("UNCHECKED_CAST")
        val l1r = info["l1"] as Map<String, Any?>?   // 这一句问没问过 L1、它怎么认的
        if (plan != null && plan.skill == "session") {   // L1 认出的「再说一遍」「停」（没在做事）
            if (plan.slots["kind"] == "repeat") {
                return turn(text, "repeat", lastMessage.ifEmpty { "刚才还没说过什么。" }, "session", t0, remember = false, l1 = l1r)
            }
            return turn(text, "done", "好的。现在没在做事。", "session", t0, l1 = l1r)
        }
        val out = if (plan != null) L0.execute(plan, env, at, avoid, this) else null
        if (plan == null || plan.skill != "read_screen") lastList = null
        if (out != null && (out.status == "done" || out.status == "handback")) {
            if (out.status == "handback") waiting = plan!!.said
            return turn(text, out.status, out.message, "l0", t0, plan!!.skill, out, plan = plan, l1 = l1r)
        }
        val model = runModel
        if (model == null) {
            val msg = out?.note ?: "这句还不会直接做（没开模型）。"
            return turn(text, if (out != null) "handover" else "unknown", msg, if (out != null) "l0" else "session", t0, plan?.skill ?: "", out,
                plan = plan, l1 = l1r)
        }
        val prior = turns.takeLast(3).filter { it.message.isNotEmpty() && it.status != "busy" && it.status != "running" }
            .map { mapOf<String, Any?>("action" to "done", "message" to it.message) to "这是用户前面说的「${it.said}」，当时回用户的话" }.toMutableList()
        if (out != null) prior.add((out.action ?: mapOf("action" to "open_app", "app" to "（直达入口）")) to out.note)
        lastList = null
        return startModel(text, t0, prior, wait, plan, out, l1r)
    }

    @Volatile
    private var modelTurn: Turn? = null

    /** 交给模型：在后台线程里做；做完记这一句、调 onModelDone。wait 为 true 时等它做完、回那一句的 Turn。 */
    private fun startModel(text: String, t0: Double, prior: List<Pair<Map<String, Any?>, String>>, wait: Boolean, plan: Plan?, out: Outcome?,
                           l1r: Map<String, Any?>?): Turn {
        val model = runModel!!
        stop.set(false)
        result = null
        modelTurn = null
        onModelStart?.invoke(plan, out, l1r)
        task = Thread({
            val r = try {
                model(text, stop, prior)
            } catch (e: Exception) {   // 模型那一层自己出了错：这一句照「出错」结束，会话照旧能用
                linkedMapOf("end" to "crash", "message" to "出错了：${e.toString().take(200)}", "steps" to emptyList<Any>())
            }
            result = r
            if (r["end"] == "handback") waiting = text
            val t = turn(text, (r["end"] as String?) ?: "unknown", (r["message"] as String?).orEmpty(), "model", t0, plan?.skill ?: "", out, r,
                plan = plan, l1 = l1r)
            modelTurn = t
            onModelDone?.invoke(t)
        }, "session-model").also { it.isDaemon = true; it.start() }
        if (!wait) return Turn(text, "running", "", "model", plan?.skill ?: "", plan = plan, l1 = l1r)
        task!!.join()
        return modelTurn!!
    }

    private fun stopNow(text: String, t0: Double, l1: Map<String, Any?>? = null): Turn {
        stop.set(true)
        task?.join(60_000)
        return turn(text, "stopped", "停下了。", "session", t0, l1 = l1)
    }

    companion object {
        private val PAUSE_TOO = Py.re("[先快]?停(?:下|一下|止|下来)?")
        private val CONTINUE = Py.re("继续|接着做|好了继续|弄好了|好了")
    }
}
