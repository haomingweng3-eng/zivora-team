package com.mobileuse.v0

import android.util.Log
import org.json.JSONObject
import java.io.BufferedReader
import java.io.BufferedWriter
import java.io.Closeable
import java.io.IOException
import java.io.InputStreamReader
import java.io.OutputStreamWriter
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.nio.charset.StandardCharsets

/**
 * 在手机本机 127.0.0.1 上收电脑经 adb 端口转发（adb forward tcp:8765 tcp:8765）发来的命令：一行一个 JSON，回一行 JSON。
 * 只接本机的连接；每条命令要带口令（token，服务启动时随机生成，存在 App 自己的目录里，电脑用 adb 的 run-as 读），
 * 免得手机上别的 App 连这个端口、借我们的无障碍服务读屏或者点按。一次只服务一个连接。
 * 服务被停掉时（uiautomator 连上来、用户关掉服务）连当前的连接一起关掉：问答 87 查出旧连接会挂在停掉的服务上，
 * 读出来是空树，电脑那边还以为连着；关掉以后电脑那边马上读到断开，重新读口令、重连。
 */
internal class CommandServer(private val service: V0Service, private val port: Int) :
    Thread(null, null, "v0-server", 8L shl 20) {   // 8MB 的栈（0.4 起读树不递归了，留着不碍事）

    @Volatile
    private var running = true

    @Volatile
    private var server: ServerSocket? = null

    @Volatile
    private var current: Socket? = null

    override fun run() {
        try {
            ServerSocket(port, 4, InetAddress.getByName("127.0.0.1")).use { ss ->
                server = ss
                Log.i(TAG, "listening on 127.0.0.1:$port")
                accept(ss)
            }
        } catch (e: IOException) {
            Log.e(TAG, "server: $e")
        }
    }

    /** 一个接一个地服务连接，停下（shutdown）时回来。 */
    private fun accept(ss: ServerSocket) {
        while (running) {
            try {
                ss.accept().use { s ->
                    current = s
                    serve(s)
                }
            } catch (e: IOException) {
                if (!running) {
                    return
                }
                Log.w(TAG, "connection: $e")
            } finally {
                current = null
            }
        }
    }

    private fun serve(s: Socket) {
        val input = BufferedReader(InputStreamReader(s.getInputStream(), StandardCharsets.UTF_8))
        val out = BufferedWriter(OutputStreamWriter(s.getOutputStream(), StandardCharsets.UTF_8))
        while (true) {
            val line = input.readLine() ?: break
            var reply: JSONObject? = try {
                service.command(JSONObject(line))
            } catch (e: Throwable) {   // 0.5：命令里出了任何错（包括 Error）都只回错误，不让这个线程死掉、把整个服务带崩
                JSONObject().also {
                    try {
                        it.put("ok", false).put("error", e.toString())
                    } catch (ignored: Exception) {
                        // JSONObject.put 只在键是 null 时出错
                    }
                }
            }
            val text = try {
                reply.toString()
            } catch (e: Throwable) {   // 0.5.1（问答 155）：回复太大拼不出来（OutOfMemoryError），只回一个错误，不让服务崩
                reply = null
                "{\"ok\":false,\"error\":" + JSONObject.quote("回复拼不出来：$e") + "}"
            }
            out.write(text)
            out.write('\n'.code)
            out.flush()
        }
    }

    /** 停下：不再接新连接，当前的连接也关掉（电脑那边读到断开就会重连）。 */
    fun shutdown() {
        running = false
        close(current)
        close(server)
    }

    private companion object {
        const val TAG = "MobileUseV0"

        fun close(c: Closeable?) {
            if (c != null) {
                try {
                    c.close()
                } catch (ignored: IOException) {
                    // 正在关
                }
            }
        }
    }
}
