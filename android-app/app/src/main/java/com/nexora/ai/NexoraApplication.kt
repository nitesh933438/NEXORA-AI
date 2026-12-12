package com.nexora.ai

import android.app.Application
import android.content.Context
import com.nexora.ai.data.api.ApiClient
import com.nexora.ai.security.SecureStorage

class NexoraApplication : Application() {

    val secureStorage: SecureStorage by lazy {
        SecureStorage(applicationContext)
    }

    val apiClient: ApiClient by lazy {
        ApiClient(
            isDebug = BuildConfig.DEBUG,
            secureStorage = secureStorage,
            tokenProvider = { secureStorage.getToken(KEY_AUTH_TOKEN) }
        ).apply {
            val savedBaseUrl = secureStorage.getToken(KEY_BASE_URL)
            if (!savedBaseUrl.isNullOrBlank()) {
                updateBaseUrl(savedBaseUrl)
            }
        }
    }

    override fun onCreate() {
        super.onCreate()
        instance = this
    }

    companion object {
        const val KEY_AUTH_TOKEN = "auth_token"
        const val KEY_DEVICE_ID = "device_id"
        const val KEY_BASE_URL = "server_base_url"
        const val KEY_PENDING_REVOCATION_DEVICE_ID = "pending_revocation_device_id"

        lateinit var instance: NexoraApplication
            private set

        fun resolveDependencies(context: Context): Pair<ApiClient, SecureStorage> {
            val app = context.applicationContext as? NexoraApplication
            return if (app != null) {
                app.apiClient to app.secureStorage
            } else {
                val storage = SecureStorage(context.applicationContext)
                val client = ApiClient(
                    isDebug = BuildConfig.DEBUG,
                    secureStorage = storage,
                    tokenProvider = { storage.getToken(KEY_AUTH_TOKEN) }
                )
                val savedBaseUrl = storage.getToken(KEY_BASE_URL)
                if (!savedBaseUrl.isNullOrBlank()) {
                    client.updateBaseUrl(savedBaseUrl)
                }
                client to storage
            }
        }
    }
}
