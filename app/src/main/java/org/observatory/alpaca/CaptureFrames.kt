package org.observatory.alpaca

/** Once a request fails, never retry automatically. A stop request finishes the current frame. */
suspend fun captureFrames(alreadyStarted: Boolean, loop: Boolean, shouldStop: () -> Boolean, expose: suspend () -> Unit, awaitReady: suspend () -> Unit, download: suspend () -> Unit) {
    var started = alreadyStarted
    do {
        if (!started) { if (shouldStop()) return; expose() }
        started = false
        awaitReady()
        download()
    } while (loop && !shouldStop())
}
