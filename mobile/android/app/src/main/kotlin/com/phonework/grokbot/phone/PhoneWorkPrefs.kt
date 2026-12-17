package com.phonework.grokbot.phone

import android.content.Context
import android.content.SharedPreferences
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec
import com.phonework.l2.ConfirmPolicy
import com.phonework.l2.L2ApiConfig

/**
 * Local private SharedPreferences store for L2 LLM API settings, SafetyGate policy,
 * and floating orb geometry. Never logs or exposes plaintext API keys.
 */
object PhoneWorkPrefs {
    private const val PREF_NAME = "phonework_secure_prefs"
    private const val KEY_BASE_URL = "l2_base_url"
    private const val KEY_MODEL = "l2_model"
    private const val KEY_API_KEY = "l2_api_key"
    private const val KEY_POLICY = "safety_confirm_policy"
    private const val KEY_L2_ENGINE = "l2_engine_mode"
    private const val KEY_ORB_ENABLED = "float_orb_enabled"
    private const val KEY_ORB_X = "float_orb_x"
    private const val KEY_ORB_Y = "float_orb_y"

    private fun prefs(context: Context) =
        context.applicationContext.getSharedPreferences(PREF_NAME, Context.MODE_PRIVATE)

    private const val ALIAS = "phonework.keys.v1"
    private const val HOST = "connection.v1"

    private fun key(): SecretKey {
        val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        return store.getKey(ALIAS, null) as? SecretKey ?: KeyGenerator.getInstance("AES", "AndroidKeyStore").run {
            init(KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build())
            generateKey()
        }
    }

    @Synchronized
    fun putSecret(p: SharedPreferences, name: String, value: String) {
        val editor = p.edit().remove(name)
        if (value.isEmpty()) editor.remove("enc.$name")
        else {
            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.ENCRYPT_MODE, key())
            cipher.updateAAD(name.toByteArray())
            val bytes = cipher.iv + cipher.doFinal(value.toByteArray())
            editor.putString("enc.$name", Base64.encodeToString(bytes, Base64.NO_WRAP))
        }
        check(editor.commit())
    }

    @Synchronized
    fun readSecret(p: SharedPreferences, name: String): String {
        val encoded = p.getString("enc.$name", null)
        if (encoded == null) {
            val legacy = p.getString(name, null) ?: return ""
            putSecret(p, name, legacy)
            return legacy
        }
        return runCatching {
            val bytes = Base64.decode(encoded, Base64.NO_WRAP)
            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, bytes, 0, 12))
            cipher.updateAAD(name.toByteArray())
            String(cipher.doFinal(bytes, 12, bytes.size - 12), Charsets.UTF_8)
        }.getOrDefault("")
    }

    fun saveConnection(context: Context, value: String) = putSecret(prefs(context), HOST, value)
    fun connection(context: Context): String {
        readSecret(prefs(context), KEY_API_KEY)
        val other = context.getSharedPreferences("secrets", Context.MODE_PRIVATE)
        other.all.filter { !it.key.startsWith("enc.") && it.value is String }.keys.forEach { readSecret(other, it) }
        return readSecret(prefs(context), HOST)
    }

    fun loadL2Config(context: Context): L2ApiConfig {
        val p = prefs(context)
        return L2ApiConfig(
            baseUrl = p.getString(KEY_BASE_URL, "https://dashscope.aliyuncs.com/compatible-mode/v1")
                ?: "https://dashscope.aliyuncs.com/compatible-mode/v1",
            model = p.getString(KEY_MODEL, "qwen-plus") ?: "qwen-plus",
            apiKey = readSecret(p, KEY_API_KEY),
        )
    }

    fun saveL2Config(context: Context, baseUrl: String?, model: String?, apiKey: String?) {
        val ed = prefs(context).edit()
        if (!baseUrl.isNullOrBlank()) ed.putString(KEY_BASE_URL, baseUrl.trim())
        if (!model.isNullOrBlank()) ed.putString(KEY_MODEL, model.trim())
        if (apiKey != null) putSecret(prefs(context), KEY_API_KEY, apiKey.trim())
        ed.apply()
    }

    fun loadConfirmPolicy(context: Context): ConfirmPolicy {
        val raw = prefs(context).getString(KEY_POLICY, ConfirmPolicy.ASK_EVERY_TIME.name)
        return runCatching { ConfirmPolicy.valueOf(raw ?: "") }
            .getOrDefault(ConfirmPolicy.ASK_EVERY_TIME)
    }

    fun saveConfirmPolicy(context: Context, policy: ConfirmPolicy) {
        prefs(context).edit().putString(KEY_POLICY, policy.name).apply()
    }

    /** Accessibility first. Only use the old visual loop when explicitly selected. */
    fun loadL2Engine(context: Context): String =
        prefs(context).getString(KEY_L2_ENGINE, "dsh") ?: "dsh"

    fun saveL2Engine(context: Context, mode: String) {
        val clean = if (mode == "dsh") "dsh" else "legacy"
        prefs(context).edit().putString(KEY_L2_ENGINE, clean).apply()
    }

    fun isOrbEnabled(context: Context): Boolean =
        prefs(context).getBoolean(KEY_ORB_ENABLED, !context.packageName.endsWith(".zivora"))

    fun setOrbEnabled(context: Context, enabled: Boolean) {
        prefs(context).edit().putBoolean(KEY_ORB_ENABLED, enabled).apply()
    }

    fun loadOrbPos(context: Context): Pair<Int, Int> {
        val p = prefs(context)
        return p.getInt(KEY_ORB_X, -1) to p.getInt(KEY_ORB_Y, -1)
    }

    fun saveOrbPos(context: Context, x: Int, y: Int) {
        prefs(context).edit().putInt(KEY_ORB_X, x).putInt(KEY_ORB_Y, y).apply()
    }
}
