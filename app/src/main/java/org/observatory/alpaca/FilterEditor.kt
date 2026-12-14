package org.observatory.alpaca

import android.content.Context
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import org.json.JSONArray

@Composable
fun FilterEditor(device: AlpacaDevice, values: Map<String, String>) {
    val prefs = LocalContext.current.getSharedPreferences("filter_annotations", Context.MODE_PRIVATE)
    val names = try { JSONArray(values["names"] ?: "[]") } catch (_: Exception) { JSONArray() }
    val offsets = try { JSONArray(values["focusoffsets"] ?: "[]") } catch (_: Exception) { JSONArray() }
    var selected by remember { mutableIntStateOf(-1) }
    var name by remember { mutableStateOf("") }
    var offset by remember { mutableStateOf("") }
    var revision by remember { mutableIntStateOf(0) }
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text("Filter labels and offsets", style = MaterialTheme.typography.titleMedium)
        Text("Offsets are stored in the app and applied when changing filters with a focuser selected.", style = MaterialTheme.typography.bodySmall)
        for (i in 0 until names.length()) {
            val key = "${device.uniqueId}:$i"
            val label = remember(key, revision, values["names"]) { prefs.getString("$key:name", names.optString(i, "Filter $i")) ?: "Filter $i" }
            val focus = remember(key, revision, values["focusoffsets"]) { prefs.getInt("$key:offset", offsets.optInt(i, 0)) }
            TextButton(onClick = { selected = i; name = label; offset = focus.toString() }) { Text("$i · $label · offset $focus steps  ✎") }
        }
    }
    if (selected >= 0) AlertDialog(onDismissRequest = { selected = -1 }, title = { Text("Edit filter $selected") }, text = { Column {
        OutlinedTextField(name, { name = it }, label = { Text("Local label") }, singleLine = true)
        OutlinedTextField(offset, { offset = it }, label = { Text("Local focus offset (steps)") }, singleLine = true)
    } }, confirmButton = { TextButton(enabled = name.isNotBlank() && offset.toIntOrNull() != null, onClick = {
        val key = "${device.uniqueId}:$selected"
        prefs.edit().putString("$key:name", name.trim()).putInt("$key:offset", offset.toInt()).apply()
        selected = -1; revision++
    }) { Text("Save") } }, dismissButton = { TextButton(onClick = { selected = -1 }) { Text("Cancel") } })
}
