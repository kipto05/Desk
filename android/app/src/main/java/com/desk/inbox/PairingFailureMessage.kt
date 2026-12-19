package com.desk.inbox

import java.net.ConnectException
import java.net.SocketTimeoutException
import java.net.UnknownHostException
import javax.net.ssl.SSLException

internal object PairingFailureMessage {
    fun from(error: Throwable): String {
        val detail = when (error) {
            is ApiException -> when (error.statusCode) {
                401 -> "pairing code expired or was already used. Show a fresh QR in Desk."
                429 -> "too many pairing attempts. Wait a minute, then show a fresh QR."
                else -> "Desk returned HTTP ${error.statusCode}. Close and reopen Pair phone to retry."
            }
            is SSLException -> "Desk's TLS identity could not be verified. Close pairing and create a fresh QR."
            is SocketTimeoutException -> "Desk did not respond. Keep its pairing dialog open and check both devices are on the same Wi-Fi."
            is UnknownHostException, is ConnectException -> "Cannot reach Desk. Check the PC's Wi-Fi, firewall, and pairing dialog."
            else -> "Pairing failed. Check that the QR is current, Desk is running, and both devices share a Wi-Fi network."
        }
        return "Error: $detail"
    }
}
