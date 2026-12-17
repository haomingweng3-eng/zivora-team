import React, { useEffect, useRef, useState } from 'react'
import {
  ArrowDown,
  ArrowLeft,
  ArrowUp,
  ChevronDown,
  ChevronUp,
  CornerDownLeft,
  Delete,
  Globe,
  Hand,
  Keyboard,
  MousePointer2,
  Play,
  QrCode,
  RefreshCw,
  RotateCw,
  Send,
  Smartphone,
  Wifi,
  WifiOff,
  X,
  ZoomIn,
  ZoomOut,
} from 'lucide-react'
import { cloudClient } from '../services/cloudClient'
import type { Bot } from '../types'
import { luminousTintStyle, triggerHaptic } from '../utils/appleMotion'

interface ComputerSheetProps {
  bot: Bot
  threadId?: string
  runId?: string
  initialTakeover?: boolean
  cloudConnected?: boolean
  onClose: () => void
  onHandBack: () => void
}

/**
 * Fullscreen ToDesk / RustDesk-style Mobile Remote Desktop Controller.
 * Features:
 * - Dual target switching: Whole PC Desktop (`desktop`) OR Persistent Browser (`browser`)
 * - Adaptive 15-20 FPS streaming with frame-hash deduplication & 10s heartbeat + auto-reconnect
 * - Pinch-to-zoom (1x ~ 3.5x) & pan + 90-degree landscape rotation
 * - Dual input modes: Direct Touch (tap anywhere to click) & Virtual Trackpad (glide visible mouse cursor)
 * - Native mobile Chinese IME input bar + Right-click / Double-click / Drag / Scroll / Hotkeys
 */
export const ComputerSheet: React.FC<ComputerSheetProps> = ({
  bot,
  threadId,
  runId,
  initialTakeover = false,
  cloudConnected = false,
  onClose,
  onHandBack,
}) => {
  const [target] = useState<'browser'>('browser')
  const [isTakeover, setIsTakeover] = useState(false)
  const [checking, setChecking] = useState(false)
  const [controlMode, setControlMode] = useState<'direct' | 'trackpad'>('direct')
  const [quality, setQuality] = useState<'smooth' | 'hd'>('smooth')
  const [rotated, setRotated] = useState(false)
  const [recording, setRecording] = useState(false)
  const [savingSkill, setSavingSkill] = useState(false)
  const [sendingQr, setSendingQr] = useState(false)
  const [dockExpanded, setDockExpanded] = useState(true)
  const [showKeyboardBar, setShowKeyboardBar] = useState(false)
  const [dragHold, setDragHold] = useState(false)

  // Live WS & frame state
  const wsRef = useRef<WebSocket | null>(null)
  const reconnectTimerRef = useRef<number | null>(null)
  const [wsConnected, setWsConnected] = useState(false)
  const [latencyMs, setLatencyMs] = useState<number | null>(null)
  const [frameUrl, setFrameUrl] = useState<string | null>(null)
  const [liveTitle, setLiveTitle] = useState<string>('正在连接独立云浏览器…')
  const [urlInput, setUrlInput] = useState<string>(bot.computer.currentUrl || 'about:blank')
  const [wsError, setWsError] = useState<string | null>(null)

  // Cursor (normalized 0..1) + Zoom/Pan
  const [cursor, setCursor] = useState<{ nx: number; ny: number }>({ nx: 0.5, ny: 0.5 })
  const [zoom, setZoom] = useState(1)
  const [pan, setPan] = useState<{ x: number; y: number }>({ x: 0, y: 0 })
  const [tapRipple, setTapRipple] = useState<{ nx: number; ny: number } | null>(null)

  // Input bars
  const [remoteText, setRemoteText] = useState('')
  const imgRef = useRef<HTMLImageElement | null>(null)

  // Touch gesture tracking (trackpad + pinch-zoom + pan)
  const touchStateRef = useRef<{
    mode: 'none' | 'single' | 'pinch'
    startX: number
    startY: number
    lastX: number
    lastY: number
    startDist: number
    startZoom: number
    moved: boolean
    startTime: number
    twoFingerStart: number
  }>({
    mode: 'none',
    startX: 0,
    startY: 0,
    lastX: 0,
    lastY: 0,
    startDist: 0,
    startZoom: 1,
    moved: false,
    startTime: 0,
    twoFingerStart: 0,
  })

  const sendWs = (payload: Record<string, unknown>) => {
    if (!isTakeover && payload.type !== 'claim' && payload.type !== 'set_quality') return
    const ws = wsRef.current
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify(payload))
    }
  }

  // Persistent auto-reconnecting WebSocket with 10s Ping/Pong heartbeat
  useEffect(() => {
    if (!cloudConnected || !cloudClient.isConfigured()) return

    let disposed = false
    let requestControl = initialTakeover
    let prevBlobUrl: string | null = null
    let pingInterval: number | null = null
    let backoffMs = 1000

    const connect = () => {
      if (disposed) return
      const ws = new WebSocket(cloudClient.controlWsUrl(threadId || `thread-${bot.id}`, false, target, bot.id))
      ws.binaryType = 'blob'
      wsRef.current = ws

      ws.onopen = () => {
        if (disposed) return
        backoffMs = 1000
        setWsConnected(true)
        setWsError(null)
        if (requestControl) {
          requestControl = false
          ws.send(JSON.stringify({ type: 'claim' }))
        }
        ws.send(JSON.stringify({ type: 'set_quality', quality }))
        ws.send(JSON.stringify({ type: 'ping', ts: Date.now() }))

        if (pingInterval) window.clearInterval(pingInterval)
        pingInterval = window.setInterval(() => {
          if (ws.readyState === WebSocket.OPEN) {
            ws.send(JSON.stringify({ type: 'ping', ts: Date.now() }))
          }
        }, 8000)
      }

      ws.onmessage = (ev) => {
        if (disposed) return
        if (ev.data instanceof Blob) {
          const nextUrl = URL.createObjectURL(ev.data)
          if (prevBlobUrl) URL.revokeObjectURL(prevBlobUrl)
          prevBlobUrl = nextUrl
          setFrameUrl(nextUrl)
          return
        }
        if (typeof ev.data === 'string') {
          try {
            const msg = JSON.parse(ev.data) as Record<string, unknown>
            if (msg.type === 'claimed') {
              setIsTakeover(true)
              setWsError(null)
            } else if (msg.type === 'released') {
              setChecking(false)
              setIsTakeover(false)
              setRecording(false)
              if (msg.error) setWsError(String(msg.error))
              else if (msg.done) onHandBack()
            } else if (msg.type === 'pong' && typeof msg.ts === 'number') {
              setLatencyMs(Math.max(1, Date.now() - msg.ts))
            } else if (msg.type === 'frame_meta') {
              if (typeof msg.title === 'string' && msg.title) setLiveTitle(msg.title)
              if (typeof msg.url === 'string' && msg.url && !msg.url.startsWith('desktop://')) {
                setUrlInput((prev) => (prev === msg.url ? prev : String(msg.url)))
              }
              if (msg.cursor && typeof msg.cursor === 'object') {
                const c = msg.cursor as { nx?: number; ny?: number }
                if (typeof c.nx === 'number' && typeof c.ny === 'number') {
                  setCursor({ nx: c.nx, ny: c.ny })
                }
              }
            } else if (msg.type === 'record_started') {
              setRecording(true)
            } else if (msg.type === 'record_stopped') {
              setRecording(false)
              if (!Array.isArray(msg.trace) || !msg.trace.length) {
                window.alert('本次未录制到操作')
                return
              }
              const name = window.prompt('共 ' + msg.trace.length + ' 步，输入内容已替换为占位符。为当前机器人保存技能：')?.trim()
              if (!name) return
              setSavingSkill(true)
              void cloudClient.skillFromRecording(name, msg.trace, bot.id, threadId)
                .then(() => window.alert('已存为草稿，退出远控后回到聊天试跑并确认启用'))
                .catch(() => window.alert('保存失败，请检查技能名称是否重复或云端连接是否正常'))
                .finally(() => setSavingSkill(false))
            } else if (msg.type === 'closed') {
              setWsError(String(msg.reason || '连接已关闭'))
            } else if (msg.type === 'error') {
              setWsError(String(msg.error || '画面流波动，自动恢复中…'))
            }
          } catch {
            // ignore
          }
        }
      }

      ws.onerror = () => {
        if (!disposed) setWsError('连接抖动，正在重连…')
      }

      ws.onclose = () => {
        if (pingInterval) {
          window.clearInterval(pingInterval)
          pingInterval = null
        }
        if (disposed) return
        setRecording(false)
        setIsTakeover(false)
        setChecking(false)
        setDragHold(false)
        setWsConnected(false)
        reconnectTimerRef.current = window.setTimeout(() => {
          backoffMs = Math.min(5000, backoffMs * 1.5)
          connect()
        }, backoffMs)
      }
    }

    connect()

    return () => {
      disposed = true
      if (pingInterval) window.clearInterval(pingInterval)
      if (reconnectTimerRef.current) window.clearTimeout(reconnectTimerRef.current)
      const ws = wsRef.current
      if (ws && ws.readyState === WebSocket.OPEN) {
        try {
          ws.send(JSON.stringify({ type: 'release' }))
        } catch {
          // ignore
        }
      }
      ws?.close()
      wsRef.current = null
      if (prevBlobUrl) URL.revokeObjectURL(prevBlobUrl)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bot.id, threadId, cloudConnected])

  const handleToggleQuality = () => {
    triggerHaptic(5)
    const next = quality === 'smooth' ? 'hd' : 'smooth'
    setQuality(next)
    sendWs({ type: 'set_quality', quality: next })
  }

  const mapClientToNorm = (clientX: number, clientY: number): { nx: number; ny: number } | null => {
    const img = imgRef.current
    if (!img) return null
    const rect = img.getBoundingClientRect()
    if (rect.width <= 0 || rect.height <= 0) return null
    const rx = (clientX - rect.left) / rect.width
    const ry = (clientY - rect.top) / rect.height
    if (rotated) {
      // 90deg clockwise rotation maps screen (rx, ry) -> image (ry, 1 - rx)
      return {
        nx: Math.max(0, Math.min(1, ry)),
        ny: Math.max(0, Math.min(1, 1 - rx)),
      }
    }
    return {
      nx: Math.max(0, Math.min(1, rx)),
      ny: Math.max(0, Math.min(1, ry)),
    }
  }

  const fireClickAt = (nx: number, ny: number, action: 'click' | 'rightclick' | 'dblclick' = 'click') => {
    triggerHaptic(6)
    setCursor({ nx, ny })
    setTapRipple({ nx, ny })
    setTimeout(() => setTapRipple(null), 380)
    sendWs({ type: 'input', action, nx, ny })
  }

  const handleTouchStart = (e: React.TouchEvent<HTMLDivElement>) => {
    if (e.touches.length === 2) {
      const dx = e.touches[0].clientX - e.touches[1].clientX
      const dy = e.touches[0].clientY - e.touches[1].clientY
      touchStateRef.current = {
        mode: 'pinch',
        startX: (e.touches[0].clientX + e.touches[1].clientX) / 2,
        startY: (e.touches[0].clientY + e.touches[1].clientY) / 2,
        lastX: (e.touches[0].clientX + e.touches[1].clientX) / 2,
        lastY: (e.touches[0].clientY + e.touches[1].clientY) / 2,
        startDist: Math.hypot(dx, dy) || 1,
        startZoom: zoom,
        moved: false,
        startTime: Date.now(),
        twoFingerStart: Date.now(),
      }
      return
    }
    if (e.touches.length === 1) {
      const t = e.touches[0]
      touchStateRef.current = {
        mode: 'single',
        startX: t.clientX,
        startY: t.clientY,
        lastX: t.clientX,
        lastY: t.clientY,
        startDist: 0,
        startZoom: zoom,
        moved: false,
        startTime: Date.now(),
        twoFingerStart: 0,
      }
    }
  }

  const handleTouchMove = (e: React.TouchEvent<HTMLDivElement>) => {
    const st = touchStateRef.current
    if (e.touches.length === 2 && st.mode === 'pinch') {
      const dx = e.touches[0].clientX - e.touches[1].clientX
      const dy = e.touches[0].clientY - e.touches[1].clientY
      const dist = Math.hypot(dx, dy)
      if (Math.abs(dist - st.startDist) > 10) {
        st.moved = true
        const nextZoom = Math.max(1, Math.min(3.5, st.startZoom * (dist / st.startDist)))
        setZoom(nextZoom)
        if (nextZoom <= 1.02) setPan({ x: 0, y: 0 })
      }
      return
    }
    if (e.touches.length === 1 && st.mode === 'single') {
      const t = e.touches[0]
      const dx = t.clientX - st.lastX
      const dy = t.clientY - st.lastY
      st.lastX = t.clientX
      st.lastY = t.clientY
      if (!st.moved && Math.hypot(t.clientX - st.startX, t.clientY - st.startY) > 7) {
        st.moved = true
      }
      if (!st.moved) return

      if (controlMode === 'trackpad') {
        // Trackpad mode: smoothly glide the visible mouse cursor across the PC screen!
        const sens = 1.45 / Math.max(1, zoom)
        const dnx = (rotated ? dy : dx) / (window.innerWidth * 0.85) * sens
        const dny = (rotated ? -dx : dy) / (window.innerHeight * 0.55) * sens
        setCursor((prev) => {
          const nx = Math.max(0, Math.min(1, prev.nx + dnx))
          const ny = Math.max(0, Math.min(1, prev.ny + dny))
          sendWs({ type: 'input', action: 'move', nx, ny })
          return { nx, ny }
        })
      } else if (zoom > 1.05) {
        // Direct mode when zoomed in: pan the zoomed viewport
        setPan((prev) => ({
          x: Math.max(-360, Math.min(360, prev.x + dx)),
          y: Math.max(-360, Math.min(360, prev.y + dy)),
        }))
      }
    }
  }

  const handleTouchEnd = (e: React.TouchEvent<HTMLDivElement>) => {
    const st = touchStateRef.current
    if (st.mode === 'pinch' && !st.moved && Date.now() - st.twoFingerStart < 260) {
      // Quick two-finger tap = right click (classic ToDesk/RustDesk gesture!)
      fireClickAt(cursor.nx, cursor.ny, 'rightclick')
    } else if (st.mode === 'single' && !st.moved && e.changedTouches.length > 0) {
      if (controlMode === 'trackpad') {
        fireClickAt(cursor.nx, cursor.ny, 'click')
      } else {
        const t = e.changedTouches[0]
        const pt = mapClientToNorm(t.clientX, t.clientY)
        if (pt) fireClickAt(pt.nx, pt.ny, 'click')
      }
    }
    if (e.touches.length === 0) {
      touchStateRef.current.mode = 'none'
    }
  }

  const handleMouseClick = (e: React.MouseEvent<HTMLImageElement>) => {
    // Desktop preview click support
    if ('ontouchstart' in window && navigator.maxTouchPoints > 0) return
    const pt = mapClientToNorm(e.clientX, e.clientY)
    if (pt) fireClickAt(pt.nx, pt.ny, 'click')
  }

  const handleSendText = (submit = false) => {
    if (!remoteText && !submit) return
    triggerHaptic(6)
    sendWs({ type: 'input', action: 'type', text: remoteText, submit })
    setRemoteText('')
  }

  const handleToggleDrag = () => {
    triggerHaptic(8)
    if (!dragHold) {
      sendWs({ type: 'input', action: 'mouse_down', nx: cursor.nx, ny: cursor.ny, button: 'left' })
      setDragHold(true)
    } else {
      sendWs({ type: 'input', action: 'mouse_up', nx: cursor.nx, ny: cursor.ny, button: 'left' })
      setDragHold(false)
    }
  }

  const handleReleaseAndBack = () => {
    triggerHaptic(12)
    if (dragHold) {
      sendWs({ type: 'input', action: 'mouse_up', nx: cursor.nx, ny: cursor.ny, button: 'left' })
    }
    sendWs({ type: 'done', thread_id: threadId || 'thread-' + bot.id, run_id: runId ?? null })
    setChecking(true)
    setIsTakeover(false)
    setDragHold(false)
  }

  return (
    <div className="fixed inset-0 z-50 flex flex-col bg-[#0A0A0D] text-white select-none">
      {/* Compact Pro Remote Desktop Top Bar */}
      <div className="safe-top-pad flex items-center justify-between gap-2 border-b border-white/10 bg-[#141418]/95 px-3 pb-2.5 backdrop-blur-md">
        <div className="flex min-w-0 items-center gap-2">
          <div className="inline-flex items-center gap-1.5 rounded-full bg-white/10 px-3 py-1 text-[12px] font-semibold text-white">
            <Globe size={13} className="text-[#5CE68B]" />
            <span>{bot.name} 独立云浏览器</span>
          </div>

          <span
            className={`inline-flex shrink-0 items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium ${
              wsConnected ? 'bg-[#30D158]/20 text-[#5CE68B]' : 'bg-[#FF9500]/20 text-[#FFD08A]'
            }`}
          >
            {wsConnected ? <Wifi size={11} /> : <WifiOff size={11} />}
            {wsConnected ? (latencyMs ? `${latencyMs}ms` : '直连') : '重连中'}
          </span>
        </div>

        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={handleToggleQuality}
            className="apple-press rounded-full bg-white/10 px-2.5 py-1 text-[11px] font-semibold text-white/85"
          >
            {quality === 'hd' ? '高清' : '流畅'}
          </button>
          <button
            type="button"
            onClick={() => {
              triggerHaptic(6)
              setRotated((v) => !v)
              setZoom(1)
              setPan({ x: 0, y: 0 })
            }}
            aria-label="横屏旋转"
            className={`apple-press flex h-8 w-8 items-center justify-center rounded-full ${
              rotated ? 'bg-[#0071EC] text-white' : 'bg-white/10 text-white/80'
            }`}
          >
            <RotateCw size={14} />
          </button>
          <button
            type="button"
            onClick={onClose}
            aria-label="退出远控"
            className="apple-press flex h-8 w-8 items-center justify-center rounded-full bg-white/10 text-white/80"
          >
            <X size={15} />
          </button>
        </div>
      </div>

      {/* Browser Sandbox Address Bar (only shown in isolated browser mode) */}
      {target === 'browser' && (
        <div inert={!isTakeover} className="flex items-center gap-1.5 border-b border-white/10 bg-[#121216] px-3 py-1.5">
          <button
            type="button"
            onClick={() => sendWs({ type: 'input', action: 'back' })}
            aria-label="后退"
            className="apple-press flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-white/10 text-white/80"
          >
            <ArrowLeft size={13} />
          </button>
          <button
            type="button"
            onClick={() => sendWs({ type: 'input', action: 'reload' })}
            aria-label="刷新"
            className="apple-press flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-white/10 text-white/80"
          >
            <RefreshCw size={12} />
          </button>
          <input
            type="text"
            value={urlInput}
            onChange={(e) => setUrlInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && urlInput.trim()) {
                sendWs({ type: 'input', action: 'navigate', url: urlInput.trim() })
              }
            }}
            placeholder="输入网址直接打开…"
            className="min-w-0 flex-1 rounded-full bg-white/10 px-3 py-1 text-[12px] text-white/90 outline-none placeholder:text-white/40"
          />
          <button
            type="button"
            onClick={() => {
              if (urlInput.trim()) sendWs({ type: 'input', action: 'navigate', url: urlInput.trim() })
            }}
            className="apple-press shrink-0 rounded-full bg-white/15 px-2.5 py-1 text-[11.5px] font-medium text-white"
          >
            前往
          </button>
        </div>
      )}

      {/* Fullscreen Pinch-Zoomable Remote Screen Surface */}
      <div
        className="relative flex flex-1 touch-none items-center justify-center overflow-hidden bg-black"
        onTouchStart={isTakeover ? handleTouchStart : undefined}
        onTouchMove={isTakeover ? handleTouchMove : undefined}
        onTouchEnd={isTakeover ? handleTouchEnd : undefined}
      >
        {frameUrl ? (
          <div
            className="relative flex items-center justify-center transition-transform duration-75"
            style={{
              transform: `translate(${pan.x}px, ${pan.y}px) scale(${zoom}) ${rotated ? 'rotate(90deg)' : ''}`,
              width: rotated ? '76vh' : '100%',
              maxHeight: rotated ? '96vw' : '100%',
            }}
          >
            <img
              ref={imgRef}
              src={frameUrl}
              alt="电脑实时屏幕"
              onClick={handleMouseClick}
              draggable={false}
              className="block max-h-full max-w-full object-contain"
            />

            {/* Visible Glowing Mouse Pointer (Trackpad mode or Dragging) */}
            {(controlMode === 'trackpad' || dragHold) && (
              <div
                className="pointer-events-none absolute -translate-x-1 -translate-y-1 transition-all duration-75"
                style={{ left: `${cursor.nx * 100}%`, top: `${cursor.ny * 100}%` }}
              >
                <div
                  className={`flex h-6 w-6 items-center justify-center rounded-full shadow-lg ${
                    dragHold ? 'bg-[#FF9500] ring-2 ring-white' : 'bg-[#0071EC]/90 ring-2 ring-white'
                  }`}
                >
                  <MousePointer2 size={13} className="text-white" />
                </div>
              </div>
            )}

            {/* Tap feedback ripple */}
            {tapRipple && (
              <span
                className="pointer-events-none absolute h-8 w-8 -translate-x-1/2 -translate-y-1/2 animate-ping rounded-full bg-[#30D158]/70"
                style={{ left: `${tapRipple.nx * 100}%`, top: `${tapRipple.ny * 100}%` }}
              />
            )}
          </div>
        ) : (
          <div className="flex flex-col items-center gap-3 px-6 text-center text-white/70">
            <RefreshCw size={26} className={wsConnected ? 'animate-spin text-white/60' : 'text-white/40'} />
            <div className="text-[14px] font-medium">
              {cloudConnected ? liveTitle : '请先在「设置 → Bot 的云端电脑」连接你的电脑'}
            </div>
            {wsError && <div className="text-[12px] text-[#FFD08A]">{wsError}</div>}
          </div>
        )}

        {/* Top-left subtle Zoom + Mode Indicator */}
        <div className="pointer-events-none absolute top-2.5 left-3 flex items-center gap-1.5">
          <span className="rounded-full bg-black/65 px-2.5 py-1 text-[11px] font-medium text-white/85 backdrop-blur-sm">
            {controlMode === 'direct' ? '触控直点 · 点哪点哪' : '触控板模式 · 滑移光标/轻点左键/双指右键'}
          </span>
          {zoom > 1.05 && (
            <span className="rounded-full bg-[#0071EC]/85 px-2 py-1 text-[11px] font-semibold text-white">
              {zoom.toFixed(1)}x
            </span>
          )}
        </div>

        {/* Right Zoom Quick Buttons */}
        <div className="absolute right-2.5 bottom-3 flex flex-col gap-1.5">
          <button
            type="button"
            onClick={() => setZoom((z) => Math.min(3.5, +(z + 0.5).toFixed(1)))}
            className="apple-press flex h-9 w-9 items-center justify-center rounded-full bg-black/65 text-white/85 ring-1 ring-white/15 backdrop-blur-md"
          >
            <ZoomIn size={16} />
          </button>
          <button
            type="button"
            onClick={() => {
              setZoom((z) => {
                const nxt = Math.max(1, +(z - 0.5).toFixed(1))
                if (nxt <= 1) setPan({ x: 0, y: 0 })
                return nxt
              })
            }}
            className="apple-press flex h-9 w-9 items-center justify-center rounded-full bg-black/65 text-white/85 ring-1 ring-white/15 backdrop-blur-md"
          >
            <ZoomOut size={16} />
          </button>
        </div>
      </div>

      {/* Pro Collapsible Remote Control Bottom Dock */}
      <div className="border-t border-white/10 bg-[#141418]/96 px-3 pt-2 pb-5 backdrop-blur-xl">
        {/* Native Chinese Input Bar (Toggleable) */}
        {isTakeover && showKeyboardBar && (
          <div className="mb-2.5 flex items-center gap-1.5">
            <input
              type="text"
              autoFocus
              value={remoteText}
              onChange={(e) => setRemoteText(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault()
                  handleSendText(true)
                }
              }}
              placeholder="输入中文、账号、密码或验证码…"
              className="min-w-0 flex-1 rounded-full bg-white/12 px-3.5 py-2 text-[13.5px] text-white outline-none placeholder:text-white/45"
            />
            <button
              type="button"
              onClick={() => handleSendText(false)}
              className="apple-press flex h-9 items-center gap-1 rounded-full bg-[#0071EC] px-3.5 text-[12.5px] font-semibold text-white"
            >
              <Send size={13} />
              <span>发送</span>
            </button>
          </div>
        )}

        {/* Quick Mouse & Hotkey Strip */}
        {isTakeover && dockExpanded && (
          <div className="no-scrollbar mb-2.5 flex items-center gap-1.5 overflow-x-auto pb-0.5">
            <button
              type="button"
              onClick={() => {
                triggerHaptic(6)
                setControlMode((m) => (m === 'direct' ? 'trackpad' : 'direct'))
              }}
              className={`apple-press flex shrink-0 items-center gap-1 rounded-full px-3 py-1.5 text-[12px] font-semibold ${
                controlMode === 'trackpad' ? 'bg-[#0071EC] text-white' : 'bg-white/12 text-white/85'
              }`}
            >
              {controlMode === 'trackpad' ? <MousePointer2 size={12} /> : <Smartphone size={12} />}
              <span>{controlMode === 'trackpad' ? '触控板' : '直点'}</span>
            </button>
            <button
              type="button"
              onClick={() => {
                triggerHaptic(6)
                setShowKeyboardBar((v) => !v)
              }}
              className={`apple-press flex shrink-0 items-center gap-1 rounded-full px-3 py-1.5 text-[12px] font-semibold ${
                showKeyboardBar ? 'bg-white text-black' : 'bg-white/12 text-white/85'
              }`}
            >
              <Keyboard size={12} /> 键盘
            </button>
            <button type="button" disabled={!wsConnected || savingSkill}
              className="apple-press flex shrink-0 items-center gap-1 rounded-full bg-white/12 px-3 py-1.5 text-[12px] font-semibold text-white/85 disabled:opacity-50"
              onClick={() => sendWs({ type: recording ? 'record_stop' : 'record_start' })}>
              {recording && <span className="h-2 w-2 animate-pulse rounded-full bg-[#FF3B30]" />}
              {savingSkill ? '保存中…' : recording ? '停止录制' : '录制技能'}
            </button>
            <button
              type="button"
              disabled={sendingQr}
              onClick={async () => {
                triggerHaptic(8)
                setSendingQr(true)
                try {
                  await cloudClient.captureQrToChat(bot.id, threadId || `thread-${bot.id}`)
                  setWsError('已截取高清二维码发到聊天 ✓')
                  window.setTimeout(() => setWsError(null), 2200)
                } catch {
                  setWsError('截取二维码失败')
                } finally {
                  setSendingQr(false)
                }
              }}
              className="apple-press flex shrink-0 items-center gap-1 rounded-full bg-white/12 px-3 py-1.5 text-[12px] font-semibold text-white/85 disabled:opacity-50"
            >
              <QrCode size={12} />
              <span>{sendingQr ? '截取中…' : '截二维码'}</span>
            </button>
            <button
              type="button"
              onClick={() => fireClickAt(cursor.nx, cursor.ny, 'rightclick')}
              className="apple-press shrink-0 rounded-full bg-white/12 px-3 py-1.5 text-[12px] font-medium text-white/85"
            >
              右键
            </button>
            <button
              type="button"
              onClick={() => fireClickAt(cursor.nx, cursor.ny, 'dblclick')}
              className="apple-press shrink-0 rounded-full bg-white/12 px-3 py-1.5 text-[12px] font-medium text-white/85"
            >
              双击
            </button>
            <button
              type="button"
              onClick={handleToggleDrag}
              className={`apple-press shrink-0 rounded-full px-3 py-1.5 text-[12px] font-semibold ${
                dragHold ? 'bg-[#FF9500] text-black' : 'bg-white/12 text-white/85'
              }`}
            >
              {dragHold ? '松开拖拽' : '按住拖拽'}
            </button>
            <button
              type="button"
              onClick={() => sendWs({ type: 'input', action: 'scroll', nx: cursor.nx, ny: cursor.ny, dy: -360 })}
              className="apple-press flex shrink-0 items-center gap-0.5 rounded-full bg-white/12 px-2.5 py-1.5 text-[12px] text-white/85"
            >
              <ArrowUp size={12} /> 滚
            </button>
            <button
              type="button"
              onClick={() => sendWs({ type: 'input', action: 'scroll', nx: cursor.nx, ny: cursor.ny, dy: 360 })}
              className="apple-press flex shrink-0 items-center gap-0.5 rounded-full bg-white/12 px-2.5 py-1.5 text-[12px] text-white/85"
            >
              <ArrowDown size={12} /> 滚
            </button>
            <button
              type="button"
              onClick={() => sendWs({ type: 'input', action: 'key', key: 'Enter' })}
              className="apple-press flex shrink-0 items-center gap-0.5 rounded-full bg-white/12 px-2.5 py-1.5 text-[12px] text-white/85"
            >
              <CornerDownLeft size={12} /> 回车
            </button>
            <button
              type="button"
              onClick={() => sendWs({ type: 'input', action: 'key', key: 'Backspace' })}
              className="apple-press flex shrink-0 items-center gap-0.5 rounded-full bg-white/12 px-2.5 py-1.5 text-[12px] text-white/85"
            >
              <Delete size={12} /> 退格
            </button>
            <button
              type="button"
              onClick={() => sendWs({ type: 'input', action: 'key', key: 'Escape' })}
              className="apple-press shrink-0 rounded-full bg-white/12 px-2.5 py-1.5 text-[12px] text-white/85"
            >
              Esc
            </button>
          </div>
        )}

        {wsError && frameUrl && <p role="alert" className="mb-1 text-xs text-orange-200">{wsError}</p>}
        {/* Primary Action Row */}
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setDockExpanded((v) => !v)}
            className="apple-press flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-white/12 text-white/80"
            aria-label="折叠工具栏"
          >
            {dockExpanded ? <ChevronDown size={18} /> : <ChevronUp size={18} />}
          </button>

          {isTakeover ? (
            <button
              type="button"
              onClick={handleReleaseAndBack}
              className="apple-press flex min-h-[44px] flex-1 items-center justify-center gap-2 rounded-full text-[14.5px] font-semibold text-white"
              style={luminousTintStyle('#30D158')}
            >
              <Play size={16} />
              <span>操作完成，交还给 {bot.name}</span>
            </button>
          ) : (
            <button
              type="button"
              disabled={!wsConnected || checking}
              onClick={() => {
                triggerHaptic(10)
                sendWs({ type: 'claim' })
              }}
              className="apple-press flex min-h-[44px] flex-1 items-center justify-center gap-2 rounded-full text-[14.5px] font-semibold text-white"
              style={luminousTintStyle(bot.color)}
            >
              <Hand size={16} />
              <span>{checking ? '正在核验页面…' : '接管这台电脑'}</span>
            </button>
          )}
        </div>
      </div>
    </div>
  )
}
