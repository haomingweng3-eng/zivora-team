package com.mobileuse.v0

import android.content.Context
import android.content.Intent

/**
 * 手机上所有能从桌面打开的 App：名字（桌面上显示的那个）、包名、入口。
 * 问答 89：实验端给模型的「手机上装着的 App」只列手写名单上的约 40 个，名单外的（比如录音机）open_app 打不开，
 * 还会告诉模型「没装」。有了这张真实的清单，名单就用不着了。同一个包有几个桌面入口的（ColorOS 的电话和联系人）各占一行。
 */
internal object Apps {
    /** 每行是 {名字, 包名, 入口的类名}。名字去掉两头的空白和控制字符（和 Java 的 trim 一样：码位不大于空格的）。 */
    @Suppress("DEPRECATION")
    fun launcher(ctx: Context): List<Array<String>> {
        val pm = ctx.packageManager
        val main = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
        return pm.queryIntentActivities(main, 0).map { r ->
            val label: CharSequence? = r.loadLabel(pm)
            arrayOf(label?.toString()?.trim { it <= ' ' } ?: "", r.activityInfo.packageName, r.activityInfo.name)
        }
    }
}
