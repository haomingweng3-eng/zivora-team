// Run after npm run build, with Playwright on NODE_PATH and Chrome installed.
// Serve only built assets inside an isolated browser context. No real network calls.
const { chromium } = require('playwright')
const assert = require('node:assert/strict')
const path = require('node:path')
const dist = path.resolve(__dirname, '../../dist')

async function test() {
  const browser = await chromium.launch({ channel: 'chrome', headless: true })
  try {
    const page = await browser.newPage({ viewport: { width: 390, height: 844 } })
    page.setDefaultTimeout(5000)
    const txt = text => page.getByText(text, { exact: true }).first()
    const btn = name => page.getByRole('button', { name, exact: true })
    const sent = [], errors = [], turns = []
    let failedAudio = false
    const bot = {id:'bot-guide',name:'语音助手',thread_id:'thread-bot-guide',is_primary:true}
    page.on('pageerror',e=>errors.push(e.message))
    await page.addInitScript(()=>{
      localStorage.setItem('grokbot_cloud_url_v1',location.origin)
      window.stats = {opened:0,closed:0,trackStops:0,local:0,play:0,pause:0,nativeStops:0}
      window.androidBridge={}
      const methods = ['connection','consumeInbound','getStatus','dictateOnce','beginVoiceCall','endVoiceCall',
                       'stopSpeaking','stopListening','transcribeOffline','speakText']
      window.Capacitor={
        PluginHeaders:[{name:'MobileUseBridge',methods:methods.map(name=>({name,rtype:'promise'}))}],
        nativePromise:async(_,method)=>{
          if(method==='dictateOnce') return {ok:true,text:'今天的天气'}
          if(method==='beginVoiceCall') return {ok:true}
          if(method==='endVoiceCall') window.stats.nativeStops++
          if(method==='transcribeOffline')return {text:'离线识别'}
          if(method==='speakText'){window.stats.local++;return {ok:true}}
          return {}
        }
      }
      Object.defineProperty(navigator,'mediaDevices',{value:{getUserMedia:async()=>{
        window.stats.opened++
        const track={stop(){window.stats.trackStops++}}
        window.track=track
        return {getTracks:()=>[track],getAudioTracks:()=>[track]}
      }}})
      window.AudioContext=class {
        createMediaStreamSource(){return {connect(){}}}
        createScriptProcessor(){return window.proc={connect(){},disconnect(){}}}
        async resume(){}
        async close(){window.stats.closed++}
      }
      window.Audio=class {
        async play(){window.stats.play++}
        pause(){window.stats.pause++}
        removeAttribute(){}
        load(){}
      }
      window.say=()=>{
        for(let i=0;i<17;i++)window.proc.onaudioprocess({inputBuffer:{getChannelData:()=>new Float32Array(1024).fill(i<5?.1:0)}})
      }
    })
    await page.routeWebSocket(/.*/,ws=>ws.onMessage(()=>{}))
    await page.route('**/*',route=>{
      const req=route.request(),p=new URL(req.url()).pathname
      const json=data=>route.fulfill({json:data})
      if(p==='/')return route.fulfill({path:path.join(dist,'index.html')})
      if(p.startsWith('/assets/'))return route.fulfill({path:path.join(dist,'assets',path.basename(p))})
      if(p==='/api/bootstrap')return json({bots:[bot],threads:[],last_seq:0})
      if(p.endsWith('/messages')&&req.method()==='POST'){
        sent.push(req.postDataJSON().text)
        return json({mode:'started',run_id:'test'})
      }
      if(p.endsWith('/messages'))return json({messages:[{id:'x',role:'bot',bot_id:bot.id,content:'部分完成',
        meta:{computerSteps:[{id:'s1',label:'委派',status:'error',child_bot:'小助手',child_run_id:'run-child',
          child_outcome:'partial',child_steps:[{id:'c',label:'处理文档',status:'error'}],child_files:[{id:'f',name:'初稿.pdf'}]}]}}]})
      if(p.endsWith('/stt'))return route.fulfill({status:503})
      if(p.endsWith('/turn')){turns.push(req.postDataJSON().text);return json({status:'completed',steps:[],summary:'测试答复'})}
      if(p.endsWith('/tts'))return route.fulfill({status:failedAudio?503:200,body:'fake'})
      return json({})
    })
    await page.goto('http://127.0.0.1:18919/')
    await txt(bot.name).click()
    await btn('委派').click()
    await page.locator('summary').filter({hasText:'小助手'}).click()
    await txt('处理文档').waitFor()
    await txt('附件 · 初稿.pdf').waitFor()
    console.log('PASS P5 child status, steps and files')
    const input=page.locator('input[placeholder^="询问"]')
    await btn('语音输入').click()
    await page.waitForFunction(()=>document.querySelector('input[placeholder^="询问"]')?.value==='今天的天气')
    assert.equal(sent.length,0)
    await page.getByRole('switch').click()
    await btn('语音输入').click()
    await page.waitForFunction(()=>document.querySelector('input[placeholder^="询问"]')?.value==='今天的天气 今天的天气')
    assert.equal(sent.length,0)
    await input.fill('')
    await btn('语音输入').click()
    // The switch pins the cloud computer. Dictation still needs explicit submission.
    await page.waitForFunction(()=>document.querySelector('input[placeholder^="询问"]')?.value==='今天的天气')
    assert.equal(sent.length,0)
    await btn('发送').click()
    await btn('实时语音通话').waitFor()
    assert.deepEqual(sent,['今天的天气'])
    console.log('PASS P5 manual send and draft protection')
    await btn('实时语音通话').click()
    const opened = n=>page.waitForFunction(n=>stats.opened===n && !!window.proc?.onaudioprocess,n)
    const closed = n=>page.waitForFunction(n=>stats.closed===n && stats.trackStops===n,n)
    await opened(1)
    await page.evaluate(()=>window.say())
    await page.waitForFunction(()=>stats.play===1)
    await btn('静音').click()
    await closed(1)
    assert((await page.evaluate(()=>stats.pause))>0)
    await btn('静音').click()
    await opened(2)
    await btn('查看电脑').click()
    await closed(2)
    await btn('退出远控').click()
    await btn('挂断').waitFor()
    assert.equal(await page.evaluate(()=>stats.opened),2)
    await btn('静音').click()
    await opened(3)
    await page.evaluate(()=>dispatchEvent(new Event('phonework-audio-interrupted')))
    await closed(3)
    await btn('静音').click()
    await opened(4)
    await page.evaluate(()=>dispatchEvent(new Event('pagehide')))
    await closed(4)
    failedAudio=true
    await btn('静音').click()
    await opened(5)
    await page.evaluate(()=>window.say())
    await page.waitForFunction(()=>stats.local===1)
    await btn('挂断').click()
    await closed(5)
    assert.deepEqual(turns,['离线识别','离线识别'])
    assert.deepEqual(errors,[])
    console.log('PASS P5 voice fallback, mute, computer, interruption, background, hangup')
  } finally {
    await browser.close()
  }
}
test().catch(error => { console.error(error); process.exitCode = 1 })
