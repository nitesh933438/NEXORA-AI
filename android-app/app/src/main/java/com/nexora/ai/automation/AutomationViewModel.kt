package com.nexora.ai.automation

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.os.PowerManager
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import androidx.lifecycle.ViewModel
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.viewModelScope
import com.google.gson.Gson
import com.google.gson.JsonObject
import com.nexora.ai.NexoraApplication
import com.nexora.ai.data.api.ApiClient
import com.nexora.ai.data.api.AutomationApiService
import com.nexora.ai.data.models.*
import com.nexora.ai.security.SecureStorage
import kotlinx.coroutines.launch
import retrofit2.Response
import java.util.UUID

class AutomationViewModel(
    private val context: Context,
    private val apiClient: ApiClient,
    private val secureStorage: SecureStorage
) : ViewModel() {

    private val api: AutomationApiService by lazy {
        apiClient.retrofit.create(AutomationApiService::class.java)
    }
    private val gson = Gson()

    var hasPairedCredential: Boolean by mutableStateOf(hasCredential())
        private set

    var overview: CompanionAutomationOverview? by mutableStateOf(null)
        private set

    var activePlan: AutomationPlanDto? by mutableStateOf(null)
        private set

    var latestPlanRun: AutomationPlanRunDto? by mutableStateOf(null)
        private set

    var lastReportedDeviceState: DeviceStateDto? by mutableStateOf(null)
        private set

    var isLoading: Boolean by mutableStateOf(false)
        private set

    var isSubmitting: Boolean by mutableStateOf(false)
        private set

    var errorMessage: String? by mutableStateOf(null)
        private set

    var statusBanner: String? by mutableStateOf(null)
        private set

    var emergencyStopped: Boolean by mutableStateOf(false)
        private set

    private fun hasCredential(): Boolean =
        !secureStorage.getToken(NexoraApplication.KEY_AUTH_TOKEN).isNullOrBlank()

    fun refreshAll(reportDeviceStateFirst: Boolean = true) {
        hasPairedCredential = hasCredential()
        if (!hasPairedCredential) {
            overview = null
            errorMessage = "Device is not paired yet. Complete QR pairing first."
            return
        }

        isLoading = true
        errorMessage = null
        viewModelScope.launch {
            try {
                if (reportDeviceStateFirst) {
                    val stateReq = collectDeviceState(appInForeground = true)
                    val stateResp = api.reportDeviceState(stateReq)
                    if (stateResp.isSuccessful) {
                        lastReportedDeviceState = stateResp.body()
                    }
                }
                val resp = api.getAutomationOverview()
                if (resp.isSuccessful && resp.body() != null) {
                    val body = resp.body()!!
                    overview = body
                    emergencyStopped = body.emergencyStopped
                    activePlan = activePlan?.let { current ->
                        body.plans.firstOrNull { it.planId == current.planId } ?: current
                    } ?: body.plans.firstOrNull()
                    latestPlanRun = body.planRuns.firstOrNull()
                    errorMessage = null
                } else {
                    handleHttpError(resp, "Failed to load companion automation state.")
                }
            } catch (e: Exception) {
                errorMessage = e.message ?: "Network error communicating with NEXORA PC."
            } finally {
                isLoading = false
            }
        }
    }

    fun createPlan(goal: String) {
        val clean = goal.trim()
        if (clean.isEmpty()) {
            errorMessage = "Describe an automation goal in English, Hindi, or Hinglish."
            return
        }
        if (!hasCredential()) {
            hasPairedCredential = false
            errorMessage = "Device is not paired."
            return
        }

        isSubmitting = true
        errorMessage = null
        statusBanner = null
        viewModelScope.launch {
            try {
                val resp = api.createPlan(CompanionPlanCreateRequest(goal = clean))
                if (resp.isSuccessful && resp.body() != null) {
                    val plan = resp.body()!!
                    activePlan = plan
                    statusBanner = when (plan.status) {
                        "needs_clarification" -> "Clarification required before executing plan."
                        "awaiting_approval" -> "Plan built cleanly. Review parameter-bound approval."
                        else -> "Structured plan ready (${plan.steps.size} steps)."
                    }
                    refreshOverviewOnly()
                } else {
                    handleHttpError(resp, "Could not create automation plan.")
                }
            } catch (e: Exception) {
                errorMessage = e.message ?: "Failed to create plan."
            } finally {
                isSubmitting = false
            }
        }
    }

    fun submitClarifications(planId: String, answers: Map<String, String>) {
        if (answers.values.all { it.isBlank() }) {
            errorMessage = "Please fill in the clarification answers."
            return
        }
        isSubmitting = true
        errorMessage = null
        statusBanner = null
        viewModelScope.launch {
            try {
                val resp = api.clarifyPlan(
                    planId = planId,
                    request = CompanionPlanClarifyRequest(clarifications = answers)
                )
                if (resp.isSuccessful && resp.body() != null) {
                    activePlan = resp.body()
                    statusBanner = "Plan updated with clarification details."
                    refreshOverviewOnly()
                } else {
                    handleHttpError(resp, "Could not apply clarification answers.")
                }
            } catch (e: Exception) {
                errorMessage = e.message ?: "Failed to clarify plan."
            } finally {
                isSubmitting = false
            }
        }
    }

    fun executePlan(plan: AutomationPlanDto) {
        isSubmitting = true
        errorMessage = null
        statusBanner = null
        viewModelScope.launch {
            try {
                val req = CompanionPlanExecuteRequest(
                    approvalId = plan.approvalId,
                    expectedParamsHash = plan.approval?.paramsHash ?: plan.paramsHash,
                    idempotencyKey = "android_${plan.planId}_${UUID.randomUUID().toString().take(8)}"
                )
                val resp = api.executePlan(plan.planId, req)
                if (resp.isSuccessful && resp.body() != null) {
                    val run = resp.body()!!
                    latestPlanRun = run
                    statusBanner = run.outputSummary ?: "Plan finished with status: ${run.status}"
                    refreshOverviewOnly()
                } else {
                    handleHttpError(resp, "Plan execution blocked or failed.")
                }
            } catch (e: Exception) {
                errorMessage = e.message ?: "Plan execution error."
            } finally {
                isSubmitting = false
            }
        }
    }

    fun cancelPlan(planId: String) {
        isSubmitting = true
        errorMessage = null
        viewModelScope.launch {
            try {
                val resp = api.cancelPlan(planId)
                if (resp.isSuccessful && resp.body() != null) {
                    activePlan = resp.body()
                    statusBanner = "Plan cancelled."
                    refreshOverviewOnly()
                } else {
                    handleHttpError(resp, "Failed to cancel plan.")
                }
            } catch (e: Exception) {
                errorMessage = e.message ?: "Cancel request failed."
            } finally {
                isSubmitting = false
            }
        }
    }

    fun decideApproval(approval: ServerApprovalDto, decision: String) {
        isSubmitting = true
        errorMessage = null
        statusBanner = null
        viewModelScope.launch {
            try {
                val req = CompanionApprovalDecisionRequest(
                    decision = decision,
                    expectedParamsHash = approval.paramsHash,
                    reason = if (decision == "approve") "Approved via Android companion" else "Declined via Android companion"
                )
                val resp = api.decideApproval(approval.approvalId, req)
                if (resp.isSuccessful && resp.body() != null) {
                    val updated = resp.body()!!
                    statusBanner = if (updated.status == "approved") {
                        "Parameter-bound approval granted."
                    } else {
                        "Approval ${updated.status}."
                    }
                    refreshOverviewOnly()
                } else {
                    handleHttpError(resp, "Approval decision rejected by server.")
                }
            } catch (e: Exception) {
                errorMessage = e.message ?: "Failed to submit approval decision."
            } finally {
                isSubmitting = false
            }
        }
    }

    fun toggleJob(job: AutomationJobDto) {
        isSubmitting = true
        errorMessage = null
        viewModelScope.launch {
            try {
                val resp = api.toggleJob(
                    jobId = job.jobId,
                    request = CompanionJobToggleRequest(enabled = !job.enabled)
                )
                if (resp.isSuccessful && resp.body() != null) {
                    statusBanner = "${job.name} ${if (!job.enabled) "enabled" else "disabled"}."
                    refreshOverviewOnly()
                } else {
                    handleHttpError(resp, "Could not toggle workflow.")
                }
            } catch (e: Exception) {
                errorMessage = e.message ?: "Workflow toggle error."
            } finally {
                isSubmitting = false
            }
        }
    }

    fun triggerJob(job: AutomationJobDto) {
        isSubmitting = true
        errorMessage = null
        statusBanner = null
        viewModelScope.launch {
            try {
                val resp = api.triggerJob(job.jobId)
                if (resp.isSuccessful && resp.body() != null) {
                    val run = resp.body()!!
                    statusBanner = run.outputSummary ?: "Triggered ${job.name} (${run.status})"
                    refreshOverviewOnly()
                } else {
                    handleHttpError(resp, "Could not run workflow from companion.")
                }
            } catch (e: Exception) {
                errorMessage = e.message ?: "Workflow run error."
            } finally {
                isSubmitting = false
            }
        }
    }

    fun clearFeedback() {
        errorMessage = null
        statusBanner = null
    }

    private suspend fun refreshOverviewOnly() {
        val resp = api.getAutomationOverview()
        if (resp.isSuccessful && resp.body() != null) {
            val body = resp.body()!!
            overview = body
            emergencyStopped = body.emergencyStopped
            activePlan = activePlan?.let { cur ->
                body.plans.firstOrNull { it.planId == cur.planId } ?: cur
            } ?: body.plans.firstOrNull()
            latestPlanRun = body.planRuns.firstOrNull()
        }
    }

    private fun <T> handleHttpError(resp: Response<T>, fallback: String) {
        val raw = try {
            resp.errorBody()?.string()
        } catch (_: Exception) {
            null
        }
        val detail = if (!raw.isNullOrBlank()) {
            try {
                val obj = gson.fromJson(raw, JsonObject::class.java)
                obj.get("detail")?.asString ?: raw.take(200)
            } catch (_: Exception) {
                raw.take(200)
            }
        } else {
            null
        }

        if (resp.code() == 401) {
            hasPairedCredential = false
            errorMessage = detail ?: "Paired credential expired or revoked. Please re-pair this device."
        } else if (resp.code() == 423) {
            emergencyStopped = true
            errorMessage = detail ?: "System locked by Emergency Stop on PC."
        } else {
            errorMessage = detail ?: "$fallback (HTTP ${resp.code()})"
        }
    }

    private fun collectDeviceState(appInForeground: Boolean): DeviceStateRequest {
        val notificationsAllowed = try {
            NotificationManagerCompat.from(context).areNotificationsEnabled()
        } catch (_: Exception) {
            false
        }
        val batterySaver = try {
            val pm = context.getSystemService(Context.POWER_SERVICE) as? PowerManager
            pm?.isPowerSaveMode ?: false
        } catch (_: Exception) {
            false
        }
        val netType = try {
            val hasPerm = ContextCompat.checkSelfPermission(
                context,
                Manifest.permission.ACCESS_NETWORK_STATE
            ) == PackageManager.PERMISSION_GRANTED
            if (!hasPerm) {
                "unknown"
            } else {
                val cm = context.getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager
                val caps = cm?.getNetworkCapabilities(cm.activeNetwork)
                when {
                    caps == null -> "offline"
                    caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) -> "wifi"
                    caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) -> "cellular"
                    caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET) -> "ethernet"
                    else -> "other"
                }
            }
        } catch (_: Exception) {
            "unknown"
        }

        return DeviceStateRequest(
            notificationsPermitted = notificationsAllowed,
            batterySaverActive = batterySaver,
            networkType = netType,
            appInForeground = appInForeground
        )
    }
}

class AutomationViewModelFactory(
    private val context: Context,
    private val apiClient: ApiClient,
    private val secureStorage: SecureStorage
) : ViewModelProvider.Factory {
    @Suppress("UNCHECKED_CAST")
    override fun <T : ViewModel> create(modelClass: Class<T>): T {
        if (modelClass.isAssignableFrom(AutomationViewModel::class.java)) {
            return AutomationViewModel(context.applicationContext, apiClient, secureStorage) as T
        }
        throw IllegalArgumentException("Unknown ViewModel class: ${modelClass.name}")
    }
}
