package com.mobileuse.core.l0

/**
 * L0 做完一件事的结果（agent/l0.py 的 Outcome）：
 * - done：程序就做完了，核对过；
 * - handback：填好了、最后一下要用户自己按（拨号、发短信），或者闸门拦下了，交还用户；
 * - handover：到了地方，后面的交给模型，note 写进「已经做过的步骤」。
 */
data class Outcome(
    var status: String,
    var message: String = "",
    var note: String = "",
    var reason: String? = null,
    var action: Map<String, Any?>? = null,
    var commands: MutableList<String> = mutableListOf(),
    var checked: String = "",
) {
    fun toMap(): Map<String, Any?> = linkedMapOf("status" to status, "message" to message, "note" to note, "reason" to reason,
        "action" to action, "commands" to commands, "checked" to checked)

    companion object {
        fun done(message: String, checked: String = "", commands: List<String> = emptyList()) =
            Outcome("done", message = message, checked = checked, commands = commands.toMutableList())

        fun handover(note: String, checked: String = "", commands: List<String> = emptyList(), action: Map<String, Any?>? = null) =
            Outcome("handover", note = note, checked = checked.ifEmpty { "没核对上" }, commands = commands.toMutableList(), action = action)

        fun openApp(label: String): Map<String, Any?> = mapOf("action" to "open_app", "app" to label)
    }
}
