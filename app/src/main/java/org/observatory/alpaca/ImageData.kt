package org.observatory.alpaca

import org.json.JSONArray
import java.nio.ByteBuffer
import java.nio.ByteOrder

/** Raw samples in ASCOM [x,y,plane] order. Stretch is applied only to the displayed bitmap. */
data class ImageData(val width: Int, val height: Int, val planes: Int, val samples: IntArray) {
    companion object {
        private const val MAX_SAMPLES = 12_000_000
        private const val MAX_BINARY_BYTES = 1_073_741_824L

        /** Streams [x,y,plane] ImageBytes into a bounded preview without materializing the raw frame. */
        fun binaryStream(input: java.io.InputStream, maxDimension: Int = 1600): ImageData {
            require(maxDimension in 1..4096)
            val stream = java.io.DataInputStream(input.buffered(64 * 1024))
            val header = ByteArray(44); stream.readFully(header)
            val b = ByteBuffer.wrap(header).order(ByteOrder.LITTLE_ENDIAN)
            require(b.int == 1) { "Unsupported ImageBytes metadata version" }
            val err = b.int; b.int; b.int
            val start = b.int; b.int
            val element = b.int; val rank = b.int; val width = b.int; val height = b.int; val third = b.int
            require(start in 44..1_048_576) { "Invalid image data offset" }
            fun discard(amount: Long) { var left = amount; while (left > 0) { val n = stream.skip(left); if (n > 0) left -= n else { if (stream.read() < 0) throw java.io.EOFException("Truncated image data"); left-- } } }
            discard((start - 44).toLong())
            if (err != 0) { val bytes = ByteArray(4096); var used = 0; while (used < bytes.size) { val n = stream.read(bytes, used, bytes.size - used); if (n < 0) break; used += n }; val message = String(bytes, 0, used, Charsets.UTF_8); error("Alpaca image error $err: $message") }
            require(rank == 2 || rank == 3) { "Unsupported image rank" }
            val planes = if (rank == 2) 1 else third
            require(width in 1..100_000 && height in 1..100_000 && planes in listOf(1, 3)) { "Unsupported image dimensions or planes" }
            val size = when (element) { 1, 8 -> 2; 2 -> 4; 6 -> 1; else -> error("Unsupported image transmission type $element") }
            val columnBytes = height.toLong() * planes * size
            require(columnBytes <= 32_000_000L && columnBytes * width <= MAX_BINARY_BYTES) { "Image transfer exceeds supported size" }
            val stride = ((maxOf(width, height) + maxDimension - 1) / maxDimension).coerceAtLeast(1)
            val outWidth = (width + stride - 1) / stride; val outHeight = (height + stride - 1) / stride
            require(outWidth.toLong() * outHeight * planes <= MAX_SAMPLES) { "Preview dimensions exceed supported size" }
            // Maximum pooling retains small bright stars in the reduced display image.
            val samples = IntArray(outWidth * outHeight * planes) { Int.MIN_VALUE }
            val column = ByteArray(columnBytes.toInt()); val columnBuffer = ByteBuffer.wrap(column).order(ByteOrder.LITTLE_ENDIAN)
            for (x in 0 until width) {
                stream.readFully(column)
                for (y in 0 until height) for (plane in 0 until planes) {
                    val source = (y * planes + plane) * size
                    val value = when (element) { 1 -> columnBuffer.getShort(source).toInt(); 2 -> columnBuffer.getInt(source); 6 -> column[source].toInt() and 255; else -> columnBuffer.getShort(source).toInt() and 65535 }
                    val target = ((x / stride) * outHeight + y / stride) * planes + plane
                    if (value > samples[target]) samples[target] = value
                }
            }
            return ImageData(outWidth, outHeight, planes, samples)
        }
        fun binary(bytes: ByteArray): ImageData {
            require(bytes.size >= 44) { "Truncated ImageBytes header" }
            val b = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
            require(b.int == 1) { "Unsupported ImageBytes metadata version" }
            val err = b.int; b.int; b.int
            val start = b.int; b.int
            val element = b.int; val rank = b.int; val width = b.int; val height = b.int; val third = b.int
            require(start in 44..bytes.size) { "Invalid image data offset" }
            if (err != 0) error("Alpaca image error $err: ${String(bytes, start, bytes.size - start, Charsets.UTF_8)}")
            require(rank == 2 || rank == 3) { "Unsupported image rank" }
            val planes = if (rank == 2) 1 else third
            require(width > 0 && height > 0 && planes in listOf(1, 3)) { "Unsupported image dimensions or planes" }
            val count = width.toLong() * height * planes
            require(count <= MAX_SAMPLES) { "Image exceeds preview memory limit" }
            val size = when (element) { 1, 8 -> 2; 2 -> 4; 6 -> 1; else -> error("Unsupported image transmission type $element") }
            require(start.toLong() + count * size <= bytes.size) { "Truncated image data" }
            b.position(start)
            val samples = IntArray(count.toInt()) { when(element) { 1 -> b.short.toInt(); 2 -> b.int; 6 -> b.get().toInt() and 255; else -> b.short.toInt() and 65535 } }
            return ImageData(width, height, planes, samples)
        }
        fun json(array: JSONArray): ImageData {
            val width = array.length(); require(width > 0)
            val first = array.getJSONArray(0); val height = first.length(); require(height > 0)
            val planes = if (first.opt(0) is JSONArray) first.getJSONArray(0).length() else 1
            require(planes in listOf(1, 3) && width.toLong() * height * planes <= MAX_SAMPLES) { "Image exceeds preview limit or has unsupported planes" }
            val samples = IntArray(width * height * planes); var n = 0
            for (x in 0 until width) { val col = array.getJSONArray(x); require(col.length() == height)
                for (y in 0 until height) { if (planes == 1) samples[n++] = col.getInt(y) else { val px = col.getJSONArray(y); require(px.length() == planes); for (c in 0 until planes) samples[n++] = px.getInt(c) } }
            }
            return ImageData(width, height, planes, samples)
        }
    }
}
