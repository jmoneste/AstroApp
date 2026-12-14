package org.observatory.alpaca

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp

@Composable
fun ProfileScreen(server: String, devices: List<AlpacaDevice>, onBack: () -> Unit, open: (RigProfile) -> Unit) {
    val context = LocalContext.current
    var profiles by remember { mutableStateOf(ProfileStore(context).all()) }
    var name by remember { mutableStateOf("") }
    var picked by remember { mutableStateOf(setOf<String>()) }
    var editing by remember { mutableStateOf<RigProfile?>(null) }
    var message by remember { mutableStateOf("") }
    val cameras = devices.filter { it.type.equals("camera", true) }
    LazyColumn(Modifier.fillMaxSize().padding(20.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        item { TextButton(onClick = onBack) { Text("← Observatory") } }
        item { Text("Equipment profiles", style = MaterialTheme.typography.headlineMedium) }
        item { Text("Save up to three main cameras per profile. Profiles are local to this Android device.") }
        profiles.forEach { p -> item { Card(Modifier.fillMaxWidth()) { Column(Modifier.padding(16.dp)) {
            Text(p.name, style = MaterialTheme.typography.titleMedium); Text("${p.server} · ${p.cameraIds.size} cameras")
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Button(onClick = { open(p) }) { Text("Open rig") }
                OutlinedButton(onClick = { editing = p; name = p.name; picked = p.cameraIds.toSet() }) { Text("Edit") }
            }
        } } } }
        item { HorizontalDivider(); Text(if (editing == null) "New profile" else "Edit ${editing!!.name}", style = MaterialTheme.typography.titleMedium) }
        item { OutlinedTextField(name, { name = it }, label = { Text("Profile name") }, singleLine = true) }
        item { Text("Select main cameras (maximum 3)") }
        cameras.forEach { c -> item { Row { Checkbox(checked = c.uniqueId in picked, onCheckedChange = { checked -> picked = if (checked && picked.size < 3) picked + c.uniqueId else if (!checked) picked - c.uniqueId else picked }); Text(c.name) } } }
        item { Button(enabled = server.isNotBlank() && name.isNotBlank() && picked.isNotEmpty(), onClick = {
            try { val profile = editing?.copy(name = name.trim(), server = server, cameraIds = picked.toList()) ?: ProfileStore(context).new(name.trim(), server, picked.toList()); ProfileStore(context).save(profile); profiles = ProfileStore(context).all(); name = ""; picked = emptySet(); editing = null; message = "Profile saved." } catch (e: Exception) { message = e.message ?: "Could not save profile" }
        }) { Text("Save profile") } }
        if (message.isNotEmpty()) item { Text(message) }
    }
}
