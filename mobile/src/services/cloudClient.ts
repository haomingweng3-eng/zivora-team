import type { MailDraft } from '../types'
import { unifiedBridge } from './bridge'
/**
 * Real Cloud Computer Client (REST + SSE after_seq catchup + Live Control WS + Phone Bridge WS).
 * Connects the Grok Bot Liquid Glass UI / Android APK to `cloud-backend/` (local Docker or Ubuntu VPS).
 */

export interface CloudTunnelStatus {
  running: boolean
  public_url: string
  lan_url: string
  tailscale_url: string
  token_required: boolean
  pairing_code: string
  lan_pairing_code: string
  cloudflared_installed: boolean
  last_error: string
}

export interface VaultEntry {
  id: string
  name: string
  category: string
  mask: string
  host_or_scope: string
  username: string
  notes: string
}

export interface DiagnosticCheck {
  ok: boolean
  detail: string
  latency_ms: number
}

export interface CloudSkill {
  version?: number
  parameters_hint?: string
  status?: 'draft' | 'active'
  last_test_status?: string
  id: string
  name: string
  description: string
  trigger_hints: string
  steps_md: string
  enabled: boolean
  use_count: number
  bot_ids: string[]
  requires_approval: boolean
}

export interface VoiceResult {
  ok: boolean
  run_id: string
  message_id?: string
  summary: string
  status: string
  steps: { label: string; status: string }[]
}

export interface CloudHealth {
  ok: boolean
  service: string
  has_api_key: boolean
  model: string
  vision_model: string
  browser_engine?: 'browser_use' | 'builtin_cdp'
  browser_use_available?: boolean
  agent_engine?: 'native_mcp' | 'dsh'
  dsh?: { installed: boolean; source: string }
  tunnel?: CloudTunnelStatus
  mcp_enabled_count?: number
  mcp_tools_count?: number
  browser: {
    running: boolean
    human_takeover: boolean
    state_version: number
    url: string
    title: string
    viewport: { width: number; height: number }
  }
  phone_connected: boolean
  workspace: string
}

export interface CloudMcpServer {
  id: string
  name: string
  description: string
  category: string
  transport: 'stdio' | 'streamable-http'
  command: string
  args: string[]
  url: string
  env: Record<string, string>
  enabled: boolean
  builtin: boolean
  tool_count: number
  tools: Array<{ name: string; description: string }>
  status: 'idle' | 'ready' | 'error' | 'disabled'
  last_error: string
  last_latency_ms: number
}

export interface WorkspaceEntry {
  name: string
  rel_path: string
  is_dir: boolean
  registered: boolean
  size_bytes: number
  children?: WorkspaceEntry[]
}

export interface CloudProject {
  id: string
  name: string
  description: string
  color: string
  pinned_memory_md: string
  bot_ids: string[]
  updated_at: number
  file_count: number
}

export interface ProjectDetail {
  project: CloudProject
  artifacts: CloudArtifact[]
  files: WorkspaceEntry[]
  threads: { id: string; title: string; bot_id: string }[]
}

export interface FilePreview {
  type: 'text' | 'table' | 'file' | 'image'
  text: string
  rows?: string[][]
  sheets?: string[]
}

export interface CloudArtifact {
  series_id?: string
  version?: number
  excerpt?: string
  id: string
  thread_id?: string
  bot_id?: string
  project_id?: string
  name: string
  rel_path: string
  mime_type: string
  size_bytes: number
  sha256: string
  kind: 'doc' | 'spreadsheet' | 'image' | 'archive' | 'ics'
  created_at: number
}

export interface CloudMemory {
  id: string
  scope: string
  scope_id: string
  fact: string
  updated_at: number
}

export interface CloudProfile {
  profile_name: string
  profile_avatar_text: string
  profile_subtitle: string
}

export interface CloudStorage {
  total_used_bytes: number
  disk_free_bytes: number
  quota_bytes: number
  workspace_uploads_bytes: number
  workspace_artifacts_bytes: number
  browser_cache_bytes: number
  db_bytes: number
}

export interface CloudConfigState {
  ask_before_sensitive: boolean
  notify_important_only: boolean
  base_url: string
  model: string
  vision_model: string
  has_api_key: boolean
  shell_approval: boolean
  browser_engine?: 'browser_use' | 'builtin_cdp'
  browser_use_available?: boolean
  agent_engine?: 'native_mcp' | 'dsh'
  dsh_installed?: boolean
  tunnel?: CloudTunnelStatus
  imap_host?: string
  smtp_host?: string
  email_user?: string
  email_configured: boolean
  email_status?: 'unconfigured' | 'configured' | 'verified'
}

export interface SearchHit {
  id: string
  title: string
  snippet: string
  bot_id?: string
  thread_id?: string
  thread_title?: string
  thread_kind?: string
  entity_type: 'messages' | 'projects' | 'memories' | 'automations' | 'skills' | 'artifacts'
}

export type SearchResults = Record<SearchHit['entity_type'], SearchHit[]> & {
  artifacts: (SearchHit & CloudArtifact)[]
}

export interface CloudEventEnvelope {
  seq: number
  thread_id: string
  run_id?: string
  type: string
  payload: Record<string, unknown>
  created_at?: number
}

const STORAGE_URL_KEY = 'grokbot_cloud_url_v1'
const STORAGE_TOKEN_KEY = 'grokbot_cloud_token_v1'
const STORAGE_LAST_SEQ_KEY = 'grokbot_cloud_last_seq_v1'

function inferDefaultServerUrl(): string {
  try {
    const saved = localStorage.getItem(STORAGE_URL_KEY)
    if (saved !== null) return saved.trim()
  } catch {
    // ignore
  }
  // If served same-origin from cloud-backend (:18870 or https domain), default to current origin
  if (typeof window !== 'undefined' && window.location.protocol.startsWith('http')) {
    const port = window.location.port
    if (port === '18870' || (!port && window.location.hostname !== 'localhost')) {
      return window.location.origin
    }
    // Dev mode on Vite (:5173): point to same host :18870
    if (port === '5173') {
      return `http://${window.location.hostname}:18870`
    }
  }
  return ''
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 B'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`
}

class CloudComputerClient {
  // Capture one server per WebView lifetime. Pending requests cannot follow a host switch.
  private host = inferDefaultServerUrl().replace(/\/+$/, '')
  private token = ''

  async init() {
    const legacy = localStorage.getItem(STORAGE_TOKEN_KEY) || ''
    if (unifiedBridge.isNativeAndroid()) {
      const saved = await unifiedBridge.connection()
      if (saved) {
        const data = JSON.parse(saved)
        this.host = data.host
        this.token = data.token
      } else if (legacy && this.host) {
        await unifiedBridge.connection(JSON.stringify({host: this.host, token: legacy}))
        this.token = legacy
      }
      if (saved || this.token) localStorage.removeItem(STORAGE_TOKEN_KEY)
    } else {
      const saved = localStorage.getItem('grokbot_connection_v2')
      if (saved) {
        const data = JSON.parse(saved)
        this.host = data.host
        this.token = data.token
      } else this.token = legacy
    }
  }

  getServerUrl() { return this.host }
  getToken() { return this.token }

  async connect(raw: string, token: string, code?: string) {
    const url = new URL(raw.trim())
    if (!/^https?:$/.test(url.protocol) || url.username || url.password || url.search || url.hash)
      throw new Error('请输入有效的工作站地址')
    const host = url.href.replace(/\/+$/, '')
    const ctrl = new AbortController()
    const timer = setTimeout(() => ctrl.abort(), 15000)
    try {
      const probe = async (path: string, init: RequestInit) => {
        const response = await fetch(host + path, { ...init, redirect: 'error', signal: ctrl.signal, cache: 'no-store' })
        if (!response.ok) throw new Error(response.status === 401 ? '配对码或令牌无效，请重新获取' : 'HTTP ' + response.status)
        return response.json()
      }
      if (code) {
        const { device_id } = await unifiedBridge.phoneHello()
        token = (await probe('/api/pair', { method: 'POST', headers: {'Content-Type':'application/json'},
          body: JSON.stringify({code, device_id}) })).token
      }
      token = token?.trim()
      if (!token) throw new Error('请提供配对码或令牌')
      const headers = { Authorization: 'Bearer ' + token }
      const health = await probe('/api/health', {headers})
      const snapshot = await probe('/api/bootstrap?view=summary', {headers})
      if (!health.ok || health.service !== 'grokbot-cloud-computer' || !Array.isArray(snapshot.bots) ||
          !Array.isArray(snapshot.threads)) throw new Error('工作站版本不兼容')
      const connection = JSON.stringify({ host, token })
      if (unifiedBridge.isNativeAndroid()) {
        if (await unifiedBridge.connection(connection) !== connection) throw new Error('密钥保存失败')
      } else localStorage.setItem('grokbot_connection_v2', connection)
      localStorage.removeItem(STORAGE_TOKEN_KEY)
      localStorage.removeItem(STORAGE_URL_KEY)
    } finally {
      clearTimeout(timer)
    }
  }

  resetDevices() { return this.request('/api/devices/reset', {method:'POST'}) }
  markRead(id: string) { return this.request('/api/notifications/' + encodeURIComponent(id) + '/read', {method:'POST'}) }
  attention() { return this.request<(SearchHit & {status:string})[]>('/api/attention') }
  listBots() { return this.request<{bots: Record<string, unknown>[]}>('/api/bots') }

  getLastSeq(): number {
    try {
      const raw = localStorage.getItem(STORAGE_LAST_SEQ_KEY + ':' + this.host)
      return raw ? Math.max(0, Number(raw) || 0) : 0
    } catch {
      return 0
    }
  }

  setLastSeq(seq: number, reset = false): void {
    try {
      if (reset || seq > this.getLastSeq()) {
        localStorage.setItem(STORAGE_LAST_SEQ_KEY + ':' + this.host, String(seq))
      }
    } catch {
      // ignore
    }
  }

  isConfigured(): boolean {
    return this.getServerUrl().length > 0
  }

  artifactDownloadUrl(artifactId: string): string {
    const base = this.getServerUrl()
    const token = this.getToken()
    const qs = token ? `?token=${encodeURIComponent(token)}` : ''
    return `${base}/api/uploads/${encodeURIComponent(artifactId)}${qs}`
  }

  controlWsUrl(threadId: string, takeover = false, target: 'desktop' | 'browser' = 'browser', botId?: string): string {
    const base = this.getServerUrl()
    const wsBase = base.replace(/^https:/i, 'wss:').replace(/^http:/i, 'ws:')
    const params = new URLSearchParams({
      target,
      thread_id: threadId,
      takeover: String(takeover),
      ...(botId ? { bot_id: botId } : {}),
    })
    const tok = this.getToken()
    if (tok) params.set('token', tok)
    return `${wsBase}/api/control?${params.toString()}`
  }

  phoneBridgeWsUrl(): string {
    const base = this.getServerUrl()
    const wsBase = base.replace(/^https:/i, 'wss:').replace(/^http:/i, 'ws:')
    const tok = this.getToken()
    return tok ? `${wsBase}/api/phone-bridge?token=${encodeURIComponent(tok)}` : `${wsBase}/api/phone-bridge`
  }

  private headers(extra: Record<string, string> = {}): Record<string, string> {
    const h: Record<string, string> = { ...extra }
    const tok = this.getToken()
    if (tok) h.Authorization = `Bearer ${tok}`
    return h
  }

  private async request<T>(path: string, init: RequestInit = {}): Promise<T> {
    const base = this.getServerUrl()
    if (!base) throw new Error('尚未配置云端电脑地址')
    const resp = await fetch(`${base}${path}`, {
      ...init,
      headers: this.headers((init.headers as Record<string, string>) || {}),
    })
    if (!resp.ok) {
      const txt = await resp.text().catch(() => '')
      throw new Error(`HTTP ${resp.status}: ${txt.slice(0, 180)}`)
    }
    return (await resp.json()) as T
  }

  async checkHealth(overrideUrl?: string): Promise<CloudHealth> {
    const base = (overrideUrl ?? this.getServerUrl()).trim().replace(/\/+$/, '')
    if (!base || base !== this.host) throw new Error('请先验证新地址')
    const ctrl = new AbortController()
    const timer = setTimeout(() => ctrl.abort(), 4500)
    try {
      const resp = await fetch(`${base}/api/health`, {
        headers: this.headers(),
        signal: ctrl.signal,
      })
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`)
      return (await resp.json()) as CloudHealth
    } finally {
      clearTimeout(timer)
    }
  }

  async bootstrap(): Promise<Record<string, unknown>> {
    return this.request<Record<string, unknown>>('/api/bootstrap?view=summary')
  }

  getStorage() {
    return this.request<CloudStorage>('/api/system/storage')
  }

  cleanupStorage() {
    return this.request<{ ok: boolean; freed_bytes: number; storage: CloudStorage }>(
      '/api/system/cleanup', { method: 'POST' },
    )
  }

  getProfile() {
    return this.request<CloudProfile>('/api/profile')
  }

  updateProfile(profile: Partial<CloudProfile>) {
    return this.request<CloudProfile>('/api/profile', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(profile),
    })
  }

  vaultEntries() {
    return this.request<{ entries: VaultEntry[] }>('/api/vault')
  }

  saveVaultEntry(item: VaultEntry, secret: string) {
    const { id, name, category, host_or_scope, username, notes } = item
    return this.request<{ entry: VaultEntry }>(id ? '/api/vault/' + encodeURIComponent(id) : '/api/vault', {
      method: id ? 'PATCH' : 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name, category, host_or_scope, username, notes, secret: secret || undefined }),
    })
  }

  deleteVaultEntry(id: string) {
    return this.request('/api/vault/' + encodeURIComponent(id), { method: 'DELETE' })
  }

  vaultMatches(url: string, botId = 'bot-guide') {
    const p = new URLSearchParams({ url: url || '', bot_id: botId })
    return this.request<{ url: string; entries: Array<VaultEntry & { domain_matched?: boolean }> }>(
      '/api/vault/matches?' + p.toString(),
    )
  }

  vaultBlindFill(payload: {
    bot_id: string
    thread_id?: string
    message_id?: string
    vault_id?: string
    name?: string
    host_or_scope?: string
    username?: string
    password?: string
    save_to_vault?: boolean
    submit?: boolean
    resume_takeover?: boolean
  }) {
    return this.request<{
      ok: boolean
      filled_username: boolean
      filled_password: boolean
      submitted: boolean
      switched_to_password_tab: boolean
      resumed: boolean
      url: string
      title: string
      saved_entry?: VaultEntry | null
      error?: string
    }>('/api/vault/blind-fill', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
  }

  captureQrToChat(botId: string, threadId?: string, caption?: string) {
    return this.request<{ ok: boolean; cropped: boolean; note: string }>('/api/computer/capture-qr', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ bot_id: botId, thread_id: threadId || '', caption: caption || '' }),
    })
  }

  diagnostics() {
    return this.request<{ checks: Record<string, DiagnosticCheck> }>('/api/diagnostics')
  }

  skills() {
    return this.request<{ skills: CloudSkill[] }>('/api/skills')
  }

  saveSkill(skill: CloudSkill) {
    const { id, name, description, steps_md, enabled, trigger_hints, bot_ids, requires_approval } = skill
    return this.request<{ skill: CloudSkill }>(id ? '/api/skills/' + encodeURIComponent(id) : '/api/skills', {
      method: id ? 'PATCH' : 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name, description, steps_md, enabled, trigger_hints, bot_ids, requires_approval, version: skill.version, parameters_hint: skill.parameters_hint }),
    })
  }

  deleteSkill(id: string) {
    return this.request('/api/skills/' + encodeURIComponent(id), { method: 'DELETE' })
  }

  skillAction(id: string, version: number, bot_id: string, action: 'trial' | 'activate', parameters: Record<string,string>) {
    return this.request<{skill: CloudSkill; reason: string}>('/api/skills/' + encodeURIComponent(id) + '/' + action, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ version, bot_id, parameters }),
    })
  }

  skillFromRecording(name: string, trace: unknown[], botId: string, thread_id?: string) {
    return this.request<{ skill: CloudSkill }>('/api/skills/from-recording', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name, trace, bot_ids: [botId], thread_id }),
    })
  }

  async transcribe(audio: Blob, signal: AbortSignal) {
    const body = new FormData()
    body.append('file', audio, 'speech.wav')
    return this.request<{ ok: boolean; text: string }>('/api/voice/stt', { method: 'POST', body, signal })
  }

  async speech(text: string, signal: AbortSignal) {
    const response = await fetch(this.getServerUrl() + '/api/voice/tts', {
      method: 'POST', headers: this.headers({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ text }), signal,
    })
    if (!response.ok) throw new Error('无法合成语音')
    return response.blob()
  }

  voiceTurn(thread_id: string, bot_id: string, text: string, signal: AbortSignal) {
    return this.request<VoiceResult>('/api/voice/turn', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ thread_id, bot_id, text }), signal,
    })
  }

  voiceResult(id: string, signal: AbortSignal) {
    return this.request<VoiceResult>('/api/voice/turn/' + encodeURIComponent(id), { signal })
  }

  async getConfig(): Promise<CloudConfigState> {
    return this.request<CloudConfigState>('/api/config')
  }

  async updateConfig(payload: Record<string, unknown>): Promise<CloudConfigState> {
    return this.request<CloudConfigState>('/api/config', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
  }

  async listModels(): Promise<{ models: string[]; current_model: string; current_vision_model: string }> {
    return this.request('/api/models')
  }

  async createQuickThread(title: string, botId = 'bot-guide', phoneTaskId?: string): Promise<{ thread: Record<string, unknown> }> {
    const controller = new AbortController()
    const timer = setTimeout(() => controller.abort(), 5000)
    try {
      return await this.request('/api/threads', {
        method: 'POST', signal: controller.signal,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ title, bot_id: botId, phone_task_id: phoneTaskId }),
      })
    } finally {
      clearTimeout(timer)
    }
  }

  async createBot(payload: {
    name: string
    shape: string
    color: string
    eye_tilt: number
    system_prompt: string
    memory: string[]
    auto_review: boolean
  }): Promise<Record<string, unknown>> {
    return this.request('/api/bots', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
  }

  async updateBot(botId: string, payload: Record<string, unknown>): Promise<Record<string, unknown>> {
    return this.request(`/api/bots/${encodeURIComponent(botId)}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
  }

  async deleteBot(botId: string): Promise<void> {
    await this.request(`/api/bots/${encodeURIComponent(botId)}`, { method: 'DELETE' })
  }

  search(query: string) {
    return this.request<SearchResults>('/api/search?q=' + encodeURIComponent(query))
  }

  deleteThread(threadId: string) {
    return this.request('/api/threads/' + encodeURIComponent(threadId), { method: 'DELETE' })
  }

  threadMessages(threadId: string, cursor: Record<string, string> = {}) {
    const query = new URLSearchParams({ limit: '40', ...cursor })
    return this.request<{ messages: Record<string, unknown>[]; has_more: boolean; has_newer: boolean }>(
      '/api/threads/' + encodeURIComponent(threadId) + '/messages?' + query,
    )
  }

  async clearThread(threadId: string): Promise<void> {
    await this.request(`/api/threads/${encodeURIComponent(threadId)}/clear?confirm=true`, { method: 'POST' })
  }

  async uploadFile(file: File, threadId?: string, botId?: string, projectId?: string): Promise<CloudArtifact> {
    const base = this.getServerUrl()
    if (!base) throw new Error('尚未配置云端电脑地址')
    const form = new FormData()
    form.append('file', file)
    const params = new URLSearchParams()
    if (projectId) params.set('project_id', projectId)
    if (threadId) params.set('thread_id', threadId)
    if (botId) params.set('bot_id', botId)
    const qs = params.toString() ? `?${params.toString()}` : ''
    const resp = await fetch(`${base}/api/uploads${qs}`, {
      method: 'POST',
      headers: this.headers(),
      body: form,
    })
    if (!resp.ok) throw new Error(`上传失败 HTTP ${resp.status}`)
    return (await resp.json()) as CloudArtifact
  }

  async sendMessage(
    threadId: string,
    text: string,
    attachments: string[] = [],
    clientMessageId?: string,
  ): Promise<{ mode: 'started' | 'steered'; run_id: string; message: Record<string, unknown> }> {
    return this.request(`/api/threads/${encodeURIComponent(threadId)}/messages`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text, attachments, client_message_id: clientMessageId }),
    })
  }

  executionReceipt(thread: string, step: string) {
    return this.request<{accepted:false}|{accepted:true;run_id:string;thread_id:string;status:string;outcome:string;reason:string;
      message?:{id:string;content:string;attachments:CloudArtifact[]}}>(
      '/api/threads/'+encodeURIComponent(thread)+'/submissions/'+encodeURIComponent(step))
  }

  async cancelRun(runId: string): Promise<void> {
    await this.request(`/api/runs/${encodeURIComponent(runId)}/cancel`, { method: 'POST' })
  }

  versions(id: string) {
    return this.request<{ artifacts: CloudArtifact[] }>('/api/artifacts/' + encodeURIComponent(id) + '/versions')
  }

  editMail(id: string, revision: number, draft: MailDraft) {
    return this.request<{ approval: { revision: number; args: MailDraft } }>('/api/approvals/' + encodeURIComponent(id) + '/draft', {
      method: 'PATCH', headers: {'Content-Type':'application/json'}, body: JSON.stringify({ ...draft, revision }),
    })
  }

  async resolveApproval(approvalId: string, decision: 'approved' | 'rejected', note = '', revision?: number): Promise<void> {
    await this.request(`/api/approvals/${encodeURIComponent(approvalId)}/resolve`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ decision, note, revision }),
    })
  }

  listAutomations() {
    return this.request<{ automations: Record<string, unknown>[] }>('/api/automations')
  }

  parseSchedule(schedule_label: string) {
    return this.request<{ schedule_cron: string; next_run_at: number; preview?: number[]; timezone?: string }>('/api/automations/parse-schedule', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ schedule_label }),
    })
  }

  automationRuns(id: string) {
    return this.request<{ runs: { id: string; status: string; summary: string; started_at: number }[] }>(
      '/api/automations/' + encodeURIComponent(id) + '/runs',
    )
  }

  async createAutomation(payload: {
    bot_id: string
    title: string
    description: string
    trigger_type: string
    trigger_config?: Record<string, unknown>
    schedule_label: string
    prompt: string
    notify_mode?: 'on_change' | 'always'
  }): Promise<{ automation: Record<string, unknown> }> {
    return this.request('/api/automations', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
  }

  async patchAutomation(id: string, payload: Record<string, unknown>): Promise<void> {
    await this.request(`/api/automations/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
  }

  async runAutomationNow(id: string): Promise<void> {
    await this.request(`/api/automations/${encodeURIComponent(id)}/run`, { method: 'POST' })
  }

  async deleteAutomation(id: string): Promise<void> {
    await this.request(`/api/automations/${encodeURIComponent(id)}`, { method: 'DELETE' })
  }

  listProjects() {
    return this.request<{ projects: CloudProject[] }>('/api/projects')
  }

  project(id: string) {
    return this.request<ProjectDetail>('/api/projects/' + encodeURIComponent(id))
  }

  saveProject(id: string, payload: Pick<CloudProject, 'name' | 'description' | 'color' | 'bot_ids' | 'pinned_memory_md'>) {
    return this.request<{ project: CloudProject }>(id ? '/api/projects/' + encodeURIComponent(id) : '/api/projects', {
      method: id ? 'PATCH' : 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
    })
  }

  deleteProject(id: string) {
    return this.request('/api/projects/' + encodeURIComponent(id), { method: 'DELETE' })
  }

  projectThread(id: string, bot_id: string) {
    return this.request<{ thread: Record<string, unknown> }>('/api/projects/' + encodeURIComponent(id) + '/threads', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ bot_id }),
    })
  }

  listArtifacts() {
    return this.request<{ artifacts: CloudArtifact[] }>('/api/artifacts')
  }

  preview(id: string) {
    return this.request<FilePreview>('/api/artifacts/' + encodeURIComponent(id) + '/preview')
  }

  patchArtifact(id: string, changes: { name?: string; project_id?: string | null }) {
    return this.request<{ artifact: CloudArtifact }>('/api/artifacts/' + encodeURIComponent(id), {
      method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(changes),
    })
  }

  deleteArtifact(id: string, remove: boolean) {
    return this.request('/api/artifacts/' + encodeURIComponent(id) + '?delete_file=' + remove, { method: 'DELETE' })
  }

  workspace(subdir: string) {
    return this.request<{ files: WorkspaceEntry[] }>('/api/workspace/tree?subdir=' + encodeURIComponent(subdir))
  }

  registerFile(rel_path: string, project_id?: string) {
    return this.request<{ artifact: CloudArtifact }>('/api/workspace/register', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ rel_path, project_id }),
    })
  }

  async listMemories(): Promise<CloudMemory[]> {
    const res = await this.request<{ memories: CloudMemory[] }>('/api/memories')
    return res.memories || []
  }

  async saveMemory(fact: string): Promise<CloudMemory> {
    const res = await this.request<{ memory: CloudMemory }>('/api/memories', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ fact }),
    })
    return res.memory
  }

  async forgetMemory(id: string): Promise<void> {
    await this.request(`/api/memories/${encodeURIComponent(id)}`, { method: 'DELETE' })
  }

  async listMcpServers(): Promise<CloudMcpServer[]> {
    const res = await this.request<{ servers: CloudMcpServer[] }>('/api/mcp/servers')
    return res.servers || []
  }

  async toggleMcpServer(id: string, enabled: boolean): Promise<{ ok: boolean; server: CloudMcpServer; error?: string }> {
    return this.request(`/api/mcp/servers/${encodeURIComponent(id)}/toggle`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ enabled }),
    })
  }

  async testMcpServer(id: string): Promise<{ ok: boolean; server: CloudMcpServer; error?: string }> {
    return this.request(`/api/mcp/servers/${encodeURIComponent(id)}/test`, { method: 'POST' })
  }

  async upsertMcpServer(payload: {
    id?: string
    name: string
    description?: string
    transport: 'stdio' | 'streamable-http'
    command?: string
    args?: string[]
    url?: string
    env?: Record<string, string>
    enabled?: boolean
  }): Promise<{ ok: boolean; server: CloudMcpServer; error?: string }> {
    return this.request('/api/mcp/servers', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
  }

  async deleteMcpServer(id: string): Promise<void> {
    await this.request(`/api/mcp/servers/${encodeURIComponent(id)}`, { method: 'DELETE' })
  }

  parsePairingCode(raw: string): { url: string; token: string; code?: string } | null {
    const trimmed = raw.trim()
    if (!trimmed) return null
    if (/^(?:zivora|grokbot):\/\/pair/i.test(trimmed)) {
      try {
        const qs = trimmed.includes('?') ? trimmed.slice(trimmed.indexOf('?') + 1) : ''
        const p = new URLSearchParams(qs)
        const u = (p.get('u') || '').trim().replace(/\/+$/, '')
        const t = (p.get('t') || '').trim()
        if (u) return { url: u, token: t, code: p.get('code') || undefined }
      } catch {
        return null
      }
    }
    if (/^https?:\/\//i.test(trimmed)) {
      return { url: trimmed.replace(/\/+$/, ''), token: '' }
    }
    return null
  }

  async installDsh(): Promise<{ ok: boolean; error?: string; status?: { installed: boolean; source: string } }> {
    return this.request('/api/dsh/install', { method: 'POST' })
  }

  async getTunnelStatus(): Promise<CloudTunnelStatus> {
    return this.request<CloudTunnelStatus>('/api/tunnel/status')
  }

  async startTunnel(): Promise<{ ok: boolean; error?: string } & CloudTunnelStatus> {
    return this.request('/api/tunnel/start', { method: 'POST' })
  }

  async stopTunnel(): Promise<{ ok: boolean } & CloudTunnelStatus> {
    return this.request('/api/tunnel/stop', { method: 'POST' })
  }

  /**
   * Subscribes to global SSE event stream with monotonic after_seq catchup and
   * instant wake-reconnect on Wi-Fi <-> 5G switches or phone unlock.
   */
  subscribeEvents(onEvent: (ev: CloudEventEnvelope) => void): () => void {
    let closed = false
    let ctrl: AbortController | null = null
    let wakeResolve: (() => void) | null = null

    const triggerReconnect = () => {
      try {
        ctrl?.abort()
      } catch {
        // ignore
      }
      if (wakeResolve) {
        const r = wakeResolve
        wakeResolve = null
        r()
      }
    }

    const onOnline = () => triggerReconnect()
    const onVisible = () => {
      if (typeof document !== 'undefined' && document.visibilityState === 'visible') {
        triggerReconnect()
      }
    }
    if (typeof window !== 'undefined') {
      window.addEventListener('online', onOnline)
    }
    if (typeof document !== 'undefined') {
      document.addEventListener('visibilitychange', onVisible)
    }

    const sleepOrWake = (ms: number) =>
      new Promise<void>((resolve) => {
        wakeResolve = resolve
        window.setTimeout(() => {
          if (wakeResolve === resolve) wakeResolve = null
          resolve()
        }, ms)
      })

    const connect = async () => {
      let backoffMs = 1500
      while (!closed) {
        const base = this.getServerUrl()
        if (!base) {
          await sleepOrWake(2500)
          continue
        }
        ctrl = new AbortController()
        try {
          const afterSeq = this.getLastSeq()
          const resp = await fetch(`${base}/api/events/stream?after_seq=${afterSeq}`, {
            headers: this.headers({ Accept: 'text/event-stream' }),
            signal: ctrl.signal,
          })
          if (!resp.ok || !resp.body) {
            throw new Error(`SSE HTTP ${resp.status}`)
          }
          backoffMs = 1500
          const reader = resp.body.getReader()
          const decoder = new TextDecoder()
          let buf = ''
          while (!closed) {
            const { value, done } = await reader.read()
            if (done || closed) break
            buf += decoder.decode(value, { stream: true })
            const lines = buf.split('\n')
            buf = lines.pop() || ''
            for (const line of lines) {
              const trimmed = line.trim()
              if (!trimmed.startsWith('data:')) continue
              const ev = JSON.parse(trimmed.slice(5).trim()) as CloudEventEnvelope
              if (closed) return
              if (ctrl.signal.aborted) throw new Error("reconnect")
              if (ev.type === 'ping') continue
              onEvent(ev)
              if (closed || ev.type === 'resync_required') return
              if (ev.seq) this.setLastSeq(ev.seq)
            }
          }
        } catch {
          // reconnect with bounded backoff (immediately cut short on network/visibility wake)
        }
        if (!closed) {
          await sleepOrWake(backoffMs)
          backoffMs = Math.min(6000, Math.round(backoffMs * 1.4))
        }
      }
    }

    void connect()
    return () => {
      closed = true
      if (typeof window !== 'undefined') window.removeEventListener('online', onOnline)
      if (typeof document !== 'undefined') document.removeEventListener('visibilitychange', onVisible)
      triggerReconnect()
    }
  }
}

export const cloudClient = new CloudComputerClient()
