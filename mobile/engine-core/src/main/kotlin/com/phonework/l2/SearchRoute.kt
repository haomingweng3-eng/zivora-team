package com.phonework.l2

import com.mobileuse.core.l0.Skills

/** Only public search. Never accept a URI, extra, or destination component from the model here. */
object SearchRoute {
    fun intent(pkg: String, query: String): Map<String, String>? {
        if (query.isBlank() || query.length > 160 || query.any { it.isISOControl() }) return null
        val keyword = Skills.quote(query)
        val uri = when (pkg) {
            "com.autonavi.minimap" -> "androidamap://poi?sourceApplication=zivora&keywords=$keyword&dev=0"
            "tv.danmaku.bili" -> "bilibili://search?keyword=$keyword"
            else -> return null
        }
        return mapOf("action" to "android.intent.action.VIEW", "pkg" to pkg, "data" to uri)
    }
}
