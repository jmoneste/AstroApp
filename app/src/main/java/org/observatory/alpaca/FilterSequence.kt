package org.observatory.alpaca

import kotlinx.coroutines.delay

/** Coordinates a wheel and an explicitly selected absolute focuser. Never retries state-changing requests. */
class FilterSequence(private val client: AlpacaClient) {
    suspend fun move(base: String, wheel: AlpacaDevice, focuser: AlpacaDevice, targetSlot: Int, offsets: List<Int>): Int {
        suspend fun read(d: AlpacaDevice, member: String) = client.read(base, client.path(d, member))
        require(read(wheel, "connected") == true && read(focuser, "connected") == true) { "Wheel and focuser must be connected" }
        require(read(focuser, "absolute") == true) { "An absolute focuser is required" }
        require(read(focuser, "ismoving") == false) { "Focuser is moving or unavailable" }
        val oldSlot = (read(wheel, "position") as Number).toInt()
        require(oldSlot in offsets.indices && targetSlot in offsets.indices) { "Wheel is moving or filter position is invalid" }
        val oldPosition = (read(focuser, "position") as Number).toInt()
        val maxStep = (read(focuser, "maxstep") as Number).toInt()
        val maxIncrement = (read(focuser, "maxincrement") as Number).toInt()
        val target = oldPosition.toLong() + offsets[targetSlot].toLong() - offsets[oldSlot].toLong()
        require(target in 0L..maxStep.toLong() && kotlin.math.abs(target - oldPosition.toLong()) <= maxIncrement.toLong()) { "Offset exceeds focuser limits" }
        if (oldSlot == targetSlot) return oldPosition
        client.put(base, client.path(wheel, "position"), mapOf("Position" to targetSlot.toString()))
        val deadline = System.nanoTime() + 60_000_000_000L
        while (true) {
            val position = (read(wheel, "position") as Number).toInt()
            if (position == targetSlot) break
            check(position == -1) { "Wheel stopped at unexpected position $position" }
            check(System.nanoTime() < deadline) { "Wheel movement timed out" }
            delay(500)
        }
        if (target != oldPosition.toLong()) {
            require((read(focuser, "position") as Number).toInt() == oldPosition && read(focuser, "ismoving") == false) { "Focuser changed during filter movement; no offset applied" }
            client.put(base, client.path(focuser, "move"), mapOf("Position" to target.toString()))
        }
        return target.toInt()
    }
}
