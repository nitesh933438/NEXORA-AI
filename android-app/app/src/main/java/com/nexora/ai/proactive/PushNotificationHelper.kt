package com.nexora.ai.proactive

import android.Manifest
import android.annotation.SuppressLint
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import com.nexora.ai.MainActivity
import com.nexora.ai.R

object PushNotificationHelper {
    const val CHANNEL_ALERTS_ID = "nexora_companion_alerts"
    const val CHANNEL_MIC_ID = "nexora_voice_mic"

    fun ensureNotificationChannels(context: Context) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val nm = context.getSystemService(Context.NOTIFICATION_SERVICE) as? NotificationManager ?: return

        val alertsChannel = NotificationChannel(
            CHANNEL_ALERTS_ID,
            "NEXORA Alerts & Approvals",
            NotificationManager.IMPORTANCE_HIGH
        ).apply {
            description = "Reminders, remote control approvals, and security alerts from NEXORA."
        }
        val micChannel = NotificationChannel(
            CHANNEL_MIC_ID,
            "NEXORA Active Microphone",
            NotificationManager.IMPORTANCE_LOW
        ).apply {
            description = "Visible notification shown whenever voice capture is active."
            setShowBadge(false)
        }
        nm.createNotificationChannel(alertsChannel)
        nm.createNotificationChannel(micChannel)
    }

    fun hasNotificationPermission(context: Context): Boolean {
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            ContextCompat.checkSelfPermission(
                context,
                Manifest.permission.POST_NOTIFICATIONS
            ) == PackageManager.PERMISSION_GRANTED
        } else {
            true
        }
    }

    @SuppressLint("MissingPermission")
    fun showCompanionNotification(
        context: Context,
        notificationId: Int,
        title: String,
        body: String
    ) {
        ensureNotificationChannels(context)
        if (!hasNotificationPermission(context)) return

        val launchIntent = Intent(context, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
        }
        val flags = PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        val pendingIntent = PendingIntent.getActivity(context, notificationId, launchIntent, flags)

        val builder = NotificationCompat.Builder(context, CHANNEL_ALERTS_ID)
            .setSmallIcon(R.mipmap.ic_launcher)
            .setContentTitle(title.take(120))
            .setContentText(body.take(240))
            .setStyle(NotificationCompat.BigTextStyle().bigText(body.take(500)))
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setAutoCancel(true)
            .setContentIntent(pendingIntent)

        // Permission can be revoked between the explicit check above and notify().
        // Treat that race as a dropped notification rather than crashing the app.
        try {
            NotificationManagerCompat.from(context).notify(notificationId, builder.build())
        } catch (_: SecurityException) {
            // Notification permission was revoked while this notification was being posted.
        }
    }
}
