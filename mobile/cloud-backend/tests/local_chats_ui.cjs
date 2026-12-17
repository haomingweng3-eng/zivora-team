// Built WebView bundle with a simulated Android bridge and isolated networking.
const { chromium } = require('playwright')
const assert = require('node:assert/strict')
const path = require('node:path')
const dist = path.resolve(__dirname, '../../dist')

async function test() {
  const browser = await chromium.launch({channel:'chrome', headless:true})
  try {
    const page = await browser.newPage({viewport:{width:390,height:844}})
    page.setDefaultTimeout(12000)
    const errors = [], calls = [], requests = []
    let saved = '', connection = '', offline = false, accessibilityEnabled = true
    let stops = 0, pendingDispatch = null, nextOutcome = null
    page.on('pageerror', e => errors.push(e.message))
    await page.exposeFunction('nativeMock', async (method,opts) => {
      if (method==='connection') return {value:connection}
      if (method==='localChats') {
        if (opts.value!==undefined) saved=opts.value
        return {value:saved}
      }
      if (method==='getStatus') return {accessibilityEnabled, isRunningL2:false}
      if (method==='stopCurrentTask') { stops++; return {ok:true} }
      if (method==='dispatchText') {
        calls.push(opts)
        if (pendingDispatch) {
          const wait = pendingDispatch
          pendingDispatch = null
          return await wait
        }
        if (nextOutcome) {
          const res = nextOutcome
          nextOutcome = null
          return {command_id:opts.command_id, ...res}
        }
        return {command_id:opts.command_id, status:'succeeded',reason:'手机已执行'}
      }
      return {}
    })
    await page.addInitScript(() => {
      window.androidBridge={}
      window.Capacitor={
        PluginHeaders:[{name:'MobileUseBridge',methods:['connection','localChats','dispatchText','consumeInbound','getStatus','stopCurrentTask']
          .map(name=>({name,rtype:'promise'}))}],
        nativePromise:(_,method,opts)=>window.nativeMock(method,opts||{}),
      }
    })
    await page.routeWebSocket(/.*/,()=>{})
    await page.route('**/*',route=>{
      const req=route.request(), p=new URL(req.url()).pathname
      const json=data=>route.fulfill({json:data})
      if (p==='/') return route.fulfill({path:path.join(dist,'index.html')})
      if (p.startsWith('/assets/')) return route.fulfill({path:path.join(dist,'assets',path.basename(p))})
      if (p.startsWith('/api/')) requests.push(req.method()+' '+req.url()+' '+req.postData())
      if (offline) return route.abort()
      if (p==='/api/bootstrap') return json({threads:[],bots:[{id:'bot-guide',name:'云端助手',is_primary:true}],last_seq:0})
      if (p==='/api/threads') return json({thread:{id:'conv-live',title:'新对话',bot_id:'bot-guide'}})
      return json({messages:[],projects:[],artifacts:[]})
    })
    const btn=name=>page.getByRole('button',{name,exact:true})
    const txt=text=>page.getByText(text,{exact:true}).first()
    const local=page.getByPlaceholder('输入手机操作指令')
    await page.goto('http://127.0.0.1:18919/')
    await btn('新建对话').click()
    await local.waitFor()
    await txt('本机操作').waitFor()
    assert.ok(await btn('实时语音通话').isDisabled())
    await local.fill('打开计算器')
    await btn('发送').click()
    await txt('手机已执行').waitFor()
    assert.equal(calls.length,1)
    assert.ok(calls[0].forcePhone)
    assert.equal(calls[0].text,'打开计算器')
    await local.fill('在电脑上生成 Excel')
    await btn('发送').click()
    await page.getByRole('alert').filter({hasText:'此任务需要云端电脑'}).waitFor()
    assert.equal(calls.length,1)
    assert.equal(await local.inputValue(),'在电脑上生成 Excel')
    await btn('新对话').click()
    await txt('本机对话').waitFor()
    assert.equal(await txt('手机已执行').count(),0)
    await btn('返回').click()
    assert.deepEqual(requests,[])
    assert.equal(await page.evaluate(()=>JSON.stringify(localStorage).includes('打开计算器')),false)
    assert.equal(JSON.parse(saved).length,2)
    console.log('PASS unpaired creation, native command, cloud guard and second local chat')

    connection=JSON.stringify({host:'http://127.0.0.1:18919',token:'test'})
    await page.reload()
    await txt('云端助手').waitFor()
    await txt('打开计算器').click()
    await txt('手机已执行').waitFor()
    await local.fill('把亮度调低')
    await btn('发送').click()
    await page.getByText('手机已执行',{exact:true}).nth(1).waitFor()
    await btn('返回').click()
    await btn('对话选项').first().click()
    await btn('删除对话').click()
    await txt('打开计算器').waitFor({state:'hidden'})
    await btn('新建对话').click()
    await page.getByPlaceholder('询问 新对话').waitFor()
    assert.equal(JSON.parse(saved).length,1)
    assert.ok(!requests.some(x=>x.includes('local-') || x.includes('打开计算器') || x.includes('把亮度调低')))
    console.log('PASS restart, reconnect, device-only history, deletion and normal cloud creation')

    offline=true
    await page.getByLabel('新对话',{exact:true}).click()
    await local.waitFor()
    await txt('查一下手机电量').click()
    await txt('手机已执行').waitFor()
    assert.equal(calls.length,3)
    await local.fill('打开浏览器')
    await btn('发送').click()
    await page.getByText('手机已执行',{exact:true}).nth(1).waitFor()
    assert.equal(calls[3].text,'打开浏览器')
    await local.fill('用云端打开计算器')
    await btn('发送').click()
    await page.getByRole('alert').filter({hasText:'此任务需要云端电脑'}).waitFor()
    assert.equal(calls.length,4)

    // Verify send-before-execute: input clears & user bubble + live status appear BEFORE native dispatch finishes.
    await local.fill('')
    let releasePhone
    pendingDispatch = new Promise(resolve => { releasePhone = resolve })
    await local.fill('打开设置检查版本')
    await btn('发送').click()
    await txt('打开设置检查版本').waitFor()
    await txt('正在手机上执行…').waitFor()
    assert.equal(await local.inputValue(), '')
    await btn('停止').click()
    await page.waitForFunction(() => true)
    assert.equal(stops, 1)
    releasePhone({ command_id: 'delayed', status: 'succeeded', reason: '已打开设置' })
    await txt('已打开设置').waitFor()
    await txt('正在手机上执行…').waitFor({ state: 'hidden' })
    assert.equal(calls.length, 5)

    // Verify non-succeeded execution outcomes (e.g. handback/failed or unknown) still clear input & record honest receipt.
    nextOutcome = { status: 'failed', reason: '支付宝是金融类 App，按规矩我不替你打开' }
    await local.fill('打开支付宝')
    await btn('发送').click()
    await txt('打开支付宝').waitFor()
    await txt('支付宝是金融类 App，按规矩我不替你打开').waitFor()
    assert.equal(await local.inputValue(), '')

    nextOutcome = { status: 'unknown', reason: '复核没通过' }
    await local.fill('打开蓝牙页面')
    await btn('发送').click()
    await txt('打开蓝牙页面').waitFor()
    await txt('未确认执行结果：复核没通过').waitFor()
    assert.equal(await local.inputValue(), '')

    // Verify missing accessibility service keeps draft and does NOT dispatch.
    accessibilityEnabled = false
    page.once('dialog', d => d.dismiss())
    await local.fill('打开手电筒')
    await btn('发送').click()
    await page.getByRole('alert').filter({ hasText: '请先开启 Grok Bot 无障碍服务' }).waitFor()
    assert.equal(await local.inputValue(), '打开手电筒')
    assert.equal(calls.length, 7)

    assert.deepEqual(errors,[])
    console.log('PASS previously paired offline fallback, send-before-execute, honest outcomes and accessibility pre-check')
  } finally { await browser.close() }
}
test().catch(e=>{ console.error(e); process.exitCode=1 })
