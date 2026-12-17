import React, { useEffect, useState } from 'react'
import {
  ArrowLeft,
  Bell,
  Brain,
  Globe,
  HardDrive,
  KeyRound,
  Laptop,
  Mail,
  Plug,
  Plus,
  RefreshCw,
  ShieldCheck,
  Smartphone,
  Trash2,
} from 'lucide-react'
import type { Bot } from '../types'
import { VaultPanel } from './VaultPanel'
import { SkillsPanel } from './SkillsPanel'
import { unifiedBridge, type NativePhoneStatus } from '../services/bridge'
import {
  cloudClient,
  type CloudHealth,
  type CloudProfile,
  type CloudStorage,
  type CloudMcpServer,
  type CloudMemory,
  type CloudTunnelStatus,
} from '../services/cloudClient'
import { luminousTintStyle, triggerHaptic } from '../utils/appleMotion'

interface SettingsViewProps {
  bots: Bot[]
  skillId?: string
  profile: CloudProfile
  onProfileChange: (profile: CloudProfile) => void
  cloudConnected?: boolean
  onCloudReconnected?: () => void
  onBack: () => void
}

function formatStorage(bytes: number) {
  if (bytes < 1024) return bytes + ' B'
  if (bytes < 1024 ** 2) return (bytes / 1024).toFixed(1) + ' KB'
  if (bytes < 1024 ** 3) return (bytes / 1024 ** 2).toFixed(1) + ' MB'
  return (bytes / 1024 ** 3).toFixed(1) + ' GB'
}

const API_PRESETS = [
  {
    id: 'dashscope',
    label: '阿里云百炼',
    baseUrl: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
    model: 'qwen-plus',
    visionModel: 'qwen3.8-omni-flash',
  },
  {
    id: 'deepseek',
    label: 'DeepSeek',
    baseUrl: 'https://api.deepseek.com/v1',
    model: 'deepseek-chat',
    visionModel: 'deepseek-chat',
  },
  {
    id: 'openai',
    label: 'OpenAI 兼容',
    baseUrl: 'https://api.openai.com/v1',
    model: 'gpt-4o-mini',
    visionModel: 'gpt-4o-mini',
  },
]

export const SettingsView: React.FC<SettingsViewProps> = ({
  bots,
  skillId,
  profile,
  onProfileChange,
  cloudConnected = false,
  onCloudReconnected,
  onBack,
}) => {
  const [notifyImportantOnly, setNotifyImportantOnly] = useState(true)
  const [askBeforeSensitive, setAskBeforeSensitive] = useState(true)
  const [storage, setStorage] = useState<CloudStorage | null>(null)
  const [cleaning, setCleaning] = useState(false)
  const [freed, setFreed] = useState<number | null>(null)
  const [savingPolicy, setSavingPolicy] = useState(false)

  const savePolicy = async (changes: Record<string, boolean>) => {
    triggerHaptic(8)
    setSavingPolicy(true)
    try {
      const cfg = await cloudClient.updateConfig(changes)
      setShellApproval(cfg.shell_approval)
      setAskBeforeSensitive(cfg.ask_before_sensitive)
      setNotifyImportantOnly(cfg.notify_important_only)
    } catch {
      window.alert('保存失败，请检查云端连接')
    } finally {
      setSavingPolicy(false)
    }
  }

  const editName = async () => {
    const name = window.prompt('昵称', profile.profile_name)?.trim()
    if (!name || name === profile.profile_name) return
    try {
      onProfileChange(await cloudClient.updateProfile({ profile_name: name }))
    } catch {
      window.alert('昵称保存失败，请检查云端连接')
    }
  }

  // Cloud Computer Backend Settings
  const [cloudUrl, setCloudUrl] = useState(() => cloudClient.getServerUrl())
  const [cloudToken, setCloudToken] = useState(() => cloudClient.getToken())
  const [cloudHealth, setCloudHealth] = useState<CloudHealth | null>(null)
  const [cloudBusy, setCloudBusy] = useState(false)
  const [cloudNotice, setCloudNotice] = useState<string>('')
  const [shellApproval, setShellApproval] = useState(true)
  const [browserEngine, setBrowserEngine] = useState<'browser_use' | 'builtin_cdp'>('browser_use')
  const [browserUseAvailable, setBrowserUseAvailable] = useState(true)
  const [agentEngine, setAgentEngine] = useState<'native_mcp' | 'dsh'>('native_mcp')
  const [dshInstalled, setDshInstalled] = useState(false)
  const [dshBusy, setDshBusy] = useState(false)
  const [tunnelStatus, setTunnelStatus] = useState<CloudTunnelStatus | null>(null)
  const [tunnelBusy, setTunnelBusy] = useState(false)
  const [pairingInput, setPairingInput] = useState('')
  const [mcpServers, setMcpServers] = useState<CloudMcpServer[]>([])
  const [mcpBusyId, setMcpBusyId] = useState<string | null>(null)
  const [showAddMcp, setShowAddMcp] = useState(false)
  const [newMcpName, setNewMcpName] = useState('')
  const [newMcpTransport, setNewMcpTransport] = useState<'stdio' | 'streamable-http'>('stdio')
  const [newMcpCmd, setNewMcpCmd] = useState('npx')
  const [newMcpArgs, setNewMcpArgs] = useState('-y @modelcontextprotocol/server-memory')
  const [newMcpUrl, setNewMcpUrl] = useState('')
  const [cloudHasKey, setCloudHasKey] = useState(false)
  const [memories, setMemories] = useState<CloudMemory[]>([])
  const [newMemoryText, setNewMemoryText] = useState('')
  const [showEmailForm, setShowEmailForm] = useState(false)
  const [imapHost, setImapHost] = useState('imap.qq.com')
  const [smtpHost, setSmtpHost] = useState('smtp.qq.com')
  const [emailUser, setEmailUser] = useState('')
  const [emailPass, setEmailPass] = useState('')
  const [emailStatus, setEmailStatus] = useState('unconfigured')
  const emailConfigured = emailStatus !== 'unconfigured'

  // Phone Control & L2 LLM Settings
  const [phoneStatus, setPhoneStatus] = useState<NativePhoneStatus | null>(null)
  const [baseUrl, setBaseUrl] = useState('https://dashscope.aliyuncs.com/compatible-mode/v1')
  const [model, setModel] = useState('qwen-plus')
  const [visionModel, setVisionModel] = useState('qwen3.8-omni-flash')
  const [detectedModels, setDetectedModels] = useState<string[]>([])
  const [apiKey, setApiKey] = useState('')
  const [confirmPolicy, setConfirmPolicy] = useState<'ASK_EVERY_TIME' | 'ONCE_PER_TASK'>('ASK_EVERY_TIME')
  const [l2Engine, setL2Engine] = useState<'dsh' | 'legacy'>('legacy')
  const [orbEnabled, setOrbEnabled] = useState(false)
  const [savedToast, setSavedToast] = useState('')

  const refreshPhoneStatus = () => {
    void unifiedBridge.getStatus().then((st) => {
      setPhoneStatus(st)
      setBaseUrl(st.baseUrl)
      setModel(st.model)
      setOrbEnabled(st.orbEnabled)
      if (st.confirmPolicy === 'ONCE_PER_TASK') {
        setConfirmPolicy('ONCE_PER_TASK')
      }
      if (st.l2Engine === 'dsh') {
        setL2Engine('dsh')
      } else {
        setL2Engine('legacy')
      }
    })
  }

  const refreshCloudStatus = async (overrideUrl?: string) => {
    const target = (overrideUrl ?? cloudUrl).trim()
    if (!target) {
      setCloudHealth(null)
      return
    }
    setCloudBusy(true)
    try {
      const h = await cloudClient.checkHealth(target)
      setCloudHealth(h)
      setCloudHasKey(h.has_api_key)
      const cfg = await cloudClient.getConfig().catch(() => null)
      if (cfg) {
        setAskBeforeSensitive(cfg.ask_before_sensitive ?? true)
        setNotifyImportantOnly(cfg.notify_important_only ?? true)
        setShellApproval(cfg.shell_approval)
        setCloudHasKey(cfg.has_api_key)
        setEmailStatus(cfg.email_status || (cfg.email_configured ? 'configured' : 'unconfigured'))
        if (cfg.browser_engine) setBrowserEngine(cfg.browser_engine)
        if (typeof cfg.browser_use_available === 'boolean') setBrowserUseAvailable(cfg.browser_use_available)
        if (cfg.agent_engine) setAgentEngine(cfg.agent_engine)
        if (typeof cfg.dsh_installed === 'boolean') setDshInstalled(cfg.dsh_installed)
        if (cfg.tunnel) setTunnelStatus(cfg.tunnel)
        if (cfg.vision_model) setVisionModel(cfg.vision_model)
        if (cfg.imap_host) setImapHost(cfg.imap_host)
        if (cfg.smtp_host) setSmtpHost(cfg.smtp_host)
        if (cfg.email_user) setEmailUser(cfg.email_user)
      }
      const [mems, mcps, usage] = await Promise.all([
        cloudClient.listMemories().catch(() => []),
        cloudClient.listMcpServers().catch(() => []),
        cloudClient.getStorage().catch(() => null),
      ])
      setMemories(mems)
      setMcpServers(mcps)
      setStorage(usage)
    } catch {
      setCloudHealth(null)
    } finally {
      setCloudBusy(false)
    }
  }

  useEffect(() => {
    refreshPhoneStatus()
    void refreshCloudStatus()
    const onFocus = () => refreshPhoneStatus()
    const onVisibility = () => {
      if (document.visibilityState === 'visible') refreshPhoneStatus()
    }
    window.addEventListener('focus', onFocus)
    document.addEventListener('visibilitychange', onVisibility)
    return () => {
      window.removeEventListener('focus', onFocus)
      document.removeEventListener('visibilitychange', onVisibility)
    }
  }, [])

  const handleConnectCloud = async (url = cloudUrl, token = cloudToken, code?: string) => {
    if (cloudBusy) return
    triggerHaptic(10)
    setCloudNotice('正在验证工作站…')
    setCloudBusy(true)
    try {
      await cloudClient.connect(url, token, code)
      onCloudReconnected?.()
    } catch (e) {
      setCloudHealth(null)
      setCloudNotice(`连接失败：${e instanceof Error ? e.message : '请检查服务器是否启动'}`)
    } finally {
      setCloudBusy(false)
    }
  }

  const handleSaveL2 = async () => {
    triggerHaptic(10)
    const localOK = await unifiedBridge.saveL2Config({
      baseUrl,
      model,
      apiKey: apiKey.trim() ? apiKey.trim() : undefined,
      confirmPolicy,
      l2Engine,
    })
    const local = localOK ? '本机已保存' : '本机保存失败'
    let cloud = '云端未配置'
    if (cloudClient.isConfigured()) {
      try {
        const config = await cloudClient.updateConfig({
          base_url: baseUrl, model, vision_model: visionModel,
          api_key: apiKey.trim() || undefined,
        })
        setCloudHasKey(config.has_api_key)
        cloud = '云端已保存'
      } catch {
        cloud = '云端保存失败'
      }
    }
    setSavedToast(local + ' · ' + cloud)
    setTimeout(() => setSavedToast(''), 5000)
    if (localOK && cloud !== '云端保存失败') setApiKey('')
    void unifiedBridge.getStatus().then(setPhoneStatus).catch(() => {})
  }

  const handleSaveEmailConfig = async () => {
    triggerHaptic(8)
    try {
      const c = await cloudClient.updateConfig({
        imap_host: imapHost,
        smtp_host: smtpHost,
        email_user: emailUser,
        email_pass: emailPass || undefined,
      })
      setEmailStatus(c.email_status || (c.email_configured ? 'configured' : 'unconfigured'))
      setEmailPass('')
      setShowEmailForm(false)
      setCloudNotice(c.email_configured ? '邮箱配置已保存，发信前需审批' : '邮箱尚未就绪，请补全账号和授权码')
    } catch {
      setCloudNotice('保存邮箱配置失败，请先连接云电脑')
    }
  }

  return (
    <div className="animate-slide-right relative flex h-full w-full flex-col bg-[#F2F2F7]">
      {/* Liquid Glass Top Bar */}
      <div className="safe-top-pad flex items-center justify-between px-4 pb-3">
        <button
          type="button"
          onClick={() => {
            triggerHaptic(6)
            onBack()
          }}
          aria-label="返回"
          className="liquid-glass apple-press flex h-[44px] w-[44px] items-center justify-center rounded-full text-black/85"
        >
          <ArrowLeft size={19} strokeWidth={2} />
        </button>
        <h1 className="apple-headline text-[17px] font-semibold text-black">
          设置
        </h1>
        <div className="w-[44px]" />
      </div>

      <div className="no-scrollbar flex-1 space-y-5 overflow-y-auto px-4 pb-10">
        {/* Account Card */}
        <div className="apple-card flex items-center justify-between rounded-[22px] p-4">
          <div className="flex items-center gap-3.5">
            <div
              className="flex h-12 w-12 items-center justify-center rounded-full text-[15px] font-semibold text-white shadow-sm"
              style={{
                background: 'linear-gradient(180deg, #7A5D57 0%, #5D433E 100%)',
              }}
            >
              {profile.profile_avatar_text}
            </div>
            <div>
              <button type="button" disabled={!cloudConnected} onClick={editName}
                className="apple-headline text-[16.5px] font-semibold text-black">
                {profile.profile_name}
              </button>
              <div className="mt-0.5 text-[13px] text-black/48">
                {profile.profile_subtitle}
              </div>
            </div>
          </div>
          <span className={'rounded-full px-2.5 py-1 text-[12px] font-semibold ' +
            (cloudConnected ? 'bg-[#34C759]/14 text-[#1F8A38]' : 'bg-black/5 text-black/45')}>
            {cloudConnected ? '在线' : '离线'}
          </span>
        </div>

        {/* Phone Control & L2 LLM Configuration (NEW!) */}
        <div>
          <div className="apple-caption mb-2 px-1.5 text-[13px] font-semibold text-black/50">
            手机操控与 L2 模型（原版 mobile-use）
          </div>
          <div className="apple-card space-y-3.5 rounded-[22px] p-4">
            {/* Accessibility Service Row */}
            <div className="flex items-center justify-between gap-3">
              <div className="flex items-center gap-3">
                <div className="flex h-10 w-10 items-center justify-center rounded-[14px] bg-[#007AFF]/12 text-[#0071EC]">
                  <Smartphone size={19} />
                </div>
                <div>
                  <div className="apple-headline text-[15px] font-semibold text-black">
                    Android 无障碍服务
                  </div>
                  <div className="text-[12px] text-black/48">
                    {phoneStatus?.accessibilityEnabled
                      ? `V0 运行中 · L0 ${phoneStatus.l0SkillsCount ?? 14} 技能 / ${phoneStatus.l0PagesCount ?? 15} 页面地图${phoneStatus.l1Loaded ? ' · L1 ONNX 已就绪' : ''}`
                      : '需在系统无障碍中开启“Grok Bot 手机操控”'}
                  </div>
                </div>
              </div>
              <button
                type="button"
                onClick={() => {
                  triggerHaptic(8)
                  void unifiedBridge.openAccessibilitySettings()
                }}
                className={`apple-press shrink-0 rounded-full px-3.5 py-1.5 text-[12.5px] font-semibold ${
                  phoneStatus?.accessibilityEnabled
                    ? 'bg-[#34C759]/14 text-[#1F8A38]'
                    : 'bg-black text-white'
                }`}
              >
                {phoneStatus?.accessibilityEnabled ? '已开启' : '去开启'}
              </button>
            </div>

            <div className="h-[0.5px] bg-black/[0.08]" />

            {/* Keep-Alive / Battery Optimization Whitelist Row */}
            <div className="flex items-center justify-between gap-3">
              <div className="flex items-center gap-3">
                <div className="flex h-10 w-10 items-center justify-center rounded-[14px] bg-[#34C759]/12 text-[#1F8A38]">
                  <ShieldCheck size={19} />
                </div>
                <div>
                  <div className="apple-headline text-[15px] font-semibold text-black">
                    后台常驻防杀（防掉无障碍）
                  </div>
                  <div className="text-[12px] text-black/48">
                    {phoneStatus?.batteryOptimizationIgnored
                      ? '已放行电池优化 · 退出到后台不会掉无障碍'
                      : '允许忽略电池优化，避免切后台/退应用被系统杀掉'}
                  </div>
                </div>
              </div>
              <button
                type="button"
                onClick={() => {
                  triggerHaptic(8)
                  if (phoneStatus?.batteryOptimizationIgnored) {
                    void unifiedBridge.openAppDetailsSettings()
                  } else {
                    void unifiedBridge.requestIgnoreBatteryOptimization()
                  }
                }}
                className={`apple-press shrink-0 rounded-full px-3.5 py-1.5 text-[12.5px] font-semibold ${
                  phoneStatus?.batteryOptimizationIgnored
                    ? 'bg-[#34C759]/14 text-[#1F8A38]'
                    : 'bg-black text-white'
                }`}
              >
                {phoneStatus?.batteryOptimizationIgnored ? '应用详情' : '一键放行'}
              </button>
            </div>

            <div className="h-[0.5px] bg-black/[0.08]" />

            {/* Desktop System Floating Orb Toggle */}
            <div className="flex items-center justify-between">
              <div>
                <div className="text-[14.5px] font-semibold text-black">
                  系统级桌面悬浮球
                </div>
                <div className="text-[12px] text-black/48">
                  切到美团、微信或桌面时保持可拖拽语音球
                </div>
              </div>
              <button
                type="button"
                role="switch"
                aria-checked={orbEnabled}
                data-checked={orbEnabled}
                onClick={() => {
                  triggerHaptic(8)
                  const next = !orbEnabled
                  setOrbEnabled(next)
                  void unifiedBridge.setNativeOrbVisible(next)
                }}
                className="ios-switch"
              >
                <span className="ios-switch-thumb" />
              </button>
            </div>

            <div className="h-[0.5px] bg-black/[0.08]" />

            {/* Provider Presets */}
            <div>
              <div className="mb-2 flex items-center justify-between">
                <span className="flex items-center gap-1.5 text-[12.5px] font-semibold text-black/55">
                  <KeyRound size={13} />
                  L2 规划大模型 API（OpenAI 兼容）
                </span>
                {phoneStatus?.hasApiKey && (
                  <span className="text-[11.5px] font-semibold text-[#1F8A38]">
                    已保存 Key ✓
                  </span>
                )}
              </div>

              <div className="flex gap-1.5">
                {API_PRESETS.map((p) => (
                  <button
                    key={p.id}
                    type="button"
                    onClick={() => {
                      triggerHaptic(5)
                      setBaseUrl(p.baseUrl)
                      setModel(p.model)
                      setVisionModel(p.visionModel)
                    }}
                    className={`apple-press flex-1 rounded-full py-1.5 text-[12px] font-semibold ${
                      baseUrl === p.baseUrl
                        ? 'bg-black text-white'
                        : 'bg-[#F2F2F7] text-black/68'
                    }`}
                  >
                    {p.label}
                  </button>
                ))}
              </div>

              <div className="mt-2.5 space-y-2">
                <input
                  type="text"
                  value={baseUrl}
                  onChange={(e) => setBaseUrl(e.target.value)}
                  placeholder="API Base URL（如 https://api.deepseek.com/v1）"
                  className="apple-input w-full rounded-[13px] px-3 py-2 text-[13px] text-black outline-none placeholder:text-black/38"
                />
                <input
                  type="text"
                  value={model}
                  onChange={(e) => setModel(e.target.value)}
                  placeholder="主力模型名（如 qwen-plus / qwen3.8-max）"
                  className="apple-input w-full rounded-[13px] px-3 py-2 text-[13px] text-black outline-none placeholder:text-black/38"
                />
                <input
                  type="text"
                  value={visionModel}
                  onChange={(e) => setVisionModel(e.target.value)}
                  placeholder="看图多模态模型（如 qwen3.8-omni-flash / qwen3-vl-plus）"
                  className="apple-input w-full rounded-[13px] px-3 py-2 text-[13px] text-black outline-none placeholder:text-black/38"
                />
                {cloudConnected && (
                  <div className="flex flex-wrap items-center gap-1.5">
                    <button
                      type="button"
                      onClick={async () => {
                        triggerHaptic(6)
                        const res = await cloudClient.listModels().catch(() => null)
                        if (res?.models?.length) {
                          setDetectedModels(res.models.filter((m) => /qwen|deepseek|gpt|claude|gui/i.test(m)).slice(0, 12))
                        }
                      }}
                      className="apple-press rounded-full bg-[#F2F2F7] px-3 py-1 text-[11.5px] font-semibold text-black/70"
                    >
                      探测我的可用模型
                    </button>
                    {detectedModels.map((dm) => (
                      <button
                        key={dm}
                        type="button"
                        onClick={() => {
                          if (/vl|omni|gui/i.test(dm)) setVisionModel(dm)
                          else setModel(dm)
                        }}
                        className="rounded-full bg-[#007AFF]/10 px-2.5 py-0.5 text-[11px] font-medium text-[#0071EC]"
                      >
                        {dm}
                      </button>
                    ))}
                  </div>
                )}
                <input
                  type="password"
                  value={apiKey}
                  onChange={(e) => setApiKey(e.target.value)}
                  placeholder={
                    phoneStatus?.hasApiKey
                      ? '已保存在本机安全存储（留空不修改）'
                      : '粘贴你的 API Key（sk-...）'
                  }
                  className="apple-input w-full rounded-[13px] px-3 py-2 text-[13px] text-black outline-none placeholder:text-black/38"
                />
              </div>

              {/* SafetyGate Policy */}
              <div className="mt-2.5 flex rounded-[12px] bg-[rgba(118,118,128,0.12)] p-[3px]">
                <button
                  type="button"
                  onClick={() => setConfirmPolicy('ASK_EVERY_TIME')}
                  className={`flex-1 rounded-[9px] py-1.5 text-[12.5px] font-semibold ${
                    confirmPolicy === 'ASK_EVERY_TIME'
                      ? 'bg-white text-black shadow-xs'
                      : 'text-black/55'
                  }`}
                >
                  敏感动作每次询问
                </button>
                <button
                  type="button"
                  onClick={() => setConfirmPolicy('ONCE_PER_TASK')}
                  className={`flex-1 rounded-[9px] py-1.5 text-[12.5px] font-semibold ${
                    confirmPolicy === 'ONCE_PER_TASK'
                      ? 'bg-white text-black shadow-xs'
                      : 'text-black/55'
                  }`}
                >
                  本任务确认一次
                </button>
              </div>

              {/* L2 Engine Mode Switch: Original mobile-use (Default) vs optional dsh-Go */}
              <div className="mt-2.5 flex rounded-[12px] bg-[rgba(118,118,128,0.12)] p-[3px]">
                <button
                  type="button"
                  onClick={() => setL2Engine('legacy')}
                  className={`flex-1 rounded-[9px] py-1.5 text-[12.5px] font-semibold ${
                    l2Engine === 'legacy'
                      ? 'bg-white text-black shadow-xs'
                      : 'text-black/55'
                  }`}
                >
                  原版 mobile-use（推荐）
                </button>
                <button
                  type="button"
                  onClick={() => setL2Engine('dsh')}
                  className={`flex-1 rounded-[9px] py-1.5 text-[12.5px] font-semibold ${
                    l2Engine === 'dsh'
                      ? 'bg-white text-black shadow-xs'
                      : 'text-black/55'
                  }`}
                >
                  dsh-Go（实验）
                </button>
              </div>

              <button
                type="button"
                onClick={() => void handleSaveL2()}
                className="apple-press mt-3 min-h-[42px] w-full rounded-full text-[14px] font-semibold text-white"
                style={luminousTintStyle('#18181B')}
              >
                {savedToast || '保存模型与安全门配置'}
              </button>

              <button
                type="button"
                onClick={() => {
                  triggerHaptic(6)
                  void unifiedBridge.openMobileUseSettings()
                }}
                className="apple-press mt-2 min-h-[40px] w-full rounded-full bg-[#F2F2F7] text-[13.5px] font-semibold text-black/75"
              >
                打开 Mobile-Use 原生权限、离线语音与日志页
              </button>
            </div>
          </div>
        </div>

        {/* Cloud Computer Section (Real Backend Connection + Memory + Email) */}
        <div>
          <div className="apple-caption mb-2 px-1.5 text-[13px] font-semibold text-black/50">
            Bot 的云端电脑（Grok Bot 持久工作站）
          </div>
          <div className="apple-card space-y-3 rounded-[22px] p-4">
            <div className="flex items-center justify-between gap-3">
              <div className="flex items-center gap-3">
                <div className="flex h-10 w-10 items-center justify-center rounded-[14px] bg-[#F2F2F7] text-black/85">
                  <Laptop size={19} />
                </div>
                <div>
                  <div className="apple-headline text-[15.5px] font-semibold text-black">
                    个人持久工作站
                  </div>
                  <div className="text-[12px] text-black/48">
                    {cloudHealth?.ok || cloudConnected
                      ? `已直连 · 模型 ${cloudHealth?.model || model}${cloudHasKey ? ' · Key 就绪' : ' · 请同步 API Key'}`
                      : '连接本机 Docker 或 Ubuntu 云主机（共享文件与浏览器登录态）'}
                  </div>
                </div>
              </div>
              <span
                className={`shrink-0 rounded-full px-2.5 py-1 text-[11.5px] font-semibold ${
                  cloudHealth?.ok || cloudConnected
                    ? 'bg-[#34C759]/14 text-[#1F8A38]'
                    : 'bg-black/[0.07] text-black/50'
                }`}
              >
                {cloudHealth?.ok || cloudConnected ? '在线' : '未连接'}
              </span>
            </div>

            <div className="space-y-2">
              <input
                type="text"
                value={cloudUrl}
                onChange={(e) => { setCloudUrl(e.target.value); setCloudToken("") }}
                placeholder="云电脑地址（如 http://192.168.1.100:18870 或 https://bot.xxx.com）"
                className="w-full rounded-xl bg-[#F2F2F7] px-3 py-2 text-[13px] text-black outline-none placeholder:text-black/38"
              />
              <input
                type="password"
                value={cloudToken}
                onChange={(e) => setCloudToken(e.target.value)}
                placeholder="访问令牌 Token（或使用下方配对码）"
                className="w-full rounded-xl bg-[#F2F2F7] px-3 py-2 text-[13px] text-black outline-none placeholder:text-black/38"
              />
              <div className="flex gap-1.5">
                <input
                  type="text"
                  value={pairingInput}
                  onChange={(e) => setPairingInput(e.target.value)}
                  placeholder="粘贴 5 分钟配对码 grokbot://pair?..."
                  className="min-w-0 flex-1 rounded-xl bg-[#F2F2F7] px-3 py-2 text-[12.5px] text-black outline-none placeholder:text-black/38"
                />
                <button
                  type="button"
                  onClick={() => {
                    const parsed = cloudClient.parsePairingCode(pairingInput)
                    if (!parsed) {
                      setCloudNotice('配对码格式无效，请从电脑端控制台复制 grokbot://pair?... 整行')
                      return
                    }
                    void handleConnectCloud(parsed.url, parsed.token, parsed.code)
                  }}
                  className="apple-press shrink-0 rounded-xl bg-black px-3 py-2 text-[12px] font-semibold text-white"
                >
                  一键绑定
                </button>
              </div>
              {cloudConnected && <div className="flex justify-between text-xs">
                <button onClick={() => void cloudClient.getTunnelStatus().then(async t => {
                  await navigator.clipboard.writeText(t.pairing_code)
                  setCloudNotice('已复制配对码，5 分钟内可使用一次')
                }).catch(() => setCloudNotice('复制失败，请从电脑端获取'))}>复制新配对码</button>
                <button className="text-red-500" onClick={() => {
                  if (confirm('撤销其他配对设备和未使用的配对码？本机和电脑管理令牌仍可用。'))
                    void cloudClient.resetDevices().then(() => setCloudNotice('已撤销其他配对设备'))
                      .catch(() => setCloudNotice('重置失败'))
                }}>移除其他配对设备</button>
              </div>}
            </div>

            {cloudNotice && (
              <div className="rounded-xl bg-[#F2F2F7] px-3 py-2 text-[12px] font-medium text-black/75">
                {cloudNotice}
              </div>
            )}

            <button
              type="button"
              disabled={cloudBusy}
              onClick={() => void handleConnectCloud()}
              className="apple-press flex min-h-[42px] w-full items-center justify-center gap-1.5 rounded-full text-[14px] font-semibold text-white"
              style={luminousTintStyle('#0071EC')}
            >
              {cloudBusy && <RefreshCw size={14} className="animate-spin" />}
              <span>连接并同步云端电脑</span>
            </button>

            {(cloudHealth?.ok || cloudConnected) && (
              <>
                <div className="h-[0.5px] bg-black/[0.08]" />

                <div className="flex items-center justify-between">
                  <div>
                    <div className="text-[14px] font-semibold text-black">
                      云端 Shell 执行前审批
                    </div>
                    <div className="text-[12px] text-black/48">
                      关闭后仍遵循全局和机器人审批规则
                    </div>
                  </div>
                  <button
                    type="button"
                    role="switch"
                    aria-checked={shellApproval}
                    data-checked={shellApproval}
                    disabled={!cloudConnected || savingPolicy || cloudBusy}
                    onClick={() => void savePolicy({ shell_approval: !shellApproval })}
                    className="ios-switch"
                  >
                    <span className="ios-switch-thumb" />
                  </button>
                </div>

                {/* Browser Automation Engine Switcher (browser-use vs builtin CDP) */}
                <div className="h-[0.5px] bg-black/[0.08]" />
                <div className="space-y-2">
                  <div className="flex items-center justify-between">
                    <div className="flex items-center gap-2">
                      <Globe size={15} className="text-[#007AFF]" />
                      <span className="text-[14px] font-semibold text-black">
                        云电脑网页操作引擎
                      </span>
                    </div>
                    <span className="rounded-full bg-[#34C759]/12 px-2 py-0.5 text-[11px] font-semibold text-[#1F8A38]">
                      {browserUseAvailable ? 'browser-use 已就绪' : '仅内置引擎'}
                    </span>
                  </div>
                  <div className="grid grid-cols-2 gap-1.5 rounded-2xl bg-[#F2F2F7] p-1">
                    <button
                      type="button"
                      onClick={() => {
                        triggerHaptic(6)
                        setBrowserEngine('browser_use')
                        void cloudClient.updateConfig({ browser_engine: 'browser_use' }).catch(() => {})
                      }}
                      className={`rounded-xl py-2 text-[12.5px] font-semibold transition-all ${
                        browserEngine === 'browser_use'
                          ? 'bg-white text-black shadow-xs'
                          : 'text-black/52'
                      }`}
                    >
                      browser-use（推荐）
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        triggerHaptic(6)
                        setBrowserEngine('builtin_cdp')
                        void cloudClient.updateConfig({ browser_engine: 'builtin_cdp' }).catch(() => {})
                      }}
                      className={`rounded-xl py-2 text-[12.5px] font-semibold transition-all ${
                        browserEngine === 'builtin_cdp'
                          ? 'bg-white text-black shadow-xs'
                          : 'text-black/52'
                      }`}
                    >
                      内置轻量 CDP
                    </button>
                  </div>
                  <div className="text-[11.5px] text-black/48">
                    两者共享同一个隔离持久化 Chrome 与登录态，遇异常可随时一键切回。
                  </div>
                </div>

                {/* Stage 3: Computer Execution Kernel Switcher (Native MCP+browser-use vs DSH) */}
                <div className="h-[0.5px] bg-black/[0.08]" />
                <div className="space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="text-[14px] font-semibold text-black">
                      电脑端 Agent 执行内核
                    </span>
                    <span
                      className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${
                        dshInstalled
                          ? 'bg-[#34C759]/12 text-[#1F8A38]'
                          : 'bg-black/[0.06] text-black/55'
                      }`}
                    >
                      {dshInstalled ? 'DSH 已安装' : 'DSH 待安装'}
                    </span>
                  </div>
                  <div className="grid grid-cols-2 gap-1.5 rounded-2xl bg-[#F2F2F7] p-1">
                    <button
                      type="button"
                      onClick={() => {
                        triggerHaptic(6)
                        setAgentEngine('native_mcp')
                        void cloudClient.updateConfig({ agent_engine: 'native_mcp' }).catch(() => {})
                      }}
                      className={`rounded-xl py-2 text-[12px] font-semibold transition-all ${
                        agentEngine === 'native_mcp'
                          ? 'bg-white text-black shadow-xs'
                          : 'text-black/52'
                      }`}
                    >
                      MCP+browser-use（推荐）
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        triggerHaptic(6)
                        setAgentEngine('dsh')
                        void cloudClient.updateConfig({ agent_engine: 'dsh' }).catch(() => {})
                      }}
                      className={`rounded-xl py-2 text-[12px] font-semibold transition-all ${
                        agentEngine === 'dsh'
                          ? 'bg-white text-black shadow-xs'
                          : 'text-black/52'
                      }`}
                    >
                      DeepSeek Harness
                    </button>
                  </div>
                  {!dshInstalled && (
                    <button
                      type="button"
                      disabled={dshBusy}
                      onClick={async () => {
                        triggerHaptic(8)
                        setDshBusy(true)
                        setCloudNotice('正在电脑端安装 @deepseek-ai/dsh（首次约需 30-90 秒）…')
                        try {
                          const r = await cloudClient.installDsh()
                          if (r.ok) {
                            setDshInstalled(true)
                            setCloudNotice('DeepSeek Harness (DSH) 已安装就绪！')
                          } else {
                            setCloudNotice(`DSH 安装提示：${r.error || '请稍后重试（内置引擎仍可正常使用）'}`)
                          }
                        } catch (e) {
                          setCloudNotice(`安装失败：${e instanceof Error ? e.message : String(e)}`)
                        } finally {
                          setDshBusy(false)
                        }
                      }}
                      className="apple-press min-h-[36px] w-full rounded-full bg-[#F2F2F7] text-[12.5px] font-semibold text-black/80"
                    >
                      {dshBusy ? '正在安装 @deepseek-ai/dsh…' : '在电脑端一键安装 DeepSeek Harness (DSH)'}
                    </button>
                  )}
                </div>

                {/* Stage 4: 5G Remote Tunnel Control */}
                <div className="h-[0.5px] bg-black/[0.08]" />
                <div className="space-y-2">
                  <div className="flex items-center justify-between gap-2">
                    <div>
                      <div className="text-[14px] font-semibold text-black">
                        5G 远程跨网穿透（出门也能连）
                      </div>
                      <div className="text-[11.5px] text-black/48">
                        {tunnelStatus?.running && tunnelStatus.public_url
                          ? `公网 HTTPS 在线：${tunnelStatus.public_url}`
                          : tunnelStatus?.tailscale_url
                            ? `Tailscale P2P 就绪：${tunnelStatus.tailscale_url}`
                            : '开启 Cloudflare 安全隧道（自动强制 32 位令牌保护）'}
                      </div>
                    </div>
                    <button
                      type="button"
                      disabled={tunnelBusy}
                      onClick={async () => {
                        triggerHaptic(8)
                        setTunnelBusy(true)
                        try {
                          if (tunnelStatus?.running) {
                            const r = await cloudClient.stopTunnel()
                            setTunnelStatus(r)
                            setCloudNotice('已关闭 5G 公网穿透隧道')
                          } else {
                            setCloudNotice('正在电脑端启动 Cloudflare 5G 安全隧道…')
                            const r = await cloudClient.startTunnel()
                            setTunnelStatus(r)
                            if (r.ok && r.public_url) {
                              setCloudNotice(`5G 公网隧道已开启！配对码：${r.pairing_code}`)
                            } else {
                              setCloudNotice(`开启隧道失败：${r.error || '请检查电脑网络'}`)
                            }
                          }
                        } catch (e) {
                          setCloudNotice(`操作失败：${e instanceof Error ? e.message : String(e)}`)
                        } finally {
                          setTunnelBusy(false)
                        }
                      }}
                      className={`apple-press shrink-0 rounded-full px-3 py-1.5 text-[12px] font-semibold ${
                        tunnelStatus?.running
                          ? 'bg-[#FF3B30]/12 text-[#D70015]'
                          : 'bg-black text-white'
                      }`}
                    >
                      {tunnelBusy ? '处理中…' : tunnelStatus?.running ? '关闭隧道' : '开启 5G 穿透'}
                    </button>
                  </div>
                  {tunnelStatus?.pairing_code && (
                    <button
                      type="button"
                      onClick={() => {
                        triggerHaptic(6)
                        void navigator.clipboard?.writeText(tunnelStatus.pairing_code)
                        setCloudNotice('已复制一键配对码（含地址与安全 Token）')
                      }}
                      className="apple-press w-full truncate rounded-xl bg-[#F2F2F7] px-3 py-1.5 text-left text-[11.5px] text-black/68"
                    >
                      点击复制配对码：{tunnelStatus.pairing_code}
                    </button>
                  )}
                </div>

                {/* Email Connector Config */}
                <div className="h-[0.5px] bg-black/[0.08]" />
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-2.5">
                    <Mail size={16} className="text-[#007AFF]" />
                    <div>
                      <div className="text-[14px] font-semibold text-black">
                        邮箱连接器（IMAP / SMTP）
                      </div>
                      <div className="text-[11.5px] text-black/48">
                        {emailConfigured ? `${emailStatus === 'verified' ? '已验证' : '已配置'} ${emailUser} · 发信前必经审批` : '授权后可自动查邮件、拟草稿、审批后发送'}
                      </div>
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={() => setShowEmailForm((v) => !v)}
                    className="apple-press rounded-full bg-[#F2F2F7] px-3 py-1 text-[12px] font-semibold text-black/75"
                  >
                    {showEmailForm ? '收起' : emailConfigured ? '修改' : '配置'}
                  </button>
                </div>

                {showEmailForm && (
                  <div className="space-y-2 rounded-2xl bg-[#F2F2F7] p-3">
                    <div className="grid grid-cols-2 gap-2">
                      <input
                        type="text"
                        value={imapHost}
                        onChange={(e) => setImapHost(e.target.value)}
                        placeholder="IMAP 主机 (imap.qq.com)"
                        className="rounded-xl bg-white px-2.5 py-1.5 text-[12px] text-black outline-none"
                      />
                      <input
                        type="text"
                        value={smtpHost}
                        onChange={(e) => setSmtpHost(e.target.value)}
                        placeholder="SMTP 主机 (smtp.qq.com)"
                        className="rounded-xl bg-white px-2.5 py-1.5 text-[12px] text-black outline-none"
                      />
                    </div>
                    <input
                      type="text"
                      value={emailUser}
                      onChange={(e) => setEmailUser(e.target.value)}
                      placeholder="邮箱账号"
                      className="w-full rounded-xl bg-white px-2.5 py-1.5 text-[12px] text-black outline-none"
                    />
                    <input
                      type="password"
                      value={emailPass}
                      onChange={(e) => setEmailPass(e.target.value)}
                      placeholder="邮箱授权码（非登录密码）"
                      className="w-full rounded-xl bg-white px-2.5 py-1.5 text-[12px] text-black outline-none"
                    />
                    <button
                      type="button"
                      onClick={() => void handleSaveEmailConfig()}
                      className="apple-press w-full rounded-full bg-black py-2 text-[12.5px] font-semibold text-white"
                    >
                      保存邮箱授权
                    </button>
                  </div>
                )}

                <VaultPanel />
                <SkillsPanel bots={bots} skillId={skillId} />

                {/* Long-Term Memory Manager */}
                <div className="h-[0.5px] bg-black/[0.08]" />
                <div className="space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="flex items-center gap-1.5 text-[13.5px] font-semibold text-black">
                      <Brain size={15} className="text-[#8E44FF]" />
                      长期记忆（{memories.length} 条）
                    </span>
                    <span className="text-[11px] text-black/45">跨天生效 · 随时可忘</span>
                  </div>
                  <div className="flex gap-1.5">
                    <input
                      type="text"
                      value={newMemoryText}
                      onChange={(e) => setNewMemoryText(e.target.value)}
                      placeholder="添加偏好，如：报告默认用中文三段式"
                      className="min-w-0 flex-1 rounded-xl bg-[#F2F2F7] px-3 py-1.5 text-[12.5px] text-black outline-none"
                    />
                    <button
                      type="button"
                      onClick={async () => {
                        if (!newMemoryText.trim()) return
                        const m = await cloudClient.saveMemory(newMemoryText.trim()).catch(() => null)
                        if (m) {
                          setMemories((prev) => [m, ...prev])
                          setNewMemoryText('')
                        }
                      }}
                      className="apple-press rounded-xl bg-black px-3 py-1.5 text-[12px] font-semibold text-white"
                    >
                      记住
                    </button>
                  </div>
                  {memories.slice(0, 6).map((m) => (
                    <div
                      key={m.id}
                      className="flex items-center justify-between gap-2 rounded-xl bg-[#F2F2F7] px-3 py-2 text-[12.5px] text-black/80"
                    >
                      <span className="min-w-0 flex-1 break-words">{m.fact}</span>
                      <button
                        type="button"
                        onClick={async () => {
                          await cloudClient.forgetMemory(m.id).catch(() => {})
                          setMemories((prev) => prev.filter((x) => x.id !== m.id))
                        }}
                        aria-label="遗忘这条记忆"
                        className="text-black/40 hover:text-[#FF3B30]"
                      >
                        <Trash2 size={14} />
                      </button>
                    </div>
                  ))}
                </div>
              </>
            )}

            <div className="rounded-2xl bg-[#F2F2F7] p-3">
              <div className="flex items-center justify-between text-[12.5px]">
                <span className="flex items-center gap-1.5 font-medium text-black/68">
                  <HardDrive size={14} />
                  持久化存储空间
                </span>
                <span className="tabular-nums font-semibold text-black">
                  {cloudConnected && storage
                    ? formatStorage(storage.total_used_bytes) + ' / ' + formatStorage(storage.quota_bytes)
                    : '暂不可用'}
                </span>
              </div>
              <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-black/[0.08]">
                <div
                  className="h-full rounded-full bg-black/85 transition-all duration-300"
                  style={{ width: cloudConnected && storage ? Math.min(100, 100 * storage.total_used_bytes / storage.quota_bytes) + '%' : '0%' }}
                />
              </div>
            </div>

            <button
              type="button"
              disabled={!cloudConnected || cleaning || !storage}
              onClick={async () => {
                triggerHaptic(8)
                setCleaning(true)
                try {
                  const result = await cloudClient.cleanupStorage()
                  setStorage(result.storage)
                  setFreed(result.freed_bytes)
                } catch {
                  window.alert('清理失败，请稍后重试')
                } finally {
                  setCleaning(false)
                }
              }}
              className="apple-press min-h-[40px] w-full rounded-full bg-[#F2F2F7] text-[13.5px] font-semibold text-black/85"
            >
              {cleaning ? '正在清理…' : freed === null ? '磁盘清理' : '已释放 ' + formatStorage(freed) + ' ✓'}
            </button>
          </div>
        </div>

        {/* Connected Apps (Real Standard MCP Server Hub!) */}
        <div>
          <div className="mb-2 flex items-center justify-between px-1.5">
            <span className="apple-caption text-[13px] font-semibold text-black/50">
              标准 MCP 工具中心（真连接器）
            </span>
            <div className="flex items-center gap-2">
              <span className="tabular-nums flex items-center gap-1 text-[12px] text-black/45">
                <Plug size={12} />
                {cloudConnected && mcpServers.length > 0
                  ? `${mcpServers.filter((s) => s.enabled).length} / ${mcpServers.length} 启用`
                  : '—'}
              </span>
              {(cloudHealth?.ok || cloudConnected) && (
                <button
                  type="button"
                  onClick={() => {
                    triggerHaptic(6)
                    setShowAddMcp((v) => !v)
                  }}
                  className="apple-press flex items-center gap-0.5 rounded-full bg-black px-2.5 py-0.5 text-[11.5px] font-semibold text-white"
                >
                  <Plus size={12} />
                  <span>添加</span>
                </button>
              )}
            </div>
          </div>

          {showAddMcp && (cloudHealth?.ok || cloudConnected) && (
            <div className="apple-card mb-3 space-y-2.5 rounded-[22px] p-4">
              <div className="text-[13.5px] font-semibold text-black">
                新增自定义 MCP Server
              </div>
              <div className="grid grid-cols-2 gap-1.5 rounded-xl bg-[#F2F2F7] p-1">
                {(['stdio', 'streamable-http'] as const).map((tp) => (
                  <button
                    key={tp}
                    type="button"
                    onClick={() => setNewMcpTransport(tp)}
                    className={`rounded-lg py-1.5 text-[12px] font-semibold ${
                      newMcpTransport === tp ? 'bg-white text-black shadow-xs' : 'text-black/50'
                    }`}
                  >
                    {tp === 'stdio' ? '本地命令 (stdio)' : '远程 HTTP (MCP)'}
                  </button>
                ))}
              </div>
              <input
                type="text"
                value={newMcpName}
                onChange={(e) => setNewMcpName(e.target.value)}
                placeholder="名称（如：Notion / 记忆库 / 股票查询）"
                className="w-full rounded-xl bg-[#F2F2F7] px-3 py-2 text-[13px] text-black outline-none"
              />
              {newMcpTransport === 'stdio' ? (
                <div className="grid grid-cols-3 gap-2">
                  <input
                    type="text"
                    value={newMcpCmd}
                    onChange={(e) => setNewMcpCmd(e.target.value)}
                    placeholder="npx / python"
                    className="rounded-xl bg-[#F2F2F7] px-3 py-2 text-[12.5px] text-black outline-none"
                  />
                  <input
                    type="text"
                    value={newMcpArgs}
                    onChange={(e) => setNewMcpArgs(e.target.value)}
                    placeholder="参数（空格分隔）"
                    className="col-span-2 rounded-xl bg-[#F2F2F7] px-3 py-2 text-[12.5px] text-black outline-none"
                  />
                </div>
              ) : (
                <input
                  type="url"
                  value={newMcpUrl}
                  onChange={(e) => setNewMcpUrl(e.target.value)}
                  placeholder="https://example.com/mcp"
                  className="w-full rounded-xl bg-[#F2F2F7] px-3 py-2 text-[13px] text-black outline-none"
                />
              )}
              <button
                type="button"
                disabled={mcpBusyId === '__new__'}
                onClick={async () => {
                  if (!newMcpName.trim()) return
                  setMcpBusyId('__new__')
                  try {
                    const r = await cloudClient.upsertMcpServer({
                      name: newMcpName.trim(),
                      transport: newMcpTransport,
                      command: newMcpTransport === 'stdio' ? newMcpCmd.trim() : '',
                      args: newMcpTransport === 'stdio' ? newMcpArgs.trim().split(/\s+/).filter(Boolean) : [],
                      url: newMcpTransport === 'streamable-http' ? newMcpUrl.trim() : '',
                      enabled: true,
                    })
                    setMcpServers((prev) => {
                      const exists = prev.some((x) => x.id === r.server.id)
                      return exists ? prev.map((x) => (x.id === r.server.id ? r.server : x)) : [...prev, r.server]
                    })
                    setNewMcpName('')
                    setShowAddMcp(false)
                  } finally {
                    setMcpBusyId(null)
                  }
                }}
                className="apple-press min-h-[38px] w-full rounded-full bg-black text-[13px] font-semibold text-white"
              >
                {mcpBusyId === '__new__' ? '正在连接并探测工具…' : '保存并立即探测工具'}
              </button>
            </div>
          )}

          <div className="apple-card overflow-hidden rounded-[22px]">
            {cloudConnected && mcpServers.length > 0 ? (
              mcpServers.map((srv, idx) => (
                <div key={srv.id}>
                  {idx > 0 && <div className="ml-[16px] h-[0.5px] bg-black/[0.08]" />}
                  <div className="space-y-2 px-4 py-3.5">
                    <div className="flex items-center justify-between gap-2.5">
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-1.5">
                          <span className="truncate text-[14.5px] font-semibold text-black">
                            {srv.name}
                          </span>
                          {srv.enabled && srv.status === 'ready' && (
                            <span className="shrink-0 rounded-full bg-[#34C759]/14 px-2 py-0.5 text-[10.5px] font-semibold text-[#1F8A38]">
                              {srv.tool_count} 工具
                            </span>
                          )}
                          {srv.enabled && srv.status === 'error' && (
                            <span className="shrink-0 rounded-full bg-[#FF3B30]/12 px-2 py-0.5 text-[10.5px] font-semibold text-[#D70015]">
                              异常
                            </span>
                          )}
                        </div>
                        <div className="mt-0.5 text-[12px] text-black/48">
                          {srv.last_error && srv.enabled ? srv.last_error : srv.description}
                        </div>
                      </div>

                      <div className="flex shrink-0 items-center gap-1.5">
                        {srv.enabled && (
                          <button
                            type="button"
                            disabled={mcpBusyId === srv.id}
                            onClick={async () => {
                              triggerHaptic(6)
                              setMcpBusyId(srv.id)
                              try {
                                const r = await cloudClient.testMcpServer(srv.id)
                                setMcpServers((prev) => prev.map((x) => (x.id === srv.id ? r.server : x)))
                              } finally {
                                setMcpBusyId(null)
                              }
                            }}
                            aria-label="测试 MCP"
                            className="apple-press flex h-8 w-8 items-center justify-center rounded-full bg-[#F2F2F7] text-black/65"
                          >
                            <RefreshCw size={13} className={mcpBusyId === srv.id ? 'animate-spin' : ''} />
                          </button>
                        )}
                        <button
                          type="button"
                          role="switch"
                          disabled={mcpBusyId === srv.id}
                          aria-checked={srv.enabled}
                          data-checked={srv.enabled}
                          onClick={async () => {
                            triggerHaptic(8)
                            setMcpBusyId(srv.id)
                            try {
                              const r = await cloudClient.toggleMcpServer(srv.id, !srv.enabled)
                              setMcpServers((prev) => prev.map((x) => (x.id === srv.id ? r.server : x)))
                            } finally {
                              setMcpBusyId(null)
                            }
                          }}
                          className="ios-switch"
                        >
                          <span className="ios-switch-thumb" />
                        </button>
                      </div>
                    </div>

                    {srv.enabled && srv.tools && srv.tools.length > 0 && (
                      <div className="flex flex-wrap gap-1">
                        {srv.tools.slice(0, 5).map((t) => (
                          <span
                            key={t.name}
                            className="rounded-full bg-[#F2F2F7] px-2 py-0.5 text-[10.5px] font-medium text-black/60"
                          >
                            {t.name}
                          </span>
                        ))}
                      </div>
                    )}
                  </div>
                </div>
              ))
            ) : (
              <div className="px-4 py-3.5 text-[13px] text-black/48">
                {cloudConnected ? '暂无可用连接器' : '连接云端电脑后管理真实 MCP 连接器'}
              </div>
            )}
          </div>
        </div>

        {/* Approval & Notification Preferences */}
        <div>
          <div className="apple-caption mb-2 px-1.5 text-[13px] font-semibold text-black/50">
            协作与安全规则
          </div>
          <div className="apple-card overflow-hidden rounded-[22px]">
            <div className="flex items-center justify-between px-4 py-3.5">
              <div className="flex items-center gap-3 pr-3">
                <ShieldCheck size={19} className="shrink-0 text-black/85" />
                <div>
                  <div className="text-[15px] font-semibold text-black">
                    全局“先询问”保护
                  </div>
                  <div className="text-[12px] text-black/48">
                    发邮件、付款、外部发布前必须经过你批准
                  </div>
                </div>
              </div>
              <button
                type="button"
                role="switch"
                aria-checked={askBeforeSensitive}
                data-checked={askBeforeSensitive}
                disabled={!cloudConnected || savingPolicy || cloudBusy}
                onClick={() => void savePolicy({ ask_before_sensitive: !askBeforeSensitive })}
                className="ios-switch"
              >
                <span className="ios-switch-thumb" />
              </button>
            </div>

            <div className="ml-[48px] h-[0.5px] bg-black/[0.08]" />

            <div className="flex items-center justify-between px-4 py-3.5">
              <div className="flex items-center gap-3 pr-3">
                <Bell size={19} className="shrink-0 text-black/85" />
                <div>
                  <div className="text-[15px] font-semibold text-black">
                    仅重要变化主动通知
                  </div>
                  <div className="text-[12px] text-black/48">
                    后台任务无异常时不打扰，需接管或完成时再推送
                  </div>
                </div>
              </div>
              <button
                type="button"
                role="switch"
                aria-checked={notifyImportantOnly}
                data-checked={notifyImportantOnly}
                disabled={!cloudConnected || savingPolicy || cloudBusy}
                onClick={() => void savePolicy({ notify_important_only: !notifyImportantOnly })}
                className="ios-switch"
              >
                <span className="ios-switch-thumb" />
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}
