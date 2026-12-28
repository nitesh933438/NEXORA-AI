package com.nexora.ai.discovery

import android.content.Context
import android.net.nsd.NsdManager
import android.net.nsd.NsdServiceInfo
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.navigation.NavController
import com.nexora.ai.NexoraApplication
import com.nexora.ai.data.api.ApiClient
import com.nexora.ai.navigation.Screen

data class DiscoveredPc(
    val serviceName: String,
    val host: String,
    val port: Int,
    val secureEndpoint: String,
    val hostname: String
)

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun PcDiscoveryScreen(navController: NavController) {
    val context = LocalContext.current
    val (apiClient, secureStorage) = remember(context) {
        NexoraApplication.resolveDependencies(context)
    }

    var isSearching by remember { mutableStateOf(false) }
    var discoveredPcs by remember { mutableStateOf(listOf<DiscoveredPc>()) }
    var discoveryError by remember { mutableStateOf<String?>(null) }
    var pendingEnrollmentPc by remember { mutableStateOf<DiscoveredPc?>(null) }
    var fingerprintInput by remember { mutableStateOf("") }
    var enrollmentError by remember { mutableStateOf<String?>(null) }

    val nsdManager = remember {
        context.getSystemService(Context.NSD_SERVICE) as? NsdManager
    }

    var discoveryListener by remember { mutableStateOf<NsdManager.DiscoveryListener?>(null) }

    fun startDiscovery() {
        if (nsdManager == null) {
            discoveryError = "Network Service Discovery (NSD) is not available on this device."
            return
        }
        val mainExecutor = ContextCompat.getMainExecutor(context)
        discoveredPcs = emptyList()
        discoveryError = null
        isSearching = true

        val listener = object : NsdManager.DiscoveryListener {
            override fun onDiscoveryStarted(serviceType: String) {}

            override fun onServiceFound(serviceInfo: NsdServiceInfo) {
                if (serviceInfo.serviceType.contains("_nexora")) {
                    @Suppress("DEPRECATION")
                    nsdManager.resolveService(serviceInfo, object : NsdManager.ResolveListener {
                        override fun onResolveFailed(serviceInfo: NsdServiceInfo, errorCode: Int) {}

                        override fun onServiceResolved(resolvedInfo: NsdServiceInfo) {
                            @Suppress("DEPRECATION")
                            val host = resolvedInfo.host?.hostAddress ?: return
                            val port = resolvedInfo.port
                            val name = resolvedInfo.serviceName
                            val endpointHost = if (host.contains(':')) "[$host]" else host
                            val endpoint = "https://$endpointHost:$port/"
                            @Suppress("DEPRECATION")
                            val pc = DiscoveredPc(
                                serviceName = name,
                                host = host,
                                port = port,
                                secureEndpoint = endpoint,
                                hostname = resolvedInfo.host?.hostName ?: host
                            )
                            mainExecutor.execute {
                                if (discoveredPcs.none {
                                        it.host == host && it.port == port && it.serviceName.equals(name, ignoreCase = true)
                                    }) {
                                    discoveredPcs = discoveredPcs + pc
                                }
                            }
                        }
                    })
                }
            }

            override fun onServiceLost(serviceInfo: NsdServiceInfo) {
                val serviceName = serviceInfo.serviceName
                mainExecutor.execute {
                    discoveredPcs = discoveredPcs.filter { !it.serviceName.equals(serviceName, ignoreCase = true) }
                }
            }

            override fun onDiscoveryStopped(serviceType: String) {
                mainExecutor.execute {
                    isSearching = false
                }
            }

            override fun onStartDiscoveryFailed(serviceType: String, errorCode: Int) {
                mainExecutor.execute {
                    discoveryError = "Discovery start failed (error code $errorCode)."
                    isSearching = false
                }
                try {
                    nsdManager.stopServiceDiscovery(this)
                } catch (_: Exception) {}
            }

            override fun onStopDiscoveryFailed(serviceType: String, errorCode: Int) {
                mainExecutor.execute {
                    isSearching = false
                }
                try {
                    nsdManager.stopServiceDiscovery(this)
                } catch (_: Exception) {}
            }
        }

        discoveryListener = listener
        try {
            nsdManager.discoverServices("_nexora._tcp.", NsdManager.PROTOCOL_DNS_SD, listener)
        } catch (e: Exception) {
            discoveryError = e.message ?: "Failed to discover local NEXORA PCs."
            isSearching = false
        }
    }

    fun stopDiscovery() {
        if (nsdManager != null && discoveryListener != null) {
            try {
                nsdManager.stopServiceDiscovery(discoveryListener)
            } catch (_: Exception) {}
            discoveryListener = null
        }
        isSearching = false
    }

    DisposableEffect(Unit) {
        startDiscovery()
        onDispose {
            stopDiscovery()
        }
    }

    pendingEnrollmentPc?.let { selectedPc ->
        AlertDialog(
            onDismissRequest = {
                pendingEnrollmentPc = null
                enrollmentError = null
            },
            title = { Text("Verify PC TLS Certificate") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(
                        "mDNS discovery does not establish trust automatically. Compare and enter the 64-character SHA-256 certificate fingerprint displayed on '${selectedPc.serviceName}' (${selectedPc.secureEndpoint}), or leave blank only if using a system-trusted CA."
                    )
                    OutlinedTextField(
                        value = fingerprintInput,
                        onValueChange = {
                            fingerprintInput = it
                            enrollmentError = null
                        },
                        label = { Text("Certificate SHA-256 Fingerprint") },
                        placeholder = { Text("64 hex characters (optional if system CA)") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth()
                    )
                    enrollmentError?.let { err ->
                        Text(err, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
                    }
                }
            },
            confirmButton = {
                Button(
                    onClick = {
                        if (!apiClient.updateBaseUrl(selectedPc.secureEndpoint)) {
                            enrollmentError = "This PC endpoint is not a valid HTTPS address. Pairing was stopped."
                            return@Button
                        }
                        val trimmedFp = fingerprintInput.trim()
                        if (trimmedFp.isNotEmpty()) {
                            val normalized = ApiClient.normalizeSha256Fingerprint(trimmedFp)
                            if (normalized == null) {
                                enrollmentError = "Invalid SHA-256 fingerprint. Provide 64 hexadecimal characters (colons allowed)."
                                return@Button
                            }
                            apiClient.pinCertificateFingerprint(normalized)
                        }
                        secureStorage.saveToken(NexoraApplication.KEY_BASE_URL, apiClient.baseUrl)
                        pendingEnrollmentPc = null
                        enrollmentError = null
                        navController.navigate(Screen.Pairing.route)
                    }
                ) {
                    Text("Confirm & Proceed to QR Pairing")
                }
            },
            dismissButton = {
                TextButton(
                    onClick = {
                        pendingEnrollmentPc = null
                        enrollmentError = null
                    }
                ) {
                    Text("Cancel")
                }
            }
        )
    }

    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text("Find NEXORA PCs (Wi-Fi)") },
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
                .padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(16.dp),
            horizontalAlignment = Alignment.CenterHorizontally
        ) {
            Text("Local Wi-Fi PC Discovery", style = MaterialTheme.typography.titleLarge)
            Text(
                "Searching for NEXORA AI backend instances on your local Wi-Fi network...",
                style = MaterialTheme.typography.bodyMedium
            )

            if (isSearching) {
                Row(
                    horizontalArrangement = Arrangement.spacedBy(12.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    CircularProgressIndicator(modifier = Modifier.size(24.dp))
                    Text("Searching for NEXORA PCs...")
                }
            }

            if (discoveryError != null) {
                Text(discoveryError!!, color = MaterialTheme.colorScheme.error)
            }

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                Button(
                    onClick = { if (isSearching) stopDiscovery() else startDiscovery() },
                    modifier = Modifier.weight(1f)
                ) {
                    Text(if (isSearching) "Stop Searching" else "Search Again")
                }
                OutlinedButton(
                    onClick = { navController.navigate(Screen.Pairing.route) },
                    modifier = Modifier.weight(1f)
                ) {
                    Text("Manual QR Pairing")
                }
            }

            HorizontalDivider()

            if (discoveredPcs.isEmpty()) {
                Text(
                    if (isSearching) "Listening for local PCs..." else "No NEXORA PCs found on this Wi-Fi network.",
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant
                )
            } else {
                Text("Discovered PCs (${discoveredPcs.size}):", style = MaterialTheme.typography.titleMedium)
                LazyColumn(
                    modifier = Modifier
                        .fillMaxWidth()
                        .weight(1f),
                    verticalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    items(discoveredPcs) { pc ->
                        Card(
                            modifier = Modifier.fillMaxWidth()
                        ) {
                            Column(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .padding(16.dp),
                                verticalArrangement = Arrangement.spacedBy(8.dp)
                            ) {
                                Text(pc.serviceName, style = MaterialTheme.typography.titleMedium)
                                Text("Endpoint: ${pc.secureEndpoint}", style = MaterialTheme.typography.bodySmall)
                                Text(
                                    "HTTPS Endpoint (Requires TLS Fingerprint Verification or System CA)",
                                    style = MaterialTheme.typography.labelSmall,
                                    color = MaterialTheme.colorScheme.primary
                                )
                                Button(
                                    onClick = {
                                        fingerprintInput = apiClient.getPinnedFingerprintForEndpoint(pc.secureEndpoint) ?: ""
                                        enrollmentError = null
                                        pendingEnrollmentPc = pc
                                    },
                                    modifier = Modifier.fillMaxWidth()
                                ) {
                                    Text("Verify TLS & Pair")
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
