package com.phonework.grokbot

import android.app.Activity
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.webkit.*
import android.view.WindowInsets
import android.widget.FrameLayout
import android.widget.Toast
import org.json.JSONObject

/** Desktop renderer in an isolated WebView. Never expose Capacitor or native tools to remote HTML. */
class DesktopActivity : Activity() {
    companion object { internal var pendingChat:String?=null }
    private lateinit var page:WebView
    private var saving:String?=null
    private var failedLoads=0
    private var rendererGone=false
    private val retryPage=Runnable {
        if (!rendererGone && !isFinishing && !isDestroyed) page.reload()
    }
    private fun saveFile(uri:Uri){
        val id=uri.lastPathSegment ?: return
        if(!id.matches(Regex("up_[A-Za-z0-9_-]+"))||saving!=null)return
        saving=id
        val name=uri.getQueryParameter("name")?.substringAfterLast('/')?.take(160)?:"Zivora"
        startActivityForResult(Intent(Intent.ACTION_CREATE_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
            .setType("application/octet-stream").putExtra(Intent.EXTRA_TITLE,name),43)
    }
    private var assistChat:String?=null
    private fun selectAssistChat() {
        val id=assistChat?.takeIf { it.matches(Regex("ses_[a-zA-Z0-9_-]{1,128}")) } ?: return
        val origin=ZivoraLink(applicationContext).renderer()?.first ?: return
        if(page.url?.startsWith(origin+"/grok/")!=true)return
        assistChat=null
        page.evaluateJavascript("""
          (() => {
            const id=${JSONObject.quote(id)};
            let tries=0;
            const select=async()=>{
              if(window.orcaRenderer?.openTaskChat){
                try{if(await window.orcaRenderer.openTaskChat(id))return}catch{}
              }
              const el=document.querySelector('[data-agent-id="'+CSS.escape(id)+'"]');
              if(el){el.click();return}
              if(++tries<36)setTimeout(select,250);
            };
            select();
          })()
        """,null)
    }
    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        assistChat=ReminderJob.target(this, intent)
        if(assistChat!=null && ::page.isInitialized) selectAssistChat()
    }
    private var picker:ValueCallback<Array<Uri>>?=null
    override fun onCreate(state:Bundle?) {
        super.onCreate(state)
        if(state==null)assistChat=ReminderJob.target(this, intent)
        val session=ZivoraLink(applicationContext).renderer()
        if(session==null){finish();return}
        val (origin,token,installation)=session
        page=WebView(this)
        page.setBackgroundColor(0xff121212.toInt())
        window.setDecorFitsSystemWindows(false)
        val frame = FrameLayout(this).apply {
            setBackgroundColor(0xff121212.toInt())
            addView(page)
            setOnApplyWindowInsetsListener { view, insets ->
                val safe = insets.getInsets(WindowInsets.Type.systemBars() or
                    WindowInsets.Type.displayCutout() or WindowInsets.Type.ime())
                view.setPadding(safe.left, safe.top, safe.right, safe.bottom)
                WindowInsets.CONSUMED
            }
        }
        setContentView(frame)
        frame.requestApplyInsets()
        page.settings.apply {
            javaScriptEnabled=true
            domStorageEnabled=true
            allowFileAccess=false
            allowContentAccess=false
            mixedContentMode=WebSettings.MIXED_CONTENT_NEVER_ALLOW
        }
        page.webChromeClient=object:WebChromeClient(){
            override fun onShowFileChooser(view:WebView, callback:ValueCallback<Array<Uri>>, params:FileChooserParams):Boolean{
                picker?.onReceiveValue(null)
                picker=callback
                val pick=Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
                    .setType("*/*").putExtra(Intent.EXTRA_ALLOW_MULTIPLE,true)
                startActivityForResult(pick,42)
                return true
            }
        }
        page.webViewClient=object:WebViewClient(){
            override fun shouldOverrideUrlLoading(view:WebView, request:WebResourceRequest):Boolean {
                val u=request.url
                if(!request.isForMainFrame)return false
                if(u.toString().startsWith(origin+"/grok/"))return false
                if(u.scheme=="zivora-phone" && u.host=="reminder-settings") {
                    if(request.hasGesture() && view.url?.startsWith(origin+"/grok/")==true)
                        runCatching { startActivity(ReminderJob.settings(this@DesktopActivity)) }
                    return true
                }
                if(u.scheme=="zivora-phone" && u.host=="save")saveFile(u)
                else if(u.scheme=="zivora-phone"){
                    pendingChat=u.getQueryParameter("chat")?.takeIf{it.matches(Regex("[a-zA-Z0-9_-]{1,128}"))}
                    finish()
                }
                else if(request.hasGesture()&&u.scheme=="https"&&u.host!=Uri.parse(origin).host)
                    runCatching{startActivity(Intent(Intent.ACTION_VIEW,u))}
                return true
            }
            override fun onPageCommitVisible(view:WebView,url:String) {
                if(url.startsWith(origin+"/grok/")){
                    reminderStatus()
                    failedLoads=0
                    selectAssistChat()
                    view.removeCallbacks(retryPage)
                }
            }
            override fun onReceivedError(view:WebView,request:WebResourceRequest,error:WebResourceError){
                if(!request.isForMainFrame || rendererGone)return
                val transient=error.errorCode in setOf(ERROR_CONNECT,ERROR_HOST_LOOKUP,ERROR_TIMEOUT,ERROR_IO)
                val delay=listOf(600L,1500L,3500L,6500L).getOrNull(failedLoads)
                view.removeCallbacks(retryPage)
                if(transient && delay!=null && request.method=="GET" && request.url.toString().startsWith(origin+"/grok/")){
                    failedLoads++
                    view.postDelayed(retryPage,delay)
                    return
                }
                Toast.makeText(this@DesktopActivity,"暂时连不上电脑，请检查电脑服务和网络。",Toast.LENGTH_LONG).show()
                finish()
            }
            override fun onRenderProcessGone(view:WebView,detail:RenderProcessGoneDetail):Boolean {
                rendererGone=true
                view.removeCallbacks(retryPage)
                (view.parent as? android.view.ViewGroup)?.removeView(view)
                view.destroy()
                // MainActivity owns the Capacitor bridge and restores the linked conversation.
                // Recreating both activities creates duplicate live desktop WebViews.
                if(!isFinishing && !isDestroyed)finish()
                return true
            }
        }
        // Bootstrap only this tab. No bearer in a URL or in the external browser.
        val script="""<script>
            sessionStorage.setItem('orca.next.token',${JSONObject.quote(token)});
            sessionStorage.setItem('zivora.nativeInsets','1');
            sessionStorage.setItem('zivora.handset',${JSONObject.quote(installation)});
            location.replace('/grok/');
        </script>"""
        page.loadDataWithBaseURL(origin+"/",script,"text/html","UTF-8",null)
    }
    override fun onActivityResult(request:Int,result:Int,data:Intent?){
        super.onActivityResult(request,result,data)
        if(request==43){
            val id=saving
            saving=null
            val uri=data?.data
            if(result==RESULT_OK && id!=null && uri!=null)Thread {
                val message=runCatching{
                    ZivoraLink(applicationContext).saveVerified(id,uri)
                    "已保存并核对文件"
                }.getOrElse{"下载失败，请重试"}
                runOnUiThread{ Toast.makeText(this,message,Toast.LENGTH_LONG).show() }
            }.start()
        }
        if(request==42){
            val clip=data?.clipData
            val files=if(result!=RESULT_OK)null else if(clip!=null)
                Array(clip.itemCount){clip.getItemAt(it).uri} else data?.data?.let{arrayOf(it)}
            picker?.onReceiveValue(files)
            picker=null
        }
    }
    @Deprecated("WebView navigation")
    override fun onBackPressed(){
        if(page.canGoBack()&&page.url?.contains("/grok/") == true && page.url?.endsWith("/grok/")==false)page.goBack()
        else moveTaskToBack(true)
    }
    private fun reminderStatus() {
        if (!::page.isInitialized || rendererGone) return
        val origin=ZivoraLink(applicationContext).renderer()?.first ?: return
        if (page.url?.startsWith(origin+"/grok/")==true)
            page.evaluateJavascript("window.zivoraReminders="+ReminderJob.enabled(this), null)
    }
    override fun onResume() {
        super.onResume()
        reminderStatus()
        ReminderJob.refresh(this)
    }
    override fun onPause() {
        ReminderJob.refresh(this)
        super.onPause()
    }
    override fun onDestroy(){
        picker?.onReceiveValue(null)
        if(::page.isInitialized && !rendererGone){page.removeCallbacks(retryPage);page.destroy()}
        super.onDestroy()
    }
}
