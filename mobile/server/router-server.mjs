import fs from 'node:fs'
import http from 'node:http'
import path from 'node:path'

const PORT = Number(process.env.ROUTER_PORT || 8788)
const CLOUD_VM_UPSTREAM = process.env.CLOUD_VM_UPSTREAM || ''

const DEFAULT_PHONE_APPS = [
  '微信',
  '美团',
  '淘宝',
  '拼多多',
  '小红书',
  '抖音',
  '高德地图',
  '滴滴',
  '支付宝',
  '铁路12306',
  '哔哩哔哩',
  '知乎',
  '微博',
]

const L0_FAST_RE = /闹钟|倒计时|计时器|手电筒|音量|亮度|电量|农历|导航到|导航去|打开设置|念一下|读屏/
const CALENDAR_RE = /日历|日程|提醒我/
const CLOUD_RE = /pdf|word|excel|ppt|表格|文档|报告|清单|邮件草稿|发邮件|代码|脚本|训练|显存|loss|watchdog|调研|比价表|定时盯|后台监控/i
const PHONE_COMPLEX_RE = /加购|下单|点外卖|打车|发微信|微信群|朋友圈|点赞|评论|收藏|在手机上|查订单|回微信/

const takeoverLocks = new Map()

function routeTask({ text = '', currentBotId = 'bot-guide', hasAttachments = false, installedPhoneApps = DEFAULT_PHONE_APPS }) {
  const trimmed = String(text).trim()
  const mentionsApp = installedPhoneApps.some((app) => trimmed.includes(app))
  const wantsL0Fast = L0_FAST_RE.test(trimmed) || CALENDAR_RE.test(trimmed)
  const wantsPhoneL2 = mentionsApp || PHONE_COMPLEX_RE.test(trimmed)
  const wantsCloud = Boolean(hasAttachments) || CLOUD_RE.test(trimmed)

  if (wantsCloud && (wantsPhoneL2 || CALENDAR_RE.test(trimmed))) {
    const subtasks = []
    let order = 1
    if (wantsPhoneL2) {
      subtasks.push({ order: order++, target: 'phone_l2', summary: '在手机本地 App 读取通知或上下文' })
    }
    subtasks.push({ order: order++, target: 'cloud_vm', summary: '在云端电脑整理资料并生成文档/邮件草稿' })
    if (CALENDAR_RE.test(trimmed)) {
      subtasks.push({ order: order++, target: 'phone_l0_l1', summary: '经确认后写入手机本机日历' })
    }
    return {
      route: 'hybrid',
      confidence: 0.91,
      reason: '同时涉及手机本地能力与云端电脑文档/长任务，启用端云协同流水线',
      targetBotId: currentBotId,
      subtasks,
    }
  }

  if (wantsPhoneL2) {
    const matchedApp = installedPhoneApps.find((app) => trimmed.includes(app)) || '目标应用'
    return {
      route: 'phone_l2',
      confidence: 0.9,
      reason: `涉及手机第三方应用（${matchedApp}）界面交互，交由 dsh-Go 架构 DshL2Runner 执行`,
      targetBotId: currentBotId,
      phonePlanPreview: {
        appName: matchedApp,
        steps: [
          `无障碍树 + 端侧 OCR 读取 ${matchedApp} 界面`,
          'PopupAutoDismisser 自动跳过低风险弹窗',
          'PhonePlanRunner 批量执行定位与列表采集',
          'SafetyGate 校验敏感操作并向你确认',
        ],
      },
    }
  }

  if (wantsL0Fast) {
    return {
      route: 'phone_l0_l1',
      confidence: 0.94,
      reason: '命中系统原生能力（闹钟/日历/导航/设备控制），走手机 L0/L1 极速通道',
      targetBotId: currentBotId,
      phonePlanPreview: {
        appName: 'Android 系统接口',
        steps: ['L0/OwnL1 本地意图匹配（< 30ms）', '调用 Android 原生 Intent 完成写入'],
      },
    }
  }

  let inferredBot = currentBotId
  if (/训练|loss|map/i.test(trimmed)) inferredBot = 'bot-training'
  else if (/机票|酒店|行程/.test(trimmed)) inferredBot = 'bot-travel'
  else if (/发票|报销|账单/.test(trimmed)) inferredBot = 'bot-finance'

  return {
    route: 'cloud_vm',
    confidence: 0.89,
    reason: '长耗时、文档处理或持续云端任务，交给 Grok Bot 云端电脑推进',
    targetBotId: inferredBot,
  }
}

function sendJson(res, status, payload) {
  res.writeHead(status, {
    'Content-Type': 'application/json; charset=utf-8',
    'Access-Control-Allow-Origin': '*',
    'Access-Control-Allow-Methods': 'GET, POST, OPTIONS',
    'Access-Control-Allow-Headers': 'Content-Type, Authorization',
  })
  res.end(JSON.stringify(payload))
}

function readBody(req) {
  return new Promise((resolve, reject) => {
    let raw = ''
    req.on('data', (chunk) => {
      raw += chunk
      if (raw.length > 2_000_000) reject(new Error('Body too large'))
    })
    req.on('end', () => {
      if (!raw) return resolve({})
      try {
        resolve(JSON.parse(raw))
      } catch {
        reject(new Error('Invalid JSON'))
      }
    })
    req.on('error', reject)
  })
}

const server = http.createServer(async (req, res) => {
  if (req.method === 'OPTIONS') {
    res.writeHead(204, {
      'Access-Control-Allow-Origin': '*',
      'Access-Control-Allow-Methods': 'GET, POST, OPTIONS',
      'Access-Control-Allow-Headers': 'Content-Type, Authorization',
    })
    return res.end()
  }

  const url = new URL(req.url || '/', `http://${req.headers.host || 'localhost'}`)

  try {
    if (req.method === 'GET' && url.pathname === '/download/apk') {
      const apkPath = path.resolve(process.cwd(), 'grok-bot-mobile-debug.apk')
      if (!fs.existsSync(apkPath)) {
        return sendJson(res, 404, { ok: false, error: 'APK not found' })
      }
      const stat = fs.statSync(apkPath)
      res.writeHead(200, {
        'Content-Type': 'application/vnd.android.package-archive',
        'Content-Disposition': 'attachment; filename="grok-bot-mobile-debug.apk"',
        'Content-Length': stat.size,
      })
      return fs.createReadStream(apkPath).pipe(res)
    }

    if (req.method === 'GET' && url.pathname === '/api/health') {
      return sendJson(res, 200, {
        ok: true,
        service: 'phone-work-router-gateway',
        cloudVmUpstream: CLOUD_VM_UPSTREAM || 'mock-local',
        timestamp: new Date().toISOString(),
      })
    }

    if (req.method === 'POST' && url.pathname === '/api/router/dispatch') {
      const body = await readBody(req)
      const decision = routeTask(body)
      return sendJson(res, 200, { ok: true, ...decision })
    }

    const takeoverMatch = url.pathname.match(/^\/api\/vm\/([^/]+)\/takeover$/)
    if (req.method === 'POST' && takeoverMatch) {
      const botId = decodeURIComponent(takeoverMatch[1])
      const body = await readBody(req)
      const active = Boolean(body.active)
      takeoverLocks.set(botId, { active, updatedAt: Date.now() })
      return sendJson(res, 200, {
        ok: true,
        botId,
        takeoverActive: active,
        upstream: CLOUD_VM_UPSTREAM || 'local-sim',
      })
    }

    if (req.method === 'POST' && url.pathname === '/api/chat/send') {
      const body = await readBody(req)
      const decision = routeTask(body)
      return sendJson(res, 200, {
        ok: true,
        route: decision,
        cloudUpstreamConnected: Boolean(CLOUD_VM_UPSTREAM),
      })
    }

    return sendJson(res, 404, { ok: false, error: `Unknown endpoint: ${url.pathname}` })
  } catch (err) {
    return sendJson(res, 400, { ok: false, error: err instanceof Error ? err.message : String(err) })
  }
})

server.listen(PORT, '0.0.0.0', () => {
  console.log(`[RouterGateway] listening on http://0.0.0.0:${PORT}`)
})
