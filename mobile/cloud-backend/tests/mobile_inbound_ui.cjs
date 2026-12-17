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
    const bot={id:'bot-guide',thread_id:'thread-bot-guide',name:'工作站',is_primary:true}
    const wsEvents=[], sent=[], uploads=[], read=[], errors=[]
    let phone
    page.on('pageerror',e=>errors.push(e.message))
    await page.addInitScript(()=>{
      localStorage.setItem('grokbot_cloud_url_v1',location.origin)
      localStorage.setItem('grokbot_cloud_token_v1','migrate-me')
      window.androidBridge={}
      window.inbox=[{kind:'share',text:'来自相册',files:[{uri:'content://test/img',type:'image/png',name:'image.png'}]}]
      window.Capacitor={
        PluginHeaders:[{name:'MobileUseBridge',methods:['connection','getStatus','consumeInbound','showSystemNotification'].map(name=>({name,rtype:'promise'}))}],
        convertFileSrc:uri=>location.origin+'/content/'+uri.split('/').at(-1),
        nativePromise:async (_,method,opts)=>{
          if(method==='connection'){
            if(opts.value) window.encrypted=opts.value
            return {value:window.encrypted || ''}
          }
          if(method==='consumeInbound')return window.inbox.shift() || {}
          if(method==='getStatus')return {appVersion:'2.7.0',accessibilityEnabled:false}
          if(method==='showSystemNotification')return {ok:opts.id!=='denied'}
          return {}
        }
      }
    })
    await page.routeWebSocket(/.*/,ws=>{phone=ws;ws.onMessage(data=>wsEvents.push(JSON.parse(data)))})
    await page.route('**/*',route=>{
      const req=route.request(), url=new URL(req.url()),p=url.pathname
      const json=data=>route.fulfill({json:data})
      if(p==='/')return route.fulfill({path:path.join(dist,'index.html')})
      if(p.startsWith('/assets/'))return route.fulfill({path:path.join(dist,'assets',path.basename(p))})
      if(p.startsWith('/content/'))return route.fulfill({body:'test mock file'})
      if(p==='/api/bootstrap')return json({last_seq:0,bots:[bot],threads:[]})
      if(p==='/api/uploads'){uploads.push(req.postDataBuffer().toString());return json({id:'file-'+uploads.length})}
      if(p.endsWith('/messages')){
        if(req.method()==='POST'){sent.push(req.postDataJSON());return json({run_id:'r1',mode:'started'})}
        return json({messages:url.searchParams.get('around_id')==='card'?[{
          id:'card',bot_id:bot.id,role:'bot',content:'定位到审批'}]:[]})
      }
      if(p.endsWith('/read'))read.push(p)
      return json({artifacts:[],projects:[]})
    })
    await page.goto('http://127.0.0.1:18919/')
    await txt('image.png').waitFor()
    assert.equal(await page.evaluate(()=>localStorage.getItem('grokbot_cloud_token_v1')),null)
    assert.equal(uploads.length,0)
    await page.getByPlaceholder('补充一句要求…').fill('识别图片')
    await btn('发送到云端').click()
    await txt('image.png').waitFor({state:'hidden'})
    assert.equal(sent[0].text,'识别图片')
    await page.evaluate(()=>{
      window.inbox.push({kind:'share',text:'汇总',files:[{uri:'content://test/pdf',type:'application/pdf',name:'doc.pdf'},
          {uri:'content://test/sheet',type:'application/vnd.ms-excel',name:'sheet.xls'}]})
      dispatchEvent(new Event('phonework-inbound'))
    })
    await txt('doc.pdf').waitFor()
    await txt('sheet.xls').waitFor()
    await btn('发送到云端').click()
    await txt('doc.pdf').waitFor({state:'hidden'})
    assert.deepEqual(sent[1].attachments,['file-2','file-3'])
    assert.equal(uploads.length,3)
    console.log('PASS Android bridge mock cold/warm shares, confirmation and legacy token migration')
    for(const id of ['denied','accepted'])phone.send(JSON.stringify({type:'notification',id,title:'提醒'}))
    await page.evaluate(()=>{
      window.inbox.push({kind:'notice',host:location.origin,id:'accepted',thread_id:'thread-bot-guide',bot_id:'bot-guide',target_message_id:'card'})
      dispatchEvent(new Event('phonework-inbound'))
    })
    await txt('定位到审批').waitFor()
    assert.deepEqual(read,['/api/notifications/accepted/read'])
    assert.deepEqual(wsEvents.filter(e=>e.type==='notification_ack').map(e=>e.id),['accepted'])
    assert.deepEqual(errors,[])
    console.log('PASS Android bridge mock ACK only after native success and tap to card')
  } finally {
    await browser.close()
  }
}
test().catch(error => { console.error(error); process.exitCode = 1 })
