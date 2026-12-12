package com.nexora.ai.ui.screens

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.navigation.NavController
import com.nexora.ai.NexoraApplication
import com.nexora.ai.automation.AutomationViewModel
import com.nexora.ai.automation.AutomationViewModelFactory
import com.nexora.ai.data.models.AutomationJobDto
import com.nexora.ai.data.models.AutomationPlanDto
import com.nexora.ai.data.models.ServerApprovalDto
import com.nexora.ai.navigation.Screen

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun AutomationScreen(
    navController: NavController,
    viewModel: AutomationViewModel = viewModel(
        factory = run {
            val ctx = LocalContext.current
            val (apiClient, secureStorage) = NexoraApplication.resolveDependencies(ctx)
            AutomationViewModelFactory(ctx, apiClient, secureStorage)
        }
    )
) {
    var goalInput by remember { mutableStateOf("") }
    var clarificationAnswers by remember(viewModel.activePlan?.planId) {
        mutableStateOf<Map<String, String>>(emptyMap())
    }

    LaunchedEffect(Unit) {
        viewModel.refreshAll(reportDeviceStateFirst = true)
    }

    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text("Companion Automation") },
                navigationIcon = {
                    TextButton(onClick = { navController.popBackStack() }) {
                        Text("Back")
                    }
                },
                actions = {
                    TextButton(
                        onClick = { viewModel.refreshAll(reportDeviceStateFirst = true) },
                        enabled = !viewModel.isLoading
                    ) {
                        Text(if (viewModel.isLoading) "Syncing..." else "Refresh")
                    }
                }
            )
        }
    ) { paddingValues ->
        if (!viewModel.hasPairedCredential) {
            Column(
                modifier = Modifier
                    .fillMaxSize()
                    .padding(paddingValues)
                    .padding(16.dp),
                verticalArrangement = Arrangement.spacedBy(12.dp)
            ) {
                Card(modifier = Modifier.fillMaxWidth()) {
                    Column(
                        modifier = Modifier.padding(16.dp),
                        verticalArrangement = Arrangement.spacedBy(10.dp)
                    ) {
                        Text("Pair Device Required", style = MaterialTheme.typography.titleMedium)
                        Text(
                            "Pair this Android device via QR code before planning tasks, approving companion routines, or viewing scheduler state.",
                            style = MaterialTheme.typography.bodyMedium
                        )
                        Button(
                            onClick = { navController.navigate(Screen.Pairing.route) },
                            modifier = Modifier.fillMaxWidth()
                        ) {
                            Text("Pair via QR Code")
                        }
                    }
                }
            }
            return@Scaffold
        }

        LazyColumn(
            modifier = Modifier
                .fillMaxSize()
                .padding(paddingValues)
                .padding(horizontal = 16.dp),
            contentPadding = PaddingValues(vertical = 12.dp),
            verticalArrangement = Arrangement.spacedBy(14.dp)
        ) {
            if (viewModel.emergencyStopped) {
                item {
                    Card(
                        modifier = Modifier.fillMaxWidth(),
                        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.errorContainer)
                    ) {
                        Text(
                            text = "Emergency Stop is active on the primary PC. Automation actions and approvals are locked until reset locally on desktop.",
                            modifier = Modifier.padding(12.dp),
                            color = MaterialTheme.colorScheme.onErrorContainer,
                            style = MaterialTheme.typography.bodySmall
                        )
                    }
                }
            }

            viewModel.errorMessage?.let { err ->
                item {
                    Card(
                        modifier = Modifier.fillMaxWidth(),
                        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.errorContainer)
                    ) {
                        Row(
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(12.dp),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically
                        ) {
                            Text(
                                text = err,
                                modifier = Modifier.weight(1f),
                                color = MaterialTheme.colorScheme.onErrorContainer,
                                style = MaterialTheme.typography.bodySmall
                            )
                            TextButton(onClick = { viewModel.clearFeedback() }) {
                                Text("Dismiss")
                            }
                        }
                    }
                }
            }

            viewModel.statusBanner?.let { banner ->
                item {
                    Card(
                        modifier = Modifier.fillMaxWidth(),
                        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.primaryContainer)
                    ) {
                        Row(
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(12.dp),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically
                        ) {
                            Text(
                                text = banner,
                                modifier = Modifier.weight(1f),
                                color = MaterialTheme.colorScheme.onPrimaryContainer,
                                style = MaterialTheme.typography.bodySmall
                            )
                            TextButton(onClick = { viewModel.clearFeedback() }) {
                                Text("OK")
                            }
                        }
                    }
                }
            }

            // Scheduler & Device Boundary Status Card
            item {
                val ov = viewModel.overview
                val devState = viewModel.lastReportedDeviceState
                Card(modifier = Modifier.fillMaxWidth()) {
                    Column(
                        modifier = Modifier.padding(14.dp),
                        verticalArrangement = Arrangement.spacedBy(6.dp)
                    ) {
                        Text(
                            text = "Scheduler & Companion Boundary",
                            style = MaterialTheme.typography.titleMedium,
                            fontWeight = FontWeight.SemiBold
                        )
                        val sched = ov?.scheduler
                        Text(
                            text = when {
                                sched == null -> "Scheduler: Loading..."
                                sched.paused -> "Scheduler: PAUSED"
                                sched.running -> "Scheduler: Active (${sched.recordedSlotsCount} slots)"
                                else -> "Scheduler: Idle (${sched.enabledJobsCount} enabled jobs)"
                            },
                            style = MaterialTheme.typography.bodySmall
                        )
                        if (ov != null) {
                            Text(
                                text = "Device Scopes: ${ov.permissionScopes.joinToString(", ").ifBlank { "read_only" }}",
                                style = MaterialTheme.typography.bodySmall
                            )
                        }
                        if (devState != null) {
                            Text(
                                text = "Telemetry: net=${devState.networkType} | batterySaver=${devState.batterySaverActive} | notifications=${devState.notificationsPermitted}",
                                style = MaterialTheme.typography.bodySmall
                            )
                        }
                    }
                }
            }

            // NL Task Planner Card
            item {
                Card(modifier = Modifier.fillMaxWidth()) {
                    Column(
                        modifier = Modifier.padding(14.dp),
                        verticalArrangement = Arrangement.spacedBy(10.dp)
                    ) {
                        Text(
                            text = "AI Task Planner",
                            style = MaterialTheme.typography.titleMedium,
                            fontWeight = FontWeight.SemiBold
                        )
                        Text(
                            text = "Describe an automation in English, Hindi, or Hinglish. Multi-step plans use validated allowlists.",
                            style = MaterialTheme.typography.bodySmall
                        )
                        OutlinedTextField(
                            value = goalInput,
                            onValueChange = { goalInput = it },
                            label = { Text("Automation goal") },
                            placeholder = { Text("e.g. Check system health and prepare daily briefing") },
                            modifier = Modifier.fillMaxWidth(),
                            minLines = 2,
                            maxLines = 4
                        )
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.spacedBy(8.dp)
                        ) {
                            Button(
                                onClick = {
                                    viewModel.createPlan(goalInput)
                                },
                                enabled = !viewModel.isSubmitting && !viewModel.emergencyStopped && goalInput.isNotBlank(),
                                modifier = Modifier.weight(1f)
                            ) {
                                Text(if (viewModel.isSubmitting) "Planning..." else "Build Plan")
                            }
                            OutlinedButton(
                                onClick = {
                                    goalInput = "Check system health and create task to review automation report"
                                }
                            ) {
                                Text("Sample")
                            }
                        }
                    }
                }
            }

            // Active Plan Detail Card
            viewModel.activePlan?.let { plan ->
                item {
                    ActivePlanCard(
                        plan = plan,
                        clarificationAnswers = clarificationAnswers,
                        onClarificationChange = { key, value ->
                            clarificationAnswers = clarificationAnswers.toMutableMap().apply { put(key, value) }
                        },
                        onSubmitClarifications = {
                            viewModel.submitClarifications(plan.planId, clarificationAnswers)
                        },
                        onExecute = { viewModel.executePlan(plan) },
                        onCancel = { viewModel.cancelPlan(plan.planId) },
                        isBusy = viewModel.isSubmitting || viewModel.emergencyStopped
                    )
                }
            }

            // Latest Plan Execution Run
            viewModel.latestPlanRun?.let { run ->
                item {
                    Card(modifier = Modifier.fillMaxWidth()) {
                        Column(
                            modifier = Modifier.padding(14.dp),
                            verticalArrangement = Arrangement.spacedBy(6.dp)
                        ) {
                            Text(
                                text = "Latest Plan Execution (${run.status})",
                                style = MaterialTheme.typography.titleSmall,
                                fontWeight = FontWeight.SemiBold
                            )
                            Text(
                                text = "Steps completed: ${run.completedSteps}/${run.totalSteps}",
                                style = MaterialTheme.typography.bodySmall
                            )
                            run.outputSummary?.let {
                                Text(it, style = MaterialTheme.typography.bodySmall)
                            }
                            run.steps.forEach { step ->
                                Text(
                                    text = "• [${step.status}] ${step.stepType} (${step.targetPlatform})${step.outputSummary?.let { s -> " — $s" } ?: ""}",
                                    style = MaterialTheme.typography.bodySmall
                                )
                            }
                        }
                    }
                }
            }

            // Pending Server Approvals
            val pendingApprovals = viewModel.overview?.pendingApprovals.orEmpty()
            if (pendingApprovals.isNotEmpty()) {
                item {
                    Text(
                        text = "Pending Server Approvals (${pendingApprovals.size})",
                        style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.SemiBold
                    )
                }
                items(pendingApprovals, key = { it.approvalId }) { apr ->
                    PendingApprovalCard(
                        approval = apr,
                        isBusy = viewModel.isSubmitting || viewModel.emergencyStopped,
                        onApprove = { viewModel.decideApproval(apr, "approve") },
                        onReject = { viewModel.decideApproval(apr, "reject") }
                    )
                }
            }

            // Scheduled Automation Workflows
            val jobs = viewModel.overview?.jobs.orEmpty()
            item {
                Text(
                    text = "Scheduled Workflows (${jobs.size})",
                    style = MaterialTheme.typography.titleMedium,
                    fontWeight = FontWeight.SemiBold
                )
            }
            if (jobs.isEmpty()) {
                item {
                    Card(modifier = Modifier.fillMaxWidth()) {
                        Text(
                            text = "No scheduled workflows found.",
                            modifier = Modifier.padding(14.dp),
                            style = MaterialTheme.typography.bodySmall
                        )
                    }
                }
            } else {
                items(jobs, key = { it.jobId }) { job ->
                    ScheduledWorkflowCard(
                        job = job,
                        isBusy = viewModel.isSubmitting || viewModel.emergencyStopped,
                        onToggle = { viewModel.toggleJob(job) },
                        onTrigger = { viewModel.triggerJob(job) }
                    )
                }
            }
        }
    }
}

@Composable
private fun ActivePlanCard(
    plan: AutomationPlanDto,
    clarificationAnswers: Map<String, String>,
    onClarificationChange: (String, String) -> Unit,
    onSubmitClarifications: () -> Unit,
    onExecute: () -> Unit,
    onCancel: () -> Unit,
    isBusy: Boolean
) {
    Card(modifier = Modifier.fillMaxWidth()) {
        Column(
            modifier = Modifier.padding(14.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(
                    text = "Active Plan",
                    style = MaterialTheme.typography.titleMedium,
                    fontWeight = FontWeight.SemiBold
                )
                AssistChip(
                    onClick = {},
                    enabled = false,
                    label = { Text(plan.status) }
                )
            }
            Text(plan.goal, style = MaterialTheme.typography.bodyMedium)
            if (plan.summary.isNotBlank()) {
                Text(plan.summary, style = MaterialTheme.typography.bodySmall)
            }

            if (plan.status == "needs_clarification" && plan.clarificationQuestions.isNotEmpty()) {
                plan.clarificationQuestions.forEach { q ->
                    OutlinedTextField(
                        value = clarificationAnswers[q.key] ?: "",
                        onValueChange = { onClarificationChange(q.key, it) },
                        label = { Text(q.question) },
                        placeholder = { q.placeholder?.let { Text(it) } },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth()
                    )
                }
                Button(
                    onClick = onSubmitClarifications,
                    enabled = !isBusy,
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Text("Submit Clarification")
                }
            } else {
                plan.steps.forEachIndexed { idx, step ->
                    Text(
                        text = "${idx + 1}. ${step.title.ifBlank { step.stepType }} [${step.targetPlatform}]",
                        style = MaterialTheme.typography.bodySmall
                    )
                }
                val needsPcElevated = plan.requiredPermissions.contains("sensitive_device_ops")
                if (needsPcElevated) {
                    Text(
                        text = "Contains PC-level operations: execution requires primary Windows PC approval & execution.",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.error
                    )
                }
                val canExecute = !isBusy &&
                    !needsPcElevated &&
                    (plan.status == "ready" || plan.status == "approved" || plan.approval?.status == "approved")

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    Button(
                        onClick = onExecute,
                        enabled = canExecute,
                        modifier = Modifier.weight(1f)
                    ) {
                        Text(if (plan.requiresApproval && plan.approval?.status != "approved") "Await Approval" else "Execute Plan")
                    }
                    OutlinedButton(
                        onClick = onCancel,
                        enabled = !isBusy && plan.status != "cancelled" && plan.status != "completed"
                    ) {
                        Text("Cancel")
                    }
                }
            }
        }
    }
}

@Composable
private fun PendingApprovalCard(
    approval: ServerApprovalDto,
    isBusy: Boolean,
    onApprove: () -> Unit,
    onReject: () -> Unit
) {
    Card(modifier = Modifier.fillMaxWidth()) {
        Column(
            modifier = Modifier.padding(14.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp)
        ) {
            Text(
                text = approval.actionSummary,
                style = MaterialTheme.typography.titleSmall,
                fontWeight = FontWeight.SemiBold
            )
            Text(
                text = "Scopes: ${approval.requiredScopes.joinToString(", ")} | Hash: ${approval.paramsHash.take(12)}...",
                style = MaterialTheme.typography.bodySmall
            )
            approval.expiresAtUtc?.let {
                Text(
                    text = "Expires: $it",
                    style = MaterialTheme.typography.bodySmall
                )
            }
            if (!approval.companionCanApprove) {
                Text(
                    text = "Requires Primary PC Approval (elevated desktop scope blocked on mobile companion).",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.error
                )
            }
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                Button(
                    onClick = onApprove,
                    enabled = !isBusy && approval.companionCanApprove && approval.status == "pending",
                    modifier = Modifier.weight(1f)
                ) {
                    Text(if (approval.companionCanApprove) "Approve" else "PC Only")
                }
                OutlinedButton(
                    onClick = onReject,
                    enabled = !isBusy && approval.status == "pending",
                    modifier = Modifier.weight(1f)
                ) {
                    Text("Reject")
                }
            }
        }
    }
}

@Composable
private fun ScheduledWorkflowCard(
    job: AutomationJobDto,
    isBusy: Boolean,
    onToggle: () -> Unit,
    onTrigger: () -> Unit
) {
    Card(modifier = Modifier.fillMaxWidth()) {
        Column(
            modifier = Modifier.padding(14.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp)
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Column(modifier = Modifier.weight(1f)) {
                    Text(
                        text = job.name,
                        style = MaterialTheme.typography.titleSmall,
                        fontWeight = FontWeight.SemiBold
                    )
                    Text(
                        text = "${job.workflowType} | ${job.scheduleType} (${job.timezone})",
                        style = MaterialTheme.typography.bodySmall
                    )
                }
                Switch(
                    checked = job.enabled,
                    onCheckedChange = { if (!isBusy) onToggle() },
                    enabled = !isBusy
                )
            }
            job.lastRunStatus?.let {
                Text(
                    text = "Last run: $it${job.consecutiveFailures.takeIf { f -> f > 0 }?.let { f -> " ($f consecutive failure(s))" } ?: ""}",
                    style = MaterialTheme.typography.bodySmall
                )
            }
            val isPcSensitive = job.workflowType == "workspace_sync" || job.requiresApproval
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                Button(
                    onClick = onTrigger,
                    enabled = !isBusy && !isPcSensitive,
                    modifier = Modifier.weight(1f)
                ) {
                    Text(if (isPcSensitive) "Primary PC Gated" else "Run Now")
                }
            }
        }
    }
}
