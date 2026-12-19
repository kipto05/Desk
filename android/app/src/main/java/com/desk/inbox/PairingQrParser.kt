package com.desk.inbox

import org.json.JSONObject
import java.net.InetAddress
import java.net.URI

object PairingQrParser {
    fun parse(rawValue: String): PairingQrPayload {
        require(rawValue.length <= 2048) { "QR payload is too large" }
        val json = JSONObject(rawValue)
        return validateFields(
            version = json.getInt("version"),
            serverUrl = json.getString("server_url"),
            certificateSha256 = json.getString("certificate_sha256"),
            pairingCode = json.getString("pairing_code"),
        )
    }

    fun validateFields(
        version: Int,
        serverUrl: String,
        certificateSha256: String,
        pairingCode: String,
    ): PairingQrPayload {
        require(version == 1) { "Unsupported Desk pairing QR version" }
        val identity = validateIdentity(serverUrl, certificateSha256)
        require(pairingCode.matches(Regex("[A-Za-z0-9_-]{8,64}"))) {
            "Pairing code is invalid"
        }
        return PairingQrPayload(identity.serverUrl, identity.certificateSha256, pairingCode)
    }

    fun validateIdentity(serverUrl: String, certificateSha256: String): ServerIdentity {
        require(serverUrl.length <= 256) { "Pairing URL is too long" }
        val uri = URI(serverUrl)
        val host = uri.host?.removePrefix("[")?.removeSuffix("]")
        require(uri.scheme == "https" && host != null) { "Desk pairing requires HTTPS" }
        require(uri.userInfo == null && uri.rawQuery == null && uri.rawFragment == null) {
            "Pairing URL contains unsupported components"
        }
        require(uri.rawPath.isNullOrEmpty() || uri.rawPath == "/") {
            "Pairing URL must not contain a path"
        }
        require(uri.port in 1..65535) { "Pairing URL has an invalid port" }
        require(isPrivateAddress(host)) { "Pairing URL must use a private LAN address" }
        require(certificateSha256.matches(Regex("[0-9a-fA-F]{64}"))) {
            "Certificate fingerprint is invalid"
        }
        return ServerIdentity(
            serverUrl = URI(uri.scheme, null, host, uri.port, null, null, null).toASCIIString(),
            certificateSha256 = certificateSha256.lowercase(),
        )
    }

    fun isPrivateAddress(host: String): Boolean = ipAddressBytes(host)?.let { address ->
        if (address.size == 4) {
            val first = address[0].toInt() and 0xff
            val second = address[1].toInt() and 0xff
            first == 10 ||
                (first == 172 && second in 16..31) ||
                (first == 192 && second == 168)
        } else {
            address.size == 16 && (address[0].toInt() and 0xfe) == 0xfc
        }
    } ?: false

    fun ipAddressBytes(host: String): ByteArray? {
        return try {
            if (host.contains(':')) {
                InetAddress.getByName(host).address.takeIf { it.size == 16 }
            } else {
                val segments = host.split('.')
                if (segments.size != 4 || segments.any { it.isEmpty() || it.length > 3 }) {
                    return null
                }
                val octets = segments.map { segment ->
                    if (segment.length > 1 && segment.startsWith('0')) return null
                    segment.toIntOrNull()?.takeIf { it in 0..255 } ?: return null
                }
                ByteArray(4) { index -> octets[index].toByte() }
            }
        } catch (_: Exception) {
            null
        }
    }
}