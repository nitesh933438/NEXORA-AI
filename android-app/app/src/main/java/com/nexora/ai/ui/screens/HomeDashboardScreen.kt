package com.nexora.ai.ui.screens

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.material3.*
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.navigation.NavController
import com.nexora.ai.NexoraApplication
import com.nexora.ai.navigation.Screen

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun HomeDashboardScreen(navController: NavController) {
    val context = LocalContext.current
    val (apiClient, secureStorage) = remember(context) {
        NexoraApplication.resolveDependencies(context)
    }
    val isPaired = remember(secureStorage) {
        !secureStorage.getToken(NexoraApplication.KEY_AUTH_TOKEN).isNullOrBlank()
    }
    val pinnedFp = remember(apiClient) {
        apiClient.getPinnedFingerprint()
    }

    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text("Nexora AI Companion") },
                colors = TopAppBarDefaults.topAppBarColors(
                    containerColor = MaterialTheme.colorScheme.surface
                )
            )
        }
    ) { paddingValues ->
        LazyColumn(
            modifier = Modifier
                .fillMaxSize()
                .padding(paddingValues)
                .padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(16.dp)
        ) {
            item {
                Card(
                    modifier = Modifier.fillMaxWidth(),
                    colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface)
                ) {
                    Column(
                        modifier = Modifier.padding(16.dp),
                        verticalArrangement = Arrangement.spacedBy(8.dp)
                    ) {
                        Text("Connection & Pairing Status", style = MaterialTheme.typography.titleMedium)
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween
                        ) {
                            Text(if (isPaired) "Companion Credential: Paired" else "Companion Credential: Not Paired")
                            Badge { Text(if (isPaired) "Paired" else "Unpaired") }
                        }
                        Text(
                            text = "Endpoint: ${apiClient.baseUrl}",
                            style = MaterialTheme.typography.bodySmall
                        )
                        Text(
                            text = if (!pinnedFp.isNullOrBlank()) {
                                "TLS Pin: Enrolled (${pinnedFp.take(16)}...)"
                            } else {
                                "TLS Pin: System CAs / Not enrolled"
                            },
                            style = MaterialTheme.typography.bodySmall
                        )
                    }
                }
            }
            item {
                Text("Quick Navigation", style = MaterialTheme.typography.titleLarge)
            }
            item {
                Button(
                    onClick = { navController.navigate(Screen.PcDiscovery.route) },
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Text("Find NEXORA PCs (Wi-Fi)")
                }
            }
            item {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    Button(
                        onClick = { navController.navigate(Screen.Pairing.route) },
                        modifier = Modifier.weight(1.8f)
                    ) {
                        Text("Pair Device")
                    }
                    Button(
                        onClick = { navController.navigate(Screen.Assistant.route) },
                        modifier = Modifier.weight(1.8f)
                    ) {
                        Text("AI Chat")
                    }
                }
            }
            item {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    OutlinedButton(
                        onClick = { navController.navigate(Screen.ConnectedPc.route) },
                        modifier = Modifier.weight(1f)
                    ) {
                        Text("PC Control")
                    }
                    OutlinedButton(
                        onClick = { navController.navigate(Screen.Automation.route) },
                        modifier = Modifier.weight(1f)
                    ) {
                        Text("Automation")
                    }
                }
            }
            item {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    OutlinedButton(
                        onClick = { navController.navigate(Screen.Tasks.route) },
                        modifier = Modifier.weight(1f)
                    ) {
                        Text("Tasks")
                    }
                    OutlinedButton(
                        onClick = { navController.navigate(Screen.Settings.route) },
                        modifier = Modifier.weight(1f)
                    ) {
                        Text("Settings")
                    }
                }
            }
        }
    }
}
