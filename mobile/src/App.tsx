import { LocalDesk } from './components/LocalDesk'
import { useVoiceCall } from './services/useVoiceCall'
import { isLocalChat, useLocalChats } from './services/useLocalChats'
import { flushSync } from 'react-dom'
import { InboundSheet } from './components/InboundSheet'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { AutomationsView } from './components/AutomationsView'
import { BotEditorModal } from './components/BotEditorModal'
import { ChatView, type ChatTargetMode, type SendResult } from './components/ChatView'
import { ComputerSheet } from './components/ComputerSheet'
import { HomeView } from './components/HomeView'
import { LibraryView } from './components/LibraryView'
import { ProjectsView } from './components/ProjectsView'
import { SettingsView } from './components/SettingsView'
import { VoiceCallOverlay } from './components/VoiceCallOverlay'
import {
  INITIAL_BOTS,
  INITIAL_MESSAGES,
} from './data/mockData'
import { unifiedBridge, type Inbound } from './services/bridge'
import {
  cloudClient,
  type CloudProfile,
  type CloudProject,
  type SearchHit,
  formatBytes,
  type CloudArtifact,
  type CloudEventEnvelope,
} from './services/cloudClient'
import type {
  ActiveRoute,
  AttachmentItem,
  AutomationRoutine,
  Bot,
  BotShape,
  ChatMessage,
  ComputerStep,
  LibraryFile,
  ProjectItem,
  QuickConversation,
} from './types'

function formatLocalTime() {
  return new Date().toLocaleString('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' })
}

function formatPhoneReply(res: Awaited<ReturnType<typeof unifiedBridge.dispatch>>): string {
  const detail = (res.reason || '').trim()
  if (res.source === 'native-android' && res.status === 'succeeded') {
    return detail || '手机已完成操作'
  }
  if (res.status === 'cancelled') {
    return detail || '手机任务已取消'
  }
  if (res.status === 'needs_permission') {
    return detail || '手机操作需要无障碍服务或应用权限，请开启后重试'
  }
  if (res.status === 'unknown') {
    if (!detail) return '未确认手机执行结果，请检查手机当前界面'
    return /未确认|未能确认/.test(detail) ? detail : `未确认执行结果：${detail}`
  }
  if (!detail) return '手机任务未完成，请核对手机状态后重试'
  return /失败|未完成|未能|需要|已取消|权限|请先|交给你|不替你/.test(detail)
    ? detail
    : `手机未完成：${detail}`
}

function formatTimeShort(tsSec?: number): string {
  const d = tsSec ? new Date(tsSec * 1000) : new Date()
  return d.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })
}

function mapCloudAttachment(a: CloudArtifact): AttachmentItem {
  const kind: AttachmentItem['kind'] =
    a.kind === 'image'
      ? 'image'
      : a.kind === 'spreadsheet'
        ? 'spreadsheet'
        : a.name.toLowerCase().endsWith('.pdf')
          ? 'pdf'
          : a.name.toLowerCase().endsWith('.py') || a.name.toLowerCase().endsWith('.json')
            ? 'code'
            : 'doc'
  return {
    id: a.id,
    name: a.name,
    kind,
    size: formatBytes(a.size_bytes),
    downloadUrl: cloudClient.artifactDownloadUrl(a.id),
    mimeType: a.mime_type,
  }
}

function mapCloudArtifactToLibrary(a: CloudArtifact): LibraryFile {
  const mapped = mapCloudAttachment(a)
  const accent =
    mapped.kind === 'image'
      ? '#007AFF'
      : mapped.kind === 'spreadsheet'
        ? '#28A745'
        : mapped.kind === 'pdf'
          ? '#FF3B30'
          : '#111113'
  return {
    id: a.id,
    title: a.name,
    seriesId: a.series_id, version: a.version,
    kind: mapped.kind,
    botId: a.bot_id || 'bot-guide',
    createdAt: formatTimeShort(a.created_at),
    size: mapped.size,
    tag: a.kind === 'image' ? '云端图表' : a.kind === 'spreadsheet' ? '数据表格' : '云端产物',
    accent,
    excerpt: a.excerpt || a.rel_path,
    projectId: a.project_id,
    threadId: a.thread_id,
    downloadUrl: mapped.downloadUrl,
    mimeType: a.mime_type,
  }
}

function workflowData(raw: Record<string, unknown>) {
  const args = raw.args as Record<string, unknown> | undefined
  type Card = NonNullable<ChatMessage['approvalCard']>
  return {
    mail: args?.tool === 'email_send' ? raw.args as Card['mail'] : undefined,
    proposal: args?.tool === 'routine_propose' ? raw.args as Card['proposal'] : undefined,
  }
}

function mapCloudMessage(raw: Record<string, unknown>): ChatMessage {
  const meta = (raw.meta || {}) as Record<string, unknown>
  const rawSteps = (meta.computerSteps as Array<Record<string, unknown>> | undefined) || []
  const computerSteps: ComputerStep[] | undefined = rawSteps.length
    ? rawSteps.map((s, idx) => ({
        child_run_id: s.child_run_id as string | undefined,
        child_bot: s.child_bot as string | undefined,
        child_outcome: s.child_outcome as string | undefined,
        child_steps: s.child_steps as ComputerStep[] | undefined,
        child_files: s.child_files as ComputerStep['child_files'],
        id: String(s.id || `st-${idx}`),
        label: String(s.label || s.tool || '步骤'),
        detail: s.detail ? String(s.detail) : undefined,
        status: (s.status as ComputerStep['status']) || 'done',
      }))
    : undefined

  const rawAtts = (meta.attachments as CloudArtifact[] | undefined) || []
  const attachments: AttachmentItem[] | undefined = rawAtts.length
    ? rawAtts.map(mapCloudAttachment)
    : undefined

  let approvalCard: ChatMessage['approvalCard']
  const rawAppr = meta.approvalCard as Record<string, unknown> | undefined
  if (rawAppr) {
    const k = String(rawAppr.kind || 'command')
    approvalCard = {
      id: String(rawAppr.id || ''),
      kind: (['login', 'command', 'send', 'payment', 'file', 'shell', 'phone'].includes(k)
        ? k
        : 'command') as NonNullable<ChatMessage['approvalCard']>['kind'],
      title: String(rawAppr.title || '需要你确认'),
      description: String(rawAppr.description || ''),
      meta: String(rawAppr.meta || ''),
      status: (rawAppr.status as 'pending' | 'approved' | 'rejected' | 'expired') || 'pending',
      revision: Number(rawAppr.revision || 1),
      ...workflowData(rawAppr),
      actionLabel: k === 'login' ? '接管电脑' : k === 'routine' ? '启用' : '批准执行',
      secondaryLabel: '拒绝',
    }
  }

  const rawTakeover = meta.takeoverRequest as Record<string, unknown> | undefined
  if (!approvalCard && rawTakeover) {
    approvalCard = {
      id: `takeover-${String(raw.id || Date.now())}`,
      kind: 'login',
      title: '需要你在手机上接管云电脑',
      description: String(raw.content || '请点击下方进入云电脑实时画面完成登录或验证，完成后交还给 Bot。'),
      meta: String(rawTakeover.url || '云端 Chromium · 接管时 Bot 自动暂停'),
      status: rawTakeover.status === 'handed_back' ? 'approved' : rawTakeover.status === 'expired' ? 'expired' : 'pending',
      actionLabel: '接管电脑',
      secondaryLabel: '稍后处理',
    }
  }

  return {
    id: String(raw.id || `m-${Date.now()}`),
    botId: String(raw.bot_id || 'bot-guide'),
    role: raw.role === 'user' ? 'user' : 'bot',
    content: String(raw.content || ''),
    timestamp: formatTimeShort(typeof raw.created_at === 'number' ? raw.created_at : undefined),
    computerSteps,
    attachments,
    approvalCard,
    secureStoreCard: meta.secureStoreCard as ChatMessage['secureStoreCard'],
    skillDraft: meta.skillDraft as ChatMessage['skillDraft'],
    isLiveComputerLink: Boolean(meta.isLiveComputerLink),
  }
}

function mapCloudBot(raw: Record<string, unknown>, computer?: Record<string, unknown>): Bot {
  const existing = INITIAL_BOTS.find((b) => b.id === raw.id)
  return {
    id: String(raw.id),
    name: String(raw.name || 'Bot'),
    shape: (raw.shape as BotShape) || existing?.shape || 'circle',
    color: String(raw.color || existing?.color || '#111111'),
    eyeTilt: typeof raw.eye_tilt === 'number' ? raw.eye_tilt : 0,
    isPrimary: Boolean(raw.is_primary),
    status: (raw.status as Bot['status']) || 'idle',
    statusText: String(raw.status_text || '云端电脑持续待命中'),
    preview: String(raw.preview || existing?.preview || '随时交办任务'),
    updatedAt: formatTimeShort(typeof raw.updated_at === 'number' ? raw.updated_at : undefined),
    instructions: String(raw.system_prompt ?? ''),
    connectedApps: Array.isArray(raw.connected_apps) ? raw.connected_apps : [],
    memory: Array.isArray(raw.memory) ? raw.memory : [],
    autoReview: raw.auto_review !== false,
    computer: {
      isRunning: raw.status === 'working' || Boolean(computer?.running),
      activeApp: String(computer?.title || '云端持久工作站'),
      currentUrl: String(computer?.url || 'cloud-vm://workspace'),
      statusLabel: String(raw.status_text || '云端电脑持续待命中'),
      cpuPercent: raw.status === 'working' ? 38 : 6,
      memoryText: '持久运行中',
      diskText: '/workspace',
      screenTitle: String(computer?.title || `${raw.name} 云端电脑`),
      screenSubtitle: String(computer?.url || '持久保存文件与浏览器登录态'),
      terminalLines: existing?.computer.terminalLines || ['zivora@cloud-vm:~$ ready'],
      needsHumanTakeover: raw.status === 'needs_attention',
    },
  }
}

const EXPLICIT_CLOUD_RE =
  /在电脑上|在云电脑|用电脑|云端电脑|电脑上|电脑里|云浏览器|在pc上|电脑打开/i
const EXPLICIT_PHONE_RE =
  /在手机上|用手机|手机上|手机里|手机打开|帮我手机|在安卓上|本机打开|用本机/i
// Cloud-first work: tables/docs/files/code/email/login/web-browser/scheduled monitoring
const CLOUD_WORK_RE =
  /excel|xlsx?|csv|pdf|word|docx?|pptx?|做表|表格|图表|文档|报告|简历|代码|脚本|python|发邮件|邮件|邮箱|网页|网站|浏览器|网址|https?:\/\/|定时|监控|盯盘|调研|对比表|总结|整理成/i
const CLOUD_LOGIN_RE =
  /登录|登入|注册|扫码|二维码|账号密码|密码箱|验证码/i
// Phone-native system controls & "去某App/某地方做什么"
const PHONE_SYSTEM_RE =
  /手电筒|闹钟|倒计时|计时器|音量|亮度|电量|蓝牙|wifi|飞行模式|截屏|拍张照|打开相机|打开相册|打开设置|打电话|拨打|发短信|导航到|导航去|暂停音乐|播放音乐|下一首|上一首|静音|震动|提醒我/i
const PHONE_APP_NAMES =
  '微信|QQ|美团|饿了么|淘宝|天猫|拼多多|京东|小红书|抖音|快手|B站|哔哩哔哩|高德(?:地图)?|百度地图|滴滴|支付宝|铁路12306|12306|携程|去哪儿|飞猪|大众点评|网易云(?:音乐)?|QQ音乐|酷狗|微博|知乎|闲鱼|盒马|叮咚|山姆|星巴克|瑞幸|麦当劳|肯德基|钉钉|飞书|企业微信|相册|相机|短信|电话|设置|计算器|备忘录|日历'
const PHONE_GO_APP_RE = new RegExp(
  `(?:去|到|打开|启动|进|进去|帮我开|开一下|用).{0,6}(?:${PHONE_APP_NAMES})|(?:${PHONE_APP_NAMES}).{0,6}(?:打开|搜|查|买|订|点|发|看|找)`,
  'i',
)
const PHONE_LIFE_ACTION_RE =
  /点外卖|打车|打个车|叫车|发微信|回微信|看微信|刷抖音|刷小红书|加购|查快递|查订单|扫一扫|出示付款码|出示乘车码/i

function shouldRouteToPhone(
  rawText: string,
  targetMode: ChatTargetMode,
  hasFiles: boolean,
  isNativeAndroid: boolean,
): boolean {
  // Pinned to Cloud Computer -> NEVER route to phone
  if (targetMode === 'computer') return false
  if (targetMode === 'phone') return true
  if (!isNativeAndroid || hasFiles) return false
  const text = rawText.trim()
  if (!text) return false

  const explicitPhone = EXPLICIT_PHONE_RE.test(text)
  const explicitCloud = EXPLICIT_CLOUD_RE.test(text)
  const wantsCloudWork = CLOUD_WORK_RE.test(text)
  const wantsCloudLogin = CLOUD_LOGIN_RE.test(text)

  // Priority 1: Explicit user device mention
  if (explicitCloud && !explicitPhone) return false
  if (explicitPhone) {
    return !wantsCloudWork
  }

  // Priority 2: Tables, docs, emails, logins, websites -> always Cloud Computer
  if (wantsCloudWork || wantsCloudLogin) return false

  // Priority 3: Going to a mobile App / place to do something, or phone system control -> Phone
  if (PHONE_SYSTEM_RE.test(text) || PHONE_GO_APP_RE.test(text) || PHONE_LIFE_ACTION_RE.test(text)) {
    return true
  }

  // Default: Cloud Computer (direct queries, research, chat, etc.)
  return false
}

function mapProject(p: CloudProject): ProjectItem {
  return {
    id: p.id, name: p.name, description: p.description, color: p.color,
    botIds: p.bot_ids || [], fileCount: p.file_count || 0,
    updatedAt: formatTimeShort(p.updated_at), memoryNote: p.pinned_memory_md,
  }
}

function mapRoutine(a: Record<string, unknown>): AutomationRoutine {
  const schedule = !a.trigger_type || a.trigger_type === 'schedule'
  const time = (value: unknown) => new Date(Number(value) * 1000).toLocaleString('zh-CN', {
    month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit',
  })
  return {
    id: String(a.id), name: String(a.title), botId: String(a.bot_id),
    schedule: String(a.schedule_label || a.schedule_cron),
    triggerType: schedule ? 'schedule' : 'event',
    eventType: schedule ? undefined : a.trigger_type as AutomationRoutine['eventType'],
    hookToken: String(a.hook_token || ''), enabled: Boolean(a.enabled),
    lastRun: a.last_run_at ? time(a.last_run_at) : '尚未运行',
    nextRun: a.next_run_at ? time(a.next_run_at) : '等待触发',
    description: String(a.description || a.prompt || ''),
    lastResult: a.last_status === 'running' ? '正在运行…' : String(a.last_run_summary || '等待首次触发'),
    lastStatus: String(a.last_status), runCount: Number(a.run_count),
  }
}

interface LiveRun {
  id: string
  steps: ComputerStep[]
  partial: string
}

function mapQuickThread(thread: Record<string, unknown>): QuickConversation {
  return {
    id: String(thread.id),
    projectId: thread.project_id as string | undefined,
    botId: String(thread.bot_id || 'bot-guide'),
    title: String(thread.title || '新对话'),
    dateLabel: new Date(Number(thread.updated_at) * 1000).toLocaleString('zh-CN', {
      month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit',
    }),
    archived: Boolean(thread.archived),
    pinned: Boolean(thread.pinned),
    messages: ((thread.messages || []) as Record<string, unknown>[]).map(mapCloudMessage),
  }
}

function upsertConversation(prev: QuickConversation[], thread: QuickConversation) {
  const existing = prev.find((c) => c.id === thread.id)
  const updated = { ...thread, messages: existing?.messages ?? thread.messages }
  return [updated, ...prev.filter((c) => c.id !== thread.id)].sort((a, b) => Number(!!b.pinned) - Number(!!a.pinned))
}

export function App() {
  const [startingDesk,setStartingDesk]=useState(unifiedBridge.isNativeAndroid())
  const [desk,setDesk] = useState<{key:string;text:string;files?:Inbound['files']} | null>(null)
  const openDesk=(text='',files?:Inbound['files'])=>setDesk({key:crypto.randomUUID(),text,files})
  useEffect(()=>{
    if (unifiedBridge.isNativeAndroid()) void unifiedBridge.modelInfo().then(info=>{
      if(info.standalone)setDesk(current=>current??{key:'home',text:''})
    }).finally(()=>setStartingDesk(false))
  },[])
  const [route, setRoute] = useState<ActiveRoute>({ view: 'home' })
  const [lastBotId, setLastBotId] = useState<string>('bot-guide')

  const [cloudConnected, setCloudConnected] = useState(false)
  const [bots, setBots] = useState<Bot[]>(INITIAL_BOTS)
  const [messagesByBot, setMessagesByBot] =
    useState<Record<string, ChatMessage[]>>(INITIAL_MESSAGES)
  const [conversations, setConversations] =
    useState<QuickConversation[]>([])
  const { chats: localChats, setChats: setLocalChats, saveError } = useLocalChats()
  const [automations, setAutomations] =
    useState<AutomationRoutine[]>([])
  const [libraryFiles, setLibraryFiles] =
    useState<LibraryFile[]>([])
  const [projects, setProjects] = useState<ProjectItem[]>([])
  const [profile, setProfile] = useState<CloudProfile>({
    profile_name: '个人工作站', profile_avatar_text: '个人', profile_subtitle: 'Zivora',
  })


  const [runs, setRuns] = useState<Record<string, LiveRun>>({})
  const [snapshot, setSnapshot] = useState(0)
  const lastEvent = useRef(0)
  const hydration = useRef(0)
  const [summaryOnly, setSummaryOnly] = useState(false)
  const [pendingCount, setPendingCount] = useState(0)
  const [autoCount, setAutoCount] = useState(0)
  const [pending, setPending] = useState<Awaited<ReturnType<typeof cloudClient.attention>> | null>(null)
  const refreshAttention = useCallback((open = false) => {
    void cloudClient.attention().then(items => {
      setPendingCount(items.length)
      setPending(prev => open || prev ? items : null)
    }).catch(() => { if (open) window.alert('待办加载失败') })
  }, [])
  const [computerModal, setComputerModal] = useState<{
    botId: string
    takeover: boolean
  } | null>(null)
  const [voiceCallBotId, setVoiceCallBotId] = useState<string | null>(null)
  const [botEditor, setBotEditor] = useState<
    { mode: 'create' } | { mode: 'edit'; botId: string } | null
  >(null)

  const sseStopRef = useRef<(() => void) | null>(null)
  const phoneWsRef = useRef<WebSocket | null>(null)

  const refreshWorkspace = useCallback(async () => {
    const [projectData, artifacts] = await Promise.all([cloudClient.listProjects(), cloudClient.listArtifacts()])
    setProjects(projectData.projects.map(mapProject))
    setLibraryFiles(artifacts.artifacts.map(mapCloudArtifactToLibrary))
  }, [])

  const hydrateFromCloud = useCallback(async () => {
    if (!cloudClient.isConfigured()) {
      setCloudConnected(false)
      return
    }
    const generation = ++hydration.current
    try {
      const data = await cloudClient.bootstrap()
      if (generation !== hydration.current) return
      const summary = Array.isArray(data.threads)
      const all = (data.threads || []) as Record<string, unknown>[]
      const threads = summary ? all.filter(t => t.kind !== 'bot') : [
        ...(data.quick_threads as Record<string, unknown>[] || []),
        ...(data.project_threads as Record<string, unknown>[] || [])]
      sseStopRef.current?.()
      flushSync(() => {
        setSummaryOnly(summary)
        setPendingCount(Number(data.pending_count || 0))
        setAutoCount(Number(data.active_automations || 0))
        setCloudConnected(true)
        setConversations(prev => threads.map(t => {
          const next = mapQuickThread(t)
          if (summary) next.messages = prev.find(c => c.id === next.id)?.messages || []
          return next
        }))
        const active = (data.active_runs || []) as (LiveRun & { thread_id: string; status?: string })[]
        setRuns(Object.fromEntries(active.map((run) => [run.thread_id,
          { ...run, partial: run.partial || '', steps: run.steps || [] }])))
        if (data.profile) setProfile(data.profile as CloudProfile)

        const computer = (data.computer || {}) as Record<string, unknown>
        const rawBots = (data.bots as Array<Record<string, unknown>> | undefined) || []
        if (rawBots.length > 0) {
          setBots(rawBots.map((b) => {
            const bot = mapCloudBot(b, computer)
            if (summary) bot.preview = String(all.find(t => t.id === b.thread_id)?.preview || bot.statusText)
            bot.computer.needsHumanTakeover = active.some((run) =>
              run.thread_id === 'thread-' + bot.id && run.status === 'waiting_takeover')
            return bot
          }))
        }

        if (summary) return
        const rawMsgsByBot = (data.messages_by_bot || {}) as Record<string, Array<Record<string, unknown>>>
        const nextMsgs: Record<string, ChatMessage[]> = {}
        for (const [bid, list] of Object.entries(rawMsgsByBot)) {
          nextMsgs[bid] = list.map(mapCloudMessage)
        }
        setMessagesByBot(nextMsgs)

        const rawArtifacts = (data.artifacts as CloudArtifact[] | undefined) || []
        setLibraryFiles(rawArtifacts.map(mapCloudArtifactToLibrary))

        setProjects(((data.projects || []) as CloudProject[]).map(mapProject))

        const rawAutos = (data.automations as Array<Record<string, unknown>> | undefined) || []
        setAutomations(rawAutos.map(mapRoutine))
      })
      if (typeof data.last_seq === 'number') {
        lastEvent.current = data.last_seq
        cloudClient.setLastSeq(data.last_seq, true)
      }
      setSnapshot(v => v + 1)
    } catch {
      if (generation === hydration.current) {
        setCloudConnected(false)
        if (cloudClient.getToken()) window.setTimeout(() => {
          if (generation === hydration.current) void hydrateFromCloud()
        }, 8000)
      }
    }
  }, [])

  const handleCloudEvent = useCallback((ev: CloudEventEnvelope) => {
    if (ev.seq <= lastEvent.current) return
    if (['run.started', 'run.failed', 'approval.required', 'approval.resolved', 'takeover.required',
      'takeover.resolved', 'run.completed', 'run.cancelled'].includes(ev.type)) refreshAttention()
    const payload = ev.payload || {}
    if (ev.type === 'automation.updated') {
      void cloudClient.listAutomations().then(({ automations }) => { setAutomations(automations.map(mapRoutine)); setAutoCount(automations.filter(a => a.enabled).length) }).catch(() => {})
      return
    }
    const tid = ev.thread_id
    const quick = tid.startsWith('conv-')
    if (ev.type === 'thread.deleted' && quick) {
      setConversations((prev) => prev.filter((c) => c.id !== tid))
      setRoute((r) => r.view === 'quick-chat' && r.conversationId === tid ? { view: 'home' } : r)
      return
    }
    if (ev.type === 'thread.updated' && quick && payload.thread) {
      const thread = mapQuickThread(payload.thread as Record<string, unknown>)
      setConversations((prev) => upsertConversation(prev, thread))
      return
    }

    const finished = ['run.completed', 'run.cancelled', 'run.failed'].includes(ev.type)
    if (ev.run_id && (finished || ['run.started', 'run.step', 'run.steps.updated', 'message.delta'].includes(ev.type))) {
      const id = ev.run_id
      setRuns((prev) => {
        const current = prev[tid]
        if (finished) {
          if (current?.id !== id) return prev
          const next = { ...prev }
          delete next[tid]
          return next
        }
        const run = current?.id === id ? { ...current } : { id, steps: [], partial: '' }
        if (ev.type === 'message.delta') {
          run.partial = (payload.reset ? '' : run.partial) + String(payload.delta || '')
        } else if (ev.type === 'run.steps.updated') {
          run.steps = payload.steps as ComputerStep[]
        } else if (ev.type === 'run.step') {
          const step = payload.step as ComputerStep
          run.steps = [...run.steps.filter((item) => item.id !== step.id), step]
        }
        return { ...prev, [tid]: run }
      })
      if (quick && ev.type !== 'run.cancelled') return
    }
    if (ev.type === 'run.cancelled' || ev.type === 'approval.resolved' || ev.type === 'approval.updated') {
      const approval = payload.approval as { id: string; revision: number; status: 'approved' | 'rejected' | 'expired' | 'pending' } | undefined
      const update = (list: ChatMessage[]) => list.map((msg) => {
        const card = msg.approvalCard
        if (!card || card.status !== 'pending' || (approval && card.id !== approval.id)) return msg
        return { ...msg, approvalCard: { ...card, ...(approval && { ...workflowData(approval), revision: approval.revision }), status: approval?.status ?? 'rejected' as const } }
      })
      if (quick) {
        setConversations((prev) => prev.map((c) => c.id === tid ? { ...c, messages: update(c.messages) } : c))
      } else {
        const bid = tid.slice('thread-'.length)
        setMessagesByBot((prev) => ({ ...prev, [bid]: update(prev[bid] || []) }))
      }
    }
    if (ev.type === 'message.updated' && payload.message) {
      const msg = mapCloudMessage(payload.message as Record<string, unknown>)
      if (quick) {
        setConversations((prev) =>
          prev.map((c) => (c.id === tid ? { ...c, messages: c.messages.map((m) => (m.id === msg.id ? msg : m)) } : c)),
        )
      } else {
        const bid = tid.slice('thread-'.length)
        setMessagesByBot((prev) => ({
          ...prev,
          [bid]: (prev[bid] || []).map((m) => (m.id === msg.id ? msg : m)),
        }))
      }
      return
    }
    if (ev.type === 'message.created' && payload.message) {
      const msg = mapCloudMessage(payload.message as Record<string, unknown>)
      if (quick) {
        setConversations((prev) => {
          const conv = prev.find((c) => c.id === tid)
          if (!conv || conv.messages.some((m) => m.id === msg.id)) return prev
          return upsertConversation(prev, { ...conv, dateLabel: '刚刚' }).map((c) =>
            c.id === tid ? { ...c, messages: [...c.messages, msg] } : c)
        })
        return
      }
      setMessagesByBot((prev) => {
        const list = prev[msg.botId] || []
        if (list.some((x) => x.id === msg.id)) return prev
        return { ...prev, [msg.botId]: [...list, msg] }
      })
      setBots((prev) =>
        prev.map((b) =>
          b.id === msg.botId
            ? {
                ...b,
                preview: msg.content.replace(/\n+/g, ' ').slice(0, 38),
                updatedAt: msg.timestamp,
              }
            : b,
        ),
      )
      return
    }

    if (ev.type === 'run.started') {
      const bid = String(payload.bot_id || '')
      if (bid) {
        setBots((prev) =>
          prev.map((b) =>
            b.id === bid
              ? { ...b, status: 'working', statusText: '正在云端电脑上推进…', computer: { ...b.computer, isRunning: true } }
              : b,
          ),
        )
      }
      return
    }

    if (ev.type === 'run.step') {
      const step = (payload.step || {}) as Record<string, unknown>
      const label = String(step.label || '')
      const bid = ev.thread_id.startsWith('thread-') ? ev.thread_id.slice('thread-'.length) : ''
      if (bid && label) {
        setBots((prev) =>
          prev.map((b) =>
            b.id === bid
              ? {
                  ...b,
                  status: 'working',
                  statusText: label,
                  computer: {
                    ...b.computer,
                    isRunning: true,
                    terminalLines: [...b.computer.terminalLines.slice(-14), `> ${label}`],
                  },
                }
              : b,
          ),
        )
      }
      return
    }

    if (ev.type === 'artifact.ready' && payload.artifact) {
      const libItem = mapCloudArtifactToLibrary(payload.artifact as CloudArtifact)
      if (libItem.projectId) void refreshWorkspace().catch(() => {})
      setLibraryFiles((prev) => (prev.some((f) => f.id === libItem.id) ? prev : [libItem, ...prev]))
      return
    }

    if (ev.type === 'approval.required' || ev.type === 'takeover.required') {
      const bid = ev.thread_id.startsWith('thread-') ? ev.thread_id.slice('thread-'.length) : ''
      if (bid) {
        setBots((prev) =>
          prev.map((b) =>
            b.id === bid
              ? {
                  ...b,
                  status: 'needs_attention',
                  statusText: ev.type === 'takeover.required' ? '需要你手机接管屏幕' : '等待你批准敏感操作',
                  computer: { ...b.computer, needsHumanTakeover: ev.type === 'takeover.required' },
                }
              : b,
          ),
        )
      }
      return
    }

    if (finished) {
      const bid =
        String(payload.bot_id || '') ||
        (ev.thread_id.startsWith('thread-') ? ev.thread_id.slice('thread-'.length) : '')
      if (bid) {
        setBots((prev) =>
          prev.map((b) =>
            b.id === bid
              ? {
                  ...b,
                  status: 'idle',
                  statusText: ev.type === 'run.cancelled' ? '任务已停止' : '云端电脑持续待命中',
                  computer: { ...b.computer, isRunning: false, needsHumanTakeover: false },
                }
              : b,
          ),
        )
      }
    }
  }, [refreshWorkspace, refreshAttention])

  // Initial Cloud Computer bootstrap + SSE catchup + Phone Bridge WebSocket
  useEffect(() => {
    void hydrateFromCloud()
    return () => { ++hydration.current }
  }, [hydrateFromCloud])

  useEffect(() => {
    if (!cloudConnected || !cloudClient.isConfigured() || !snapshot) return

    sseStopRef.current?.()
    sseStopRef.current = cloudClient.subscribeEvents(ev => {
      if (ev.type === 'resync_required') { void hydrateFromCloud(); return }
      flushSync(() => handleCloudEvent(ev))
      lastEvent.current = Math.max(lastEvent.current, ev.seq)
    })
    return () => sseStopRef.current?.()
  }, [cloudConnected, handleCloudEvent, snapshot, hydrateFromCloud])

  useEffect(() => {
    if (!cloudConnected || !cloudClient.isConfigured()) return

    // Bidirectional Phone Bridge WS (notifications + Cloud -> Phone commands)
    let dead = false
    const connectPhoneBridge = () => {
      if (dead || !cloudClient.isConfigured()) return
      try {
        const ws = new WebSocket(cloudClient.phoneBridgeWsUrl())
        phoneWsRef.current = ws
        ws.onopen = async () => {
          const hello = await unifiedBridge.phoneHello()
          if (!dead && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(hello))
        }
        ws.onmessage = async (ev) => {
          if (dead || phoneWsRef.current !== ws) return
          try {
            const msg = JSON.parse(String(ev.data)) as Record<string, unknown>
            if (msg.type === 'notification') {
              const ok = await unifiedBridge.showSystemNotification(msg, cloudClient.getServerUrl())
              if (ok && !dead && ws.readyState === WebSocket.OPEN)
                ws.send(JSON.stringify({ type: 'notification_ack', id: msg.id }))
            } else if (msg.type === 'permission_required' && unifiedBridge.isNativeAndroid()) {
              if (window.confirm('手机操作需要无障碍服务，前往开启？')) await unifiedBridge.openAccessibilitySettings()
            } else if (msg.type === 'phone_tool_request' && unifiedBridge.isNativeAndroid()) {
              const id = String(msg.command_id || '')
              const text = String(msg.command_text || '')
              if (!id || !text) return
              const report = (status: string, reason = '', turn_id = '', checked = false, replayed = false) => {
                if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({
                  type: 'phone_tool_response', command_id: id, result: { status, reason, turn_id, checked, replayed },
                }))
              }
              const deviceId=(await unifiedBridge.phoneHello()).device_id
              const active=()=>!dead&&phoneWsRef.current===ws&&ws.readyState===WebSocket.OPEN&&document.visibilityState==='visible'
              if (msg.device_id!==deviceId||!active()||!window.confirm(
                '工作电脑请求操作这部手机\n\n'+text+'\n\nMobile Use 可能将界面文字交给已配置的模型。只返回状态和回执编号，结果另行确认。')||!active()) {
                report('cancelled','原手机未同意操作。')
                return
              }
              const res = await unifiedBridge.dispatch(text, 'bot-guide', true, id, report)
              if(res.command_id!==id){report('unknown');return}
              const rows=res.turn_id?(await unifiedBridge.actionLog()).items:[]
              const record=rows.find(r=>r.id===res.turn_id&&!r.private)
              const proof=record?.detail||''
              const shared=proof&&active()&&window.confirm('把这项结果发回工作电脑？\n\n'+proof)
              report(res.status||'unknown',shared?proof:'仅返回执行状态',record?.id,!!record?.checked,!!res.replayed)
              if (res.status === 'needs_permission' && window.confirm('权限不足，前往无障碍设置？')) {
                await unifiedBridge.openAccessibilitySettings()
              }
            }
          } catch {
            // ignore
          }
        }
        ws.onclose = () => {
          if (!dead) setTimeout(connectPhoneBridge, 4000)
        }
      } catch {
        // ignore
      }
    }
    connectPhoneBridge()

    const onVisible = () => {
      if (document.visibilityState === 'visible') {
        if (unifiedBridge.isNativeAndroid()) void unifiedBridge.getStatus().then((status) => {
          const ws = phoneWsRef.current
          if (ws?.readyState === WebSocket.OPEN) ws.send(JSON.stringify({
            type: 'capabilities', accessibility_enabled: status.accessibilityEnabled,
          }))
        })
        void hydrateFromCloud()
      }
    }
    document.addEventListener('visibilitychange', onVisible)

    return () => {
      dead = true
      phoneWsRef.current?.close()
      phoneWsRef.current = null
      document.removeEventListener('visibilitychange', onVisible)
    }
  }, [cloudConnected, hydrateFromCloud])

  const activeBot = useMemo(() => {
    if (route.view === 'bot-chat') {
      return bots.find((b) => b.id === route.botId) || bots[0]
    }
    return null
  }, [route, bots])

  const activeQuickConv = useMemo(() => {
    if (route.view === 'quick-chat') {
      const list = isLocalChat(route.conversationId) ? localChats : conversations
      return list.find((c) => c.id === route.conversationId) || null
    }
    return null
  }, [route, conversations, localChats])

  const tid = activeQuickConv?.id || (activeBot ? 'thread-' + activeBot.id : '')
  const focus = route.view === 'quick-chat' || route.view === 'bot-chat' ? route.messageId : undefined
  const pageSerial = useRef(0)
  const [page, setPage] = useState({ before: '', after: '', error: false })
  const visibleMessages = activeQuickConv?.messages || (activeBot && messagesByBot[activeBot.id])
  const visibleRef = useRef(visibleMessages)
  visibleRef.current = visibleMessages
  const loadPage = useCallback(async (direction: 'before' | 'after' | 'initial', anchor = '') => {
    if (isLocalChat(tid)) return
    const serial = ++pageSerial.current
    const previous = new Set(visibleRef.current?.map(m => m.id))
    const cursor: Record<string, string> = {}
    if (anchor) cursor[direction + '_id'] = anchor
    else if (focus) cursor.around_id = focus
    try {
      const result = await cloudClient.threadMessages(tid, cursor)
      if (serial !== pageSerial.current) return
      const loaded = result.messages.map(mapCloudMessage)
      const merge = (current: ChatMessage[]) => {
        const ids = new Set(loaded.map(m => m.id))
        const kept = current.filter(m => !ids.has(m.id) && (direction !== 'initial' ||
          !previous.has(m.id) || /^(u|p)-[0-9]+$/.test(m.id)))
        return direction === 'after' ? [...kept, ...loaded] : [...loaded, ...kept]
      }
      flushSync(() => {
        if (tid.startsWith('thread-')) {
          const bid = tid.slice(7)
          setMessagesByBot(prev => ({ ...prev, [bid]: merge(prev[bid] || []) }))
        } else setConversations(prev => prev.map(c => c.id === tid ? { ...c, messages: merge(c.messages) } : c))
        setPage(old => ({
          before: direction === 'after' ? old.before : result.has_more ? loaded[0].id : '',
          after: direction === 'before' ? old.after : result.has_newer ? loaded[loaded.length - 1].id : '',
          error: false,
        }))
      })
    } catch {
      if (serial === pageSerial.current) setPage(old => ({ ...old, error: true }))
    }
  }, [tid, focus])

  useEffect(() => {
    setPage({ before: '', after: '', error: false })
    if (tid && !isLocalChat(tid) && cloudConnected && summaryOnly) void loadPage('initial')
    return () => { pageSerial.current++ }
  }, [tid, cloudConnected, summaryOnly, snapshot, loadPage])

  useEffect(() => {
    if (!cloudConnected || !summaryOnly) return
    let cancelled = false
    if (['library', 'projects'].includes(route.view)) void refreshWorkspace().catch(() => {})
    if (route.view === 'automations') void cloudClient.listAutomations().then(({automations}) => {
      if (!cancelled) { setAutomations(automations.map(mapRoutine)); setAutoCount(automations.filter(a => a.enabled).length) }
    }).catch(() => {})
    if (route.view === 'settings') void cloudClient.listBots().then(({bots}) => {
      if (!cancelled) setBots(prev => bots.map(b => {
        const mapped = mapCloudBot(b, {})
        return { ...mapped, preview: prev.find(p => p.id === mapped.id)?.preview || mapped.preview }
      }))
    }).catch(() => {})
    return () => { cancelled = true }
  }, [route.view, snapshot, cloudConnected, summaryOnly, refreshWorkspace])

  const editBot = async (botId: string) => {
    if (summaryOnly) {
      try {
        const raw = (await cloudClient.listBots()).bots.find(b => b.id === botId)
        if (!raw) throw new Error()
        setBots(prev => prev.map(bot => bot.id === botId ? { ...mapCloudBot(raw, {}), preview: bot.preview } : bot))
      } catch { window.alert('未能加载 Bot 详情，请重试'); return }
    }
    setBotEditor({ mode: 'edit', botId })
  }

  const handleOpenBot = (botId: string) => {
    setLastBotId(botId)
    setRoute({ view: 'bot-chat', botId })
  }

  const uploads = useRef(new WeakMap<File, { scope: string; id: string }>())
  const phoneBusyRef = useRef(false)
  const phoneMsgSeq = useRef(0)
  const nextPhoneMsgId = useCallback((prefix: 'u' | 'p') => {
    const seq = Math.max(Date.now(), phoneMsgSeq.current + 1)
    phoneMsgSeq.current = seq
    return `${prefix}-${seq}`
  }, [])
  const appendPhoneMessage = useCallback((
    botId: string,
    threadId: string,
    message: ChatMessage,
    titleCandidate?: string,
  ) => {
    if (isLocalChat(threadId)) {
      setLocalChats(prev => {
        const chat = prev.find(c => c.id === threadId)
        if (!chat) return prev
        return [{
          ...chat,
          title: chat.messages.length || !titleCandidate ? chat.title : titleCandidate.trim().slice(0, 22),
          dateLabel: '本机 · ' + formatLocalTime(),
          messages: [...chat.messages, message],
        }, ...prev.filter(c => c.id !== threadId)]
      })
    } else if (threadId === 'thread-' + botId) {
      setMessagesByBot((prev) => ({ ...prev, [botId]: [...(prev[botId] || []), message] }))
    } else {
      setConversations((prev) => prev.map((c) => c.id === threadId ? { ...c, messages: [...c.messages, message] } : c))
    }
  }, [setLocalChats])
  const sendChat = async (
    botId: string, threadId: string, text: string, files: File[] = [],
    targetMode: ChatTargetMode = 'auto', clientMessageId?: string,
  ): Promise<SendResult> => {
    const accepted: SendResult = { ok: true, status: 'accepted' }
    const local = isLocalChat(threadId)
    const localOnly = local || !cloudConnected
    const native = unifiedBridge.isNativeAndroid()
    // An app launch such as “打开浏览器” doesn't require a workstation.
    const localLaunch = /^(?:请|麻烦)?(?:帮我)?(?:打开|启动|进入)(?:一下)?(?:[\u4e00-\u9fff\w]{0,10}(?:浏览器|邮箱|邮件)|word|excel|ppt)(?:app)?[。！!]?$/i.test(text.trim())
    const cloudRequest = targetMode === 'computer' || files.length > 0 ||
      EXPLICIT_CLOUD_RE.test(text) || /云端|云电脑|工作站/.test(text) ||
      (CLOUD_WORK_RE.test(text) && !EXPLICIT_PHONE_RE.test(text) && !localLaunch)
    if (localOnly && cloudRequest) {
      return { ok: false, status: 'failed', error: cloudConnected
        ? '这是本机对话，请新建云端对话处理此任务'
        : '此任务需要云端电脑，请先连接工作站' }
    }
    const phone = localOnly || shouldRouteToPhone(text, targetMode, files.length > 0, native)
    if (phone) {
      if (files.length || !unifiedBridge.isNativeAndroid()) {
        return { ok: false, status: 'failed', error: '手机模式仅支持在安卓端发送文字' }
      }
      if (phoneBusyRef.current) {
        return { ok: false, status: 'failed', error: '手机正在执行其他任务，请稍后重试' }
      }
      const phoneStatus = await unifiedBridge.getStatus().catch(() => null)
      if (phoneStatus && phoneStatus.accessibilityEnabled === false) {
        if (window.confirm('手机操作需要权限，前往无障碍设置？')) {
          await unifiedBridge.openAccessibilitySettings()
        }
        return { ok: false, status: 'failed', error: '请先开启 Zivora 无障碍服务' }
      }
      if (phoneStatus && phoneStatus.isRunningL2 === true) {
        return { ok: false, status: 'failed', error: '手机正在执行其他任务，请稍后重试' }
      }

      phoneBusyRef.current = true
      const runId = 'phone-' + (clientMessageId || nextPhoneMsgId('u'))
      const userMsg: ChatMessage = {
        id: nextPhoneMsgId('u'),
        botId,
        role: 'user',
        content: text,
        timestamp: formatTimeShort(),
      }
      flushSync(() => {
        appendPhoneMessage(botId, threadId, userMsg, text)
        setRuns(prev => ({
          ...prev,
          [threadId]: {
            id: runId,
            steps: [{ id: 'phone-exec', label: '正在手机上执行…', status: 'running' }],
            partial: '',
          },
        }))
      })

      let dispatched = false
      const runPhoneCommand = () => {
        if (dispatched) return
        dispatched = true
        void unifiedBridge.dispatch(text, botId, true, clientMessageId).then(async (res) => {
          if (res.status === 'needs_permission' && window.confirm('手机操作需要权限，前往无障碍设置？')) {
            await unifiedBridge.openAccessibilitySettings()
          }
          appendPhoneMessage(botId, threadId, {
            id: nextPhoneMsgId('p'),
            botId,
            role: 'bot',
            content: formatPhoneReply(res),
            timestamp: formatTimeShort(),
          })
        }).catch(() => {
          appendPhoneMessage(botId, threadId, {
            id: nextPhoneMsgId('p'),
            botId,
            role: 'bot',
            content: '未确认手机执行结果，请检查手机当前界面',
            timestamp: formatTimeShort(),
          })
        }).finally(() => {
          phoneBusyRef.current = false
          setRuns(prev => {
            if (prev[threadId]?.id !== runId) return prev
            const next = { ...prev }
            delete next[threadId]
            return next
          })
        })
      }
      // Let WebView commit and paint the cleared input + sent user bubble before Android switches apps.
      window.requestAnimationFrame(() => window.setTimeout(runPhoneCommand, 0))
      window.setTimeout(runPhoneCommand, 50)
      return accepted
    }
    if (!cloudClient.isConfigured()) return { ok: false, status: 'failed', error: '请先连接云电脑' }
    const host = cloudClient.getServerUrl()
    const scope = host + '/' + threadId
    const ids: string[] = []
    let submitted = false
    try {
      for (const file of files) {
        if (cloudClient.getServerUrl() !== host) throw new Error('连接已切换')
        const cached = uploads.current.get(file)
        const id = cached?.scope === scope ? cached.id : (await cloudClient.uploadFile(file, threadId, botId)).id
        if (!id) throw new Error('未收到附件编号')
        uploads.current.set(file, { scope, id })
        ids.push(id)
      }
      if (cloudClient.getServerUrl() !== host) throw new Error('连接已切换')
      submitted = true
      const res = await cloudClient.sendMessage(threadId, text, ids, clientMessageId)
      if (!res.run_id || (res.mode !== 'started' && res.mode !== 'steered')) throw new Error('未确认提交')
      if (ids.length) void refreshWorkspace().catch(() => {})
      if (res.mode === 'steered') setBots((prev) => prev.map((b) => b.id === botId
        ? { ...b, status: 'working', statusText: '已收到补充要求，调整执行中…' } : b))
      return accepted
    } catch (err) {
      if (submitted && !/^HTTP 4/.test(String((err as Error).message))) {
        return { ok: false, status: 'unknown', error: '发送结果未知，请核对聊天记录后再重试' }
      }
      return { ok: false, status: 'failed', error: submitted ? '发送失败，草稿已保留' : '上传中断，附件已保留' }
    }
  }

  const openProjectThread = async (projectId: string, botId: string, existingId?: string) => {
    if (existingId) {
      setRoute({ view: 'quick-chat', conversationId: existingId })
      return
    }
    const { thread } = await cloudClient.projectThread(projectId, botId)
    const conv = mapQuickThread(thread)
    setConversations((prev) => upsertConversation(prev, conv))
    setRoute({ view: 'quick-chat', conversationId: conv.id })
  }

  const creatingQuick = useRef(false)
  const createQuick = async (botId = 'bot-guide') => {
    const createLocal = () => {
      const id = 'local-' + crypto.getRandomValues(new Uint32Array(4)).join('-')
      const chat = { id, botId, title: '本机对话', dateLabel: '本机 · ' + formatLocalTime(), messages: [] }
      setLocalChats(prev => [chat, ...prev])
      setRoute({ view: 'quick-chat', conversationId: id })
    }
    if (!cloudConnected || localBots.current.has(botId)) return createLocal()
    if (creatingQuick.current) return
    creatingQuick.current = true
    try {
      const response = await cloudClient.createQuickThread('新对话', botId)
      if (!response.thread?.id) throw new Error('未创建对话')
      const thread = mapQuickThread(response.thread)
      setConversations((prev) => upsertConversation(prev, thread))
      setRoute({ view: 'quick-chat', conversationId: thread.id })
    } catch (error) {
      if (unifiedBridge.isNativeAndroid() && !/^HTTP 4(?!01)/.test(String((error as Error).message))) {
        createLocal()
        void hydrateFromCloud()
      } else window.alert('新建对话失败，请检查云端连接')
    } finally {
      creatingQuick.current = false
    }
  }

  const deleteQuick = async (id: string) => {
    if (isLocalChat(id)) {
      setLocalChats(prev => prev.filter(c => c.id !== id))
      return
    }
    try {
      if (id.startsWith('conv-')) await cloudClient.deleteThread(id)
      setConversations((prev) => prev.filter((c) => c.id !== id))
    } catch {
      window.alert('删除失败，请检查连接并确认任务已停止')
    }
  }

  const openSearchHit = async (hit: SearchHit) => {
    if (hit.entity_type === 'artifacts') {
      setRoute({ view: 'library', file: mapCloudArtifactToLibrary(hit as SearchHit & CloudArtifact) })
    } else if (hit.entity_type === 'messages' && hit.thread_id && hit.bot_id) {
      const tid = hit.thread_id
      const bid = hit.bot_id
      const quick = hit.thread_kind === 'quick' || hit.thread_kind === 'project'
      setRoute(quick ? { view: 'quick-chat', conversationId: tid, messageId: hit.id }
        : { view: 'bot-chat', botId: bid, messageId: hit.id })
    } else if (hit.entity_type === 'projects') {
      setRoute({ view: 'projects', projectId: hit.id })
    } else if (hit.entity_type === 'automations') {
      setRoute({ view: 'automations' })
    } else if (hit.entity_type === 'skills') {
      setRoute({ view: 'settings', skillId: hit.id })
    } else if (hit.entity_type === 'memories') {
      setRoute({ view: 'settings' })
    }
  }

  const handleResolveApproval = async (
    botId: string,
    messageId: string,
    decision: 'approved' | 'rejected',
  ) => {
    const conv = conversations.find((c) => c.id === botId)
    const messages = conv?.messages || messagesByBot[botId] || []
    const apprId = messages.find((m) => m.id === messageId)?.approvalCard?.id
    if (apprId?.startsWith('appr-')) {
      try {
        await cloudClient.resolveApproval(apprId, decision)
      } catch {
        void hydrateFromCloud().catch(() => {})
        window.alert('审批未提交，请核对连接与最新任务状态')
        return
      }
    }
    const resolve = (list: ChatMessage[]) => list.map((m) =>
      m.id === messageId && m.approvalCard
        ? { ...m, approvalCard: { ...m.approvalCard, status: decision } } : m)
    if (conv) {
      setConversations((prev) => prev.map((c) =>
        c.id === botId ? { ...c, messages: resolve(c.messages) } : c))
      return
    }
    setMessagesByBot((prev) => ({ ...prev, [botId]: resolve(prev[botId] || []) }))

    setBots((prev) =>
      prev.map((b) =>
        b.id === botId
          ? {
              ...b,
              status: decision === 'approved' ? 'working' : 'idle',
              statusText: decision === 'approved' ? '已批准，继续执行中…' : '已拒绝该敏感操作',
            }
          : b,
      ),
    )
  }

  const handleHandBackComputer = () => {
    setComputerModal(null)
    void hydrateFromCloud().catch(() => {})
  }

  const localBots = useRef(new Set<string>())
  const handleSaveBot = async (data: {
    name: string
    shape: BotShape
    color: string
    instructions: string
    autoReview: boolean
    memory: string[]
  }) => {
    if (botEditor?.mode === 'create') {
      if (cloudConnected) {
        try {
          const res = await cloudClient.createBot({
            name: data.name,
            shape: data.shape,
            color: data.color,
            eye_tilt: 0,
            system_prompt: data.instructions,
            auto_review: data.autoReview,
            memory: data.memory,
          })
          const created = mapCloudBot(res.bot as Record<string, unknown>)
          setBots((prev) => [created, ...prev])
          setMessagesByBot((prev) => ({ ...prev, [created.id]: [] }))
          setBotEditor(null)
          handleOpenBot(created.id)
          return
        } catch {
          window.alert('创建失败，请检查云端连接后重试')
          return
        }
      }
      const newId = `bot-${Date.now()}`
      localBots.current.add(newId)
      const newBot: Bot = {
        id: newId,
        name: data.name,
        shape: data.shape,
        color: data.color,
        status: 'idle',
        updatedAt: formatTimeShort(),
        instructions: data.instructions,
        connectedApps: ['云端浏览器', '持久工作区'],
        memory: data.memory,
        autoReview: data.autoReview,
        computer: INITIAL_BOTS[0].computer,
      }
      setBots((prev) => [newBot, ...prev])
      setMessagesByBot((prev) => ({ ...prev, [newId]: [] }))
      setBotEditor(null)
      handleOpenBot(newId)
    } else if (botEditor?.mode === 'edit') {
      if (cloudConnected) {
        try {
          await cloudClient.updateBot(botEditor.botId, {
            name: data.name,
            shape: data.shape,
            color: data.color,
            system_prompt: data.instructions,
            auto_review: data.autoReview,
            memory: data.memory,
          })
        } catch {
          window.alert('保存失败，请检查云端连接后重试')
          return
        }
      }
      setBots((prev) =>
        prev.map((b) =>
          b.id === botEditor.botId
            ? {
                ...b,
                name: data.name,
                shape: data.shape,
                color: data.color,
                instructions: data.instructions,
                autoReview: data.autoReview,
                memory: data.memory,
              }
            : b,
        ),
      )
      setBotEditor(null)
    }
  }

  const handleDeleteBot = async (botId: string) => {
    try {
      if (!localBots.current.delete(botId)) await cloudClient.deleteBot(botId)
    } catch {
      window.alert('删除失败，机器人已保留，请检查连接和运行中的任务')
      return
    }
    setBots((prev) => prev.filter((b) => b.id !== botId))
    setBotEditor(null)
    setRoute({ view: 'home' })
  }

  const activeAutomationsCount = automations.filter((a) => a.enabled).length
  const computerModalBot = computerModal ? bots.find((b) => b.id === computerModal.botId) || null : null
  const voiceCallBot = voiceCallBotId ? bots.find((b) => b.id === voiceCallBotId) || null : null
  const editingBot = botEditor?.mode === 'edit' ? bots.find((b) => b.id === botEditor.botId) : undefined

  const call = useVoiceCall(voiceCallBot?.id, activeQuickConv?.id)
  const live = activeQuickConv ? runs[activeQuickConv.id] : activeBot ? runs['thread-' + activeBot.id] : undefined
  const quickConvAsBot: Bot | null = activeQuickConv
    ? {
        id: activeQuickConv.id,
        name: activeQuickConv.title,
        shape: 'circle',
        color: '#111113',
        status: 'idle',
        updatedAt: activeQuickConv.dateLabel,
        instructions: '',
        connectedApps: [],
        memory: [],
        autoReview: true,
        computer: INITIAL_BOTS[0].computer,
      }
    : null

  return (
    <div className="flex h-[100dvh] w-full items-center justify-center bg-[#E8E8EC] sm:p-4">
      <div className="relative flex h-full w-full flex-col overflow-hidden bg-[#F5F5F7] sm:h-[min(852px,94dvh)] sm:w-[393px] sm:rounded-[44px] sm:shadow-[0_24px_70px_rgba(0,0,0,0.18)] sm:ring-1 sm:ring-black/10">
        <div className="relative flex-1 overflow-hidden">
          {route.view === 'home' && (
            <HomeView
              profile={profile}
              cloudConnected={cloudConnected}
              onSearchHit={openSearchHit}
              bots={bots}
              conversations={[...localChats, ...conversations.filter((c) => !c.projectId)]}
              activeAutomationsCount={summaryOnly ? autoCount : activeAutomationsCount}
              pendingCount={pendingCount}
              onPending={() => refreshAttention(true)}
              onSelectBot={handleOpenBot}
              onSelectConversation={(conversationId) =>
                setRoute({ view: 'quick-chat', conversationId })
              }
              onOpenAutomations={() => setRoute({ view: 'automations' })}
              onOpenLibrary={() => setRoute({ view: 'library' })}
              onOpenProjects={() => setRoute({ view: 'projects' })}
              onOpenSettings={() => setRoute({ view: 'settings' })}
              onOpenCreateBot={() => setBotEditor({ mode: 'create' })}
              onDesk={unifiedBridge.isNativeAndroid() ? ()=>openDesk() : undefined}
              onQuickCompose={() => void createQuick()}
              onReturnLastChat={() => handleOpenBot(lastBotId)}
              onDeleteConversation={deleteQuick}
            />
          )}

          {route.view === 'bot-chat' && activeBot && (
            <ChatView
              key={activeBot.id}
              phoneOnly={!cloudConnected}
              bot={activeBot}
              threadId={'thread-' + activeBot.id}
              messages={messagesByBot[activeBot.id] || []}
              isTyping={!!live}
              activeRunId={live?.id}
              activeSteps={live?.steps}
              partial={live?.partial}
              focusMessageId={route.messageId}
              page={page}
              onPage={direction => loadPage(direction, direction === 'initial' ? '' : page[direction])}
              initialDraft={route.draft}
              onBack={() => setRoute({ view: 'home' })}
              onSendMessage={(text, files, mode, id) =>
                sendChat(activeBot.id, 'thread-' + activeBot.id, text, files, mode, id)
              }
              onCancelRun={() => {
                const rid = live?.id
                if (rid?.startsWith('phone-')) void unifiedBridge.stopPhoneTask()
                else if (rid && cloudConnected) void cloudClient.cancelRun(rid).catch(() => {})
              }}
              onNewThread={() => void createQuick(activeBot.id)}
              onOpenBotDetails={() => void editBot(activeBot.id)}
              onOpenComputer={(takeover = false) =>
                setComputerModal({ botId: activeBot.id, takeover })
              }
              onOpenVoiceCall={() => setVoiceCallBotId(activeBot.id)}
              onResolveApproval={(msgId, decision) =>
                void handleResolveApproval(activeBot.id, msgId, decision)
              }
              onCreateAutomationFromChat={() => setRoute({ view: 'automations' })}
            />
          )}

          {route.view === 'quick-chat' && activeQuickConv && quickConvAsBot && (
            <ChatView
              key={activeQuickConv.id}
              phoneOnly={isLocalChat(activeQuickConv.id) || !cloudConnected}
              localSaveError={isLocalChat(activeQuickConv.id) && saveError}
              bot={quickConvAsBot}
              threadId={activeQuickConv.id}
              messages={activeQuickConv.messages}
              isTyping={!!live}
              activeRunId={live?.id}
              activeSteps={live?.steps}
              partial={live?.partial}
              focusMessageId={route.messageId}
              page={page}
              onPage={direction => loadPage(direction, direction === 'initial' ? '' : page[direction])}
              initialDraft={route.draft}
              onCancelRun={() => {
                if (live?.id.startsWith('phone-')) void unifiedBridge.stopPhoneTask()
                else if (live && cloudConnected) void cloudClient.cancelRun(live.id).catch(() => {})
              }}
              defaultTargetMode="auto"
              onBack={() => setRoute(activeQuickConv.projectId
                ? { view: 'projects', projectId: activeQuickConv.projectId } : { view: 'home' })}
              onSendMessage={(text, files, mode, id) =>
                sendChat(activeQuickConv.botId || 'bot-guide', activeQuickConv.id, text, files, mode, id)
              }
              onNewThread={() => activeQuickConv.projectId && activeQuickConv.botId
                ? void openProjectThread(activeQuickConv.projectId, activeQuickConv.botId).catch(() => window.alert('创建失败'))
                : void createQuick(activeQuickConv.botId)}
              onOpenBotDetails={() => setRoute({ view: 'settings' })}
              onOpenComputer={(takeover = false) => setComputerModal({ botId: activeQuickConv.botId || 'bot-guide', takeover })}
              onOpenVoiceCall={() => setVoiceCallBotId(activeQuickConv.botId || 'bot-guide')}
              onResolveApproval={(msgId, decision) => void handleResolveApproval(activeQuickConv.id, msgId, decision)}
              onCreateAutomationFromChat={() => setRoute({ view: 'automations' })}
            />
          )}

          {route.view === 'automations' && (
            <AutomationsView
              automations={automations}
              bots={bots}
              onBack={() => setRoute({ view: 'home' })}
              connected={cloudConnected}
              onToggle={async (id) => {
                try {
                  await cloudClient.patchAutomation(id, { enabled: !automations.find((a) => a.id === id)?.enabled })
                } catch {
                  window.alert('未能更新任务，请检查连接')
                }
              }}
              onCreate={async (routine) => {
                const res = await cloudClient.createAutomation({
                  bot_id: routine.botId,
                  title: routine.name,
                  description: routine.description,
                  schedule_label: routine.schedule,
                  trigger_type: routine.eventType || 'schedule',
                  trigger_config: routine.triggerConfig,
                  prompt: routine.description || routine.name,
                  notify_mode: routine.triggerType === 'event' ? 'on_change' : 'always',
                })
                const item = mapRoutine(res.automation)
                setAutomations((prev) => [item, ...prev.filter((a) => a.id !== item.id)])
              }}
              onSelectBot={handleOpenBot}
            />
          )}

          {route.view === 'library' && (
            <LibraryView
              fromProject={!!route.projectId}
              initialFile={route.file}
              loadVersions={async id => (await cloudClient.versions(id)).artifacts.map(mapCloudArtifactToLibrary)}
              files={libraryFiles}
              bots={bots}
              connected={cloudConnected}
              projects={projects}
              onRefresh={refreshWorkspace}
              onBack={() => setRoute(route.projectId
                ? { view: 'projects', projectId: route.projectId } : { view: 'home' })}
              onContinue={async (file) => {
                const draft = '请基于文件《' + file.title + '》（文件 ID ' + file.id + '）继续修改：'
                let conv = conversations.find((c) => c.id === file.threadId && c.projectId === file.projectId)
                const project = projects.find((p) => p.id === file.projectId)
                if (!conv && project) {
                  const botId = project.botIds.includes(file.botId) ? file.botId : project.botIds[0]
                  if (!botId) return window.alert('请先在项目中关联机器人')
                  try {
                    const { thread } = await cloudClient.projectThread(project.id, botId)
                    const created = mapQuickThread(thread)
                    setConversations((prev) => upsertConversation(prev, created))
                    conv = created
                  } catch {
                    return window.alert('项目对话创建失败')
                  }
                }
                if (conv) setRoute({ view: 'quick-chat', conversationId: conv.id, draft })
                else setRoute({ view: 'bot-chat', botId: file.botId, draft })
              }}
            />
          )}

          {route.view === 'projects' && (
            <ProjectsView
              projects={projects}
              bots={bots}
              connected={cloudConnected}
              initialId={route.projectId}
              onRefresh={refreshWorkspace}
              onDelete={async () => { await hydrateFromCloud() }}
              onThread={openProjectThread}
              onFile={(art, projectId) => setRoute({ view: 'library', file: mapCloudArtifactToLibrary(art), projectId })}
              onBack={() => setRoute({ view: 'home' })}
            />
          )}

          {route.view === 'settings' && (
            <SettingsView
              bots={bots}
              skillId={route.skillId}
              profile={profile}
              onProfileChange={setProfile}
              cloudConnected={cloudConnected}
              onCloudReconnected={() => {
                ++hydration.current
                sseStopRef.current?.()
                const socket = phoneWsRef.current
                phoneWsRef.current = null
                if (socket) { socket.onclose = null; socket.onmessage = null; socket.close() }
                window.location.reload()
              }}
              onBack={() => setRoute({ view: 'home' })}
            />
          )}

          {pending && <div className="absolute inset-0 z-[90] flex items-end bg-black/20" onClick={() => setPending(null)}>
            <div className="max-h-[70%] w-full overflow-y-auto rounded-t-3xl bg-white/95 px-5 pb-10 pt-5 backdrop-blur-xl" onClick={e => e.stopPropagation()}>
              <div className="mb-3 flex justify-between font-semibold">待你处理 {pending.length} 项<button onClick={() => setPending(null)}>关闭</button></div>
              {pending.map(hit => <button key={hit.thread_id} className="block w-full truncate border-t py-4 text-left text-sm"
                onClick={() => { setPending(null); void openSearchHit({ ...hit, entity_type: 'messages' }) }}>
                {hit.status === 'failed' ? '失败重试' : hit.status === 'waiting_approval' ? '待审批' : '待接管'} · {hit.title}
              </button>)}
            </div>
          </div>}
          {startingDesk&&<div className="fixed inset-0 z-[150] bg-[#121212]"/>}
          {desk !== null && <LocalDesk key={desk.key} initial={desk.text} incoming={desk.files} close={()=>setDesk(null)}
            cloudBot={cloudConnected?(bots.find(b=>b.isPrimary)||bots[0])?.id:undefined} openCloud={(id,botId)=>{setDesk(null)
              void openSearchHit({entity_type:'messages',id:'',title:'',snippet:'',thread_id:id,bot_id:botId,thread_kind:'quick'})
            }}/>}
          {unifiedBridge.isNativeAndroid() && <InboundSheet onLocal={openDesk} bots={cloudConnected ? bots : []} onOpen={openSearchHit}
            onSend={(id, text, files, key) => sendChat(id, 'thread-' + id, text, files, 'computer', key)} />}
          {computerModalBot && (
            <ComputerSheet
              bot={computerModalBot}
              threadId={activeQuickConv?.id}
              runId={live?.id}
              initialTakeover={computerModal?.takeover}
              cloudConnected={cloudConnected}
              onClose={() => setComputerModal(null)}
              onHandBack={handleHandBackComputer}
            />
          )}

          {voiceCallBot && !computerModalBot && (
            <VoiceCallOverlay
              bot={voiceCallBot}
              {...call.controls}
              progress={live?.partial || live?.steps.at(-1)?.label}
              onClose={() => { call.end(); setVoiceCallBotId(null) }}
              onOpenComputer={() => {
                call.controls.onMute(true)
                setComputerModal({ botId: voiceCallBot.id, takeover: false })
              }}
            />
          )}

          {botEditor && (
            <BotEditorModal
              mode={botEditor.mode}
              bot={editingBot}
              onClose={() => setBotEditor(null)}
              onSave={(data) => void handleSaveBot(data)}
              onClear={async (bid) => {
                if (!window.confirm('确定清空此机器人的主对话？历史消息将无法恢复。')) return
                try {
                  await cloudClient.clearThread('thread-' + bid)
                  setMessagesByBot((prev) => ({ ...prev, [bid]: [] }))
                } catch {
                  window.alert('清空失败，请确认已连接且当前任务已停止')
                }
              }}
              onDelete={(bid) => void handleDeleteBot(bid)}
              onOpenComputer={
                editingBot ? () => setComputerModal({ botId: editingBot.id, takeover: false }) : undefined
              }
            />
          )}
        </div>

        <div className="pointer-events-none absolute inset-x-0 bottom-1.5 z-50 flex justify-center">
          <div className="h-[4px] w-[124px] rounded-full bg-black/80" />
        </div>
      </div>
    </div>
  )
}

export default App
