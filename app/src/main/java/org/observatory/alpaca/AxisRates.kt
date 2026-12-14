package org.observatory.alpaca

import org.json.JSONArray
import java.math.BigDecimal

/** Alpaca rates are absolute values in degrees/second. A min equal to max is discrete. */
data class AxisRateRange(val min: Double, val max: Double) {
    fun supports(rate: Double) = rate.isFinite() && rate > 0.0 && rate >= min && rate <= max
}
fun parseAxisRates(raw: String?, canMove: Boolean): List<AxisRateRange> {
    if (!canMove || raw.isNullOrBlank()) return emptyList()
    return try {
        val values = JSONArray(raw)
        (0 until values.length()).mapNotNull { i ->
            val obj = values.getJSONObject(i); val min = obj.getDouble("Minimum"); val max = obj.getDouble("Maximum")
            if (min.isFinite() && max.isFinite() && min >= 0 && max > 0 && min <= max) AxisRateRange(min, max) else null
        }
    } catch (_: Exception) { emptyList() }
}

/** 0.1°/s points in ranges up to 6°/s, plus exact discrete rates and narrow range endpoints. */
fun availableSlewSpeeds(ra: List<AxisRateRange>, dec: List<AxisRateRange>): List<Double> {
    val ranges = ra + dec
    if (ranges.isEmpty()) return emptyList()
    val speeds = mutableSetOf(0.0)
    for (i in 1..60) { val rate = i / 10.0; if (ranges.any { it.supports(rate) }) speeds.add(rate) }
    ranges.forEach { r ->
        if (r.min == r.max) speeds.add(r.min)
        else {
            if (r.min > 0) speeds.add(r.min)
            if (r.max <= 6.0) speeds.add(r.max)
        }
    }
    return speeds.filter { it == 0.0 || ranges.any { r -> r.supports(it) } }.sorted()
}
fun formatSlewSpeed(rate: Double): String = BigDecimal.valueOf(rate).stripTrailingZeros().toPlainString()
