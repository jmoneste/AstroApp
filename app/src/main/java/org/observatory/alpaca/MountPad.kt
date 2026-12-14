package org.observatory.alpaca

import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.unit.dp
import androidx.compose.ui.platform.LocalLifecycleOwner
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import kotlin.math.roundToInt

@Composable
fun MountPad(base: String, device: AlpacaDevice, state: DeviceState, vm: DeviceViewModel) {
    val ra = remember(state.values["canmoveaxis0"], state.values["axisrates0"]) { parseAxisRates(state.values["axisrates0"], state.values["canmoveaxis0"] == "true") }
    val dec = remember(state.values["canmoveaxis1"], state.values["axisrates1"]) { parseAxisRates(state.values["axisrates1"], state.values["canmoveaxis1"] == "true") }
    val speeds = remember(ra, dec) { availableSlewSpeeds(ra, dec) }
    var speed by remember(device.uniqueId) { mutableDoubleStateOf(0.5) }
    var fast by remember(device.uniqueId) { mutableStateOf(false) }
    val selected = speeds.minByOrNull { kotlin.math.abs(it - speed) } ?: 0.0
    val selectedIndex = speeds.indexOf(selected).coerceAtLeast(0)
    val owner = LocalLifecycleOwner.current
    DisposableEffect(owner) {
        val observer = LifecycleEventObserver { _, event -> if (event == Lifecycle.Event.ON_STOP) vm.releaseMotion() }
        owner.lifecycle.addObserver(observer)
        onDispose { owner.lifecycle.removeObserver(observer); vm.releaseMotion() }
    }
    val allowed = state.values["connected"] == "true" && state.values["atpark"] == "false" && selected > 0 && (selected <= 1.0 || fast)
    val raAllowed = allowed && ra.any { it.supports(selected) }
    val decAllowed = allowed && dec.any { it.supports(selected) }
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text("Manual movement", style = MaterialTheme.typography.titleMedium)
        Text("Hold an arrow to move; release to stop. If the connection or app fails, a stop may not reach the mount. Keep the independent stop accessible.", style = MaterialTheme.typography.bodySmall)
        Text("Slew speed: ${formatSlewSpeed(selected)}°/s", style = MaterialTheme.typography.titleMedium)
        if (speeds.size > 1) {
            Slider(value = selectedIndex.toFloat(), onValueChange = { value -> val next = speeds[value.roundToInt().coerceIn(speeds.indices)]; if (next != selected) { speed = next; fast = false } }, valueRange = 0f..speeds.lastIndex.toFloat(), steps = (speeds.size - 2).coerceAtLeast(0), enabled = !state.busy)
            Text("0°/s                 ${formatSlewSpeed(speeds.last())}°/s", style = MaterialTheme.typography.bodySmall)
        } else Text("Mount movement rates unavailable", style = MaterialTheme.typography.bodySmall)
        if (selected > 1.0) Row { Checkbox(checked = fast, onCheckedChange = { fast = it }, enabled = !state.busy); Text("Enable high-speed movement") }
        Text("RA: ${if (ra.any { it.supports(selected) }) "available" else "unavailable"} · Dec: ${if (dec.any { it.supports(selected) }) "available" else "unavailable"}", style = MaterialTheme.typography.bodySmall)
        Row { Spacer(Modifier.width(72.dp)); HoldArrow("↑", decAllowed, 1, selected, base, device, vm) }
        Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
            HoldArrow("←", raAllowed, 0, -selected, base, device, vm)
            HoldArrow("↓", decAllowed, 1, -selected, base, device, vm)
            HoldArrow("→", raAllowed, 0, selected, base, device, vm)
        }
    }
}

@Composable
private fun HoldArrow(label: String, enabled: Boolean, axis: Int, rate: Double, base: String, device: AlpacaDevice, vm: DeviceViewModel) {
    val currentEnabled by rememberUpdatedState(enabled)
    Surface(shape = MaterialTheme.shapes.medium, color = if (enabled) MaterialTheme.colorScheme.secondaryContainer else MaterialTheme.colorScheme.surfaceVariant,
        modifier = Modifier.size(68.dp).pointerInput(axis, rate, base, device) {
            detectTapGestures(onPress = {
                if (currentEnabled) {
                    vm.startMotion(base, device, axis, rate)
                    try { tryAwaitRelease() } finally { vm.releaseMotion() }
                }
            })
        }) { Box(contentAlignment = androidx.compose.ui.Alignment.Center) { Text(label, style = MaterialTheme.typography.headlineMedium) } }
}
