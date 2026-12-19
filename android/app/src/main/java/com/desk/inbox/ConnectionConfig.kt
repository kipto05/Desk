package com.desk.inbox

data class ConnectionConfig(
    val serverUrl: String,
    val certificateSha256: String,
    val deviceId: String,
    val token: String,
)

data class PairingQrPayload(
    val serverUrl: String,
    val certificateSha256: String,
    val pairingCode: String,
)

data class ServerIdentity(
    val serverUrl: String,
    val certificateSha256: String,
)

data class InboxItem(
    val id: String,
    val name: String,
    val size: Long,
    val mimeType: String,
    val createdAt: String,
    val sha256: String? = null,
)

data class DeskMessage(
    val id: String,
    val text: String,
    val sender: String,
    val createdAt: String,
)