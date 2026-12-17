package com.phonework.grokbot

// L0Host marks a finished model turn "done" even on failure. Only result.end is authoritative for L2.
internal fun phoneTerminalState(
    ok: Boolean, by: String, status: String, modelEnd: String?, accessibility: Boolean, detail: String
): String {
    val end = if (by == "model") modelEnd.orEmpty() else status
    return when {
        end in setOf("stopped", "cancelled") -> "cancelled"
        !accessibility || end in setOf("permission_denied", "needs_permission") ||
            Regex("permission[_ ]?(denied|required)|无障碍.*未开启|没有权限|权限不足|未授权|权限被拒", RegexOption.IGNORE_CASE)
                .containsMatchIn(detail) -> "needs_permission"
        !ok -> "failed"
        end in setOf("done", "answered") -> "succeeded"
        end in setOf("", "running", "unknown", "unverified", "handover") -> "unknown"
        else -> "failed"
    }
}
