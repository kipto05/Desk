package com.desk.inbox

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class PairingQrParserTest {
    @Test
    fun parsesTheDesktopPairingQrJsonContract() {
        val payload = PairingQrParser.parse(
            """{"version":1,"server_url":"https://192.168.1.25:8765","certificate_sha256":"${"ab".repeat(32)}","pairing_code":"code_12345678"}""",
        )

        assertEquals("https://192.168.1.25:8765", payload.serverUrl)
        assertEquals("ab".repeat(32), payload.certificateSha256)
        assertEquals("code_12345678", payload.pairingCode)
    }

    @Test
    fun acceptsPrivateHttpsPairingIdentityAndNormalizesPin() {
        val payload = PairingQrParser.validateFields(
            version = 1,
            serverUrl = "https://192.168.1.25:8765",
            certificateSha256 = "AB".repeat(32),
            pairingCode = "code_12345678",
        )

        assertEquals("https://192.168.1.25:8765", payload.serverUrl)
        assertEquals("ab".repeat(32), payload.certificateSha256)
        assertEquals("code_12345678", payload.pairingCode)
    }

    @Test
    fun rejectsPlaintextPublicAndMalformedIdentities() {
        val invalidIdentities = listOf(
            "http://192.168.1.25:8765",
            "https://8.8.8.8:8765",
            "https://user@192.168.1.25:8765",
            "https://192.168.1.25:8765/api/v1",
        )

        invalidIdentities.forEach { url ->
            assertThrows(IllegalArgumentException::class.java) {
                PairingQrParser.validateIdentity(url, "ab".repeat(32))
            }
        }
        assertFalse(PairingQrParser.isPrivateAddress("169.254.1.2"))
        assertFalse(PairingQrParser.isPrivateAddress("192.168.001.2"))
        assertTrue(PairingQrParser.isPrivateAddress("10.0.0.2"))
    }

    @Test
    fun decodesCertificateFingerprintToExpectedBytes() {
        val fingerprint = "0123456789abcdef".repeat(4)
        val pattern = listOf(0x01, 0x23, 0x45, 0x67, 0x89, 0xab, 0xcd, 0xef)

        assertArrayEquals(
            ByteArray(32) { index -> pattern[index % pattern.size].toByte() },
            PinnedTls.decodeFingerprint(fingerprint),
        )
    }
}