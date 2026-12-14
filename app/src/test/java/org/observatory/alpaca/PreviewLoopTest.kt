package org.observatory.alpaca

import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Test

class PreviewLoopTest {
    @Test fun finishesFrameBeforeCheckingStop() = runBlocking {
        val calls = mutableListOf<String>(); var stop = false
        previewLoop({ stop }, { calls += "expose"; stop = true }, { calls += "ready" }, { calls += "download" })
        assertEquals(listOf("expose", "ready", "download"), calls)
    }
    @Test fun exposureFailureDoesNotRetry() = runBlocking {
        var starts = 0
        assertNotNull(runCatching { previewLoop({ false }, { starts++; error("timeout") }, {}, {}) }.exceptionOrNull())
        assertEquals(1, starts)
    }
}
