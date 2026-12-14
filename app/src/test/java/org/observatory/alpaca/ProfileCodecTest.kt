package org.observatory.alpaca

import org.junit.Assert.*
import org.junit.Test

class ProfileCodecTest {
    @Test fun newProfileIsAddedAndEditingDoesNotOverwriteOtherProfiles() {
        val a = RigProfile("a", "Backyard", "http://one:11111", listOf("camera1"), listOf("camera1", "mount1"), """{"custom":12}""")
        val b = RigProfile("b", "Travel", "http://two:11111", listOf("camera2"), listOf("camera2"))
        val first = ProfileCodec.decode(ProfileCodec.upsert(emptyList(), a))
        val both = ProfileCodec.decode(ProfileCodec.upsert(first, b))
        assertEquals(setOf("Backyard", "Travel"), both.map { it.name }.toSet())
        val updated = ProfileCodec.decode(ProfileCodec.upsert(both, b.copy(name = "Travel edited")))
        assertEquals(2, updated.size); assertEquals(a, updated.first { it.id == "a" }); assertEquals("Travel edited", updated.first { it.id == "b" }.name)
    }
    @Test fun readsExistingProfilesWithoutNewFields() {
        val p = ProfileCodec.decode("""[{"id":"1","name":"Old","server":"http://host:1","cameras":["x"]}]""").single()
        assertEquals(emptyList<String>(), p.deviceIds); assertEquals("{}", p.settings)
    }
    @Test fun deletingOneProfilePreservesOtherProfilesAndSettings() {
        val a = RigProfile("a", "One", "http://one:123", listOf("camera-a"), listOf("camera-a", "mount-a"), """{"theme":"red"}""")
        val b = RigProfile("b", "Two", "http://two:123", listOf("camera-b"), listOf("camera-b"), """{"step":30}""")
        val profiles = ProfileCodec.decode(ProfileCodec.remove(listOf(a, b), "a"))
        assertEquals(listOf(b), profiles)
        assertEquals(listOf(a, b), ProfileCodec.decode(ProfileCodec.remove(listOf(a, b), "missing")))
        assertTrue(ProfileCodec.decode(ProfileCodec.remove(listOf(a), "a")).isEmpty())
    }
}
