package com.desk.inbox

import org.json.JSONObject
import java.io.IOException
import java.io.InputStream
import java.io.InterruptedIOException
import java.io.OutputStream
import java.net.URI
import java.nio.ByteBuffer
import java.nio.charset.CharacterCodingException
import java.nio.charset.CodingErrorAction
import java.security.MessageDigest
import java.nio.charset.StandardCharsets
import javax.net.ssl.HttpsURLConnection

class DeskApiClient(private val connection: ConnectionConfig) {
    private val socketFactory = PinnedTls.socketFactory(connection.certificateSha256)
    private val hostnameVerifier = PinnedTls.hostnameVerifier()
    @Volatile private var activeTransfer: HttpsURLConnection? = null
    @Volatile private var transferCancelled = false

    private fun pairDevice(payload: PairingQrPayload, deviceName: String): ConnectionConfig {
        val request = JSONObject()
            .put("code", payload.pairingCode)
            .put("device_name", deviceName.take(128))
            .toString()
        val apiConnection = openConnection("/api/v1/pair")
        try {
            apiConnection.requestMethod = "POST"
            apiConnection.doOutput = true
            apiConnection.setRequestProperty("Content-Type", "application/json; charset=utf-8")
            apiConnection.outputStream.use { it.write(request.toByteArray(StandardCharsets.UTF_8)) }
            val response = JSONObject(readSuccessBody(apiConnection, expectedStatus = 201))
            val deviceId = response.getString("device_id")
            val token = response.getString("token")
            require(deviceId.matches(Regex("[0-9a-f]{32}"))) { "Desk returned an invalid device identity" }
            require(token.matches(Regex("desk_[A-Za-z0-9_-]{32,100}"))) { "Desk returned an invalid credential" }
            return ConnectionConfig(
                serverUrl = payload.serverUrl,
                certificateSha256 = payload.certificateSha256,
                deviceId = deviceId,
                token = token,
            )
        } finally {
            apiConnection.disconnect()
        }
    }

    fun listFiles(search: String = "", limit: Int = 50, offset: Int = 0): List<InboxItem> {
        require(limit in 1..100 && offset >= 0)
        val searchParameter = if (search.isBlank()) {
            ""
        } else {
            "&search=${java.net.URLEncoder.encode(search.take(256), StandardCharsets.UTF_8.name())}"
        }
        val path = "/api/v1/files?limit=$limit&offset=$offset$searchParameter"
        val apiConnection = authenticatedConnection(path)
        try {
            val json = JSONObject(readSuccessBody(apiConnection, expectedStatus = 200))
            val items = json.getJSONArray("items")
            return List(items.length()) { index -> parseItem(items.getJSONObject(index)) }
        } finally {
            apiConnection.disconnect()
        }
    }

    fun deleteFile(fileId: String) {
        val apiConnection = authenticatedConnection("/api/v1/files/${safeItemId(fileId)}")
        try {
            apiConnection.requestMethod = "DELETE"
            requireStatus(apiConnection, expectedStatus = 204)
        } finally {
            apiConnection.disconnect()
        }
    }

    fun deleteMessage(messageId: String) {
        val apiConnection = authenticatedConnection("/api/v1/messages/${safeMessageId(messageId)}")
        try {
            apiConnection.requestMethod = "DELETE"
            requireStatus(apiConnection, expectedStatus = 204)
        } finally {
            apiConnection.disconnect()
        }
    }

    fun listMessages(limit: Int = 50, offset: Int = 0): List<DeskMessage> {
        require(limit in 1..100 && offset >= 0)
        val apiConnection = authenticatedConnection("/api/v1/messages?limit=$limit&offset=$offset")
        try {
            val json = JSONObject(readSuccessBody(apiConnection, expectedStatus = 200))
            val messages = json.getJSONArray("items")
            return List(messages.length()) { index -> parseMessage(messages.getJSONObject(index)) }
        } finally {
            apiConnection.disconnect()
        }
    }

    fun sendMessage(text: String): DeskMessage {
        if (text.isBlank() || '\u0000' in text) throw IOException("Message must contain non-empty text")
        val payload = text.toByteArray(StandardCharsets.UTF_8)
        if (payload.size > MAX_MESSAGE_BYTES) throw ApiException(413, "Message exceeds Desk's 16 KiB limit")
        val apiConnection = authenticatedConnection("/api/v1/messages")
        try {
            apiConnection.requestMethod = "POST"
            apiConnection.doOutput = true
            apiConnection.setRequestProperty("Content-Type", "application/json; charset=utf-8")
            apiConnection.outputStream.use {
                it.write(JSONObject().put("text", text).toString().toByteArray(StandardCharsets.UTF_8))
            }
            return parseMessage(JSONObject(readSuccessBody(apiConnection, expectedStatus = 201)))
        } finally {
            apiConnection.disconnect()
        }
    }

    fun heartbeat() {
        val apiConnection = authenticatedConnection("/api/v1/devices/me/heartbeat")
        try {
            apiConnection.requestMethod = "POST"
            readSuccessBody(apiConnection, expectedStatus = 200)
        } finally {
            apiConnection.disconnect()
        }
    }

    fun preview(item: InboxItem): String {
        require(item.size >= 0)
        if (!supportsTextPreview(item.name)) throw IOException("Only .txt and .md files can be previewed")
        if (item.size > MAX_TEXT_PREVIEW_BYTES.toLong()) throw ApiException(413, "Text preview exceeds 256 KiB")
        val apiConnection = authenticatedConnection("/api/v1/files/${safeItemId(item.id)}/preview")
        try {
            apiConnection.requestMethod = "GET"
            apiConnection.readTimeout = PREVIEW_READ_TIMEOUT_MILLIS
            requireStatus(apiConnection, expectedStatus = 200)
            if (apiConnection.contentType?.substringBefore(';')?.equals("text/plain", ignoreCase = true) != true) {
                throw IOException("Desk returned an unsupported preview format")
            }
            apiConnection.getHeaderField("Content-Length")?.toLongOrNull()?.let { declaredSize ->
                if (declaredSize != item.size) throw IOException("Desk returned an unexpected preview size")
            }
            val content = apiConnection.inputStream.use { it.readLimitedBytes(MAX_TEXT_PREVIEW_BYTES) }
            if (content.size.toLong() != item.size) throw IOException("Desk returned an incomplete preview")
            if (content.contains(0.toByte())) throw IOException("Desk returned invalid UTF-8 text")
            return try {
                StandardCharsets.UTF_8.newDecoder()
                    .onMalformedInput(CodingErrorAction.REPORT)
                    .onUnmappableCharacter(CodingErrorAction.REPORT)
                    .decode(ByteBuffer.wrap(content))
                    .toString()
            } catch (error: CharacterCodingException) {
                throw IOException("Desk returned invalid UTF-8 text", error)
            }
        } finally {
            apiConnection.disconnect()
        }
    }

    fun download(
        item: InboxItem,
        destination: OutputStream,
        onProgress: (transferred: Long, total: Long?) -> Unit = { _, _ -> },
    ) {
        require(item.size >= 0)
        val path = "/api/v1/files/${safeItemId(item.id)}/download"
        val apiConnection = startTransfer(path)
        try {
            apiConnection.requestMethod = "GET"
            requireStatus(apiConnection, expectedStatus = 200)
            apiConnection.getHeaderField("Content-Length")?.toLongOrNull()?.let { declaredSize ->
                if (declaredSize != item.size) throw IOException("Desk returned an unexpected file size")
            }
            val digest = MessageDigest.getInstance("SHA-256")
            val buffer = ByteArray(BUFFER_SIZE)
            var transferred = 0L
            var lastReported = 0L
            onProgress(0, item.size)
            apiConnection.inputStream.use { input ->
                while (true) {
                    ensureTransferActive()
                    val read = input.read(buffer)
                    if (read < 0) break
                    if (read == 0) continue
                    transferred += read
                    if (transferred > item.size) throw IOException("Desk sent more data than expected")
                    digest.update(buffer, 0, read)
                    destination.write(buffer, 0, read)
                    if (transferred - lastReported >= PROGRESS_UPDATE_BYTES || transferred == item.size) {
                        onProgress(transferred, item.size)
                        lastReported = transferred
                    }
                }
            }
            if (transferred != item.size) throw IOException("Download ended before the file was complete")
            item.sha256?.let { expectedDigest ->
                val actualDigest = digest.digest().toHexString()
                if (!actualDigest.equals(expectedDigest, ignoreCase = true)) {
                    throw IOException("Downloaded file failed its integrity check")
                }
            }
            onProgress(transferred, item.size)
        } finally {
            activeTransfer = null
            apiConnection.disconnect()
        }
    }

    fun upload(
        displayName: String,
        source: InputStream,
        size: Long? = null,
        onProgress: (transferred: Long, total: Long?) -> Unit = { _, _ -> },
    ): InboxItem {
        require(size == null || size >= 0)
        if (size != null && size > MAX_UPLOAD_SIZE) throw IOException("Selected file exceeds Desk's 100 MiB upload limit")
        val apiConnection = startTransfer("/api/v1/files")
        try {
            apiConnection.requestMethod = "POST"
            apiConnection.doOutput = true
            apiConnection.setRequestProperty("Content-Type", "application/octet-stream")
            apiConnection.setRequestProperty("X-Desk-Filename", safeFilename(displayName))
            if (size != null) {
                apiConnection.setFixedLengthStreamingMode(size)
            } else {
                apiConnection.setChunkedStreamingMode(BUFFER_SIZE)
            }
            val transfer = apiConnection.outputStream.use { output ->
                copyUpload(source, output, size, onProgress)
            }
            val item = parseItem(JSONObject(readSuccessBody(apiConnection, expectedStatus = 201)))
            if (item.size != transfer.first) throw IOException("Desk did not store the complete upload")
            item.sha256?.let { expectedDigest ->
                if (!expectedDigest.equals(transfer.second, ignoreCase = true)) {
                    throw IOException("Uploaded file failed its integrity check")
                }
            }
            return item
        } finally {
            activeTransfer = null
            apiConnection.disconnect()
        }
    }

    fun cancelTransfer() {
        transferCancelled = true
        activeTransfer?.disconnect()
    }

    private fun startTransfer(path: String): HttpsURLConnection {
        ensureTransferActive()
        val apiConnection = authenticatedConnection(path)
        activeTransfer = apiConnection
        if (transferCancelled) apiConnection.disconnect()
        ensureTransferActive()
        return apiConnection
    }

    private fun ensureTransferActive() {
        if (transferCancelled) throw InterruptedIOException("Transfer canceled")
    }

    private fun authenticatedConnection(path: String): HttpsURLConnection =
        openConnection(path).apply {
            setRequestProperty("Authorization", "Bearer ${connection.token}")
        }

    private fun openConnection(path: String): HttpsURLConnection {
        val url = URI(connection.serverUrl).resolve(path).toURL()
        val apiConnection = url.openConnection() as? HttpsURLConnection
            ?: throw IOException("Desk connection must use HTTPS")
        apiConnection.sslSocketFactory = socketFactory
        apiConnection.hostnameVerifier = hostnameVerifier
        apiConnection.connectTimeout = CONNECT_TIMEOUT_MILLIS
        apiConnection.readTimeout = READ_TIMEOUT_MILLIS
        apiConnection.instanceFollowRedirects = false
        apiConnection.setRequestProperty("Accept", "application/json")
        return apiConnection
    }

    private fun readSuccessBody(connection: HttpsURLConnection, expectedStatus: Int): String {
        requireStatus(connection, expectedStatus)
        return connection.inputStream.use { input -> input.readLimited(MAX_JSON_RESPONSE_BYTES) }
    }

    private fun requireStatus(connection: HttpsURLConnection, expectedStatus: Int) {
        val status = connection.responseCode
        if (status == expectedStatus) return
        val body = connection.errorStream?.use { input -> input.readLimited(MAX_ERROR_RESPONSE_BYTES) }.orEmpty()
        val serverMessage = runCatching {
            JSONObject(body).getJSONObject("error").getString("message")
        }.getOrNull()
        throw ApiException(status, serverMessage ?: "Desk request failed (HTTP $status)")
    }

    private fun parseItem(json: JSONObject): InboxItem {
        val id = safeItemId(json.getString("id"))
        val size = json.getLong("size")
        require(size >= 0) { "Desk returned invalid file metadata" }
        val mimeType = json.optString("mime_type", "application/octet-stream")
            .takeIf { it.matches(Regex("[A-Za-z0-9.+-]+/[A-Za-z0-9.+-]+")) }
            ?: "application/octet-stream"
        return InboxItem(
            id = id,
            name = json.getString("name").take(255),
            size = size,
            mimeType = mimeType,
            createdAt = json.optString("created_at"),
            sha256 = json.optString("sha256")
                .takeIf(String::isNotBlank)
                ?.lowercase()
                ?.also { require(it.matches(Regex("[a-f0-9]{64}"))) { "Desk returned invalid file integrity metadata" } },
        )
    }

    private fun parseMessage(json: JSONObject): DeskMessage {
        val id = json.getString("id")
        val sender = json.getString("sender")
        val text = json.getString("text")
        require(id.matches(Regex("[0-9a-f]{32}"))) { "Desk returned an invalid message identity" }
        require(sender == "desk" || sender == "phone") { "Desk returned an invalid message sender" }
        require(text.isNotBlank() && '\u0000' !in text && text.toByteArray(StandardCharsets.UTF_8).size <= MAX_MESSAGE_BYTES) {
            "Desk returned an invalid message"
        }
        return DeskMessage(
            id = id,
            text = text,
            sender = sender,
            createdAt = json.getString("created_at"),
        )
    }

    private fun safeItemId(id: String): String {
        require(id.matches(Regex("[a-f0-9]{32}"))) { "Desk returned an invalid file ID" }
        return id
    }

    private fun safeMessageId(id: String): String {
        require(id.matches(Regex("[a-f0-9]{32}"))) { "Desk returned an invalid message ID" }
        return id
    }

    private fun safeFilename(value: String): String {
        val sanitized = value.filter { character ->
            character.code >= 32 && character.code != 127 && character != '\r' && character != '\n' &&
                character != '/' && character != '\\'
        }.trim().take(255)
        if (sanitized.isEmpty()) throw IOException("Selected file has no usable filename")
        return sanitized
    }

    private fun copyUpload(
        source: InputStream,
        destination: OutputStream,
        expectedSize: Long?,
        onProgress: (transferred: Long, total: Long?) -> Unit,
    ): Pair<Long, String> {
        val buffer = ByteArray(BUFFER_SIZE)
        val digest = MessageDigest.getInstance("SHA-256")
        var total = 0L
        var lastReported = 0L
        onProgress(0, expectedSize)
        while (true) {
            ensureTransferActive()
            val read = source.read(buffer)
            if (read < 0) break
            if (read == 0) continue
            total += read
            if (total > MAX_UPLOAD_SIZE) throw IOException("Selected file exceeds Desk's 100 MiB upload limit")
            if (expectedSize != null && total > expectedSize) throw IOException("Selected file changed while it was being sent")
            digest.update(buffer, 0, read)
            destination.write(buffer, 0, read)
            if (total - lastReported >= PROGRESS_UPDATE_BYTES || total == expectedSize) {
                onProgress(total, expectedSize)
                lastReported = total
            }
        }
        if (expectedSize != null && total != expectedSize) throw IOException("Selected file changed while it was being sent")
        onProgress(total, expectedSize)
        return total to digest.digest().toHexString()
    }

    private fun ByteArray.toHexString(): String = joinToString("") { byte -> "%02x".format(byte) }

    private fun InputStream.readLimited(maximumBytes: Int): String {
        val output = java.io.ByteArrayOutputStream()
        val buffer = ByteArray(BUFFER_SIZE)
        var total = 0
        while (true) {
            val read = read(buffer)
            if (read < 0) break
            total += read
            if (total > maximumBytes) throw IOException("Desk returned an oversized response")
            output.write(buffer, 0, read)
        }
        return output.toString(StandardCharsets.UTF_8.name())
    }

    private fun InputStream.readLimitedBytes(maximumBytes: Int): ByteArray {
        val output = java.io.ByteArrayOutputStream()
        val buffer = ByteArray(BUFFER_SIZE)
        var total = 0
        while (true) {
            val read = read(buffer)
            if (read < 0) break
            if (read == 0) continue
            total += read
            if (total > maximumBytes) throw IOException("Desk returned an oversized preview")
            output.write(buffer, 0, read)
        }
        return output.toByteArray()
    }

    companion object {
        const val BUFFER_SIZE = 64 * 1024
        const val CONNECT_TIMEOUT_MILLIS = 10_000
        const val READ_TIMEOUT_MILLIS = 120_000
        const val PROGRESS_UPDATE_BYTES = 512 * 1024L
        const val MAX_TEXT_PREVIEW_BYTES = 256 * 1024
        const val PREVIEW_READ_TIMEOUT_MILLIS = 10_000
        const val MAX_MESSAGE_BYTES = 16 * 1024
        const val MAX_UPLOAD_SIZE = 100L * 1024 * 1024
        const val MAX_JSON_RESPONSE_BYTES = 2 * 1024 * 1024
        const val MAX_ERROR_RESPONSE_BYTES = 8 * 1024

        fun pair(payload: PairingQrPayload, deviceName: String): ConnectionConfig =
            DeskApiClient(
                ConnectionConfig(
                    serverUrl = payload.serverUrl,
                    certificateSha256 = payload.certificateSha256,
                    deviceId = "",
                    token = "",
                )
            ).pairDevice(payload, deviceName)
    }
}

internal fun supportsTextPreview(fileName: String): Boolean {
    val extension = fileName.substringAfterLast('.', missingDelimiterValue = "").lowercase()
    return extension == "txt" || extension == "md"
}

class ApiException(val statusCode: Int, message: String) : IOException(message)