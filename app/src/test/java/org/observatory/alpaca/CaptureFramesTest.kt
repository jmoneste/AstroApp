package org.observatory.alpaca

import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Test

class CaptureFramesTest {
    @Test fun captureAutomaticallyWaitsAndDownloads() = runBlocking {
        val events = mutableListOf<String>()
        captureFrames(false, false, { false }, { events += "expose" }, { events += "ready" }, { events += "preview" })
        assertEquals(listOf("expose", "ready", "preview"), events)
    }
    @Test fun acceptedSbsExposureIsNotStartedAgain() = runBlocking {
        val events = mutableListOf<String>()
        captureFrames(true, false, { false }, { events += "expose" }, { events += "ready" }, { events += "preview" })
        assertEquals(listOf("ready", "preview"), events)
    }
    @Test fun loopingDownloadsEveryFrameAndStopsAfterCurrentFrame() = runBlocking {
        val events = mutableListOf<String>(); var frames = 0
        captureFrames(false, true, { frames >= 2 }, { events += "expose" }, { events += "ready" }, { events += "preview"; frames++ })
        assertEquals(listOf("expose", "ready", "preview", "expose", "ready", "preview"), events)
    }
    @Test fun failedExposureDoesNotRetryOrDownload() = runBlocking {
        var starts = 0; var downloads = 0
        val error = runCatching { captureFrames(false, true, { false }, { starts++; error("network timeout") }, {}, { downloads++ }) }.exceptionOrNull()
        assertNotNull(error); assertEquals(1, starts); assertEquals(0, downloads)
    }
}
