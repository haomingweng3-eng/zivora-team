package com.phonework.grokbot

import android.content.Context
import android.net.Uri
import android.os.SystemClock
import com.getcapacitor.JSObject
import java.io.File
import java.security.DigestInputStream
import java.security.MessageDigest

/** The model's own chat template and tool parser are used for every generation. */
internal class PocketModel(private val context: Context) {
    private val file = File(context.filesDir, "assistant.gguf")
    private val bundled = runCatching {
        context.assets.openFd("assistant.gguf").use { it.startOffset to it.length }
    }.getOrNull()
    private data class Weights(val name: String, val hash: String)
    private val supported = mapOf(
        1561318368L to Weights("MiniCPM5 2B","ec2d5801640099e97d8d7e8003ad4d81f336e757811f03a26173dddf386602fd"),
        2740937888L to Weights("Qwen3.5 4B","00fe7986ff5f6b463e62455821146049db6f9313603938a70800d1fb69ef11a4"),
        1099627808L to Weights("LFM3 1.7B","3793e1e6e2266919d6e015287221b41100175a98eddaba92e111aed3b05c93c4"),
        1280835840L to Weights("Qwen3.5 2B","aaf42c8b7c3cab2bf3d69c355048d4a0ee9973d48f16c731c0520ee914699223"),
        532517120L to Weights("Qwen3.5 0.8B","bd258782e35f7f458f8aced1adc053e6e92e89bc735ba3be89d38a06121dc517")
    )
    @Volatile private var loaded = false
    private external fun generate(libs: ByteArray, path: ByteArray, offset: Long, request: ByteArray, limit: Int): ByteArray
    private external fun release()
    private external fun cancel()
    fun stop() { if (loaded) cancel() }

    fun status(): JSObject {
        val size = if (file.isFile) file.length() else bundled?.second
        return JSObject().put("name", supported[size]?.name.orEmpty()).put("bundled", bundled != null)
            .put("standalone", context.packageName.endsWith(".zivora"))
    }

    fun install(uri: Uri) {
        val temp = File(context.filesDir, "assistant.part")
        try {
            val hash = MessageDigest.getInstance("SHA-256")
            DigestInputStream(requireNotNull(context.contentResolver.openInputStream(uri)), hash).use { input ->
                temp.outputStream().use { output ->
                    val buffer = ByteArray(256 * 1024)
                    var size = 0L
                    val max = supported.keys.max()
                    while (true) {
                        val n = input.read(buffer)
                        if (n < 0) break
                        size += n
                        require(size <= max) { "请选择配套的 Q4_K_M 模型" }
                        output.write(buffer, 0, n)
                    }
                }
            }
            val sha = hash.digest().joinToString("") { "%02x".format(it) }
            require(sha == supported[temp.length()]?.hash) { "模型校验失败，请使用支持的 GGUF 版本" }
            unload()
            check(temp.renameTo(file)) { "模型未保存" }
        } finally { temp.delete() }
    }

    fun ask(request: String, limit: Int): JSObject {
        val offset = if (file.isFile) 0L else bundled?.first ?: error("请先导入手机模型")
        val path = if (offset > 0L) context.applicationInfo.sourceDir else file.absolutePath
        val start = SystemClock.elapsedRealtime()
        if (!loaded) {
            System.loadLibrary("pocket")
            loaded = true
        }
        val output = generate(context.applicationInfo.nativeLibraryDir.toByteArray(),
            path.toByteArray(), offset, request.toByteArray(), limit.coerceIn(1, 640))
        val message=JSObject(String(output, Charsets.UTF_8))
        val text=message.optString("content").trimStart()
        if (text.startsWith("<think>")) message.put("content", text.substringAfter("</think>","").trimStart())
        return status().put("message", message)
            .put("ms", SystemClock.elapsedRealtime() - start)
    }

    fun unload() {
        if (loaded) release()
        loaded = false
    }
}
