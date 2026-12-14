package org.observatory.alpaca

/** Each iteration must finish before another starts; errors end the loop without retrying the exposure. */
suspend fun previewLoop(shouldStop: () -> Boolean, expose: suspend () -> Unit, awaitReady: suspend () -> Unit, download: suspend () -> Unit) {
    while (!shouldStop()) { expose(); awaitReady(); download() }
}
