package org.observatory.alpaca

import kotlinx.coroutines.runBlocking
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import java.net.ServerSocket
import kotlin.concurrent.thread

class PhdClientTest {
    @Test fun eventsAreSkippedAndMatchingRpcResultReturned() = runBlocking {
        ServerSocket(0).use { server ->
            val worker = thread {
                server.accept().use { peer ->
                    val input = peer.getInputStream().bufferedReader(); val out = peer.getOutputStream().bufferedWriter()
                    val request = JSONObject(input.readLine())
                    out.write("{\"Event\":\"Version\"}\r\n")
                    out.write(JSONObject().put("jsonrpc", "2.0").put("id", request.getInt("id")).put("result", "Stopped").toString() + "\r\n"); out.flush()
                }
            }
            assertEquals("Stopped", PhdClient().call("127.0.0.1", server.localPort, "get_app_state"))
            worker.join()
        }
    }
    @Test fun rpcErrorsAreNotReportedAsSuccess() = runBlocking {
        ServerSocket(0).use { server ->
            val worker = thread {
                server.accept().use { peer ->
                    val request = JSONObject(peer.getInputStream().bufferedReader().readLine())
                    val response = JSONObject().put("id", request.getInt("id")).put("error", JSONObject().put("code", 1).put("message", "No camera"))
                    peer.getOutputStream().bufferedWriter().apply { write(response.toString() + "\r\n"); flush() }
                }
            }
            assertTrue(runCatching { PhdClient().call("127.0.0.1", server.localPort, "loop", JSONArray()) }.exceptionOrNull()?.message?.contains("No camera") == true)
            worker.join()
        }
    }
}
