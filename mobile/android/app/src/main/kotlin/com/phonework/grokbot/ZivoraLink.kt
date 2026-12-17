package com.phonework.grokbot

import android.content.Context
import android.net.Uri
import com.getcapacitor.JSObject
import com.phonework.grokbot.phone.PhoneWorkPrefs
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest

/** Same chats, pending requests, pages, and deliverables as the desktop client.
 * Auth stays in Android Keystore-backed settings. No API key crosses the WebView. */
internal class ZivoraLink(private val context: Context) {
    private val prefs = context.getSharedPreferences("phonework_companion",0)
    private val local = "http://127.0.0.1:18876"
    private var host = prefs.getString("host","").orEmpty()
    private var token = PhoneWorkPrefs.readSecret(prefs,"zivora_session")
    private val installation by lazy {
        PhoneWorkPrefs.readSecret(prefs,"installation").ifEmpty {
            java.util.UUID.randomUUID().toString().also { PhoneWorkPrefs.putSecret(prefs,"installation",it) }
        }
    }

    private fun request(path:String, body:JSONObject?=null, origin:String=host, auth:String=token):JSObject {
        val conn=URL("$origin/api/$path").openConnection() as HttpURLConnection
        conn.connectTimeout=4500
        conn.readTimeout=if(path.endsWith("/android-step")||path=="memory/phone-suggestions"||body?.has("attachments")==true)45000 else 18000
        conn.instanceFollowRedirects=false
        try {
            if (auth.isNotBlank()) {
                conn.setRequestProperty("Authorization","Bearer $auth")
                conn.setRequestProperty("X-Zivora-Phone",installation)
            }
            if (body!=null) {
                conn.requestMethod="POST"
                conn.setRequestProperty("Content-Type","application/json")
                conn.doOutput=true
                conn.outputStream.use { it.write(body.toString().toByteArray()) }
            }
            when(val status=conn.responseCode) {
                401 -> error("连接已过期，请用电脑上的新配对码重新连接。")
                403 -> error(if (path=="wireless-pair" || path=="auth/handset-claim") "配对码已失效或输入有误，请在电脑上重新生成。" else "请在原来绑定的手机和账号上继续。")
                429 -> error("尝试次数较多，请稍后重试。")
                409 -> error("任务已更新，请刷新。")
                422 -> error(if (path=="memory/phone-suggestions") "请移除凭据或缩短所选材料。" else "请核对提交的内容。")
                !in 200..299 -> error("Zivora 请求未完成 · HTTP $status")
            }
            return JSObject(conn.inputStream.bufferedReader().use { it.readText() })
        } finally { conn.disconnect() }
    }

    fun upload(uri:Uri, displayName:String):JSObject {
        check(token.isNotBlank()) { "请先连接 Zivora。" }
        val name=displayName.substringAfterLast('/').replace(Regex("[\\x00-\\x1f\"\\\\]"),"_").take(140).ifBlank { "share" }
        val boundary="zivora-"+java.util.UUID.randomUUID()
        val digest=MessageDigest.getInstance("SHA-256")
        val conn=URL("$host/api/uploads").openConnection() as HttpURLConnection
        try {
            conn.connectTimeout=5000
            conn.readTimeout=45000
            conn.instanceFollowRedirects=false
            conn.requestMethod="POST"
            conn.setRequestProperty("Authorization","Bearer $token")
            conn.setRequestProperty("X-Zivora-Phone",installation)
            conn.setRequestProperty("Content-Type","multipart/form-data; boundary=$boundary")
            conn.doOutput=true
            conn.setChunkedStreamingMode(65536)
            var size=0L
            context.contentResolver.openInputStream(uri)!!.use { input ->
                conn.outputStream.buffered().use { out ->
                    out.write(("--$boundary\r\nContent-Disposition: form-data; name=\"file\"; filename=\"$name\"\r\n"+
                        "Content-Type: application/octet-stream\r\n\r\n").toByteArray())
                    val buf=ByteArray(65536)
                    while (true) {
                        val n=input.read(buf)
                        if (n<0) break
                        size+=n
                        require(size<=20L*1024*1024) { "单个附件最多 20 MB。" }
                        digest.update(buf,0,n)
                        out.write(buf,0,n)
                    }
                    out.write("\r\n--$boundary--\r\n".toByteArray())
                }
            }
            check(conn.responseCode in 200..299) { "附件未成功上传，请检查文件或连接。" }
            val saved=JSObject(conn.inputStream.bufferedReader().use { it.readText() })
            check(saved.getLong("size")==size && saved.getString("sha256")==digest.digest().joinToString(""){"%02x".format(it)}) {
                "附件内容不一致，未交办。"
            }
            return saved
        } finally { conn.disconnect() }
    }

    fun renderer(): Triple<String,String,String>? =
        if(token.isBlank())null else Triple(host,token,installation)

    fun reminders() = request("handset/reminders")

    private val automaticFile get() = java.io.File(context.noBackupFilesDir, "auto_app_tasks")
    val automaticApps get() = token.isNotEmpty() && automaticFile.exists()

    fun info() = JSObject().put("host",host).put("connected",token.isNotEmpty())
        .put("name",prefs.getString("name",""))
        .put("account",prefs.getString("account",""))
        .put("direct",directKey().isNotBlank()).put("automaticApps",automaticApps)

    private fun directKey():String {
        PhoneWorkPrefs.readSecret(prefs,"phone_deepseek").takeIf { it.isNotBlank() }?.let { return it }
        val config=PhoneWorkPrefs.loadL2Config(context)
        return if (config.baseUrl.trimEnd('/') in setOf("https://api.deepseek.com","https://api.deepseek.com/v1"))
            config.apiKey else ""
    }

    fun setPhoneKey(value:String) {
        PhoneWorkPrefs.putSecret(prefs,"phone_deepseek",value.trim())
    }

    fun appProvider(chat:String?,step:String?):com.phonework.l2.L2ApiConfig {
        if(!chat.isNullOrEmpty() && !step.isNullOrEmpty()) {
            val valid=Regex("[a-zA-Z0-9_-]{1,128}")
            require(valid.matches(chat)&&valid.matches(step))
            return com.phonework.l2.L2ApiConfig(model="deepseek-flash", relay={ payload ->
                request("chats/$chat/requests/$step/android-step",JSONObject(payload)).toString()
            })
        }
        return com.phonework.l2.L2ApiConfig(model="deepseek-flash",apiKey=directKey())
    }

    // DeepSeek expects the original assistant envelope after a tool call. Keep it in
    // memory for this exchange only. Neither the journal nor the WebView needs it.
    private val pendingCalls=HashMap<String,JSONObject>()
    private var exchange=""

    fun deepSeek(body:JSONObject):JSObject {
        val key=directKey()
        check(key.isNotBlank()) { "请先在手机设置里配置 DeepSeek 官方接口。" }
        val active=body.getString("exchange")
        if (exchange!=active) { pendingCalls.clear(); exchange=active }
        val messages=body.getJSONArray("messages")
        for (i in 0 until messages.length()) {
            val message=messages.getJSONObject(i)
            val id=message.optJSONArray("tool_calls")?.optJSONObject(0)?.optString("id") ?: continue
            pendingCalls[id]?.let { messages.put(i,it) }
        }
        val conn=URL("https://api.deepseek.com/chat/completions").openConnection() as HttpURLConnection
        try {
            conn.connectTimeout=10000; conn.readTimeout=60000; conn.instanceFollowRedirects=false
            conn.setRequestProperty("Authorization","Bearer $key")
            conn.setRequestProperty("Content-Type","application/json")
            conn.doOutput=true; conn.requestMethod="POST"
            val json=JSONObject().put("model","deepseek-flash").put("messages",messages)
                .put("max_tokens",4096).put("reasoning_effort","low")
                .put("thinking",JSONObject().put("type","enabled"))
            val tools=body.optJSONArray("tools")
            if (tools!=null && tools.length()>0) json.put("tools",tools)
            conn.outputStream.use { it.write(json.toString().toByteArray()) }
            check(conn.responseCode in 200..299) { "DeepSeek 未完成请求 · HTTP "+conn.responseCode }
            val answer=JSONObject(conn.inputStream.bufferedReader().use { it.readText() })
            val message=answer.getJSONArray("choices").getJSONObject(0).getJSONObject("message")
            val calls=message.optJSONArray("tool_calls")
            val id=calls?.optJSONObject(0)?.optString("id")
            if (!id.isNullOrBlank()) pendingCalls[id]=message else pendingCalls.clear()
            val visible=JSObject().put("role","assistant").put("content",message.opt("content"))
            if (calls!=null) visible.put("tool_calls",calls)
            return JSObject().put("name","DeepSeek Flash").put("message",visible)
        } finally { conn.disconnect() }
    }

    fun invoke(data:JSObject):JSObject {
        fun id(key:String):String = data.getString(key)!!.also { require(Regex("[a-zA-Z0-9_-]{1,128}").matches(it)) }
        val op=data.getString("op")
        if (op=="info") return info()
        if (op=="automatic_apps") {
            require(token.isNotEmpty())
            if (data.getBoolean("enabled")) automaticFile.createNewFile() else automaticFile.delete()
            return info()
        }
        if (op=="connect") {
            val url=data.optString("host").trim().trimEnd('/').ifEmpty { local }
            val usb=url==local
            require(usb || Regex("https://[A-Za-z0-9.-]+(:[0-9]{1,5})?").matches(url)) { "请使用 Zivora 的 HTTPS 服务地址。" }
            val code=data.optString("pairCode").trim()
            val result=if (code.isNotEmpty()) {
                require(code.matches(Regex("[0-9]{9}"))){"请输入电脑上显示的九位配对码"}
                try {
                    request(if (usb) "auth/handset-claim" else "wireless-pair",JSONObject().put("code",code),url,"")
                } catch (e:javax.net.ssl.SSLException) {
                    error("无法确认电脑身份。请核对启动窗口中的地址，并使用这台电脑生成的安装包。")
                } catch (e:java.io.IOException) {
                    error(if (usb) "请检查 USB 连接和电脑端服务。" else "手机连不到电脑。请检查地址和端口，或换到允许设备互访的网络。")
                }
            } else if (usb) request("auth/demo",JSONObject(),url,"")
                else request("auth/login",JSONObject().put("email",data.getString("email")).put("password",data.getString("password")),url,"")
            if (token.isNotEmpty()) runCatching { request("auth/logout",JSONObject()) }
            ReminderJob.clear(context)
            token=result.getString("token")!!
            host=url
            automaticFile.delete()
            PhoneWorkPrefs.putSecret(prefs,"zivora_session",token)
            val user=result.getJSONObject("user")
            prefs.edit().putString("host",url).putString("name",user.optString("name"))
                .putString("account",user.getString("id")+"@"+user.getString("created_at")).apply()
            return info()
        }
        if (op=="disconnect") {
            if (token.isNotEmpty()) runCatching { request("auth/logout",JSONObject()) }
            automaticFile.delete()
            token=""; host=""
            ReminderJob.clear(context)
            PhoneWorkPrefs.putSecret(prefs,"zivora_session","")
            prefs.edit().remove("host").remove("name").remove("account").apply()
            return info()
        }
        check(token.isNotEmpty()) { "请先连接 Zivora。" }
        return when (op) {
            "sources" -> request("memory/phone-sources"+if(data.has("bot"))"?bot_id="+id("bot") else "")
            "suggest" -> request("memory/phone-suggestions",JSONObject().put("text",data.getString("text")))
            "tasks" -> request("chats?phone_only=true&include_desktop=true")
            "inbox" -> request("chats?phone_only=true&include_desktop=true&compact=true")
            "attach" -> request("chats/"+id("chat")+"/phone?cloud="+data.optBoolean("cloud"),JSONObject())
            "new" -> request("chats",JSONObject().put("phone",true).put("phone_cloud",data.optBoolean("cloud"))
                .apply { if(!data.isNull("partner"))put("bot_id",id("partner")) }
                .put("phone_task_id",id("task")).put("title",data.getString("title")))
            "history" -> request("chats/"+id("chat")+"/messages")
            "status" -> request("chats/"+id("chat")+"/status")
            "send" -> request("chats/"+id("chat")+"/messages",JSONObject().put("text",data.getString("text"))
                .put("delegate_cloud",data.optBoolean("delegateCloud"))
                .put("attachments",data.optJSONArray("attachments"))
                .put("client_message_id",id("step")).apply { if(data.has("task"))put("phone_task_id",id("task")) })
            "answer" -> request("chats/"+id("chat")+"/requests/"+id("request"),JSONObject()
                .put("revision",data.optString("revision")).put("value",data.getJSONObject("value")))
            "stop" -> request("chats/"+id("chat")+"/stop",JSONObject())
            "document" -> request("documents/"+id("id"))
            "page" -> request("pages/"+id("id"))
            else -> error("未知协作操作")
        }
    }

    fun saveVerified(id:String,dest:Uri){
        val config=downloadOptions(id,"file","application/octet-stream")
        val conn=URL(config.getString("url")).openConnection() as HttpURLConnection
        val tmp=java.io.File.createTempFile("verified-",null,context.cacheDir)
        try{
            conn.connectTimeout=6000
            conn.readTimeout=45000
            conn.instanceFollowRedirects=false
            conn.setRequestProperty("Authorization","Bearer $token")
            check(conn.responseCode==200)
            val hash=MessageDigest.getInstance("SHA-256")
            java.security.DigestInputStream(conn.inputStream,hash).use{src->tmp.outputStream().use{src.copyTo(it)}}
            check(hash.digest().joinToString(""){"%02x".format(it)}==conn.getHeaderField("X-Zivora-SHA256"))
            tmp.inputStream().use{src->checkNotNull(context.contentResolver.openOutputStream(dest,"wt")).use{src.copyTo(it)}}
        }finally{conn.disconnect();tmp.delete()}
    }

    fun downloadOptions(id:String,name:String,mime:String):JSObject {
        check(token.isNotBlank() && Regex("[a-zA-Z0-9_-]{1,128}").matches(id))
        return JSObject().put("url","$host/api/uploads/$id?verify=true").put("filename",name)
            .put("mimeType",mime).put("authToken",token).put("verifyZivora",true)
    }
}
