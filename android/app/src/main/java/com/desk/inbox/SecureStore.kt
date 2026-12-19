package com.desk.inbox

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import org.json.JSONObject
import java.nio.charset.StandardCharsets
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

class SecureStore(context: Context) {
    private val preferences = context.getSharedPreferences(PREFERENCES_NAME, Context.MODE_PRIVATE)

    @Synchronized
    fun save(connection: ConnectionConfig) {
        val identity = PairingQrParser.validateIdentity(connection.serverUrl, connection.certificateSha256)
        require(connection.deviceId.matches(Regex("[0-9a-f]{32}")))
        require(connection.token.matches(Regex("desk_[A-Za-z0-9_-]{32,100}")))
        val json = JSONObject()
            .put("server_url", identity.serverUrl)
            .put("certificate_sha256", identity.certificateSha256)
            .put("device_id", connection.deviceId)
            .put("token", connection.token)
            .toString()
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, getOrCreateKey())
        cipher.updateAAD(ASSOCIATED_DATA)
        val encrypted = cipher.doFinal(json.toByteArray(StandardCharsets.UTF_8))
        val encoded = Base64.encodeToString(cipher.iv + encrypted, Base64.NO_WRAP)
        check(preferences.edit().putString(CONNECTION_KEY, encoded).commit()) {
            "Could not save the paired Desk connection"
        }
    }

    @Synchronized
    fun load(): ConnectionConfig? {
        val encoded = preferences.getString(CONNECTION_KEY, null) ?: return null
        return runCatching {
            val stored = Base64.decode(encoded, Base64.NO_WRAP)
            require(stored.size > IV_SIZE)
            val iv = stored.copyOfRange(0, IV_SIZE)
            val ciphertext = stored.copyOfRange(IV_SIZE, stored.size)
            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.DECRYPT_MODE, getOrCreateKey(), GCMParameterSpec(TAG_SIZE_BITS, iv))
            cipher.updateAAD(ASSOCIATED_DATA)
            val json = JSONObject(String(cipher.doFinal(ciphertext), StandardCharsets.UTF_8))
            val connection = ConnectionConfig(
                serverUrl = json.getString("server_url"),
                certificateSha256 = json.getString("certificate_sha256"),
                deviceId = json.getString("device_id"),
                token = json.getString("token"),
            )
            val identity = PairingQrParser.validateIdentity(connection.serverUrl, connection.certificateSha256)
            require(connection.deviceId.matches(Regex("[0-9a-f]{32}")))
            require(connection.token.matches(Regex("desk_[A-Za-z0-9_-]{32,100}")))
            connection.copy(
                serverUrl = identity.serverUrl,
                certificateSha256 = identity.certificateSha256,
            )
        }.getOrNull()
    }

    fun clear() {
        preferences.edit().remove(CONNECTION_KEY).apply()
    }

    @Synchronized
    private fun getOrCreateKey(): SecretKey {
        val keyStore = java.security.KeyStore.getInstance(ANDROID_KEY_STORE).apply { load(null) }
        (keyStore.getKey(KEY_ALIAS, null) as? SecretKey)?.let { return it }
        return KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, ANDROID_KEY_STORE).run {
            init(
                KeyGenParameterSpec.Builder(
                    KEY_ALIAS,
                    KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT,
                )
                    .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                    .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                    .setRandomizedEncryptionRequired(true)
                    .build(),
            )
            generateKey()
        }
    }

    private companion object {
        const val PREFERENCES_NAME = "desk_secure_connection"
        const val CONNECTION_KEY = "encrypted_connection"
        const val KEY_ALIAS = "desk-inbox-connection-v1"
        const val ANDROID_KEY_STORE = "AndroidKeyStore"
        const val IV_SIZE = 12
        const val TAG_SIZE_BITS = 128
        val ASSOCIATED_DATA = "desk-inbox-connection-v1".toByteArray(StandardCharsets.UTF_8)
    }
}