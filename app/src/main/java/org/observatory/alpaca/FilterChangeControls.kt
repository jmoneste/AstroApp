package org.observatory.alpaca

import android.content.Context
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import org.json.JSONArray

@Composable
fun FilterChangeControls(base: String, wheel: AlpacaDevice, values: Map<String, String>, focusers: List<AlpacaDevice>, vm: DeviceViewModel, busy: Boolean) {
    val context = LocalContext.current; val prefs = context.getSharedPreferences("filter_annotations", Context.MODE_PRIVATE)
    val names = try { JSONArray(values["names"] ?: "[]") } catch (_: Exception) { JSONArray() }
    val driverOffsets = try { JSONArray(values["focusoffsets"] ?: "[]") } catch (_: Exception) { JSONArray() }
    var target by remember { mutableStateOf("") }
    var focusId by remember { mutableStateOf("") }
    var expand by remember { mutableStateOf(false) }
    var confirm by remember { mutableStateOf(false) }
    val focuser = focusers.firstOrNull { it.uniqueId == focusId } ?: focusers.singleOrNull()
    val slot = target.toIntOrNull()
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text("Focuser for filter offsets", style = MaterialTheme.typography.titleMedium)
        Box {
            OutlinedButton(onClick = { expand = true }, enabled = focusers.isNotEmpty()) { Text(focuser?.name ?: "Select focuser") }
            DropdownMenu(expanded = expand, onDismissRequest = { expand = false }) { focusers.forEach { f -> DropdownMenuItem(text = { Text(f.name) }, onClick = { focusId = f.uniqueId; expand = false }) } }
        }
        OutlinedTextField(target, { target = it }, label = { Text("Filter position (zero based)") }, singleLine = true)
        Button(enabled = !busy && focuser != null && slot != null && slot in 0 until names.length() && driverOffsets.length() == names.length(), onClick = { confirm = true }) { Text("Change filter and apply offset") }
    }
    if (confirm && focuser != null && slot != null) AlertDialog(onDismissRequest = { confirm = false }, title = { Text("Change filter and adjust focus?") }, text = { Text("The focuser ${focuser.name} will move by the difference between the new and previous filter offsets, within its reported limits.") }, confirmButton = { TextButton(onClick = {
        val offsets = (0 until names.length()).map { i -> prefs.getInt("${wheel.uniqueId}:$i:offset", driverOffsets.getInt(i)) }
        confirm = false; vm.changeFilter(base, wheel, focuser, slot, offsets)
    }) { Text("Confirm") } }, dismissButton = { TextButton(onClick = { confirm = false }) { Text("Cancel") } })
}
