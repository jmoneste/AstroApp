package org.observatory.alpaca

import android.content.Context
import androidx.compose.foundation.Image
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.lifecycle.viewmodel.compose.viewModel
import kotlinx.coroutines.launch

private val exposureOptions = listOf(0.001, 0.01, 0.05, 0.1, 0.2, 0.5, 1.0, 2.0, 3.0, 5.0, 10.0, 15.0, 30.0, 60.0, 120.0, 180.0, 300.0, 600.0, 900.0, 1200.0, 1800.0)
private fun exposureLabel(seconds: Double): String = if (seconds % 1.0 == 0.0) "${seconds.toLong()} s" else "$seconds s"

@Composable
fun SessionScreen(profile: RigProfile, devices: List<AlpacaDevice>, equipment: () -> Unit, guiding: () -> Unit) {
    val scope = rememberCoroutineScope(); val context = LocalContext.current
    val prefs = remember { context.getSharedPreferences("camera_options", Context.MODE_PRIVATE) }
    var chosen by remember { mutableStateOf(profile.cameraIds.firstOrNull() ?: "") }
    var cameraMenu by remember { mutableStateOf(false) }; var exposureMenu by remember { mutableStateOf(false) }
    var sbs by remember { mutableStateOf(false) }; var seconds by remember { mutableDoubleStateOf(1.0) }
    var confirm by remember { mutableStateOf(false) }; var launching by remember { mutableStateOf(false) }
    var result by remember { mutableStateOf("") }; var fullscreenId by remember { mutableStateOf<String?>(null) }
    val cameras = profile.cameraIds.mapNotNull { id -> devices.firstOrNull { it.uniqueId == id && it.type.equals("camera", true) } }
    val current = cameras.firstOrNull { it.uniqueId == chosen } ?: cameras.firstOrNull()
    val controls = cameras.associate { camera -> camera.uniqueId to viewModel<DeviceViewModel>(key = "camera:${profile.server}:${camera.uniqueId}") }
    val cameraStates = controls.mapValues { (_, vm) -> vm.state.collectAsState().value }
    val ids = cameras.map { it.uniqueId }
    LaunchedEffect(profile.server, ids) { cameras.forEach { camera -> controls[camera.uniqueId]?.select(profile.server, camera) } }
    DisposableEffect(profile.server, ids) { onDispose { controls.values.forEach { it.leave() } } }
    val mount = devices.firstOrNull { it.type.equals("telescope", true) && (profile.deviceIds.isEmpty() || it.uniqueId in profile.deviceIds) }
    val mountVm: DeviceViewModel = viewModel(key = "mount:${profile.id}")
    val mountState by mountVm.state.collectAsState()
    LaunchedEffect(mount?.uniqueId, profile.server) { if (mount != null) mountVm.select(profile.server, mount) }
    DisposableEffect(mount?.uniqueId, profile.server) { onDispose { mountVm.leave() } }
    val activeCameras = if (sbs) cameras else listOfNotNull(current)
    fun supports(camera: AlpacaDevice, duration: Double): Boolean {
        val values = cameraStates[camera.uniqueId]?.values ?: return false
        val min = values["exposuremin"]?.toDoubleOrNull(); val max = values["exposuremax"]?.toDoubleOrNull()
        return values["connected"] == "true" && min != null && max != null && duration in min..max
    }
    val ready = activeCameras.isNotEmpty() && (!sbs || cameras.size == profile.cameraIds.size) && activeCameras.all { supports(it, seconds) && cameraStates[it.uniqueId]?.busy == false }
    val runningLoop = activeCameras.any { cameraStates[it.uniqueId]?.looping == true }
    fun looping(camera: AlpacaDevice) = prefs.getBoolean("${profile.server}:${camera.uniqueId}:loop", false)
    @Composable fun Workspace(previewHeight: androidx.compose.ui.unit.Dp) {
        Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
                Box { OutlinedButton(enabled = cameras.isNotEmpty() && !sbs, onClick = { cameraMenu = true }) { Text(current?.name ?: "Main camera") }
                    DropdownMenu(cameraMenu, { cameraMenu = false }) { cameras.forEach { c -> DropdownMenuItem(text = { Text(c.name) }, onClick = { chosen = c.uniqueId; cameraMenu = false }) } }
                }
                Checkbox(checked = sbs, onCheckedChange = { sbs = it }); Text("SBS")
            }
            Row(Modifier.fillMaxWidth().height(previewHeight), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                val visible = if (sbs) profile.cameraIds else listOfNotNull(current?.uniqueId)
                if (visible.isEmpty()) Text("Select main cameras in the profile")
                visible.forEach { id ->
                    val camera = cameras.firstOrNull { it.uniqueId == id }; val cameraState = cameraStates[id]
                    PreviewTile(camera?.name ?: "Unavailable camera", cameraState?.preview, Modifier.weight(1f).fillMaxHeight()) { if (camera != null) fullscreenId = id }
                }
            }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                Box { OutlinedButton(onClick = { exposureMenu = true }, enabled = activeCameras.isNotEmpty() && !launching) { Text(exposureLabel(seconds)) }
                    DropdownMenu(exposureMenu, { exposureMenu = false }) { exposureOptions.filter { duration -> activeCameras.all { supports(it, duration) } }.forEach { duration -> DropdownMenuItem(text = { Text(exposureLabel(duration)) }, onClick = { seconds = duration; exposureMenu = false }) } }
                }
                Button(enabled = ready && !launching, onClick = { confirm = true }) { Text(if (sbs) "Start imaging" else "Capture") }
                if (runningLoop) OutlinedButton(onClick = { activeCameras.forEach { controls[it.uniqueId]?.stopPreviewLoop() } }) { Text("Stop after frame") }
            }
            activeCameras.forEach { camera -> val state = cameraStates[camera.uniqueId]; if (!state?.status.isNullOrBlank()) Text("${camera.name}: ${state?.status}", style = MaterialTheme.typography.bodySmall) }
            if (result.isNotBlank()) Text(result, style = MaterialTheme.typography.bodySmall)
        }
    }
    BoxWithConstraints(Modifier.fillMaxSize()) {
        val landscape = maxWidth > maxHeight
        val previewHeight = if (landscape) maxHeight * 0.58f else maxHeight * 0.44f
        Column(Modifier.fillMaxSize().padding(10.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                Text(profile.name, modifier = Modifier.weight(1f), style = MaterialTheme.typography.titleLarge)
                OutlinedButton(onClick = guiding) { Text("Guiding") }; OutlinedButton(onClick = equipment) { Text("Equipment") }
            }
            if (landscape) Row(Modifier.weight(1f), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                LazyColumn(Modifier.weight(.30f)) { item { TelescopePanel(profile.server, mount, mountState, mountVm) } }
                LazyColumn(Modifier.weight(.70f)) { item { Workspace(previewHeight) } }
            } else LazyColumn(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                item { Workspace(previewHeight) }; item { TelescopePanel(profile.server, mount, mountState, mountVm) }
            }
        }
    }
    fullscreenId?.let { id -> val camera = cameras.firstOrNull { it.uniqueId == id }; if (camera != null) PreviewViewer(camera.name, cameraStates[id]?.preview) { fullscreenId = null } }
    if (confirm) AlertDialog(onDismissRequest = { confirm = false }, title = { Text(if (sbs) "Start SBS exposures?" else "Capture image?") }, text = { Text("${activeCameras.size} camera(s) · ${exposureLabel(seconds)}. Each accepted frame will be downloaded for preview.") }, confirmButton = { TextButton(onClick = {
        confirm = false
        if (!sbs) current?.let { camera -> controls[camera.uniqueId]?.capturePreview(profile.server, camera, seconds, looping(camera)) }
        else scope.launch {
            launching = true
            try {
                val outcomes = SbsCapture(AlpacaClient()).start(profile.server, cameras, seconds)
                cameras.forEach { camera -> if (outcomes[camera.uniqueId] == "Accepted") controls[camera.uniqueId]?.capturePreview(profile.server, camera, seconds, looping(camera), alreadyStarted = true) }
                result = cameras.joinToString("\n") { "${it.name}: ${outcomes[it.uniqueId]}" }
            } catch (e: kotlinx.coroutines.CancellationException) { throw e }
            catch (e: Exception) { result = "SBS preflight failed: ${e.message}" }
            finally { launching = false }
        }
    }) { Text("Start") } }, dismissButton = { TextButton(onClick = { confirm = false }) { Text("Cancel") } })
}

@Composable private fun PreviewTile(title: String, bitmap: android.graphics.Bitmap?, modifier: Modifier = Modifier, open: () -> Unit) {
    Surface(modifier.clickable(onClick = open), color = Color.Black, shape = MaterialTheme.shapes.small) {
        Box(Modifier.fillMaxSize()) {
            if (bitmap != null) Image(bitmap.asImageBitmap(), contentDescription = "$title preview", modifier = Modifier.fillMaxSize(), contentScale = ContentScale.Fit)
            else Text("Waiting for preview", color = Color.LightGray, modifier = Modifier.align(Alignment.Center), style = MaterialTheme.typography.bodySmall)
            Text(title, color = Color.White, modifier = Modifier.align(Alignment.TopStart).padding(6.dp), style = MaterialTheme.typography.labelSmall)
        }
    }
}
@Composable private fun TelescopePanel(base: String, mount: AlpacaDevice?, state: DeviceState, vm: DeviceViewModel) {
    if (mount == null) { Text("No mount selected"); return }
    var ra by remember { mutableStateOf("") }; var dec by remember { mutableStateOf("") }; var confirm by remember { mutableStateOf(false) }
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(mount.name, style = MaterialTheme.typography.titleMedium)
        Text("RA ${state.values["rightascension"] ?: "—"} h · Dec ${state.values["declination"] ?: "—"}°")
        Text("Tracking ${state.values["tracking"] ?: "—"}")
        MountPad(base, mount, state, vm)
        Text("Go to coordinates", style = MaterialTheme.typography.titleMedium)
        OutlinedTextField(ra, { ra = it }, label = { Text("RA hours") }, singleLine = true)
        OutlinedTextField(dec, { dec = it }, label = { Text("Dec degrees") }, singleLine = true)
        val r = ra.toDoubleOrNull(); val d = dec.toDoubleOrNull()
        Button(enabled = !state.busy && state.values["canslewasync"] == "true" && state.values["atpark"] == "false" && r != null && r.isFinite() && r >= 0 && r < 24 && d != null && d.isFinite() && d in -90.0..90.0, onClick = { confirm = true }) { Text("Go to") }
        Text("Object search and plate-solved centering are not yet available.", style = MaterialTheme.typography.bodySmall)
        Text(state.status, style = MaterialTheme.typography.bodySmall)
    }
    if (confirm) AlertDialog(onDismissRequest = { confirm = false }, title = { Text("Slew mount?") }, text = { Text("Slew to RA $ra hours, Dec $dec degrees in the mount's coordinate system?") }, confirmButton = { TextButton(onClick = { confirm = false; vm.command(base, mount, "slewtocoordinatesasync", mapOf("RightAscension" to ra, "Declination" to dec)) }) { Text("Slew") } }, dismissButton = { TextButton(onClick = { confirm = false }) { Text("Cancel") } })
}
