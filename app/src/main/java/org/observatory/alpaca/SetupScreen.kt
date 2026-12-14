package org.observatory.alpaca

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.launch

@Composable
fun SetupScreen(address: String, setAddress: (String) -> Unit, state: ScreenState, discover: () -> Unit, load: () -> Unit, open: (RigProfile) -> Unit) {
    val context = LocalContext.current; val scope = rememberCoroutineScope(); val store = remember { ProfileStore(context) }
    var saved by remember { mutableStateOf(store.all()) }; var chosen by remember { mutableStateOf<RigProfile?>(null) }
    var editing by remember { mutableStateOf(false) }; var dropdown by remember { mutableStateOf(false) }
    var name by remember { mutableStateOf("") }; var mainIds by remember { mutableStateOf(setOf<String>()) }
    var selectedIds by remember { mutableStateOf(setOf<String>()) }; var results by remember { mutableStateOf<Map<String,String>>(emptyMap()) }
    var deleteCandidate by remember { mutableStateOf<RigProfile?>(null) }
    var busy by remember { mutableStateOf(false) }; var error by remember { mutableStateOf("") }; var message by remember { mutableStateOf("") }
    val current = if (state.serverAddress == address) state.devices else emptyList()
    fun selectProfile(p: RigProfile) { chosen = p; name = p.name; setAddress(p.server); mainIds = p.cameraIds.toSet(); selectedIds = p.deviceIds.ifEmpty { p.cameraIds }.toSet(); editing = false; results = emptyMap(); error = ""; message = "" }
    LazyColumn(Modifier.fillMaxSize().padding(20.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        item { Text("Alpaca Observatory", style = MaterialTheme.typography.headlineMedium) }
        item { Text("1 · Profile", style = MaterialTheme.typography.titleMedium) }
        item { Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Box {
                OutlinedButton(enabled = !busy, onClick = { dropdown = true }) { Text(chosen?.name ?: if (editing) "New profile" else "Select profile") }
                DropdownMenu(expanded = dropdown, onDismissRequest = { dropdown = false }) { saved.forEach { p -> DropdownMenuItem(text = { Text(p.name) }, onClick = { dropdown = false; selectProfile(p) }) } }
            }
            OutlinedButton(enabled = !busy, onClick = { chosen = null; name = ""; selectedIds = emptySet(); mainIds = emptySet(); editing = true; error = ""; message = ""; results = emptyMap() }) { Text("New") }
        } }
        if (chosen != null && !editing) item { Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedButton(enabled = !busy, onClick = { editing = true; message = ""; error = "" }) { Text("Edit profile") }
            OutlinedButton(enabled = !busy, onClick = { deleteCandidate = chosen }) { Text("Delete profile") }
        } }
        if (editing) item { OutlinedTextField(name, { name = it }, label = { Text("Profile name") }, singleLine = true, modifier = Modifier.fillMaxWidth()) }
        item { Text("2 · Alpaca server", style = MaterialTheme.typography.titleMedium) }
        item { OutlinedTextField(address, setAddress, label = { Text("Server URL and port") }, singleLine = true, enabled = editing || chosen == null, modifier = Modifier.fillMaxWidth()) }
        item { Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) { Button(enabled = !busy, onClick = load) { Text("List equipment") }; OutlinedButton(enabled = !busy, onClick = discover) { Text("Discover") } } }
        item { Text(state.message, style = MaterialTheme.typography.bodySmall) }
        state.servers.forEach { url -> item { TextButton(enabled = editing || chosen == null, onClick = { setAddress(url) }) { Text(url) } } }
        if (current.isNotEmpty() && (editing || chosen != null)) {
            item { Text("3 · Equipment and main cameras", style = MaterialTheme.typography.titleMedium) }
            current.forEach { d -> item { Card(Modifier.fillMaxWidth()) { Column(Modifier.padding(12.dp)) {
                Row { Checkbox(checked = d.uniqueId in selectedIds, enabled = editing && !busy, onCheckedChange = { checked -> selectedIds = if (checked) selectedIds + d.uniqueId else selectedIds - d.uniqueId; if (!checked) mainIds = mainIds - d.uniqueId }); Text("${d.name} · ${d.type}") }
                if (d.type.equals("camera", true)) Row { Checkbox(checked = d.uniqueId in mainIds, enabled = editing && !busy && d.uniqueId in selectedIds, onCheckedChange = { checked -> mainIds = if (checked && mainIds.size < 3) mainIds + d.uniqueId else if (!checked) mainIds - d.uniqueId else mainIds }); Text("Main camera") }
                results[d.uniqueId]?.let { Text(it, style = MaterialTheme.typography.bodySmall) }
            } } } }
        }
        if (editing) item { Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(enabled = !busy && name.isNotBlank() && selectedIds.isNotEmpty() && ((chosen != null && address == chosen?.server && selectedIds == chosen?.deviceIds?.ifEmpty { chosen?.cameraIds ?: emptyList() }?.toSet() && mainIds == chosen?.cameraIds?.toSet()) || (current.isNotEmpty() && selectedIds.all { id -> current.any { it.uniqueId == id } })), onClick = {
            try {
                val p = chosen?.copy(name = name.trim(), server = address, cameraIds = mainIds.toList(), deviceIds = selectedIds.toList()) ?: store.new(name.trim(), address, mainIds.toList()).copy(deviceIds = selectedIds.toList())
                store.save(p); saved = store.all(); chosen = p; editing = false; message = "Profile saved."; error = ""
            } catch (e: Exception) { error = "Could not save profile: ${e.message}" }
            }) { Text("Save profile") }
            OutlinedButton(enabled = !busy, onClick = { val p = chosen; if (p != null) selectProfile(p) else { editing = false; name = ""; mainIds = emptySet(); selectedIds = emptySet() }; error = ""; message = "" }) { Text("Cancel") }
        } }
        if (!editing && chosen != null) item { Button(enabled = !busy && current.isNotEmpty(), onClick = { scope.launch {
            busy = true; error = ""; val client = AlpacaClient(); val outcomes = linkedMapOf<String,String>(); val profile = chosen!!
            val selected = profile.deviceIds.ifEmpty { profile.cameraIds }.toSet(); val missing = selected - current.map { it.uniqueId }.toSet()
            if (missing.isNotEmpty() || selected.isEmpty()) error = "Some saved equipment is unavailable. Edit the profile or check the server."
            else {
                for (device in current.filter { it.uniqueId in selected }) {
                    try { if (client.read(address, client.path(device, "connected")) != true) client.put(address, client.path(device, "connected"), mapOf("Connected" to "true")); outcomes[device.uniqueId] = if (client.read(address, client.path(device, "connected")) == true) "Connected" else "Connection pending or unavailable" }
                    catch (e: kotlinx.coroutines.CancellationException) { throw e }
                    catch (e: Exception) { outcomes[device.uniqueId] = "Connection failed: ${e.message}" }
                    results = outcomes.toMap()
                }
                if (outcomes.values.all { it == "Connected" }) open(profile) else error = "Some devices did not connect. Check each status and retry."
            }
            busy = false
        } }) { Text(if (busy) "Connecting…" else "Connect equipment and open") } }
        if (message.isNotBlank()) item { Text(message, color = MaterialTheme.colorScheme.primary) }
        if (error.isNotBlank()) item { Text(error, color = MaterialTheme.colorScheme.error) }
    }
    deleteCandidate?.let { target ->
        AlertDialog(onDismissRequest = { deleteCandidate = null }, title = { Text("Delete profile?") },
            text = { Text("Delete ‘${target.name}’ from this device? Equipment and server settings will not be changed.") },
            confirmButton = { TextButton(onClick = {
                try { store.delete(target.id); saved = store.all(); if (chosen?.id == target.id) { chosen = null; editing = false; name = ""; selectedIds = emptySet(); mainIds = emptySet(); results = emptyMap() }; message = "Profile deleted."; error = "" }
                catch (e: Exception) { error = "Could not delete profile: ${e.message}" }
                deleteCandidate = null
            }) { Text("Delete") } }, dismissButton = { TextButton(onClick = { deleteCandidate = null }) { Text("Cancel") } })
    }
}
