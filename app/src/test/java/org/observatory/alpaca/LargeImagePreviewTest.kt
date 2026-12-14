package org.observatory.alpaca

import org.junit.Assert.*
import org.junit.Test
import java.io.ByteArrayInputStream
import java.io.InputStream
import java.io.SequenceInputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder

class LargeImagePreviewTest {
    private fun frame(width: Int, height: Int, element: Int, planes: Int, data: ByteArray): ByteArray {
        val header = ByteBuffer.allocate(44).order(ByteOrder.LITTLE_ENDIAN)
        listOf(1, 0, 1, 2, 44, 2, element, if (planes == 1) 2 else 3, width, height, if (planes == 1) 0 else planes).forEach(header::putInt)
        return header.array() + data
    }
    @Test fun streamDownsamplesColumnMajorWithoutChangingPixelOrder() {
        val input = frame(4, 4, 6, 1, ByteArray(16) { it.toByte() })
        val image = ImageData.binaryStream(ByteArrayInputStream(input), 2)
        assertEquals(2, image.width); assertEquals(2, image.height)
        assertArrayEquals(intArrayOf(5, 7, 13, 15), image.samples)
    }
    @Test fun streamPreservesRgbPlaneOrder() {
        val input = frame(2, 2, 6, 3, ByteArray(12) { it.toByte() })
        val image = ImageData.binaryStream(ByteArrayInputStream(input), 1)
        assertEquals(1, image.width); assertEquals(1, image.height); assertEquals(3, image.planes)
        assertArrayEquals(intArrayOf(9, 10, 11), image.samples)
    }
    @Test fun poseidonSizedFrameKeepsPreviewBounded() {
        val width = 6252; val height = 4176; val bytes = width.toLong() * height * 2
        val header = ByteBuffer.allocate(44).order(ByteOrder.LITTLE_ENDIAN)
        listOf(1, 0, 1, 2, 44, 2, 8, 2, width, height, 0).forEach(header::putInt)
        val zeros = object : InputStream() {
            var remaining = bytes
            override fun read(): Int { if (remaining <= 0) return -1; remaining--; return 0 }
            override fun read(buffer: ByteArray, off: Int, len: Int): Int { if (remaining <= 0) return -1; val n = minOf(remaining, len.toLong()).toInt(); java.util.Arrays.fill(buffer, off, off+n, 0.toByte()); remaining -= n; return n }
            override fun skip(n: Long): Long { val skipped = minOf(n, remaining); remaining -= skipped; return skipped }
        }
        val image = ImageData.binaryStream(SequenceInputStream(ByteArrayInputStream(header.array()), zeros))
        assertEquals(1563, image.width); assertEquals(1044, image.height)
        assertEquals(1563 * 1044, image.samples.size); assertEquals(0, image.samples.last())
    }
    @Test fun truncatedDataFails() {
        val data = frame(2, 2, 8, 1, byteArrayOf(0, 1))
        assertTrue(runCatching { ImageData.binaryStream(ByteArrayInputStream(data)) }.isFailure)
    }
}
