package com.nexora.ai

import com.nexora.ai.navigation.Screen
import org.junit.Assert.assertEquals
import org.junit.Test

class NavigationTest {

    @Test
    fun testScreenRoutes() {
        assertEquals("home", Screen.Home.route)
        assertEquals("assistant", Screen.Assistant.route)
        assertEquals("pairing", Screen.Pairing.route)
        assertEquals("connected_pc", Screen.ConnectedPc.route)
        assertEquals("tasks", Screen.Tasks.route)
        assertEquals("automation", Screen.Automation.route)
        assertEquals("settings", Screen.Settings.route)
    }
}
