package dev.raticode.mobile.update

import java.io.File
import javax.xml.parsers.DocumentBuilderFactory
import org.junit.Assert.assertEquals
import org.junit.Test
import org.w3c.dom.Element

/**
 * The installer's answer reaches the update only through its own PendingIntent. An exported receiver would let any app
 * on the phone claim the update succeeded or hand Raticode an installer confirmation of its choosing.
 */
class UpdateInstallReceiverManifestTest {
    private val android = "http://schemas.android.com/apk/res/android"
    private val manifest = listOf("src/main/AndroidManifest.xml", "app/src/main/AndroidManifest.xml").map(::File).first { it.exists() }

    private fun receivers(): List<Element> {
        val factory = DocumentBuilderFactory.newInstance().apply { isNamespaceAware = true }
        val nodes = factory.newDocumentBuilder().parse(manifest).getElementsByTagName("receiver")
        return (0 until nodes.length).map { nodes.item(it) as Element }
    }

    @Test fun theUpdateInstallReceiverIsNotExported() {
        val receiver = receivers().filter { it.getAttributeNS(android, "name") == ".update.UpdateInstallReceiver" }
        assertEquals("one UpdateInstallReceiver in $manifest", 1, receiver.size)
        assertEquals("false", receiver.single().getAttributeNS(android, "exported"))
        assertEquals("it takes no intent filter", 0, receiver.single().getElementsByTagName("intent-filter").length)
    }
}
