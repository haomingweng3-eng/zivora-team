package com.mobileuse.core.log

import kotlinx.serialization.Serializable
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.JsonObject
import java.io.File
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import kotlin.random.Random

/**
 * 写日志（问答 174；格式见 docs/architecture/logging.md）。一个目录（手机上是 App 自己的 files/log）：
 * - YYYY-MM-DD.jsonl：一行一条，操控做完才写进来，事当场写；
 * - current.json：正在做的那一次操控，每走一步整份重写；服务被杀了、崩了留下来，下次 serviceStart 时补成一条 interrupted；
 * - shots/<操控 id>/<第几步>.jpg：L2 看过的截图；audio/<操控 id>.m4a：录音（默认不录）；
 * - alive：心跳（每分钟一次，App 那边定时调 touchAlive）；state.json：服务是不是在跑、最后记的那件事（不算日志）。
 * 碰了「不记原文的 App」的那一条整条打码（PrivateApps），写 current.json 时就照打过码的写。
 * 线程：服务里读命令的线程、主线程、心跳都会调，公开的方法都加了锁。
 */
class RunLog(
    val dir: File,
    private val ver: () -> Ver,
    privacy: PrivateApps,
    private val zone: ZoneId = ZoneId.of("Asia/Shanghai"),
    private val clock: () -> Long = System::currentTimeMillis,
    /** 整个目录的上限（字节），超了先删最旧的截图、录音，再删最旧那天的记录，删到上限的九成。 */
    var capBytes: Long = 300L shl 20,
    private val random: Random = Random.Default,
) {
    /** 不记原文的 App：推了新的数据文件就换（ServiceLog 的 data reload）。 */
    @Volatile
    var privacy: PrivateApps = privacy

    private val time = DateTimeFormatter.ofPattern("yyyy-MM-dd'T'HH:mm:ss.SSSxxx").withZone(zone)
    private val stamp = DateTimeFormatter.ofPattern("yyyyMMdd-HHmmss").withZone(zone)
    private val day = DateTimeFormatter.ofPattern("yyyy-MM-dd").withZone(zone)
    private val current = File(dir, "current.json")
    private val stateFile = File(dir, "state.json")
    private val aliveFile = File(dir, "alive")

    @Serializable
    private data class State(val running: Boolean = false, val lastEvent: String? = null, val installed: Long? = null)

    init {
        dir.mkdirs()
    }

    fun now(): Long = clock()

    internal fun verNow(): Ver = ver()

    fun timeOf(ms: Long): String = time.format(Instant.ofEpochMilli(ms))

    private fun newId(prefix: String, ms: Long) = "$prefix-${stamp.format(Instant.ofEpochMilli(ms))}-%04x".format(random.nextInt(0x10000))

    private fun dayFile(ms: Long) = File(dir, day.format(Instant.ofEpochMilli(ms)) + ".jsonl")

    // ---------------------------------------------------------------- 一次操控

    /** 开始一次操控（你说完的那一刻，startMs 不给就是现在）。about 是这一句说的是哪一次（「不对」「停」）。 */
    @Synchronized
    fun begin(input: Input, fg: Where? = null, test: TestTag? = null, about: String? = null, startMs: Long? = null): TurnRecorder {
        val start = startMs ?: clock()
        val rec = TurnRecorder(this, newId("t", start), start, input, fg, test, about)
        journal(rec.snapshot(INTERRUPTED))
        return rec
    }

    /** 做到一半的那条整份重写进 current.json（先写临时文件再换名，不会半截）。 */
    @Synchronized
    internal fun journal(turn: Turn) {
        val tmp = File(dir, "current.json.tmp")
        tmp.writeText(LogJson.encodeToString(privacy.apply(turn)))
        if (!tmp.renameTo(current)) {
            current.delete()
            tmp.renameTo(current)
        }
    }

    /** 做完一次：打码、写进当天的文件、删掉 current.json，再看超没超上限。回写进去的那条。 */
    @Synchronized
    internal fun finish(turn: Turn, startMs: Long): Turn {
        val out = privacy.apply(turn)
        if (out.privacy.redacted) {
            File(dir, "shots/${turn.id}").deleteRecursively()
            File(dir, "audio/${turn.id}.m4a").delete()
        }
        append(dayFile(startMs), LogJson.encodeToString(out))
        current.delete()
        trim()
        return out
    }

    /** 存一张 L2 看过的截图，回文件名（相对 dir）；这一次已经碰了「不记原文的 App」就不存、回 null。 */
    @Synchronized
    internal fun saveShot(turn: Turn, step: Int, jpeg: ByteArray): String? {
        if (privacy.touched(turn).isNotEmpty()) {
            return null
        }
        val rel = "shots/${turn.id}/$step.jpg"
        val f = File(dir, rel)
        f.parentFile.mkdirs()
        f.writeBytes(jpeg)
        return rel
    }

    // ---------------------------------------------------------------- 事

    @Synchronized
    fun event(kind: String, fill: (Event) -> Event = { it }, test: TestTag? = null): Event {
        val ms = clock()
        val e = fill(Event(id = newId("e", ms), t = timeOf(ms), test = test, ver = ver(), kind = kind))
        append(dayFile(ms), LogJson.encodeToString(e))
        if (kind in LIFECYCLE) {
            saveState(readState().copy(lastEvent = kind))
        }
        return e
    }

    /**
     * 服务起来了：先把上次做到一半的补成 interrupted（上次最后记的是 crash 就算崩了、是 service_stop 就是服务被关了，不然算被杀了），
     * 再记 service_start（上次没记 service_stop 就是 prev.clean = false），看一下超没超上限。
     * installed 是这个 App 的安装时间（PackageInfo.lastUpdateTime）：和上次起来时的不一样，就是刚装了新版本（prev.updated），
     * 装新版本时系统直接关掉旧进程，看起来和被杀一样，报告里数「被系统杀了几次」时要去掉这种。
     */
    @Synchronized
    fun serviceStart(device: Device, installed: Long? = null): Event {
        val st = readState()
        val lastAlive = runCatching { aliveFile.readText().trim().toLong() }.getOrNull()
        recover(when (st.lastEvent) {
            "crash" -> "crash"
            "service_stop" -> "service_stop"   // 你关了服务
            else -> "killed"
        })
        val e = event("service_start", {
            val updated = if (installed != null && st.installed != null) installed != st.installed else null
            it.copy(device = device,
                prev = Prev(clean = !st.running, lastAlive = lastAlive?.let(::timeOf), lastEvent = st.lastEvent, updated = updated))
        })
        saveState(State(running = true, lastEvent = "service_start", installed = installed ?: st.installed))
        touchAlive()
        trim()
        return e
    }

    @Synchronized
    fun serviceStop(why: String): Event {
        val e = event("service_stop", { it.copy(why = why) })
        saveState(readState().copy(running = false, lastEvent = "service_stop"))
        return e
    }

    /** 没接住的错：记下线程、错误、调用栈的前 30 行（每行最多 300 字）。服务还算「在跑」，下次起来时 prev.clean 是 false。 */
    @Synchronized
    fun crash(thread: String, error: Throwable): Event = event("crash", { e ->
        e.copy(thread = thread, error = error.toString().take(500),
            stack = error.stackTraceToString().lines().filter { it.isNotBlank() }.take(30).map { it.take(300) })
    })

    @Synchronized
    fun touchAlive() {
        aliveFile.writeText(clock().toString())
    }

    /** current.json 留着（上次做到一半服务没了）：补上结束状态，写进它开始那天的文件。回补上的那条，没有回 null。 */
    @Synchronized
    fun recover(reason: String = "killed"): Turn? {
        if (!current.exists()) {
            return null
        }
        val turn = runCatching { LogJson.decodeFromString<Turn>(current.readText()) }.getOrNull()
        current.delete()
        if (turn == null) {
            return null
        }
        val out = turn.copy(outcome = Outcome("interrupted", reason = reason))
        val start = runCatching { java.time.OffsetDateTime.parse(turn.t).toInstant().toEpochMilli() }.getOrDefault(clock())
        append(dayFile(start), LogJson.encodeToString(out))
        return out
    }

    // ---------------------------------------------------------------- 删

    /** 「把记录都删了」：每天的记录、截图、录音、做到一半的都删掉，只记一件 log_cleared（删了几条）。回删了几条操控。 */
    @Synchronized
    fun clearAll(): Int {
        var n = 0
        for (f in dayFiles()) {
            n += f.readLines().count { it.contains("\"type\":\"turn\"") }
            f.delete()
        }
        File(dir, "shots").deleteRecursively()
        File(dir, "audio").deleteRecursively()
        current.delete()
        event("log_cleared", { it.copy(scope = "all", turns = n) })
        return n
    }

    /** 「刚才那句别记」：删掉这一次操控（那一行、它的截图、录音），记一件 log_cleared。找到了回 true。 */
    @Synchronized
    fun deleteTurn(id: String): Boolean {
        val key = "\"id\":\"$id\""
        var found = false
        for (f in dayFiles()) {
            val lines = f.readLines()
            val keep = lines.filterNot { it.contains("\"type\":\"turn\"") && it.contains(key) }
            if (keep.size != lines.size) {
                f.writeText(keep.joinToString("") { it + "\n" })
                found = true
            }
        }
        File(dir, "shots/$id").deleteRecursively()
        File(dir, "audio/$id.m4a").delete()
        if (found) {
            event("log_cleared", { it.copy(scope = "turn", turns = 1) })
        }
        return found
    }

    /** 最后一条操控的 id（「刚才那句别记」删它），没有回 null。 */
    @Synchronized
    fun lastTurnId(): String? {
        for (f in dayFiles().reversed()) {
            val line = f.readLines().lastOrNull { it.contains("\"type\":\"turn\"") } ?: continue
            return Regex("\"id\":\"(t-[^\"]+)\"").find(line)?.groupValues?.get(1)
        }
        return null
    }

    /** 超了上限：先删最旧的截图、录音（按操控 id，也就是时间先后），还超再删最旧那天的记录（今天的不删），删到上限的九成。 */
    @Synchronized
    fun trim(): Event? {
        var total = size()
        if (total <= capBytes) {
            return null
        }
        val goal = capBytes / 10 * 9
        val removed = mutableListOf<String>()
        var freed = 0L
        val media = (File(dir, "shots").listFiles().orEmpty().map { it to it.name } +
            File(dir, "audio").listFiles().orEmpty().map { it to it.name.removeSuffix(".m4a") })
            .sortedBy { it.second }
        for ((f, _) in media) {
            if (total <= goal) break
            val n = sizeOf(f)
            f.deleteRecursively()
            total -= n
            freed += n
            removed += f.relativeTo(dir).invariantSeparatorsPath
        }
        val today = dayFile(clock()).name
        for (f in dayFiles()) {
            if (total <= goal || f.name == today) break
            val n = f.length()
            f.delete()
            total -= n
            freed += n
            removed += f.name
        }
        return if (removed.isEmpty()) null else event("trimmed", { it.copy(freed = freed, removed = removed) })
    }

    @Synchronized
    fun size(): Long = sizeOf(dir)

    fun dayFiles(): List<File> =
        dir.listFiles { f -> DAY_FILE.matches(f.name) }.orEmpty().sortedBy { it.name }

    // ---------------------------------------------------------------- 文件

    private fun append(f: File, line: String) {
        f.appendText(line + "\n")
    }

    private fun readState(): State = runCatching { LogJson.decodeFromString<State>(stateFile.readText()) }.getOrDefault(State())

    private fun saveState(s: State) {
        stateFile.writeText(LogJson.encodeToString(s))
    }

    private fun sizeOf(f: File): Long = if (f.isDirectory) f.listFiles().orEmpty().sumOf { sizeOf(it) } else f.length()

    companion object {
        private val DAY_FILE = Regex("""\d{4}-\d{2}-\d{2}\.jsonl""")
        private val LIFECYCLE = setOf("service_start", "service_stop", "crash")
        internal val INTERRUPTED = Outcome("interrupted", reason = "killed")
        const val NOTE_MAX = 500
        const val OUT_MAX = 2000
    }
}

/**
 * 记一次操控：每加一层、一步、一次模型，都整份重写 current.json（做到一半服务没了也留得下）；finish 写进当天的文件。
 * 时间都从 begin 那一刻算（at、各段耗时）。说明最多 500 字、模型的输出最多 2000 字，多的截掉。
 */
class TurnRecorder internal constructor(
    private val log: RunLog,
    val id: String,
    val startMs: Long,
    private val input: Input,
    private val fg: Where?,
    private val test: TestTag?,
    private val about: String?,
) {
    private val route = mutableListOf<Hop>()
    private val steps = mutableListOf<Step>()
    private val models = mutableListOf<ModelCall>()
    private var gate: TurnGate? = null
    var by: String = "none"
        set(value) {
            field = value
            save()
        }
    var skill: String? = null
        set(value) {
            field = value
            save()
        }
    private var finished: Turn? = null

    /** 离开始多少毫秒。 */
    fun elapsed(): Long = log.now() - startMs

    /** 下一步会是第几步（存截图时文件名要用）。 */
    @Synchronized
    fun nextIndex(): Int = steps.size + 1

    @Synchronized
    fun hop(h: Hop) {
        route += h
        save()
    }

    /** 记一次调模型，回它在 models 里的序号（给 step 的 model 用）。 */
    @Synchronized
    fun model(call: ModelCall): Int {
        models += call.copy(out = call.out?.take(RunLog.OUT_MAX))
        save()
        return models.size - 1
    }

    /** 记一步，i 和 at 自动填（at 是现在离开始多少毫秒，也可以自己给）。 */
    @Synchronized
    fun step(
        by: String, act: JsonObject, ok: Boolean, where: Where? = null, target: Target? = null, err: String? = null,
        ms: StepMs? = null, shot: String? = null, model: Int? = null, gate: StepGate? = null, note: String = "",
        at: Long = elapsed(),
    ): Step {
        val s = Step(steps.size + 1, at, by, where, act, target, ok, err, ms, shot, model, gate, note.take(RunLog.NOTE_MAX))
        steps += s
        save()
        return s
    }

    /** 存这一步 L2 看过的截图（JPEG），回文件名；这一次碰了「不记原文的 App」就不存、回 null。step 是这张截图属于第几步。 */
    @Synchronized
    fun shot(step: Int, jpeg: ByteArray): String? = log.saveShot(snapshot(RunLog.INTERRUPTED), step, jpeg)

    @Synchronized
    fun gate(g: TurnGate) {
        gate = g.copy(text = g.text.take(RunLog.NOTE_MAX))
        save()
    }

    /** 做完了：写进当天的文件，回写进去的那条（碰了不记原文的 App 的已经打了码）。ms 不给就只记 total。 */
    @Synchronized
    fun finish(outcome: Outcome, ms: TurnMs = TurnMs(total = elapsed())): Turn {
        check(finished == null) { "这一次已经记过了：$id" }
        val t = snapshot(outcome).copy(ms = ms)
        return log.finish(t, startMs).also { finished = it }
    }

    @Synchronized
    fun snapshot(outcome: Outcome): Turn = Turn(
        id = id, t = log.timeOf(startMs), test = test, ver = currentVer, input = input, fg = fg, route = route.toList(),
        by = by, skill = skill, steps = steps.toList(), models = models.toList(), gate = gate, outcome = outcome, about = about,
    )

    private val currentVer: Ver by lazy { log.verNow() }

    private fun save() {
        if (finished == null) {
            log.journal(snapshot(RunLog.INTERRUPTED))
        }
    }
}
