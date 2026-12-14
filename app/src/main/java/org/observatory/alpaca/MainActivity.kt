package org.observatory.alpaca

import android.os.Bundle
import android.widget.Toast
import androidx.activity.compose.BackHandler
import androidx.compose.ui.platform.LocalContext
import android.os.SystemClock
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val prefs = getSharedPreferences("server", MODE_PRIVATE)
        setContent { MaterialTheme(colorScheme = darkColorScheme(primary = Color(0xFF91D9B2), secondary = Color(0xFF80C9DA), background = Color(0xFF10161B), surface = Color(0xFF141C22), surfaceVariant = Color(0xFF29363D))) {
            val vm: ObservatoryViewModel = viewModel()
            var address by remember { mutableStateOf(prefs.getString("address", "") ?: "") }
            val state by vm.state.collectAsState()
            val deviceVm: DeviceViewModel = viewModel()
            val deviceState by deviceVm.state.collectAsState()
            var selected by remember { mutableStateOf<AlpacaDevice?>(null) }
            var guiding by remember { mutableStateOf(false) }
            var equipmentView by remember { mutableStateOf(false) }
            var setup by remember { mutableStateOf(true) }
            var rig by remember { mutableStateOf<RigProfile?>(null) }
            var lastExitPress by remember { mutableLongStateOf(0L) }
            val context = LocalContext.current
            BackHandler {
                if (selected != null) { deviceVm.leave(); selected = null; equipmentView = true }
                else if (guiding) guiding = false
                else if (equipmentView) equipmentView = false
                else if (!setup) setup = true
                else { val now = SystemClock.elapsedRealtime(); if (lastExitPress != 0L && now - lastExitPress < 2500) (context as? ComponentActivity)?.finish() else { lastExitPress = now; Toast.makeText(context, "Press again to exit the application", Toast.LENGTH_SHORT).show() } }
            }
            Surface(Modifier.fillMaxSize()) {
                when {
                    selected != null -> DeviceScreen(address, selected!!, deviceState, deviceVm, state.devices) { deviceVm.leave(); selected = null; equipmentView = true }
                    guiding -> GuidingScreen(address) { guiding = false }
                    equipmentView -> EquipmentScreen(address, state.devices.filter { rig?.deviceIds.isNullOrEmpty() || it.uniqueId in (rig?.deviceIds ?: emptyList()) }, { equipmentView = false }, { equipmentView = false; setup = true }) { device -> selected = device; deviceVm.select(address, device) }
                    setup || rig == null -> SetupScreen(address, { address = it }, state, { vm.discover() }, { prefs.edit().putString("address", address).apply(); vm.connect(address) }) { profile -> rig = profile; setup = false }
                    else -> SessionScreen(rig!!, state.devices, equipment = { equipmentView = true }, guiding = { guiding = true })
                }
            }
        } }
    }
}

data class ServerInfo(val name: String, val manufacturer: String, val version: String, val location: String, val versions: String)
data class ScreenState(val serverAddress: String = "", val serverInfo: ServerInfo? = null, val message: String = "Enter a server URL or search the local network.", val servers: List<String> = emptyList(), val devices: List<AlpacaDevice> = emptyList())
class ObservatoryViewModel : ViewModel() {
    private val client = AlpacaClient()
    private val mutable = MutableStateFlow(ScreenState())
    val state = mutable.asStateFlow()
    fun discover() { viewModelScope.launch {
        mutable.value = ScreenState(message = "Searching for servers…")
        try { val servers = client.discover(); mutable.value = ScreenState(message = if (servers.isEmpty()) "No servers responded." else "Select a discovered server.", servers = servers) }
        catch (e: Exception) { mutable.value = ScreenState(message = "Discovery failed: ${e.message}") }
    } }
    fun connect(address: String) { viewModelScope.launch {
        val url = address.toHttpUrlOrNull()
        if (url == null || url.encodedPath != "/" || url.query != null || url.username.isNotEmpty() || url.password.isNotEmpty()) { mutable.value = ScreenState(message = "Enter an HTTP or HTTPS origin with a port; paths and credentials are not supported."); return@launch }
        mutable.value = ScreenState(message = "Loading server…")
        try {
            val versions = client.read(address, "/management/apiversions")
            val description = client.read(address, "/management/v1/description") as? org.json.JSONObject ?: error("Invalid server description")
            val devices = client.devices(address)
            mutable.value = ScreenState(serverAddress = address, message = "${devices.size} configured devices", devices = devices, serverInfo = ServerInfo(description.optString("ServerName", "Unknown"), description.optString("Manufacturer", "Unknown"), description.optString("ManufacturerVersion", "Unknown"), description.optString("Location", "Not specified"), versions.toString().trim('[', ']')))
        } catch (e: Exception) { mutable.value = ScreenState(message = "Connection failed: ${e.message}") }
    } }
}
