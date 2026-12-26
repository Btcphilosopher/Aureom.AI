package @{pkg}

import kotlin.test.Test
import kotlin.test.assertEquals

class AboutTest {
    @Test
    fun aboutNamesTheProject() = assertEquals("@{dist} 0.1.0", about())
}
