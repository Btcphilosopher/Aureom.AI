package dashboard

import java.awt.image.BufferedImage
import java.io.ByteArrayInputStream
import javax.imageio.ImageIO
import kotlin.math.abs
import kotlin.test.Test
import kotlin.test.assertTrue

/** Draws the real screens off-screen and looks at the pixels. */
class RenderTest {
    private val view = exampleView(contract)

    private fun draw(tab: Tab, dark: Boolean, view: View = this.view): BufferedImage = ImageIO.read(ByteArrayInputStream(snapshot(view, tab, dark)))

    private fun BufferedImage.count(colour: Long): Int {
        val wanted = listOf(16, 8, 0).map { (colour shr it and 0xFF).toInt() }
        return (0 until height).sumOf { y -> (0 until width).count { x -> listOf(16, 8, 0).zip(wanted).all { (shift, w) -> abs((getRGB(x, y) shr shift and 0xFF) - w) <= 3 } } }
    }

    @Test
    fun `history shows the line and the critical event in both themes`() {
        for ((dark, line) in listOf(false to 0x257DE0L, true to 0x338CEDL)) {
            val image = draw(Tab.HISTORY, dark)
            assertTrue(image.count(line) > 800, "line is missing (dark = $dark)")
            assertTrue(image.count(0xDC3C3D) > 20, "critical event is missing (dark = $dark)")
        }
    }

    @Test
    fun `every screen draws something different`() {
        val images = Tab.entries.map { snapshot(view, it).toList() }
        assertTrue(images.distinct().size == images.size)
    }

    @Test
    fun `an empty history and a missing engine are explained instead of drawn`() {
        val empty = snapshot(view.copy(data = null), Tab.HISTORY).toList()
        val offline = snapshot(View("http://127.0.0.1:1", message = "No engine is answering"), Tab.HISTORY).toList()
        assertTrue(empty != offline)
    }
}
