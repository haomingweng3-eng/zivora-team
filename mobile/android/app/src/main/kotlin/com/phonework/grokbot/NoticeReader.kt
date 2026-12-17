package com.phonework.grokbot

import ai.onnxruntime.OnnxTensor
import ai.onnxruntime.OrtEnvironment
import ai.onnxruntime.OrtSession
import android.content.Context
import android.graphics.Bitmap
import android.graphics.ImageDecoder
import android.graphics.Rect
import android.net.Uri
import org.json.JSONArray
import java.nio.FloatBuffer
import kotlin.math.roundToInt

/** PP-OCRv5 mobile. Screen captures are upright, so use axis-aligned text lines. */
internal class NoticeReader(private val context: Context) {
    companion object {
        // Preview and model see the same pixels. Encoding a decoded bitmap drops EXIF and file names.
        fun forReview(context: Context, uri: Uri): String {
            val image = ImageDecoder.decodeBitmap(ImageDecoder.createSource(context.contentResolver,uri)) { decoder, info, _ ->
                decoder.allocator=ImageDecoder.ALLOCATOR_SOFTWARE
                val scale=1536.0/maxOf(info.size.width,info.size.height)
                if (scale<1) decoder.setTargetSize(maxOf(1,(info.size.width*scale).roundToInt()),maxOf(1,(info.size.height*scale).roundToInt()))
            }
            return try {
                val bytes=java.io.ByteArrayOutputStream()
                check(image.compress(Bitmap.CompressFormat.JPEG,92,bytes))
                "data:image/jpeg;base64," + android.util.Base64.encodeToString(bytes.toByteArray(),android.util.Base64.NO_WRAP)
            } finally { image.recycle() }
        }
    }
    private val env = OrtEnvironment.getEnvironment()
    private fun model(name: String) = OrtSession.SessionOptions().use { opts ->
        opts.setIntraOpNumThreads(2)
        context.assets.open("semantic/PP-OCRv5_mobile_$name.onnx").use { env.createSession(it.readBytes(), opts) }
    }

    private fun infer(net: OrtSession, bitmap: Bitmap, width: Int, height: Int, detect: Boolean): FloatBuffer {
        val image = Bitmap.createScaledBitmap(bitmap, width, height, true)
        val pixels = IntArray(width * height)
        image.getPixels(pixels, 0, width, 0, 0, width, height)
        if (image !== bitmap) image.recycle()
        val w = (width + 7) / 8 * 8
        val data = FloatArray(w * height * 3)
        val mean = if (detect) floatArrayOf(.485f,.456f,.406f) else floatArrayOf(.5f,.5f,.5f)
        val sd = if (detect) floatArrayOf(.229f,.224f,.225f) else mean
        for (c in 0..2) {
            val map = FloatArray(256) { (it / 255f - mean[c]) / sd[c] }
            for (y in 0 until height) for (x in 0 until width) {
                data[(c * height + y) * w + x] = map[(pixels[y * width + x] ushr (8 * c)) and 255]
            }
        }
        val shape = longArrayOf(1,3,height.toLong(),w.toLong())
        OnnxTensor.createTensor(env,FloatBuffer.wrap(data),shape).use { input ->
            net.run(mapOf("x" to input)).use { return (it[0] as OnnxTensor).floatBuffer }
        }
    }

    private fun regions(heat: FloatBuffer, w: Int, h: Int): List<Rect> {
        val a = FloatArray(w*h).also { heat.get(it) }
        val queue = IntArray(w*h)
        val result = mutableListOf<Rect>()
        for (seed in a.indices) {
            if (a[seed] <= .3f) continue
            var n=1; var sum=a[seed]; var head=0
            queue[0]=seed; a[seed]=0f
            var x0=w; var x1=0; var y0=h; var y1=0
            while (head<n) {
                val i=queue[head++]; val x=i%w; val y=i/w
                x0=minOf(x0,x); x1=maxOf(x1,x+1); y0=minOf(y0,y); y1=maxOf(y1,y+1)
                for (v in maxOf(0,y-1)..minOf(h-1,y+1)) for (u in maxOf(0,x-1)..minOf(w-1,x+1)) {
                    val k=v*w+u
                    if (a[k]>.3f) { queue[n++]=k; sum+=a[k]; a[k]=0f }
                }
            }
            val dx=x1-x0; val dy=y1-y0
            if (dx>=5 && dy>=3 && n>=10 && sum/n>.5f) result.add(Rect(x0,y0,x1,y1))
        }
        return result.sortedWith(compareBy({ it.centerY() },{ it.left })).take(100)
    }

    private fun recognize(net: OrtSession, line: Bitmap, dict: JSONArray): String {
        val width=(48f*line.width/line.height).roundToInt().coerceIn(8,1280)
        val scores=infer(net,line,width,48,false)
        val classes=dict.length()+2
        val row=FloatArray(classes)
        var last=0; var confidence=0f; var count=0
        val text=buildString {
            while (scores.remaining()>=classes) {
                scores.get(row)
                var best=0
                for (i in 1 until classes) if (row[i]>row[best]) best=i
                if (best!=0 && best!=last) {
                    append(if (best==classes-1) " " else dict.getString(best-1))
                    confidence+=row[best]; count++
                }
                last=best
            }
        }
        return if (count>0 && confidence/count>.6f) text.trim() else ""
    }

    fun read(uri: Uri): String {
        val image = ImageDecoder.decodeBitmap(ImageDecoder.createSource(context.contentResolver,uri)) { decoder, info, _ ->
            decoder.allocator=ImageDecoder.ALLOCATOR_SOFTWARE
            val scale=1920.0/maxOf(info.size.width,info.size.height)
            if (scale<1) decoder.setTargetSize(maxOf(1,(info.size.width*scale).roundToInt()),maxOf(1,(info.size.height*scale).roundToInt()))
        }
        return read(image)
    }

    fun read(image: Bitmap): String {
        val scale=960f/maxOf(image.width,image.height)
        val w=maxOf(1,(image.width*scale/32).roundToInt())*32
        val h=maxOf(1,(image.height*scale/32).roundToInt())*32
        val boxes=model("det").use { regions(infer(it,image,w,h,true),w,h) }
        val dict=context.assets.open("semantic/PP-OCRv5_mobile_rec.dict.json").bufferedReader().use { JSONArray(it.readText()) }
        val result=StringBuilder()
        model("rec").use { net ->
            var prior: Rect?=null
            for (box in boxes) {
                val expand=.67f*box.width()*box.height()/(box.width()+box.height())
                fun x(s:Float)=(s*image.width/w).roundToInt().coerceIn(0,image.width)
                fun y(s:Float)=(s*image.height/h).roundToInt().coerceIn(0,image.height)
                val l=x(box.left-expand); val r=x(box.right+expand)
                val t=y(box.top-expand); val b=y(box.bottom+expand)
                if (l>=r || t>=b) continue
                val crop=Bitmap.createBitmap(image,l,t,r-l,b-t)
                val line=recognize(net,crop,dict)
                if (crop!==image) crop.recycle()
                if (line.isBlank()) continue
                prior?.let { result.append(when {
                    box.centerY()-it.centerY()<it.height()/2 -> " "
                    box.top-it.bottom>it.height()*1.4 -> "\n\n"
                    else -> "\n"
                }) }
                result.append(line)
                prior=box
            }
        }
        image.recycle()
        return result.toString()
    }
}
