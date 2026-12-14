package org.observatory.alpaca

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.FormBody
import org.json.JSONObject
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.net.SocketTimeoutException
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicLong

/** Direct Alpaca transport; automatic connection retries are disabled. */
class AlpacaClient(private val http: OkHttpClient = OkHttpClient.Builder().followRedirects(false).followSslRedirects(false).retryOnConnectionFailure(false).callTimeout(10, TimeUnit.SECONDS).build()) {
    private val transaction = AtomicLong(0)
    private val clientId = java.util.concurrent.ThreadLocalRandom.current().nextLong(1, 4294967296L)

    suspend fun read(base: String, path: String, params: Map<String, String> = emptyMap()): Any? = withContext(Dispatchers.IO) {
        val url = (base.trimEnd('/') + path).toHttpUrl().newBuilder()
            .addQueryParameter("ClientID", clientId.toString())
            .addQueryParameter("ClientTransactionID", transaction.incrementAndGet().toString()).apply { params.forEach { (key, value) -> addQueryParameter(key, value) } }.build()
        http.newCall(Request.Builder().url(url).header("Accept", "application/json").build()).execute().use { response ->
            if (!response.isSuccessful) error("HTTP ${response.code}: ${response.message}")
            val json = JSONObject(response.body?.string() ?: error("Empty response"))
            if (!json.has("ErrorNumber")) error("Invalid Alpaca response: missing ErrorNumber")
            val errorNumber = json.getInt("ErrorNumber")
            if (errorNumber != 0) error("Alpaca error $errorNumber: ${json.optString("ErrorMessage")}")
            if (!json.has("Value")) error("Invalid Alpaca response: missing Value")
            json.get("Value")
        }
    }

    /** Sends exactly one command; never retry a potentially state-changing operation. */
    suspend fun put(base: String, path: String, params: Map<String, String> = emptyMap()) = withContext(Dispatchers.IO) {
        val form = FormBody.Builder().add("ClientID", clientId.toString())
            .add("ClientTransactionID", transaction.incrementAndGet().toString())
        params.forEach { (key, value) -> form.add(key, value) }
        val url = (base.trimEnd('/') + path).toHttpUrl()
        http.newCall(Request.Builder().url(url).put(form.build()).build()).execute().use { response ->
            if (!response.isSuccessful) error("HTTP ${response.code}: ${response.message}")
            val json = JSONObject(response.body?.string() ?: error("Empty response"))
            if (!json.has("ErrorNumber")) error("Invalid Alpaca response: missing ErrorNumber")
            val number = json.getInt("ErrorNumber")
            if (number != 0) error("Alpaca error $number: ${json.optString("ErrorMessage")}")
        }
    }

    fun path(device: AlpacaDevice, member: String): String {
        val types = setOf("camera", "telescope", "focuser", "filterwheel", "rotator", "dome", "switch", "covercalibrator", "observingconditions", "safetymonitor")
        val type = device.type.lowercase(java.util.Locale.ROOT)
        require(type in types && device.number >= 0 && member.matches(Regex("[a-z]+")))
        return "/api/v1/$type/${device.number}/$member"
    }

    suspend fun image(base: String, device: AlpacaDevice): ImageData = withContext(Dispatchers.IO) {
        val url = (base.trimEnd('/') + path(device, "imagearray")).toHttpUrl().newBuilder()
            .addQueryParameter("ClientID", clientId.toString()).addQueryParameter("ClientTransactionID", transaction.incrementAndGet().toString()).build()
        val imageClient = http.newBuilder().callTimeout(120, TimeUnit.SECONDS).build()
        imageClient.newCall(Request.Builder().url(url).header("Accept", "application/imagebytes, application/json").build()).execute().use { response ->
            if (!response.isSuccessful) error("HTTP ${response.code}: ${response.message}")
            val body = response.body ?: error("Empty image response")
            if ((response.header("Content-Type") ?: "").startsWith("application/imagebytes", ignoreCase = true)) {
                val previewEdge = if (Runtime.getRuntime().maxMemory() < 192L * 1024 * 1024) 1024 else 1600
                ImageData.binaryStream(body.byteStream(), previewEdge)
            } else {
                // JSON fallback is bounded separately because building a JSON object requires much more memory.
                val max = 60L * 1024 * 1024
                require(body.contentLength() <= max) { "JSON image is too large for this device; enable ImageBytes on the server" }
                val source = body.source(); val buffer = okio.Buffer(); var total = 0L
                while (true) { val n = source.read(buffer, 8192); if (n == -1L) break; total += n; require(total <= max) { "JSON image is too large for this device; enable ImageBytes on the server" } }
                val json = JSONObject(buffer.readUtf8()); val err = json.getInt("ErrorNumber"); if (err != 0) error("Alpaca error $err: ${json.optString("ErrorMessage")}"); ImageData.json(json.getJSONArray("Value"))
            }
        }
    }

    suspend fun devices(base: String): List<AlpacaDevice> {
        val array = read(base, "/management/v1/configureddevices") as? org.json.JSONArray
            ?: error("Invalid configured devices response")
        return (0 until array.length()).map { i ->
            val item = array.getJSONObject(i)
            AlpacaDevice(item.getString("DeviceName"), item.getString("DeviceType"), item.getInt("DeviceNumber"), item.getString("UniqueID"))
        }
    }

    suspend fun discover(port: Int = 32227): List<String> = withContext(Dispatchers.IO) {
        require(port in 1..65535)
        val found = linkedSetOf<String>()
        DatagramSocket().use { socket ->
            socket.broadcast = true
            socket.soTimeout = 500
            val query = "alpacadiscovery1".toByteArray(Charsets.US_ASCII)
            socket.send(DatagramPacket(query, query.size, InetAddress.getByName("255.255.255.255"), port))
            val deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(3)
            while (System.nanoTime() < deadline) {
                val packet = DatagramPacket(ByteArray(2048), 2048)
                try {
                    socket.receive(packet)
                    val obj = JSONObject(String(packet.data, packet.offset, packet.length, Charsets.UTF_8))
                    val serverPort = obj.getInt("AlpacaPort")
                    if (serverPort in 1..65535) found.add("http://${packet.address.hostAddress}:$serverPort")
                } catch (_: SocketTimeoutException) { } catch (_: org.json.JSONException) { }
            }
        }
        found.toList()
    }
}

data class AlpacaDevice(val name: String, val type: String, val number: Int, val uniqueId: String)
