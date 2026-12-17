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
    const errors = [], saved = [], approvals = [], actions = []
    const bot = {id:'bot-guide',name:'测试专员',thread_id:'thread-bot-guide',is_primary:true}
    const msg = (id,meta) => ({id,bot_id:bot.id,role:'bot',content:'待处理'+id,meta})
    const card = {id:'appr-mail',title:'核对',status:'pending',kind:'send',revision:1,
      args:{tool:'email_send',to:'to@example.test',cc:'',subject:'预览',body:'正'.repeat(350),attachments:[],attachment_paths:[]}}
    const proposal = {id:'appr-schedule',title:'天气',kind:'routine',status:'pending',args:{tool:'routine_propose',
      bot_name:bot.name,preview:[10000,12400,14800],fields:{trigger_type:'schedule',notify_mode:'on_change',trigger_config:{}}}}
    page.on('pageerror',e=>errors.push(e.message))
    await page.addInitScript(()=>localStorage.setItem('grokbot_cloud_url_v1',location.origin))
    await page.routeWebSocket(/.*/, ws => ws.onMessage(()=>{}))
    await page.route('**/*',route=>{
      const req=route.request(), p=new URL(req.url()).pathname
      const json=data=>route.fulfill({json:data})
      if(p==='/') return route.fulfill({path:path.join(dist,'index.html')})
      if(p.startsWith('/assets/')) return route.fulfill({path:path.join(dist,'assets',path.basename(p))})
      if(p==='/api/bootstrap') return json({bots:[bot],threads:[],last_seq:0})
      if(p.endsWith('/messages')) return json({messages:[
        msg('m1',{approvalCard:card}),msg('m2',{approvalCard:proposal}),
        msg('m3',{skillDraft:{name:'示教',id:'sk',version:1,parameters_hint:''}})]})
      if(p.endsWith('/draft')){
        saved.push(req.postDataJSON())
        return json({approval:{args:{...card.args,...saved[0]},revision:2}})
      }
      if(p.endsWith('/resolve')){
        approvals.push([p,req.postDataJSON()])
        return json({ok:true})
      }
      if(p.startsWith('/api/skills/')){
        actions.push(p)
        return json({skill:{last_test_status:'passed',status:p.endsWith('activate')?'active':'draft'}})
      }
      return json({})
    })
    await page.goto('http://127.0.0.1:18919/')
    await txt(bot.name).click()
    const body=page.getByLabel('正文',{exact:true})
    assert.equal((await body.inputValue()).length,350)
    await body.fill('正'.repeat(299)+'改'+'正'.repeat(50))
    await btn('保存改稿').click()
    await btn('批准发送').click()
    await page.getByText(/已批准，请以发送回执为准/).first().waitFor()
    assert.equal(saved[0].body[299],'改')
    assert.equal(approvals[0][1].revision,2)
    console.log('PASS P4 inline email edit, save and approve revision 2')
    await page.getByText(/未来三次执行/).first().waitFor()
    await btn('启用').click()
    await btn('试跑一次').click()
    await btn('确认启用').click()
    await page.getByText(/已启用/).first().waitFor()
    assert.equal(approvals[1][0],'/api/approvals/appr-schedule/resolve')
    assert.deepEqual(actions,['/api/skills/sk/trial','/api/skills/sk/activate'])
    assert.deepEqual(errors,[])
    console.log('PASS P4 routine approval and trial before activation')
  } finally {
    await browser.close()
  }
}
test().catch(error => { console.error(error); process.exitCode = 1 })
