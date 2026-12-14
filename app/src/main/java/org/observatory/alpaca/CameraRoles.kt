package org.observatory.alpaca

import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import org.json.JSONObject

fun normalizedCameraName(name: String): String = name.trim().replace(Regex("\\s*\\((ASCOM|INDI|ALPACA)\\)$", RegexOption.IGNORE_CASE), "").trim().lowercase()

suspend fun mainCameraDevices(base: String, devices: List<AlpacaDevice>, phdHost: String, phdPort: Int): List<AlpacaDevice> {
    val cameras = devices.filter { it.type.equals("camera", true) }
    if (cameras.isEmpty()) return emptyList()
    val equip = PhdClient().call(phdHost, phdPort, "get_current_equipment") as? JSONObject ?: error("PHD2 equipment unavailable")
    val guide = equip.optJSONObject("camera")?.optString("name")?.trim().orEmpty()
    if (guide.isBlank() || guide.equals("None", true)) return cameras
    val normalized = normalizedCameraName(guide)
    val client = AlpacaClient()
    val names = cameras.associateWith { d -> (client.read(base, client.path(d, "name")) as? String)?.takeIf { it.isNotBlank() } ?: error("Camera identity unavailable") }
    val matches = names.filterValues { normalizedCameraName(it) == normalized }.keys
    require(matches.isNotEmpty()) { "PHD2 camera could not be matched to an Alpaca camera; main camera selection is paused" }
    return cameras.filterNot { it in matches }
}
