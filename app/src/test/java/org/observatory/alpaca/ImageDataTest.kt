package org.observatory.alpaca

import org.json.JSONArray
import org.junit.Assert.*
import org.junit.Test
import java.nio.ByteBuffer
import java.nio.ByteOrder

class ImageDataTest {
    @Test fun jsonUsesWidthThenHeightOrder() {
        val image = ImageData.json(JSONArray("[[1,2,3],[4,5,6]]"))
        assertEquals(2, image.width); assertEquals(3, image.height)
        assertArrayEquals(intArrayOf(1,2,3,4,5,6), image.samples)
    }
    @Test fun decodesUnsigned16ImageBytes() {
        val b = ByteBuffer.allocate(52).order(ByteOrder.LITTLE_ENDIAN)
        listOf(1,0,1,2,44,2,8,2,2,2,0).forEach { b.putInt(it) }
        listOf(0,32768,65535,1).forEach { b.putShort(it.toShort()) }
        val image = ImageData.binary(b.array())
        assertArrayEquals(intArrayOf(0,32768,65535,1), image.samples)
    }
    @Test fun rejectsTruncatedImage() {
        assertTrue(runCatching { ImageData.binary(ByteArray(20)) }.isFailure)
    }
}
