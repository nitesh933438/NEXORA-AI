package com.nexora.ai.ui.screens

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.navigation.NavController
import com.nexora.ai.NexoraApplication
import com.nexora.ai.data.api.ApiClient
import com.nexora.ai.navigation.Screen

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SettingsScreen(
    navController: NavController,
    themeMode: String,
    onThemeModeChange: (String) -> Unit
) {
    val context = LocalContext.current
    val (apiClient, secureStorage) = remember(context) {
        NexoraApplication.resolveDependencies(context)
    }

    var backendUrl by remember { mutableStateOf(apiClient.baseUrl) }
    var certFingerprint by remember { mutableStateOf(apiClient.getPinnedFingerprint() ?: "") }
    var saveFeedback by remember { mutableStateOf<String?>(null) }
    var pinFeedback by remember { mutableStateOf<String?>(null) }
    val isPaired = remember(secureStorage) {
        !secureStorage.getToken(NexoraApplication.KEY_AUTH_TOKEN).isNullOrBlank()
    }

    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text("Settings & Configuration") },
                navigationIcon = {
                    TextButton(onClick = { navController.popBackStack() }) {
                        Text("Back")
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
            verticalArrangement = Arrangement.spacedBy(16.dp)
        ) {
            Text("Nexora AI Companion Settings", style = MaterialTheme.typography.titleLarge)

            Text("Appearance", style = MaterialTheme.typography.titleMedium)
            Text(
                "Choose how NEXORA looks on this device.",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant
            )
            listOf("system", "light", "dark").forEach { option ->
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clickable { onThemeModeChange(option) }
                        .padding(vertical = 3.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    RadioButton(
                        selected = themeMode == option,
                        onClick = { onThemeModeChange(option) }
                    )
                    Column(modifier = Modifier.padding(start = 8.dp)) {
                        Text(
                            text = when (option) {
                                "light" -> "Light"
                                "dark" -> "Dark"
                                else -> "Follow device"
                            },
                            style = MaterialTheme.typography.bodyLarge
                        )
                        Text(
                            text = when (option) {
                                "light" -> "Use the light NEXORA palette."
                                "dark" -> "Use the dark NEXORA palette."
                                else -> "Match your Android system appearance."
                            },
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant
                        )
                    }
                }
            }

            HorizontalDivider()

            OutlinedButton(
                onClick = { navController.navigate(Screen.PcDiscovery.route) },
                modifier = Modifier.fillMaxWidth()
            ) {
                Text("Find NEXORA PCs on Wi-Fi")
            }

            OutlinedTextField(
                value = backendUrl,
                onValueChange = {
                    backendUrl = it
                    saveFeedback = null
                },
                label = { Text("Backend URL") },
                placeholder = { Text("https://api.nexora.ai/") },
                singleLine = true,
                modifier = Modifier.fillMaxWidth()
            )
            Button(
                onClick = {
                    val trimmed = backendUrl.trim()
                    if (apiClient.updateBaseUrl(trimmed)) {
                        secureStorage.saveToken(NexoraApplication.KEY_BASE_URL, apiClient.baseUrl)
                        backendUrl = apiClient.baseUrl
                        saveFeedback = "Backend URL saved."
                    } else {
                        saveFeedback = "Use a valid HTTPS URL, or HTTP only for localhost or 10.0.2.2 development."
                    }
                },
                modifier = Modifier.fillMaxWidth()
            ) {
                Text("Save Backend URL")
            }
            if (saveFeedback != null) {
                Text(
                    text = saveFeedback!!,
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.primary
                )
            }

            HorizontalDivider()

            Text("TLS Certificate Fingerprint Pinning", style = MaterialTheme.typography.titleMedium)
            Text(
                "Enter the 64-character SHA-256 certificate fingerprint displayed on your Windows PC to bind TLS trust to your local server certificate.",
                style = MaterialTheme.typography.bodySmall
            )
            OutlinedTextField(
                value = certFingerprint,
                onValueChange = {
                    certFingerprint = it
                    pinFeedback = null
                },
                label = { Text("Pinned Certificate SHA-256 (64 hex chars)") },
                placeholder = { Text("e.g. a1b2c3d4...") },
                singleLine = true,
                modifier = Modifier.fillMaxWidth()
            )
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                Button(
                    onClick = {
                        val normalized = ApiClient.normalizeSha256Fingerprint(certFingerprint)
                        if (normalized != null) {
                            apiClient.pinCertificateFingerprint(normalized)
                            certFingerprint = normalized
                            pinFeedback = "Certificate SHA-256 fingerprint enrolled and pinned."
                        } else {
                            pinFeedback = "Invalid SHA-256 fingerprint. Enter 64 hexadecimal characters."
                        }
                    },
                    modifier = Modifier.weight(1f)
                ) {
                    Text("Save TLS Pin")
                }
                OutlinedButton(
                    onClick = {
                        apiClient.clearPinnedFingerprint()
                        certFingerprint = ""
                        pinFeedback = "Pinned certificate fingerprint cleared."
                    },
                    modifier = Modifier.weight(1f)
                ) {
                    Text("Clear TLS Pin")
                }
            }
            if (pinFeedback != null) {
                Text(
                    text = pinFeedback!!,
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.primary
                )
            }

            HorizontalDivider()
            val pendingRevocationId = remember(secureStorage) {
                secureStorage.getToken(NexoraApplication.KEY_PENDING_REVOCATION_DEVICE_ID)
            }
            Text(
                text = when {
                    !pendingRevocationId.isNullOrBlank() -> "Pairing Credential: Server revocation pending"
                    isPaired -> "Pairing Credential: Stored securely"
                    else -> "Pairing Credential: Not paired"
                },
                style = MaterialTheme.typography.bodyMedium
            )
            if (isPaired || !pendingRevocationId.isNullOrBlank()) {
                OutlinedButton(
                    onClick = { navController.navigate(Screen.Pairing.route) },
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Text(
                        if (!pendingRevocationId.isNullOrBlank()) {
                            "Complete Pending Server Revocation"
                        } else {
                            "Manage Pairing & Unpair Device"
                        }
                    )
                }
            }
            Text("Version: 1.0.0 (Phase 24 Hardened Companion)", style = MaterialTheme.typography.bodyMedium)
        }
    }
}
