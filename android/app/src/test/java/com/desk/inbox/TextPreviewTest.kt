package com.desk.inbox

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class TextPreviewTest {
    @Test
    fun supportsOnlyPlainTextAndMarkdownExtensionsCaseInsensitively() {
        assertTrue(supportsTextPreview("notes.txt"))
        assertTrue(supportsTextPreview("README.MD"))
        assertFalse(supportsTextPreview("script.py"))
        assertFalse(supportsTextPreview("report.pdf"))
        assertFalse(supportsTextPreview("notes"))
    }
}
