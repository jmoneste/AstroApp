package org.observatory.alpaca

import androidx.compose.foundation.Image
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.ui.platform.LocalContext
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.unit.dp
import androidx.lifecycle.viewmodel.compose.viewModel

@Composable
fun ImagingWorkspace(profile: RigProfile, devices: List<AlpacaDevice>, back: () -> Unit) {
    val selected = profile.cameraIds.map { id -> devices.firstOrNull { it.uniqueId == id && it.type.equals("camera", true) } }
    BoxWithConstraints(Modifier.fillMaxSize()) {
        val columns = if (maxWidth >= 720.dp) 2 else 1
        LazyColumn(Modifier.fillMaxSize().padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            item { Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) { TextButton(onClick = back) { Text("← Profiles") }; Text(profile.name, style = MaterialTheme.typography.headlineSmall) } }
            item { Text("${profile.server} · Independent camera controls", style = MaterialTheme.typography.labelLarge) }
            item { Text("Do not capture with a camera already in use by PHD2 or another client.", style = MaterialTheme.typography.bodySmall) }
            if (devices.isEmpty()) item { Text("Loading server devices…") }
            selected.chunked(columns).forEach { group -> item { Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                group.forEach { device -> Box(Modifier.weight(1f)) {
                    if (device == null) Card(Modifier.fillMaxWidth()) { Text("Assigned camera unavailable. Check server and profile.", Modifier.padding(16.dp)) }
                    else CameraPanel(profile.server, device)
                } }
                if (group.size < columns) Spacer(Modifier.weight(1f))
            } } }
        }
    }
}

@Composable
fun CameraPanel(base: String, device: AlpacaDevice, previewHeight: androidx.compose.ui.unit.Dp = 300.dp) {
    val vm: DeviceViewModel = viewModel(key = "camera:$base:${device.uniqueId}")
    val state by vm.state.collectAsState()
    var exposure by remember(device.uniqueId) { mutableStateOf("1") }
    var confirm by remember { mutableStateOf(false) }
    var exportStatus by remember { mutableStateOf("") }
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val jpegExport = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("image/jpeg")) { uri ->
        val bitmap = state.preview
        if (uri != null && bitmap != null) scope.launch {
            try {
                withContext(Dispatchers.IO) {
                    val factor = minOf(1.0, 1600.0 / maxOf(bitmap.width, bitmap.height))
                    val scaled = if (factor < 1.0) android.graphics.Bitmap.createScaledBitmap(bitmap, (bitmap.width * factor).toInt().coerceAtLeast(1), (bitmap.height * factor).toInt().coerceAtLeast(1), true) else bitmap
                    try { context.contentResolver.openOutputStream(uri)?.use { check(scaled.compress(android.graphics.Bitmap.CompressFormat.JPEG, 85, it)) } ?: error("Cannot open destination") }
                    finally { if (scaled !== bitmap) scaled.recycle() }
                }
                exportStatus = "JPEG preview saved. Original camera data is not saved by this action."
            } catch (e: Exception) { exportStatus = "JPEG save failed: ${e.message}" }
        }
    }
    LaunchedEffect(base, device.uniqueId) { vm.select(base, device) }
    DisposableEffect(base, device.uniqueId) { onDispose { vm.leave() } }
    val v = state.values; val connected = v["connected"] == "true"; val seconds = exposure.toDoubleOrNull(); val min = v["exposuremin"]?.toDoubleOrNull(); val max = v["exposuremax"]?.toDoubleOrNull()
    Card(Modifier.fillMaxWidth()) { Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(v["name"]?.takeUnless { it.isBlank() || it == "unavailable" } ?: device.name, style = MaterialTheme.typography.titleLarge)
        Text("${if (connected) "Connected" else "Disconnected / unknown"} · Sensor ${v["ccdtemperature"] ?: "—"} °C · State ${v["camerastate"] ?: "—"}", style = MaterialTheme.typography.bodySmall)
        Surface(Modifier.fillMaxWidth().height(previewHeight), color = androidx.compose.ui.graphics.Color.Black) { Box(contentAlignment = androidx.compose.ui.Alignment.Center) {
            if (state.preview != null) Image(state.preview!!.asImageBitmap(), contentDescription = "Image from ${device.name}", modifier = Modifier.fillMaxSize(), contentScale = androidx.compose.ui.layout.ContentScale.Fit)
            else Text("No preview")
        } }
        var exposureMenu by remember { mutableStateOf(false) }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedTextField(exposure, { exposure = it }, label = { Text("Exposure seconds") }, singleLine = true, modifier = Modifier.weight(1f))
            Box { OutlinedButton(onClick = { exposureMenu = true }) { Text("Choose") }; DropdownMenu(expanded = exposureMenu, onDismissRequest = { exposureMenu = false }) {
                listOf(0.001, 0.01, 0.05, 0.1, 0.2, 0.5, 1.0, 2.0, 5.0, 10.0, 30.0, 60.0).filter { value -> min != null && max != null && value in min..max }.forEach { value -> DropdownMenuItem(text = { Text("$value s") }, onClick = { exposure = value.toString(); exposureMenu = false }) }
            } }
        }
        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            Button(enabled = connected && !state.busy && seconds != null && seconds.isFinite() && min != null && max != null && seconds in min..max, onClick = { confirm = true }) { Text("Expose") }
            OutlinedButton(enabled = connected && !state.busy && v["imageready"] == "true", onClick = { vm.loadImage(base, device) }) { Text("Preview") }
        }
        Row {
            if (state.looping) OutlinedButton(onClick = { vm.stopPreviewLoop() }) { Text("Stop loop after frame") }
            else OutlinedButton(enabled = connected && !state.busy && seconds != null && seconds.isFinite() && seconds > 0 && min != null && max != null && seconds in min..max, onClick = { seconds?.let { vm.startPreviewLoop(base, device, it) } }) { Text("Loop preview") }
        }
        if (state.preview != null) TextButton(onClick = { jpegExport.launch("observatory-preview.jpg") }) { Text("Save small JPEG preview") }
        if (exportStatus.isNotBlank()) Text(exportStatus, style = MaterialTheme.typography.bodySmall)
        Text(state.status, style = MaterialTheme.typography.bodySmall)
    } }
    if (confirm) AlertDialog(onDismissRequest = { confirm = false }, title = { Text("Start exposure?") }, text = { Text("${device.name}: $exposure seconds. A request timeout does not mean the exposure failed.") }, confirmButton = { TextButton(onClick = { confirm = false; vm.command(base, device, "startexposure", mapOf("Duration" to exposure, "Light" to "true")) }) { Text("Start") } }, dismissButton = { TextButton(onClick = { confirm = false }) { Text("Cancel") } })
}
