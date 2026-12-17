package com.mobileuse.core.data

import com.mobileuse.core.log.LogJson
import com.mobileuse.core.log.PrivateApps
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import java.io.File

/**
 * 推到手机上的数据文件（问答 174；项目计划第二节第 24、26 条：数据文件推过去不用重装就生效）。
 * 电脑上 experiments/v0/push_data.py 把 agent/l0data 的 YAML 照 Python 的读法原样转成 JSON（目录结构不变，扩展名换成 .json），
 * 再加两个文件：version（版本号：所有 JSON 内容的哈希的前 7 位）、manifest.json（版本、什么时候转的、git 提交、每个文件的哈希）。
 * 手机上整个目录一次换掉（files/data），这里只读。没推过时 version 是 none。
 */
class DataDir(val root: File) {
    @Serializable
    data class Manifest(
        val version: String,
        val built: String? = null,
        val git: String? = null,
        val files: Map<String, String> = emptyMap(),
    )

    fun version(): String = runCatching { File(root, "version").readText().trim() }.getOrNull()?.ifEmpty { null } ?: NONE

    fun manifest(): Manifest? = runCatching { LogJson.decodeFromString<Manifest>(File(root, "manifest.json").readText()) }.getOrNull()

    /** 一个数据文件（相对 root 的路径，比如 "phrases.json"、"pages/com.xs.fm.json"），没有回 null。 */
    fun json(path: String): JsonElement? {
        val f = File(root, path)
        return if (f.exists()) LogJson.parseToJsonElement(f.readText()) else null
    }

    /** 不记原文的 App（privacy.json：{"apps": [{"pkg", "name"}]}）；没推过、读不了回 null（调用的地方用底线清单）。 */
    fun privacy(): PrivateApps? = runCatching {
        val apps = json("privacy.json")!!.jsonObject["apps"]!!.jsonArray.associate {
            val o = it.jsonObject
            o["pkg"]!!.jsonPrimitive.content to o["name"]!!.jsonPrimitive.content
        }
        PrivateApps(apps)
    }.getOrNull()

    companion object {
        const val NONE = "none"

        /** 两份清单比，哪些文件变了（加了、改了、删了），按路径排。 */
        fun changed(old: Manifest?, new: Manifest?): List<String> {
            val a = old?.files.orEmpty()
            val b = new?.files.orEmpty()
            return (a.keys + b.keys).filter { a[it] != b[it] }.sorted()
        }
    }
}
