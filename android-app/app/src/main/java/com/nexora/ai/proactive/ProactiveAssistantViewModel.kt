package com.nexora.ai.proactive

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.nexora.ai.data.api.ProactiveApiService
import com.nexora.ai.data.models.*
import com.nexora.ai.NexoraApplication
import com.nexora.ai.security.SecureStorage
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.util.TimeZone

data class ProactiveUiState(
    val isLoading: Boolean = false,
    val reminders: List<SmartReminderDto> = emptyList(),
    val reminderDraft: ReminderDraftPreviewDto? = null,
    val workflows: List<ContextualWorkflowDto> = emptyList(),
    val notificationsPermissionGranted: Boolean = false,
    val quietHoursEnabled: Boolean = false,
    val errorMessage: String? = null,
    val statusNotice: String? = null
)

class ProactiveAssistantViewModel(
    private val appContext: Context,
    private val secureStorage: SecureStorage,
    private val proactiveApi: ProactiveApiService
) : ViewModel() {

    companion object {
        const val REMINDER_CHANNEL_ID = "nexora_smart_reminders"
    }

    private val _uiState = MutableStateFlow(ProactiveUiState())
    val uiState: StateFlow<ProactiveUiState> = _uiState.asStateFlow()

    init {
        ensureNotificationChannel()
        refreshNotificationPermissionState()
        refreshAll()
    }

    private fun ensureNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val channel = NotificationChannel(
                REMINDER_CHANNEL_ID,
                "Nexora Smart Reminders & Workflows",
                NotificationManager.IMPORTANCE_HIGH
            ).apply {
                description = "User-confirmed reminders and contextual workflow alerts"
            }
            val nm = appContext.getSystemService(Context.NOTIFICATION_SERVICE) as? NotificationManager
            nm?.createNotificationChannel(channel)
        }
    }

    fun refreshNotificationPermissionState(): Boolean {
        val enabledInOs = NotificationManagerCompat.from(appContext).areNotificationsEnabled()
        val runtimeGranted = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            ContextCompat.checkSelfPermission(
                appContext,
                Manifest.permission.POST_NOTIFICATIONS
            ) == PackageManager.PERMISSION_GRANTED
        } else {
            true
        }
        val granted = enabledInOs && runtimeGranted
        _uiState.update { it.copy(notificationsPermissionGranted = granted) }
        return granted
    }

    fun postLocalCompanionNotification(notificationId: String, title: String, body: String): Boolean {
        if (!refreshNotificationPermissionState()) {
            return false
        }
        val builder = NotificationCompat.Builder(appContext, REMINDER_CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_popup_reminder)
            .setContentTitle(title.take(120))
            .setContentText(body.take(300))
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setAutoCancel(true)

        return try {
            NotificationManagerCompat.from(appContext).notify(notificationId.hashCode(), builder.build())
            true
        } catch (e: SecurityException) {
            false
        }
    }

    fun cancelLocalCompanionNotification(notificationId: String) {
        NotificationManagerCompat.from(appContext).cancel(notificationId.hashCode())
    }

    private fun requireDeviceToken(): String? {
        val token = secureStorage.getToken(NexoraApplication.KEY_AUTH_TOKEN)
        if (token.isNullOrBlank()) {
            _uiState.update {
                it.copy(errorMessage = "Device not paired. Pair with your Nexora desktop workspace first.")
            }
            return null
        }
        return token
    }

    fun refreshAll() {
        val token = requireDeviceToken() ?: return
        viewModelScope.launch {
            _uiState.update { it.copy(isLoading = true, errorMessage = null) }
            try {
                val remResp = proactiveApi.listReminders(token)
                val wfResp = proactiveApi.listContextualWorkflows(token)
                _uiState.update {
                    it.copy(
                        isLoading = false,
                        reminders = remResp.reminders,
                        workflows = wfResp.workflows
                    )
                }
            } catch (e: Exception) {
                _uiState.update {
                    it.copy(
                        isLoading = false,
                        errorMessage = e.message ?: "Failed to sync reminders and workflows."
                    )
                }
            }
        }
    }

    fun previewReminderFromNaturalLanguage(prompt: String) {
        val token = requireDeviceToken() ?: return
        if (prompt.isBlank()) return
        val tz = TimeZone.getDefault().id ?: "UTC"
        viewModelScope.launch {
            _uiState.update { it.copy(isLoading = true, errorMessage = null, statusNotice = null) }
            try {
                val draft = proactiveApi.parseReminder(
                    token,
                    ReminderParseRequestDto(text = prompt.trim(), timezone = tz)
                )
                _uiState.update {
                    it.copy(
                        isLoading = false,
                        reminderDraft = draft,
                        statusNotice = "Review reminder details and tap Confirm to schedule."
                    )
                }
            } catch (e: Exception) {
                _uiState.update {
                    it.copy(isLoading = false, errorMessage = e.message ?: "Could not parse reminder.")
                }
            }
        }
    }

    fun confirmReminderDraft() {
        val token = requireDeviceToken() ?: return
        val draft = _uiState.value.reminderDraft ?: return
        viewModelScope.launch {
            _uiState.update { it.copy(isLoading = true, errorMessage = null) }
            try {
                val created = proactiveApi.createReminder(
                    token,
                    ReminderCreateRequestDto(
                        title = draft.title,
                        dueAtUtc = draft.dueAtUtc,
                        localTimeSpec = draft.localTimeSpec,
                        timezone = draft.timezone,
                        recurrenceType = draft.recurrenceType,
                        priority = draft.priority,
                        notes = "Confirmed from Android companion: ${draft.originalText}",
                        confirmed = true
                    )
                )
                _uiState.update {
                    it.copy(
                        isLoading = false,
                        reminderDraft = null,
                        statusNotice = "Scheduled reminder '${created.title}'."
                    )
                }
                refreshAll()
            } catch (e: Exception) {
                _uiState.update {
                    it.copy(isLoading = false, errorMessage = e.message ?: "Could not confirm reminder.")
                }
            }
        }
    }

    fun dismissReminderDraft() {
        _uiState.update { it.copy(reminderDraft = null) }
    }

    fun snoozeReminder(reminderId: String, minutes: Int = 15) {
        val token = requireDeviceToken() ?: return
        viewModelScope.launch {
            try {
                val updated = proactiveApi.snoozeReminder(
                    token,
                    reminderId,
                    ReminderSnoozeRequestDto(snoozeMinutes = minutes)
                )
                cancelLocalCompanionNotification(reminderId)
                _uiState.update { it.copy(statusNotice = "Snoozed '${updated.title}' for ${minutes}m.") }
                refreshAll()
            } catch (e: Exception) {
                _uiState.update { it.copy(errorMessage = e.message ?: "Snooze failed.") }
            }
        }
    }

    fun completeReminder(reminderId: String) {
        val token = requireDeviceToken() ?: return
        viewModelScope.launch {
            try {
                val updated = proactiveApi.completeReminder(token, reminderId)
                cancelLocalCompanionNotification(reminderId)
                _uiState.update { it.copy(statusNotice = "Completed '${updated.title}'.") }
                refreshAll()
            } catch (e: Exception) {
                _uiState.update { it.copy(errorMessage = e.message ?: "Completion failed.") }
            }
        }
    }

    fun deleteReminder(reminderId: String) {
        val token = requireDeviceToken() ?: return
        viewModelScope.launch {
            try {
                proactiveApi.deleteReminder(token, reminderId)
                cancelLocalCompanionNotification(reminderId)
                _uiState.update { it.copy(statusNotice = "Reminder deleted.") }
                refreshAll()
            } catch (e: Exception) {
                _uiState.update { it.copy(errorMessage = e.message ?: "Delete failed.") }
            }
        }
    }

    fun draftContextualWorkflow(prompt: String) {
        val token = requireDeviceToken() ?: return
        if (prompt.isBlank()) return
        val tz = TimeZone.getDefault().id ?: "UTC"
        viewModelScope.launch {
            _uiState.update { it.copy(isLoading = true, errorMessage = null) }
            try {
                val wf = proactiveApi.createContextualWorkflow(
                    token,
                    ContextualWorkflowCreateRequestDto(
                        naturalLanguagePrompt = prompt.trim(),
                        timezone = tz,
                        confirmed = false
                    )
                )
                _uiState.update {
                    it.copy(
                        isLoading = false,
                        statusNotice = "Drafted workflow '${wf.name}' — tap Confirm to activate."
                    )
                }
                refreshAll()
            } catch (e: Exception) {
                _uiState.update {
                    it.copy(isLoading = false, errorMessage = e.message ?: "Workflow draft failed.")
                }
            }
        }
    }

    fun confirmContextualWorkflow(workflowId: String) {
        val token = requireDeviceToken() ?: return
        viewModelScope.launch {
            try {
                val wf = proactiveApi.confirmContextualWorkflow(token, workflowId)
                _uiState.update { it.copy(statusNotice = "Activated workflow '${wf.name}'.") }
                refreshAll()
            } catch (e: Exception) {
                _uiState.update { it.copy(errorMessage = e.message ?: "Workflow confirmation failed.") }
            }
        }
    }
}
