package com.mobileuse.v0

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import com.mobileuse.core.l2.Images
import java.io.ByteArrayOutputStream

/**
 * L2 循环要对截图做的几件事（core 的 Images），手机上用 Bitmap 做。电脑上是 PIL（agent/device.py 的 change_ratio、is_black，
 * agent/prompts.py 画红圈）：缩到八分之一、转灰度（PIL 的 L：0.299R + 0.587G + 0.114B）、数亮度差超过 16 的像素。
 * 缩小的算法和 PIL 不完全一样（这里是双线性），门槛（0.3%、15%、95%）都很粗，差一点不影响判断。
 */
class AndroidImages : Images {
    private fun decode(jpeg: ByteArray): Bitmap = BitmapFactory.decodeByteArray(jpeg, 0, jpeg.size)
        ?: throw IllegalArgumentException("截图读不了")

    /** 缩到八分之一、转灰度，回每个像素的亮度。 */
    private fun gray(jpeg: ByteArray): Triple<Int, Int, IntArray> {
        val b = decode(jpeg)
        val w = maxOf(1, b.width / 8)
        val h = maxOf(1, b.height / 8)
        val s = Bitmap.createScaledBitmap(b, w, h, true)
        val px = IntArray(w * h)
        s.getPixels(px, 0, w, 0, 0, w, h)
        if (s !== b) s.recycle()
        b.recycle()
        for (i in px.indices) {
            val c = px[i]
            px[i] = (Color.red(c) * 299 + Color.green(c) * 587 + Color.blue(c) * 114) / 1000
        }
        return Triple(w, h, px)
    }

    override fun isBlack(jpeg: ByteArray, ratio: Double): Boolean {
        val (_, _, px) = gray(jpeg)
        return px.count { it < 16 } >= ratio * px.size
    }

    override fun changeRatio(a: ByteArray, b: ByteArray): Double {
        if (a.contentEquals(b)) return 0.0
        val (w1, h1, p1) = gray(a)
        val (w2, h2, p2) = gray(b)
        if (w1 != w2 || h1 != h2) return 1.0
        var n = 0
        for (i in p1.indices) if (Math.abs(p1[i] - p2[i]) >= 16) n++
        return n.toDouble() / p1.size
    }

    override fun circle(jpeg: ByteArray, x: Double, y: Double): ByteArray {
        val src = decode(jpeg)
        val b = src.copy(Bitmap.Config.ARGB_8888, true)
        src.recycle()
        val cx = (x * b.width / 1000).toFloat()
        val cy = (y * b.height / 1000).toFloat()
        val r = (b.width * 0.05).toFloat()
        val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.RED
            style = Paint.Style.STROKE
            strokeWidth = maxOf(6, b.width / 80).toFloat()
        }
        Canvas(b).drawOval(cx - r, cy - r, cx + r, cy + r, paint)
        return jpeg(b, 90).also { b.recycle() }
    }

    override fun shrink(jpeg: ByteArray, maxSide: Int, quality: Int): ByteArray {
        val b = decode(jpeg)
        val side = maxOf(b.width, b.height)
        val s = if (side > maxSide) Bitmap.createScaledBitmap(b, b.width * maxSide / side, b.height * maxSide / side, true) else b
        return jpeg(s, quality).also {
            if (s !== b) s.recycle()
            b.recycle()
        }
    }

    private fun jpeg(b: Bitmap, quality: Int): ByteArray {
        val out = ByteArrayOutputStream(1 shl 16)
        b.compress(Bitmap.CompressFormat.JPEG, quality, out)
        return out.toByteArray()
    }
}
