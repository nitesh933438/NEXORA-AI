package com.nexora.ai.data.api

import android.util.Log
import com.google.gson.GsonBuilder
import com.nexora.ai.security.SecureStorage
import okhttp3.Interceptor
import okhttp3.OkHttpClient
import okhttp3.logging.HttpLoggingInterceptor
import retrofit2.Retrofit
import retrofit2.converter.gson.GsonConverterFactory
import java.net.URI
import java.security.MessageDigest
import java.security.cert.X509Certificate
import java.util.concurrent.TimeUnit
import java.util.concurrent.ConcurrentHashMap
import javax.net.ssl.SSLContext
import javax.net.ssl.TrustManager
import javax.net.ssl.TrustManagerFactory
import javax.net.ssl.X509TrustManager

class ApiClient(
    private val isDebug: Boolean = false,
    private val secureStorage: SecureStorage? = null,
    private val tokenProvider: () -> String?
) {
    @Volatile
    var baseUrl: String = DEFAULT_BASE_URL
        private set

    // Pins are scoped to the exact origin (scheme + host + effective port), never globally.
    // This prevents a pin enrolled for one server from silently trusting another server.
    private val memoryPinnedFingerprints = ConcurrentHashMap<String, String>()

    private fun originOf(url: String): String {
        val parsed = URI(url)
        val scheme = parsed.scheme.lowercase()
        val host = parsed.host.lowercase()
        val port = if (parsed.port >= 0) parsed.port else if (scheme == "https") 443 else 80
        return "$scheme://$host:$port"
    }

    private fun currentOrigin(): String = originOf(baseUrl)

    private fun pinStorageKey(origin: String): String {
        val digest = MessageDigest.getInstance("SHA-256").digest(origin.toByteArray(Charsets.UTF_8))
        val suffix = digest.joinToString("") { "%02x".format(it) }
        return "$KEY_PINNED_FINGERPRINT_PREFIX$suffix"
    }

    fun getPinnedFingerprintForEndpoint(endpointUrl: String): String? {
        val origin = try {
            originOf(endpointUrl)
        } catch (_: Exception) {
            return null
        }
        return secureStorage?.getToken(pinStorageKey(origin)) ?: memoryPinnedFingerprints[origin]
    }

    fun getPinnedFingerprint(): String? {
        val origin = currentOrigin()
        return secureStorage?.getToken(pinStorageKey(origin)) ?: memoryPinnedFingerprints[origin]
    }

    fun pinCertificateFingerprint(sha256Fingerprint: String) {
        val normalized = normalizeSha256Fingerprint(sha256Fingerprint)
            ?: throw IllegalArgumentException("Certificate fingerprint must be a valid 64-character SHA-256 hex digest.")
        val origin = currentOrigin()
        memoryPinnedFingerprints[origin] = normalized
        secureStorage?.saveToken(pinStorageKey(origin), normalized)
        rebuildClient()
    }

    fun clearPinnedFingerprint() {
        val origin = currentOrigin()
        memoryPinnedFingerprints.remove(origin)
        secureStorage?.clearToken(pinStorageKey(origin))
        rebuildClient()
    }

    internal fun validateServerCertificateChain(
        chain: Array<out X509Certificate>?,
        authType: String?,
        defaultTrustManager: X509TrustManager?
    ) {
        if (chain.isNullOrEmpty()) {
            throw java.security.cert.CertificateException("Certificate chain is empty.")
        }
        val leafCert = chain[0]

        // 1. Check expiration / not-before validity
        try {
            leafCert.checkValidity()
        } catch (e: Exception) {
            throw java.security.cert.CertificateException("Certificate has expired or is not yet valid: ${e.message}", e)
        }

        // 2. Compute SHA-256 fingerprint over DER-encoded certificate
        val computedFingerprint = computeSha256Fingerprint(leafCert)
        val currentPin = getPinnedFingerprint()

        if (!currentPin.isNullOrEmpty()) {
            if (!computedFingerprint.equals(currentPin, ignoreCase = true)) {
                throw java.security.cert.CertificateException(
                    "Certificate pinning violation! Expected fingerprint $currentPin but received $computedFingerprint."
                )
            }
            return
        }

        // 3. Fallback to System CAs for public endpoints (e.g. api.nexora.ai)
        if (defaultTrustManager == null) {
            throw java.security.cert.CertificateException(
                "No system trust manager available and no certificate fingerprint pinned."
            )
        }
        try {
            defaultTrustManager.checkServerTrusted(chain, authType)
        } catch (systemException: Exception) {
            throw java.security.cert.CertificateException(
                "Untrusted server certificate and no certificate fingerprint pinned. Fingerprint: $computedFingerprint",
                systemException
            )
        }
    }

    private val authInterceptor = Interceptor { chain ->
        val originalRequest = chain.request()
        val token = tokenProvider()?.trim()
        val requestBuilder = originalRequest.newBuilder()
            .header("Accept", "application/json")

        if (!token.isNullOrEmpty() && originalRequest.header("Authorization") == null) {
            requestBuilder.header("Authorization", "Bearer $token")
        }
        chain.proceed(requestBuilder.build())
    }

    private val secureLoggingInterceptor = HttpLoggingInterceptor { message ->
        val lowerMessage = message.lowercase()
        if (lowerMessage.contains("authorization") ||
            lowerMessage.contains("bearer") ||
            lowerMessage.contains("token") ||
            lowerMessage.contains("password") ||
            lowerMessage.contains("secret") ||
            lowerMessage.contains("cookie") ||
            lowerMessage.contains("credential") ||
            lowerMessage.contains("challenge") ||
            lowerMessage.contains("nexora://") ||
            lowerMessage.contains("x-nexora")
        ) {
            Log.d("NexoraNetwork", "[SENSITIVE DATA REDACTED]")
        } else {
            Log.d("NexoraNetwork", message)
        }
    }.apply {
        level = if (isDebug) HttpLoggingInterceptor.Level.BASIC else HttpLoggingInterceptor.Level.NONE
    }

    private fun createSecureOkHttpClient(): OkHttpClient {
        val builder = OkHttpClient.Builder()
            .addInterceptor(authInterceptor)
            .addInterceptor(secureLoggingInterceptor)
            .connectTimeout(30, TimeUnit.SECONDS)
            .readTimeout(30, TimeUnit.SECONDS)
            .writeTimeout(30, TimeUnit.SECONDS)
            .retryOnConnectionFailure(true)

        val trustManagers = try {
            createCustomTrustManagers()
        } catch (e: Exception) {
            throw IllegalStateException("Unable to initialize the required TLS trust manager; refusing an unpinned network client.", e)
        }
        configureTlsOrThrow(builder, trustManagers)
        return builder.build()
    }

    internal fun configureTlsOrThrow(
        builder: OkHttpClient.Builder,
        trustManagers: Array<TrustManager>
    ) {
        val trustManager = trustManagers.firstOrNull() as? X509TrustManager
            ?: throw IllegalStateException("No X.509 trust manager available; refusing an unpinned network client.")
        try {
            val sslContext = SSLContext.getInstance("TLS")
            sslContext.init(null, trustManagers, null)
            builder.sslSocketFactory(sslContext.socketFactory, trustManager)
        } catch (e: Exception) {
            throw IllegalStateException("Failed to configure mandatory TLS certificate validation; refusing an unpinned network client.", e)
        }
    }

    private fun createCustomTrustManagers(): Array<TrustManager> {
        val defaultTmf = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm())
        defaultTmf.init(null as java.security.KeyStore?)
        val systemTrustManagers = defaultTmf.trustManagers
        val defaultTrustManager = systemTrustManagers.firstOrNull { it is X509TrustManager } as? X509TrustManager

        val customTrustManager = object : X509TrustManager {
            override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?) {
                defaultTrustManager?.checkClientTrusted(chain, authType)
            }

            override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?) {
                validateServerCertificateChain(chain, authType, defaultTrustManager)
            }

            override fun getAcceptedIssuers(): Array<X509Certificate> {
                return defaultTrustManager?.acceptedIssuers ?: arrayOf()
            }
        }

        return arrayOf(customTrustManager)
    }

    @Volatile
    private var okHttpClient: OkHttpClient = createSecureOkHttpClient()

    @Synchronized
    private fun rebuildClient() {
        okHttpClient = createSecureOkHttpClient()
        cachedRetrofit = buildRetrofit(baseUrl)
    }

    private val gson = GsonBuilder().create()

    @Volatile
    private var cachedRetrofit: Retrofit = buildRetrofit(baseUrl)

    val retrofit: Retrofit
        get() = cachedRetrofit

    fun getOkHttpClient(): OkHttpClient = okHttpClient

    fun buildWebSocketUrl(path: String): String {
        val cleanBase = baseUrl.trimEnd('/')
        val wsBase = when {
            cleanBase.startsWith("https://") -> "wss://" + cleanBase.removePrefix("https://")
            cleanBase.startsWith("http://") -> "ws://" + cleanBase.removePrefix("http://")
            else -> cleanBase
        }
        val cleanPath = if (path.startsWith("/")) path else "/$path"
        return "$wsBase$cleanPath"
    }

    private fun buildRetrofit(url: String): Retrofit {
        return Retrofit.Builder()
            .baseUrl(url)
            .client(okHttpClient)
            .addConverterFactory(GsonConverterFactory.create(gson))
            .build()
    }

    @Synchronized
    fun updateBaseUrl(newUrl: String): Boolean {
        val candidate = newUrl.trim()
        val parsed = try {
            URI(candidate)
        } catch (_: Exception) {
            return false
        }
        val scheme = parsed.scheme?.lowercase() ?: return false
        val host = parsed.host?.lowercase()?.removePrefix("[")?.removeSuffix("]") ?: return false
        if (parsed.rawUserInfo != null || parsed.rawQuery != null || parsed.rawFragment != null) return false
        if (parsed.port !in -1..65535 || parsed.port == 0) return false

        val isAllowedHttps = scheme == "https"
        val isAllowedLocalHttp = scheme == "http" &&
            host in setOf("localhost", "10.0.2.2")
        if (!isAllowedHttps && !isAllowedLocalHttp) return false

        val normalized = candidate.let { if (it.endsWith("/")) it else "$it/" }
        if (normalized != baseUrl) {
            baseUrl = normalized
            cachedRetrofit = buildRetrofit(normalized)
        }
        return true
    }

    companion object {
        const val DEFAULT_BASE_URL = "https://api.nexora.ai/"
        @Deprecated("Pins are now stored per server origin.")
        const val KEY_PINNED_FINGERPRINT = "nexora_pinned_cert_sha256"
        const val KEY_PINNED_FINGERPRINT_PREFIX = "nexora_pinned_cert_sha256_origin_"
        private val HEX_64_REGEX = Regex("^[0-9a-f]{64}$")

        fun normalizeSha256Fingerprint(raw: String?): String? {
            if (raw.isNullOrBlank()) return null
            val cleaned = raw.trim().replace(":", "").replace(" ", "").lowercase()
            return if (HEX_64_REGEX.matches(cleaned)) cleaned else null
        }

        fun computeSha256Fingerprint(cert: X509Certificate): String {
            val sha256Bytes = MessageDigest.getInstance("SHA-256").digest(cert.encoded)
            return sha256Bytes.joinToString("") { "%02x".format(it) }
        }
    }
}
