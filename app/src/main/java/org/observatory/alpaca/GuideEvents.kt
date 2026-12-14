package org.observatory.alpaca

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.isActive
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.net.InetSocketAddress
import java.net.Socket
import java.net.SocketTimeoutException

suspend fun readGuideEvents(host: String, port: Int, emit: suspend (GuidePoint) -> Unit) = withContext(Dispatchers.IO) {
    Socket().use { socket ->
        socket.connect(InetSocketAddress(host, port), 5000); socket.soTimeout = 2000
        val reader = socket.getInputStream().bufferedReader(Charsets.UTF_8)
        while (currentCoroutineContext().isActive) {
            val line = try { reader.readLine() } catch (_: SocketTimeoutException) { continue } ?: break
            if (line.length > 1_000_000) break
            val json = JSONObject(line)
            if (json.optString("Event") == "GuideStep" && json.has("RADistanceRaw") && json.has("DECDistanceRaw")) {
                val ra = json.getDouble("RADistanceRaw"); val dec = json.getDouble("DECDistanceRaw")
                if (ra.isFinite() && dec.isFinite()) emit(GuidePoint(ra.toFloat(), dec.toFloat()))
            }
        }
    }
}
