export type BotShape =
  | 'cloud'
  | 'circle'
  | 'squircle'
  | 'blob'
  | 'clover'
  | 'star'
  | 'flower'
  | 'heart'
  | 'shield'
  | 'hex'
  | 'gem'
  | 'egg'

export type BotStatus = 'idle' | 'working' | 'needs_attention' | 'done'

export interface MailDraft {
  to: string
  cc: string
  subject: string
  body: string
  attachments: { name: string; path: string; sha256: string }[]
  attachment_paths: string[]
}

export interface RoutineProposal {
  bot_name: string
  preview: number[]
  fields: {
    trigger_type: string
    notify_mode: string
    trigger_config: { url?: string; keyword?: string; from_contains?: string; subject_contains?: string }
  }
}

export interface SkillDraft {
  id: string
  version: number
  name: string
  parameters_hint: string
  status?: string
  last_test_status?: string
}

export interface ApprovalCardData {
  revision?: number
  mail?: MailDraft
  proposal?: RoutineProposal
  id: string
  kind: 'login' | 'command' | 'send' | 'payment' | 'file' | 'shell' | 'phone'
  title: string
  description: string
  meta?: string
  status: 'pending' | 'approved' | 'rejected' | 'expired'
  actionLabel: string
  secondaryLabel?: string
}

export interface ComputerStep {
  child_run_id?: string
  child_bot?: string
  child_outcome?: string
  child_steps?: ComputerStep[]
  child_files?: {id: string; name: string}[]
  id: string
  label: string
  detail?: string
  status: 'done' | 'running' | 'waiting' | 'rejected' | 'error'
}

export interface AttachmentItem {
  id: string
  name: string
  kind: 'image' | 'pdf' | 'spreadsheet' | 'code' | 'doc'
  size: string
  previewColor?: string
  downloadUrl?: string
  mimeType?: string
}

export interface SecureStoreCardData {
  id: string
  site_url: string
  domain: string
  account_hint?: string
  purpose?: string
  status: 'pending' | 'saved'
  bot_id?: string
  thread_id?: string
  saved_entry_id?: string
}

export interface ChatMessage {
  id: string
  botId: string
  role: 'user' | 'bot'
  content: string
  timestamp: string
  timeDivider?: string
  computerSteps?: ComputerStep[]
  skillDraft?: SkillDraft
  approvalCard?: ApprovalCardData
  secureStoreCard?: SecureStoreCardData
  attachments?: AttachmentItem[]
  isLiveComputerLink?: boolean
}

export interface BotComputerState {
  isRunning: boolean
  activeApp: string
  currentUrl?: string
  statusLabel: string
  cpuPercent: number
  memoryText: string
  diskText: string
  terminalLines: string[]
  screenTitle: string
  screenSubtitle: string
  needsHumanTakeover?: boolean
  takeoverReason?: string
}

export interface Bot {
  id: string
  name: string
  shape: BotShape
  color: string
  isPrimary?: boolean
  eyeTilt?: number
  status: BotStatus
  statusText?: string
  preview?: string
  updatedAt: string
  unreadCount?: number
  instructions: string
  connectedApps: string[]
  memory: string[]
  autoReview: boolean
  computer: BotComputerState
}

export interface QuickConversation {
  projectId?: string
  botId?: string
  archived?: boolean
  pinned?: boolean
  id: string
  title: string
  dateLabel: string
  messages: ChatMessage[]
}

export type EventTrigger = 'email_watcher' | 'webpage_watcher' | 'webhook'

export interface AutomationRoutine {
  eventType?: EventTrigger
  triggerConfig?: Record<string, unknown>
  hookToken?: string
  lastStatus?: string
  runCount?: number
  id: string
  name: string
  botId: string
  schedule: string
  triggerType: 'schedule' | 'event'
  enabled: boolean
  lastRun: string
  nextRun: string
  description: string
  lastResult: string
}

export interface LibraryFile {
  version?: number
  seriesId?: string
  projectId?: string
  threadId?: string
  id: string
  title: string
  kind: 'image' | 'pdf' | 'spreadsheet' | 'code' | 'doc'
  botId: string
  createdAt: string
  size: string
  tag: string
  accent: string
  excerpt: string
  downloadUrl?: string
  mimeType?: string
}

export interface ProjectItem {
  id: string
  name: string
  description: string
  botIds: string[]
  fileCount: number
  updatedAt: string
  memoryNote: string
  color: string
}

export interface AppConnector {
  id: string
  name: string
  category: '效率' | '开发' | '财务' | '通讯'
  description: string
  connected: boolean
  account?: string
  badgeBg: string
  badgeText: string
}

export type ActiveRoute =
  | { view: 'home' }
  | { view: 'bot-chat'; botId: string; draft?: string; messageId?: string }
  | { view: 'quick-chat'; conversationId: string; draft?: string; messageId?: string }
  | { view: 'automations' }
  | { view: 'library'; projectId?: string; file?: LibraryFile }
  | { view: 'projects'; projectId?: string }
  | { view: 'settings'; skillId?: string }
