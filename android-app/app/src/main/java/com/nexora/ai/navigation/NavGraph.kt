package com.nexora.ai.navigation

import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInHorizontally
import androidx.compose.animation.slideOutHorizontally
import androidx.compose.animation.core.tween
import androidx.compose.runtime.Composable
import androidx.navigation.NavHostController
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import com.nexora.ai.discovery.PcDiscoveryScreen
import com.nexora.ai.ui.screens.AiAssistantScreen
import com.nexora.ai.ui.screens.AutomationScreen
import com.nexora.ai.ui.screens.ConnectedPcScreen
import com.nexora.ai.ui.screens.DevicePairingScreen
import com.nexora.ai.ui.screens.HomeDashboardScreen
import com.nexora.ai.ui.screens.SettingsScreen
import com.nexora.ai.ui.screens.TasksScreen

@Composable
fun NavGraph(
    navController: NavHostController,
    themeMode: String,
    onThemeModeChange: (String) -> Unit
) {
    NavHost(
        navController = navController,
        startDestination = Screen.Home.route,
        enterTransition = {
            fadeIn(animationSpec = tween(220)) + slideInHorizontally(
                initialOffsetX = { width -> width / 14 },
                animationSpec = tween(220)
            )
        },
        exitTransition = {
            fadeOut(animationSpec = tween(170)) + slideOutHorizontally(
                targetOffsetX = { width -> -width / 20 },
                animationSpec = tween(170)
            )
        },
        popEnterTransition = {
            fadeIn(animationSpec = tween(220)) + slideInHorizontally(
                initialOffsetX = { width -> -width / 14 },
                animationSpec = tween(220)
            )
        },
        popExitTransition = {
            fadeOut(animationSpec = tween(170)) + slideOutHorizontally(
                targetOffsetX = { width -> width / 20 },
                animationSpec = tween(170)
            )
        }
    ) {
        composable(Screen.Home.route) {
            HomeDashboardScreen(navController = navController)
        }
        composable(Screen.Assistant.route) {
            AiAssistantScreen(navController = navController)
        }
        composable(Screen.Pairing.route) {
            DevicePairingScreen(navController = navController)
        }
        composable(Screen.PcDiscovery.route) {
            PcDiscoveryScreen(navController = navController)
        }
        composable(Screen.ConnectedPc.route) {
            ConnectedPcScreen(navController = navController)
        }
        composable(Screen.Tasks.route) {
            TasksScreen(navController = navController)
        }
        composable(Screen.Automation.route) {
            AutomationScreen(navController = navController)
        }
        composable(Screen.Settings.route) {
            SettingsScreen(
                navController = navController,
                themeMode = themeMode,
                onThemeModeChange = onThemeModeChange
            )
        }
    }
}
