package com.nexora.ai

import com.nexora.ai.ui.theme.NexoraThemeMode
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ThemeModeTest {
    @Test
    fun systemModeFollowsDeviceAppearance() {
        assertTrue(NexoraThemeMode.SYSTEM.resolveDarkTheme(systemIsDark = true))
        assertFalse(NexoraThemeMode.SYSTEM.resolveDarkTheme(systemIsDark = false))
    }

    @Test
    fun explicitModesOverrideDeviceAppearance() {
        assertTrue(NexoraThemeMode.DARK.resolveDarkTheme(systemIsDark = false))
        assertFalse(NexoraThemeMode.LIGHT.resolveDarkTheme(systemIsDark = true))
    }

    @Test
    fun unknownStoredValueFallsBackToSystem() {
        assertEquals(NexoraThemeMode.SYSTEM, NexoraThemeMode.fromStorage("unexpected"))
        assertEquals(NexoraThemeMode.SYSTEM, NexoraThemeMode.fromStorage(null))
    }
}
