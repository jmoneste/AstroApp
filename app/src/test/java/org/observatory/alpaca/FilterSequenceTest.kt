package org.observatory.alpaca

import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.Assert.*
import org.junit.Test

class FilterSequenceTest {
    @Test fun changesWheelBeforeMovingFocusByOffsetDifference() = runBlocking {
        MockWebServer().use { server ->
            listOf("true", "true", "true", "false", "0", "20000", "60000", "1000", null, "1", "20000", "false", null).forEach { value ->
                server.enqueue(MockResponse().setBody(if (value == null) """{"ErrorNumber":0}""" else """{"ErrorNumber":0,"Value":$value}"""))
            }
            val wheel = AlpacaDevice("Wheel", "FilterWheel", 0, "w")
            val focus = AlpacaDevice("Focuser", "Focuser", 0, "f")
            assertEquals(20035, FilterSequence(AlpacaClient()).move(server.url("/").toString(), wheel, focus, 1, listOf(5, 40)))
            val requests = (1..13).map { server.takeRequest() }
            assertEquals("/api/v1/filterwheel/0/position", requests[8].path)
            assertTrue(requests[8].body.readUtf8().contains("Position=1"))
            assertEquals("/api/v1/focuser/0/move", requests[12].path)
            assertTrue(requests[12].body.readUtf8().contains("Position=20035"))
        }
    }
    @Test fun cameraNameNormalizationStripsDriverSuffix() {
        assertEquals(normalizedCameraName("ZWO ASI120MM Mini"), normalizedCameraName("ZWO ASI120MM Mini (ASCOM)"))
    }
}
