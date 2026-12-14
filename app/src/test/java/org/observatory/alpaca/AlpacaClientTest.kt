package org.observatory.alpaca

import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.Assert.*
import org.junit.Test

class AlpacaClientTest {
    @Test fun managementEnumerationAndTransactions() = runBlocking {
        MockWebServer().use { server ->
            server.enqueue(MockResponse().setBody("""{"Value":[{"DeviceName":"Test camera","DeviceType":"Camera","DeviceNumber":2,"UniqueID":"camera-1"}],"ErrorNumber":0,"ErrorMessage":""}"""))
            server.enqueue(MockResponse().setBody("""{"Value":[1],"ErrorNumber":0,"ErrorMessage":""}"""))
            val client = AlpacaClient()
            assertEquals("camera-1", client.devices(server.url("/").toString()).single().uniqueId)
            client.read(server.url("/").toString(), "/management/apiversions")
            val first = server.takeRequest().requestUrl!!
            val second = server.takeRequest().requestUrl!!
            assertEquals("/management/v1/configureddevices", first.encodedPath)
            assertEquals("1", first.queryParameter("ClientTransactionID"))
            assertEquals("2", second.queryParameter("ClientTransactionID"))
        }
    }
    @Test fun deviceErrorInSuccessfulHttpResponseIsNotSuccess() = runBlocking {
        MockWebServer().use { server ->
            server.enqueue(MockResponse().setBody("""{"ErrorNumber":1024,"ErrorMessage":"Not implemented"}"""))
            val error = runCatching { AlpacaClient().read(server.url("/").toString(), "/management/apiversions") }.exceptionOrNull()
            assertNotNull(error)
            assertTrue(error!!.message!!.contains("1024"))
        }
    }
    @Test fun commandUsesFormAndChecksDeviceError() = runBlocking {
        MockWebServer().use { server ->
            server.enqueue(MockResponse().setBody("""{"ErrorNumber":0,"ErrorMessage":""}"""))
            server.enqueue(MockResponse().setBody("""{"ErrorNumber":1024,"ErrorMessage":"Unsupported"}"""))
            val client = AlpacaClient()
            val base = server.url("/").toString()
            val path = client.path(AlpacaDevice("Focus", "Focuser", 3, "id"), "move")
            client.put(base, path, mapOf("Position" to "123"))
            val request = server.takeRequest()
            assertEquals("PUT", request.method)
            assertEquals("/api/v1/focuser/3/move", request.path)
            assertTrue(request.body.readUtf8().contains("Position=123"))
            assertNotNull(runCatching { client.put(base, path, mapOf("Position" to "124")) }.exceptionOrNull())
            assertEquals(2, server.requestCount)
        }
    }
    @Test fun imageFetchRequestsImageBytesAndDecodesJsonFallback() = runBlocking {
        MockWebServer().use { server ->
            server.enqueue(MockResponse().setHeader("Content-Type", "application/json").setBody("""{"Value":[[1,2],[3,4]],"ErrorNumber":0,"ErrorMessage":""}"""))
            val image = AlpacaClient().image(server.url("/").toString(), AlpacaDevice("Camera", "Camera", 1, "id"))
            assertArrayEquals(intArrayOf(1,2,3,4), image.samples)
            val request = server.takeRequest()
            assertEquals("/api/v1/camera/1/imagearray", request.requestUrl!!.encodedPath)
            assertTrue(request.getHeader("Accept")!!.contains("application/imagebytes"))
        }
    }
    @Test fun axisCapabilityQueryAndMovementUseAlpacaParameters() = runBlocking {
        MockWebServer().use { server ->
            server.enqueue(MockResponse().setBody("""{"Value":true,"ErrorNumber":0}"""))
            server.enqueue(MockResponse().setBody("""{"ErrorNumber":0}"""))
            server.enqueue(MockResponse().setBody("""{"ErrorNumber":0}"""))
            val client = AlpacaClient(); val base = server.url("/").toString()
            val mount = AlpacaDevice("Mount", "Telescope", 0, "mount")
            assertEquals(true, client.read(base, client.path(mount, "canmoveaxis"), mapOf("Axis" to "1")))
            client.put(base, client.path(mount, "moveaxis"), mapOf("Axis" to "1", "Rate" to "-0.1"))
            client.put(base, client.path(mount, "moveaxis"), mapOf("Axis" to "1", "Rate" to "0"))
            assertEquals("1", server.takeRequest().requestUrl!!.queryParameter("Axis"))
            assertTrue(server.takeRequest().body.readUtf8().contains("Rate=-0.1"))
            assertTrue(server.takeRequest().body.readUtf8().contains("Rate=0"))
        }
    }
}
