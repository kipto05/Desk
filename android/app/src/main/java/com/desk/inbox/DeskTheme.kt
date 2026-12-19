package com.desk.inbox

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

private val DeskDarkColors = darkColorScheme(
    primary = Color(0xFF8FD9CC),
    onPrimary = Color(0xFF062E29),
    secondary = Color(0xFFB4C9E7),
    background = Color(0xFF0D1117),
    surface = Color(0xFF151B23),
    surfaceContainer = Color(0xFF1D2630),
    onBackground = Color(0xFFE7EDF3),
    onSurface = Color(0xFFE7EDF3),
    onSurfaceVariant = Color(0xFFABB8C5),
    error = Color(0xFFFFB4AB),
)

private val DeskLightColors = lightColorScheme(
    primary = Color(0xFF176F65),
    onPrimary = Color.White,
    secondary = Color(0xFF526783),
    background = Color(0xFFF4F7FA),
    surface = Color.White,
    surfaceContainer = Color(0xFFEAF0F5),
    onBackground = Color(0xFF17212B),
    onSurface = Color(0xFF17212B),
    onSurfaceVariant = Color(0xFF586979),
)

@Composable
fun DeskTheme(darkTheme: Boolean, content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = if (darkTheme) DeskDarkColors else DeskLightColors,
        content = content,
    )
}
