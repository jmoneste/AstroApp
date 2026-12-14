package org.observatory.alpaca

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.withContext

data class MotionResult(val startError: String? = null, val stopError: String? = null, val started: Boolean = true)

/** Never retry the start. Always attempt stop after a start attempt, including on cancellation or timeout. */
suspend fun runAxisMotion(release: CompletableDeferred<Unit>, move: suspend (Boolean) -> Unit): MotionResult {
    if (release.isCompleted) return MotionResult(started = false)
    var startError: String? = null
    var stopError: String? = null
    try { move(true); release.await() }
    catch (e: Exception) { startError = e.message ?: "operation cancelled or failed" }
    finally {
        try { withContext(NonCancellable) { move(false) } }
        catch (e: Exception) { stopError = e.message ?: "stop failed" }
    }
    return MotionResult(startError, stopError)
}
