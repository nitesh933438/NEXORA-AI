package com.nexora.ai.ui.screens

import android.Manifest
import android.os.Build
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.lifecycle.ViewModel
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.navigation.NavController
import com.nexora.ai.NexoraApplication
import com.nexora.ai.data.api.ProactiveApiService
import com.nexora.ai.proactive.ProactiveAssistantViewModel

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun TasksScreen(navController: NavController) {
    val context = LocalContext.current
    val proactiveViewModel: ProactiveAssistantViewModel = viewModel(
        factory = remember(context) {
            object : ViewModelProvider.Factory {
                override fun <T : ViewModel> create(modelClass: Class<T>): T {
                    if (!modelClass.isAssignableFrom(ProactiveAssistantViewModel::class.java)) {
                        throw IllegalArgumentException("Unsupported TasksScreen ViewModel: ${modelClass.name}")
                    }
                    val (apiClient, secureStorage) = NexoraApplication.resolveDependencies(context)
                    @Suppress("UNCHECKED_CAST")
                    return ProactiveAssistantViewModel(
                        context.applicationContext,
                        secureStorage,
                        apiClient.retrofit.create(ProactiveApiService::class.java)
                    ) as T
                }
            }
        }
    )
    val state by proactiveViewModel.uiState.collectAsState()
    var selectedSection by remember { mutableStateOf("reminders") }
    var reminderPrompt by remember { mutableStateOf("") }
    var workflowPrompt by remember { mutableStateOf("") }

    val notificationPermissionLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.RequestPermission()
    ) {
        proactiveViewModel.refreshNotificationPermissionState()
    }

    LaunchedEffect(Unit) {
        proactiveViewModel.refreshAll()
        proactiveViewModel.refreshNotificationPermissionState()
    }

    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text("Smart Reminders & Workflows") },
                navigationIcon = {
                    TextButton(onClick = { navController.popBackStack() }) {
                        Text("Back")
                    }
                },
                actions = {
                    TextButton(
                        onClick = { proactiveViewModel.refreshAll() },
                        enabled = !state.isLoading
                    ) {
                        Text(if (state.isLoading) "Syncing..." else "Refresh")
                    }
                }
            )
        }
    ) { paddingValues ->
        LazyColumn(
            modifier = Modifier
                .fillMaxSize()
                .padding(paddingValues)
                .padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(14.dp)
        ) {
            item {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    FilterChip(
                        selected = selectedSection == "reminders",
                        onClick = { selectedSection = "reminders" },
                        label = { Text("Reminders") }
                    )
                    FilterChip(
                        selected = selectedSection == "workflows",
                        onClick = { selectedSection = "workflows" },
                        label = { Text("Workflows") }
                    )
                    FilterChip(
                        selected = selectedSection == "privacy",
                        onClick = { selectedSection = "privacy" },
                        label = { Text("Privacy") }
                    )
                }
            }

            if (state.isLoading) {
                item { LinearProgressIndicator(modifier = Modifier.fillMaxWidth()) }
            }
            state.errorMessage?.let { message ->
                item {
                    Text(
                        text = message,
                        color = MaterialTheme.colorScheme.error,
                        style = MaterialTheme.typography.bodyMedium
                    )
                }
            }
            state.statusNotice?.let { message ->
                item {
                    Text(
                        text = message,
                        color = MaterialTheme.colorScheme.primary,
                        style = MaterialTheme.typography.bodyMedium
                    )
                }
            }

            when (selectedSection) {
                "reminders" -> {
                    item {
                        ElevatedCard(modifier = Modifier.fillMaxWidth()) {
                            Column(
                                modifier = Modifier.padding(16.dp),
                                verticalArrangement = Arrangement.spacedBy(10.dp)
                            ) {
                                Text("Natural-language reminder", style = MaterialTheme.typography.titleMedium)
                                Text(
                                    "Write in English, Hindi, or Hinglish. NEXORA will preview the reminder first; nothing is scheduled until you confirm.",
                                    style = MaterialTheme.typography.bodySmall
                                )
                                OutlinedTextField(
                                    value = reminderPrompt,
                                    onValueChange = { reminderPrompt = it },
                                    modifier = Modifier.fillMaxWidth(),
                                    label = { Text("Remind me tomorrow at 10am to review the document") },
                                    singleLine = false,
                                    minLines = 2
                                )
                                Button(
                                    onClick = { proactiveViewModel.previewReminderFromNaturalLanguage(reminderPrompt) },
                                    enabled = reminderPrompt.isNotBlank() && !state.isLoading,
                                    modifier = Modifier.fillMaxWidth()
                                ) {
                                    Text("Parse & Preview")
                                }
                            }
                        }
                    }

                    state.reminderDraft?.let { draft ->
                        item {
                            ElevatedCard(modifier = Modifier.fillMaxWidth()) {
                                Column(
                                    modifier = Modifier.padding(16.dp),
                                    verticalArrangement = Arrangement.spacedBy(8.dp)
                                ) {
                                    Text("Review reminder", style = MaterialTheme.typography.titleMedium)
                                    Text(draft.title, style = MaterialTheme.typography.titleLarge)
                                    Text("When: ${draft.dueAtLocal}")
                                    Text("Timezone: ${draft.timezone}")
                                    Text("Repeat: ${draft.recurrenceType} • Priority: ${draft.priority}")
                                    if (draft.dstAdjusted) {
                                        Text(
                                            "The requested time was adjusted for a daylight-saving transition.",
                                            color = MaterialTheme.colorScheme.tertiary
                                        )
                                    }
                                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                        Button(
                                            onClick = { proactiveViewModel.confirmReminderDraft() },
                                            enabled = !state.isLoading
                                        ) { Text("Confirm") }
                                        OutlinedButton(onClick = { proactiveViewModel.dismissReminderDraft() }) {
                                            Text("Cancel")
                                        }
                                    }
                                }
                            }
                        }
                    }

                    item { Text("Your reminders", style = MaterialTheme.typography.titleMedium) }
                    if (state.reminders.isEmpty()) {
                        item { Text("No reminders yet. Create one above to get started.") }
                    }
                    items(state.reminders, key = { it.id }) { reminder ->
                        ElevatedCard(modifier = Modifier.fillMaxWidth()) {
                            Column(
                                modifier = Modifier.padding(14.dp),
                                verticalArrangement = Arrangement.spacedBy(8.dp)
                            ) {
                                Text(reminder.title, style = MaterialTheme.typography.titleMedium)
                                Text("Due: ${reminder.dueAtLocal}", style = MaterialTheme.typography.bodyMedium)
                                Text(
                                    "Status: ${reminder.status} • ${reminder.priority} • ${reminder.recurrenceType}",
                                    style = MaterialTheme.typography.bodySmall
                                )
                                if (reminder.status == "active") {
                                    Row(
                                        modifier = Modifier.fillMaxWidth(),
                                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                                        verticalAlignment = Alignment.CenterVertically
                                    ) {
                                        OutlinedButton(onClick = { proactiveViewModel.snoozeReminder(reminder.id) }) {
                                            Text("Snooze 15m")
                                        }
                                        Button(onClick = { proactiveViewModel.completeReminder(reminder.id) }) {
                                            Text("Complete")
                                        }
                                        TextButton(onClick = { proactiveViewModel.deleteReminder(reminder.id) }) {
                                            Text("Delete")
                                        }
                                    }
                                }
                            }
                        }
                    }
                }

                "workflows" -> {
                    item {
                        ElevatedCard(modifier = Modifier.fillMaxWidth()) {
                            Column(
                                modifier = Modifier.padding(16.dp),
                                verticalArrangement = Arrangement.spacedBy(10.dp)
                            ) {
                                Text("Contextual workflow", style = MaterialTheme.typography.titleMedium)
                                Text(
                                    "Describe the event and action. New workflows remain pending until you explicitly confirm them.",
                                    style = MaterialTheme.typography.bodySmall
                                )
                                OutlinedTextField(
                                    value = workflowPrompt,
                                    onValueChange = { workflowPrompt = it },
                                    modifier = Modifier.fillMaxWidth(),
                                    label = { Text("Alert me when my paired PC disconnects") },
                                    minLines = 2
                                )
                                Button(
                                    onClick = { proactiveViewModel.draftContextualWorkflow(workflowPrompt) },
                                    enabled = workflowPrompt.isNotBlank() && !state.isLoading,
                                    modifier = Modifier.fillMaxWidth()
                                ) { Text("Create workflow draft") }
                            }
                        }
                    }
                    item { Text("Your workflows", style = MaterialTheme.typography.titleMedium) }
                    if (state.workflows.isEmpty()) {
                        item { Text("No contextual workflows yet.") }
                    }
                    items(state.workflows, key = { it.id }) { workflow ->
                        ElevatedCard(modifier = Modifier.fillMaxWidth()) {
                            Column(
                                modifier = Modifier.padding(14.dp),
                                verticalArrangement = Arrangement.spacedBy(8.dp)
                            ) {
                                Text(workflow.name, style = MaterialTheme.typography.titleMedium)
                                Text(workflow.description.ifBlank { workflow.naturalLanguagePrompt })
                                Text("Status: ${workflow.status} • Trigger: ${workflow.triggerType}")
                                if (workflow.status == "pending_confirmation") {
                                    Button(
                                        onClick = { proactiveViewModel.confirmContextualWorkflow(workflow.id) },
                                        enabled = !state.isLoading
                                    ) { Text("Confirm workflow") }
                                }
                            }
                        }
                    }
                }

                else -> {
                    item {
                        ElevatedCard(modifier = Modifier.fillMaxWidth()) {
                            Column(
                                modifier = Modifier.padding(16.dp),
                                verticalArrangement = Arrangement.spacedBy(10.dp)
                            ) {
                                Text("Notification & privacy controls", style = MaterialTheme.typography.titleMedium)
                                Text(
                                    if (state.notificationsPermissionGranted) {
                                        "Android notifications are enabled."
                                    } else {
                                        "Android notifications are currently disabled. Grant permission to receive local reminder alerts."
                                    }
                                )
                                if (!state.notificationsPermissionGranted && Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                                    Button(
                                        onClick = {
                                            notificationPermissionLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
                                        }
                                    ) { Text("Enable notifications") }
                                }
                                Text(
                                    "Reminders are created only after confirmation. NEXORA does not silently monitor your microphone, camera, screen, or personal files.",
                                    style = MaterialTheme.typography.bodySmall
                                )
                            }
                        }
                    }
                }
            }
        }
    }
}
