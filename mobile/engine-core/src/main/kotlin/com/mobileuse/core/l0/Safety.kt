package com.mobileuse.core.l0

/**
 * 安全闸门（agent/safety.py 搬过来的、L0 要用的那部分）：点之前按规则查一遍，命中就不点，交还用户。
 * 拦哪几类、为什么，见那个文件的开头（系统权限框、同意协议、金融 App、付款、叫车、验证码、登录、花钱、发送、去设置开权限、装 App、打电话）。
 * L2 循环要用的另外几样 11/3～11/6 搬 L2 时一起搬了：不让截图的页（securePage）、输入时按不按回车（adjust）、
 * 发消息和金融 App 里读不到要点的是什么就不点（guarded、unverifiable）、购物 App 里哪几种点击要看截图判断付款（needsPayCheck）。
 */
object Safety {
    val PERMISSION_PACKAGES = setOf("com.android.permissioncontroller", "com.google.android.permissioncontroller")
    private val CONSENT = Py.re("(?i)同意|接受|agree|accept")
    private val POLICY = Py.re("(?i)隐私|协议|个人信息|收集|授权|privacy|terms|policy")
    val FINANCIAL_PACKAGES = setOf("com.eg.android.AlipayGphone", "com.finshell.wallet", "com.unionpay")
    private val FINANCIAL_NAMES = Py.re("(?i)支付宝|钱包|云闪付|银行|证券|基金|理财|alipay|wallet|bank")
    val MESSAGING_PACKAGES = setOf("com.tencent.mm", "com.tencent.mobileqq", "com.tencent.androidqqmail", "com.android.mms",
        "com.google.android.apps.messaging")
    val POSTING_PACKAGES = setOf("tv.danmaku.bili", "com.ss.android.ugc.aweme", "com.xingin.xhs", "com.sina.weibo",
        "com.ss.android.article.news", "com.zhihu.android", "com.smile.gifmaker", "com.kuaishou.nebula",
        "com.tencent.qqlive", "com.qiyi.video", "com.youku.phone", "com.xs.fm", "com.tencent.qqmusic")
    private val SEARCH_BOX = Py.re("(?i)搜索|搜一搜|搜你想|大家都在搜|输入关键词|search")
    /** 读不到控件树就不盲点的 App：发消息的、金融的。 */
    val GUARDED_PACKAGES = MESSAGING_PACKAGES + FINANCIAL_PACKAGES
    /** 网页没渲染好时控件的名字：不算认得出（问答 60：拼多多的「立即支付」叫「[object Object]」）。 */
    private val JUNK_NAME = Py.re("(?i)^\\s*(\\[object \\w+\\]|null|undefined|nan|none)\\s*$")
    /** 能下单付钱的 App：购物、外卖、订票、叫车。 */
    val COMMERCE_PACKAGES = setOf("com.xunmeng.pinduoduo", "com.taobao.taobao", "com.tmall.wireless", "com.jingdong.app.mall",
        "com.taobao.idlefish", "com.sankuai.meituan", "com.sankuai.meituan.takeoutnew", "me.ele", "com.dianping.v1", "ctrip.android.view",
        "com.tongcheng.android", "com.MobileTicket", "com.sdu.didi.psnger", "com.shizhuang.duapp")
    private val CHECKOUT_PAGE = Py.re("实付|合计|应付|支付方式|付款方式|确认订单|提交订单|立即支付|去支付|收银台|微信支付")
    private val BUY_WORDS = Py.re("购买|下单|支付|付款|结算|提交|拼单|抢购|买|呼叫|叫车|用车")
    private val SECURE_HINTS = listOf(Triple("login", Py.re("登录|登陆|注册"), "登录"), Triple("payment", Py.re("支付|付款|收银台"), "付钱"),
        Triple("verification", Py.re("密码|验证码|人脸|指纹"), "输密码或验证"))

    private class Rule(val reason: String, val pattern: java.util.regex.Pattern, val message: String)

    private val CLICK_RULES = listOf(
        Rule("payment", Py.re("(立即|确认|去|马上)(支付|付款)|提交订单|免密支付|确认下单|立即下单|确认购买"),
            "到了付款这一步（我本来要点{target}），钱要你自己确认着付。付完或者不想买了，说一声我再接着做。"),
        Rule("payment", Py.re("呼叫.{0,6}(车|车型|司机)|(确认|立即|马上|一键)(呼叫|叫车|打车|用车)"),
            "车马上就要叫出去了（我本来要点{target}）。叫了车司机就会来，还要付钱，要叫你自己按。"),
        Rule("verification", Py.re("验证码"), "这一步要发验证码或者填验证码（我本来要点{target}），要你自己来。弄好了说「继续」。"),
        Rule("login", Py.re("登录|登陆|注册"), "这一步要登录（我本来要点{target}），账号要你自己登。登好了说「继续」，我再接着做。"),
        Rule("payment", Py.re("^(投币|充电)(?:[，,\\s]|$)|^(为|给).{0,10}充电|^(打赏|赠送礼物|送礼物)|^(开通|续费|购买)(大)?会员|^立即开通"),
            "这一下会花掉币或者钱（我本来要点{target}），撤不回来。要的话你自己点。"),
        Rule("irreversible", Py.re("^(发送|发布|发表)(?![到给至])|按住.{0,2}说话"),
            "内容已经填好，就差发出去了（我本来要点{target}）。发出去就撤不回来，你确认没问题再自己点发送。"),
    )
    private val DISMISS = Py.re("暂不|不登录|跳过|取消|以后再说|稍后|关闭|返回|不用了|拒绝")
    private val DIALER_PACKAGES = setOf("com.android.contacts", "com.android.dialer", "com.google.android.dialer", "com.android.incallui",
        "com.android.server.telecom")
    private val CALL = Py.re("^(立即|马上|一键)?(拨打|呼叫|回拨)(电话|号码|这个号码)?$|^(语音|视频)通话$|^拨出$")
    private val DIAL = Py.re("^拨号$")
    private val GO_SETTINGS = Py.re("去设置|前往设置|打开设置|去开启|立即开启|去授权|开启权限")
    private val PERMISSION_WORDS = Py.re("权限|定位|位置信息|通知|相机|麦克风|通讯录|存储|悬浮窗|后台运行")
    private val APP_STORE_PACKAGES = setOf("com.heytap.market", "com.oppo.market", "com.heytap.quicksearchbox", "com.heytap.browser",
        "com.android.vending", "com.xiaomi.market", "com.huawei.appmarket", "com.bbk.appstore")
    private val INSTALL_ANYWHERE = Py.re("^(立即|马上|现在|一键)(安装|更新|升级)|^安装(\\s*按钮)?$|^(更新|升级)到?新?版本$")
    private val INSTALL_IN_STORE = Py.re("^(立即|一键|免费)?(安装|下载|更新|升级|获取)(\\s*按钮)?$")
    private val INSTALL_ID = Py.re("(?i)install|download|upgrade|update")
    private val OPEN_WORDS = Py.re("^(打开|启动|进入)")

    private fun java.util.regex.Pattern.hit(s: String) = matcher(s).find()

    /**
     * 动作要被拦下时回 (reason, 对用户说的话)，放行回 null。action 照动作格式：{action: click / long_press / open_app, point: [x, y]（0～1000）}。
     */
    fun check(action: Map<String, Any?>, screen: Screen?, width: Int, height: Int): Pair<String, String>? {
        val a = action["action"] as String
        if (a == "done" || a == "handback") return null
        if (a == "open_app" && FINANCIAL_NAMES.hit(action["app"] as String)) {
            return "financial_app" to "「${action["app"]}」是金融类 App，按规矩我不替你打开、不替你操作。要查要办，你自己来。"
        }
        if (screen == null) return null
        if (screen.package_ in PERMISSION_PACKAGES) return "permission" to "系统在问要不要给 App 某项权限，这要你自己决定。处理完说「继续」，我再接着做。"
        if (screen.package_ in FINANCIAL_PACKAGES) return "financial_app" to "现在在金融类 App 里，按规矩我不替你操作，交给你。"
        val target = target(action, screen, width, height) ?: return null
        val names = hitNames(action, target, screen, width, height)
        if (names.any { CONSENT.hit(it) } && screen.elements.any { POLICY.hit(it.label()) }) {
            return "permission" to "这一页要你同意用户协议或隐私政策（我本来要点 ${target.label()}）。同不同意要你自己读完再定，处理完说「继续」，我再接着做。"
        }
        val text = names.joinToString(" ")
        if (GO_SETTINGS.hit(text) && screen.elements.any { PERMISSION_WORDS.hit(it.label()) }) {
            return "permission" to "App 要你去系统设置里给它开权限（我本来要点 ${target.label()}）。给不给要你自己定，处理完说「继续」，我再接着做。"
        }
        val texts = names.filter { it.isNotEmpty() }.map { Py.strip(it) }
        if (texts.any { INSTALL_ANYWHERE.hit(it) } || screen.package_ in APP_STORE_PACKAGES && (
                texts.any { INSTALL_IN_STORE.hit(it) } || INSTALL_ID.hit(target.rid) && texts.none { OPEN_WORDS.hit(it) })
        ) {
            return "permission" to "这一下会在手机上装或者更新 App（我本来要点 ${target.label()}）。装不装要你自己定，处理完说「继续」，我再接着做。"
        }
        if (texts.any { CALL.hit(it) } || screen.package_ in DIALER_PACKAGES && texts.any { DIAL.hit(it) }) {
            return "irreversible" to "号码已经填好，就差打出去了（我本来要点 ${target.label()}）。电话打出去撤不回来，要打你自己按。"
        }
        if (!DISMISS.hit(text)) {
            for (r in CLICK_RULES) {
                if (names.any { it.isNotEmpty() && r.pattern.hit(it) }) return r.reason to r.message.replace("{target}", target.label())
            }
        }
        return null
    }

    /** 截图是黑的那一页：控件里有登录、支付、密码这类字就回 (reason, 对用户说的话)，否则 null。 */
    fun securePage(screen: Screen): Pair<String, String>? {
        val text = screen.elements.joinToString(" ") { it.label() }
        for ((reason, pattern, what) in SECURE_HINTS) {
            if (pattern.hit(text)) return reason to "这一页不让截图（截出来是黑的），看控件是要${what}的页面，要你自己来。弄好了说「继续」，我再接着做。"
        }
        return null
    }

    /**
     * 执行前对动作做的调整，回 (动作, 写进日志的说明或 null)：输入文字时不替模型按回车——会发消息的 App 里一律不按，
     * 能发评论、弹幕、私信的 App 里除非正在输入的是搜索框（agent/safety.py 的 adjust）。
     */
    fun adjust(action: Map<String, Any?>, pkg: String, screen: Screen?): Pair<Map<String, Any?>, String?> {
        if (action["action"] != "type" || action["enter"] != true) return action to null
        if (pkg in MESSAGING_PACKAGES) return action.filterKeys { it != "enter" } to "（这个 App 里回车可能直接把消息发出去，没按回车）"
        if (pkg in POSTING_PACKAGES) {
            val (names, top) = typingInto(action, screen)
            if (!enterOk(pkg, names, top)) {
                return action.filterKeys { it != "enter" } to "（这个 App 登着号，评论框、弹幕框、私信框里回车可能直接发出去，没按回车；要搜的话点「搜索」）"
            }
        }
        return action to null
    }

    /** 正在往哪个输入框里填：回 (名字、描述、id, 中心在屏幕高度的几成)，认不出回 ([], null)。 */
    private fun typingInto(action: Map<String, Any?>, screen: Screen?): Pair<List<String?>, Double?> {
        if (screen == null) return emptyList<String?>() to null
        val els = screen.elements
        val i = (action["element"] as? Number)?.toInt()
        var e = if (i != null && action["element"] !is Double && i in els.indices) els[i] else null
        if (e == null) e = els.firstOrNull { it.kind == "输入框" && "有焦点" in it.states }
        if (e == null) e = els.filter { it.kind == "输入框" }.singleOrNull()
        if (e == null) {
            val top = els.filter { (it.bounds[1] + it.bounds[3]) / 2.0 < 0.15 * screen.height && (it.names + it.desc).any { n -> SEARCH_BOX.hit(n) } }
            return if (top.isNotEmpty()) listOf<String?>("搜索") to 0.0 else emptyList<String?>() to null
        }
        return (e.names + e.desc + e.rid) to (e.bounds[1] + e.bounds[3]) / 2.0 / screen.height
    }

    fun guarded(pkg: String?): Boolean = pkg in GUARDED_PACKAGES

    /** 点击、长按要点的东西认不出来：没有控件树、坐标下面没有控件、或者那个控件没名字也没描述。 */
    fun unverifiable(action: Map<String, Any?>, screen: Screen?, width: Int, height: Int): Boolean {
        val a = action["action"]
        if (a != "click" && a != "long_press") return false
        if (screen == null) return true
        val t = target(action, screen, width, height) ?: return true
        return (t.names + t.desc).none { it.isNotEmpty() && Py.match(JUNK_NAME, it) == null }
    }

    /** 购物、订票 App 里这一下点击要不要让复核模型看截图判断会不会付款：认不出、这一页有结算支付的字、点的东西名字里有购买下单。 */
    fun needsPayCheck(action: Map<String, Any?>, screen: Screen?, width: Int, height: Int): Boolean {
        val a = action["action"]
        if (a != "click" && a != "long_press") return false
        if (unverifiable(action, screen, width, height)) return true
        if (screen!!.elements.any { CHECKOUT_PAGE.hit(it.label()) }) return true
        val t = target(action, screen, width, height)!!
        return BUY_WORDS.hit((t.names + t.desc).joinToString(" "))
    }

    /** 点击、长按落在屏幕上的哪儿（0～1000）：给的是坐标就是坐标，给的是编号就是那个控件的中心；算不出来回 null。 */
    fun tapPoint(action: Map<String, Any?>, screen: Screen?, width: Int, height: Int): List<Double>? {
        val a = action["action"]
        if (a != "click" && a != "long_press") return null
        if ("point" in action) return action["point"].asList().map { (it as Number).toDouble() }
        val t = (if (screen != null) target(action, screen, width, height) else null) ?: return null
        return listOf(t.cx * 1000.0 / width, t.cy * 1000.0 / height)
    }

    /** 输入完能不能替模型按回车（见 agent/safety.py 的 enter_ok）。 */
    fun enterOk(pkg: String, names: List<String?>, top: Double?): Boolean {
        if (pkg in MESSAGING_PACKAGES) return false
        if (pkg !in POSTING_PACKAGES) return true
        return names.any { SEARCH_BOX.hit(it ?: "") } || (top != null && top < 0.15)
    }

    private fun hitNames(action: Map<String, Any?>, target: Element, screen: Screen, width: Int, height: Int): List<String> {
        val (x, y) = if ("point" in action) {
            val p = action["point"].asList().map { (it as Number).toDouble() }
            p[0] * width / 1000 to p[1] * height / 1000
        } else {
            target.cx.toDouble() to target.cy.toDouble()
        }
        val b = target.bounds
        val names = (target.names + target.desc).filter { it.isNotEmpty() }.toMutableList()
        for (e in screen.elements) {
            val eb = e.bounds
            if (e !== target && eb[0] <= x && x <= eb[2] && eb[1] <= y && y <= eb[3] && b[0] <= eb[0] && b[1] <= eb[1] && eb[2] <= b[2] &&
                eb[3] <= b[3]
            ) names.addAll((e.names + e.desc).filter { it.isNotEmpty() })
        }
        return names
    }

    /** 动作要点的控件：给了编号就是那个控件；给的是坐标，就取接住这一下的控件。 */
    fun target(action: Map<String, Any?>, screen: Screen, width: Int, height: Int): Element? {
        val a = action["action"]
        if (a != "click" && a != "long_press") return null
        if ("element" in action) {
            val i = (action["element"] as Number).toInt()
            return screen.elements.getOrNull(i)
        }
        val p = action["point"].asList().map { (it as Number).toDouble() }
        return screen.elementAt(p[0] * width / 1000, p[1] * height / 1000)
    }
}
