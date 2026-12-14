package org.observatory.alpaca

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.async
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.yield
import org.junit.Assert.*
import org.junit.Test

class AxisMotionTest {
    @Test fun movementContinuesUntilReleaseAndThenStops() = runBlocking {
        val release = CompletableDeferred<Unit>(); val calls = mutableListOf<Boolean>()
        val result = async { runAxisMotion(release) { calls.add(it) } }
        yield(); assertEquals(listOf(true), calls)
        release.complete(Unit); assertNull(result.await().stopError)
        assertEquals(listOf(true, false), calls)
    }
    @Test fun failedStartStillAttemptsStop() = runBlocking {
        val calls = mutableListOf<Boolean>()
        val result = runAxisMotion(CompletableDeferred()) { start -> calls.add(start); if (start) error("timeout") }
        assertEquals(listOf(true, false), calls); assertEquals("timeout", result.startError)
    }
    @Test fun stopFailureIsReported() = runBlocking {
        val release = CompletableDeferred<Unit>()
        val result = async { runAxisMotion(release) { start -> if (!start) error("offline") } }
        yield(); release.complete(Unit); assertEquals("offline", result.await().stopError)
    }
}
