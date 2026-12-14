package org.observatory.alpaca

import android.graphics.Bitmap
import android.graphics.Color
import org.json.JSONObject
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.Base64

fun guideStarBitmap(json: JSONObject): Bitmap {
    val width = json.getInt("width"); val height = json.getInt("height")
    require(width in 1..512 && height in 1..512)
    val bytes = Base64.getDecoder().decode(json.getString("pixels")); require(bytes.size == width * height * 2)
    val buffer = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
    val values = IntArray(width * height) { buffer.short.toInt() and 0xffff }
    val low = values.minOrNull() ?: 0; val range = ((values.maxOrNull() ?: 0) - low).coerceAtLeast(1)
    val pixels = IntArray(values.size) { val v = ((values[it] - low) * 255L / range).toInt(); Color.rgb(v, v, v) }
    return Bitmap.createBitmap(pixels, width, height, Bitmap.Config.ARGB_8888)
}
