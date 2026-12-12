package com.nexora.ai.ui.screens

import android.Manifest
import android.content.pm.PackageManager
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalLifecycleOwner
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.navigation.NavController
import com.nexora.ai.NexoraApplication
import com.nexora.ai.data.api.MultimodalApiService
import com.nexora.ai.data.api.PairingApiService
import com.nexora.ai.data.models.CompanionAttachmentValidator
import com.nexora.ai.multimodal.MultimodalViewModel
import com.nexora.ai.voice.*
import kotlin.math.roundToInt

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun AiAssistantScreen(navController: NavController) {
    val context = LocalContext.current
    val lifecycleOwner = LocalLifecycleOwner.current

    val voiceViewModel: VoiceViewModel = viewModel(
        factory = remember(context) {
            val (apiClient, secureStorage) = NexoraApplication.resolveDependencies(context)
            val isPaired = !secureStorage.getToken(NexoraApplication.KEY_AUTH_TOKEN).isNullOrBlank()
            val gateway = PairingVoiceCommandGateway {
                apiClient.retrofit.create(PairingApiService::class.java)
            }
            VoiceViewModel.Factory(
                speechAdapter = AndroidSpeechRecognizerAdapter(context.applicationContext),
                ttsAdapter = AndroidTtsAdapter(context.applicationContext),
                audioFocusAdapter = AndroidAudioFocusAdapter(context.applicationContext),
                commandGateway = gateway,
                isInitiallyPaired = isPaired
            )
        }
    )

    val multimodalViewModel: MultimodalViewModel = viewModel(
        factory = remember(context) {
            val (apiClient, _) = NexoraApplication.resolveDependencies(context)
            MultimodalViewModel.Factory {
                apiClient.retrofit.create(MultimodalApiService::class.java)
            }
        }
    )

    val uiState by voiceViewModel.uiState.collectAsState()
    val multimodalState by multimodalViewModel.uiState.collectAsState()
    var docQuestionInput by remember { mutableStateOf("") }

    val documentPickerLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.OpenDocument()
    ) { uri ->
        if (uri != null) {
            multimodalViewModel.uploadFromScopedUri(context, uri)
        }
    }

    val permissionLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.RequestPermission()
    ) { granted ->
        voiceViewModel.updateMicPermission(granted)
        if (granted) {
            voiceViewModel.startListening(pushToTalk = false)
        }
    }

    LaunchedEffect(context, uiState.isPaired) {
        val granted = ContextCompat.checkSelfPermission(
            context,
            Manifest.permission.RECORD_AUDIO
        ) == PackageManager.PERMISSION_GRANTED
        voiceViewModel.updateMicPermission(granted)
        if (uiState.isPaired) {
            multimodalViewModel.refreshFiles()
        }
    }

    DisposableEffect(lifecycleOwner, voiceViewModel) {
        lifecycleOwner.lifecycle.addObserver(voiceViewModel)
        onDispose {
            lifecycleOwner.lifecycle.removeObserver(voiceViewModel)
        }
    }

    val ensurePermissionAndListen: () -> Unit = {
        val granted = ContextCompat.checkSelfPermission(
            context,
            Manifest.permission.RECORD_AUDIO
        ) == PackageManager.PERMISSION_GRANTED
        if (granted) {
            voiceViewModel.updateMicPermission(true)
            voiceViewModel.startListening(pushToTalk = false)
        } else {
            permissionLauncher.launch(Manifest.permission.RECORD_AUDIO)
        }
    }

    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text("Nexora Voice Assistant") },
                navigationIcon = {
                    TextButton(onClick = { navController.popBackStack() }) {
                        Text("Back")
                    }
                },
                actions = {
                    if (uiState.isListening || uiState.isSpeaking) {
                        Button(
                            onClick = { voiceViewModel.stopAllAudio() },
                            colors = ButtonDefaults.buttonColors(
                                containerColor = MaterialTheme.colorScheme.error
                            )
                        ) {
                            Text("Stop All")
                        }
                    }
                }
            )
        }
    ) { paddingValues ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(paddingValues)
                .verticalScroll(rememberScrollState())
                .padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(14.dp)
        ) {
            // Active Mic / Privacy Status Banner
            Surface(
                color = when {
                    uiState.sessionState == VoiceSessionState.EMERGENCY_LOCKED ->
                        MaterialTheme.colorScheme.errorContainer
                    uiState.isListening -> MaterialTheme.colorScheme.errorContainer
                    uiState.isSpeaking -> MaterialTheme.colorScheme.primaryContainer
                    else -> MaterialTheme.colorScheme.surfaceVariant
                },
                shape = MaterialTheme.shapes.medium,
                modifier = Modifier.fillMaxWidth()
            ) {
                Column(modifier = Modifier.padding(14.dp)) {
                    Text(
                        text = when {
                            uiState.sessionState == VoiceSessionState.EMERGENCY_LOCKED ->
                                "EMERGENCY STOP ACTIVE — VOICE LOCKED"
                            uiState.isListening -> "MIC ACTIVE · Recording User Speech Only"
                            uiState.isSpeaking -> "SPEAKING (${uiState.detectedLanguage.uppercase()}) · Tap Interrupt to Barge-In"
                            else -> "Microphone Idle · Explicit Tap Required"
                        },
                        style = MaterialTheme.typography.titleSmall,
                        fontWeight = FontWeight.Bold
                    )
                    Spacer(modifier = Modifier.height(4.dp))
                    Text(
                        text = uiState.statusMessage,
                        style = MaterialTheme.typography.bodySmall
                    )
                }
            }

            if (!uiState.isPaired) {
                AssistChip(
                    onClick = { navController.navigate("pairing") },
                    label = { Text("Device not paired — Tap to scan desktop QR") }
                )
            }

            if (!uiState.errorMessage.isNullOrBlank()) {
                Surface(
                    color = MaterialTheme.colorScheme.errorContainer,
                    shape = MaterialTheme.shapes.small,
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Text(
                        text = uiState.errorMessage!!,
                        color = MaterialTheme.colorScheme.onErrorContainer,
                        style = MaterialTheme.typography.bodySmall,
                        modifier = Modifier.padding(12.dp)
                    )
                }
            }

            // Live Partial / Final Transcript Card
            Card(modifier = Modifier.fillMaxWidth()) {
                Column(
                    modifier = Modifier.padding(14.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    Text(
                        text = "Recognized Speech (${uiState.detectedLanguage.uppercase()})",
                        style = MaterialTheme.typography.labelMedium,
                        color = MaterialTheme.colorScheme.primary
                    )
                    Text(
                        text = when {
                            uiState.partialTranscript.isNotBlank() -> uiState.partialTranscript
                            uiState.finalTranscript.isNotBlank() -> uiState.finalTranscript
                            else -> "Speak in Hindi, English, or Hinglish (e.g., 'Aaj ki briefing batao' or 'Create task Review notes')."
                        },
                        style = MaterialTheme.typography.bodyLarge
                    )
                    if (uiState.lastAssistantResponse.isNotBlank()) {
                        HorizontalDivider()
                        Text(
                            text = "NEXORA Reply",
                            style = MaterialTheme.typography.labelMedium,
                            color = MaterialTheme.colorScheme.secondary
                        )
                        Text(
                            text = uiState.lastAssistantResponse,
                            style = MaterialTheme.typography.bodyMedium
                        )
                    }
                }
            }

            // Primary Voice Controls (Tap-to-Speak, Barge-In, Push-to-Talk)
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(10.dp)
            ) {
                Button(
                    onClick = {
                        if (uiState.isListening) {
                            voiceViewModel.stopListening()
                        } else {
                            ensurePermissionAndListen()
                        }
                    },
                    enabled = uiState.sessionState != VoiceSessionState.EMERGENCY_LOCKED,
                    modifier = Modifier.weight(1f)
                ) {
                    Text(if (uiState.isListening) "Stop Listening" else "Tap to Speak")
                }

                if (uiState.isSpeaking) {
                    Button(
                        onClick = { voiceViewModel.interruptAndListen() },
                        colors = ButtonDefaults.buttonColors(
                            containerColor = MaterialTheme.colorScheme.tertiary
                        ),
                        modifier = Modifier.weight(1f)
                    ) {
                        Text("Interrupt & Speak")
                    }
                } else {
                    Surface(
                        color = if (uiState.isPushToTalkActive) {
                            MaterialTheme.colorScheme.errorContainer
                        } else {
                            MaterialTheme.colorScheme.secondaryContainer
                        },
                        shape = MaterialTheme.shapes.medium,
                        modifier = Modifier
                            .weight(1f)
                            .height(42.dp)
                            .pointerInput(uiState.micPermissionGranted, uiState.sessionState) {
                                detectTapGestures(
                                    onPress = {
                                        if (uiState.micPermissionGranted) {
                                            voiceViewModel.startListening(pushToTalk = true)
                                            tryAwaitRelease()
                                            voiceViewModel.stopListening()
                                        } else {
                                            permissionLauncher.launch(Manifest.permission.RECORD_AUDIO)
                                        }
                                    }
                                )
                            }
                    ) {
                        Box(contentAlignment = Alignment.Center) {
                            Text(
                                text = if (uiState.isPushToTalkActive) "Release PTT" else "Hold PTT",
                                style = MaterialTheme.typography.labelLarge
                            )
                        }
                    }
                }
            }

            // Multilingual Mode Selection
            Text("Speech Language Mode", style = MaterialTheme.typography.titleSmall)
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                VoiceLanguageMode.entries.forEach { mode ->
                    FilterChip(
                        selected = uiState.settings.languageMode == mode,
                        onClick = {
                            voiceViewModel.updateSettings { it.copy(languageMode = mode) }
                        },
                        label = {
                            Text(
                                when (mode) {
                                    VoiceLanguageMode.AUTO -> "Auto"
                                    VoiceLanguageMode.HINDI -> "Hindi"
                                    VoiceLanguageMode.HINGLISH -> "Hinglish"
                                    VoiceLanguageMode.ENGLISH -> "English"
                                }
                            )
                        }
                    )
                }
            }

            // Speech Rate & Volume Sliders
            Card(modifier = Modifier.fillMaxWidth()) {
                Column(
                    modifier = Modifier.padding(14.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    Text(
                        text = "Speech Rate: ${(uiState.settings.speechRate * 10f).roundToInt() / 10f}x",
                        style = MaterialTheme.typography.labelLarge
                    )
                    Slider(
                        value = uiState.settings.speechRate,
                        onValueChange = { rate ->
                            voiceViewModel.updateSettings { it.copy(speechRate = rate) }
                        },
                        valueRange = 0.5f..2.0f
                    )

                    Text(
                        text = "TTS Volume: ${(uiState.settings.volume * 100f).roundToInt()}%",
                        style = MaterialTheme.typography.labelLarge
                    )
                    Slider(
                        value = uiState.settings.volume,
                        onValueChange = { vol ->
                            voiceViewModel.updateSettings { it.copy(volume = vol) }
                        },
                        valueRange = 0.0f..1.0f
                    )

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Text("Speak Responses (TTS)", style = MaterialTheme.typography.bodyMedium)
                        Switch(
                            checked = uiState.settings.autoSpeak,
                            onCheckedChange = { enabled ->
                                voiceViewModel.updateSettings { it.copy(autoSpeak = enabled) }
                            }
                        )
                    }

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Text("Continuous Conversation Loop", style = MaterialTheme.typography.bodyMedium)
                        Switch(
                            checked = uiState.settings.handsFree,
                            onCheckedChange = { enabled ->
                                voiceViewModel.updateSettings { it.copy(handsFree = enabled) }
                            }
                        )
                    }
                }
            }

            // Scoped Storage Document & Image Intelligence Card
            Card(modifier = Modifier.fillMaxWidth()) {
                Column(
                    modifier = Modifier.padding(14.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp)
                ) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text(
                                text = "Documents & Image Intelligence",
                                style = MaterialTheme.typography.titleSmall,
                                fontWeight = FontWeight.Bold
                            )
                            Text(
                                text = "Scoped Storage picker (no broad storage permission required)",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant
                            )
                        }
                        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            if (multimodalState.isUploading || multimodalState.activeFileOperationId != null) {
                                OutlinedButton(onClick = { multimodalViewModel.cancelActiveOperation() }) {
                                    Text("Cancel")
                                }
                            }
                            Button(
                                onClick = {
                                    documentPickerLauncher.launch(
                                        CompanionAttachmentValidator.SCOPED_PICKER_MIME_TYPES
                                    )
                                },
                                enabled = uiState.isPaired &&
                                    !multimodalState.isUploading &&
                                    uiState.sessionState != VoiceSessionState.EMERGENCY_LOCKED
                            ) {
                                Text(if (multimodalState.isUploading) "Uploading…" else "Attach File")
                            }
                        }
                    }

                    if (!multimodalState.statusMessage.isNullOrBlank()) {
                        Text(
                            text = multimodalState.statusMessage!!,
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.primary
                        )
                    }

                    if (!multimodalState.errorMessage.isNullOrBlank()) {
                        Surface(
                            color = MaterialTheme.colorScheme.errorContainer,
                            shape = MaterialTheme.shapes.small,
                            modifier = Modifier.fillMaxWidth()
                        ) {
                            Text(
                                text = multimodalState.errorMessage!!,
                                color = MaterialTheme.colorScheme.onErrorContainer,
                                style = MaterialTheme.typography.bodySmall,
                                modifier = Modifier.padding(10.dp)
                            )
                        }
                    }

                    if (multimodalState.files.isNotEmpty()) {
                        OutlinedTextField(
                            value = docQuestionInput,
                            onValueChange = { docQuestionInput = it },
                            label = { Text("Optional question for Q&A") },
                            placeholder = { Text("Ask about your attached document or image…") },
                            modifier = Modifier.fillMaxWidth(),
                            singleLine = true
                        )

                        multimodalState.files.take(4).forEach { item ->
                            Surface(
                                color = MaterialTheme.colorScheme.surfaceVariant,
                                shape = MaterialTheme.shapes.small,
                                modifier = Modifier.fillMaxWidth()
                            ) {
                                Column(
                                    modifier = Modifier.padding(10.dp),
                                    verticalArrangement = Arrangement.spacedBy(6.dp)
                                ) {
                                    Row(
                                        modifier = Modifier.fillMaxWidth(),
                                        horizontalArrangement = Arrangement.SpaceBetween,
                                        verticalAlignment = Alignment.CenterVertically
                                    ) {
                                        Column(modifier = Modifier.weight(1f)) {
                                            Text(
                                                text = item.filename,
                                                style = MaterialTheme.typography.labelLarge,
                                                fontWeight = FontWeight.SemiBold
                                            )
                                            Text(
                                                text = "${item.detectedFormat.uppercase()} · ${(item.sizeBytes / 1024).coerceAtLeast(1)} KB · ${item.processingStatus}",
                                                style = MaterialTheme.typography.bodySmall
                                            )
                                        }
                                        TextButton(
                                            onClick = { multimodalViewModel.deleteFile(item.fileId) }
                                        ) {
                                            Text("Delete", color = MaterialTheme.colorScheme.error)
                                        }
                                    }

                                    Row(
                                        modifier = Modifier.fillMaxWidth(),
                                        horizontalArrangement = Arrangement.spacedBy(6.dp)
                                    ) {
                                        OutlinedButton(
                                            onClick = {
                                                multimodalViewModel.analyzeFile(item.fileId, "summarize")
                                            },
                                            enabled = multimodalState.activeFileOperationId == null
                                        ) {
                                            Text("Summarize")
                                        }
                                        OutlinedButton(
                                            onClick = {
                                                val q = docQuestionInput.trim().ifEmpty {
                                                    "Extract the key points and facts."
                                                }
                                                multimodalViewModel.analyzeFile(item.fileId, "qa", question = q)
                                            },
                                            enabled = multimodalState.activeFileOperationId == null
                                        ) {
                                            Text("Ask Q&A")
                                        }
                                        if (item.mediaCategory == "image") {
                                            OutlinedButton(
                                                onClick = {
                                                    multimodalViewModel.analyzeFile(item.fileId, "ocr")
                                                },
                                                enabled = multimodalState.activeFileOperationId == null
                                            ) {
                                                Text("OCR")
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }

                    val analysis = multimodalState.analysisResult
                    if (analysis != null) {
                        HorizontalDivider()
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically
                        ) {
                            Text(
                                text = "Analysis Result (${analysis.mode.uppercase()})",
                                style = MaterialTheme.typography.labelLarge,
                                color = MaterialTheme.colorScheme.primary
                            )
                            TextButton(onClick = { multimodalViewModel.clearAnalysisResult() }) {
                                Text("Close")
                            }
                        }
                        Text(
                            text = analysis.analysis,
                            style = MaterialTheme.typography.bodyMedium
                        )
                    }
                }
            }

            // Privacy Guarantee Note
            Text(
                text = "Privacy: Microphone activates only when you tap Speak/PTT (paused immediately on background). Audio frames are not saved to disk.",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant
            )
        }
    }

    // Mutating Command Confirmation Gate Dialog
    val pending = uiState.pendingConfirmation
    if (pending != null) {
        AlertDialog(
            onDismissRequest = { voiceViewModel.cancelPendingAction() },
            title = { Text("Confirm Voice Action") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text(pending.summary)
                    Text(
                        text = "Intent: ${pending.intentType} · Scope: ${pending.requiredScope}",
                        style = MaterialTheme.typography.bodySmall
                    )
                }
            },
            confirmButton = {
                Button(onClick = { voiceViewModel.confirmPendingAction() }) {
                    Text("Confirm")
                }
            },
            dismissButton = {
                TextButton(onClick = { voiceViewModel.cancelPendingAction() }) {
                    Text("Cancel")
                }
            }
        )
    }
}
