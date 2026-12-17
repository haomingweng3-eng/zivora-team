package com.mobileuse.v0

import android.app.NotificationManager
import android.content.ComponentName
import android.content.Context
import android.service.notification.NotificationListenerService

/**
 * 「通知使用权」（10/26 你给了，问答 174、176）：系统只把正在放的音视频（媒体会话）告诉有这个权限的 App。
 * 这个服务什么也不做：不读通知、不存通知、不进日志，只为拿到读媒体会话的资格（Sys.mediaSessions）。
 * 开：设置 → 应用 → 特殊应用权限 → 通知使用权 → mobile use V0（设置页上有按钮直接打开那一页）。
 */
class MediaListener : NotificationListenerService() {
    companion object {
        fun component(ctx: Context) = ComponentName(ctx, MediaListener::class.java)

        fun granted(ctx: Context): Boolean =
            ctx.getSystemService(NotificationManager::class.java)?.isNotificationListenerAccessGranted(component(ctx)) == true
    }
}
