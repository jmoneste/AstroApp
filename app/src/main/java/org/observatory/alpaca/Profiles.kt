package org.observatory.alpaca

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import java.util.UUID

data class RigProfile(val id: String, val name: String, val server: String, val cameraIds: List<String>, val deviceIds: List<String> = emptyList(), val settings: String = "{}")
object ProfileCodec {
    fun decode(json: String): List<RigProfile> {
        val rows = JSONArray(json)
        return (0 until rows.length()).map { i ->
            val x = rows.getJSONObject(i); val cameras = x.getJSONArray("cameras"); val devices = x.optJSONArray("devices") ?: JSONArray()
            RigProfile(x.getString("id"), x.getString("name"), x.getString("server"), (0 until cameras.length()).map(cameras::getString), (0 until devices.length()).map(devices::getString), x.optJSONObject("settings")?.toString() ?: "{}")
        }
    }
    private fun encode(profiles: List<RigProfile>): String {
        val rows = JSONArray()
        profiles.forEach { p -> rows.put(JSONObject().put("id", p.id).put("name", p.name).put("server", p.server).put("cameras", JSONArray(p.cameraIds)).put("devices", JSONArray(p.deviceIds)).put("settings", JSONObject(p.settings))) }
        return rows.toString()
    }
    fun remove(existing: List<RigProfile>, id: String): String {
        require(id.isNotBlank())
        return encode(existing.filterNot { it.id == id })
    }
    fun upsert(existing: List<RigProfile>, profile: RigProfile): String {
        require(profile.id.isNotBlank() && profile.name.isNotBlank() && profile.server.isNotBlank() && profile.cameraIds.size <= 3 && profile.cameraIds.distinct().size == profile.cameraIds.size)
        return encode(existing.filterNot { it.id == profile.id } + profile)
    }
}
class ProfileStore(context: Context) {
    private val prefs = context.getSharedPreferences("rig_profiles_v1", Context.MODE_PRIVATE)
    fun all(): List<RigProfile> = ProfileCodec.decode(prefs.getString("profiles", "[]") ?: "[]")
    fun save(profile: RigProfile) { check(prefs.edit().putString("profiles", ProfileCodec.upsert(all(), profile)).commit()) { "Unable to save profile" } }
    fun delete(id: String) { check(prefs.edit().putString("profiles", ProfileCodec.remove(all(), id)).commit()) { "Unable to delete profile" } }
    fun new(name: String, server: String, cameras: List<String>) = RigProfile(UUID.randomUUID().toString(), name, server, cameras)
}
