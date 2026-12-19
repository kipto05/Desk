package com.desk.inbox

import java.security.MessageDigest
import java.security.SecureRandom
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import javax.net.ssl.HostnameVerifier
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLSocketFactory
import javax.net.ssl.X509TrustManager

object PinnedTls {
    fun socketFactory(certificateSha256: String): SSLSocketFactory {
        val expectedFingerprint = decodeFingerprint(certificateSha256)
        val trustManager = object : X509TrustManager {
            override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?) {
                throw CertificateException("Desk does not accept client certificates")
            }

            override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?) {
                val certificate = chain?.firstOrNull()
                    ?: throw CertificateException("Server did not provide a certificate")
                try {
                    certificate.checkValidity()
                } catch (error: Exception) {
                    throw CertificateException("Desk certificate is not currently valid", error)
                }
                val actualFingerprint = MessageDigest.getInstance("SHA-256").digest(certificate.encoded)
                if (!MessageDigest.isEqual(expectedFingerprint, actualFingerprint)) {
                    throw CertificateException("Desk certificate fingerprint does not match the paired identity")
                }
            }

            override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
        }
        return SSLContext.getInstance("TLS").run {
            init(null, arrayOf(trustManager), SecureRandom())
            socketFactory
        }
    }

    fun hostnameVerifier(): HostnameVerifier = HostnameVerifier { hostname, session ->
        val certificate = session.peerCertificates.firstOrNull() as? X509Certificate
            ?: return@HostnameVerifier false
        val normalizedHost = hostname.removePrefix("[").removeSuffix("]")
        val hostAddress = PairingQrParser.ipAddressBytes(normalizedHost)
            ?: return@HostnameVerifier false
        val subjectAlternativeNames = runCatching { certificate.subjectAlternativeNames }.getOrNull()
            ?: return@HostnameVerifier false
        subjectAlternativeNames.any { entry ->
            if ((entry.getOrNull(0) as? Number)?.toInt() != 7) {
                false
            } else {
                val sanAddress = when (val value = entry.getOrNull(1)) {
                    is String -> PairingQrParser.ipAddressBytes(value)
                    is ByteArray -> value
                    else -> null
                }
                sanAddress?.contentEquals(hostAddress) == true
            }
        }
    }

    fun decodeFingerprint(value: String): ByteArray {
        require(value.matches(Regex("[0-9a-fA-F]{64}"))) { "Certificate fingerprint is invalid" }
        return ByteArray(32) { index -> value.substring(index * 2, index * 2 + 2).toInt(16).toByte() }
    }
}