package dev.raticode.mobile

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import dev.raticode.mobile.live.ChatPreviews
import java.io.ByteArrayOutputStream
import java.util.Base64
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

/**
 * A source card's page image, decoded by Android's real BitmapFactory with no desktop: a large picture comes back
 * downsampled for the card, and one whose header claims a huge size is refused before its pixels are decoded.
 */
class ChatPreviewsImageTest {
    private fun png(width: Int, height: Int): ByteArray {
        val bitmap = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)
        Canvas(bitmap).apply {
            drawColor(Color.WHITE)
            drawRect(0f, 0f, width / 2f, height.toFloat(), Paint().apply { color = Color.BLUE })
        }
        return ByteArrayOutputStream().also { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }.toByteArray()
            .also { bitmap.recycle() }
    }

    private fun dataUrl(bytes: ByteArray) = "data:image/png;base64," + Base64.getEncoder().encodeToString(bytes)

    @Test fun aLargePngComesBackWithItsLongSideAtMost480() {
        val bytes = png(2000, 1000)
        assertTrue("the test picture must fit the 210 KiB cap, was ${bytes.size}", bytes.size <= 210 * 1024)
        val thumb = ChatPreviews.thumbnail(dataUrl(bytes))
        assertNotNull(thumb)
        thumb!!
        assertTrue("long side was ${thumb.width}", maxOf(thumb.width, thumb.height) <= 480)
        assertTrue(thumb.width > 0 && thumb.height > 0)
        // Downsampling keeps the shape: still twice as wide as tall, blue on the left and white on the right.
        assertEquals(2.0, thumb.width.toDouble() / thumb.height, 0.05)
        assertEquals(Color.BLUE, thumb.getPixel(thumb.width / 4, thumb.height / 2))
        assertEquals(Color.WHITE, thumb.getPixel(thumb.width * 3 / 4, thumb.height / 2))
        // parse puts the same thumbnail on the card.
        val card = ChatPreviews.parse(JSONObject().put("url", "https://example.com/").put("image", dataUrl(bytes)))
        assertEquals(thumb.width, card.thumbnail?.width)
    }

    @Test fun aPngWhoseHeaderSays30000x10IsRefused() {
        val bytes = png(30000, 10)
        assertTrue("the test picture must fit the 210 KiB cap, was ${bytes.size}", bytes.size <= 210 * 1024)
        // The picture itself is valid: Android reads its header as 30000 by 10.
        val bounds = android.graphics.BitmapFactory.Options().apply { inJustDecodeBounds = true }
        android.graphics.BitmapFactory.decodeByteArray(bytes, 0, bytes.size, bounds)
        assertEquals(30000, bounds.outWidth)
        assertEquals(10, bounds.outHeight)
        assertNull(ChatPreviews.thumbnail(dataUrl(bytes)))
        assertNull(ChatPreviews.parse(JSONObject().put("image", dataUrl(bytes))).thumbnail)
    }
}
