package org.observatory.alpaca

import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Test
import java.net.ServerSocket
import kotlin.concurrent.thread

class GuideEventsTest {
    @Test fun graphUsesRawGuideOffsetsAndIgnoresOtherEvents() = runBlocking {
        ServerSocket(0).use { server ->
            val worker = thread { server.accept().use { socket -> socket.getOutputStream().bufferedWriter().use { out ->
                out.write("{\"Event\":\"LoopingExposures\"}\r\n")
                out.write("{\"Event\":\"GuideStep\",\"RADistanceRaw\":1.25,\"DECDistanceRaw\":-0.5}\r\n")
            } } }
            val points = mutableListOf<GuidePoint>()
            readGuideEvents("127.0.0.1", server.localPort) { points.add(it) }
            worker.join(); assertEquals(listOf(GuidePoint(1.25f, -.5f)), points)
        }
    }
}
