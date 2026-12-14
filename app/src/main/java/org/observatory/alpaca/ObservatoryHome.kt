package org.observatory.alpaca

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp

@Composable
fun ObservatoryHome(address: String, changeAddress: (String) -> Unit, state: ScreenState, mainCameras: List<AlpacaDevice>, roleMessage: String, load: () -> Unit, discover: () -> Unit, guide: () -> Unit, profiles: () -> Unit, select: (AlpacaDevice) -> Unit) {
    var serverPanel by remember { mutableStateOf(state.devices.isEmpty()) }
    var cameraId by remember { mutableStateOf("") }
    val visibleDevices = if (state.serverAddress == address) state.devices else emptyList()
    val cameras = visibleDevices.filter { it in mainCameras }
    val camera = cameras.firstOrNull { it.uniqueId == cameraId } ?: cameras.firstOrNull()
    BoxWithConstraints(Modifier.fillMaxSize()) {
        val wide = maxWidth >= 760.dp
        Column(Modifier.fillMaxSize().padding(if (wide) 20.dp else 12.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                Column { Text("OBSERVATORY", color = MaterialTheme.colorScheme.primary, style = MaterialTheme.typography.labelLarge); Text("Imaging", style = MaterialTheme.typography.headlineMedium) }
                TextButton(onClick = { serverPanel = !serverPanel }) { Text(if (state.serverInfo != null) "●  Server" else "○  Server") }
            }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                FilledTonalButton(onClick = guide) { Text("Guiding") }
                FilledTonalButton(onClick = profiles) { Text("Profiles") }
            }
            if (serverPanel) Card(Modifier.fillMaxWidth()) { Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                OutlinedTextField(address, changeAddress, label = { Text("Alpaca server URL") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) { Button(onClick = { load(); serverPanel = false }) { Text("Connect") }; OutlinedButton(onClick = discover) { Text("Discover") } }
                Text(state.message, style = MaterialTheme.typography.bodySmall)
                state.servers.forEach { url -> TextButton(onClick = { changeAddress(url); serverPanel = true }) { Text(url) } }
                if (address.startsWith("http://")) Text("HTTP is unencrypted. Use a trusted LAN.", color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
            } }
            if (wide) Row(Modifier.weight(1f), horizontalArrangement = Arrangement.spacedBy(14.dp)) {
                LazyColumn(Modifier.weight(2f), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    item { Text("CAMERA", color = MaterialTheme.colorScheme.primary, style = MaterialTheme.typography.labelLarge) }
                    item { CameraPicker(cameras, cameraId) { cameraId = it }; if (roleMessage.isNotBlank()) Text(roleMessage, style = MaterialTheme.typography.bodySmall) }
                    if (camera != null) item { CameraPanel(address, camera) } else item { EmptyImage() }
                }
                LazyColumn(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(8.dp)) { item { Text("EQUIPMENT", color = MaterialTheme.colorScheme.primary, style = MaterialTheme.typography.labelLarge) }; visibleDevices.forEach { d -> item { EquipmentRow(d) { select(d) } } } }
            } else LazyColumn(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                item { Text("CAMERA", color = MaterialTheme.colorScheme.primary, style = MaterialTheme.typography.labelLarge) }
                item { CameraPicker(cameras, cameraId) { cameraId = it }; if (roleMessage.isNotBlank()) Text(roleMessage, style = MaterialTheme.typography.bodySmall) }
                if (camera != null) item { CameraPanel(address, camera) } else item { EmptyImage() }
                item { Text("EQUIPMENT", color = MaterialTheme.colorScheme.primary, style = MaterialTheme.typography.labelLarge) }
                visibleDevices.forEach { d -> item { EquipmentRow(d) { select(d) } } }
            }
        }
    }
}
@Composable private fun CameraPicker(cameras: List<AlpacaDevice>, selected: String, choose: (String) -> Unit) {
    var expanded by remember { mutableStateOf(false) }
    Box { TextButton(enabled = cameras.isNotEmpty(), onClick = { expanded = true }) { Text(cameras.firstOrNull { it.uniqueId == selected }?.name ?: cameras.firstOrNull()?.name ?: "No camera selected") }
        DropdownMenu(expanded, onDismissRequest = { expanded = false }) { cameras.forEach { c -> DropdownMenuItem(text = { Text(c.name) }, onClick = { choose(c.uniqueId); expanded = false }) } }
    }
}
@Composable private fun EmptyImage() { Surface(Modifier.fillMaxWidth().height(260.dp), color = Color(0xFF090E12), shape = MaterialTheme.shapes.medium) { Box(contentAlignment = androidx.compose.ui.Alignment.Center) { Text("Connect an Alpaca camera to begin") } } }
@Composable private fun EquipmentRow(device: AlpacaDevice, click: () -> Unit) { Card(onClick = click, modifier = Modifier.fillMaxWidth()) { Row(Modifier.fillMaxWidth().padding(14.dp), horizontalArrangement = Arrangement.SpaceBetween) { Column { Text(device.name, style = MaterialTheme.typography.titleSmall); Text(device.type, style = MaterialTheme.typography.bodySmall) }; Text("›", style = MaterialTheme.typography.headlineSmall) } } }
