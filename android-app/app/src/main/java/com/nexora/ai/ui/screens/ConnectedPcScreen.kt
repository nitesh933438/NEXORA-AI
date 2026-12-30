package com.nexora.ai.ui.screens

import android.app.Activity
import android.content.Context
import android.content.ContextWrapper
import androidx.compose.foundation.gestures.detectDragGestures
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalLifecycleOwner
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.navigation.NavController
import com.nexora.ai.NexoraApplication
import com.nexora.ai.navigation.Screen
import com.nexora.ai.remote.RemoteSessionSummary
import com.nexora.ai.remote.RemoteState
import com.nexora.ai.remote.RemoteViewModel
import com.nexora.ai.remote.RemoteViewModelFactory
import org.webrtc.RendererCommon
import org.webrtc.SurfaceViewRenderer
import org.webrtc.VideoTrack

private fun Context.findActivity(): Activity? {
    var ctx: Context? = this
    while (ctx is ContextWrapper) {
        if (ctx is Activity) return ctx
        ctx = ctx.baseContext
    }
    return null
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ConnectedPcScreen(
    navController: NavController,
    viewModel: RemoteViewModel = viewModel(
        factory = run {
            val ctx = LocalContext.current
            val (apiClient, secureStorage) = NexoraApplication.resolveDependencies(ctx)
            RemoteViewModelFactory(ctx, apiClient, secureStorage)
        }
    )
) {
    val context = LocalContext.current
    val lifecycleOwner = LocalLifecycleOwner.current
    val activity = remember(context) { context.findActivity() }
    var sessionAuthTokenInput by remember { mutableStateOf("") }

    LaunchedEffect(Unit) {
        viewModel.refreshSessions()
    }

    // Stop active streaming cleanly when app moves to background (while preserving across rotation)
    DisposableEffect(lifecycleOwner, activity) {
        val observer = LifecycleEventObserver { _, event ->
            if (event == Lifecycle.Event.ON_STOP && activity?.isChangingConfigurations != true) {
                if (viewModel.state is RemoteState.Joining ||
                    viewModel.state is RemoteState.Connecting ||
                    viewModel.state is RemoteState.Connected
                ) {
                    viewModel.stopViewing()
                }
            }
        }
        lifecycleOwner.lifecycle.addObserver(observer)
        onDispose {
            lifecycleOwner.lifecycle.removeObserver(observer)
        }
    }

    if (viewModel.showEmergencyStopDialog) {
        AlertDialog(
            onDismissRequest = { viewModel.dismissEmergencyStopDialog() },
            title = { Text("Confirm Global Emergency Stop") },
            text = {
                Text(
                    "Emergency Stop immediately terminates ALL active remote screen-sharing sessions, " +
                        "revokes remote permissions, and locks the NEXORA desktop agent until reset locally on the PC."
                )
            },
            confirmButton = {
                Button(
                    onClick = { viewModel.confirmEmergencyStop() },
                    enabled = !viewModel.isEmergencyStopInFlight,
                    colors = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.error)
                ) {
                    Text(if (viewModel.isEmergencyStopInFlight) "Stopping..." else "Trigger Emergency Stop")
                }
            },
            dismissButton = {
                TextButton(
                    onClick = { viewModel.dismissEmergencyStopDialog() },
                    enabled = !viewModel.isEmergencyStopInFlight
                ) {
                    Text("Cancel")
                }
            }
        )
    }

    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text("Connected PC Screen View") },
                navigationIcon = {
                    TextButton(onClick = { navController.popBackStack() }) {
                        Text("Back")
                    }
                },
                actions = {
                    if (viewModel.hasPairedCredential) {
                        TextButton(
                            onClick = { viewModel.requestEmergencyStop() },
                            enabled = !viewModel.isEmergencyStopInFlight
                        ) {
                            Text("Emergency Stop", color = MaterialTheme.colorScheme.error)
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
                .padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
            horizontalAlignment = Alignment.CenterHorizontally
        ) {
            viewModel.emergencyStopError?.let { stopErr ->
                Card(
                    modifier = Modifier.fillMaxWidth(),
                    colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.errorContainer)
                ) {
                    Column(
                        modifier = Modifier.padding(12.dp),
                        verticalArrangement = Arrangement.spacedBy(6.dp)
                    ) {
                        Text(
                            text = stopErr,
                            color = MaterialTheme.colorScheme.onErrorContainer,
                            style = MaterialTheme.typography.bodyMedium
                        )
                        TextButton(onClick = { viewModel.clearEmergencyStopError() }) {
                            Text("Dismiss")
                        }
                    }
                }
            }

            if (viewModel.emergencyStopped) {
                Card(
                    modifier = Modifier.fillMaxWidth(),
                    colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.errorContainer)
                ) {
                    Text(
                        text = "Global Emergency Stop is active on the PC. Reset it locally on NEXORA Desktop before starting new sessions.",
                        modifier = Modifier.padding(12.dp),
                        color = MaterialTheme.colorScheme.onErrorContainer,
                        style = MaterialTheme.typography.bodySmall
                    )
                }
            }

            when (val currentState = viewModel.state) {
                is RemoteState.Idle -> {
                    SessionDiscoverySection(
                        hasPairedCredential = viewModel.hasPairedCredential,
                        sessions = viewModel.sessions,
                        isLoading = viewModel.isLoadingSessions,
                        sessionsError = viewModel.sessionsError,
                        sessionAuthTokenInput = sessionAuthTokenInput,
                        onSessionAuthTokenChange = { sessionAuthTokenInput = it },
                        onRefresh = { viewModel.refreshSessions() },
                        onNavigateToPairing = { navController.navigate(Screen.Pairing.route) },
                        onJoinSession = { sid ->
                            viewModel.startViewing(
                                sessionId = sid,
                                sessionAuthToken = sessionAuthTokenInput.takeIf { it.isNotBlank() }
                            )
                        }
                    )
                }

                is RemoteState.Joining -> {
                    Spacer(modifier = Modifier.height(24.dp))
                    CircularProgressIndicator()
                    Text("Joining Remote Session...", style = MaterialTheme.typography.titleMedium)
                    Text(
                        "View-only mode enforced. Establishing authenticated companion session.",
                        style = MaterialTheme.typography.bodySmall
                    )
                    OutlinedButton(
                        onClick = { viewModel.stopViewing() },
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        Text("Disconnect")
                    }
                }

                is RemoteState.Connecting -> {
                    Spacer(modifier = Modifier.height(24.dp))
                    CircularProgressIndicator()
                    Text("Establishing View-Only Stream...", style = MaterialTheme.typography.titleMedium)
                    Text(currentState.statusLabel, style = MaterialTheme.typography.bodyMedium)
                    viewModel.activePrivacyNotice?.let { notice ->
                        Text(notice, style = MaterialTheme.typography.bodySmall)
                    }
                    OutlinedButton(
                        onClick = { viewModel.stopViewing() },
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        Text("Disconnect")
                    }
                }

                is RemoteState.Connected -> {
                    val sess = currentState.session
                    val isControlActive = sess.remoteControlEnabled && !viewModel.emergencyStopped
                    var keyboardInput by remember { mutableStateOf("") }
                    var videoSurfaceSize by remember { mutableStateOf(IntSize(1920, 1080)) }

                    Surface(
                        color = if (isControlActive) {
                            MaterialTheme.colorScheme.tertiaryContainer
                        } else {
                            MaterialTheme.colorScheme.surfaceVariant
                        },
                        shape = MaterialTheme.shapes.small,
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        Column(
                            modifier = Modifier.padding(10.dp),
                            verticalArrangement = Arrangement.spacedBy(4.dp)
                        ) {
                            Text(
                                text = when {
                                    isControlActive ->
                                        "REMOTE CONTROL ACTIVE (${if (sess.allowMouse) "Mouse " else ""}${if (sess.allowKeyboard) "Keyboard" else ""})".trim()
                                    sess.remoteControlRequested ->
                                        "CONTROL REQUESTED · Waiting for PC Owner Consent"
                                    else ->
                                        "Live Screen Stream Active (View-Only Mode)"
                                },
                                style = MaterialTheme.typography.titleSmall,
                                fontWeight = FontWeight.Bold,
                                color = if (isControlActive) {
                                    MaterialTheme.colorScheme.onTertiaryContainer
                                } else {
                                    MaterialTheme.colorScheme.primary
                                }
                            )
                            currentState.privacyNotice?.let { notice ->
                                Text(notice, style = MaterialTheme.typography.bodySmall)
                            }
                            viewModel.controlFeedback?.let { msg ->
                                Text(
                                    text = msg,
                                    style = MaterialTheme.typography.bodySmall,
                                    color = MaterialTheme.colorScheme.error
                                )
                            }
                        }
                    }

                    if (!isControlActive) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.spacedBy(8.dp)
                        ) {
                            OutlinedButton(
                                onClick = { viewModel.requestRemoteControl() },
                                enabled = !sess.remoteControlRequested && !viewModel.isRequestingControl && !viewModel.emergencyStopped,
                                modifier = Modifier.weight(1f)
                            ) {
                                Text(
                                    when {
                                        viewModel.isRequestingControl -> "Requesting..."
                                        sess.remoteControlRequested -> "Awaiting PC Consent"
                                        else -> "Request Remote Control"
                                    }
                                )
                            }
                            OutlinedButton(
                                onClick = { navController.navigate(Screen.Assistant.route) },
                                modifier = Modifier.weight(1f)
                            ) {
                                Text("JARVIS PC Commands")
                            }
                        }
                    }

                    Card(
                        modifier = Modifier
                            .fillMaxWidth()
                            .weight(1f)
                    ) {
                        Box(
                            modifier = Modifier
                                .fillMaxSize()
                                .onSizeChanged { videoSurfaceSize = it }
                                .then(
                                    if (isControlActive && sess.allowMouse) {
                                        Modifier
                                            .pointerInput(sess.sessionId, isControlActive, videoSurfaceSize) {
                                                detectTapGestures(
                                                    onTap = { offset ->
                                                        val w = videoSurfaceSize.width.coerceAtLeast(1)
                                                        val h = videoSurfaceSize.height.coerceAtLeast(1)
                                                        viewModel.sendNormalizedMouseEvent(
                                                            action = "click",
                                                            xNorm = offset.x / w,
                                                            yNorm = offset.y / h,
                                                            button = "left"
                                                        )
                                                    },
                                                    onDoubleTap = { offset ->
                                                        val w = videoSurfaceSize.width.coerceAtLeast(1)
                                                        val h = videoSurfaceSize.height.coerceAtLeast(1)
                                                        viewModel.sendNormalizedMouseEvent(
                                                            action = "double_click",
                                                            xNorm = offset.x / w,
                                                            yNorm = offset.y / h,
                                                            button = "left"
                                                        )
                                                    },
                                                    onLongPress = { offset ->
                                                        val w = videoSurfaceSize.width.coerceAtLeast(1)
                                                        val h = videoSurfaceSize.height.coerceAtLeast(1)
                                                        viewModel.sendNormalizedMouseEvent(
                                                            action = "click",
                                                            xNorm = offset.x / w,
                                                            yNorm = offset.y / h,
                                                            button = "right"
                                                        )
                                                    }
                                                )
                                            }
                                            .pointerInput(sess.sessionId, isControlActive, videoSurfaceSize) {
                                                detectDragGestures { change, _ ->
                                                    change.consume()
                                                    val w = videoSurfaceSize.width.coerceAtLeast(1)
                                                    val h = videoSurfaceSize.height.coerceAtLeast(1)
                                                    viewModel.sendNormalizedMouseEvent(
                                                        action = "move",
                                                        xNorm = change.position.x / w,
                                                        yNorm = change.position.y / h
                                                    )
                                                }
                                            }
                                    } else {
                                        Modifier
                                    }
                                ),
                            contentAlignment = Alignment.Center
                        ) {
                            val videoTrack = currentState.videoTrack
                            val eglContext = remember(currentState.session.sessionId) {
                                viewModel.getEglContext()
                            }
                            if (videoTrack != null && eglContext != null) {
                                WebRtcVideoSurface(
                                    videoTrack = videoTrack,
                                    eglContext = eglContext,
                                    modifier = Modifier.fillMaxSize()
                                )
                            } else {
                                Text(
                                    "Awaiting remote video track...",
                                    style = MaterialTheme.typography.bodyMedium
                                )
                            }
                        }
                    }

                    if (isControlActive) {
                        Text(
                            text = "Touchscreen: Tap = Click · Double-Tap = Double Click · Long-Press = Right Click · Drag = Move",
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant
                        )

                        if (sess.allowMouse) {
                            Row(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .horizontalScroll(rememberScrollState()),
                                horizontalArrangement = Arrangement.spacedBy(6.dp)
                            ) {
                                OutlinedButton(onClick = {
                                    viewModel.sendNormalizedMouseEvent(
                                        action = "scroll",
                                        xNorm = viewModel.lastCursorXNorm,
                                        yNorm = viewModel.lastCursorYNorm,
                                        deltaY = 3
                                    )
                                }) { Text("Scroll Up") }
                                OutlinedButton(onClick = {
                                    viewModel.sendNormalizedMouseEvent(
                                        action = "scroll",
                                        xNorm = viewModel.lastCursorXNorm,
                                        yNorm = viewModel.lastCursorYNorm,
                                        deltaY = -3
                                    )
                                }) { Text("Scroll Down") }
                                OutlinedButton(onClick = {
                                    viewModel.sendNormalizedMouseEvent(
                                        action = "click",
                                        xNorm = viewModel.lastCursorXNorm,
                                        yNorm = viewModel.lastCursorYNorm,
                                        button = "right"
                                    )
                                }) { Text("Right Click") }
                            }
                        }

                        if (sess.allowKeyboard) {
                            Row(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .horizontalScroll(rememberScrollState()),
                                horizontalArrangement = Arrangement.spacedBy(6.dp)
                            ) {
                                listOf(
                                    "Enter" to "Enter",
                                    "Tab" to "Tab",
                                    "Escape" to "Esc",
                                    "Backspace" to "Bksp",
                                    "Space" to "Space",
                                    "ArrowUp" to "↑",
                                    "ArrowDown" to "↓",
                                    "ArrowLeft" to "←",
                                    "ArrowRight" to "→"
                                ).forEach { (keyName, label) ->
                                    FilledTonalButton(onClick = { viewModel.sendKeyPress(keyName) }) {
                                        Text(label)
                                    }
                                }
                            }
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.spacedBy(8.dp),
                                verticalAlignment = Alignment.CenterVertically
                            ) {
                                OutlinedTextField(
                                    value = keyboardInput,
                                    onValueChange = { keyboardInput = it },
                                    label = { Text("Type text to PC") },
                                    singleLine = true,
                                    modifier = Modifier.weight(1f)
                                )
                                Button(
                                    onClick = {
                                        viewModel.sendTypedText(keyboardInput) {
                                            keyboardInput = ""
                                        }
                                    },
                                    enabled = keyboardInput.isNotBlank()
                                ) {
                                    Text("Type")
                                }
                            }
                        }
                    }

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp)
                    ) {
                        Button(
                            onClick = { viewModel.stopViewing() },
                            colors = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.secondary),
                            modifier = Modifier.weight(1f)
                        ) {
                            Text("Disconnect Session")
                        }
                        Button(
                            onClick = { viewModel.requestEmergencyStop() },
                            enabled = !viewModel.isEmergencyStopInFlight,
                            colors = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.error),
                            modifier = Modifier.weight(1f)
                        ) {
                            Text("Emergency Stop")
                        }
                    }
                }

                is RemoteState.Disconnected -> {
                    Text("Session Disconnected", style = MaterialTheme.typography.titleMedium)
                    Text(currentState.reason, style = MaterialTheme.typography.bodyMedium)
                    Button(
                        onClick = { viewModel.resetToIdle() },
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        Text("Back to Available Sessions")
                    }
                }

                is RemoteState.Error -> {
                    Text(
                        "Connection Error",
                        style = MaterialTheme.typography.titleMedium,
                        color = MaterialTheme.colorScheme.error
                    )
                    Text(currentState.message, style = MaterialTheme.typography.bodyMedium)
                    if (currentState.requiresRepairing) {
                        Button(
                            onClick = { navController.navigate(Screen.Pairing.route) },
                            modifier = Modifier.fillMaxWidth()
                        ) {
                            Text("Pair Device")
                        }
                    }
                    OutlinedButton(
                        onClick = { viewModel.resetToIdle() },
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        Text("Back to Sessions")
                    }
                }
            }
        }
    }
}

@Composable
private fun SessionDiscoverySection(
    hasPairedCredential: Boolean,
    sessions: List<RemoteSessionSummary>,
    isLoading: Boolean,
    sessionsError: String?,
    sessionAuthTokenInput: String,
    onSessionAuthTokenChange: (String) -> Unit,
    onRefresh: () -> Unit,
    onNavigateToPairing: () -> Unit,
    onJoinSession: (String) -> Unit
) {
    Column(
        modifier = Modifier.fillMaxSize(),
        verticalArrangement = Arrangement.spacedBy(12.dp)
    ) {
        Text("View Connected PC Screen", style = MaterialTheme.typography.titleLarge)
        Text(
            "Select an active view-only screen-sharing session created on your paired NEXORA Windows PC.",
            style = MaterialTheme.typography.bodyMedium
        )

        if (!hasPairedCredential) {
            Card(modifier = Modifier.fillMaxWidth()) {
                Column(
                    modifier = Modifier.padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp)
                ) {
                    Text("Device Not Paired", style = MaterialTheme.typography.titleMedium)
                    Text(
                        "Pair this Android device via QR code before viewing your desktop screen.",
                        style = MaterialTheme.typography.bodySmall
                    )
                    Button(
                        onClick = onNavigateToPairing,
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        Text("Pair Device")
                    }
                }
            }
            return
        }

        OutlinedTextField(
            value = sessionAuthTokenInput,
            onValueChange = onSessionAuthTokenChange,
            label = { Text("One-Time Session Token (Optional)") },
            singleLine = true,
            modifier = Modifier.fillMaxWidth()
        )

        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically
        ) {
            Text("Available PC Sessions", style = MaterialTheme.typography.titleMedium)
            OutlinedButton(onClick = onRefresh, enabled = !isLoading) {
                Text(if (isLoading) "Refreshing..." else "Refresh")
            }
        }

        if (sessionsError != null) {
            Text(
                text = sessionsError,
                color = MaterialTheme.colorScheme.error,
                style = MaterialTheme.typography.bodySmall
            )
        }

        if (isLoading && sessions.isEmpty()) {
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(vertical = 24.dp),
                contentAlignment = Alignment.Center
            ) {
                CircularProgressIndicator()
            }
        } else if (sessions.isEmpty()) {
            Card(modifier = Modifier.fillMaxWidth()) {
                Column(
                    modifier = Modifier.padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(6.dp)
                ) {
                    Text("No active screen-sharing sessions", style = MaterialTheme.typography.titleSmall)
                    Text(
                        "Start a screen-sharing session on your paired PC and tap Refresh.",
                        style = MaterialTheme.typography.bodySmall
                    )
                }
            }
        } else {
            LazyColumn(
                modifier = Modifier.fillMaxSize(),
                verticalArrangement = Arrangement.spacedBy(10.dp)
            ) {
                items(sessions, key = { it.sessionId }) { sess ->
                    val canJoin = sess.status == "awaiting_mobile" && !sess.emergencyStopped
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
                                Text(
                                    text = sess.deviceName ?: "Paired Desktop",
                                    style = MaterialTheme.typography.titleMedium
                                )
                                AssistChip(
                                    onClick = {},
                                    enabled = false,
                                    label = { Text("View-Only") }
                                )
                            }
                            Text(
                                text = "Session: ${sess.sessionId}",
                                style = MaterialTheme.typography.bodySmall
                            )
                            Text(
                                text = "Status: ${sess.status}",
                                style = MaterialTheme.typography.bodySmall
                            )
                            sess.expiresAtUtc?.let { exp ->
                                Text(
                                    text = "Expires: $exp",
                                    style = MaterialTheme.typography.bodySmall
                                )
                            }
                            sess.endReason?.takeIf { it.isNotBlank() }?.let { reason ->
                                Text(
                                    text = reason,
                                    style = MaterialTheme.typography.bodySmall,
                                    color = MaterialTheme.colorScheme.error
                                )
                            }
                            Button(
                                onClick = { onJoinSession(sess.sessionId) },
                                enabled = canJoin,
                                modifier = Modifier.fillMaxWidth()
                            ) {
                                Text(
                                    when {
                                        sess.emergencyStopped || sess.status == "emergency_stopped" -> "Locked (Emergency Stop)"
                                        sess.status == "awaiting_mobile" -> "Start View-Only Stream"
                                        sess.status == "active" -> "Already Active"
                                        else -> "Session ${sess.status}"
                                    }
                                )
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun WebRtcVideoSurface(
    videoTrack: VideoTrack,
    eglContext: org.webrtc.EglBase.Context,
    modifier: Modifier = Modifier
) {
    val context = LocalContext.current
    val renderer = remember(context, eglContext) {
        SurfaceViewRenderer(context).apply {
            init(eglContext, null)
            setScalingType(RendererCommon.ScalingType.SCALE_ASPECT_FIT)
            setEnableHardwareScaler(true)
            setMirror(false)
        }
    }

    DisposableEffect(videoTrack, renderer) {
        videoTrack.addSink(renderer)
        onDispose {
            try {
                videoTrack.removeSink(renderer)
            } catch (_: Exception) {
            }
            try {
                renderer.clearImage()
            } catch (_: Exception) {
            }
            try {
                renderer.release()
            } catch (_: Exception) {
            }
        }
    }

    AndroidView(
        factory = { renderer },
        modifier = modifier
    )
}
