package com.desk.inbox

import android.os.Bundle
import android.content.ComponentName
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

class MainActivity : ComponentActivity() {
    private lateinit var secureStore: SecureStore
    private var connection: ConnectionConfig? = null
    private val activityScope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private var heartbeatJob: Job? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        secureStore = SecureStore(applicationContext)
        connection = secureStore.load()
        setContent {
            val themePreferences = remember {
                getSharedPreferences(THEME_PREFERENCES, MODE_PRIVATE)
            }
            var darkTheme by remember {
                mutableStateOf(themePreferences.getBoolean(DARK_THEME_KEY, true))
            }
            var colorLauncherIcon by remember {
                mutableStateOf(themePreferences.getBoolean(COLOR_LAUNCHER_ICON_KEY, false))
            }
            DeskTheme(darkTheme = darkTheme) {
                DeskInboxScreen(
                    activity = this,
                    secureStore = secureStore,
                    initialConnection = connection,
                    darkTheme = darkTheme,
                    onThemeChanged = { enabled ->
                        darkTheme = enabled
                        themePreferences.edit().putBoolean(DARK_THEME_KEY, enabled).apply()
                    },
                    colorLauncherIcon = colorLauncherIcon,
                    onLauncherIconChanged = { enabled ->
                        colorLauncherIcon = enabled
                        themePreferences.edit().putBoolean(COLOR_LAUNCHER_ICON_KEY, enabled).apply()
                        applyLauncherIcon(enabled)
                    },
                    onConnectionChanged = { updatedConnection ->
                        connection = updatedConnection
                        restartHeartbeat()
                    },
                    onForgetConnection = {
                        connection = null
                        heartbeatJob?.cancel()
                    },
                )
            }
        }
        val colorLauncherIcon = getSharedPreferences(THEME_PREFERENCES, MODE_PRIVATE)
            .getBoolean(COLOR_LAUNCHER_ICON_KEY, false)
        applyLauncherIcon(colorLauncherIcon)
    }

    override fun onStart() {
        super.onStart()
        restartHeartbeat()
    }

    override fun onStop() {
        heartbeatJob?.cancel()
        heartbeatJob = null
        super.onStop()
    }

    override fun onDestroy() {
        activityScope.cancel()
        super.onDestroy()
    }

    private fun restartHeartbeat() {
        heartbeatJob?.cancel()
        val activeConnection = connection ?: return
        heartbeatJob = activityScope.launch {
            while (isActive) {
                try {
                    withContext(Dispatchers.IO) { DeskApiClient(activeConnection).heartbeat() }
                } catch (error: CancellationException) {
                    throw error
                } catch (_: Exception) {
                }
                delay(HEARTBEAT_INTERVAL_MILLIS)
            }
        }
    }

    private fun applyLauncherIcon(useColor: Boolean) {
        val selectedAlias = if (useColor) COLOR_ICON_ALIAS else MONOCHROME_ICON_ALIAS
        val inactiveAlias = if (useColor) MONOCHROME_ICON_ALIAS else COLOR_ICON_ALIAS
        packageManager.setComponentEnabledSetting(
            ComponentName(packageName, "$packageName.$selectedAlias"),
            android.content.pm.PackageManager.COMPONENT_ENABLED_STATE_ENABLED,
            android.content.pm.PackageManager.DONT_KILL_APP,
        )
        packageManager.setComponentEnabledSetting(
            ComponentName(packageName, "$packageName.$inactiveAlias"),
            android.content.pm.PackageManager.COMPONENT_ENABLED_STATE_DISABLED,
            android.content.pm.PackageManager.DONT_KILL_APP,
        )
    }

    private companion object {
        const val HEARTBEAT_INTERVAL_MILLIS = 15_000L
        const val THEME_PREFERENCES = "desk_preferences"
        const val DARK_THEME_KEY = "dark_theme"
        const val COLOR_LAUNCHER_ICON_KEY = "color_launcher_icon"
        const val MONOCHROME_ICON_ALIAS = "DeskMonochromeLauncher"
        const val COLOR_ICON_ALIAS = "DeskColorLauncher"
    }
}