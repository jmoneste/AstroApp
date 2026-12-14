package org.observatory.alpaca

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.Image
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.runtime.snapshots.SnapshotStateList
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import org.json.JSONArray
import org.json.JSONObject

@Composable
fun GuidingScreen(base: String, back: () -> Unit) {
    val client = remember { PhdClient() }; val scope = rememberCoroutineScope()
    val context = androidx.compose.ui.platform.LocalContext.current
    val connection = remember { context.getSharedPreferences("phd_connection", android.content.Context.MODE_PRIVATE) }
    var host by remember { mutableStateOf(connection.getString("host", base.toHttpUrlOrNull()?.host ?: "") ?: "") }
    var port by remember { mutableStateOf(connection.getString("port", "4400") ?: "4400") }
    var connected by remember { mutableStateOf(false) }
    var anyConnected by remember { mutableStateOf(false) }
    var camera by remember { mutableStateOf("Unknown") }
    var mount by remember { mutableStateOf("Unknown") }
    var status by remember { mutableStateOf("Not connected to PHD2") }
    var calibrated by remember { mutableStateOf(false) }
    var exposureMs by remember { mutableIntStateOf(1000) }
    var exposureInput by remember { mutableStateOf("1") }
    var durations by remember { mutableStateOf<List<Int>>(emptyList()) }
    var error by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var confirm by remember { mutableStateOf("") }
    var phdProfiles by remember { mutableStateOf<List<Pair<Int, String>>>(emptyList()) }
    var activeProfile by remember { mutableIntStateOf(-1) }
    var profileMenu by remember { mutableStateOf(false) }
    var requestedProfile by remember { mutableIntStateOf(-1) }
    val points = remember(host, port) { mutableStateListOf<GuidePoint>() }
    var star by remember(host, port) { mutableStateOf<android.graphics.Bitmap?>(null) }
    var starMessage by remember { mutableStateOf("Select a guide star in PHD2 to view its cropped image.") }
    var autoStar by remember { mutableStateOf(true) }
    LaunchedEffect(host, port, autoStar, exposureMs) {
        while (autoStar) {
            try {
                val result = client.call(host, port.toInt(), "get_star_image", JSONArray().put(128)) as JSONObject
                star = guideStarBitmap(result); starMessage = "Selected-star crop, frame ${result.optInt("frame")}. Display stretch only."
            } catch (e: kotlinx.coroutines.CancellationException) { throw e }
            catch (e: Exception) { starMessage = "Star image unavailable: ${e.message}" }
            delay(exposureMs.toLong().coerceAtLeast(1))
        }
    }
    LaunchedEffect(host, port) {
        while (true) {
            try { val p = port.toIntOrNull() ?: error("Invalid port"); readGuideEvents(host, p) { point -> withContext(Dispatchers.Main) { points.add(point); if (points.size > 150) points.removeAt(0) } } }
            catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (_: Exception) { }
            delay(3000)
        }
    }
    suspend fun refresh() {
        val p = port.toIntOrNull() ?: error("Invalid PHD2 port")
        val equipment = client.call(host, p, "get_current_equipment") as? JSONObject ?: error("Invalid equipment response")
        val cam = equipment.optJSONObject("camera"); val mnt = equipment.optJSONObject("mount")
        camera = "${cam?.optString("name") ?: "Unknown"} (${if (cam?.optBoolean("connected") == true) "connected" else "disconnected"})"
        mount = "${mnt?.optString("name")?.ifBlank { "Not selected" } ?: "Not selected"} (${if (mnt?.optBoolean("connected") == true) "connected" else "disconnected"})"
        connected = cam?.optBoolean("connected") == true && mnt?.optBoolean("connected") == true
        anyConnected = listOf("camera", "mount", "aux_mount", "AO", "rotator").any { equipment.optJSONObject(it)?.optBoolean("connected") == true }
        status = client.call(host, p, "get_app_state").toString()
        val profiles = client.call(host, p, "get_profiles") as? JSONArray
        if (profiles != null) phdProfiles = (0 until profiles.length()).map { i -> profiles.getJSONObject(i).let { it.getInt("id") to it.getString("name") } }
        val currentProfile = client.call(host, p, "get_profile") as? JSONObject
        if (currentProfile != null) activeProfile = currentProfile.optInt("id", -1)
        calibrated = client.call(host, p, "get_calibrated") == true
        val current = (client.call(host, p, "get_exposure") as? Number)?.toInt()
        if (current != null && current > 0) exposureMs = current
        val available = client.call(host, p, "get_exposure_durations") as? JSONArray
        if (available != null) durations = (0 until available.length()).mapNotNull { i -> available.optInt(i).takeIf { it > 0 } }
        error = ""
    }
    LaunchedEffect(host, port) { while (true) { try { refresh() } catch (e: Exception) { connected = false; status = "Unavailable"; error = e.message ?: "Connection failed" }; delay(5000) } }
    fun run(method: String, params: JSONArray = JSONArray()) { scope.launch {
        busy = true
        try { val p = port.toIntOrNull() ?: error("Invalid port"); if (method == "guide" || method == "loop" || method == "find_star") { refresh(); check(connected) { "PHD2 equipment is disconnected" } }; client.call(host, p, method, params); refresh() }
        catch (e: Exception) { error = "PHD2 request failed or timed out: ${e.message}. Check actual PHD2 state before retrying." }
        finally { busy = false }
    } }
    fun changeProfile(id: Int) { scope.launch {
        busy = true
        try {
            val p = port.toIntOrNull() ?: error("Invalid port")
            refresh()
            if (anyConnected) client.call(host, p, "set_connected", JSONArray().put(false))
            client.call(host, p, "set_profile", JSONArray().put(id))
            refresh()
        } catch (e: Exception) { error = "Could not change PHD2 profile: ${e.message}. Check current equipment state." }
        finally { busy = false }
    } }
    LazyColumn(Modifier.fillMaxSize().padding(20.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        item { TextButton(onClick = back) { Text("← Equipment") } }
        item { Text("Guiding", style = MaterialTheme.typography.headlineMedium) }
        item { GuideGraph(points) }
        item { Text("Guide star", style = MaterialTheme.typography.titleMedium) }
        item { val height = (androidx.compose.ui.platform.LocalConfiguration.current.screenHeightDp * 0.48f).dp
            Surface(Modifier.fillMaxWidth().height(height), color = androidx.compose.ui.graphics.Color.Black, shape = MaterialTheme.shapes.medium) {
                Box(contentAlignment = androidx.compose.ui.Alignment.Center) {
                    star?.let { Image(it.asImageBitmap(), contentDescription = "PHD2 selected star crop", modifier = Modifier.fillMaxSize(), contentScale = androidx.compose.ui.layout.ContentScale.Fit) }
                        ?: Text("Waiting for a selected guide star")
                }
            }
        }
        item { Text(starMessage, style = MaterialTheme.typography.bodySmall) }
        item { Row { Checkbox(checked = autoStar, onCheckedChange = { autoStar = it }); Text("Refresh star crop at exposure interval (${exposureMs / 1000.0} s)") } }
        item { OutlinedButton(enabled = !busy, onClick = { scope.launch {
            busy = true; try { val result = client.call(host, port.toInt(), "get_star_image", JSONArray().put(128)) as JSONObject; star = guideStarBitmap(result); starMessage = "Selected-star crop, frame ${result.optInt("frame")}. Display stretch only." } catch (e: Exception) { starMessage = "Star image unavailable: ${e.message}" } finally { busy = false }
        } }) { Text("Refresh star image") } }
        item { Text("Configure equipment profiles in PHD2 and ensure the equipment is attached to the PC.") }
        item { Box {
            OutlinedButton(onClick = { profileMenu = true }, enabled = !busy && phdProfiles.isNotEmpty()) { Text("PHD2 profile: ${phdProfiles.firstOrNull { it.first == activeProfile }?.second ?: "Select"}") }
            DropdownMenu(expanded = profileMenu, onDismissRequest = { profileMenu = false }) { phdProfiles.forEach { (id, name) -> DropdownMenuItem(text = { Text(name) }, onClick = { profileMenu = false; requestedProfile = id; confirm = "Change profile" }) } }
        } }
        item { OutlinedTextField(exposureInput, { exposureInput = it }, label = { Text("Guide exposure (seconds)") }, singleLine = true) }
        item { val ms = exposureInput.toDoubleOrNull()?.let { (it * 1000).toInt() }; Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(enabled = !busy && connected && ms != null && ms in durations, onClick = { if (ms != null) run("set_exposure", JSONArray().put(ms)) }) { Text("Set exposure") }
            Text("Current: ${exposureMs / 1000.0} s")
        } }
        item { Text("Available: ${durations.joinToString { "${it / 1000.0}s" }}", style = MaterialTheme.typography.bodySmall) }
        item { OutlinedTextField(host, { host = it; connection.edit().putString("host", it).apply() }, label = { Text("PHD2 host") }, singleLine = true) }
        item { OutlinedTextField(port, { port = it; connection.edit().putString("port", it).apply() }, label = { Text("PHD2 port") }, singleLine = true) }
        item { Text("Guide camera: $camera\nMount: $mount\nState: $status\nCalibrated: ${if (calibrated) "yes" else "no"}") }
        if (error.isNotBlank()) item { Text(error, color = MaterialTheme.colorScheme.error) }
        item { Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(enabled = !busy && !connected, onClick = { confirm = "Connect equipment" }) { Text("Connect") }
            OutlinedButton(enabled = !busy && connected, onClick = { run("stop_capture") }) { Text("Stop") }
            OutlinedButton(enabled = !busy && anyConnected, onClick = { confirm = "Disconnect equipment" }) { Text("Disconnect") }
        } }
        item { Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(enabled = !busy && connected, onClick = { run("loop") }) { Text("Loop") }
            OutlinedButton(enabled = !busy && connected, onClick = { run("find_star") }) { Text("Find star") }
        } }
        item { Button(enabled = !busy && connected, onClick = { confirm = "Start guiding" }) { Text("Guide") } }
    }
    if (confirm.isNotEmpty()) AlertDialog(onDismissRequest = { confirm = "" }, title = { Text(confirm) }, text = { Text(when (confirm) { "Change profile" -> "PHD2 equipment will be disconnected before changing profiles. This can stop an active guiding session."; "Disconnect equipment" -> "Disconnect PHD2 equipment? Stop guiding before disconnecting."; else -> "Verify the selected equipment and surroundings are safe." }) }, confirmButton = { TextButton(onClick = {
        val action = confirm; confirm = ""
        when (action) {
            "Connect equipment" -> run("set_connected", JSONArray().put(true))
            "Disconnect equipment" -> run("set_connected", JSONArray().put(false))
            "Change profile" -> changeProfile(requestedProfile)
            else -> run("guide", JSONArray().put(JSONObject().put("pixels", 1.5).put("time", 10).put("timeout", 60)).put(false))
        }
    }) { Text("Confirm") } }, dismissButton = { TextButton(onClick = { confirm = "" }) { Text("Cancel") } })
}
