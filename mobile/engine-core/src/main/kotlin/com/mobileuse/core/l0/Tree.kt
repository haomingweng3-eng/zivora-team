package com.mobileuse.core.l0

import org.xml.sax.Attributes
import org.xml.sax.InputSource
import org.xml.sax.helpers.DefaultHandler
import java.io.StringReader
import javax.xml.parsers.SAXParserFactory

/**
 * 控件树的 XML（V0 的 dump，写法和 uiautomator dump 一样）读成一棵树。agent/selector.py 的 parse、agent/screen.py 的 Screen 都从这里拿。
 * 用 SAX 一边读一边建，不递归（网页的控件树能嵌八百多层）。同一份 XML 读过的存着（技能里同一份树要找好几次）。
 */
class XNode(val attrs: Map<String, String>, val parent: XNode?) {
    val children = mutableListOf<XNode>()
    fun get(k: String): String = attrs[k] ?: ""
}

object Tree {
    /** XML 1.0 不允许的字符（控件文字里偶尔夹着控制字符），读之前删掉。和 agent/screen.py 的 _BAD_XML_CHARS 一样。 */
    private fun clean(xml: String): String {
        val end = xml.lastIndexOf('>')
        val s = if (end >= 0) xml.substring(0, end + 1) else xml
        val out = StringBuilder(s.length)
        var i = 0
        while (i < s.length) {
            val c = s[i]
            val ok = c == '\t' || c == '\n' || c == '\r' || c in ' '..'퟿' || c in '\ue000'..'�' ||
                (Character.isHighSurrogate(c) && i + 1 < s.length && Character.isLowSurrogate(s[i + 1]))
            if (ok) {
                out.append(c)
                if (Character.isHighSurrogate(c)) {
                    out.append(s[i + 1])
                    i++
                }
            }
            i++
        }
        return out.toString()
    }

    private val factory: SAXParserFactory = SAXParserFactory.newInstance()
    private var lastXml: String? = null
    private var lastRoot: XNode? = null

    /** 读出根（hierarchy）；它的孩子是一个个 node。 */
    @Synchronized
    fun root(xml: String): XNode {
        if (xml === lastXml) return lastRoot!!
        val top = XNode(emptyMap(), null)
        var cur: XNode? = null
        val handler = object : DefaultHandler() {
            override fun startElement(uri: String?, localName: String?, qName: String, a: Attributes) {
                if (cur == null) {
                    cur = top
                    return
                }
                val m = HashMap<String, String>(a.length * 2)
                for (i in 0 until a.length) m[a.getQName(i)] = a.getValue(i)
                val n = XNode(m, cur)
                cur!!.children.add(n)
                cur = n
            }

            override fun endElement(uri: String?, localName: String?, qName: String) {
                cur = cur?.parent
            }
        }
        factory.newSAXParser().parse(InputSource(StringReader(clean(xml))), handler)
        lastXml = xml
        lastRoot = top
        return top
    }
}
