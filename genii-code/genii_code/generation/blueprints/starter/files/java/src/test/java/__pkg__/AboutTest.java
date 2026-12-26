package @{pkg};

import static org.junit.jupiter.api.Assertions.assertEquals;

import org.junit.jupiter.api.Test;

class AboutTest {
    @Test
    void aboutNamesTheProject() {
        assertEquals("@{dist} 0.1.0", About.about());
    }
}
