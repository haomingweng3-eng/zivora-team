package com.phonework.grokbot

import org.junit.Assert.assertEquals
import org.junit.Test

class PhoneReceiptTest {
    @Test fun modelEndOverridesOuterCompletion() {
        for (end in listOf("api_error", "device_error", "max_steps", "handback", "crash")) {
            assertEquals("failed", phoneTerminalState(true, "model", "done", end, true, ""))
        }
        assertEquals("succeeded", phoneTerminalState(true, "model", "done", "done", true, ""))
        assertEquals("cancelled", phoneTerminalState(true, "model", "done", "stopped", true, ""))
    }

    @Test fun unconfirmedIsNotSuccess() {
        for (end in listOf(null, "unverified", "running", "")) {
            assertEquals("unknown", phoneTerminalState(true, "model", "done", end, true, ""))
        }
        assertEquals("unknown", phoneTerminalState(true, "l0", "running", null, true, ""))
        assertEquals("succeeded", phoneTerminalState(true, "l0", "done", null, true, ""))
        assertEquals("failed", phoneTerminalState(false, "l0", "done", null, true, ""))
    }

    @Test fun permissionLossAndDenial() {
        assertEquals("needs_permission", phoneTerminalState(false, "l0", "handback", null, true, "权限不足"))
        assertEquals("needs_permission", phoneTerminalState(true, "model", "done", "done", false, ""))
        assertEquals("needs_permission", phoneTerminalState(false, "model", "done", "permission_denied", true, ""))
    }
}
