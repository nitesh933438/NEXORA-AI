package com.nexora.ai

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.enableEdgeToEdge
import androidx.activity.compose.setContent
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.navigation.compose.rememberNavController
import com.nexora.ai.navigation.NavGraph
import com.nexora.ai.ui.theme.NexoraAITheme
import com.nexora.ai.ui.theme.NexoraThemeMode

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // Android 15+ enforces edge-to-edge for apps targeting API 35+.
        // Compose Scaffold content insets keep interactive content clear of system bars.
        enableEdgeToEdge()
        setContent {
            val uiPreferences = remember {
                getSharedPreferences("nexora_ui_preferences", MODE_PRIVATE)
            }
            var themeMode by remember {
                mutableStateOf(NexoraThemeMode.fromStorage(uiPreferences.getString("theme_mode", "system")))
            }
            val systemDarkTheme = isSystemInDarkTheme()
            val darkTheme = themeMode.resolveDarkTheme(systemDarkTheme)

            NexoraAITheme(darkTheme = darkTheme) {
                Surface(
                    modifier = Modifier.fillMaxSize(),
                    color = MaterialTheme.colorScheme.background
                ) {
                    val navController = rememberNavController()
                    NavGraph(
                        navController = navController,
                        themeMode = themeMode.storageValue,
                        onThemeModeChange = { nextMode ->
                            val selectedMode = NexoraThemeMode.fromStorage(nextMode)
                            themeMode = selectedMode
                            uiPreferences.edit().putString("theme_mode", selectedMode.storageValue).apply()
                        }
                    )
                }
            }
        }
    }
}
