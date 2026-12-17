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
    const a = 'http://127.0.0.1:18919', b = 'http://127.0.0.1:18920'
    const pages = [], sockets = [], errors = []
    page.on('pageerror', e => errors.push(e.message))
    await page.addInitScript(() => {
      localStorage.setItem('grokbot_cloud_url_v1', location.origin)
      localStorage.setItem('grokbot_cloud_token_v1', 'old')
    })
    await page.routeWebSocket(/.*/, ws => {
      sockets.push(ws.url())
      ws.onMessage(() => {})
    })
    await page.route('**/*', route => {
      const req = route.request()
      const url = new URL(req.url()), p = url.pathname
      const json = data => route.fulfill({json:data})
      if (p === '/') return route.fulfill({path:path.join(dist,'index.html')})
      if (p.startsWith('/assets/')) return route.fulfill({path:path.join(dist,'assets',path.basename(p))})
      if (req.method() === 'OPTIONS') return route.fulfill({status:204})
      if (p === '/api/pair') return json({token:'new'})
      const second = url.origin === b
      if (second && req.headers().authorization !== 'Bearer new') return route.fulfill({status:401})
      const bots = [{id:'bot-guide',name:second?'主机乙':'主机甲',thread_id:'thread-bot-guide',is_primary:true}]
      if (p === '/api/bootstrap') {
        assert.equal(url.searchParams.get('view'),'summary')
        return json({bots, threads:[{id:'thread-bot-guide',bot_id:'bot-guide',kind:'bot'}],
          pending_count:1,last_seq:second?9:123,profile:{profile_name:'个人工作站',profile_avatar_text:'个人'}})
      }
      if (p === '/api/attention') return json([{thread_id:'thread-bot-guide',bot_id:'bot-guide',id:'id20',status:'failed',title:'复核'}])
      if (p.endsWith('/messages')) {
        pages.push(url.search)
        const offset = url.searchParams.has('around_id') ? 0 : url.searchParams.has('before_id') ? 20 : 60
        return json({has_more:offset>0,has_newer:offset===0,messages:Array.from({length:40},(_,n)=>({
          id:'id'+(n+offset),bot_id:'bot-guide',role:'user',content:'历史'+(n+offset)
        }))})
      }
      if (p === '/api/health') return json({ok:true,service:'grokbot-cloud-computer'})
      if (p === '/api/bots') return json({bots})
      if (p === '/api/events/stream') return route.fulfill({body:'',contentType:'text/event-stream'})
      if (p === '/api/storage') return route.fulfill({status:404})
      return json({memories:[],servers:[],skills:[],projects:[],artifacts:[],automations:[]})
    })
    await page.goto(a+'/')
    await txt('主机甲').click()
    await txt('历史99').waitFor()
    await page.locator('.safe-chat-scroll-top').evaluate(e=>{e.scrollTop=5})
    await txt('历史20').waitFor()
    assert(pages[1].includes('before_id=id60'))
    const delta = await page.locator('[data-message=id60]').evaluate(e=>e.offsetTop-e.parentElement.closest('.safe-chat-scroll-top').scrollTop)
    assert(Math.abs(delta)<900)
    await btn('返回').click()
    await txt('待你处理 1 项').click()
    await txt('失败重试 · 复核').click()
    await txt('历史0').waitFor()
    assert(pages.at(-1).includes('around_id=id20'))
    assert((await page.locator('[data-message=id20]').getAttribute('class')).includes('ring-2'))
    console.log('PASS P3 pagination, attention and target highlight')
    await btn('返回').click()
    await txt('个人工作站').click()
    await page.getByPlaceholder(/云电脑地址/).fill(b)
    const token = page.getByPlaceholder(/访问令牌/)
    assert.equal(await token.inputValue(),'')
    await token.fill('bad')
    await txt('连接并同步云端电脑').click()
    await page.getByText(/连接失败.*配对码/).waitFor()
    assert.equal(await page.evaluate(()=>localStorage.getItem('grokbot_connection_v2')),null)
    await page.getByPlaceholder(/粘贴 5 分钟/).fill('grokbot://pair?code=x&u='+encodeURIComponent(b))
    await txt('一键绑定').click()
    await txt('主机乙').waitFor()
    assert.equal(await txt('主机甲').count(),0)
    const seq = await page.evaluate(()=>({...localStorage}))
    assert.equal(seq['grokbot_cloud_last_seq_v1:'+a],'123')
    assert.equal(seq['grokbot_cloud_last_seq_v1:'+b],'9')
    assert(sockets.at(-1).includes('18920'))
    assert.deepEqual(errors,[])
    console.log('PASS P3 rejected candidate, verified host switch, isolated cursors and socket')
  } finally {
    await browser.close()
  }
}
test().catch(error => { console.error(error); process.exitCode = 1 })
