package com.phonework.grokbot

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.os.SystemClock
import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification
import com.getcapacitor.JSArray
import com.getcapacitor.JSObject
import java.security.MessageDigest

/** Separate opt-in component. Media access never enables message monitoring. */
class ImportantMessages : NotificationListenerService() {
    companion object {
        const val CHANNEL = "zivora_important_messages"
        const val STORE = "zivora_notice_rules"
        fun config(ctx:Context):JSObject {
            val prefs=ctx.getSharedPreferences(STORE,0)
            val nm=ctx.getSystemService(NotificationManager::class.java)
            val pm=ctx.packageManager
            val apps=pm.queryIntentActivities(Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER),0)
                .filter { it.activityInfo.packageName!=ctx.packageName }.distinctBy { it.activityInfo.packageName }
                .sortedBy { it.loadLabel(pm).toString() }
            val list=JSArray()
            for (app in apps) list.put(JSObject().put("id",app.activityInfo.packageName).put("label",app.loadLabel(pm).toString()))
            return JSObject().put("apps",list).put("selected",JSArray(prefs.getStringSet("apps",emptySet()).orEmpty().toList()))
                .put("terms",prefs.getString("terms","截止、改期、取消、变更、紧急、务必、请确认、断网"))
                .put("access",nm.isNotificationListenerAccessGranted(ComponentName(ctx,ImportantMessages::class.java)))
                .put("post",nm.areNotificationsEnabled() && nm.getNotificationChannel(CHANNEL)?.importance!=NotificationManager.IMPORTANCE_NONE)
        }
    }

    private val recent=linkedMapOf<String,Long>()
    override fun onNotificationPosted(sbn:StatusBarNotification) {
        val pkg=sbn.packageName
        if(pkg==packageName || sbn.isOngoing || sbn.notification.flags and Notification.FLAG_GROUP_SUMMARY!=0)return
        val prefs=getSharedPreferences(STORE,0)
        if(!prefs.getStringSet("apps",emptySet()).orEmpty().contains(pkg))return
        val n=sbn.notification
        val extras=n.extras ?: return
        val title=extras.getCharSequence(Notification.EXTRA_TITLE)?.toString().orEmpty()
        val body=(extras.getCharSequence(Notification.EXTRA_BIG_TEXT) ?: extras.getCharSequence(Notification.EXTRA_TEXT))
            ?.toString()?.trim().orEmpty()
        if(body.isEmpty())return
        val text=(title+"\n"+body).take(2000)
        if(Regex("验证码|动态口令|校验码|一次性密码|\\bOTP\\b|verification code",RegexOption.IGNORE_CASE).containsMatchIn(text))return
        val terms=prefs.getString("terms","").orEmpty().split('、',',','，','\n').map { it.trim() }
        if(terms.none { it.isNotEmpty() && text.contains(it,true) })return
        val key=MessageDigest.getInstance("SHA-256").digest(("$pkg\n$text").toByteArray()).joinToString(""){"%02x".format(it)}
        val now=SystemClock.elapsedRealtime()
        recent.entries.removeAll { now-it.value>600_000 }
        if(key in recent)return
        val nm=getSystemService(NotificationManager::class.java)
        if(!nm.areNotificationsEnabled())return
        nm.createNotificationChannel(NotificationChannel(CHANNEL,"重要消息",NotificationManager.IMPORTANCE_HIGH))
        if(nm.getNotificationChannel(CHANNEL).importance==NotificationManager.IMPORTANCE_NONE)return
        val label=runCatching { packageManager.getApplicationLabel(packageManager.getApplicationInfo(pkg,0)).toString() }.getOrDefault(pkg)
        val review=Intent(this,MainActivity::class.java).apply {
            action=Intent.ACTION_SEND
            type="text/plain"
            identifier=key
            addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
            putExtra(Intent.EXTRA_TEXT,"【来自 $label 的通知，仅供核对】\n$text")
        }
        val tap=PendingIntent.getActivity(this,0,review,PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val reminder=Notification.Builder(this,CHANNEL).setSmallIcon(android.R.drawable.ic_dialog_info)
            .setContentTitle("Zivora · 重要消息").setContentText("$label 有一条关注的消息，点开核对")
            .setVisibility(Notification.VISIBILITY_SECRET).setAutoCancel(true).setContentIntent(tap).build()
        if(recent.size>=100)recent.remove(recent.keys.first())
        recent[key]=now
        nm.notify(key,7201,reminder)
    }
}
