package com.desk.inbox

import java.net.ConnectException
import javax.net.ssl.SSLHandshakeException
import org.junit.Assert.assertTrue
import org.junit.Test

class PairingFailureMessageTest {
    @Test
    fun explainsExpiredCodeAndRateLimit() {
        assertTrue(PairingFailureMessage.from(ApiException(401, "invalid")).contains("expired or was already used"))
        assertTrue(PairingFailureMessage.from(ApiException(429, "limited")).contains("Wait a minute"))
    }

    @Test
    fun distinguishesNetworkAndTlsFailures() {
        assertTrue(PairingFailureMessage.from(ConnectException()).contains("Cannot reach Desk"))
        assertTrue(PairingFailureMessage.from(SSLHandshakeException("untrusted")).contains("TLS identity"))
    }
}
