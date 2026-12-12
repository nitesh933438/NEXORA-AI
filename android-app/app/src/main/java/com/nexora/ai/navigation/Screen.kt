package com.nexora.ai.navigation

sealed class Screen(val route: String) {
    object Home : Screen("home")
    object Assistant : Screen("assistant")
    object Pairing : Screen("pairing")
    object PcDiscovery : Screen("pc_discovery")
    object ConnectedPc : Screen("connected_pc")
    object Tasks : Screen("tasks")
    object Automation : Screen("automation")
    object Settings : Screen("settings")
}
