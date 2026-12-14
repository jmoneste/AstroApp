package org.observatory.alpaca

import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.Assert.*
import org.junit.Test

class SbsCaptureTest {
    @Test fun failedPreflightSendsNoStartCommands() = runBlocking {
        MockWebServer().use { server ->
            server.enqueue(MockResponse().setBody("""{"ErrorNumber":0,"Value":false}"""))
            val cam = AlpacaDevice("Camera", "Camera", 0, "one")
            assertNotNull(runCatching { SbsCapture(AlpacaClient()).start(server.url("/").toString(), listOf(cam), 1.0) }.exceptionOrNull())
            assertEquals(1, server.requestCount)
            assertEquals("GET", server.takeRequest().method)
        }
    }
    @Test fun acceptedRequestIsReportedPerCamera() = runBlocking {
        MockWebServer().use { server ->
            listOf("true", "0", "0.01", "100", null).forEach { v -> server.enqueue(MockResponse().setBody(if (v == null) """{"ErrorNumber":0}""" else """{"ErrorNumber":0,"Value":$v}""")) }
            val cam = AlpacaDevice("Camera", "Camera", 0, "one")
            assertEquals("Accepted", SbsCapture(AlpacaClient()).start(server.url("/").toString(), listOf(cam), 1.0)["one"])
            repeat(4) { server.takeRequest() }; val start = server.takeRequest()
            assertEquals("PUT", start.method); assertTrue(start.body.readUtf8().contains("Duration=1.0"))
        }
    }
    @Test fun partialSbsFailureReportsEachCameraWithoutRetry() = runBlocking {
        MockWebServer().use { server ->
            repeat(2) { listOf("true", "0", "0.01", "100").forEach { value -> server.enqueue(MockResponse().setBody("""{"ErrorNumber":0,"Value":$value}""")) } }
            server.enqueue(MockResponse().setBody("""{"ErrorNumber":0}"""))
            server.enqueue(MockResponse().setResponseCode(500).setBody("error"))
            val cameras = listOf(AlpacaDevice("A", "Camera", 0, "a"), AlpacaDevice("B", "Camera", 1, "b"))
            val results = SbsCapture(AlpacaClient()).start(server.url("/").toString(), cameras, 1.0)
            assertEquals(setOf("a", "b"), results.keys)
            assertEquals(1, results.values.count { it == "Accepted" })
            assertEquals(1, results.values.count { it.startsWith("Failed or uncertain") })
            assertEquals(10, server.requestCount)
        }
    }
}
