package org.observatory.alpaca

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch

/** Only exposes a deliberately small, verified subset of the device API. */
data class DeviceState(val values: Map<String, String> = emptyMap(), val status: String = "", val refreshed: Long = 0L, val busy: Boolean = false, val preview: android.graphics.Bitmap? = null, val looping: Boolean = false)
class DeviceViewModel : ViewModel() {
    private val client = AlpacaClient()
    private val mutable = MutableStateFlow(DeviceState())
    val state = mutable.asStateFlow()
    private var selection = 0L
    private var stopLoop = false
    private var motionRelease: kotlinx.coroutines.CompletableDeferred<Unit>? = null
    fun select(base: String, device: AlpacaDevice) {
        val token = ++selection
        mutable.value = DeviceState(status = "Loading device state…")
        viewModelScope.launch {
            while (token == selection) {
                val values = linkedMapOf<String, String>()
                val members = listOf("connected", "name", "interfaceversion", "description", "driverinfo", "supportedactions") + when (device.type.lowercase()) {
                    "camera" -> listOf("camerastate", "imageready", "ccdtemperature", "cooleron", "setccdtemperature", "cangetcoolerpower", "coolerpower", "canabortexposure", "canstopexposure", "cansetccdtemperature", "exposuremin", "exposuremax", "cameraxsize", "cameraysize", "binx", "biny", "maxbinx", "maxbiny", "gain", "offset", "offsetmin", "offsetmax", "offsets", "percentcompleted", "sensorname", "sensortype", "pixelsizex", "pixelsizey")
                    "telescope" -> listOf("rightascension", "declination", "altitude", "azimuth", "slewing", "tracking", "atpark", "canpark", "canunpark", "canfindhome", "cansettracking", "canslewasync", "cansync", "equatorialsystem", "siderealtime", "sideofpier", "siteelevation", "sitelatitude", "sitelongitude", "utcdate", "guideraterightascension", "guideratedeclination")
                    "focuser" -> listOf("absolute", "position", "ismoving", "maxstep", "maxincrement", "temperature")
                    "filterwheel" -> listOf("position", "names", "focusoffsets")
                    "rotator" -> listOf("position", "mechanicalposition", "targetposition", "ismoving", "canreverse")
                    "dome" -> listOf("azimuth", "altitude", "shutterstatus", "slewing", "canpark", "canfindhome", "cansetshutter")
                    "switch" -> listOf("maxswitch")
                    "covercalibrator" -> listOf("coverstate", "calibratorstate", "brightness", "maxbrightness")
                    "observingconditions" -> listOf("temperature", "humidity", "dewpoint", "pressure", "cloudcover", "rainrate", "windspeed", "windgust", "winddirection", "skytemperature", "skybrightness", "skyquality", "starfwhm")
                    "safetymonitor" -> listOf("issafe")
                    else -> emptyList()
                }
                for (member in members) {
                    if (token != selection) return@launch
                    try { values[member] = client.read(base, client.path(device, member)).toString() }
                    catch (e: CancellationException) { throw e }
                    catch (_: Exception) { values[member] = "unavailable" }
                }
                if (device.type.equals("telescope", ignoreCase = true)) {
                    for (axis in 0..1) {
                        try {
                            val params = mapOf("Axis" to axis.toString())
                            val can = client.read(base, client.path(device, "canmoveaxis"), params).toString()
                            values["canmoveaxis$axis"] = can
                            if (can == "true") values["axisrates$axis"] = client.read(base, client.path(device, "axisrates"), params).toString()
                        } catch (e: CancellationException) { throw e } catch (_: Exception) { values["canmoveaxis$axis"] = "unavailable" }
                    }
                }
                if (token == selection) mutable.value = mutable.value.copy(values = values, refreshed = System.currentTimeMillis(), status = if (mutable.value.status == "Loading device state…") "" else mutable.value.status)
                delay(5000)
            }
        }
    }
    fun startMotion(base: String, device: AlpacaDevice, axis: Int, rate: Double) {
        if (motionRelease != null || mutable.value.busy || axis !in 0..1 || !rate.isFinite() || rate == 0.0) return
        val release = kotlinx.coroutines.CompletableDeferred<Unit>()
        motionRelease = release
        mutable.value = mutable.value.copy(busy = true, status = "Starting axis movement; release to stop…")
        viewModelScope.launch {
            try {
                val result = runAxisMotion(release) { start ->
                    client.put(base, client.path(device, "moveaxis"), mapOf("Axis" to axis.toString(), "Rate" to if (start) rate.toString() else "0"))
                }
                val message = when {
                    result.stopError != null -> "STOP FAILED: ${result.stopError}. Use the mount's independent stop immediately."
                    !result.started -> "Movement cancelled before sending."
                    result.startError != null -> "Movement failed or timed out: ${result.startError}. Stop sent; verify actual motion."
                    else -> "Axis stop accepted; verify actual motion."
                }
                mutable.value = mutable.value.copy(busy = false, status = message)
            } finally { motionRelease = null }
        }
    }
    fun releaseMotion() { motionRelease?.complete(Unit) }
    fun changeFilter(base: String, wheel: AlpacaDevice, focus: AlpacaDevice, target: Int, offsets: List<Int>) {
        if (mutable.value.busy) return
        mutable.value = mutable.value.copy(busy = true, status = "Changing filter…")
        viewModelScope.launch {
            try { val position = FilterSequence(client).move(base, wheel, focus, target, offsets); mutable.value = mutable.value.copy(status = "Filter selected. Focuser target: $position; check movement status.") }
            catch (e: CancellationException) { throw e }
            catch (e: Exception) { mutable.value = mutable.value.copy(status = "Filter/offset operation stopped: ${e.message}. Check wheel and focuser positions before retrying.") }
            finally { mutable.value = mutable.value.copy(busy = false) }
        }
    }
    fun syncMountSite(base: String, device: AlpacaDevice, lat: Double, lon: Double, elevation: Double?) {
        if (mutable.value.busy) return
        mutable.value = mutable.value.copy(busy = true, status = "Updating mount site…")
        viewModelScope.launch {
            var completed = 0
            try {
                val entries = listOf(Triple("sitelatitude", "SiteLatitude", lat), Triple("sitelongitude", "SiteLongitude", lon)) + if (elevation != null) listOf(Triple("siteelevation", "SiteElevation", elevation)) else emptyList()
                for ((member, parameter, value) in entries) { client.put(base, client.path(device, member), mapOf(parameter to value.toString())); completed++ }
                mutable.value = mutable.value.copy(status = "Mount site update accepted. Verify reported coordinates.")
            } catch (e: Exception) { mutable.value = mutable.value.copy(status = "Site update stopped after $completed fields: ${e.message}. Read back mount site before retrying.") }
            finally { mutable.value = mutable.value.copy(busy = false) }
        }
    }
    private fun renderPreview(image: ImageData): android.graphics.Bitmap {
        val low = image.samples.minOrNull() ?: 0; val high = image.samples.maxOrNull() ?: 0
        val range = (high.toDouble() - low).coerceAtLeast(1.0)
        val pixels = IntArray(image.width * image.height)
        for (x in 0 until image.width) for (y in 0 until image.height) {
            val i = (x * image.height + y) * image.planes
            fun channel(c: Int) = (((image.samples[i + c].toDouble() - low) / range) * 255).toInt().coerceIn(0, 255)
            val r = channel(0); val g = channel(if (image.planes == 1) 0 else 1); val b = channel(if (image.planes == 1) 0 else 2)
            pixels[y * image.width + x] = android.graphics.Color.rgb(r, g, b)
        }
        return android.graphics.Bitmap.createBitmap(pixels, image.width, image.height, android.graphics.Bitmap.Config.ARGB_8888)
    }
    fun capturePreview(base: String, device: AlpacaDevice, seconds: Double, loop: Boolean, alreadyStarted: Boolean = false) {
        if (mutable.value.busy || !seconds.isFinite() || seconds <= 0) return
        val token = selection
        stopLoop = false; mutable.value = mutable.value.copy(looping = loop, busy = true, status = if (alreadyStarted) "Exposure started" else "Starting capture…")
        viewModelScope.launch {
            try {
                captureFrames(
                    alreadyStarted = alreadyStarted, loop = loop,
                    shouldStop = { stopLoop || token != selection },
                    expose = { client.put(base, client.path(device, "startexposure"), mapOf("Duration" to seconds.toString(), "Light" to "true")) },
                    awaitReady = {
                        delay((seconds * 1000).toLong().coerceAtLeast(1))
                        val deadline = android.os.SystemClock.elapsedRealtime() + 60000
                        while (client.read(base, client.path(device, "imageready")) != true) {
                            check(android.os.SystemClock.elapsedRealtime() < deadline) { "Exposure completion timed out" }; delay(500)
                        }
                    },
                    download = {
                        val bitmap = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.Default) { renderPreview(client.image(base, device)) }
                        if (token == selection) mutable.value = mutable.value.copy(preview = bitmap, status = if (stopLoop) "Loop stopped after current frame" else "Preview updated")
                    }
                )
            } catch (e: CancellationException) { throw e }
            catch (e: Exception) { if (token == selection) mutable.value = mutable.value.copy(status = "Capture stopped: ${e.message}. Check camera state before retrying.") }
            finally { if (token == selection) mutable.value = mutable.value.copy(looping = false, busy = false) }
        }
    }
    fun startPreviewLoop(base: String, device: AlpacaDevice, seconds: Double) = capturePreview(base, device, seconds, true)
    fun stopPreviewLoop() { stopLoop = true }
    fun loadImage(base: String, device: AlpacaDevice) {
        if (mutable.value.busy) return
        val token = selection
        viewModelScope.launch {
            mutable.value = mutable.value.copy(busy = true, status = "Downloading image…")
            try {
                val bitmap = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.Default) {
                    val image = client.image(base, device)
                    renderPreview(image)
                }
                if (token == selection) mutable.value = mutable.value.copy(preview = bitmap, status = "Image loaded; linear stretch is for display only.")
            } catch (e: CancellationException) { throw e }
            catch (e: Exception) { if (token == selection) mutable.value = mutable.value.copy(status = "Image download failed: ${e.message}") }
            finally { if (token == selection) mutable.value = mutable.value.copy(busy = false) }
        }
    }
    fun leave() { stopLoop = true; releaseMotion(); selection++; mutable.value = DeviceState() }
    fun command(base: String, device: AlpacaDevice, member: String, params: Map<String, String> = emptyMap()) {
        if (mutable.value.busy) return
        viewModelScope.launch {
            mutable.value = mutable.value.copy(busy = true, status = "Sending $member…")
            try {
                client.put(base, client.path(device, member), params)
                mutable.value = mutable.value.copy(status = "$member accepted.")
            } catch (e: CancellationException) { throw e }
            catch (e: Exception) { mutable.value = mutable.value.copy(status = "$member failed or timed out: ${e.message}. Check actual device state before retrying.") }
            finally { mutable.value = mutable.value.copy(busy = false) }
        }
    }
}
