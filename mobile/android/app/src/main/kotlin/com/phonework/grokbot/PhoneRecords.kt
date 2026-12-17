package com.phonework.grokbot

import android.content.ContentValues
import android.content.Context
import android.net.Uri
import android.os.Environment
import android.provider.MediaStore
import com.getcapacitor.JSArray
import com.getcapacitor.JSObject
import com.mobileuse.core.l0.L0
import com.mobileuse.core.l0.Plan
import com.mobileuse.core.log.Hop
import com.mobileuse.core.log.Input
import com.mobileuse.core.log.Outcome
import com.mobileuse.v0.ServiceLog
import com.mobileuse.v0.V0Service
import org.json.JSONObject
import java.io.RandomAccessFile

internal class PhoneRecords(private val context: Context) {
    // The model selects a read-only L0 skill by ID. It never supplies an arbitrary Plan.
    // Apps, screen inspection and mutations still use the existing interactive path.
    private val observations=mapOf("storage" to "查询存储空间（字节）", "battery" to "查看电量与充电状态",
        "network" to "核对网络连接", "time" to "读取系统时间", "about" to "查询机型与系统版本")

    fun observe(service: V0Service, metric: String): String {
        val task=observations.getValue(metric)
        val turn=ServiceLog.get(context).log.begin(Input("text",text=task))
        turn.by="l0"
        turn.skill=metric
        turn.hop(Hop("l0","take",skill=metric,kind="tool"))
        val result=runCatching {
            L0.execute(Plan(metric,said=task,by="tool"),service.l0.env(),java.time.ZonedDateTime.now())
        }.getOrNull()
        if (result?.status=="done" && result.checked.isNotBlank()) {
            turn.finish(Outcome("done",reply=result.message,checked=result.checked))
        } else turn.finish(Outcome("failed",reason="device_error",reply="手机没有返回可核验的结果。"))
        return turn.id
    }

    // Read only completed Mobile Use turns. Never expose shots, coordinates, keys, audio,
    // application UI strings, model responses, raw arguments, or records marked private.
    fun recent(): JSArray {
        val out=JSArray()
        for (file in ServiceLog.get(context).log.dayFiles().asReversed().take(7)) {
            val tail=RandomAccessFile(file,"r").use { f ->
                val data=ByteArray(minOf(f.length(),768*1024L).toInt())
                f.seek(f.length()-data.size)
                f.readFully(data)
                String(data,Charsets.UTF_8)
            }
            for (line in tail.lines().asReversed()) {
                if (line.isBlank()) continue
                val row=runCatching { JSONObject(line) }.getOrNull() ?: continue
                if (row.optString("type")!="turn" || !row.isNull("test")) continue
                val result=row.optJSONObject("outcome") ?: continue
                val item=JSObject().put("id",row.getString("id")).put("date",row.optString("t"))
                    .put("state",result.optString("status"))
                if (row.optJSONObject("privacy")?.optBoolean("redacted")==true) {
                    item.put("task","受保护应用中的操作").put("private",true)
                } else {
                    val steps=row.optJSONArray("steps") ?: JSArray()
                    val actions=JSArray()
                    for(i in maxOf(0,steps.length()-6) until steps.length()) {
                        val step=steps.getJSONObject(i)
                        val action=step.optJSONObject("act")
                        val name=action?.optString("op")?.ifBlank { action.optString("cmd").ifBlank { action.optString("action") } }.orEmpty()
                        actions.put(JSObject().put("number",step.optInt("i")).put("ok",step.optBoolean("ok"))
                            .put("op",name.takeIf { it.matches(Regex("[a-zA-Z_]{1,28}")) }.orEmpty()))
                    }
                    val checked=if (result.isNull("checked")) "" else result.optString("checked")
                    val reason=if (result.isNull("reason")) "" else result.optString("reason")
                    item.put("task",row.optJSONObject("input")?.optString("text").orEmpty().take(120))
                        .put("steps",actions).put("by",row.optString("by"))
                        .put("checked",checked.isNotBlank() && (steps.length()>0 ||
                            row.optString("by")=="l0" && row.optString("skill") in observations))
                        .put("detail",listOf(reason,checked).filter { it.isNotBlank() }.joinToString(" · ").take(130))
                }
                out.put(item)
                if (out.length()>=24) return out
            }
        }
        return out
    }

    private val resolver=context.contentResolver
    private val folder=Environment.DIRECTORY_DOWNLOADS+"/Zivora/"
    fun save(title: String, body: String): JSObject {
        val name=title.replace(Regex("""[\\/:*?"<>|\p{Cntrl}]"""),"_").trim(' ','.').take(70).removeSuffix(".txt")
        require(name.isNotEmpty() && body.isNotBlank())
        val values=ContentValues().apply {
            put(MediaStore.MediaColumns.RELATIVE_PATH,folder)
            put(MediaStore.MediaColumns.DISPLAY_NAME,"$name.txt")
            put(MediaStore.MediaColumns.MIME_TYPE,"text/plain")
            put(MediaStore.MediaColumns.IS_PENDING,1)
        }
        val uri=resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI,values) ?: error("未创建文件")
        try {
            resolver.openOutputStream(uri)!!.bufferedWriter().use { it.write(body) }
            values.clear(); values.put(MediaStore.MediaColumns.IS_PENDING,0)
            check(resolver.update(uri,values,null,null)==1)
            val receipt=read(uri)
            check(receipt.getString("body")==body)
            return receipt
        } catch (e: Exception) {
            resolver.delete(uri,null,null)
            throw e
        }
    }

    fun read(uri: Uri): JSObject {
        require(uri.toString().startsWith(MediaStore.Downloads.EXTERNAL_CONTENT_URI.toString()+"/"))
        val fields=arrayOf(MediaStore.MediaColumns.DISPLAY_NAME,MediaStore.MediaColumns.RELATIVE_PATH,
            MediaStore.MediaColumns.OWNER_PACKAGE_NAME,MediaStore.MediaColumns.DATE_MODIFIED)
        val (name,modified)=resolver.query(uri,fields,null,null,null)!!.use {
            check(it.moveToFirst() && it.getString(1)==folder && it.getString(2)==context.packageName)
            it.getString(0) to it.getLong(3)*1000L
        }
        val body=resolver.openInputStream(uri)!!.bufferedReader().use { it.readText() }
        val sha=java.security.MessageDigest.getInstance("SHA-256").digest(body.toByteArray())
        return JSObject().put("uri",uri.toString()).put("path",folder+name).put("body",body)
            .put("modified",modified).put("sha256",sha.joinToString("") { "%02x".format(it) })
    }
}
