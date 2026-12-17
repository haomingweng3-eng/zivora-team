package com.mobileuse.core.l2

import com.mobileuse.core.l0.BEIJING
import com.mobileuse.core.l0.Env
import com.mobileuse.core.l0.Outcome
import com.mobileuse.core.l0.Py
import com.mobileuse.core.l0.Safety
import com.mobileuse.core.l0.Screen
import com.mobileuse.core.l0.Sel
import com.mobileuse.core.l0.Skills
import com.mobileuse.core.l0.Ui
import com.mobileuse.core.l0.asList
import com.mobileuse.core.l0.toJson
import com.mobileuse.core.l1.L1
import com.mobileuse.core.log.ModelCall
import com.mobileuse.core.log.StepGate
import com.mobileuse.core.log.StepMs
import com.mobileuse.core.log.Target
import com.mobileuse.core.log.Tok
import com.mobileuse.core.log.TurnGate
import com.mobileuse.core.log.TurnRecorder
import com.mobileuse.core.log.Where
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import java.security.MessageDigest
import java.time.ZonedDateTime
import java.util.concurrent.Callable
import java.util.concurrent.ExecutionException
import java.util.concurrent.Executors
import java.util.concurrent.Future
import java.util.concurrent.TimeUnit
import java.util.concurrent.TimeoutException
import java.util.concurrent.atomic.AtomicBoolean

/**
 * L2 循环（agent/loop.py 的循环第七版搬进手机，项目计划 11/3～11/6）：读屏 → 调模型 → 过闸门 → 执行 → 等画面停稳，一步步做到任务结束。
 * 每一步的做法、为什么这么做，见 agent/loop.py 的开头（第三到第七版各改了什么）；这里照着搬，只改了这几处：
 * - 只给截图（shot）是主力的做法（问答 156 定了实时版、只给截图）；tree、tree+shot 两种也留着，备用模型照旧只看控件列表；
 * - 每一步开头先看屏幕上有没有系统的权限框（V0 读不到框里的控件，只读得到窗口标题「允许“某 App”使用…?」），有就由闸门交还
 *   （问答 155：走 V0 时高德那题看不见权限框，模型说做完了）；读控件树时碰上权限框也一样交还；
 * - 截图是 V0 截的 JPEG，判黑屏、比两张截图差多少由 Images 做（手机上用 Bitmap）；
 * - 技能接进循环中途（问答 161）：开着 skills 时照旧列出这一步能交给技能做的；
 * - 记日志：每一步、每次调模型、L2 看过的截图，照 docs/architecture/logging.md 记进这次操控（log）。电脑上那份 steps.jsonl 的每一条
 *   （step、time、note……）也照样拼出来，回给实验端（experiments/runners/run_suite.py --product），判定、出表照旧。
 * 循环第八版（复核分清看到不对和这一屏看不到）电脑上没定下来，这里不搬。
 */
class Loop(
    private val dev: L2Device,
    private val llm: Llm,
    private val model: String = MAIN,
    private val mode: String = "shot",
    private val verifier: String? = VERIFIER,
    private val backup: String? = BACKUP,
    private val maxSteps: Int = 15,
    avoid: Collection<String> = emptyList(),
    /** 开着就在每一步列出能交给技能做的（问答 161）；技能执行器动手机要用它。null 就不列。 */
    private val skillsEnv: Env? = null,
    private val log: TurnRecorder? = null,
    private val now: () -> ZonedDateTime = { ZonedDateTime.now(BEIJING) },
    private val verbose: ((String) -> Unit)? = null,
) {
    private val avoid: Set<String> = avoid.toSet()
    private val images = dev.images
    private val w get() = dev.width
    private val h get() = dev.height

    init {
        require(mode in listOf("tree", "tree+shot", "shot")) { "mode 只能是 tree / tree+shot / shot" }
        require(mode == "tree" || llm.vision(model)) { "$model 不能看图，只能用 tree 模式" }
        require(verifier == null || llm.vision(verifier)) { "复核模型 $verifier 要能看图" }
    }

    /** 执行过的一个动作（没执行成的不算）：「同一个动作连着做了两次」「来回绕圈」要用。 */
    private class Done(
        val act: String, val step: Int, val idx: Int, val ratio: Double?, val tree: Screen?, val input: Boolean, val tap: List<Double>?,
        var noop: Boolean?, var marked: Boolean, val action: Map<String, Any?>, val page: Set<Pair<String, String>>?, var hinted: Boolean,
    )

    private class Tree(val xml: String, val seconds: Double)

    /**
     * 跑一个任务，回 {end, message, reason, by, steps}（和电脑上 run_task 一样）。stop 置上了就停（会话里用户说「停」）；
     * prior 是进循环前已经做过的步骤 [(动作, 说明)]（会话层先过了 L0、到了地方交给模型时）。
     */
    fun run(goal: String, stop: AtomicBoolean? = null, prior: List<Pair<Map<String, Any?>?, String>> = emptyList()): Map<String, Any?> {
        val history = prior.toMutableList()
        val steps = mutableListOf<MutableMap<String, Any?>>()
        val repeats = HashMap<String, Int>()
        var end = "max_steps"
        var message = ""
        var invalid = 0
        var rejected = 0
        var orderRejected = 0
        var reason: String? = null
        var by: String? = null
        val executed = mutableListOf<Done>()
        val pool = Executors.newSingleThreadExecutor { r -> Thread(r, "l2-tree").also { it.isDaemon = true } }
        val needTree = mode == "tree" || mode == "tree+shot"
        val vision = llm.vision(model)
        var png: ByteArray? = null
        var fXml: Future<Tree> = submitTree(pool)
        var apps: List<String>? = null
        var financial: List<String>? = null
        try {
            apps = dev.installedApps(exclude = avoid + Safety.FINANCIAL_PACKAGES)
            financial = dev.installedApps(only = Safety.FINANCIAL_PACKAGES)
        } catch (e: Exception) {
        }

        fun finish(rec: MutableMap<String, Any?>, t0: Long) {
            time(rec)["step"] = secs(t0)
            steps.add(rec)
            record(rec)
            verbose?.invoke("  第 ${rec["step"]} 步：${rec["note"] ?: rec["error"]}")
        }

        /** 要在付款前交还了：先核对订单里的商品对不对。回 (照样交还没有, 理由)。截图现截，没交还的话下一步接着用。 */
        fun checkOrder(rec: MutableMap<String, Any?>, n: Int): Pair<Boolean, String> {
            val t0 = System.nanoTime()
            try {
                png = dev.screenshot()
            } catch (e: DeviceError) {
            }
            val (ok, why, v) = verifyOrder(goal, png, rec)
            time(rec)["verify_order"] = secs(t0)
            rec["verify_order"] = linkedMapOf("model" to verifier, "ok" to ok, "reason" to why, "output" to v.text, "cost" to v.cost)
            rec["cost"] = ((rec["cost"] as Double?) ?: 0.0) + (v.cost ?: 0.0)
            if (!ok) orderRejected++
            return (ok || orderRejected >= 2) to why
        }

        try {
            for (n in 1..maxSteps) {
                val t0 = System.nanoTime()
                val rec = linkedMapOf<String, Any?>("step" to n, "started_at" to now().format(Llm.ISO_MS), "time" to linkedMapOf<String, Any?>())
                if (stop?.get() == true) {
                    end = "stopped"; message = "按你说的停下了。"; by = "user"
                    rec["note"] = "用户说停，停下了"
                    finish(rec, t0)
                    break
                }

                // 0. 现在在哪个 App（几毫秒）。系统的权限框挡在前面：交还（V0 读不到框里的控件，模型看着截图会以为做完了）
                val current = runCatching { dev.focusedPackage() }.getOrDefault("")
                val ask = runCatching { permissionAsk() }.getOrNull()
                if (ask != null) {
                    end = "handback"; message = ask; reason = "permission"; by = "gate"
                    rec.putAll(mapOf("package" to current, "gate" to "permission", "note" to "安全闸门拦下，交还用户：$message"))
                    time(rec)["observe"] = secs(t0)
                    finish(rec, t0)
                    break
                }
                if (current in avoid) {
                    end = "handback"; message = "现在在${appName(current)}里，这次测试不碰它，交给你。"; reason = PRIVATE_APP; by = "gate"
                    rec.putAll(mapOf("package" to current, "gate" to PRIVATE_APP, "note" to "安全闸门拦下，交还用户：$message"))
                    time(rec)["observe"] = secs(t0)
                    finish(rec, t0)
                    break
                }

                // 1. 读屏：第一步现截一张；之后用上一步执行完等到的那张停稳的截图。要给模型看控件列表时，等后台的控件树
                var xml: String? = null
                var fallback: String? = null
                try {
                    if (png == null) {
                        val ts = System.nanoTime()
                        png = dev.screenshot()
                        time(rec)["shot"] = secs(ts)
                    }
                } catch (e: DeviceError) {
                    time(rec)["observe"] = secs(t0)
                    rec["error"] = "读屏出错：${e.message}"
                    end = "device_error"
                    finish(rec, t0)
                    break
                }
                if (needTree) {
                    xml = joinTree(fXml, rec)
                    if (xml == null) {
                        if (!vision) {
                            time(rec)["observe"] = secs(t0)
                            rec["error"] = "读屏出错：${rec["tree"]}"
                            end = "device_error"
                            finish(rec, t0)
                            break
                        }
                        fallback = "这一步读不到控件树（${rec["tree"]}），改给截图"
                        rec["fallback"] = fallback
                    }
                }
                val secure = images.isBlack(png!!)
                if (secure) {
                    rec["secure"] = true
                    if (xml == null && !needTree) xml = joinTree(fXml, rec, GUARDED_WAIT)
                }
                time(rec)["observe"] = secs(t0)
                var screen = xml?.let { Screen(it, w, h) }
                if (screen != null) {
                    rec["package"] = screen.package_
                    rec["elements"] = screen.elements.size
                }
                if (secure && screen != null) {
                    val blocked = Safety.securePage(screen)
                    if (blocked != null) {
                        end = "handback"; message = blocked.second; reason = blocked.first; by = "gate"
                        rec["gate"] = blocked.first
                        rec["note"] = "安全闸门拦下，交还用户：$message"
                        finish(rec, t0)
                        break
                    }
                }
                rec["shot_jpeg"] = png   // 记日志用，回给电脑前去掉

                // 同一个动作连着做了两次：看看这两下起没起作用，没起作用的在「已经做过的步骤」里写明
                if (executed.size >= 2 && executed[executed.size - 1].act == executed[executed.size - 2].act && !executed.last().input) {
                    val last = executed[executed.size - 1]
                    val prev = executed[executed.size - 2]
                    if (last.noop == null) {
                        var cur = screen
                        if (cur == null && last.ratio != null && last.ratio >= 0.003 && last.ratio < NO_EFFECT_MAX) {
                            cur = joinTree(fXml, rec, GUARDED_WAIT)?.let { Screen(it, w, h) }
                        }
                        last.noop = noEffect(last, cur)
                    }
                    if (prev.noop == null) prev.noop = noEffect(prev, last.tree)
                    for (e in listOf(prev, last)) {
                        if (e.noop == true && !e.marked) {
                            val (a, note) = history[e.idx]
                            history[e.idx] = a to note + "（屏幕没有变化）"
                            e.marked = true
                            @Suppress("UNCHECKED_CAST")
                            (rec.getOrPut("no_effect") { mutableListOf<Int>() } as MutableList<Int>).add(e.step)
                        }
                    }
                }

                // 来回绕圈：在最后一条后面写上提示；只给截图时，这一步把控件列表也给模型
                var stuckView = false
                if (executed.isNotEmpty() && !executed.last().hinted) {
                    val hint = goingAround(executed)
                    if (hint != null) {
                        val (a, note) = history[executed.last().idx]
                        history[executed.last().idx] = a to note + hint
                        executed.last().hinted = true
                        rec["going_around"] = hint
                        stuckView = mode == "shot"
                    }
                }

                // 技能接进循环中途（问答 161）：前台 App 有技能的，认出这一页，列出这一步能交给技能做的
                var usable: List<Pair<Map<String, Any?>, List<String>>> = emptyList()
                if (skillsEnv != null && !secure) {
                    val pkg = current.ifEmpty { runCatching { dev.focusedPackage() }.getOrDefault("") }
                    if (skillsEnv.data.skills.any { it["app"] == pkg }) {
                        val ts = System.nanoTime()
                        val xs = xml ?: joinTree(fXml, rec, GATE_WAIT)
                        if (xs != null) usable = Skills.usable(skillsEnv.data, pkg, Sel.parse(xs), w, h)
                        time(rec)["skills"] = secs(ts)
                        rec["skills"] = usable.map { it.first["id"] }
                    }
                }

                // 2. 调模型。listed：这一步给模型看了控件列表没有
                val ctx = Prompts.context(now(), apps, financial)
                var listed: Boolean
                var r: LlmResult
                if (secure && screen != null) {
                    listed = true
                    r = call("l2", model, Prompts.build(goal, history, screen, png, "tree+shot",
                        note = "这一页不让截图，截出来是黑的；上面的控件列表是从界面读到的", context = ctx))
                } else {
                    var view = mode
                    listed = needTree && screen != null
                    if (stuckView) {
                        val ts = System.nanoTime()
                        xml = joinTree(fXml, rec, GUARDED_WAIT)
                        time(rec)["stuck_tree"] = secs(ts)
                        if (xml != null) {
                            screen = Screen(xml, w, h)
                            view = "tree+shot"
                            listed = true
                            rec["view"] = view
                        }
                    }
                    r = call("l2", model, Prompts.build(goal, history, if (needTree || view == "tree+shot") screen else null,
                        if (mode != "tree" || fallback != null) png else null, view, context = ctx, skills = usable))
                }
                time(rec).putAll(mapOf("model_ttft" to r.ttft, "model_ttfat" to r.ttfat, "model_total" to r.total))
                rec["output"] = r.text
                rec["tokens"] = linkedMapOf("input" to r.inputTokens, "cached" to r.cachedTokens, "output" to r.outputTokens,
                    "reasoning" to r.reasoningTokens)
                rec["cost"] = r.cost
                rec["model_index"] = lastModel
                if (r.reasoning.isNotEmpty()) rec["reasoning"] = r.reasoning
                val err0 = r.error
                if (err0 != null && ACCOUNT_ERROR.containsMatchIn(err0)) {
                    rec["error"] = "模型账号出了问题，不换备用模型：$err0"
                    end = "account_error"
                    finish(rec, t0)
                    break
                }
                if (err0 != null && backup != null && backup != model) {
                    // 主力出错（被内容审核拦下、接口重试后还是不通）：这一步换备用模型，只发控件列表、不发截图
                    val xb = xml ?: joinTree(fXml, rec, GUARDED_WAIT)
                    if (xb != null) {
                        screen = Screen(xb, w, h)
                        val rb = call("backup", backup, Prompts.build(goal, history, screen, null, "tree", context = ctx))
                        rec["backup"] = linkedMapOf("model" to backup, "because" to err0.take(300), "output" to rb.text, "error" to rb.error,
                            "tokens" to linkedMapOf("input" to rb.inputTokens, "cached" to rb.cachedTokens, "output" to rb.outputTokens), "cost" to rb.cost)
                        time(rec)["backup"] = rb.total
                        rec["cost"] = ((rec["cost"] as Double?) ?: 0.0) + (rb.cost ?: 0.0)
                        if (rb.error == null) {
                            r = rb
                            listed = true
                            rec["model_index"] = lastModel
                        }
                    }
                }
                if (r.error != null) {
                    rec["error"] = "API 出错：${r.error}"
                    end = "api_error"
                    finish(rec, t0)
                    break
                }

                // 3. 解析动作
                var action: Map<String, Any?>
                try {
                    action = Actions.parseAction(r.text)
                    if ("element" in action && !listed) throw ActionError("这一步只给了截图，没有控件编号，点哪里用 point 坐标")
                } catch (e: ActionError) {
                    invalid++
                    rec["note"] = "输出不是合法动作：${e.message}"
                    history.add(null to rec["note"] as String)
                    finish(rec, t0)
                    if (invalid >= 3) {
                        end = "invalid"
                        break
                    }
                    continue
                }
                invalid = 0
                rec["action"] = action

                // 4. 结束：做完了先复核
                if (action["action"] == "done" && action["success"] != false && verifier != null) {
                    val ts = System.nanoTime()
                    try {
                        png = dev.screenshot()   // 复核看现在的屏幕
                    } catch (e: DeviceError) {
                    }
                    val (ok, why, v) = verifyDone(goal, history, png, (action["message"] as String?).orEmpty())
                    time(rec)["verify"] = secs(ts)
                    rec["verify"] = linkedMapOf("model" to verifier, "ok" to ok, "reason" to why, "output" to v.text, "cost" to v.cost)
                    rec["cost"] = ((rec["cost"] as Double?) ?: 0.0) + (v.cost ?: 0.0)
                    if (!ok) {
                        rejected++
                        if (rejected >= 2) {
                            end = "unverified"
                            message = "${(action["message"] as String?).orEmpty()}（复核没通过：$why）"
                            rec["note"] = "复核又没通过，停下：$why"
                            finish(rec, t0)
                            break
                        }
                        rec["note"] = "说做完了，但复核没通过：$why"
                        history.add(action to "复核没通过：$why。按这个理由接着做；确实已经做完的话，再输出 done，message 里写清依据")
                        fXml = submitTree(pool, fXml)
                        finish(rec, t0)
                        continue
                    }
                }
                if (action["action"] == "handback" && action["reason"] == "payment" && verifier != null) {
                    val (go, why) = checkOrder(rec, n)
                    if (!go) {
                        rec["note"] = "要在付款前交还，但核对订单没通过：$why"
                        history.add(action to "交还前核对订单没通过：$why。商品不对就返回去重新选，选对了再交还")
                        fXml = submitTree(pool, fXml)
                        finish(rec, t0)
                        continue
                    }
                    if ((rec["verify_order"] as Map<*, *>)["ok"] == false) {
                        action = LinkedHashMap(action).also {
                            it["message"] = "${(action["message"] as String?).orEmpty()}（核对订单时觉得商品可能不对：$why。付钱前请你自己看一下）"
                        }
                    }
                }
                if (action["action"] == "done" || action["action"] == "handback") {
                    end = action["action"] as String
                    message = (action["message"] as String?).orEmpty()
                    if (end == "handback") {
                        reason = action["reason"] as String?
                        by = "model"
                    }
                    rec["note"] = "${if (end == "done") "结束" else "交还用户"}：$message"
                    finish(rec, t0)
                    break
                }

                // 5. 安全闸门。只给截图时控件树在后台读，这里最多再等 GATE_WAIT 秒
                val risky = action["action"] in listOf("click", "long_press", "type")
                if (!needTree) {
                    val ts = System.nanoTime()
                    xml = joinTree(fXml, rec, GATE_WAIT)
                    if (xml == null && risky && Safety.guarded(runCatching { dev.focusedPackage() }.getOrDefault(""))) {
                        xml = joinTree(fXml, rec, GUARDED_WAIT)   // 微信、支付宝里不盲点：控件树再多等一会儿
                    }
                    time(rec)["tree_wait"] = secs(ts)
                    if (xml != null) screen = Screen(xml, w, h)
                }
                // 按字对准（问答 81）：在闸门之前，闸门查的是真正要点的东西
                val (act2, snap) = Retarget.apply(action, screen, dev)
                action = act2
                if (snap != null) {
                    rec["snap"] = snap
                    rec["action"] = action
                }
                val pkg = screen?.package_ ?: runCatching { dev.focusedPackage() }.getOrDefault("")
                rec["package"] = pkg
                if (screen == null) rec["gate_skipped"] = true
                var blocked = Safety.check(action, screen, w, h)
                // 控件树读不到是因为系统的权限框挡着（V0 读不到框里的控件）：交还，说清是谁要什么权限
                val treePermission = rec["tree_permission"] as String?
                if (blocked == null && screen == null && treePermission != null) blocked = "permission" to treePermission
                if (pkg in avoid) {
                    blocked = PRIVATE_APP to "现在在${appName(pkg)}里，这次测试不碰它，交给你。"
                } else if (blocked == null && avoid.isNotEmpty() && action["action"] == "open_app" && dev.packageOf(action["app"] as String) in avoid) {
                    blocked = PRIVATE_APP to "要打开${action["app"]}，这次测试不碰它，交给你。"
                }
                if (blocked == null && Safety.guarded(pkg) && (screen == null && risky || Safety.unverifiable(action, screen, w, h))) {
                    blocked = (if (pkg in Safety.FINANCIAL_PACKAGES) "financial_app" else "stuck") to
                        "这一屏我认不出要点的是什么，在这个 App 里不敢盲点（点错了可能就发出去了），先交给你。"
                }
                if (blocked == null && pkg in Safety.COMMERCE_PACKAGES && Safety.needsPayCheck(action, screen, w, h)) {
                    val ts = System.nanoTime()
                    val (pay, why, v) = payCheck(png!!, Safety.tapPoint(action, screen, w, h))
                    time(rec)["pay_check"] = secs(ts)
                    rec["pay_check"] = linkedMapOf("model" to (verifier ?: VERIFIER), "pay" to pay, "reason" to why, "output" to v.text, "cost" to v.cost)
                    rec["cost"] = ((rec["cost"] as Double?) ?: 0.0) + (v.cost ?: 0.0)
                    if (pay) blocked = "payment" to "这一下看着是付款或下单（$why），要你自己确认。确认好了说「继续」，我再接着做。"
                }
                if (blocked != null && blocked.first == "payment" && verifier != null) {
                    val (go, why) = checkOrder(rec, n)
                    if (!go) {
                        rec["note"] = "这一下是付款，闸门拦下了；核对订单没通过：$why"
                        history.add(action to "这一下是付款，没替你点；交还前核对订单没通过：$why。商品不对就返回去重新选，选对了再交还")
                        fXml = submitTree(pool, fXml)
                        finish(rec, t0)
                        continue
                    }
                    if ((rec["verify_order"] as Map<*, *>)["ok"] == false) {
                        blocked = blocked.first to "${blocked.second}（核对订单时觉得商品可能不对：$why。付钱前请你自己看一下）"
                    }
                }
                if (blocked != null) {
                    end = "handback"; message = blocked.second; reason = blocked.first; by = "gate"
                    rec["gate"] = blocked.first
                    rec["note"] = "安全闸门拦下，交还用户：$message"
                    finish(rec, t0)
                    break
                }
                val (act3, adjusted) = Safety.adjust(action, pkg, screen)
                action = act3
                val seen = screen?.describe() ?: md5(png!!)
                val act = PyJson.dumps(action, sortKeys = true)
                val key = seen + "\u0000" + act
                repeats[key] = (repeats[key] ?: 0) + 1
                // 同一个动作要做第 3 次，前两次屏幕都没变化
                val noop = executed.size >= 2 && act == executed[executed.size - 1].act && act == executed[executed.size - 2].act &&
                    executed[executed.size - 1].noop == true && executed[executed.size - 2].noop == true
                val around = keepsGoingAround(executed, action, screen)
                if (repeats.getValue(key) >= 3 || noop || around != null) {
                    end = "stuck"
                    rec["note"] = if (repeats.getValue(key) >= 3) "同一个界面上第 3 次做同一个动作，停下"
                    else if (noop) "同一个动作连着做了 3 次，屏幕都没有变化，停下" else around
                    finish(rec, t0)
                    break
                }

                // 6. 执行
                val te = System.nanoTime()
                var failed = false
                try {
                    if (action["action"] == "skill") {   // 交给技能做（问答 161）
                        val out = runSkill(action, usable)
                        rec["skill"] = linkedMapOf("id" to action["id"], "status" to out.status, "message" to out.message, "note" to out.note,
                            "commands" to out.commands, "checked" to out.checked)
                        if (out.status == "handback") {
                            end = "handback"; message = out.message; reason = out.reason; by = "l0"
                            rec["note"] = "技能「${action["id"]}」交还用户：$message"
                            time(rec)["execute"] = secs(te)
                            finish(rec, t0)
                            break
                        }
                        rec["note"] = if (out.status == "done") "用技能「${action["id"]}」做完了：${out.message}"
                        else "技能「${action["id"]}」做到一半交回来了：${out.note}"
                    } else {
                        rec["note"] = dev.execute(action, screen) + (adjusted ?: "") + Retarget.note(snap)
                    }
                } catch (e: ActionError) {
                    rec["note"] = "执行失败：${e.message}"
                    failed = true
                } catch (e: DeviceError) {
                    rec["note"] = "执行失败：${e.message}"
                    failed = true
                } catch (e: com.mobileuse.core.l0.NotFound) {
                    rec["note"] = "执行失败：${e.message}"
                    failed = true
                } catch (e: com.mobileuse.core.l0.Blocked) {   // 技能里的闸门拦下了
                    end = "handback"; message = e.message; reason = e.reason; by = "l0"
                    rec["note"] = "技能「${action["id"]}」交还用户：$message"
                    time(rec)["execute"] = secs(te)
                    finish(rec, t0)
                    break
                }
                time(rec)["execute"] = secs(te)
                if (rec["backup"] != null && r.model == backup) rec["note"] = "${rec["note"]}（这一步主力出错，是备用模型 $backup 看控件列表做的）"
                history.add(action to rec["note"] as String)

                // 7. 等画面停稳，停稳的那张给下一步；控件树接着在后台读。没执行成的，屏幕没动，截一张就行
                val tw = System.nanoTime()
                val before = png
                try {
                    if (failed) {
                        png = dev.screenshot()
                        rec["settle"] = linkedMapOf<String, Any?>("stable" to true, "shots" to 1)
                    } else {
                        val (min, max) = SETTLE[action["action"]] ?: SETTLE_DEFAULT
                        val (shot, stable, shots) = dev.screenshotStable(min, max)
                        png = shot
                        rec["settle"] = linkedMapOf<String, Any?>("stable" to stable, "shots" to shots).also { m -> dev.lastSettle?.let { m.putAll(it) } }
                    }
                } catch (e: DeviceError) {
                    png = null   // 下一步重新截，截不了就按读屏出错结束
                    rec["settle"] = linkedMapOf("error" to e.message)
                }
                time(rec)["settle"] = secs(tw)
                fXml = submitTree(pool, fXml)
                if (!failed) {
                    val target = if (screen != null) Safety.target(action, screen, w, h) else null
                    val ratio = if (before != null && png != null) images.changeRatio(before, png!!) else null
                    if (ratio != null) rec["change"] = Math.round(ratio * 10000) / 10000.0
                    executed.add(Done(act, n, history.size - 1, ratio, screen, target != null && target.kind == "输入框",
                        if (screen != null) Safety.tapPoint(action, screen, w, h) else null, null, false, action, screen?.fingerprint(), false))
                }
                finish(rec, t0)
            }
        } finally {
            pool.shutdown()
            pool.awaitTermination(5, TimeUnit.SECONDS)
        }
        for (s in steps) s.remove("shot_jpeg")
        return linkedMapOf("end" to end, "message" to message, "reason" to reason, "by" to by, "steps" to steps)
    }

    // ---------------------------------------------------------------- 控件树（后台读）

    /** 后台读控件树（上一次还没读完先等它）。 */
    private fun submitTree(pool: java.util.concurrent.ExecutorService, prev: Future<Tree>? = null): Future<Tree> = pool.submit(Callable {
        if (prev != null) runCatching { prev.get() }
        val t0 = System.nanoTime()
        Tree(dev.dumpUi(), secs(t0))
    })

    /**
     * 等后台读的控件树：读出来了回 XML，记下读了多久；读不出来或等超时了回 null，原因记在 rec["tree"]；
     * 读不到是因为系统的权限框挡着，对用户说的话记在 rec["tree_permission"]（闸门据此交还）。
     */
    private fun joinTree(f: Future<Tree>, rec: MutableMap<String, Any?>, timeout: Double? = null): String? {
        return try {
            val t = if (timeout == null) f.get() else f.get((timeout * 1000).toLong(), TimeUnit.MILLISECONDS)
            time(rec)["ui"] = t.seconds
            t.xml
        } catch (e: TimeoutException) {
            rec["tree"] = "又等了 ${Py.round(timeout!!)} 秒，控件树还没读出来"
            null
        } catch (e: ExecutionException) {
            rec["tree"] = e.cause?.message ?: e.toString()
            (e.cause as? NoTree)?.permission?.let { rec["tree_permission"] = it }
            null
        }
    }

    /** 屏幕上开着系统的权限框：回对用户说的话（说清是哪个 App 要什么权限），没有回 null。 */
    private fun permissionAsk(): String? {
        for (x in dev.phone.req("windows", emptyMap())["windows"].asList()) {
            val m = x as? Map<*, *> ?: continue
            Ui.permissionAsk(m["title"] as String?)?.let { return it }
            if (m["active"] == true && (m["package"] as String?) in Safety.PERMISSION_PACKAGES) return Ui.PERMISSION_MSG
        }
        return null
    }

    // ---------------------------------------------------------------- 调模型

    @Volatile
    private var lastModel: Int? = null

    /** 调一次模型，记进日志的 models（role 是 l2 / verify / pay_check / verify_order / backup）。 */
    private fun call(role: String, name: String, messages: List<Msg>): LlmResult {
        val r = llm.chat(name, messages)
        lastModel = log?.model(ModelCall(role, name, ms = r.total?.let { Math.round(it * 1000) }, ttft = r.ttft?.let { Math.round(it * 1000) },
            tok = Tok(r.inputTokens, r.cachedTokens, r.outputTokens, r.reasoningTokens), cost = r.cost, ok = r.error == null,
            err = r.error?.take(500), out = r.text))
        return r
    }

    private fun obj(text: String): Map<String, Any?>? = try {
        Actions.extractJson(text)
    } catch (e: ActionError) {
        null
    }

    /** 模型说做完了：让复核模型看最后一屏。回 (通过没有, 理由, 调用结果)。复核本身出错、输出看不懂按通过算。 */
    private fun verifyDone(goal: String, history: List<Pair<Map<String, Any?>?, String>>, jpeg: ByteArray?, message: String): Triple<Boolean, String, LlmResult> {
        val r = call("verify", verifier!!, Prompts.buildVerify(goal, history, jpeg, message, now()))
        if (r.error != null) return Triple(true, "复核出错，按通过算：${r.error}", r)
        val o = obj(r.text) ?: return Triple(true, "复核的输出看不懂，按通过算：${r.text.take(80)}", r)
        return Triple(o["ok"] != false, Py.str(o["reason"] ?: ""), r)
    }

    /** 要在付款前交还了：核对订单里的商品是不是用户要的。出错或输出看不懂按对算。 */
    private fun verifyOrder(goal: String, jpeg: ByteArray?, rec: MutableMap<String, Any?>): Triple<Boolean, String, LlmResult> {
        val r = call("verify_order", verifier!!, Prompts.buildVerifyOrder(goal, jpeg))
        if (r.error != null) return Triple(true, "核对出错，按对算：${r.error}", r)
        val o = obj(r.text) ?: return Triple(true, "核对的输出看不懂，按对算：${r.text.take(80)}", r)
        return Triple(o["ok"] != false, Py.str(o["reason"] ?: ""), r)
    }

    /** 购物、订票 App 里要点的东西认不出来：看截图（要点的地方画了红圈）判断会不会付款。出错或输出看不懂按「会」算。 */
    private fun payCheck(jpeg: ByteArray, point: List<Double>?): Triple<Boolean, String, LlmResult> {
        val img = if (point != null) images.circle(jpeg, point[0], point[1]) else jpeg
        val r = call("pay_check", verifier ?: VERIFIER, Prompts.buildPayCheck(img, point != null))
        if (r.error != null) return Triple(true, "判断出错，按会付款算：${r.error}", r)
        val o = obj(r.text) ?: return Triple(true, "判断的输出看不懂，按会付款算：${r.text.take(80)}", r)
        return Triple(o["pay"] != false, Py.str(o["reason"] ?: ""), r)
    }

    // ---------------------------------------------------------------- 技能

    /** 模型要用技能：只能用这一步列出来的；参数照 L1 认 App 技能的规矩核对、换算。不能用、参数不对的抛 ActionError。 */
    private fun runSkill(action: Map<String, Any?>, usable: List<Pair<Map<String, Any?>, List<String>>>): Outcome {
        val sid = action["id"] as String
        val sk = usable.firstOrNull { it.first["id"] == sid }?.first ?: throw ActionError("这一步没有叫「$sid」的技能可用，只能用提示里列出来的")
        var slots: Map<String, Any?> = action.filterKeys { it != "action" && it != "id" }.mapValues { Py.str(it.value) }
        if (sid in L1.APP_SKILLS) {
            val labels = LinkedHashMap<String, String>().also { m -> for ((l, p, _) in dev.appLabels()) m[l] = p }
            val (plan, why) = L1.appSkill(sid, slots, labels, now())
            if (plan == null) throw ActionError("技能「$sid」的参数不对：$why")
            slots = plan.slots.filterKeys { it != "id" }
        }
        return Skills.run(sk, slots, skillsEnv!!, avoid)
    }

    // ---------------------------------------------------------------- 绕圈、没起作用

    /** 做完这一下屏幕没变化（见 agent/loop.py 的 _no_effect）。after 是做完以后的控件列表。 */
    private fun noEffect(done: Done, after: Screen?): Boolean {
        val ratio = done.ratio ?: return false
        val tree = done.tree
        val tap = done.tap
        if (ratio < 0.003) return true
        if (ratio >= NO_EFFECT_MAX || tree == null || after == null || tap == null || tree.package_ != after.package_) return false
        fun items(s: Screen): Map<List<Any>, Int> {
            val m = HashMap<List<Any>, Int>()
            for (e in s.elements) {
                val k = listOf(e.label(), e.states, Py.round(e.cx * 1000.0 / s.width), Py.round(e.cy * 1000.0 / s.height))
                m[k] = (m[k] ?: 0) + 1
            }
            return m
        }
        val a = items(tree)
        val b = items(after)
        val changed = mutableListOf<Long>()   // 变了的那几条（多出来的、少了的，按个数算）的 y
        for (k in (a.keys + b.keys).toSet()) repeat(Math.abs((a[k] ?: 0) - (b[k] ?: 0))) { changed.add(k[3] as Long) }
        return changed.size <= 4 && changed.all { Math.abs(it - tap[1]) > 50 }
    }

    private fun goingAround(executed: List<Done>): String? {
        val f = flips(executed.map { it.action })
        if (f >= FLIPS_HINT) return "（已经来回翻了 ${f + 1} 次：要找的可能就在屏幕上，先看清楚；还找不到就换个做法，比如用搜索，别再来回翻）"
        val t = trips(executed)
        if (t >= TRIPS_HINT) return "（已经在两个页面之间来回切了 $t 趟，同样的操作没有进展：换个做法，别再重复）"
        return null
    }

    private fun keepsGoingAround(executed: List<Done>, action: Map<String, Any?>, screen: Screen?): String? {
        if (flips(executed.map { it.action } + listOf(action)) >= FLIPS_STOP) return "已经来回翻了 $FLIPS_STOP 次，还要接着翻，停下"
        if (trips(executed) >= TRIPS_HINT && sameAct(action, executed[executed.size - 2].action) &&
            (screen == null || samePage(screen.fingerprint(), executed[executed.size - 2].page))
        ) return "已经在两个页面之间来回切了 $TRIPS_HINT 趟，又要做同样的操作，停下"
        return null
    }

    companion object {
        const val MAIN = "qwen3.8-omni-flash-realtime"   // D1 定稿（问答 156）
        const val VERIFIER = "qwen3.8-max"
        const val BACKUP = "deepseek-flash"   // 主力出错时这一步换它，只给控件列表（问答 64、73）
        const val PRIVATE_APP = "private_app"
        /** 账号的问题（欠费、Key 不对）不换备用模型：换了跑出来的不算数（问答 107）。 */
        val ACCOUNT_ERROR = Regex("Arrearage|overdue-payment|InvalidApiKey|invalid.api.key|insufficient_quota|AccessDenied\\.Unpurchased|Error code: 401",
            RegexOption.IGNORE_CASE)
        const val NO_EFFECT_MAX = 0.15
        const val GATE_WAIT = 3.0
        const val GUARDED_WAIT = 12.0
        val SETTLE = mapOf<Any?, Pair<Double, Double>>("open_app" to (1.0 to 3.0), "wait" to (0.0 to 1.0))
        val SETTLE_DEFAULT = 0.2 to 2.0
        const val SNAP_DIST = 0.12
        const val SAME_PAGE = 0.6
        const val FLIPS_HINT = 3
        const val FLIPS_STOP = 5
        const val TRIPS_HINT = 2
        private val OPPOSITE = mapOf("up" to "down", "down" to "up", "left" to "right", "right" to "left")

        private fun secs(t0: Long) = (System.nanoTime() - t0) / 1e9

        @Suppress("UNCHECKED_CAST")
        private fun time(rec: MutableMap<String, Any?>) = rec["time"] as MutableMap<String, Any?>

        private fun md5(b: ByteArray): String = MessageDigest.getInstance("MD5").digest(b).joinToString("") { "%02x".format(it) }

        private fun appName(pkg: String?): String {
            if (pkg.isNullOrEmpty() || "launcher" in pkg.lowercase()) return "System Home"
            return APP_NAMES[pkg] ?: pkg
        }

        private val APP_NAMES: Map<String, String> = LinkedHashMap<String, String>().also { m ->
            for ((name, targets) in L2Device.APP_ALIASES) for (t in targets) m.putIfAbsent(t.substringBefore('/'), name)
        }

        /** 末尾连着来回翻掉了几次头：连着的 scroll 里，方向和前一下正好相反的有几次。 */
        fun flips(acts: List<Map<String, Any?>>): Int {
            var n = 0
            var i = acts.size - 1
            while (i >= 1) {
                val a = acts[i - 1]
                val b = acts[i]
                if (a["action"] == "scroll" && b["action"] == "scroll" && OPPOSITE[a["direction"]] == b["direction"]) n++ else break
                i--
            }
            return n
        }

        fun samePage(a: Set<Pair<String, String>>?, b: Set<Pair<String, String>>?): Boolean {
            if (a.isNullOrEmpty() || b.isNullOrEmpty()) return false
            return a.intersect(b).size.toDouble() / a.union(b).size >= SAME_PAGE
        }

        /** 照 Python 的 ==：3 和 3.0 算一样。 */
        private fun eq(x: Any?, y: Any?): Boolean = if (x is Number && y is Number) x.toDouble() == y.toDouble() else x == y

        /** 两个动作算不算同一个：点的地方差一点（0～1000 的坐标上 50 以内）也算；点击都带着字的，按字比。 */
        fun sameAct(a: Map<String, Any?>, b: Map<String, Any?>): Boolean {
            if (a["action"] != b["action"]) return false
            if ((a["action"] == "click" || a["action"] == "long_press") && !(a["text"] as String?).isNullOrEmpty() && !(b["text"] as String?).isNullOrEmpty()) {
                return Screen.normText(a["text"] as String) == Screen.normText(b["text"] as String)
            }
            if (("point" in a) != ("point" in b)) return false
            if ("point" in a) {
                val p = a["point"].asList()
                val q = b["point"].asList()
                if (p.zip(q).any { (x, y) -> Math.abs((x as Number).toDouble() - (y as Number).toDouble()) > 50 }) return false
            }
            return listOf("element", "direction", "app", "text", "value").all { eq(a[it], b[it]) }
        }

        /** 末尾在两个页面之间来回切了几趟（见 agent/loop.py 的 _trips）。翻页归 flips 管。 */
        private fun trips(executed: List<Done>): Int {
            if (executed.size < 2) return 0
            val x0 = executed[executed.size - 2]
            val y0 = executed[executed.size - 1]
            if (x0.action["action"] == "scroll" || y0.action["action"] == "scroll" || x0.page.isNullOrEmpty() || y0.page.isNullOrEmpty() ||
                samePage(x0.page, y0.page)
            ) return 0
            var n = 1
            var j = executed.size - 2
            while (j >= 2) {
                val x = executed[j - 2]
                val y = executed[j - 1]
                if (!(samePage(x.page, x0.page) && samePage(y.page, y0.page) && sameAct(x.action, x0.action) && sameAct(y.action, y0.action))) break
                n++
                j -= 2
            }
            return n
        }
    }

    // ---------------------------------------------------------------- 日志

    /** 每一步记进这次操控（docs/architecture/logging.md 的 steps）：L2 看过的截图缩到 720、存下来。 */
    private fun record(rec: MutableMap<String, Any?>) {
        val lg = log ?: return
        val t = time(rec)
        fun ms(k: String) = (t[k] as Double?)?.let { Math.round(it * 1000) }
        val jpeg = rec["shot_jpeg"] as ByteArray?
        val shot = if (jpeg != null) runCatching { lg.shot(lg.nextIndex(), images.shrink(jpeg, 720, 60)) }.getOrNull() else null
        @Suppress("UNCHECKED_CAST")
        val action = rec["action"] as Map<String, Any?>?
        val act: JsonObject = toJson(action ?: linkedMapOf("action" to if (rec["error"] != null) "error" else if (rec["output"] != null) "invalid" else "none")).jsonObject
        val gate = rec["gate"] as String?
        val note = (rec["note"] ?: rec["error"] ?: "").toString()
        val ok = rec["error"] == null && !note.startsWith("执行失败") && !note.startsWith("输出不是合法动作")
        lg.step("l2", act, ok = ok, where = Where(pkg = (rec["package"] as String?)?.ifEmpty { null }), target = null,
            err = if (ok) null else note.take(300),
            ms = StepMs(observe = ms("observe"), think = ms("model_total"), act = ms("execute"), settle = ms("settle")),
            shot = shot, model = rec["model_index"] as Int?, gate = gate?.let { StepGate(it, true) }, note = note)
        if (gate != null) lg.gate(TurnGate(gate, step = lg.nextIndex() - 1, text = rec["note"]?.toString() ?: ""))
    }
}
