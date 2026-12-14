package org.observatory.alpaca

import org.junit.Assert.*
import org.junit.Test

class AxisRatesTest {
    @Test fun continuousMountUsesTenths() {
        val range = parseAxisRates("""[{"Minimum":0,"Maximum":6}]""", true)
        val speeds = availableSlewSpeeds(range, range)
        assertEquals(61, speeds.size); assertEquals(0.0, speeds.first(), 0.0); assertEquals(6.0, speeds.last(), 0.0)
        assertTrue(speeds.contains(0.1)); assertTrue(speeds.contains(0.5))
    }
    @Test fun discreteRatesAndSeparateAxesAreRespected() {
        val ra = parseAxisRates("""[{"Minimum":0.004178,"Maximum":0.004178},{"Minimum":0.016712,"Maximum":0.016712}]""", true)
        val dec = parseAxisRates("""[{"Minimum":0.016712,"Maximum":0.016712}]""", true)
        assertEquals(listOf(0.0, 0.004178, 0.016712), availableSlewSpeeds(ra, dec))
        assertTrue(ra.any { it.supports(0.004178) }); assertFalse(dec.any { it.supports(0.004178) })
        assertEquals("0.004178", formatSlewSpeed(0.004178))
    }
    @Test fun missingInvalidAndNarrowRatesAreHandled() {
        assertTrue(parseAxisRates("bad", true).isEmpty()); assertTrue(parseAxisRates("[]", false).isEmpty())
        val narrow = parseAxisRates("""[{"Minimum":0.03,"Maximum":0.05}]""", true)
        assertEquals(listOf(0.0, 0.03, 0.05), availableSlewSpeeds(narrow, emptyList()))
    }
}
