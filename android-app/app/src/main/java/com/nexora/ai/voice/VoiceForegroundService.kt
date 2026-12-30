package com.nexora.ai.voice

import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import com.nexora.ai.MainActivity
import com.nexora.ai.R
import com.nexora.ai.proactive.PushNotificationHelper
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/**
 * Android Foreground Service for explicit active microphone voice capture and
 * explicit opt-in wake-word privacy disclosure. Never listens silently without a visible notification.
 */
class VoiceForegroundService : Service() {

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_STOP_MIC -> {
                _micServiceActive.value = false
                _stopRequestedSignal.value += 1
                stopForeground(STOP_FOREGROUND_REMOVE)
                stopSelf()
                return START_NOT_STICKY
            }
            ACTION_START_MIC, null -> {
                val modeLabel = intent?.getStringExtra(EXTRA_MODE_LABEL)
                    ?: "Listening only while you speak"
                PushNotificationHelper.ensureNotificationChannels(this)
                val notification = buildMicNotification(modeLabel)
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                    ServiceCompat.startForeground(
                        this,
                        NOTIFICATION_ID,
                        notification,
                        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                            ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE
                        } else {
                            0
                        }
                    )
                } else {
                    startForeground(NOTIFICATION_ID, notification)
                }
                _micServiceActive.value = true
                return START_NOT_STICKY
            }
        }
        return START_NOT_STICKY
    }

    override fun onDestroy() {
        _micServiceActive.value = false
        super.onDestroy()
    }

    private fun buildMicNotification(modeLabel: String): android.app.Notification {
        val piFlags = PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        val openAppIntent = PendingIntent.getActivity(
            this,
            101,
            Intent(this, MainActivity::class.java).apply {
                flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
            },
            piFlags
        )
        val stopMicIntent = PendingIntent.getService(
            this,
            102,
            Intent(this, VoiceForegroundService::class.java).apply {
                action = ACTION_STOP_MIC
            },
            piFlags
        )

        return NotificationCompat.Builder(this, PushNotificationHelper.CHANNEL_MIC_ID)
            .setSmallIcon(R.mipmap.ic_launcher)
            .setContentTitle("NEXORA Microphone Active")
            .setContentText(modeLabel.take(120))
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setPriority(NotificationCompat.PRIORITY_LOW)
            .setContentIntent(openAppIntent)
            .addAction(0, "Stop Mic", stopMicIntent)
            .build()
    }

    companion object {
        const val NOTIFICATION_ID = 4201
        const val ACTION_START_MIC = "com.nexora.ai.voice.START_MIC"
        const val ACTION_STOP_MIC = "com.nexora.ai.voice.STOP_MIC"
        const val EXTRA_MODE_LABEL = "mode_label"

        private val _micServiceActive = MutableStateFlow(false)
        val micServiceActive: StateFlow<Boolean> = _micServiceActive.asStateFlow()

        private val _stopRequestedSignal = MutableStateFlow(0L)
        val stopRequestedSignal: StateFlow<Long> = _stopRequestedSignal.asStateFlow()

        fun startService(context: Context, modeLabel: String = "Active voice command session") {
            val intent = Intent(context, VoiceForegroundService::class.java).apply {
                action = ACTION_START_MIC
                putExtra(EXTRA_MODE_LABEL, modeLabel)
            }
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                context.startForegroundService(intent)
            } else {
                context.startService(intent)
            }
        }

        fun stopService(context: Context) {
            val intent = Intent(context, VoiceForegroundService::class.java).apply {
                action = ACTION_STOP_MIC
            }
            context.startService(intent)
        }
    }
}
