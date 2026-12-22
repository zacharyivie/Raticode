package dev.raticode.mobile.ui

import android.content.res.Resources
import android.graphics.Bitmap
import android.graphics.Color
import android.util.LruCache
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import dev.raticode.mobile.R
import dev.raticode.mobile.live.RemPictureParts
import org.json.JSONObject

/** Shared with frontend/src/lib/remPicture.js. Dots are transparent. The fur
 * palette supplies the outline (o), shadow (s), base (f) and highlight (+) on every layer. */
internal object RemPictureArt {
    private var cachedLayers: JSONObject? = null
    private val pictures = LruCache<RemPictureParts, ImageBitmap>(64)

    @Synchronized
    private fun layers(resources: Resources): JSONObject =
        cachedLayers ?: resources.openRawResource(R.raw.rem_picture_layers).bufferedReader().use {
            JSONObject(it.readText()).also { json -> cachedLayers = json }
        }

    fun background(resources: Resources, colour: String): Int =
        Color.parseColor(layers(resources).getJSONObject("background").getString(colour))

    fun startingPictures(resources: Resources): List<Pair<String, RemPictureParts>> {
        val rows = layers(resources).getJSONArray("starting_pictures")
        return List(rows.length()) { index ->
            val row = rows.getJSONObject(index)
            row.getString("name") to requireNotNull(RemPictureParts.parse(row))
        }
    }

    @Synchronized
    fun image(resources: Resources, parts: RemPictureParts): ImageBitmap {
        pictures.get(parts)?.let { return it }
        val art = layers(resources)
        val size = art.getInt("size")
        val background = background(resources, parts.background)
        val pixels = IntArray(size * size) { background }
        val palette = mutableMapOf<Char, Int>()
        for (group in listOf(art.getJSONObject("ink"), art.getJSONObject("fur").getJSONObject(parts.fur))) {
            for (key in group.keys()) palette[key.single()] = Color.parseColor(group.getString(key))
        }
        val ears = art.getJSONObject("ears").getJSONArray(parts.ears)
        val face = art.getJSONObject("face").getJSONArray(parts.face)
        for (layer in listOf(ears, art.getJSONArray("head"), face)) {
            for (y in 0 until layer.length()) {
                layer.getString(y).forEachIndexed { x, symbol ->
                    if (symbol != '.') pixels[y * size + x] = palette.getValue(symbol)
                }
            }
        }
        return Bitmap.createBitmap(pixels, size, size, Bitmap.Config.ARGB_8888).asImageBitmap()
            .also { pictures.put(parts, it) }
    }
}
