package com.mobileuse.core.l2

/**
 * 循环要对截图做的几件事（agent/device.py、agent/prompts.py 里用 PIL 做的）：手机上用安卓的 Bitmap 做（app 里的 AndroidImages），
 * 电脑上的测试用 java.awt 做。截图一律是 JPEG（V0 截的、缩到长边 1024）。
 */
interface Images {
    /** 截图几乎全黑（这一页不让截图）：缩到八分之一、转灰度，亮度低于 16 的像素占到 ratio 以上。 */
    fun isBlack(jpeg: ByteArray, ratio: Double = 0.95): Boolean

    /** 两张截图之间变了多少：缩到八分之一、转灰度后，亮度差超过 16 的像素占多少（0～1）；大小不一样回 1。 */
    fun changeRatio(a: ByteArray, b: ByteArray): Double

    /** 在 (x, y)（0～1000）画一个红圈（半径是宽的 5%），回 JPEG：问会不会付款时标出要点的地方。 */
    fun circle(jpeg: ByteArray, x: Double, y: Double): ByteArray

    /** 缩到长边 maxSide、按 quality 重新压成 JPEG（日志里存的截图：720、60）。 */
    fun shrink(jpeg: ByteArray, maxSide: Int, quality: Int): ByteArray
}
