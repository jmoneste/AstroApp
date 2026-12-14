package org.observatory.alpaca

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.net.InetSocketAddress
import java.net.Socket
import java.util.concurrent.atomic.AtomicInteger

/** PHD2 event-server JSON-RPC; intentionally separate from Alpaca. */
class PhdClient {
    private val ids = AtomicInteger()
    suspend fun call(host: String, port: Int, method: String, params: JSONArray = JSONArray()): Any? = withContext(Dispatchers.IO) {
        require(host.isNotBlank() && port in 1..65535)
        val id = ids.incrementAndGet()
        Socket().use { socket ->
            socket.connect(InetSocketAddress(host, port), 5000); socket.soTimeout = 20000
            val request = JSONObject().put("jsonrpc", "2.0").put("id", id).put("method", method).put("params", params)
            val writer = socket.getOutputStream().bufferedWriter(Charsets.UTF_8)
            writer.write(request.toString()); writer.write("\r\n"); writer.flush()
            val reader = socket.getInputStream().bufferedReader(Charsets.UTF_8)
            while (true) {
                val line = reader.readLine() ?: error("PHD2 closed the connection")
                require(line.length <= 1_000_000) { "PHD2 response too large" }
                val msg = JSONObject(line)
                if (msg.optInt("id", -1) != id) continue
                if (msg.has("error")) error("PHD2: ${msg.getJSONObject("error").optString("message", "Request failed")}")
                return@withContext if (msg.isNull("result")) null else msg.get("result")
            }
            @Suppress("UNREACHABLE_CODE") null
        }
    }
}
