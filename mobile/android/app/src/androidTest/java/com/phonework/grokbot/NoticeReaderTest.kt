package com.phonework.grokbot

import android.graphics.*
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Test
import org.junit.Assert.assertTrue

class NoticeReaderTest {
    @Test fun readSchedule() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext
        val image = Bitmap.createBitmap(1080,1920,Bitmap.Config.ARGB_8888)
        val canvas = Canvas(image)
        canvas.drawColor(Color.WHITE)
        val pen = Paint(Paint.ANTI_ALIAS_FLAG).apply { textSize=48f;color=Color.BLACK }
        listOf("本周考试通知","周五下午四点考英语","地点改到教学楼三楼").forEachIndexed { i,text ->
            canvas.drawText(text,84f,380f+100*i,pen)
        }
        val text=NoticeReader(app).read(image)
        android.util.Log.i("NoticeReaderTest",text)
        assertTrue(text,text.contains("周五") && text.contains("四点") && text.contains("英语") && text.contains("三楼"))
    }
}
