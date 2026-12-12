package com.nexora.ai

import com.nexora.ai.data.api.ApiClient
import okhttp3.OkHttpClient
import javax.net.ssl.TrustManager
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import java.math.BigInteger
import java.security.KeyPairGenerator
import java.security.PublicKey
import java.security.cert.CertificateException
import java.security.cert.CertificateExpiredException
import java.security.cert.CertificateNotYetValidException
import java.security.cert.X509Certificate
import java.util.Date
import javax.net.ssl.X509TrustManager
import javax.security.auth.x500.X500Principal

class ApiClientTest {

    @Test
    fun testTlsConfigurationFailsClosedWithoutX509TrustManager() {
        val apiClient = ApiClient(tokenProvider = { null })
        try {
            apiClient.configureTlsOrThrow(
                OkHttpClient.Builder(),
                arrayOf(object : TrustManager {})
            )
            fail("Expected TLS setup to fail closed without an X.509 trust manager")
        } catch (e: IllegalStateException) {
            assertTrue(e.message?.contains("refusing an unpinned network client") == true)
        }
    }

    @Test
    fun testBaseUrlFormatting() {
        val apiClient = ApiClient(tokenProvider = { null })
        apiClient.updateBaseUrl("https://example.com/api")
        assertEquals("https://example.com/api/", apiClient.baseUrl)
    }

    @Test
    fun testBaseUrlTrailingSlash() {
        val apiClient = ApiClient(tokenProvider = { null })
        apiClient.updateBaseUrl("https://example.com/api/")
        assertEquals("https://example.com/api/", apiClient.baseUrl)
    }

    @Test
    fun testBaseUrlRejectsNonLoopbackCleartextAndMalformedAuthorities() {
        val apiClient = ApiClient(tokenProvider = { null })
        val original = apiClient.baseUrl

        assertEquals(false, apiClient.updateBaseUrl("http://example.com/api"))
        assertEquals(false, apiClient.updateBaseUrl("http://localhost.evil/api"))
        assertEquals(false, apiClient.updateBaseUrl("http://localhost@attacker.example/api"))
        assertEquals(false, apiClient.updateBaseUrl("http://127.0.0.1:0/api"))
        assertEquals(false, apiClient.updateBaseUrl("https://example.com/api?next=http://evil.example"))
        assertEquals(original, apiClient.baseUrl)
    }

    @Test
    fun testBaseUrlAllowsLoopbackDevelopmentAndHttpsEndpoints() {
        val apiClient = ApiClient(tokenProvider = { null })

        assertEquals(true, apiClient.updateBaseUrl("http://localhost:8000/api"))
        assertEquals("http://localhost:8000/api/", apiClient.baseUrl)
        assertEquals(true, apiClient.updateBaseUrl("http://10.0.2.2:8000/api"))
        assertEquals(false, apiClient.updateBaseUrl("http://127.0.0.1:8000/api"))
        assertEquals(false, apiClient.updateBaseUrl("http://[::1]:8000/api"))
        assertEquals(true, apiClient.updateBaseUrl("https://desktop.nexora.internal:8443/api"))
        assertEquals("https://desktop.nexora.internal:8443/api/", apiClient.baseUrl)
    }

    @Test
    fun testNormalizeSha256FingerprintValidation() {
        val validRaw = "E3:B0:C4:42:98:FC:1C:14:9A:FB:F4:C8:99:6F:B9:24:27:AE:41:E4:64:9B:93:4C:A4:95:99:1B:78:52:B8:55"
        val expected = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
        assertEquals(expected, ApiClient.normalizeSha256Fingerprint(validRaw))
        assertNull(ApiClient.normalizeSha256Fingerprint("too-short"))
        assertNull(ApiClient.normalizeSha256Fingerprint("zzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzz"))
    }

    @Test
    fun testPinEnrollmentAcceptsMatchingValidCertificate() {
        val apiClient = ApiClient(tokenProvider = { null })
        val cert = createStubCertificate(
            derBytes = "nexora-local-pc-cert-v1".toByteArray(),
            notBefore = Date(System.currentTimeMillis() - 60_000),
            notAfter = Date(System.currentTimeMillis() + 3_600_000)
        )
        val fp = ApiClient.computeSha256Fingerprint(cert)
        apiClient.pinCertificateFingerprint(fp)
        assertEquals(fp, apiClient.getPinnedFingerprint())

        // Should succeed without delegating to system trust manager
        apiClient.validateServerCertificateChain(arrayOf(cert), "ECDHE_RSA", null)
    }

    @Test
    fun testPinMismatchRejectsReplacedOrWrongCertificate() {
        val apiClient = ApiClient(tokenProvider = { null })
        val enrolledCert = createStubCertificate(
            derBytes = "nexora-local-pc-cert-v1".toByteArray(),
            notBefore = Date(System.currentTimeMillis() - 60_000),
            notAfter = Date(System.currentTimeMillis() + 3_600_000)
        )
        val rogueCert = createStubCertificate(
            derBytes = "rogue-mitm-cert-v2".toByteArray(),
            notBefore = Date(System.currentTimeMillis() - 60_000),
            notAfter = Date(System.currentTimeMillis() + 3_600_000)
        )

        apiClient.pinCertificateFingerprint(ApiClient.computeSha256Fingerprint(enrolledCert))

        try {
            apiClient.validateServerCertificateChain(arrayOf(rogueCert), "ECDHE_RSA", null)
            fail("Expected CertificateException for fingerprint mismatch")
        } catch (e: CertificateException) {
            assertTrue(e.message?.contains("Certificate pinning violation") == true)
        }
    }

    @Test
    fun testExpiredCertificateIsRejectedEvenWhenFingerprintMatches() {
        val apiClient = ApiClient(tokenProvider = { null })
        val expiredCert = createStubCertificate(
            derBytes = "nexora-expired-cert".toByteArray(),
            notBefore = Date(System.currentTimeMillis() - 172_800_000),
            notAfter = Date(System.currentTimeMillis() - 86_400_000)
        )
        apiClient.pinCertificateFingerprint(ApiClient.computeSha256Fingerprint(expiredCert))

        try {
            apiClient.validateServerCertificateChain(arrayOf(expiredCert), "ECDHE_RSA", null)
            fail("Expected CertificateException for expired certificate")
        } catch (e: CertificateException) {
            assertTrue(e.message?.contains("expired or is not yet valid") == true)
        }
    }

    @Test
    fun testUnpinnedSelfSignedCertificateRejectedWhenSystemCaRejects() {
        val apiClient = ApiClient(tokenProvider = { null })
        val selfSigned = createStubCertificate(
            derBytes = "unpinned-self-signed".toByteArray(),
            notBefore = Date(System.currentTimeMillis() - 60_000),
            notAfter = Date(System.currentTimeMillis() + 3_600_000)
        )
        val rejectingSystemTm = object : X509TrustManager {
            override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?) {}
            override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?) {
                throw CertificateException("Trust anchor for certification path not found.")
            }
            override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
        }

        try {
            apiClient.validateServerCertificateChain(arrayOf(selfSigned), "ECDHE_RSA", rejectingSystemTm)
            fail("Expected unpinned self-signed certificate to be rejected")
        } catch (e: CertificateException) {
            assertTrue(e.message?.contains("Untrusted server certificate and no certificate fingerprint pinned") == true)
        }
    }

    @Test
    fun certificatePinsAreIsolatedByServerOrigin() {
        val apiClient = ApiClient(tokenProvider = { null })
        val defaultOriginPin = "a".repeat(64)
        val customOriginPin = "b".repeat(64)

        apiClient.pinCertificateFingerprint(defaultOriginPin)
        assertEquals(defaultOriginPin, apiClient.getPinnedFingerprint())
        assertTrue(apiClient.updateBaseUrl("https://another.example:8443/api"))
        assertNull(apiClient.getPinnedFingerprint())

        apiClient.pinCertificateFingerprint(customOriginPin)
        assertEquals(customOriginPin, apiClient.getPinnedFingerprint())
        assertTrue(apiClient.updateBaseUrl(ApiClient.DEFAULT_BASE_URL))
        assertEquals(defaultOriginPin, apiClient.getPinnedFingerprint())

        apiClient.clearPinnedFingerprint()
        assertNull(apiClient.getPinnedFingerprint())
        assertTrue(apiClient.updateBaseUrl("https://another.example:8443/api"))
        assertEquals(customOriginPin, apiClient.getPinnedFingerprint())
    }

    private fun createStubCertificate(
        derBytes: ByteArray,
        notBefore: Date,
        notAfter: Date
    ): X509Certificate {
        val kp = KeyPairGenerator.getInstance("RSA").apply { initialize(2048) }.generateKeyPair()
        return object : X509Certificate() {
            override fun getEncoded(): ByteArray = derBytes
            override fun checkValidity() = checkValidity(Date())
            override fun checkValidity(date: Date) {
                if (date.before(notBefore)) throw CertificateNotYetValidException("Not yet valid")
                if (date.after(notAfter)) throw CertificateExpiredException("Expired")
            }
            override fun getNotBefore(): Date = notBefore
            override fun getNotAfter(): Date = notAfter
            override fun getVersion(): Int = 3
            override fun getSerialNumber(): BigInteger = BigInteger.ONE
            override fun getIssuerDN(): X500Principal = X500Principal("CN=Nexora")
            override fun getSubjectDN(): X500Principal = X500Principal("CN=Nexora")
            override fun getSigAlgName(): String = "SHA256withRSA"
            override fun getSigAlgOID(): String = "1.2.840.113549.1.1.11"
            override fun getSigAlgParams(): ByteArray = ByteArray(0)
            override fun getIssuerUniqueID(): BooleanArray? = null
            override fun getSubjectUniqueID(): BooleanArray? = null
            override fun getKeyUsage(): BooleanArray? = null
            override fun getBasicConstraints(): Int = -1
            override fun getTBSCertificate(): ByteArray = derBytes
            override fun getSignature(): ByteArray = ByteArray(0)
            override fun verify(key: PublicKey?) {}
            override fun verify(key: PublicKey?, sigProvider: String?) {}
            override fun toString(): String = "StubX509Certificate"
            override fun getPublicKey(): PublicKey = kp.public
            override fun hasUnsupportedCriticalExtension(): Boolean = false
            override fun getCriticalExtensionOIDs(): MutableSet<String> = mutableSetOf()
            override fun getNonCriticalExtensionOIDs(): MutableSet<String> = mutableSetOf()
            override fun getExtensionValue(oid: String?): ByteArray? = null
        }
    }
}
