package org.observatory.alpaca

import android.Manifest
import android.content.ContentValues
import android.content.Context
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.UUID

private fun savePreview(context: Context, bitmap: Bitmap): String {
    val name = "Alpaca_${SimpleDateFormat("yyyyMMdd_HHmmss", Locale.US).format(Date())}_${UUID.randomUUID().toString().take(8)}.jpg"
    val values = ContentValues().apply {
        put(MediaStore.Images.Media.DISPLAY_NAME, name); put(MediaStore.Images.Media.MIME_TYPE, "image/jpeg")
        if (Build.VERSION.SDK_INT >= 29) { put(MediaStore.Images.Media.RELATIVE_PATH, "${Environment.DIRECTORY_PICTURES}/Alpaca Observatory"); put(MediaStore.Images.Media.IS_PENDING, 1) }
        else {
            @Suppress("DEPRECATION") val dir = File(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_PICTURES), "Alpaca Observatory")
            check(dir.exists() || dir.mkdirs()) { "Cannot create Pictures folder" }
            @Suppress("DEPRECATION") put(MediaStore.Images.Media.DATA, File(dir, name).absolutePath)
        }
    }
    val resolver = context.contentResolver
    val uri = resolver.insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, values) ?: error("Could not create preview file")
    try {
        resolver.openOutputStream(uri)?.use { check(bitmap.compress(Bitmap.CompressFormat.JPEG, 90, it)) { "JPEG encoding failed" } } ?: error("Cannot open preview file")
        if (Build.VERSION.SDK_INT >= 29) resolver.update(uri, ContentValues().apply { put(MediaStore.Images.Media.IS_PENDING, 0) }, null, null)
    } catch (e: Exception) { resolver.delete(uri, null, null); throw e }
    return "Saved to Pictures/Alpaca Observatory/$name"
}

@Composable
fun PreviewViewer(title: String, bitmap: Bitmap?, close: () -> Unit) {
    var cross by remember { mutableStateOf(false) }; var status by remember { mutableStateOf("") }
    val context = LocalContext.current; val scope = rememberCoroutineScope()
    fun save() { val image = bitmap ?: return; scope.launch {
        status = "Saving…"
        try { status = withContext(Dispatchers.IO) { savePreview(context, image) } }
        catch (e: Exception) { status = "Save failed: ${e.message}" }
    } }
    val permission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted -> if (granted) save() else status = "Storage permission denied" }
    Dialog(onDismissRequest = close, properties = DialogProperties(usePlatformDefaultWidth = false, decorFitsSystemWindows = false)) {
        Column(Modifier.fillMaxSize().background(Color.Black).padding(12.dp)) {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(title, modifier = Modifier.weight(1f), color = Color.White, style = MaterialTheme.typography.titleMedium)
                TextButton(onClick = { cross = !cross }) { Text(if (cross) "Hide cross" else "Cross") }
                TextButton(enabled = bitmap != null, onClick = { if (Build.VERSION.SDK_INT <= 28 && context.checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE) != PackageManager.PERMISSION_GRANTED) permission.launch(Manifest.permission.WRITE_EXTERNAL_STORAGE) else save() }) { Text("Save preview") }
                TextButton(onClick = close) { Text("Close") }
            }
            Box(Modifier.fillMaxWidth().weight(1f), contentAlignment = Alignment.Center) {
                if (bitmap != null) Image(bitmap.asImageBitmap(), contentDescription = "$title enlarged preview", modifier = Modifier.fillMaxSize(), contentScale = ContentScale.Fit)
                else Text("Waiting for preview", color = Color.White)
                if (cross) Canvas(Modifier.fillMaxSize()) {
                    val c = Offset(size.width / 2f, size.height / 2f); val radius = minOf(size.width, size.height) * 0.12f
                    drawLine(Color.Red, Offset(c.x, 0f), Offset(c.x, size.height), 2f)
                    drawLine(Color.Red, Offset(0f, c.y), Offset(size.width, c.y), 2f)
                    drawCircle(Color.Red, radius, c, style = Stroke(2f)); drawCircle(Color.Red, radius * 2f, c, style = Stroke(2f))
                }
            }
            if (status.isNotBlank()) Text(status, color = Color.White, style = MaterialTheme.typography.bodySmall)
        }
    }
}
