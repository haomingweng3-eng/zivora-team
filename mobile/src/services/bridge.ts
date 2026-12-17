import { Capacitor, registerPlugin } from '@capacitor/core'

export type UnifiedRoute = 'phone_l0_l1' | 'phone_l2' | 'cloud_vm' | 'hybrid'

export interface RouteSubtask {
  order: number
  target: UnifiedRoute
  summary: string
}

export type PhoneStatus = 'accepted' | 'running' | 'succeeded' | 'failed' | 'needs_permission' | 'cancelled' | 'unknown'
export interface RouteDispatchResponse {
  command_id?: string
  turn_id?:string
  replayed?:boolean
  report?:string
  status?: PhoneStatus
  route: UnifiedRoute
  confidence: number
  reason: string
  targetBotId: string
  subtasks?: RouteSubtask[]
  phonePlanPreview?: {
    appName: string
    steps: string[]
  }
  source: 'native-android' | 'router-gateway' | 'local-fallback'
}

export interface NativePhoneStatus {
  appVersion?: string
  accessibilityEnabled: boolean
  accessibilitySettingOn?: boolean
  batteryOptimizationIgnored?: boolean
  notificationsGranted?: boolean
  v0Connected: boolean
  l0Loaded: boolean
  l0SkillsCount?: number
  l0PagesCount?: number
  l1Loaded: boolean
  dshL2Ready: boolean
  hasApiKey: boolean
  floatOrbVisible: boolean
  orbEnabled: boolean
  isRunningL2: boolean
  baseUrl: string
  model: string
  l2Engine?: 'dsh' | 'legacy'
  confirmPolicy: 'ASK_EVERY_TIME' | 'ONCE_PER_TASK' | 'ALWAYS_ALLOW'
}

export type Call = {id:string;type:'function';function:{name:string;arguments:string}}
export type ModelMessage = {role:'system'|'user'|'assistant'|'tool';content:string|null;tool_calls?:Call[];tool_call_id?:string}
export type Inference = {name:string;message:ModelMessage;ms?:number}
export type ActionRecord = {id:string;date:string;task:string;state:string;detail?:string;by?:string;private?:boolean;
  steps?:{number:number;op:string;ok:boolean}[]; file?:string; event?:number; checked?:boolean;sha256?:string
  basis?:{id:string;date?:string}[];reviewedAt?:string;taskId?:string;stepId?:string}
export type DocumentReceipt = {uri:string;path:string;body:string;modified:number;sha256:string}
export type NoticeRules={apps:{id:string;label:string}[];selected:string[];terms:string;access:boolean;post:boolean}
interface MobileUseBridgeNativePlugin {
  importantMessages(options:{op:string;selected?:string[];terms?:string}):Promise<NoticeRules>
  composeMessage(options:{channel:string;number:string;body:string}):Promise<{opened:boolean}>
  getStatus(): Promise<NativePhoneStatus>
  saveL2Config(options: {
    baseUrl?: string
    model?: string
    apiKey?: string
    confirmPolicy?: string
    l2Engine?: 'dsh' | 'legacy'
  }): Promise<{
    ok: boolean
    baseUrl: string
    model: string
    hasApiKey: boolean
    l2Engine?: string
    confirmPolicy: string
  }>
  setOrbVisible(options: { enabled: boolean }): Promise<{ ok: boolean; orbEnabled: boolean }>
  toggleFloatingMic(): Promise<{ ok: boolean; action: 'shown' | 'hidden' | 'opened_accessibility'; visible: boolean }>
  openAccessibilitySettings(): Promise<{ ok: boolean }>
  openMobileUseSettings(): Promise<{ ok: boolean }>
  requestIgnoreBatteryOptimization(): Promise<{ ok: boolean; alreadyIgnored?: boolean }>
  openAppDetailsSettings(): Promise<{ ok: boolean }>
  addListener(event: 'phoneProgress', handler: (msg: { command_id: string; status: PhoneStatus }) => void): Promise<{ remove(): Promise<void> }>
  dispatchText(options: { text: string; botId?: string; forcePhone?: boolean; command_id: string;selectApp?:boolean;chat?:string;request?:string }): Promise<RouteDispatchResponse>
  wakeVoice(): Promise<{ ok: boolean }>
  transcribeOffline(options: { pcm: string }): Promise<{ text: string }>
  speakText(options: { text: string }): Promise<{ ok: boolean }>
  stopSpeaking(): Promise<void>
  beginVoiceCall(): Promise<{ok:boolean}>
  stopListening(): Promise<void>
  endVoiceCall(): Promise<void>
  dictateOnce(options?: { voiceCall: boolean }): Promise<{ ok: boolean; text?: string; error?: string; delegatedToV0?: boolean }>
  downloadAndOpenFile(options: { url: string; filename: string; mimeType: string; authToken: string }): Promise<{ ok: boolean }>
  saveImageToGallery(options: { url: string; filename?: string; authToken?: string }): Promise<{ ok: boolean; error?: string }>
  stopCurrentTask(): Promise<{ ok: boolean }>
  injectSteer(options: { instruction: string }): Promise<{ ok: boolean }>
  resolveSafetyGate(options: { choice: 'allow_once' | 'allow_round' | 'cancel' }): Promise<{ ok: boolean }>
  connection(options: { value?: string }): Promise<{value: string}>
  modelInfo(): Promise<{name:string;bundled:boolean;standalone:boolean}>
  scanNotice(options?:{uri?:string;forReview?:boolean}): Promise<{text:string;ms?:number;image?:string}>
  calendarAccess(options:{write:boolean}): Promise<{granted:boolean}>
  importModel(): Promise<{name:string}>
  askLocal(options: {messages:ModelMessage[]; tools:unknown[]; limit?:number}): Promise<Inference>
  stopLocal():Promise<void>
  rankNotes(options: { query:string; docs:string[] }): Promise<{scores:number[]; ms:number}>
  calendarBusy(options: {from:string; until:string}): Promise<{granted:boolean; blocks:{start:number;end:number;label:string;id:number}[]}>
  addToCalendar(options: {title:string; start_ms:number; end_ms:number;reminder_min?:number}): Promise<{ok:boolean;id?:number;reminder?:boolean;existed?:boolean;error?:string}>
  actionLog():Promise<{items:ActionRecord[]}>
  previewPlace(options:{place:string}):Promise<{submitted:boolean}>
  deviceContext(args?:{metric:string}):Promise<{turn:string}|{batteryPercent:number;charging:boolean;freeMiB:number;freeBytes:number;internet:boolean;mobileUse:boolean}>
  phoneDocument(options:{title:string;body:string}|{uri:string}):Promise<DocumentReceipt>
  zivora<T>(options:{op:string;[key:string]:unknown}):Promise<T>
  localChats(options: { value?: string; desk?:boolean }): Promise<{value?: string}>
  consumeInbound(): Promise<Inbound>
  showSystemNotification(options: Record<string, unknown>): Promise<{ ok: boolean }>
}

let abortRecognition: (() => void) | undefined
let recognitionSeq = 0
const MobileUseNative = registerPlugin<MobileUseBridgeNativePlugin>('MobileUseBridge')
const LOCAL_CFG_KEY = 'phonework_l2_web_cfg_v1'

function getGatewayBaseUrl(): string {
  const host = typeof window !== 'undefined' ? window.location.hostname : '127.0.0.1'
  return `http://${host || '127.0.0.1'}:8788`
}

function loadWebFallbackConfig(): NativePhoneStatus {
  try {
    const raw = localStorage.getItem(LOCAL_CFG_KEY)
    const parsed = raw ? JSON.parse(raw) : {}
    return {
      accessibilityEnabled: false,
      v0Connected: false,
      l0Loaded: true,
      l1Loaded: true,
      dshL2Ready: Boolean(parsed.apiKey),
      hasApiKey: Boolean(parsed.apiKey),
      floatOrbVisible: true,
      orbEnabled: parsed.orbEnabled ?? true,
      isRunningL2: false,
      baseUrl: parsed.baseUrl || 'https://api.deepseek.com/v1',
      model: parsed.model || 'deepseek-chat',
      confirmPolicy: parsed.confirmPolicy || 'ASK_EVERY_TIME',
    }
  } catch {
    return {
      accessibilityEnabled: false,
      v0Connected: false,
      l0Loaded: true,
      l1Loaded: true,
      dshL2Ready: false,
      hasApiKey: false,
      floatOrbVisible: true,
      orbEnabled: true,
      isRunningL2: false,
      baseUrl: 'https://api.deepseek.com/v1',
      model: 'deepseek-chat',
      confirmPolicy: 'ASK_EVERY_TIME',
    }
  }
}

function localClassifyFallback(text: string, currentBotId: string): RouteDispatchResponse {
  const t = text.trim()
  const apps = ['微信', '美团', '淘宝', '拼多多', '小红书', '抖音', '高德地图', '滴滴', '支付宝', '12306']
  const matchedApp = apps.find((a) => t.includes(a))
  const wantsL0 = /闹钟|倒计时|计时器|手电筒|音量|亮度|电量|导航|打开设置/.test(t)
  const wantsCal = /日历|日程|提醒我/.test(t)
  const wantsL2 = Boolean(matchedApp) || /加购|下单|点外卖|打车|发微信|微信群|查订单/.test(t)
  const wantsCloud = /pdf|word|excel|ppt|表格|文档|报告|清单|邮件|代码|脚本|训练|显存|loss|比价表|定时盯/i.test(t)

  if (wantsCloud && (wantsL2 || wantsCal)) {
    return {
      route: 'hybrid',
      confidence: 0.91,
      reason: '同时涉及手机本地能力与云端电脑文档/长任务，启用端云协同流水线',
      targetBotId: currentBotId,
      subtasks: [
        { order: 1, target: 'phone_l2', summary: '在手机 App 读取通知与现场上下文' },
        { order: 2, target: 'cloud_vm', summary: '在云端电脑整理清单、生成 PDF 与邮件草稿' },
        { order: 3, target: 'phone_l0_l1', summary: '经确认后写入手机本机日历' },
      ],
      source: 'local-fallback',
    }
  }

  if (wantsL2) {
    const appName = matchedApp || '目标应用'
    return {
      route: 'phone_l2',
      confidence: 0.9,
      reason: `涉及手机第三方应用（${appName}），交由 dsh-Go 架构 DshL2Runner 执行`,
      targetBotId: currentBotId,
      phonePlanPreview: {
        appName,
        steps: [
          `无障碍树 + 端侧 OCR 读取 ${appName} 屏幕`,
          'PopupAutoDismisser 自动点掉开屏/升级弹窗',
          'PhonePlanRunner 批量执行定位与列表采集',
          'SafetyGate 拦截敏感动作并向你三档确认',
        ],
      },
      source: 'local-fallback',
    }
  }

  if (wantsL0 || wantsCal) {
    return {
      route: 'phone_l0_l1',
      confidence: 0.94,
      reason: '命中系统原生能力，走 mobile-use L0/L1 极速通道（< 0.8s）',
      targetBotId: currentBotId,
      phonePlanPreview: {
        appName: 'Android 系统接口',
        steps: ['L0/OwnL1 本地意图匹配（18ms）', '调用 Android 原生 Intent 完成写入'],
      },
      source: 'local-fallback',
    }
  }

  const targetBotId = /训练|loss|map/i.test(t)
    ? 'bot-training'
    : /机票|酒店|行程/.test(t)
      ? 'bot-travel'
      : /发票|报销|账单/.test(t)
        ? 'bot-finance'
        : currentBotId

  return {
    route: 'cloud_vm',
    confidence: 0.88,
    reason: '长耗时、文档处理或持续云端任务，交给 Zivora 云端电脑推进',
    targetBotId,
    source: 'local-fallback',
  }
}

export type Inbound = {
  kind?: 'notice' | 'share'
  id?: string
  thread_id?: string
  bot_id?: string
  target_message_id?: string
  host?: string
  text?: string
  files?: { uri: string; name: string; type: string }[]
}

export const unifiedBridge = {
  modelInfo: MobileUseNative.modelInfo,
  scanNotice: MobileUseNative.scanNotice,
  calendarAccess: MobileUseNative.calendarAccess,
  importModel: MobileUseNative.importModel,
  askLocal: MobileUseNative.askLocal,
  rankNotes: MobileUseNative.rankNotes,
  calendarBusy: MobileUseNative.calendarBusy,
  addToCalendar: MobileUseNative.addToCalendar,
  actionLog: MobileUseNative.actionLog,
  deviceContext: MobileUseNative.deviceContext,
  importantMessages: MobileUseNative.importantMessages,
  composeMessage: MobileUseNative.composeMessage,
  previewPlace: MobileUseNative.previewPlace,
  inApp:(text:string,chat?:string,request?:string)=>MobileUseNative.dispatchText({text,forcePhone:true,selectApp:true,chat,request,command_id:crypto.randomUUID()}),
  phoneDocument: MobileUseNative.phoneDocument,
  stopLocal: MobileUseNative.stopLocal,
  zivora: MobileUseNative.zivora,
  async desk(value?: string) {
    return (await MobileUseNative.localChats({value,desk:true})).value
  },
  async connection(value?: string) {
    return (await MobileUseNative.connection({ value })).value
  },

  async localChats(value?: string) {
    return (await MobileUseNative.localChats({ value })).value
  },

  consumeInbound() {
    return MobileUseNative.consumeInbound()
  },

  async sharedFiles(files: Inbound['files']) {
    const result: File[] = []
    for (const file of files || []) {
      if (!file.uri.startsWith('content://')) throw new Error('分享来源无效')
      const response = await fetch(Capacitor.convertFileSrc(file.uri))
      if (!response.ok) throw new Error('无法读取分享内容')
      const data = await response.blob()
      if (!data.size) throw new Error('文件为空或已失去读取权限')
      result.push(new File([data], file.name, { type: file.type }))
    }
    return result
  },

  isNativeAndroid(): boolean {
    return Capacitor.isNativePlatform() && Capacitor.getPlatform() === 'android'
  },

  async getStatus(): Promise<NativePhoneStatus> {
    if (this.isNativeAndroid()) {
      try {
        return await MobileUseNative.getStatus()
      } catch {
        // fallback below
      }
    }
    return loadWebFallbackConfig()
  },

  async saveL2Config(opts: {
    baseUrl?: string
    model?: string
    apiKey?: string
    confirmPolicy?: string
    l2Engine?: 'dsh' | 'legacy'
  }): Promise<boolean> {
    if (this.isNativeAndroid()) {
      try {
        const res = await MobileUseNative.saveL2Config(opts)
        return res.ok
      } catch {
        return false
      }
    }
    try {
      const prev = JSON.parse(localStorage.getItem(LOCAL_CFG_KEY) || '{}')
      localStorage.setItem(LOCAL_CFG_KEY, JSON.stringify({ ...prev, ...opts }))
      return true
    } catch {
      return false
    }
  },

  async setNativeOrbVisible(enabled: boolean): Promise<void> {
    if (this.isNativeAndroid()) {
      await MobileUseNative.setOrbVisible({ enabled }).catch(() => {})
    }
  },

  async toggleFloatingMic(): Promise<{
    ok: boolean
    action: 'shown' | 'hidden' | 'opened_accessibility'
    visible: boolean
  }> {
    if (this.isNativeAndroid()) {
      try {
        return await MobileUseNative.toggleFloatingMic()
      } catch {
        // fallback below
      }
    }
    return { ok: true, action: 'shown', visible: true }
  },

  async openAccessibilitySettings(): Promise<void> {
    if (this.isNativeAndroid()) {
      await MobileUseNative.openAccessibilitySettings().catch(() => {})
    }
  },

  async openMobileUseSettings(): Promise<void> {
    if (this.isNativeAndroid()) {
      await MobileUseNative.openMobileUseSettings().catch(() => {})
    }
  },

  async requestIgnoreBatteryOptimization(): Promise<void> {
    if (this.isNativeAndroid()) {
      await MobileUseNative.requestIgnoreBatteryOptimization().catch(() => {})
    }
  },

  async openAppDetailsSettings(): Promise<void> {
    if (this.isNativeAndroid()) {
      await MobileUseNative.openAppDetailsSettings().catch(() => {})
    }
  },

  async phoneHello() {
    const android = this.isNativeAndroid()
    const status = android ? await this.getStatus() : null
    const key = 'grokbot_device_id'
    const device = localStorage.getItem(key) || Array.from(crypto.getRandomValues(new Uint8Array(16)),
      n => n.toString(16).padStart(2, '0')).join('')
    localStorage.setItem(key, device)
    return { type: 'hello', device_id: device, platform: android ? 'android' : 'web',
      app_version: status?.appVersion || 'web', accessibility_enabled: !!status?.accessibilityEnabled }
  },

  async dispatch(text: string, currentBotId = 'bot-guide', forcePhone = false,
    commandId = Array.from(crypto.getRandomValues(new Uint32Array(4))).join('-'),
    progress?: (status: PhoneStatus) => void): Promise<RouteDispatchResponse> {
    if (this.isNativeAndroid()) {
      let listener: { remove(): Promise<void> } | undefined
      try {
        if (progress) listener = await MobileUseNative.addListener('phoneProgress', (msg) => {
          if (msg.command_id === commandId) progress(msg.status)
        })
        const nativeRes = await MobileUseNative.dispatchText({ text, botId: currentBotId, forcePhone, command_id: commandId })
        return { ...nativeRes, source: 'native-android' }
      } catch {
        return { status: 'unknown', command_id: commandId, source: 'native-android', route: 'phone_l2',
          confidence: 0, reason: '手机未返回执行结果，请核对后再操作', targetBotId: currentBotId }
      } finally {
        await listener?.remove().catch(() => {})
      }
    }

    try {
      const ctrl = new AbortController()
      const timer = setTimeout(() => ctrl.abort(), 900)
      const res = await fetch(`${getGatewayBaseUrl()}/api/router/dispatch`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text, currentBotId }),
        signal: ctrl.signal,
      })
      clearTimeout(timer)
      if (res.ok) {
        const data = await res.json()
        return {
          route: data.route,
          confidence: data.confidence ?? 0.9,
          reason: data.reason ?? '',
          targetBotId: data.targetBotId ?? currentBotId,
          subtasks: data.subtasks,
          phonePlanPreview: data.phonePlanPreview,
          source: 'router-gateway',
        }
      }
    } catch {
      // graceful offline fallback
    }

    return localClassifyFallback(text, currentBotId)
  },

  async syncTakeoverLock(botId: string, active: boolean): Promise<void> {
    try {
      await fetch(`${getGatewayBaseUrl()}/api/vm/${encodeURIComponent(botId)}/takeover`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ active }),
      })
    } catch {
      // non-blocking
    }
  },

  async injectL2Steer(instruction: string): Promise<void> {
    if (this.isNativeAndroid()) {
      await MobileUseNative.injectSteer({ instruction }).catch(() => {})
    }
  },

  async resolveNativeSafetyGate(choice: 'allow_once' | 'allow_round' | 'cancel'): Promise<void> {
    if (this.isNativeAndroid()) {
      await MobileUseNative.resolveSafetyGate({ choice }).catch(() => {})
    }
  },

  async showSystemNotification(msg: Record<string, unknown>, host: string) {
    if (!this.isNativeAndroid() || !msg.id) return false
    const result = await MobileUseNative.showSystemNotification({ ...msg, host })
    return result.ok
  },

  async offlineText(samples: Int16Array) {
    if (!this.isNativeAndroid()) return ''
    const bytes = new Uint8Array(samples.buffer)
    let raw = ''
    for (let i = 0; i < bytes.length; i += 8192) raw += String.fromCharCode(...bytes.subarray(i, i + 8192))
    return (await MobileUseNative.transcribeOffline({ pcm: btoa(raw) })).text
  },

  async speakText(text: string): Promise<boolean> {
    if (this.isNativeAndroid()) return (await MobileUseNative.speakText({ text })).ok
    if (!window.speechSynthesis) return false
    return new Promise((resolve) => {
      const speech = new SpeechSynthesisUtterance(text)
      speech.lang = 'zh-CN'
      speech.onend = () => resolve(true)
      speech.onerror = () => resolve(false)
      window.speechSynthesis.speak(speech)
    })
  },

  stopListening() {
    ++recognitionSeq
    abortRecognition?.()
    if (this.isNativeAndroid()) void MobileUseNative.stopListening().catch(() => {})
  },

  stopSpeaking() {
    if (this.isNativeAndroid()) void MobileUseNative.stopSpeaking().catch(() => {})
    else window.speechSynthesis?.cancel()
  },

  endVoiceCall() {
    this.stopListening()
    this.stopSpeaking()
    if (this.isNativeAndroid()) void MobileUseNative.endVoiceCall().catch(() => {})
  },

  async beginVoiceCall() {
    return !this.isNativeAndroid() || (await MobileUseNative.beginVoiceCall()).ok
  },

  async dictateOnce(voiceCall = false) {
    const seq = ++recognitionSeq
    let timer: number | undefined
    try {
      return await Promise.race([
        this.recognize(voiceCall),
        new Promise<{ok:false; error:string; text?:string}>(resolve => {
          timer = window.setTimeout(() => {
            resolve({ ok: false, error: '听写超时，请重试或改用键盘输入' })
            if (seq === recognitionSeq) this.stopListening()
          }, 20000)
        }),
      ])
    } catch { return {ok:false, text:'', error:'无法启动听写，请检查麦克风权限'} }
    finally { window.clearTimeout(timer) }
  },

  async recognize(voiceCall: boolean): Promise<{ ok: boolean; text?: string; error?: string; delegatedToV0?: boolean }> {
    if (this.isNativeAndroid()) {
      try {
        return await MobileUseNative.dictateOnce({ voiceCall })
      } catch {
        return { ok: false, error: '语音识别调用失败' }
      }
    }
    // Web Speech API fallback when testing in desktop/mobile Chrome
    return new Promise((resolve) => {
      const w = window as unknown as {
        SpeechRecognition?: new () => {
          lang: string
          interimResults: boolean
          onresult: (e: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void
          onerror: () => void
          start: () => void
          abort: () => void
        }
        webkitSpeechRecognition?: new () => {
          lang: string
          interimResults: boolean
          onresult: (e: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void
          onerror: () => void
          start: () => void
          abort: () => void
        }
      }
      const Rec = w.SpeechRecognition || w.webkitSpeechRecognition
      if (!Rec) {
        resolve({ ok: false, error: '浏览器不支持内置语音听写，请直接打字或在安卓 App 中使用' })
        return
      }
      const current = recognitionSeq
      const r = new Rec()
      abortRecognition = () => {
        abortRecognition = undefined
        r.abort()
        resolve({ ok: false })
      }
      r.lang = 'zh-CN'
      r.interimResults = false
      r.onresult = (ev) => {
        if (recognitionSeq !== current) return
        abortRecognition = undefined
        const txt = ev.results?.[0]?.[0]?.transcript || ''
        resolve({ ok: Boolean(txt), text: txt })
      }
      r.onerror = () => {
        if (recognitionSeq !== current) return
        abortRecognition = undefined
        resolve({ ok: false, error: '未听清楚，请重试' })
      }
      r.start()
    })
  },

  async downloadAndOpenFile(url: string, filename: string, mimeType: string, authToken: string) {
    if (this.isNativeAndroid()) {
      await MobileUseNative.downloadAndOpenFile({ url: url.split('?')[0], filename, mimeType, authToken })
      return
    }
    const response = await fetch(url.split('?')[0], { headers: authToken ? { Authorization: 'Bearer ' + authToken } : {} })
    if (!response.ok) throw new Error('下载失败')
    const link = document.createElement('a')
    link.download = filename
    link.href = URL.createObjectURL(await response.blob())
    link.click()
    setTimeout(() => URL.revokeObjectURL(link.href), 30000)
  },

  async saveImageToGallery(url: string, filename?: string, authToken?: string): Promise<{ ok: boolean; error?: string }> {
    if (this.isNativeAndroid()) {
      try {
        return await MobileUseNative.saveImageToGallery({ url: authToken ? url.split('?')[0] : url, filename, authToken })
      } catch {
        return { ok: false, error: '保存失败' }
      }
    }
    const a = document.createElement('a')
    a.href = url
    a.download = filename || 'zivora_image.jpg'
    a.target = '_blank'
    a.click()
    return { ok: true }
  },

  async stopPhoneTask(): Promise<void> {
    if (this.isNativeAndroid()) {
      await MobileUseNative.stopCurrentTask().catch(() => {})
    }
  },
}
