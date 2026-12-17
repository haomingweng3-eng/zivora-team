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
    let uploads = 0, attempted = 0, releaseSend, control
    const sent = [], created = [], actions = [], hellos = []
    const gate = new Promise(resolve => { releaseSend = resolve })
    await page.addInitScript(() => localStorage.setItem('grokbot_cloud_url_v1', location.origin))
    await page.routeWebSocket(/.*/, ws => {
      if (ws.url().includes('/phone-bridge')) {
        ws.onMessage(data => hellos.push(JSON.parse(data)))
        return
      }
      if (!ws.url().includes('/control?')) return
      assert.equal(new URL(ws.url()).searchParams.get('bot_id'), 'bot-2')
      assert.equal(new URL(ws.url()).searchParams.get('takeover'), 'false')
      control = ws
      ws.onMessage(data => actions.push(JSON.parse(data).type))
    })
    await page.route('**/*', route => {
      const req = route.request()
      const url = new URL(req.url())
      const p = url.pathname
      const json = data => route.fulfill({ json: data })
      if (p === '/') return route.fulfill({ path: path.join(dist, 'index.html') })
      if (p.startsWith('/assets/')) return route.fulfill({ path: path.join(dist, 'assets', path.basename(p)) })
      if (p === '/api/bootstrap') return json({ last_seq: 0, bots: [
        { id: 'bot-guide', name: 'Guide', is_primary: true }, { id: 'bot-2', name: '同事' },
      ], messages_by_bot: { 'bot-2': [{ id: 'old', role: 'user', bot_id: 'bot-2', content: '原有历史' }] } })
      if (p === '/api/bots/bot-2' && req.method() === 'DELETE') return route.fulfill({ status: 409 })
      if (p === '/api/threads') {
        created.push(req.postDataJSON().bot_id)
        if (created.length === 1) return route.fulfill({ status: 503 })
        return json({ thread: { ...req.postDataJSON(), id: 'conv-' + created.length } })
      }
      if (p === '/api/uploads') return json({ id: 'art-' + (++uploads) })
      if (p.endsWith('/messages') && req.method() === 'POST') {
        sent.push(req.postDataJSON())
        if (!attempted++) return route.abort()
        return gate.then(() => json({ mode: 'started', run_id: 'run-test' }))
      }
      if (p.endsWith('/clear')) throw Error('new thread must never clear history')
      return json({ projects: [], artifacts: [] })
    })
    await page.goto('http://127.0.0.1:18919/')
    await txt('同事').click()
    await btn('机器人详情与设置').click()
    const confirm = page.waitForEvent('dialog')
    page.once('dialog', dialog => dialog.dismiss())
    await btn('清空当前对话').click()
    assert.equal((await confirm).type(), 'confirm')
    const denied = page.waitForEvent('dialog')
    page.once('dialog', dialog => dialog.dismiss())
    await btn('删除此机器人').click()
    assert.match((await denied).message(), /删除失败/)
    await btn('取消').click()
    await txt('Bot 详情').waitFor({ state: 'hidden' })
    await txt('原有历史').waitFor()
    console.log('PASS E08 failed deletion preserves bot and chat')
    await page.getByLabel('新对话', { exact: true }).click()
    await txt('原有历史').waitFor()
    await page.getByLabel('新对话', { exact: true }).click()
    const input = page.getByPlaceholder('询问 新对话')
    await input.waitFor()
    await Promise.all([
      page.waitForResponse(r => r.url().endsWith('/api/threads')),
      page.getByLabel('新对话', { exact: true }).click(),
    ])
    assert.deepEqual(created, ['bot-2', 'bot-2', 'bot-2'])
    console.log('PASS E01 preserve route and bot')
    await input.fill('第一段')
    const attach = name => page.locator('input[type=file][accept*=txt]').last().setInputFiles({
      name, mimeType: 'text/plain', buffer: Buffer.from('example'),
    })
    await attach('note.txt')
    await txt('note.txt').waitFor()
    await btn('发送').click()
    await btn('重试').waitFor()
    assert.equal(await input.inputValue(), '第一段')
    await txt('note.txt').waitFor()
    await btn('重试').click()
    await input.fill('第一段新草稿')
    await attach('new.txt')
    await input.press('Enter')
    releaseSend()
    await txt('note.txt').waitFor({ state: 'hidden' })
    assert.equal(await input.inputValue(), '新草稿')
    await txt('new.txt').waitFor()
    assert.equal(uploads, 1)
    assert.equal(sent.length, 2)
    assert(sent[0].client_message_id)
    assert.deepEqual(sent[0], sent[1])
    assert.deepEqual(sent[1].attachments, ['art-1'])
    console.log('PASS E02 network failure, retry, concurrent edits, single upload')
    await btn('更多操作').click()
    await txt('查看电脑').click()
    await btn('接管这台电脑').click()
    assert(!actions.includes('input') && !actions.includes('record_start'))
    assert.equal(await txt('录制技能').count(), 0)
    assert.equal(await page.locator('[inert] input').count(), 1)
    assert(actions.includes('claim'))
    control.send(JSON.stringify({ type: 'claimed' }))
    await txt('录制技能').waitFor()
    await btn('退出远控').click()
    await btn('退出远控').waitFor({ state: 'hidden' })
    assert(!actions.includes('done'))
    assert(actions.includes('release'))
    console.log('PASS E03 preview, explicit claim, close without handback')
    assert(hellos.some(msg => msg.type === 'hello' && msg.platform === 'web' && msg.device_id &&
      msg.app_version && msg.accessibility_enabled === false))
    console.log('PASS P2 web identity, scoped bot and idempotent retries')
  } finally {
    await browser.close()
  }
}
test().catch(error => { console.error(error); process.exitCode = 1 })
