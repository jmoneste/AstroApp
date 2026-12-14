package org.observatory.alpaca

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.location.Location
import android.location.LocationManager
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import java.time.Instant
import java.text.DateFormat
import java.util.Date

@Composable
fun MountInfo(base: String, device: AlpacaDevice, values: Map<String, String>, vm: DeviceViewModel) {
    val context = LocalContext.current
    var location by remember { mutableStateOf<Location?>(null) }
    var message by remember { mutableStateOf("") }
    var confirm by remember { mutableStateOf("") }
    fun getLocation() {
        try {
            val manager = context.getSystemService(Context.LOCATION_SERVICE) as LocationManager
            location = manager.getProviders(true).mapNotNull { manager.getLastKnownLocation(it) }.maxByOrNull { it.time }
            message = if (location == null) "No recent tablet location available. Enable location and try again." else "Tablet location recorded ${DateFormat.getDateTimeInstance().format(Date(location!!.time))}; accuracy ${location!!.accuracy.toInt()} m."
        } catch (e: SecurityException) { message = "Location permission is required." }
    }
    val launcher = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { result -> if (result.values.any { it }) getLocation() else message = "Location permission denied." }
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text("Mount information", style = MaterialTheme.typography.titleMedium)
        Text("RA ${values["rightascension"] ?: "—"} h   Dec ${values["declination"] ?: "—"}°")
        Text("Altitude ${values["altitude"] ?: "—"}°   Azimuth ${values["azimuth"] ?: "—"}°")
        Text("Tracking ${values["tracking"] ?: "—"}   Slewing ${values["slewing"] ?: "—"}   Pier ${values["sideofpier"] ?: "—"}")
        Text("Sidereal ${values["siderealtime"] ?: "—"} h   System ${values["equatorialsystem"] ?: "—"}")
        Text("Site ${values["sitelatitude"] ?: "—"}°, ${values["sitelongitude"] ?: "—"}° · ${values["siteelevation"] ?: "—"} m")
        Text("Mount UTC: ${values["utcdate"] ?: "unavailable"}")
        Text("Tablet UTC: ${Instant.now()}", style = MaterialTheme.typography.bodySmall)
        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            OutlinedButton(onClick = { confirm = "time" }) { Text("Tablet → mount time") }
            OutlinedButton(onClick = {
                if (context.checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED || context.checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED) getLocation()
                else launcher.launch(arrayOf(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION))
            }) { Text("Get tablet location") }
        }
        if (location != null) OutlinedButton(onClick = { confirm = "site" }) { Text("Tablet → mount location") }
        OutlinedButton(onClick = {
            val lat = values["sitelatitude"]?.toDoubleOrNull(); val lon = values["sitelongitude"]?.toDoubleOrNull(); val utc = values["utcdate"]
            if (lat == null || lon == null || utc.isNullOrBlank() || utc == "unavailable") message = "Mount site or UTC is unavailable."
            else { context.getSharedPreferences("mount_site_snapshot", Context.MODE_PRIVATE).edit().putString("latitude", lat.toString()).putString("longitude", lon.toString()).putString("utc", utc).apply(); message = "Mount values saved in app. Android system location and clock were not changed." }
        }) { Text("Mount → app values") }
        if (message.isNotBlank()) Text(message, style = MaterialTheme.typography.bodySmall)
    }
    if (confirm.isNotEmpty()) AlertDialog(onDismissRequest = { confirm = "" }, title = { Text(if (confirm == "time") "Set mount UTC?" else "Set mount location?") }, text = { Text(if (confirm == "time") "Send the tablet's current UTC to the mount." else "Send ${location?.latitude}, ${location?.longitude} and available altitude to the mount. Confirm the reading and timestamp are correct; coordinate changes may affect pointing.") }, confirmButton = { TextButton(onClick = {
        val action = confirm; confirm = ""
        if (action == "time") vm.command(base, device, "utcdate", mapOf("UTCDate" to Instant.now().toString()))
        else location?.let { vm.syncMountSite(base, device, it.latitude, it.longitude, if (it.hasAltitude()) it.altitude else null) }
    }) { Text("Confirm") } }, dismissButton = { TextButton(onClick = { confirm = "" }) { Text("Cancel") } })
}
