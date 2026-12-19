package com.desk.inbox

import com.sun.net.httpserver.HttpsConfigurator
import com.sun.net.httpserver.HttpsServer
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.net.InetSocketAddress
import java.net.URL
import java.nio.charset.StandardCharsets
import java.security.KeyFactory
import java.security.KeyStore
import java.security.MessageDigest
import java.security.PrivateKey
import java.security.cert.CertificateFactory
import java.security.cert.X509Certificate
import java.security.spec.PKCS8EncodedKeySpec
import java.util.Base64
import java.util.concurrent.atomic.AtomicReference
import java.util.concurrent.Executors
import javax.net.ssl.HttpsURLConnection
import javax.net.ssl.KeyManagerFactory
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLSession
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class PinnedTlsIntegrationTest {
    @Test
    fun pinnedHttpsAcceptsTheTrustedIdentityAndRejectsWrongPinAndHostname() {
        val certificate = readCertificate()
        val fingerprint = MessageDigest.getInstance("SHA-256")
            .digest(certificate.encoded)
            .joinToString("") { byte -> "%02x".format(byte) }
        val serverKeyStore = KeyStore.getInstance(KeyStore.getDefaultType()).apply {
            load(null)
            setKeyEntry("desk-test", readPrivateKey(), "test-only".toCharArray(), arrayOf(certificate))
        }
        val keyManagers = KeyManagerFactory.getInstance(KeyManagerFactory.getDefaultAlgorithm()).apply {
            init(serverKeyStore, "test-only".toCharArray())
        }.keyManagers
        val serverTls = SSLContext.getInstance("TLS").apply { init(keyManagers, null, null) }
        val executor = Executors.newSingleThreadExecutor()
        val server = HttpsServer.create(InetSocketAddress("127.0.0.1", 0), 0).apply {
            httpsConfigurator = HttpsConfigurator(serverTls)
            this.executor = executor
            createContext("/health") { exchange ->
                val response = "ok".toByteArray(StandardCharsets.UTF_8)
                exchange.sendResponseHeaders(200, response.size.toLong())
                exchange.responseBody.use { it.write(response) }
            }
            start()
        }

        try {
            val trusted = openPinnedConnection(server.address.port, fingerprint)
            assertEquals(200, trusted.responseCode)
            assertEquals("ok", trusted.inputStream.bufferedReader().use { it.readText() })
            trusted.disconnect()

            val wrongPin = openPinnedConnection(server.address.port, "00".repeat(32))
            assertThrows(IOException::class.java) { wrongPin.responseCode }
            wrongPin.disconnect()

            val hostnameVerifier = PinnedTls.hostnameVerifier()
            val session = java.lang.reflect.Proxy.newProxyInstance(
                SSLSession::class.java.classLoader,
                arrayOf(SSLSession::class.java),
            ) { _, method, _ ->
                if (method.name == "getPeerCertificates") arrayOf(certificate) else null
            } as SSLSession
            assertTrue(hostnameVerifier.verify("127.0.0.1", session))
            assertFalse(hostnameVerifier.verify("localhost", session))
        } finally {
            server.stop(0)
            executor.shutdownNow()
        }
    }

    @Test
    fun apiClientStreamsBothTransferDirectionsAndRejectsChecksumMismatch() {
        val certificate = readCertificate()
        val fingerprint = sha256(certificate.encoded)
        val serverKeyStore = KeyStore.getInstance(KeyStore.getDefaultType()).apply {
            load(null)
            setKeyEntry("desk-test", readPrivateKey(), "test-only".toCharArray(), arrayOf(certificate))
        }
        val keyManagers = KeyManagerFactory.getInstance(KeyManagerFactory.getDefaultAlgorithm()).apply {
            init(serverKeyStore, "test-only".toCharArray())
        }.keyManagers
        val serverTls = SSLContext.getInstance("TLS").apply { init(keyManagers, null, null) }
        val uploadedPayload = AtomicReference<ByteArray>()
        val uploadedAuthorization = AtomicReference<String>()
        val uploadedFilename = AtomicReference<String>()
        val downloadAuthorization = AtomicReference<String>()
        val downloadPayload = "desktop to phone".toByteArray(StandardCharsets.UTF_8)
        val previewAuthorization = AtomicReference<String>()
        val previewPayload = "# Desk preview\nHello from the desktop.\n".toByteArray(StandardCharsets.UTF_8)
        val deleteAuthorization = AtomicReference<String>()
        val deleteMethod = AtomicReference<String>()
        val receivedMessage = AtomicReference<String>()
        val messageAuthorization = AtomicReference<String>()
        val messageDeleteMethod = AtomicReference<String>()
        val itemId = "0123456789abcdef0123456789abcdef"
        val token = "desk_${"a".repeat(32)}"
        val expectedAuthorization = "Bearer $token"
        val executor = Executors.newCachedThreadPool()
        val server = HttpsServer.create(InetSocketAddress("127.0.0.1", 0), 0).apply {
            httpsConfigurator = HttpsConfigurator(serverTls)
            this.executor = executor
            createContext("/api/v1/files/$itemId/download") { exchange ->
                val authorization = exchange.requestHeaders.getFirst("Authorization")
                downloadAuthorization.set(authorization)
                if (authorization != expectedAuthorization) {
                    exchange.sendResponseHeaders(401, -1)
                    exchange.close()
                } else {
                    exchange.responseHeaders.add("Content-Length", downloadPayload.size.toString())
                    exchange.sendResponseHeaders(200, downloadPayload.size.toLong())
                    exchange.responseBody.use { it.write(downloadPayload) }
                }
            }
            createContext("/api/v1/files/$itemId/preview") { exchange ->
                val authorization = exchange.requestHeaders.getFirst("Authorization")
                previewAuthorization.set(authorization)
                if (authorization != expectedAuthorization) {
                    exchange.sendResponseHeaders(401, -1)
                    exchange.close()
                } else {
                    exchange.responseHeaders.add("Content-Type", "text/plain; charset=utf-8")
                    exchange.responseHeaders.add("Content-Length", previewPayload.size.toString())
                    exchange.sendResponseHeaders(200, previewPayload.size.toLong())
                    exchange.responseBody.use { it.write(previewPayload) }
                }
            }
            createContext("/api/v1/files/$itemId") { exchange ->
                deleteAuthorization.set(exchange.requestHeaders.getFirst("Authorization"))
                deleteMethod.set(exchange.requestMethod)
                if (deleteAuthorization.get() != expectedAuthorization) {
                    exchange.sendResponseHeaders(401, -1)
                    exchange.close()
                } else {
                    exchange.sendResponseHeaders(204, -1)
                    exchange.close()
                }
            }
            createContext("/api/v1/messages") { exchange ->
                messageAuthorization.set(exchange.requestHeaders.getFirst("Authorization"))
                if (messageAuthorization.get() != expectedAuthorization) {
                    exchange.sendResponseHeaders(401, -1)
                    exchange.close()
                } else if (exchange.requestMethod == "DELETE") {
                    messageDeleteMethod.set(exchange.requestMethod)
                    exchange.sendResponseHeaders(204, -1)
                    exchange.close()
                } else {
                    if (exchange.requestMethod == "POST") {
                        val payload = exchange.requestBody.bufferedReader(StandardCharsets.UTF_8).use { it.readText() }
                        receivedMessage.set(org.json.JSONObject(payload).getString("text"))
                    }
                    val message = org.json.JSONObject()
                        .put("id", itemId)
                        .put("text", receivedMessage.get() ?: "")
                        .put("sender", "phone")
                        .put("created_at", "2026-12-19T00:00:00Z")
                    val response = if (exchange.requestMethod == "POST") {
                        message.toString()
                    } else {
                        org.json.JSONObject().put("items", org.json.JSONArray().put(message))
                            .put("limit", 50).put("offset", 0).toString()
                    }.toByteArray(StandardCharsets.UTF_8)
                    exchange.responseHeaders.add("Content-Type", "application/json")
                    exchange.sendResponseHeaders(if (exchange.requestMethod == "POST") 201 else 200, response.size.toLong())
                    exchange.responseBody.use { it.write(response) }
                }
            }
            createContext("/api/v1/files") { exchange ->
                uploadedAuthorization.set(exchange.requestHeaders.getFirst("Authorization"))
                uploadedFilename.set(exchange.requestHeaders.getFirst("X-Desk-Filename"))
                if (uploadedAuthorization.get() != expectedAuthorization) {
                    exchange.sendResponseHeaders(401, -1)
                    exchange.close()
                } else {
                    val payload = exchange.requestBody.use { it.readBytes() }
                    uploadedPayload.set(payload)
                    val name = uploadedFilename.get()
                    val checksum = if (name == "mismatch.txt") "00".repeat(32) else sha256(payload)
                    val response = org.json.JSONObject()
                        .put("id", itemId)
                        .put("name", name)
                        .put("size", payload.size)
                        .put("mime_type", "text/plain")
                        .put("sha256", checksum)
                        .put("created_at", "2026-12-19T00:00:00Z")
                        .toString()
                        .toByteArray(StandardCharsets.UTF_8)
                    exchange.responseHeaders.add("Content-Type", "application/json")
                    exchange.sendResponseHeaders(201, response.size.toLong())
                    exchange.responseBody.use { it.write(response) }
                }
            }
            start()
        }

        try {
            val api = DeskApiClient(
                ConnectionConfig(
                    serverUrl = "https://127.0.0.1:${server.address.port}",
                    certificateSha256 = fingerprint,
                    deviceId = "phone-device",
                    token = token,
                ),
            )
            val downloadProgress = mutableListOf<Pair<Long, Long?>>()
            val downloaded = ByteArrayOutputStream()
            val item = InboxItem(
                id = itemId,
                name = "from-desktop.txt",
                size = downloadPayload.size.toLong(),
                mimeType = "text/plain",
                createdAt = "2026-12-19T00:00:00Z",
                sha256 = sha256(downloadPayload),
            )
            api.download(item, downloaded) { transferred, total -> downloadProgress += transferred to total }

            val previewItem = item.copy(
                name = "from-desktop.md",
                size = previewPayload.size.toLong(),
                sha256 = null,
            )
            assertEquals(String(previewPayload, StandardCharsets.UTF_8), api.preview(previewItem))
            assertEquals(expectedAuthorization, previewAuthorization.get())
            assertThrows(IOException::class.java) { api.preview(previewItem.copy(name = "notes.pdf")) }
            api.deleteFile(item.id)
            assertEquals(expectedAuthorization, deleteAuthorization.get())
            assertEquals("DELETE", deleteMethod.get())
            assertThrows(IllegalArgumentException::class.java) { api.deleteFile("../$itemId") }
            val unauthorizedApi = DeskApiClient(
                ConnectionConfig(
                    serverUrl = "https://127.0.0.1:${server.address.port}",
                    certificateSha256 = fingerprint,
                    deviceId = "phone-device",
                    token = "desk_${"b".repeat(32)}",
                ),
            )
            val unauthorizedDelete = assertThrows(ApiException::class.java) {
                unauthorizedApi.deleteFile(item.id)
            }
            assertEquals(401, unauthorizedDelete.statusCode)
            val unauthorizedMessageDelete = assertThrows(ApiException::class.java) {
                unauthorizedApi.deleteMessage(itemId)
            }
            assertEquals(401, unauthorizedMessageDelete.statusCode)

            val phoneMessage = api.sendMessage("Hello from phone 👋")
            assertEquals("Hello from phone 👋", receivedMessage.get())
            assertEquals(expectedAuthorization, messageAuthorization.get())
            assertEquals(phoneMessage, api.listMessages().single())
            api.deleteMessage(phoneMessage.id)
            assertEquals(expectedAuthorization, messageAuthorization.get())
            assertEquals("DELETE", messageDeleteMethod.get())
            assertThrows(IllegalArgumentException::class.java) { api.deleteMessage("../$itemId") }

            assertArrayEquals(downloadPayload, downloaded.toByteArray())
            assertEquals(expectedAuthorization, downloadAuthorization.get())
            assertEquals(downloadPayload.size.toLong(), downloadProgress.last().first)
            assertEquals(downloadPayload.size.toLong(), downloadProgress.last().second)
            assertThrows(IOException::class.java) {
                api.download(item.copy(sha256 = "00".repeat(32)), ByteArrayOutputStream())
            }

            val phonePayload = "phone to desktop".toByteArray(StandardCharsets.UTF_8)
            val uploadProgress = mutableListOf<Pair<Long, Long?>>()
            val uploaded = api.upload(
                "phone.txt",
                ByteArrayInputStream(phonePayload),
                phonePayload.size.toLong(),
            ) { transferred, total -> uploadProgress += transferred to total }

            assertArrayEquals(phonePayload, uploadedPayload.get())
            assertEquals(expectedAuthorization, uploadedAuthorization.get())
            assertEquals("phone.txt", uploadedFilename.get())
            assertEquals(phonePayload.size.toLong(), uploaded.size)
            assertEquals(sha256(phonePayload), uploaded.sha256)
            assertEquals(phonePayload.size.toLong(), uploadProgress.last().first)
            assertEquals(phonePayload.size.toLong(), uploadProgress.last().second)
            assertThrows(IOException::class.java) {
                api.upload("mismatch.txt", ByteArrayInputStream(phonePayload), phonePayload.size.toLong())
            }
        } finally {
            server.stop(0)
            executor.shutdownNow()
        }
    }

    private fun openPinnedConnection(port: Int, fingerprint: String): HttpsURLConnection =
        (URL("https://127.0.0.1:$port/health").openConnection() as HttpsURLConnection).apply {
            sslSocketFactory = PinnedTls.socketFactory(fingerprint)
            hostnameVerifier = PinnedTls.hostnameVerifier()
            connectTimeout = 2_000
            readTimeout = 2_000
        }

    private fun readCertificate(): X509Certificate = javaClass.getResourceAsStream("/desk-test-cert.pem")!!.use {
        CertificateFactory.getInstance("X.509").generateCertificate(it) as X509Certificate
    }

    private fun readPrivateKey(): PrivateKey {
        val pem = javaClass.getResourceAsStream("/desk-test-key.pem")!!.bufferedReader().use { it.readText() }
        val base64 = pem
            .replace("-----BEGIN PRIVATE KEY-----", "")
            .replace("-----END PRIVATE KEY-----", "")
            .filterNot(Char::isWhitespace)
        val keyBytes = Base64.getDecoder().decode(base64)
        return KeyFactory.getInstance("RSA").generatePrivate(PKCS8EncodedKeySpec(keyBytes))
    }

    private fun sha256(bytes: ByteArray): String = MessageDigest.getInstance("SHA-256")
        .digest(bytes)
        .joinToString("") { byte -> "%02x".format(byte) }
}