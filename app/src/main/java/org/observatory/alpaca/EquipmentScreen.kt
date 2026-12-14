package org.observatory.alpaca

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.launch

@Composable
fun EquipmentScreen(base: String, devices: List<AlpacaDevice>, back: () -> Unit, edit: () -> Unit, openDevice: (AlpacaDevice) -> Unit) {
    val scope = rememberCoroutineScope(); var busy by remember { mutableStateOf(false) }; var outcomes by remember { mutableStateOf<Map<String,String>>(emptyMap()) }
    LazyColumn(Modifier.fillMaxSize().padding(20.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        item { Row { TextButton(onClick = back) { Text("← Imaging") }; Text("Equipment", style = MaterialTheme.typography.headlineSmall) } }
        item { Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(enabled = !busy && devices.isNotEmpty(), onClick = { scope.launch { busy = true; val client = AlpacaClient(); val status = linkedMapOf<String,String>(); for (d in devices) { try { if (client.read(base, client.path(d, "connected")) != true) client.put(base, client.path(d, "connected"), mapOf("Connected" to "true")); status[d.uniqueId] = if (client.read(base, client.path(d, "connected")) == true) "Connected" else "Pending" } catch (e: Exception) { status[d.uniqueId] = "Error: ${e.message}" }; outcomes = status.toMap() }; busy = false } }) { Text(if (busy) "Connecting…" else "Connect all") }
            OutlinedButton(enabled = !busy, onClick = edit) { Text("Edit profile") }
        } }
        devices.forEach { d -> item { Card(onClick = { openDevice(d) }, modifier = Modifier.fillMaxWidth()) { Column(Modifier.padding(14.dp)) { Text(d.name, style = MaterialTheme.typography.titleMedium); Text("${d.type} · ${outcomes[d.uniqueId] ?: "Tap for controls"}") } } } }
    }
}
