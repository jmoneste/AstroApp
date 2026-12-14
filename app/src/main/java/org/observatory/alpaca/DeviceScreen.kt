package org.observatory.alpaca

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.Image
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import java.text.DateFormat
import java.util.Date

private data class Action(val label: String, val member: String, val params: Map<String, String> = emptyMap())

@Composable
fun DeviceScreen(base: String, device: AlpacaDevice, state: DeviceState, vm: DeviceViewModel, devices: List<AlpacaDevice>, back: () -> Unit) {
    var pending by remember { mutableStateOf<Action?>(null) }
    var input by remember { mutableStateOf("") }
    var coolerTarget by remember { mutableStateOf("10") }
    var offsetInput by remember { mutableStateOf("") }
    val cameraPrefs = androidx.compose.ui.platform.LocalContext.current.getSharedPreferences("camera_options", android.content.Context.MODE_PRIVATE)
    val loopKey = "$base:${device.uniqueId}:loop"
    var loopSetting by remember(base, device.uniqueId) { mutableStateOf(cameraPrefs.getBoolean(loopKey, false)) }
    var targetRa by remember { mutableStateOf("") }
    var targetDec by remember { mutableStateOf("") }
    val values = state.values
    val type = device.type.lowercase()
    val connected = values["connected"] == "true"
    fun offer(label: String, member: String, params: Map<String, String> = emptyMap()) { pending = Action(label, member, params) }
    LazyColumn(Modifier.fillMaxSize().padding(20.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        item { TextButton(onClick = back) { Text("← Equipment") } }
        item { Text(if (type == "camera") values["name"]?.takeUnless { it.isBlank() || it == "unavailable" } ?: device.name else device.name, style = MaterialTheme.typography.headlineSmall) }
        item { Text(if (connected) "Connected" else "Disconnected / unknown") }
        item { Text(state.status) }
        if (state.refreshed > 0) item { Text("Last polling pass: ${DateFormat.getTimeInstance().format(Date(state.refreshed))}. Values may be stale while offline.", style = MaterialTheme.typography.bodySmall) }
        if (type == "safetymonitor") item { Text(when(values["issafe"]) { "true" -> "SAFE (last reading)"; "false" -> "UNSAFE — take action using your independent safety system"; else -> "SAFETY UNKNOWN" }, color = if (values["issafe"] == "true") MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.error, style = MaterialTheme.typography.titleLarge) }
        item { Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(enabled = !state.busy && values["connected"] != "unavailable" && values.containsKey("connected"), onClick = { offer(if (connected) "Disconnect device" else "Connect device", "connected", mapOf("Connected" to (!connected).toString())) }) { Text(if (connected) "Disconnect" else "Connect") }
            val stop = when(type) { "telescope", "dome" -> "abortslew"; "focuser", "rotator" -> "halt"; "camera" -> if(values["canabortexposure"] == "true") "abortexposure" else null; "covercalibrator" -> "haltcover"; else -> null }
            if (stop != null && connected) OutlinedButton(enabled = !state.busy, onClick = { offer("Stop operation", stop) }) { Text("Stop") }
        } }
        if (connected && type == "camera") {
            item { Text("Sensor settings", style = MaterialTheme.typography.titleMedium) }
            item { Text("Bin ${values["binx"] ?: "—"} × ${values["biny"] ?: "—"}  ·  Pixel ${values["pixelsizex"] ?: "—"} × ${values["pixelsizey"] ?: "—"} µm") }
            item { Text("Offset: ${values["offset"] ?: "unavailable"}") }
            item { OutlinedTextField(offsetInput, { offsetInput = it }, label = { Text("Camera offset") }, singleLine = true) }
            item { val n = offsetInput.toIntOrNull(); val low = values["offsetmin"]?.toIntOrNull(); val high = values["offsetmax"]?.toIntOrNull(); val count = try { org.json.JSONArray(values["offsets"] ?: "[]").length() } catch (_: Exception) { 0 }; val valid = n != null && ((low != null && high != null && n in low..high) || (count > 0 && n in 0 until count))
                Button(enabled = !state.busy && valid, onClick = { offer("Set camera offset to $offsetInput", "offset", mapOf("Offset" to offsetInput)) }) { Text("Set offset") }
            }
            item { Text("Camera cooling", style = MaterialTheme.typography.titleMedium) }
            item { Text("Sensor: ${values["ccdtemperature"] ?: "unavailable"} °C · Target: ${values["setccdtemperature"] ?: "unavailable"} °C · Cooler: ${values["cooleron"] ?: "unavailable"}") }
            if (values["cangetcoolerpower"] == "true") item { Text("Cooler power: ${values["coolerpower"] ?: "unavailable"} %") }
            if (values["cansetccdtemperature"] == "true") {
                item { OutlinedTextField(coolerTarget, { coolerTarget = it }, label = { Text("Target temperature (°C)") }, singleLine = true) }
                item { val target = coolerTarget.toDoubleOrNull(); Button(enabled = !state.busy && target != null && target.isFinite() && target in -50.0..50.0, onClick = { offer("Set cooler target to $coolerTarget °C", "setccdtemperature", mapOf("SetCCDTemperature" to coolerTarget)) }) { Text("Set target") } }
                if (values["cooleron"] in listOf("true", "false")) item { Button(enabled = !state.busy, onClick = { val on = values["cooleron"] != "true"; offer(if (on) "Turn cooler on" else "Turn cooler off", "cooleron", mapOf("CoolerOn" to on.toString())) }) { Text(if (values["cooleron"] == "true") "Turn cooler off" else "Turn cooler on") } }
            }
            item { Row { Checkbox(checked = loopSetting, onCheckedChange = { loopSetting = it; cameraPrefs.edit().putBoolean(loopKey, it).apply() }); Text("Loop preview") } }
        }
        if (connected && type == "focuser") {
            item { Text("Position: ${values["position"] ?: "unavailable"}  ·  Moving: ${values["ismoving"] ?: "unavailable"}") }
            item { OutlinedTextField(input, { input = it }, label = { Text(if (values["absolute"] == "true") "Absolute position" else "Relative steps") }, singleLine = true) }
            item { val n = input.toIntOrNull(); val max = values["maxstep"]?.toIntOrNull(); val inc = values["maxincrement"]?.toIntOrNull(); val current = values["position"]?.toIntOrNull(); val absolute = values["absolute"]
                val valid = n != null && max != null && inc != null && if (absolute == "true") current != null && n in 0..max && kotlin.math.abs(n.toLong() - current.toLong()) <= inc else if (absolute == "false") kotlin.math.abs(n.toLong()) <= inc else false
                Button(enabled = !state.busy && valid, onClick = { offer("Move focuser to/by $input steps", "move", mapOf("Position" to input)) }) { Text("Move focuser") }
            }
        }
        if (connected && type == "filterwheel") {
            item { Text("Current position: ${values["position"] ?: "unavailable"}") }
            item { FilterEditor(device, values) }
            item { FilterChangeControls(base, device, values, devices.filter { it.type.equals("focuser", true) }, vm, state.busy) }
        }
        if (connected && type == "telescope") {
            item { MountInfo(base, device, values, vm) }
            item { MountPad(base, device, state, vm) }
            item { Text("Target coordinates (mount equatorial system)", style = MaterialTheme.typography.titleMedium) }
            item { OutlinedTextField(targetRa, { targetRa = it }, label = { Text("Right ascension, decimal hours (0–24)") }, singleLine = true) }
            item { OutlinedTextField(targetDec, { targetDec = it }, label = { Text("Declination, decimal degrees (−90–90)") }, singleLine = true) }
            item { val ra = targetRa.toDoubleOrNull(); val dec = targetDec.toDoubleOrNull(); val valid = ra != null && ra.isFinite() && ra >= 0 && ra < 24 && dec != null && dec.isFinite() && dec in -90.0..90.0
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    if (values["canslewasync"] == "true") Button(enabled = !state.busy && valid && values["atpark"] == "false", onClick = { offer("Slew to RA $targetRa h, Dec $targetDec°", "slewtocoordinatesasync", mapOf("RightAscension" to targetRa, "Declination" to targetDec)) }) { Text("Go to") }
                    if (values["cansync"] == "true") OutlinedButton(enabled = !state.busy && valid, onClick = { offer("Sync mount to RA $targetRa h, Dec $targetDec°", "synctocoordinates", mapOf("RightAscension" to targetRa, "Declination" to targetDec)) }) { Text("Sync") }
                }
            }
            if(values["canpark"] == "true") item { Button(enabled = !state.busy, onClick = { offer("Park mount", "park") }) { Text("Park mount") } }
            if(values["canunpark"] == "true") item { Button(enabled = !state.busy, onClick = { offer("Unpark mount", "unpark") }) { Text("Unpark mount") } }
            if(values["canfindhome"] == "true") item { Button(enabled = !state.busy, onClick = { offer("Home mount", "findhome") }) { Text("Find home") } }
            if(values["cansettracking"] == "true" && values["tracking"] in listOf("true", "false")) item { Button(enabled = !state.busy, onClick = { offer("Change tracking", "tracking", mapOf("Tracking" to (values["tracking"] != "true").toString())) }) { Text(if(values["tracking"] == "true") "Disable tracking" else "Enable tracking") } }
        }
        if (connected && type == "dome" && values["cansetshutter"] == "true") item { Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(enabled = !state.busy, onClick = { offer("Open shutter or roof", "openshutter") }) { Text("Open") }
            Button(enabled = !state.busy, onClick = { offer("Close shutter or roof", "closeshutter") }) { Text("Close") }
        } }
        if (type != "camera" && type != "telescope" && type != "focuser" && type != "filterwheel") {
            item { Text("Device readings", style = MaterialTheme.typography.titleMedium) }
            values.forEach { (key, value) -> item { Text("$key: $value") } }
        }
    }
    pending?.let { action -> AlertDialog(onDismissRequest = { pending = null }, title = { Text("Confirm ${action.label}") }, text = { Text("Verify the equipment and surroundings are safe. Commands are sent directly to the selected driver. A timeout does not prove the command failed.") }, confirmButton = { TextButton(onClick = { pending = null; vm.command(base, device, action.member, action.params) }) { Text("Confirm") } }, dismissButton = { TextButton(onClick = { pending = null }) { Text("Cancel") } }) }
}
