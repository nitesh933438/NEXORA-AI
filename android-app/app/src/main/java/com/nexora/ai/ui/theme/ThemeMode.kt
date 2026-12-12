package com.nexora.ai.ui.theme

/** Persistable appearance choice for the Android companion. */
enum class NexoraThemeMode(val storageValue: String) {
    SYSTEM("system"),
    LIGHT("light"),
    DARK("dark");

    fun resolveDarkTheme(systemIsDark: Boolean): Boolean = when (this) {
        SYSTEM -> systemIsDark
        LIGHT -> false
        DARK -> true
    }

    companion object {
        fun fromStorage(value: String?): NexoraThemeMode =
            entries.firstOrNull { it.storageValue == value } ?: SYSTEM
    }
}
