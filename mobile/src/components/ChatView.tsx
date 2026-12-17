import { MailCard, ProposalPreview, SecureStoreCard, SecureStoreSheet, TrialCard } from './WorkflowCards'
import React, { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { flushSync } from 'react-dom'
import {
  ArrowLeft,
  ArrowUp,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock,
  Download,
  FileSpreadsheet,
  FileText,
  Image as ImageIcon,
  KeyRound,
  Laptop,
  Loader2,
  Mic,
  MoreVertical,
  Paperclip,
  Plus,
  QrCode,
  ShieldAlert,
  Smartphone,
  Sparkles,
  Square,
  SquarePen,
  X,
} from 'lucide-react'
import { cloudClient } from '../services/cloudClient'
import { unifiedBridge } from '../services/bridge'
import type { AttachmentItem, Bot, ChatMessage } from '../types'
import { luminousTintStyle, triggerHaptic } from '../utils/appleMotion'
import { BotAvatar } from './BotAvatar'
import { ChatMarkdown } from './ChatMarkdown'
import { CloudImage } from './CloudImage'

export type ChatTargetMode = 'auto' | 'phone' | 'computer'

async function compressImageIfNeeded(file: File): Promise<File> {
  if (!file.type.startsWith('image/') || file.size < 450 * 1024) return file
  try {
    const bmp = await createImageBitmap(file)
    const maxSide = 1600
    const scale = Math.min(1, maxSide / Math.max(bmp.width, bmp.height))
    const w = Math.max(1, Math.round(bmp.width * scale))
    const h = Math.max(1, Math.round(bmp.height * scale))
    const canvas = document.createElement('canvas')
    canvas.width = w
    canvas.height = h
    const ctx = canvas.getContext('2d')
    if (!ctx) return file
    ctx.drawImage(bmp, 0, 0, w, h)
    bmp.close()
    const blob = await new Promise<Blob | null>((resolve) =>
      canvas.toBlob(resolve, 'image/jpeg', 0.84),
    )
    if (!blob) return file
    const nextName = file.name.replace(/\.[^.]+$/, '') + '.jpg'
    return new File([blob], nextName, { type: 'image/jpeg' })
  } catch {
    return file
  }
}

export type SendResult = { ok: boolean; status: 'accepted' | 'failed' | 'unknown'; error?: string }

interface ChatViewProps {
  bot: Bot
  phoneOnly?: boolean
  localSaveError?: boolean
  threadId?: string
  messages: ChatMessage[]
  isTyping: boolean
  activeRunId?: string | null
  activeSteps?: ChatMessage['computerSteps']
  partial?: string
  initialDraft?: string
  page: { before: string; after: string; error: boolean }
  onPage: (direction: 'before' | 'after' | 'initial') => Promise<void>
  focusMessageId?: string
  defaultTargetMode?: ChatTargetMode
  onBack: () => void
  onSendMessage: (text: string, files?: File[], targetMode?: ChatTargetMode, clientMessageId?: string) => Promise<SendResult>
  onCancelRun?: () => void
  onNewThread: () => void
  onOpenBotDetails: () => void
  onOpenComputer: (takeover?: boolean) => void
  onOpenVoiceCall: () => void
  onResolveApproval: (
    messageId: string,
    decision: 'approved' | 'rejected',
  ) => void
  onCreateAutomationFromChat: () => void
}

function StepStatusIcon({ status }: { status?: string }) {
  if (status === 'done') {
    return <CheckCircle2 size={14} className="shrink-0 text-[#34C759]" />
  }
  if (status === 'waiting') {
    return <Clock size={14} className="shrink-0 text-[#FF9500]" />
  }
  if (status === 'error' || status === 'rejected') {
    return <X size={14} className="shrink-0 text-[#FF3B30]" />
  }
  return <Loader2 size={14} className="shrink-0 animate-spin text-black/48" />
}

function StepRows({ steps }: { steps: NonNullable<ChatMessage['computerSteps']> }) {
  return (
    <div className="space-y-1.5">
      {steps.map((step) => step.child_run_id ? (
        <details key={step.id} className="min-w-0 rounded-xl bg-black/[0.035] px-3 py-2 text-[12.5px]">
          <summary className={step.child_outcome === 'succeeded' ? 'text-black/70' : 'text-orange-700'}>
            {step.child_bot} · {step.child_outcome === 'succeeded' ? '已完成' :
              step.child_outcome === 'partial' ? '部分完成' : '未完成'} · {step.child_steps?.length || 0} 步
            {!!step.child_files?.length && ' · ' + step.child_files.length + ' 个文件'}
          </summary>
          <p className="mt-1 break-words text-black/65">{step.detail}</p>
          {!!step.child_steps?.length && (
            <div className="mt-2 border-t border-black/[0.06] pt-2">
              <StepRows steps={step.child_steps} />
            </div>
          )}
          {step.child_files?.map(file => <p className="mt-1 break-all" key={file.id}>附件 · {file.name}</p>)}
        </details>
      ) : (
        <div
          key={step.id}
          className="flex items-start gap-2 text-[12.5px] leading-[1.42] text-black/62"
        >
          <span className="mt-[2px]">
            <StepStatusIcon status={step.status} />
          </span>
          <span className="min-w-0 flex-1 break-words">
            {step.label}
            {step.detail && <span className="mt-0.5 block text-[11.5px] text-black/45">{step.detail}</span>}
          </span>
        </div>
      ))}
    </div>
  )
}

function StepList({
  steps,
  live = false,
}: {
  steps: NonNullable<ChatMessage['computerSteps']>
  live?: boolean
}) {
  const [expanded, setExpanded] = useState(false)
  if (!steps.length) return null
  const latest = steps[steps.length - 1]
  const hasMore = steps.length > 1 || Boolean(latest.detail) || Boolean(latest.child_run_id)

  return (
    <div
      className={
        live
          ? 'apple-bubble-bot max-w-[89%] overflow-hidden rounded-[20px] px-3.5 py-2.5'
          : 'mt-3 border-t border-black/[0.065] pt-2.5'
      }
    >
      <button
        type="button"
        onClick={() => {
          if (!hasMore) return
          triggerHaptic(5)
          setExpanded((v) => !v)
        }}
        aria-expanded={expanded}
        className={`flex w-full items-center gap-2 text-left text-[12.5px] ${
          hasMore ? 'cursor-pointer active:opacity-70' : 'cursor-default'
        }`}
      >
        <StepStatusIcon status={latest.status} />
        <span className="min-w-0 flex-1 truncate font-medium text-black/68">
          {latest.label}
        </span>
        {steps.length > 1 && (
          <span className="tabular-nums shrink-0 rounded-full bg-black/[0.05] px-2 py-0.5 text-[11px] font-medium text-black/48">
            {steps.length} 步
          </span>
        )}
        {hasMore && (
          <ChevronDown
            size={14}
            strokeWidth={2.1}
            className={`shrink-0 text-black/38 transition-transform duration-200 ${
              expanded ? 'rotate-180' : ''
            }`}
          />
        )}
      </button>

      {expanded && (
        <div className="mt-2.5 border-t border-black/[0.06] pt-2.5 pl-0.5">
          <StepRows steps={steps} />
        </div>
      )}
    </div>
  )
}

const VoiceWaveIcon: React.FC = () => (
  <svg width="20" height="20" viewBox="0 0 20 20" fill="none">
    <rect x="2.5" y="7.5" width="2" height="5" rx="1" fill="white" />
    <rect x="6" y="4.5" width="2" height="11" rx="1" fill="white" />
    <rect x="9.5" y="2.5" width="2" height="15" rx="1" fill="white" />
    <rect x="13" y="5.5" width="2" height="9" rx="1" fill="white" />
    <rect x="16.5" y="8" width="2" height="4" rx="1" fill="white" />
  </svg>
)

export const ChatView: React.FC<ChatViewProps> = ({
  bot,
  threadId,
  messages,
  isTyping,
  activeRunId,
  activeSteps,
  partial,
  initialDraft,
  focusMessageId, page, onPage,
  defaultTargetMode = 'auto',
  phoneOnly = false,
  localSaveError = false,
  onBack,
  onSendMessage,
  onCancelRun,
  onNewThread,
  onOpenBotDetails,
  onOpenComputer,
  onOpenVoiceCall,
  onResolveApproval,
  onCreateAutomationFromChat,
}) => {
  const [input, setInput] = useState(initialDraft || '')
  const [targetMode, setTargetMode] = useState<ChatTargetMode>(defaultTargetMode)
  const [showPlusSheet, setShowPlusSheet] = useState(false)
  const [secureSheet, setSecureSheet] = useState<{
    messageId?: string
    url?: string
    account?: string
    purpose?: string
  } | null>(null)
  const [savedCardIds, setSavedCardIds] = useState<Record<string, string>>({})
  const [capturingQrMsgId, setCapturingQrMsgId] = useState<string | null>(null)
  const [isDictating, setIsDictating] = useState(false)
  const [dictationHint, setDictationHint] = useState<string | null>(null)
  const [pendingFiles, setPendingFiles] = useState<File[]>([])
  const voiceSeq = useRef(0)
  const dictating = useRef(false)
  const cancelDictation = () => {
    if (!dictating.current) return
    ++voiceSeq.current
    dictating.current = false
    unifiedBridge.stopListening()
    setIsDictating(false)
    setDictationHint(null)
  }
  useEffect(() => {
    const hidden = () => { if (document.hidden) cancelDictation() }
    document.addEventListener('visibilitychange', hidden)
    window.addEventListener('pagehide', cancelDictation)
    window.addEventListener('phonework-audio-interrupted', cancelDictation)
    return () => {
      document.removeEventListener('visibilitychange', hidden)
      window.removeEventListener('pagehide', cancelDictation)
      window.removeEventListener('phonework-audio-interrupted', cancelDictation)
      cancelDictation()
    }
  }, [])
  const [lightboxImg, setLightboxImg] = useState<{ url: string; name: string } | null>(null)
  const [savedGalleryToast, setSavedGalleryToast] = useState(false)
  const scrollRef = useRef<HTMLDivElement | null>(null)
  const inputRef = useRef<HTMLInputElement | null>(null)
  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const imageInputRef = useRef<HTMLInputElement | null>(null)

  const focusRef = useRef<HTMLDivElement | null>(null)
  const focused = useRef<string | undefined>(undefined)
  const paging = useRef(false)
  const atBottom = useRef(true)
  const more = async (direction: 'before' | 'after' | 'initial') => {
    if (paging.current) return
    paging.current = true
    const el = scrollRef.current
    const anchor = el?.querySelector<HTMLElement>('[data-message]')
    const top = anchor?.getBoundingClientRect().top || 0
    try {
      await onPage(direction)
      if (el && anchor?.isConnected && direction === 'before') el.scrollTop += anchor.getBoundingClientRect().top - top
    } finally { paging.current = false }
  }
  useLayoutEffect(() => {
    if (focusMessageId && focusRef.current && focused.current !== focusMessageId) {
      focused.current = focusMessageId
      focusRef.current.scrollIntoView({ block: 'center' })
      atBottom.current = false
      return
    }
    if (!paging.current && atBottom.current && scrollRef.current && !page.after)
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight
  }, [messages, isTyping, bot.id, activeSteps?.length, partial, focusMessageId, page.after])

  const retry = useRef<{ id: string; text: string; files: File[]; mode: ChatTargetMode } | null>(null)
  const sending = useRef(false)
  const compressed = useRef(new WeakMap<File, File>())
  const [busy, setBusy] = useState(false)
  const [sendError, setSendError] = useState('')

  const handleSubmit = async (e?: React.FormEvent, prompt?: string) => {
    e?.preventDefault()
    cancelDictation()
    if (sending.current) return
    if (prompt && (input || pendingFiles.length)) {
      setInput((current) => current + prompt)
      return
    }
    const snapshot = prompt ?? input
    const trimmed = snapshot.trim()
    if (!trimmed && pendingFiles.length === 0) return
    sending.current = true
    if (prompt) setInput(prompt)
    setBusy(true)
    setSendError('')
    triggerHaptic(8)
    try {
      const filesToSend = await Promise.all(pendingFiles.map(async (file) => {
        const result = compressed.current.get(file) || await compressImageIfNeeded(file)
        compressed.current.set(file, result)
        return result
      }))
      const finalText = trimmed || `我发了一张图片/文件（${pendingFiles.map((f) => f.name).join('、')}），请帮我查看并处理。`
      const last = retry.current
      if (!last || last.text !== finalText || last.mode !== targetMode ||
          last.files.length !== pendingFiles.length || last.files.some((file, i) => file !== pendingFiles[i])) {
        const id = Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2, '0')).join('')
        retry.current = { id, text: finalText, files: pendingFiles, mode: targetMode }
      }
      const result = await onSendMessage(finalText, filesToSend, targetMode, retry.current?.id)
      if (result.ok && result.status === 'accepted') {
        retry.current = null
        flushSync(() => {
          setInput((current) => current.startsWith(snapshot) ? current.slice(snapshot.length) : current)
          setPendingFiles((current) => current.filter((file) => !pendingFiles.includes(file)))
        })
        if (phoneOnly) inputRef.current?.blur()
      } else {
        if (result.status === 'failed') retry.current = null
        setSendError(result.error || '发送失败，草稿已保留')
      }
    } catch {
      setSendError('未能确认发送结果，请核对消息后重试')
    } finally {
      sending.current = false
      setBusy(false)
    }
  }

  const handleFilesSelected = (list: FileList | null) => {
    if (!list || list.length === 0) return
    const selected = Array.from(list) // Snapshot live FileList before resetting the input.
    setPendingFiles((prev) => [...prev, ...selected])
    setShowPlusSheet(false)
    inputRef.current?.focus()
  }

  const handleMicToggle = async () => {
    triggerHaptic(8)
    if (dictating.current) return cancelDictation()
    const seq = ++voiceSeq.current
    dictating.current = true
    setIsDictating(true)
    setDictationHint('正在听你说话…')
    const res = await unifiedBridge.dictateOnce()
    if (seq !== voiceSeq.current) return
    dictating.current = false
    setIsDictating(false)
    const spoken = res.text?.trim()
    if (res.ok && spoken) {
      setDictationHint(null)
      setInput(current => current ? current + ' ' + spoken : spoken)
      inputRef.current?.focus()
    } else {
      setDictationHint(res.error || '未听清楚，请再点一次麦克风')
      window.setTimeout(() => { if (seq === voiceSeq.current) setDictationHint(null) }, 3000)
    }
  }

  const renderAttachmentIcon = (kind: AttachmentItem['kind']) => {
    switch (kind) {
      case 'spreadsheet':
        return <FileSpreadsheet size={15} className="text-[#28A745]" />
      case 'image':
        return <ImageIcon size={15} className="text-[#007AFF]" />
      default:
        return <FileText size={15} className="text-[#FF9500]" />
    }
  }

  const showLiveBanner =
    !phoneOnly && bot.computer.isRunning &&
    (messages.length > 0 || bot.computer.needsHumanTakeover)

  return (
    <div className="animate-slide-right relative flex h-full w-full flex-col bg-white">
      {/* Apple HIG Scroll Edge Blur Mask behind Floating Glass Chrome */}
      <div className="scroll-edge-top pointer-events-none absolute inset-x-0 top-0 z-20 h-32" />

      {/* Top Floating Liquid Glass Navigation Bar */}
      <div className="safe-top-overlay absolute inset-x-0 z-30 flex items-start justify-between px-4">
        {/* Left Back Glass Pill (44x44pt HIG target) */}
        <button
          type="button"
          onClick={() => {
            triggerHaptic(6)
            onBack()
          }}
          aria-label="返回"
          className="liquid-glass apple-press flex h-[44px] w-[44px] items-center justify-center rounded-full text-black/85"
        >
          <ArrowLeft size={20} strokeWidth={2} />
        </button>

        {/* Center Sculpted Bot Avatar + Floating Liquid Glass Name Pill */}
        <button
          type="button"
          onClick={() => {
            triggerHaptic(6)
            onOpenBotDetails()
          }}
          className="apple-press flex flex-col items-center"
        >
          <BotAvatar
            shape={bot.shape}
            color={bot.color}
            size={48}
            eyeTilt={bot.eyeTilt}
            isPrimary={bot.isPrimary}
            status={bot.status}
          />
          <span className="liquid-glass apple-headline -mt-2 rounded-full px-3.5 py-1 text-[13.5px] font-semibold text-black">
            {bot.name}
          </span>
        </button>

        {/* Right Dual Action Liquid Glass Pill */}
        <div className="liquid-glass flex h-[44px] items-center rounded-full px-1">
          <button
            type="button"
            onClick={() => {
              triggerHaptic(6)
              onOpenBotDetails()
            }}
            aria-label="机器人详情与设置"
            className="apple-press flex h-[38px] w-[38px] items-center justify-center rounded-full text-black/85"
          >
            <MoreVertical size={18} strokeWidth={1.9} />
          </button>
          <div className="h-4 w-[0.5px] bg-black/[0.08]" />
          <button
            type="button"
            onClick={() => {
              triggerHaptic(6)
              onNewThread()
            }}
            aria-label="新对话"
            className="apple-press flex h-[38px] w-[38px] items-center justify-center rounded-full text-black/85"
          >
            <SquarePen size={18} strokeWidth={1.9} />
          </button>
        </div>
      </div>

      {/* Content Layer: Crisp White Message Canvas */}
      <div
        ref={scrollRef}
        style={{ overflowAnchor: 'none' }}
        onScroll={e => {
          const el = e.currentTarget
          atBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 60
          if (el.scrollTop <= 10 && page.before && !page.error) void more('before')
        }}
        className="no-scrollbar safe-chat-scroll-top flex-1 overflow-y-auto px-4 pb-40"
      >
        {page.before && <button className="block w-full py-3 text-xs text-black/50" onClick={() => void more('before')}>加载更早消息</button>}
        {page.error && <button className="block w-full py-3 text-xs text-red-600" onClick={() => void more('initial')}>消息加载失败，点击重试</button>}
        {/* Subtle Live Computer Status Chip */}
        {showLiveBanner && (
          <div className="mb-4 flex justify-center">
            <button
              type="button"
              onClick={() => {
                triggerHaptic(8)
                onOpenComputer(bot.computer.needsHumanTakeover)
              }}
              className={`apple-press inline-flex items-center gap-2 rounded-full px-3.5 py-1.5 text-[12.5px] font-medium ${
                bot.computer.needsHumanTakeover
                  ? 'bg-[#FF9500]/12 text-[#B25E00] ring-[0.5px] ring-[#FF9500]/30'
                  : 'bg-[#F2F2F7] text-black/70 ring-[0.5px] ring-black/[0.05]'
              }`}
            >
              <span
                className={`h-2 w-2 rounded-full ${
                  bot.computer.needsHumanTakeover
                    ? 'animate-pulse bg-[#FF9500]'
                    : 'animate-pulse bg-[#34C759]'
                }`}
              />
              <span>
                {bot.computer.needsHumanTakeover
                  ? '需要你接管电脑完成登录'
                  : bot.statusText || bot.computer.statusLabel}
              </span>
              <ChevronRight size={14} className="opacity-50" />
            </button>
          </div>
        )}

        {/* Empty State (pure clean canvas matching Screenshot 1) */}
        {messages.length === 0 && !isTyping ? (
          <div className="flex h-[58vh] flex-col items-center justify-end pb-4">
            <div className="flex flex-wrap justify-center gap-2 px-1">
              {(phoneOnly ? ['打开计算器', '查一下手机电量', '打开设置'] : [
                '帮我查下周飞新加坡的机票并做表',
                '监控我邮箱里的新账单并归档',
                '打开云端电脑看看当前状态',
              ]).map((prompt) => (
                <button
                  key={prompt}
                  type="button"
                  onClick={() => {
                    triggerHaptic(6)
                    if (prompt.includes('打开云端电脑')) {
                      onOpenComputer(false)
                    } else {
                      void handleSubmit(undefined, prompt)
                    }
                  }}
                  className="liquid-glass-chip apple-press rounded-full px-4 py-2 text-[13px] font-medium text-black/72"
                >
                  {prompt}
                </button>
              ))}
            </div>
          </div>
        ) : (
          <div className="space-y-3.5">
            {messages.map((msg) => (
              <div key={msg.id} data-message={msg.id} ref={msg.id === focusMessageId ? focusRef : undefined}
                className={msg.id === focusMessageId ? 'space-y-3 rounded-2xl ring-2 ring-blue-400/50' : 'space-y-3'}>
                {msg.timeDivider && (
                  <div className="tabular-nums py-1 text-center text-[12px] font-medium text-black/40">
                    {msg.timeDivider}
                  </div>
                )}

                <div
                  className={`flex ${
                    msg.role === 'user' ? 'justify-end' : 'justify-start'
                  }`}
                >
                  {msg.role === 'user' ? (
                    <div
                      className="max-w-[82%] space-y-2 overflow-hidden break-words rounded-[22px] rounded-br-[7px] px-4 py-2.5 text-[15.5px] leading-[1.5] text-white"
                      style={luminousTintStyle(bot.color)}
                    >
                      {msg.attachments && msg.attachments.filter((a) => a.kind === 'image' && a.downloadUrl).length > 0 && (
                        <div className="space-y-1.5">
                          {msg.attachments
                            .filter((a) => a.kind === 'image' && a.downloadUrl)
                            .map((att) => (
                              <button
                                key={`uimg-${att.id}`}
                                type="button"
                                onClick={() => setLightboxImg({ url: att.downloadUrl!, name: att.name })}
                                className="block w-full overflow-hidden rounded-2xl bg-black/15"
                              >
                                <CloudImage
                                  src={att.downloadUrl}
                                  alt={att.name}
                                  className="max-h-[200px] w-full object-cover"
                                />
                              </button>
                            ))}
                        </div>
                      )}
                      <div>{msg.content}</div>
                    </div>
                  ) : (
                    <div className="max-w-[89%] min-w-0 space-y-2.5">
                      <div className="apple-bubble-bot overflow-hidden break-words rounded-[22px] rounded-bl-[7px] px-4 py-3.5 text-[15.5px] leading-[1.6] text-black/90">
                        <ChatMarkdown text={msg.content} />

                        {/* Computer Activity Steps */}
                        {!!msg.computerSteps?.length && <StepList steps={msg.computerSteps} />}

                        {/* File Attachments (inline tappable image preview + save-to-gallery lightbox + download) */}
                        {msg.attachments && msg.attachments.length > 0 && (
                          <div className="mt-3 space-y-2">
                            {msg.attachments
                              .filter((att) => att.kind === 'image' && att.downloadUrl)
                              .map((att) => (
                                <button
                                  key={`img-${att.id}`}
                                  type="button"
                                  onClick={() => {
                                    triggerHaptic(6)
                                    setLightboxImg({ url: att.downloadUrl!, name: att.name })
                                  }}
                                  className="apple-card apple-press block w-full overflow-hidden rounded-[18px] p-1.5 text-left"
                                >
                                  <CloudImage
                                    src={att.downloadUrl}
                                    alt={att.name}
                                    className="max-h-[240px] w-full rounded-[13px] object-contain"
                                  />
                                  <div className="mt-1.5 flex items-center justify-between px-1.5 pb-0.5 text-[11px] font-medium text-black/48">
                                    <span className="truncate">{att.name}</span>
                                    <span className="shrink-0 text-[#007AFF]">放大 / 保存</span>
                                  </div>
                                </button>
                              ))}
                            {msg.attachments.some((att) => !(att.kind === 'image' && att.downloadUrl)) && (
                              <div className="flex flex-wrap gap-2">
                                {msg.attachments
                                  .filter((att) => !(att.kind === 'image' && att.downloadUrl))
                                  .map((att) =>
                                    att.downloadUrl ? (
                                  <button
                                    key={att.id}
                                    type="button"
                                    onClick={() => void unifiedBridge.downloadAndOpenFile(
                                      att.downloadUrl!, att.name, att.mimeType || 'application/octet-stream', cloudClient.getToken(),
                                    ).catch(() => window.alert('下载失败，请检查连接或文件是否存在'))}
                                    className="apple-card apple-press flex items-center gap-2 rounded-xl px-3 py-2 text-left text-[12.5px] font-medium text-black"
                                  >
                                    {renderAttachmentIcon(att.kind)}
                                    <span className="max-w-[140px] truncate">
                                      {att.name}
                                    </span>
                                    <span className="tabular-nums text-[11px] text-black/45">
                                      {att.size}
                                    </span>
                                    <Download size={12} className="text-black/45" />
                                  </button>
                                ) : (
                                  <button
                                    key={att.id}
                                    type="button"
                                    onClick={() => {
                                      triggerHaptic(6)
                                      onOpenComputer(false)
                                    }}
                                    className="apple-card apple-press flex items-center gap-2 rounded-xl px-3 py-2 text-left text-[12.5px] font-medium text-black"
                                  >
                                    {renderAttachmentIcon(att.kind)}
                                    <span className="max-w-[160px] truncate">
                                      {att.name}
                                    </span>
                                    <span className="tabular-nums text-[11px] text-black/45">
                                      {att.size}
                                    </span>
                                  </button>
                                ),
                              )}
                              </div>
                            )}
                          </div>
                        )}

                        {/* Live Computer Peek Link */}
                        {msg.isLiveComputerLink && (
                          <button
                            type="button"
                            onClick={() => {
                              triggerHaptic(6)
                              onOpenComputer(false)
                            }}
                            className="apple-card apple-press mt-3 inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 text-[12.5px] font-medium text-black/80"
                          >
                            <Laptop size={13} strokeWidth={2} />
                            <span>查看 {bot.name} 的电脑</span>
                            <ChevronRight size={13} className="text-black/35" />
                          </button>
                        )}
                      </div>

                      {/* Muse-style Encrypted Secure Store Card */}
                      {msg.secureStoreCard && (
                        <SecureStoreCard
                          card={{
                            ...msg.secureStoreCard,
                            status: savedCardIds[msg.id] ? 'saved' : msg.secureStoreCard.status,
                            domain: savedCardIds[msg.id] || msg.secureStoreCard.domain,
                          }}
                          onOpenSheet={() => {
                            triggerHaptic(8)
                            setSecureSheet({
                              messageId: msg.id,
                              url: msg.secureStoreCard?.site_url || msg.secureStoreCard?.domain,
                              account: msg.secureStoreCard?.account_hint,
                              purpose: msg.secureStoreCard?.purpose,
                            })
                          }}
                        />
                      )}

                      {/* Apple HIG Approval / Human Takeover Card */}
                      {msg.skillDraft && <TrialCard skill={msg.skillDraft} botId={msg.botId} />}
                      {msg.approvalCard?.mail && <MailCard key={msg.approvalCard.id + '-' + msg.approvalCard.revision}
                        card={msg.approvalCard} draft={msg.approvalCard.mail} />}
                      {msg.approvalCard && !msg.approvalCard.mail && (
                        <div className="apple-card rounded-[22px] p-4">
                          <div className="flex items-start gap-3">
                            <div
                              className="mt-0.5 flex h-10 w-10 shrink-0 items-center justify-center rounded-[13px] shadow-[inset_0_0_0_0.5px_rgba(0,0,0,0.05)]"
                              style={{
                                backgroundColor:
                                  msg.approvalCard.kind === 'login'
                                    ? 'rgba(255, 149, 0, 0.14)'
                                    : `${bot.color}16`,
                                color:
                                  msg.approvalCard.kind === 'login'
                                    ? '#D97706'
                                    : bot.color,
                              }}
                            >
                              {msg.approvalCard.kind === 'login' ? (
                                <Laptop size={17} />
                              ) : (
                                <ShieldAlert size={17} />
                              )}
                            </div>
                            <div className="min-w-0 flex-1">
                              <div className="apple-headline text-[14.5px] font-semibold text-black">
                                {msg.approvalCard.title}
                              </div>
                              <p className="mt-1 text-[13px] leading-[1.48] text-black/62">
                                {msg.approvalCard.description}
                              </p>
                              {msg.approvalCard.meta && (
                                <div className="mt-1.5 text-[11.5px] text-black/42">
                                  {msg.approvalCard.meta}
                                </div>
                              )}
                            </div>
                          </div>

                          {msg.approvalCard.proposal && <ProposalPreview proposal={msg.approvalCard.proposal} />}
                          {msg.approvalCard.status === 'pending' ? (
                            msg.approvalCard.kind === 'login' ? (
                              <div className="mt-3.5 space-y-2">
                                <div className="flex items-center gap-2">
                                  <button
                                    type="button"
                                    onClick={() => {
                                      triggerHaptic(10)
                                      onOpenComputer(true)
                                    }}
                                    className="apple-press min-h-[40px] flex-1 rounded-full text-[13.5px] font-semibold text-white"
                                    style={luminousTintStyle(bot.color)}
                                  >
                                    {msg.approvalCard.actionLabel}
                                  </button>
                                  <button
                                    type="button"
                                    onClick={() => {
                                      triggerHaptic(8)
                                      setSecureSheet({
                                        url: msg.approvalCard?.meta,
                                      })
                                    }}
                                    className="apple-btn-secondary apple-press flex min-h-[40px] items-center gap-1 rounded-full px-3.5 text-[13px] font-semibold text-black/82"
                                  >
                                    <KeyRound size={14} />
                                    <span>密码箱填入</span>
                                  </button>
                                  <button
                                    type="button"
                                    disabled={capturingQrMsgId === msg.id}
                                    onClick={async () => {
                                      triggerHaptic(8)
                                      setCapturingQrMsgId(msg.id)
                                      try {
                                        await cloudClient.captureQrToChat(
                                          bot.id,
                                          threadId || `thread-${bot.id}`,
                                        )
                                      } catch {
                                        // ignore
                                      } finally {
                                        setCapturingQrMsgId(null)
                                      }
                                    }}
                                    aria-label="截取高清二维码发到聊天"
                                    className="apple-btn-secondary apple-press flex min-h-[40px] items-center gap-1 rounded-full px-3 text-[12.5px] font-medium text-black/78 disabled:opacity-45"
                                  >
                                    <QrCode size={14} />
                                    <span>{capturingQrMsgId === msg.id ? '截取中' : '截码'}</span>
                                  </button>
                                </div>
                              </div>
                            ) : (
                              <div className="mt-3.5 flex items-center gap-2">
                                <button
                                  type="button"
                                  onClick={() => {
                                    triggerHaptic(10)
                                    onResolveApproval(msg.id, 'approved')
                                  }}
                                  className="apple-press min-h-[40px] flex-1 rounded-full text-[14px] font-semibold text-white"
                                  style={luminousTintStyle(bot.color)}
                                >
                                  {msg.approvalCard.actionLabel}
                                </button>
                                <button
                                  type="button"
                                  onClick={() => {
                                    triggerHaptic(6)
                                    onResolveApproval(msg.id, 'rejected')
                                  }}
                                  className="apple-btn-secondary apple-press min-h-[40px] rounded-full px-4 text-[14px] font-medium text-black/75"
                                >
                                  {msg.approvalCard.secondaryLabel || '拒绝'}
                                </button>
                              </div>
                            )
                          ) : (
                            <div className="mt-3 flex items-center gap-1.5 text-[13px] font-medium"
                              style={{ color: msg.approvalCard.status === 'approved' ? '#28A745' : '#666' }}>
                              {msg.approvalCard.status === 'approved' && <Check size={14} strokeWidth={2.5} />}
                              <span>
                                {msg.approvalCard.status === 'expired' ? '任务已中断，请重新发起' : msg.approvalCard.status === 'approved'
                                  ? (msg.approvalCard.kind === 'login' ? '已交还控制权' : '已批准并交由 Bot 继续推进')
                                  : '已暂缓执行'}
                              </span>
                            </div>
                          )}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              </div>
            ))}

            {page.after && <button className="block w-full py-3 text-xs text-black/50" onClick={() => void more('after')}>加载后续消息</button>}
            {isTyping && partial && (
              <div className="apple-bubble-bot max-w-[89%] overflow-hidden break-words rounded-[22px] rounded-bl-[7px] px-4 py-3 text-[15.5px] leading-[1.6] text-black/90">
                <ChatMarkdown text={partial} />
              </div>
            )}
            {/* Bot Working Indicator (collapsed to latest step, tap to expand) + Stop Button */}
            {isTyping && (
              <div className="flex items-start gap-2">
                {activeSteps?.length ? (
                  <div className="min-w-0 flex-1">
                    <StepList steps={activeSteps} live />
                  </div>
                ) : (
                  <div className="apple-bubble-bot inline-flex items-center gap-2.5 rounded-full px-4 py-2.5 text-[13.5px] font-medium text-black/68">
                    <span className="flex gap-1">
                      <span className="h-1.5 w-1.5 animate-bounce rounded-full bg-black/35 [animation-delay:-0.2s]" />
                      <span className="h-1.5 w-1.5 animate-bounce rounded-full bg-black/35 [animation-delay:-0.1s]" />
                      <span className="h-1.5 w-1.5 animate-bounce rounded-full bg-black/35" />
                    </span>
                    <span>{bot.statusText || '正在云端电脑上处理…'}</span>
                  </div>
                )}
                {activeRunId && onCancelRun && (
                  <button
                    type="button"
                    onClick={() => {
                      triggerHaptic(10)
                      onCancelRun()
                    }}
                    className="apple-press mt-0.5 inline-flex shrink-0 items-center gap-1 rounded-full bg-[#FF3B30]/12 px-3 py-2 text-[12.5px] font-semibold text-[#D70015]"
                  >
                    <Square size={11} fill="currentColor" />
                    <span>停止</span>
                  </button>
                )}
              </div>
            )}
          </div>
        )}
      </div>

      {/* Bottom '+' Action Sheet (Apple Translucent Sheet) */}
      {showPlusSheet && !phoneOnly && (
        <div
          className="animate-fade-in absolute inset-0 z-40 flex items-end bg-black/28 backdrop-blur-[4px]"
          onClick={() => setShowPlusSheet(false)}
        >
          <div
            className="animate-slide-up w-full rounded-t-[32px] bg-[#F3F3F7]/96 px-4 pt-2.5 pb-8 shadow-[0_-12px_40px_rgba(0,0,0,0.14)] backdrop-blur-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="mx-auto mb-3.5 h-[4.5px] w-9 rounded-full bg-black/20" />
            <div className="mb-3 flex items-center justify-between px-1">
              <span className="apple-headline text-[16px] font-semibold text-black">
                操作与附件
              </span>
              <button
                type="button"
                onClick={() => setShowPlusSheet(false)}
                className="apple-press flex h-8 w-8 items-center justify-center rounded-full bg-black/[0.07] text-black/65"
              >
                <X size={15} />
              </button>
            </div>
            <div className="grid grid-cols-2 gap-2.5">
              <button
                type="button"
                onClick={() => {
                  triggerHaptic(8)
                  setShowPlusSheet(false)
                  onOpenComputer(false)
                }}
                className="apple-card apple-press flex items-center gap-3 rounded-[20px] p-3.5 text-left"
              >
                <div
                  className="flex h-10 w-10 items-center justify-center rounded-full"
                  style={{
                    backgroundColor: `${bot.color}18`,
                    color: bot.color,
                  }}
                >
                  <Laptop size={19} />
                </div>
                <div>
                  <div className="text-[14.5px] font-semibold text-black">
                    查看电脑
                  </div>
                  <div className="text-[12px] text-black/48">
                    实时画面与接管
                  </div>
                </div>
              </button>

              <button
                type="button"
                onClick={() => {
                  triggerHaptic(8)
                  setShowPlusSheet(false)
                  onCreateAutomationFromChat()
                }}
                className="apple-card apple-press flex items-center gap-3 rounded-[20px] p-3.5 text-left"
              >
                <div className="flex h-10 w-10 items-center justify-center rounded-full bg-black/[0.07] text-black">
                  <Clock size={19} />
                </div>
                <div>
                  <div className="text-[14.5px] font-semibold text-black">
                    设为自动化
                  </div>
                  <div className="text-[12px] text-black/48">
                    定时盯盘与跟进
                  </div>
                </div>
              </button>

              <button
                type="button"
                onClick={() => {
                  triggerHaptic(8)
                  imageInputRef.current?.click()
                }}
                className="apple-card apple-press flex items-center gap-3 rounded-[20px] p-3.5 text-left"
              >
                <div className="flex h-10 w-10 items-center justify-center rounded-full bg-[#007AFF]/12 text-[#007AFF]">
                  <ImageIcon size={19} />
                </div>
                <div>
                  <div className="text-[14.5px] font-semibold text-black">
                    照片与截图
                  </div>
                  <div className="text-[12px] text-black/48">
                    上传真图给云电脑
                  </div>
                </div>
              </button>

              <button
                type="button"
                onClick={() => {
                  triggerHaptic(8)
                  fileInputRef.current?.click()
                }}
                className="apple-card apple-press flex items-center gap-3 rounded-[20px] p-3.5 text-left"
              >
                <div className="flex h-10 w-10 items-center justify-center rounded-full bg-[#34C759]/14 text-[#28A745]">
                  <Paperclip size={19} />
                </div>
                <div>
                  <div className="text-[14.5px] font-semibold text-black">
                    上传文件
                  </div>
                  <div className="text-[12px] text-black/48">
                    PDF / Word / Excel
                  </div>
                </div>
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Hidden native file inputs for real cloud uploads */}
      <input
        ref={imageInputRef}
        type="file"
        accept="image/*"
        multiple
        className="hidden"
        onChange={(e) => {
          handleFilesSelected(e.target.files)
          e.target.value = ''
        }}
      />
      <input
        ref={fileInputRef}
        type="file"
        accept=".pdf,.doc,.docx,.xls,.xlsx,.csv,.txt,.md,.json,.py,.zip,image/*"
        multiple
        className="hidden"
        onChange={(e) => {
          handleFilesSelected(e.target.files)
          e.target.value = ''
        }}
      />

      {/* Scroll Edge Bottom Gradient + Floating Liquid Glass Pill Composer */}
      <div className="scroll-edge-bottom-light pointer-events-none absolute inset-x-0 bottom-0 h-36" />

      <form
        onSubmit={(e) => void handleSubmit(e)}
        className="absolute inset-x-0 bottom-0 z-30 px-3.5 pb-5 pt-1"
      >
        <div className="mb-2 flex items-center justify-between px-1">
          {phoneOnly ? (
            <span className="liquid-glass-chip inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 text-[11.5px] font-semibold text-black/68">
              <Smartphone size={12} strokeWidth={2.1} />
              本机操作
            </span>
          ) : <button
            type="button"
            role="switch"
            aria-checked={targetMode === 'computer'}
            onClick={() => {
              triggerHaptic(5)
              setTargetMode((prev) => (prev === 'computer' ? 'auto' : 'computer'))
            }}
            className={`apple-press inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 text-[11.5px] font-semibold transition-all ${
              targetMode === 'computer'
                ? 'text-white'
                : 'liquid-glass-chip text-black/68'
            }`}
            style={targetMode === 'computer' ? luminousTintStyle('#18181B') : undefined}
          >
            <Laptop size={12} strokeWidth={2.1} />
            <span>{targetMode === 'computer' ? '云端电脑 · 已固定' : '云端电脑'}</span>
          </button>}
          {dictationHint && (
            <span className="truncate rounded-full bg-black/78 px-2.5 py-0.5 text-[11px] font-medium text-white">
              {dictationHint}
            </span>
          )}
        </div>

        {localSaveError && <div role="alert" className="px-3 py-1 text-[13px] text-red-600">本机记录保存异常，请暂时不要退出</div>}
        {sendError && (
          <div role="alert" className="px-3 py-1 text-[13px] text-red-600">
            {sendError}
            <button type="button" disabled={busy} onClick={() => void handleSubmit()} className="ml-2 font-semibold">重试</button>
          </div>
        )}
        {pendingFiles.length > 0 && (
          <div className="mb-2 flex flex-wrap gap-1.5 px-1">
            {pendingFiles.map((f, idx) => (
              <span
                key={`${f.name}-${idx}`}
                className="apple-card inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-[12px] font-medium text-black"
              >
                <Paperclip size={11} />
                <span className="max-w-[140px] truncate">{f.name}</span>
                <button
                  type="button"
                  onClick={() => setPendingFiles((prev) => prev.filter((_, i) => i !== idx))}
                  className="text-black/45 hover:text-black"
                >
                  <X size={12} />
                </button>
              </span>
            ))}
          </div>
        )}
        <div className="liquid-glass-composer flex min-h-[54px] items-center gap-2 rounded-full px-2 py-1.5">
          {/* Left '+' Button */}
          <button
            type="button"
            onClick={() => {
              triggerHaptic(6)
              setShowPlusSheet(true)
            }}
            aria-label="更多操作" disabled={phoneOnly}
            className="apple-press flex h-[40px] w-[40px] shrink-0 items-center justify-center rounded-full bg-black/[0.055] text-black/85"
          >
            <Plus size={21} strokeWidth={1.9} />
          </button>

          {/* Input */}
          <input
            ref={inputRef}
            type="text"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder={isDictating ? '正在听写…' : phoneOnly ? '输入手机操作指令' : `询问 ${bot.name}`}
            className="min-w-0 flex-1 bg-transparent px-1 text-[16px] text-black outline-none placeholder:text-black/42"
          />

          {/* Mic Dictation Button (Direct In-Chat Voice) */}
          <button
            type="button"
            onClick={() => void handleMicToggle()}
            aria-label="语音输入" disabled={busy}
            className={`apple-press flex h-[40px] w-[40px] shrink-0 items-center justify-center rounded-full ${
              isDictating
                ? 'animate-pulse bg-[#FF3B30]/16 text-[#FF3B30]'
                : 'bg-black/[0.055] text-black/85'
            }`}
          >
            {isDictating ? (
              <Sparkles size={18} />
            ) : (
              <Mic size={19} strokeWidth={1.85} />
            )}
          </button>

          {/* Right Luminous Bot-Colored Voice / Send Button */}
          {input.trim() || pendingFiles.length > 0 ? (
            <button
              type="submit"
              aria-label="发送" disabled={busy}
              className="apple-press flex h-[40px] w-[40px] shrink-0 items-center justify-center rounded-full text-white"
              style={luminousTintStyle(bot.color)}
            >
              <ArrowUp size={20} strokeWidth={2.4} />
            </button>
          ) : (
            <button
              type="button"
              onClick={() => {
                triggerHaptic(10)
                cancelDictation()
                onOpenVoiceCall()
              }}
              aria-label="实时语音通话" disabled={phoneOnly}
              className="apple-press flex h-[40px] w-[40px] shrink-0 items-center justify-center rounded-full text-white"
              style={luminousTintStyle(bot.color)}
            >
              <VoiceWaveIcon />
            </button>
          )}
        </div>
      </form>

      {/* Muse-style Bottom Sheet for Encrypted Password Box */}
      {secureSheet && (
        <SecureStoreSheet
          botId={bot.id}
          threadId={threadId || `thread-${bot.id}`}
          messageId={secureSheet.messageId}
          initialUrl={secureSheet.url}
          initialAccount={secureSheet.account}
          purpose={secureSheet.purpose}
          onClose={() => setSecureSheet(null)}
          onSaved={(dom) => {
            if (secureSheet.messageId) {
              setSavedCardIds((prev) => ({ ...prev, [secureSheet.messageId!]: dom }))
            }
          }}
        />
      )}

      {/* Fullscreen Image Lightbox + Save to Phone Gallery (great for QR login & charts!) */}
      {lightboxImg && (
        <div
          className="animate-fade-in fixed inset-0 z-50 flex flex-col bg-black/95 text-white"
          onClick={() => setLightboxImg(null)}
        >
          <div className="safe-top-pad flex items-center justify-between px-4 pb-3">
            <span className="max-w-[70%] truncate text-[14px] font-medium text-white/85">
              {lightboxImg.name}
            </span>
            <button
              type="button"
              onClick={() => setLightboxImg(null)}
              className="flex h-9 w-9 items-center justify-center rounded-full bg-white/15 text-white"
            >
              <X size={18} />
            </button>
          </div>
          <div
            className="flex flex-1 items-center justify-center overflow-auto p-3"
            onClick={(e) => e.stopPropagation()}
          >
            <CloudImage
              src={lightboxImg.url}
              alt={lightboxImg.name}
              className="max-h-full max-w-full rounded-xl object-contain"
            />
          </div>
          <div
            className="flex items-center gap-3 px-5 pt-2 pb-8"
            onClick={(e) => e.stopPropagation()}
          >
            <button
              type="button"
              onClick={async () => {
                triggerHaptic(10)
                const r = await unifiedBridge.saveImageToGallery(lightboxImg.url, lightboxImg.name, cloudClient.getToken())
                if (r.ok) {
                  setSavedGalleryToast(true)
                  setTimeout(() => setSavedGalleryToast(false), 2200)
                }
              }}
              className="apple-press flex min-h-[48px] flex-1 items-center justify-center gap-2 rounded-full bg-[#0071EC] text-[15px] font-semibold text-white"
            >
              <Download size={17} />
              <span>{savedGalleryToast ? '已保存到手机相册 ✓' : '保存到手机相册（可扫码）'}</span>
            </button>
          </div>
        </div>
      )}
    </div>
  )
}
