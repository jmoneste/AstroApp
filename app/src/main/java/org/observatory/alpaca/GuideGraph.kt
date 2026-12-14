package org.observatory.alpaca

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import kotlin.math.abs
import kotlin.math.max

data class GuidePoint(val ra: Float, val dec: Float)
@Composable
fun GuideGraph(points: List<GuidePoint>) {
    Column {
        Text("Guide error · pixels", style = MaterialTheme.typography.titleMedium)
        Text("RA  •  teal        Dec  •  coral", style = MaterialTheme.typography.bodySmall)
        if (points.isEmpty()) Text("Waiting for PHD2 GuideStep events; graph appears during guiding.", style = MaterialTheme.typography.bodySmall)
        Canvas(Modifier.fillMaxWidth().height(130.dp)) {
            drawLine(Color.Gray, Offset(0f, size.height / 2), Offset(size.width, size.height / 2), 1f)
            val scale = max(1f, points.maxOfOrNull { max(abs(it.ra), abs(it.dec)) } ?: 1f)
            fun drawChannel(color: Color, read: (GuidePoint) -> Float) {
                points.zipWithNext().forEachIndexed { i, pair ->
                    val step = size.width / max(1, points.size - 1)
                    drawLine(color, Offset(i * step, size.height / 2 - read(pair.first) / scale * size.height * .45f), Offset((i + 1) * step, size.height / 2 - read(pair.second) / scale * size.height * .45f), 2f)
                }
            }
            drawChannel(Color(0xFF62DBC1)) { it.ra }; drawChannel(Color(0xFFFF9F8C)) { it.dec }
        }
    }
}
