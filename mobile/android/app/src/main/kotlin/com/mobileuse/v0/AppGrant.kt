package com.mobileuse.v0

import com.phonework.adapter.MobileUseV0CommandBus
import com.phonework.l2.L2ApiConfig

/** One interactive run, with an app picked in Android. No launcher inventory or
 * earlier mobile tasks are input to this planner. Never fall back to another app. */
internal class AppGrant(val app: Triple<String,String,String>, val provider: () -> L2ApiConfig) {
    class LeftApp(val reason:String="页面已切换，手机操作已暂停。") : RuntimeException()

    fun limit(bus: MobileUseV0CommandBus): MobileUseV0CommandBus {
        // Preserve an existing result or partially filled form when continuing in the same app.
        val before=bus.req("current")
        if (before["package"]!=app.second || before["active_package"]!=app.second) {
            val opened=bus.req("open",mapOf("component" to app.third,
                "settle" to mapOf("how" to "events","min_ms" to 120,"quiet_ms" to 150,"timeout_ms" to 800)))
            if (opened["ok"]!=true) throw LeftApp()
        }
        // Cold starts can leave the previous window active for several event cycles.
        val start=android.os.SystemClock.elapsedRealtime()
        var deadline=start+3500
        while (true) {
            val current=bus.req("current")
            if(current["package"]==app.second && current["active_package"]==app.second)break
            // OEM launch dialogs can outlive a cold start. Only wait, never
            // read the dialog contents or answer a system permission here.
            if(current["active_package"] in setOf("com.miui.securitycenter","com.android.permissioncontroller","com.google.android.permissioncontroller"))
                deadline=start+30000
            if(android.os.SystemClock.elapsedRealtime()>=deadline)throw LeftApp()
            Thread.sleep(100)
        }
        return object: MobileUseV0CommandBus by bus {
            override fun apps()=listOf(app)

            override fun search(pkg: String, query: String): Boolean {
                if (pkg != app.second) throw LeftApp()
                checkWindow()
                return bus.search(pkg, query)
            }

            private fun checkWindow():Map<String,Any?> {
                val startWait=android.os.SystemClock.elapsedRealtime()
                val until=startWait+3000
                var refreshed=false
                var samples=0
                while (true) {
                    val current=bus.req("current")
                    samples++
                    val active=current["active_package"] as? String
                    if(current["package"]==app.second && active==app.second){
                        if(refreshed)android.util.Log.i("ZivoraWindow","Recovered after $samples samples in ${android.os.SystemClock.elapsedRealtime()-startWait}ms")
                        return current
                    }
                    if(!active.isNullOrEmpty() && active!=app.second)throw LeftApp()
                    // A page transition can briefly expose no root. Never send a
                    // command until both package checks agree again.
                    val now=android.os.SystemClock.elapsedRealtime()
                    // A single binder call can itself take the whole timeout.
                    // Re-read after cache invalidation, even in that case.
                    if(refreshed && now>=until && samples>=2) {
                        android.util.Log.w("ZivoraWindow","No stable root, samples=$samples missing=${active.isNullOrEmpty()} ownerMatches=${current["package"]==app.second}")
                        throw LeftApp("页面切换时没能读到结果。")
                    }
                    if(!refreshed && now-startWait>=200) {
                        refreshed=true
                        if(android.os.Build.VERSION.SDK_INT>=33) V0Service.instance?.clearCache()
                    }
                    Thread.sleep(if(refreshed)120 else 50)
                }
            }

            override fun req(cmd:String,args:Map<String,Any?>):Map<String,Any?> {
                // Event settling observes only the clock. Let the previous action
                // finish its transition before sampling or interacting again.
                if(cmd=="settle" && args["how"]=="events")return bus.req(cmd,args)
                val current=checkWindow()
                when(cmd) {
                    "current" -> return current
                    "open" -> if(args["component"]!=app.third) throw LeftApp()
                    "global" -> if(args["name"]!="back") throw LeftApp()
                    "find","settle","click","tap","scroll","swipe","type" -> Unit
                    else -> throw LeftApp()
                }
                val out=bus.req(cmd,args)
                if(cmd=="find") {
                    checkWindow()
                    val nodes=out["nodes"] as? List<*> ?: throw LeftApp()
                    if(nodes.any { (it as? Map<*,*>)?.get("password")==true }) throw LeftApp("遇到密码输入框，请你接手。")
                }
                return out
            }
        }
    }
}
