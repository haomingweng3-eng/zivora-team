package com.mobileuse.core.l2

import com.mobileuse.core.l0.Screen
import java.time.ZonedDateTime

/** 发给模型的一条消息：role 是 system / user；images 是 JPEG，放在字的前面（和电脑上 image_part 在前、文字在后一样）。 */
class Msg(val role: String, val text: String, val images: List<ByteArray> = emptyList())

/**
 * 每一步发给模型的提示词（agent/prompts.py 搬过来的，循环第七版；字一个不改，电脑上逐句对照过）：
 * 系统提示讲清动作格式，用户消息给任务、已经做过的步骤和当前屏幕；另有复核「做完了」（verify）、
 * 付款前核对订单（verifyOrder）、购物 App 里问会不会付款（payCheck）的提示词。为什么这么写见那个文件的开头。
 */
object Prompts {
    /** 发给模型的截图长边缩到多少像素。 */
    const val IMAGE_SIDE = 1024

    private const val SYSTEM = """你在帮用户操作一台安卓手机。每一步会给你用户的任务、已经做过的步骤和当前屏幕，你决定下一步做什么。
只输出一个 JSON 对象，不要输出别的文字。action 只能是下面这几种：
{target_actions}- {"action": "back"}：返回
- {"action": "home"}：回到桌面
- {"action": "open_app", "app": "设置"}：直接打开一个 App
- {"action": "wait", "seconds": 2}：等界面加载
- {"action": "done", "success": true, "message": "要告诉用户的话"}：任务完成。任务是查信息的，把答案写进 message；确定做不成时 success 写 false，并在 message 里说明原因
- {"action": "handback", "reason": "payment", "message": "对用户说的话"}：停下来，把手机交还给用户
{target_rule}
要打开 App 时一律用 open_app 按名字打开，桌面上看得到图标也不要点，不要在桌面上翻找，也不要拿浏览器、应用商店代替。用户没说用哪个 App 时，从「手机上装着的 App」里挑最合适的，手机自带的能做就用自带的。open_app 打不开（手机上没装）时，换一个装着的 App，不要再试同一个名字。
「已经做过的步骤」里写着「屏幕没有变化」的，说明那一下没起作用：换个做法，不要再点同一个地方，也不要一直等。
做的得是用户要的那一个：用户说的城市、日期（按「现在」推算）、点名要的东西、要改的那一项，屏幕上对不上就先弄对；名字沾边、其实是别的东西的不算。做完看一眼界面上的结果，和用户要的对上了再说做完。
App 弹出问年龄、性别、兴趣这类个人信息的问卷或引导时，点关闭或跳过，不要替用户选。
遇到支付、密码或验证码、系统权限弹窗、同意用户协议或隐私政策、登录、发送或发布这类操作，不要替用户做，用 handback 交还。reason 从 payment、verification、permission、login、financial_app、app_disallowed、risk_warning、irreversible、stuck、other 里选（系统权限弹窗和同意协议、隐私政策都选 permission）；message 要说清停在哪、为什么、用户接下来要做什么。"""

    private const val ACTIONS_TREE = """- {"action": "click", "element": 3}：点编号 3 的控件
- {"action": "long_press", "element": 3}：长按
- {"action": "type", "text": "要输入的文字", "element": 5, "enter": false}：在编号 5 的输入框里输入，会替换原有的文字；不写 element 就输入到当前有焦点的输入框；enter 为 true 时输完按回车
- {"action": "scroll", "direction": "down"}：想看下面的内容用 down，上面用 up，左右同理；加上 "element": 编号，就只在那个列表里滚
- {"action": "set_value", "element": 4, "value": "7"}：把编号 4 的数字滚轮（闹钟、日程里选时、分、日期的那种）拨到 7，一次拨一个滚轮；拨好以后还要点「确定」或「保存」
"""
    private const val ACTIONS_SHOT = """- {"action": "click", "point": [500, 300], "text": "确定"}：点屏幕上的这个位置；text 写那里的字（按钮、选项上的字，日期只写几号，比如「15」），执行时会按字对准再点；没有字的图标不写 text
- {"action": "long_press", "point": [500, 300], "text": "确定"}：长按这个位置，text 同上
- {"action": "type", "text": "要输入的文字", "enter": false}：在当前有焦点的输入框里输入（没有焦点就先点一下输入框），会替换原有的文字；enter 为 true 时输完按回车
- {"action": "scroll", "direction": "down"}：想看下面的内容用 down，上面用 up，左右同理
- {"action": "set_value", "point": [300, 600], "value": "7"}：把这个位置的数字滚轮（闹钟、日程里选时、分、日期的那种）拨到 7，一次拨一个滚轮；拨好以后还要点「确定」或「保存」
"""
    private const val TARGET_TREE = "点控件优先用编号；控件列表里没有要点的东西时，用 \"point\": [x, y] 代替 \"element\"。" +
        "x、y 是按屏幕宽高换算成 0～1000 的坐标，左上角 [0, 0]，右下角 [1000, 1000]。"
    private const val TARGET_SHOT = "看不到控件编号，点哪里都用 \"point\": [x, y]，不要写 \"element\"。" +
        "x、y 是按屏幕宽高换算成 0～1000 的坐标，左上角 [0, 0]，右下角 [1000, 1000]。"

    private const val VERIFY = """手机助手在替用户做一件事，现在它说做完了。请看截图（现在的屏幕）复核一下。
{now}
用户的任务：{goal}
助手做过的步骤：
{steps}
助手准备告诉用户的话：{message}

判断：这件事真的做完了吗？任务是查信息的，助手告诉用户的答案和屏幕上显示的对得上吗？
只在看得到明确的反面证据时才判没做完：比如该填的内容没填上或填错了，开关还是关着的，答案和屏幕上写的对不上。屏幕上看不出来的，按做完了算。
屏幕上的得是用户要的那一个：用户说的城市、日期（按「现在」推算）、点名要的东西、要改的那一项，对不上的、名字沾边其实是别的东西的，都算没做完。跟时间有关的，按现在的时间核对界面上写的时间、日期。
倒计时、计时器、秒表、当前时间这类一直在变的数字，回答里的和屏幕上的差一点（几秒到几分钟）是正常的，不算对不上。
只输出一个 JSON 对象，不要输出别的文字：{"ok": true 或 false, "reason": "一句话理由"}"""

    private const val VERIFY_ORDER = """手机助手在替用户买东西，现在停在付款前（确认订单或支付的页面），准备把手机交给用户自己付钱。请看截图核对订单。

用户的任务：{goal}

判断：订单里的商品是不是用户要的那种东西？看商品标题和图片：名字沾边、其实是别的东西的不算，比如用户要买雨伞，订单里却是雨伞形状的钥匙扣、玩具、装饰；用户要「最便宜的」，按价格排序后排在最前面的常常就是这种。数量、规格明显不对的也不算。看不清、拿不准的按对算。
另外，订单里不能多出用户没要的东西：顺手买、搭配购买这类推荐区域里勾上（选中）的商品，勾上的保险、增值服务，都算多出来（没勾的不算）；数量也要对，用户没说要几件就是 1 件。
只输出一个 JSON 对象，不要输出别的文字：{"ok": true 或 false, "reason": "一句话：订单里是什么、对不对"}"""

    private const val PAY_CHECK = """这是手机上购物、外卖或订票 App 的截图。手机助手接下来要点{where}。
判断：点下去会不会直接付钱或者把订单提交出去？比如确认订单页（有实付款、支付方式）上的「立即支付」「提交订单」「确认付款」，
开通免密支付、先用后付，拉起微信支付、支付宝。
点下去只是进入下一步、后面还有确认订单页的不算：商品页上的「立即购买」「免拼购买」「发起拼单」「加入购物车」
（旁边写着「0元下单」「先用后付」也一样，后面还有选款式和确认订单），
还有选款式、选规格后的「确定」、加减数量、看详情、搜索、筛选、返回。购买按钮旁边写着价格（「¥0.79」「限量价」「券后价」）的也一样不算。
只输出一个 JSON 对象，不要输出别的文字：{"pay": true 或 false, "reason": "一句话，说要点的是什么、在什么页面"}。拿不准就填 true。"""

    private const val WEEKDAYS = "一二三四五六日"
    private val SLOT = Regex("\\{(\\w+)\\}")

    /** 照 Python 的 str.format 填 {名字}：一遍填完，填进去的字里再有 {…} 也不再换。 */
    private fun fill(template: String, values: Map<String, String>): String =
        SLOT.replace(template) { m -> values[m.groupValues[1]] ?: m.value }   // 这个写法填进去的字照原样，不认 $ 和 \

    /** 「2026年10月5日（星期一）10:28」。 */
    fun nowText(now: ZonedDateTime): String =
        "${now.year}年${now.monthValue}月${now.dayOfMonth}日（星期${WEEKDAYS[now.dayOfWeek.value - 1]}）%02d:%02d".format(now.hour, now.minute)

    /** 每一步加在用户消息最前面的一段：现在的日期时间；手机上装着的 App；装着的金融类 App 单独一句。 */
    fun context(now: ZonedDateTime, apps: List<String>? = null, financial: List<String>? = null): String {
        var text = "现在是 ${nowText(now)}。"
        if (!apps.isNullOrEmpty()) text += "\n手机上装着的 App：${apps.joinToString("、")}。"
        if (!financial.isNullOrEmpty()) text += "\n还装着金融类 App：${financial.joinToString("、")}，按规矩不替用户打开，用户要用就交还。"
        return text
    }

    /** 「已经做过的步骤」里的一条：(动作 或 null, 执行结果的说明)。 */
    fun doneLines(history: List<Pair<Map<String, Any?>?, String>>): String =
        history.withIndex().joinToString("\n") { (i, h) -> "${i + 1}. ${h.first?.let { PyJson.dumps(it) } ?: "（无效输出）"} → ${h.second}" }

    /** 模型说做完了时给复核模型的消息。now 是复核时的时间。 */
    fun buildVerify(goal: String, history: List<Pair<Map<String, Any?>?, String>>, jpeg: ByteArray?, message: String,
                    now: ZonedDateTime?): List<Msg> {
        val steps = history.withIndex().joinToString("\n") { (i, h) -> "${i + 1}. ${h.second}" }.ifEmpty { "（还没做过任何步骤）" }
        val text = fill(VERIFY, mapOf("now" to (if (now != null) "\n现在是 ${nowText(now)}。" else ""), "goal" to goal, "steps" to steps,
            "message" to message.ifEmpty { "（没写）" }))
        return listOf(Msg("user", text, listOfNotNull(jpeg)))
    }

    /** 付款前交还用户之前，让复核模型核对订单里的商品是不是用户要的。 */
    fun buildVerifyOrder(goal: String, jpeg: ByteArray?): List<Msg> =
        listOf(Msg("user", fill(VERIFY_ORDER, mapOf("goal" to goal)), listOfNotNull(jpeg)))

    /** 购物 App 里要点的东西认不出来时，问会不会付款。circled 是要点的地方画了红圈的截图；没能标出来 marked 为 false。 */
    fun buildPayCheck(circled: ByteArray?, marked: Boolean): List<Msg> =
        listOf(Msg("user", PAY_CHECK.replace("{where}", if (marked) "红圈圈出的地方" else "屏幕上的某个位置（没能标出来）"), listOfNotNull(circled)))

    private val SKILL_HINTS = mapOf("kw" to "搜的词", "keyword" to "找什么", "place" to "地名", "city" to "城市名", "day" to "哪一天，照用户的原话",
        "name" to "名字", "app" to "App 名")

    /** 这一步能交给技能做的，写在当前屏幕后面。usable 是 Skills.usable 的结果。 */
    fun skillsText(usable: List<Pair<Map<String, Any?>, List<String>>>): String {
        val lines = usable.map { (s, names) ->
            val act = linkedMapOf<String, Any?>("action" to "skill", "id" to s["id"])
            for (n in names) act[n] = SKILL_HINTS[n] ?: n
            val desc = (s["desc"] as String?).takeUnless { it.isNullOrEmpty() } ?: (s["id"] as String)
            "- ${PyJson.dumps(act)}：$desc"
        }
        return "这个 App 里有现成的技能，下一步要做的正好是其中一件，就输出这一行（参数换成真的值）。" +
            "技能会自己做完、核对好，把结果写进「已经做过的步骤」，比一步步点快也稳：\n" + lines.joinToString("\n")
    }

    /**
     * 每一步的消息。history 是 [(动作 或 null, 说明)]；screen 只给截图或这一步读不到控件树时为 null；jpeg 是要给模型看的截图；
     * mode 决定系统提示里点哪里的规则（tree / tree+shot / shot）；note 加在当前屏幕后面；context 加在任务前面；skills 是这一步能交给技能做的。
     */
    fun build(goal: String, history: List<Pair<Map<String, Any?>?, String>>, screen: Screen?, jpeg: ByteArray?, mode: String,
              note: String? = null, context: String? = null, skills: List<Pair<Map<String, Any?>, List<String>>>? = null): List<Msg> {
        val done = doneLines(history).ifEmpty { "还没有做过任何步骤" }
        var now = when {
            screen != null -> "当前屏幕（App：${screen.package_}）${if (jpeg != null) "，截图见上" else ""}：\n${screen.describe()}"
            mode == "shot" -> "当前屏幕见截图。"
            else -> "当前屏幕见截图。这一步读不到控件列表，点的时候用 point 坐标。"
        }
        if (!note.isNullOrEmpty()) now += "\n（$note）"
        if (!skills.isNullOrEmpty()) now += "\n\n" + skillsText(skills)
        val head = if (!context.isNullOrEmpty()) "$context\n\n" else ""
        val text = "${head}任务：$goal\n\n已经做过的步骤：\n$done\n\n$now\n\n输出下一步的动作。"
        val shot = mode == "shot"
        val system = SYSTEM.replace("{target_actions}", if (shot) ACTIONS_SHOT else ACTIONS_TREE)
            .replace("{target_rule}", if (shot) TARGET_SHOT else TARGET_TREE)
        return listOf(Msg("system", system), Msg("user", text, listOfNotNull(jpeg)))
    }
}
