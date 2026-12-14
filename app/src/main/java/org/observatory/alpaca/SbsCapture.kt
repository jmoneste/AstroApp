package org.observatory.alpaca

import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.supervisorScope

/** Multiple independent requests; no claim of atomic or exact simultaneous shutter timing. */
class SbsCapture(private val client: AlpacaClient) {
    suspend fun start(base: String, cameras: List<AlpacaDevice>, seconds: Double): Map<String, String> {
        require(cameras.size in 1..3 && cameras.map { it.uniqueId }.distinct().size == cameras.size && seconds.isFinite() && seconds > 0)
        for (camera in cameras) {
            suspend fun read(name: String) = client.read(base, client.path(camera, name))
            check(read("connected") == true) { "${camera.name} is disconnected" }
            check((read("camerastate") as? Number)?.toInt() == 0) { "${camera.name} is not idle" }
            val min = (read("exposuremin") as Number).toDouble(); val max = (read("exposuremax") as Number).toDouble()
            require(seconds in min..max) { "Exposure outside ${camera.name}'s supported range" }
        }
        return supervisorScope { cameras.map { camera -> async {
            val outcome = try { client.put(base, client.path(camera, "startexposure"), mapOf("Duration" to seconds.toString(), "Light" to "true")); "Accepted" }
                catch (e: Exception) { "Failed or uncertain: ${e.message}" }
            camera.uniqueId to outcome
        } }.awaitAll().toMap() }
    }
}
