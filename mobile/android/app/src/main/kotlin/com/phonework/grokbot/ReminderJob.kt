package com.phonework.grokbot

import android.app.*
import android.app.job.*
import android.content.*
import android.net.Uri
import java.security.MessageDigest
import java.util.concurrent.Executors

/** Pull only confirmed reminders. No credentials, content or chat names in scheduled jobs. */
class ReminderJob : JobService() {
    companion object {
        private const val PERIODIC = 7610
        private const val DEADLINE = 7611
        private const val CHANNEL = "zivora_reminders"
        private val worker = Executors.newSingleThreadExecutor()
        private fun state(c: Context) = c.getSharedPreferences("zivora_reminder_receipts", 0)
        private fun digest(s: String) = MessageDigest.getInstance("SHA-256")
            .digest(s.toByteArray()).take(16).joinToString("") { "%02x".format(it) }
        private fun account(c: Context) = ZivoraLink(c).renderer()?.let { digest(it.first + "|" + it.second) }
        private fun builder(c: Context, id: Int) =
            JobInfo.Builder(id, ComponentName(c, ReminderJob::class.java))
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)

        fun clear(c: Context) {
            val jobs = c.getSystemService(JobScheduler::class.java)
            jobs.cancel(PERIODIC)
            jobs.cancel(DEADLINE)
            val nm = c.getSystemService(NotificationManager::class.java)
            nm.activeNotifications.filter { it.id == PERIODIC }.forEach { nm.cancel(it.tag, it.id) }
            state(c).edit().clear().apply()
        }

        fun refresh(context: Context) {
            val c = context.applicationContext
            worker.execute { runCatching { sync(c) } }
        }

        fun enabled(c: Context): Boolean {
            val nm = c.getSystemService(NotificationManager::class.java)
            return nm.areNotificationsEnabled() &&
                nm.getNotificationChannel(CHANNEL)?.importance != NotificationManager.IMPORTANCE_NONE
        }

        fun settings(c: Context): Intent {
            val nm = c.getSystemService(NotificationManager::class.java)
            return if (nm.areNotificationsEnabled() && nm.getNotificationChannel(CHANNEL) != null)
                Intent(android.provider.Settings.ACTION_CHANNEL_NOTIFICATION_SETTINGS)
                    .putExtra(android.provider.Settings.EXTRA_CHANNEL_ID, CHANNEL)
                    .putExtra(android.provider.Settings.EXTRA_APP_PACKAGE, c.packageName)
            else Intent(android.provider.Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                .putExtra(android.provider.Settings.EXTRA_APP_PACKAGE, c.packageName)
        }

        private fun sync(c: Context) {
            val nm = c.getSystemService(NotificationManager::class.java)
            val scope = account(c)
            if (scope == null || !enabled(c)) {
                clear(c)
                return
            }
            val jobs = c.getSystemService(JobScheduler::class.java)
            if (jobs.getPendingJob(PERIODIC) == null)
                jobs.schedule(builder(c, PERIODIC).setPeriodic(15 * 60_000L).build())
            val prefs = state(c)
            if (!prefs.contains("since")) prefs.edit().putLong("since", System.currentTimeMillis()).apply()
            val response = ZivoraLink(c).reminders()
            if (account(c) != scope) return
            val items = response.getJSONArray("items")
            val delay = response.optDouble("wake_in", -1.0)
            if (delay > 0) {
                val wait = (delay * 1000).toLong()
                jobs.schedule(builder(c, DEADLINE).setMinimumLatency(wait).setOverrideDeadline(wait + 10_000L).build())
            } else jobs.cancel(DEADLINE)
            val since = prefs.getLong("since", Long.MAX_VALUE)
            val now = System.currentTimeMillis()
            for ((k,v) in prefs.all) if (k != "since" && v is Long && v < now - 172800000L)
                prefs.edit().remove(k).apply()
            for (i in items.length()-1 downTo 0) {
                val row = items.getJSONObject(i)
                if (row.getDouble("ended_at") * 1000 < since) continue
                val tag = digest(scope + row.getString("id"))
                if (prefs.contains(tag)) continue
                val chat = row.getString("chat_id")
                if (!chat.matches(Regex("ses_[A-Za-z0-9_-]{1,128}"))) continue
                val channel = NotificationChannel(CHANNEL, "日程提醒", NotificationManager.IMPORTANCE_HIGH).apply {
                    lockscreenVisibility = Notification.VISIBILITY_PUBLIC
                    enableVibration(true)
                }
                nm.createNotificationChannel(channel)
                val tap = Intent(c, DesktopActivity::class.java)
                    .setData(Uri.fromParts("zivora-reminder",tag,null))
                    .putExtra("from_assist", chat).putExtra("reminder_scope",scope)
                val pi = PendingIntent.getActivity(c,0,tap,PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
                val body = row.getString("body").take(300)
                val note = Notification.Builder(c,CHANNEL)
                    .setSmallIcon(android.R.drawable.ic_popup_reminder)
                    .setContentTitle("Zivora · 日程提醒").setContentText(body)
                    .setStyle(Notification.BigTextStyle().bigText(body))
                    .setVisibility(Notification.VISIBILITY_PUBLIC).setCategory(Notification.CATEGORY_REMINDER)
                    .setAutoCancel(true).setOnlyAlertOnce(true).setContentIntent(pi).build()
                if (scope != account(c)) return
                nm.notify(tag, PERIODIC, note)
                prefs.edit().putLong(tag, now).commit()
            }
        }
        fun target(c: Context, intent: Intent): String? {
            val scope = intent.getStringExtra("reminder_scope")
            if (scope != null && scope != account(c)) return null
            return intent.getStringExtra("from_assist")
        }
    }

    override fun onStartJob(params: JobParameters): Boolean {
        worker.execute {
            val failed = runCatching { sync(applicationContext) }.isFailure
            jobFinished(params, failed)
        }
        return true
    }

    override fun onStopJob(params: JobParameters) = true
}
