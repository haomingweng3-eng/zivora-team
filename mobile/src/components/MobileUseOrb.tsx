import React, { useEffect, useRef, useState } from 'react'
import {
  ArrowUp,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Cpu,
  GitMerge,
  Laptop,
  Mic,
  Pause,
  Play,
  ShieldAlert,
  Smartphone,
  Sparkles,
  Square,
  X,
  Zap,
} from 'lucide-react'
import {
  unifiedBridge,
  type RouteDispatchResponse,
  type UnifiedRoute,
} from '../services/bridge'
import { luminousTintStyle, triggerHaptic } from '../utils/appleMotion'

interface MobileUseOrbProps {
  currentBotId: string
  onRouteToCloudBot: (botId: string, prompt: string) => void
  onHybridPipeline: (botId: string, prompt: string, subtasks: string[]) => void
}

interface ActivePhoneTask {
  route: 'phone_l0_l1' | 'phone_l2'
  title: string
  appName: string
  sourceLabel: string
  status: 'running' | 'paused' | 'waiting_confirm' | 'done'
  stepIndex: number
  steps: string[]
  confirmPrompt?: string
  skillDraftReady?: boolean
}

export const MobileUseOrb: React.FC<MobileUseOrbProps> = ({
  currentBotId,
  onRouteToCloudBot,
  onHybridPipeline,
}) => {
  // Draggable orb position inside mobile container
  const [orbSide, setOrbSide] = useState<'right' | 'left'>('right')
  const [orbY, setOrbY] = useState<number>(560)
  const [dragPos, setDragPos] = useState<{ x: number; y: number } | null>(null)
  const dragStartRef = useRef<{
    pointerX: number
    pointerY: number
    originX: number
    originY: number
    moved: boolean
  } | null>(null)
  const orbRef = useRef<HTMLButtonElement | null>(null)

  // Voice sheet state
  const [sheetOpen, setSheetOpen] = useState(false)
  const [isListening, setIsListening] = useState(true)
  const [voiceInput, setVoiceInput] = useState('')
  const [routingHint, setRoutingHint] = useState<{
    decision: RouteDispatchResponse
    text: string
  } | null>(null)

  // Active Phone L0/L1/L2 task state (dsh-Go Control Island)
  const [activeTask, setActiveTask] = useState<ActivePhoneTask | null>(null)
  const [islandExpanded, setIslandExpanded] = useState(false)
  const [steerInput, setSteerInput] = useState('')

  useEffect(() => {
    const parent = orbRef.current?.offsetParent as HTMLElement | null
    if (parent) {
      const h = parent.clientHeight
      setOrbY(Math.max(120, Math.min(h - 150, h - 168)))
    }
  }, [])

  // Step progression for active Phone task
  useEffect(() => {
    if (!activeTask || activeTask.status !== 'running') return
    const delay = activeTask.route === 'phone_l0_l1' ? 500 : 1150
    const timer = setTimeout(() => {
      setActiveTask((prev) => {
        if (!prev || prev.status !== 'running') return prev
        const nextIdx = prev.stepIndex + 1
        if (
          prev.route === 'phone_l2' &&
          nextIdx === prev.steps.length - 1 &&
          prev.confirmPrompt
        ) {
          triggerHaptic(12)
          return { ...prev, stepIndex: nextIdx, status: 'waiting_confirm' }
        }
        if (nextIdx >= prev.steps.length) {
          triggerHaptic(10)
          return {
            ...prev,
            stepIndex: prev.steps.length - 1,
            status: 'done',
            skillDraftReady: prev.route === 'phone_l2',
          }
        }
        return { ...prev, stepIndex: nextIdx }
      })
    }, delay)
    return () => clearTimeout(timer)
  }, [activeTask])

  const handlePointerDown = (e: React.PointerEvent<HTMLButtonElement>) => {
    const parent = e.currentTarget.offsetParent as HTMLElement | null
    if (!parent) return
    e.currentTarget.setPointerCapture(e.pointerId)
    const rect = e.currentTarget.getBoundingClientRect()
    const parentRect = parent.getBoundingClientRect()
    dragStartRef.current = {
      pointerX: e.clientX,
      pointerY: e.clientY,
      originX: rect.left - parentRect.left,
      originY: rect.top - parentRect.top,
      moved: false,
    }
  }

  const handlePointerMove = (e: React.PointerEvent<HTMLButtonElement>) => {
    const start = dragStartRef.current
    const parent = e.currentTarget.offsetParent as HTMLElement | null
    if (!start || !parent) return
    const dx = e.clientX - start.pointerX
    const dy = e.clientY - start.pointerY
    if (!start.moved && Math.hypot(dx, dy) > 6) {
      start.moved = true
    }
    if (start.moved) {
      const maxW = parent.clientWidth - 54
      const maxH = parent.clientHeight - 76
      const nextX = Math.max(10, Math.min(maxW - 10, start.originX + dx))
      const nextY = Math.max(84, Math.min(maxH, start.originY + dy))
      setDragPos({ x: nextX, y: nextY })
    }
  }

  const handlePointerUp = (e: React.PointerEvent<HTMLButtonElement>) => {
    const start = dragStartRef.current
    const parent = e.currentTarget.offsetParent as HTMLElement | null
    dragStartRef.current = null
    if (!start) return

    if (!start.moved) {
      triggerHaptic(8)
      setSheetOpen(true)
      setIsListening(true)
      setRoutingHint(null)
      return
    }

    if (dragPos && parent) {
      const snapRight = dragPos.x + 27 > parent.clientWidth / 2
      setOrbSide(snapRight ? 'right' : 'left')
      setOrbY(dragPos.y)
      triggerHaptic(5)
    }
    setDragPos(null)
  }

  const dispatchCommand = async (rawText: string) => {
    const text = rawText.trim()
    if (!text) return
    triggerHaptic(10)
    setIsListening(false)

    const decision = await unifiedBridge.dispatch(text, currentBotId)
    setRoutingHint({ decision, text })

    const sourceLabel =
      decision.source === 'native-android'
        ? 'Android 原生引擎'
        : decision.source === 'router-gateway'
          ? 'Router 网关'
          : '端侧演示路由'

    setTimeout(() => {
      setSheetOpen(false)
      setVoiceInput('')
      setRoutingHint(null)

      if (decision.route === 'cloud_vm') {
        onRouteToCloudBot(decision.targetBotId || 'bot-training', text)
        return
      }

      if (decision.route === 'hybrid') {
        const subtaskLabels = (decision.subtasks || []).map((s) => s.summary)
        onHybridPipeline(decision.targetBotId || currentBotId, text, subtaskLabels)
        setIslandExpanded(false)
        setActiveTask({
          route: 'phone_l2',
          title: text,
          appName: '端云协同 · 手机侧',
          sourceLabel,
          status: 'running',
          stepIndex: 0,
          steps: [
            '手机 L2 读取微信通知与现场内容',
            '已回传云端 Grok Bot 生成清单文档',
            'L0/L1 写入本机日历（待确认）',
          ],
          confirmPrompt: '允许手机 L0/L1 将提取到的截止时间写入本机日历吗？',
        })
        return
      }

      if (decision.route === 'phone_l0_l1') {
        setIslandExpanded(false)
        setActiveTask({
          route: 'phone_l0_l1',
          title: text,
          appName: decision.phonePlanPreview?.appName || 'Android 系统接口',
          sourceLabel,
          status: 'running',
          stepIndex: 0,
          steps: decision.phonePlanPreview?.steps || [
            'L0/OwnL1 本地意图匹配（18ms）',
            '调用 Android 原生 Intent 完成写入',
          ],
        })
        return
      }

      // Phone L2 (dsh-Go DshL2Runner)
      setIslandExpanded(false)
      setActiveTask({
        route: 'phone_l2',
        title: text,
        appName: decision.phonePlanPreview?.appName || '目标应用',
        sourceLabel,
        status: 'running',
        stepIndex: 0,
        steps: decision.phonePlanPreview?.steps || [
          '无障碍树 + 端侧 OCR 读屏',
          'PopupAutoDismisser 自动跳过开屏弹窗',
          'PhonePlanRunner 批量执行定位与列表采集',
          'SafetyGate 拦截敏感动作等待确认',
        ],
        confirmPrompt: '允许 DshL2Runner 将首选商品加入购物车吗？（绝不自动付款）',
      })
    }, 680)
  }

  const handleConfirmL2 = (choice: 'allow_once' | 'allow_round' | 'cancel') => {
    triggerHaptic(10)
    void unifiedBridge.resolveNativeSafetyGate(choice)
    if (choice === 'cancel') {
      setActiveTask(null)
      setIslandExpanded(false)
      return
    }
    setActiveTask((prev) =>
      prev
        ? {
            ...prev,
            status: 'done',
            skillDraftReady: true,
            steps: [...prev.steps, '已按你的授权完成操作并保留结果页'],
            stepIndex: prev.steps.length,
          }
        : null,
    )
  }

  const renderRouteBadge = (route: UnifiedRoute) => {
    switch (route) {
      case 'phone_l0_l1':
        return (
          <span
            className="inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-[12px] font-semibold text-white"
            style={luminousTintStyle('#34C759')}
          >
            <Zap size={12} />
            路由至：手机 L0/L1（本地极速）
          </span>
        )
      case 'phone_l2':
        return (
          <span
            className="inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-[12px] font-semibold text-white"
            style={luminousTintStyle('#0071EC')}
          >
            <Smartphone size={12} />
            路由至：手机 L2（dsh-Go DshL2Runner）
          </span>
        )
      case 'hybrid':
        return (
          <span
            className="inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-[12px] font-semibold text-white"
            style={luminousTintStyle('#EA580C')}
          >
            <GitMerge size={12} />
            路由至：端云协同（手机 ↔ 云端电脑）
          </span>
        )
      default:
        return (
          <span
            className="inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-[12px] font-semibold text-white"
            style={luminousTintStyle('#7B4CE2')}
          >
            <Laptop size={12} />
            路由至：云端电脑（Grok Bot VM）
          </span>
        )
    }
  }

  return (
    <>
      {/* 1. dsh-Go Style Top Floating Control Island (Regular Frosted Material for crisp legibility) */}
      {activeTask && (
        <div className="safe-top-overlay animate-fade-in absolute inset-x-3 z-50">
          <div
            className="overflow-hidden rounded-[24px] bg-white p-2.5"
            style={{
              boxShadow:
                '0 0 0 0.5px rgba(0,0,0,0.08), 0 12px 32px rgba(0,0,0,0.14), 0 2px 6px rgba(0,0,0,0.06)',
            }}
          >
            <div className="flex items-center gap-2.5">
              <div
                className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full text-white"
                style={luminousTintStyle(
                  activeTask.route === 'phone_l0_l1' ? '#34C759' : '#0071EC',
                )}
              >
                {activeTask.route === 'phone_l0_l1' ? (
                  <Zap size={16} />
                ) : (
                  <Smartphone size={16} />
                )}
              </div>

              <button
                type="button"
                onClick={() => {
                  triggerHaptic(5)
                  setIslandExpanded((v) => !v)
                }}
                className="min-w-0 flex-1 text-left"
              >
                <div className="flex items-center gap-1.5">
                  <span className="rounded-full bg-black/[0.06] px-1.5 py-0.5 text-[10px] font-bold text-black/70">
                    {activeTask.route === 'phone_l0_l1' ? '手机 L0/L1' : '手机 L2'}
                  </span>
                  <span className="truncate text-[13px] font-semibold text-black">
                    {activeTask.appName}
                  </span>
                  {islandExpanded ? (
                    <ChevronUp size={13} className="text-black/40" />
                  ) : (
                    <ChevronDown size={13} className="text-black/40" />
                  )}
                </div>
                <div className="mt-0.5 truncate text-[12px] text-black/58">
                  {activeTask.status === 'done'
                    ? `已完成 (${activeTask.sourceLabel})`
                    : activeTask.status === 'waiting_confirm'
                      ? 'SafetyGate 等待你在下方确认'
                      : activeTask.steps[activeTask.stepIndex]}
                </div>
              </button>

              {activeTask.status !== 'done' ? (
                <div className="flex items-center gap-1">
                  <button
                    type="button"
                    onClick={() => {
                      triggerHaptic(6)
                      setActiveTask((prev) =>
                        prev
                          ? {
                              ...prev,
                              status:
                                prev.status === 'paused' ? 'running' : 'paused',
                            }
                          : null,
                      )
                    }}
                    aria-label="暂停或继续"
                    className="apple-press flex h-8 w-8 items-center justify-center rounded-full bg-black/[0.06] text-black/80"
                  >
                    {activeTask.status === 'paused' ? (
                      <Play size={14} />
                    ) : (
                      <Pause size={14} />
                    )}
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      triggerHaptic(12)
                      void unifiedBridge.stopPhoneTask()
                      setActiveTask(null)
                      setIslandExpanded(false)
                    }}
                    aria-label="停止手机操控"
                    className="apple-press flex h-8 w-8 items-center justify-center rounded-full bg-[#FF3B30]/12 text-[#FF3B30]"
                  >
                    <Square size={12} fill="currentColor" />
                  </button>
                </div>
              ) : (
                <button
                  type="button"
                  onClick={() => {
                    triggerHaptic(6)
                    setActiveTask(null)
                    setIslandExpanded(false)
                  }}
                  className="apple-press flex h-8 w-8 items-center justify-center rounded-full bg-black/[0.06] text-black/70"
                >
                  <X size={14} />
                </button>
              )}
            </div>

            {activeTask.status === 'waiting_confirm' && (
              <div className="mt-2.5 rounded-2xl bg-[#F2F2F7] p-3">
                <div className="flex items-center gap-1.5 text-[12.5px] font-semibold text-[#B25E00]">
                  <ShieldAlert size={14} />
                  <span>SafetyGate 安全门确认</span>
                </div>
                <p className="mt-1 text-[12.5px] text-black/75">
                  {activeTask.confirmPrompt}
                </p>
                <div className="mt-2.5 flex gap-1.5">
                  <button
                    type="button"
                    onClick={() => handleConfirmL2('allow_once')}
                    className="apple-press flex-1 rounded-full py-1.5 text-[12.5px] font-semibold text-white"
                    style={luminousTintStyle('#0071EC')}
                  >
                    允许一次
                  </button>
                  <button
                    type="button"
                    onClick={() => handleConfirmL2('allow_round')}
                    className="apple-press flex-1 rounded-full bg-white py-1.5 text-[12.5px] font-semibold text-black/80 shadow-xs"
                  >
                    本轮允许
                  </button>
                  <button
                    type="button"
                    onClick={() => handleConfirmL2('cancel')}
                    className="apple-press rounded-full bg-[#FF3B30]/12 px-3 py-1.5 text-[12.5px] font-semibold text-[#FF3B30]"
                  >
                    取消
                  </button>
                </div>
              </div>
            )}

            {islandExpanded && (
              <div className="mt-2.5 space-y-2.5 border-t border-black/[0.07] pt-2.5">
                <div className="space-y-1.5">
                  {activeTask.steps.map((s, idx) => (
                    <div
                      key={idx}
                      className={`flex items-center gap-2 text-[12px] ${
                        idx <= activeTask.stepIndex
                          ? 'text-black/80'
                          : 'text-black/32'
                      }`}
                    >
                      <CheckCircle2
                        size={13}
                        className={
                          idx < activeTask.stepIndex ||
                          activeTask.status === 'done'
                            ? 'shrink-0 text-[#34C759]'
                            : 'shrink-0 text-black/30'
                        }
                      />
                      <span className="truncate">{s}</span>
                    </div>
                  ))}
                </div>

                {activeTask.skillDraftReady && (
                  <div className="flex items-center justify-between rounded-xl bg-[#34C759]/12 px-3 py-2 text-[12px] text-[#1F8A38]">
                    <span className="flex items-center gap-1.5 font-medium">
                      <Sparkles size={13} />
                      已起草脱敏技能草稿（可反哺 L0/L1）
                    </span>
                    <button
                      type="button"
                      onClick={() => {
                        triggerHaptic(8)
                        setActiveTask(null)
                        setIslandExpanded(false)
                      }}
                      className="font-bold underline"
                    >
                      收下
                    </button>
                  </div>
                )}

                {activeTask.status !== 'done' && (
                  <form
                    onSubmit={(e) => {
                      e.preventDefault()
                      if (!steerInput.trim()) return
                      triggerHaptic(6)
                      const nextSteer = steerInput.trim()
                      void unifiedBridge.injectL2Steer(nextSteer)
                      setActiveTask((prev) =>
                        prev
                          ? {
                              ...prev,
                              steps: [...prev.steps, `插话纠偏：${nextSteer}`],
                              status: 'running',
                            }
                          : null,
                      )
                      setSteerInput('')
                    }}
                    className="flex items-center gap-1.5"
                  >
                    <input
                      type="text"
                      value={steerInput}
                      onChange={(e) => setSteerInput(e.target.value)}
                      placeholder="插话改方向…"
                      className="flex-1 rounded-full bg-[#F2F2F7] px-3 py-1.5 text-[12.5px] outline-none placeholder:text-black/38"
                    />
                    <button
                      type="submit"
                      className="apple-press flex h-7 w-7 items-center justify-center rounded-full bg-black text-white"
                    >
                      <ArrowUp size={13} />
                    </button>
                  </form>
                )}
              </div>
            )}
          </div>
        </div>
      )}

      {/* 2. Draggable Apple Liquid Glass Mobile-Use Floating Mic Orb */}
      <button
        ref={orbRef}
        type="button"
        aria-label="Mobile-Use 语音悬浮球"
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerUp}
        onPointerCancel={handlePointerUp}
        className="liquid-glass apple-press absolute z-35 flex h-[54px] w-[54px] cursor-grab touch-none items-center justify-center rounded-full select-none active:cursor-grabbing"
        style={
          dragPos
            ? {
                left: `${dragPos.x}px`,
                top: `${dragPos.y}px`,
                transition: 'none',
              }
            : {
                top: `${orbY}px`,
                [orbSide]: '14px',
                transition:
                  'left 320ms cubic-bezier(0.32, 0.72, 0, 1), right 320ms cubic-bezier(0.32, 0.72, 0, 1), top 320ms cubic-bezier(0.32, 0.72, 0, 1), transform 120ms ease',
              }
        }
      >
        <span
          className="flex h-[38px] w-[38px] items-center justify-center rounded-full text-white"
          style={luminousTintStyle('#18181B')}
        >
          <Mic size={19} strokeWidth={2.1} />
        </span>
        <span className="absolute top-1.5 right-1.5 h-2.5 w-2.5 rounded-full bg-[#34C759] ring-2 ring-white" />
      </button>

      {/* 3. Mobile-Use Voice & Smart Router Sheet */}
      {sheetOpen && (
        <div
          className="animate-fade-in absolute inset-0 z-50 flex items-end bg-black/32 backdrop-blur-[3px]"
          onClick={() => setSheetOpen(false)}
        >
          <div
            className="animate-slide-up w-full rounded-t-[30px] bg-[#F2F2F7] p-5 pb-8 shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="mx-auto -mt-2 mb-3 h-[4.5px] w-9 rounded-full bg-black/20" />

            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <span className="flex h-7 w-7 items-center justify-center rounded-full bg-black text-white">
                  <Mic size={14} />
                </span>
                <span className="apple-headline text-[16px] font-semibold text-black">
                  Mobile-Use 语音直达
                </span>
              </div>
              <button
                type="button"
                onClick={() => setSheetOpen(false)}
                className="apple-press flex h-8 w-8 items-center justify-center rounded-full bg-black/[0.07] text-black/65"
              >
                <X size={15} />
              </button>
            </div>

            <p className="mt-1.5 text-[13px] text-black/52">
              先判手机还是电脑：L0/L1 极速本地执行，复杂 App 走 dsh-Go L2，长任务交给云端电脑。
            </p>

            {/* Voice Waveform / Routing Status Card */}
            <div className="apple-card mt-4 flex flex-col items-center rounded-[22px] px-4 py-5">
              {routingHint ? (
                <div className="flex flex-col items-center text-center">
                  {renderRouteBadge(routingHint.decision.route)}
                  <div className="mt-2.5 text-[14.5px] font-medium text-black">
                    “{routingHint.text}”
                  </div>
                  <div className="mt-1 text-[12px] text-black/48">
                    {routingHint.decision.reason}
                  </div>
                </div>
              ) : (
                <>
                  <div className="flex h-8 items-center gap-1.5">
                    {[0, 0.12, 0.24, 0.36, 0.18].map((d, i) => (
                      <span
                        key={i}
                        className={
                          isListening
                            ? 'voice-bar h-7 w-1.5 rounded-full bg-black/80'
                            : 'h-2 w-1.5 rounded-full bg-black/20'
                        }
                        style={{ animationDelay: `${d}s` }}
                      />
                    ))}
                  </div>
                  <div className="mt-2 text-[13px] font-medium text-black/52">
                    {isListening ? '正在聆听你的指令…' : '点按下方示例或直接输入'}
                  </div>
                </>
              )}
            </div>

            {/* 4 Quick Route Test Presets (including Hybrid!) */}
            <div className="mt-3.5 space-y-2">
              <div className="apple-caption px-1 text-[12px] font-semibold text-black/45">
                一键测试四条真实路由链路
              </div>

              <button
                type="button"
                onClick={() => void dispatchCommand('帮我设一个明天早上 8 点的闹钟')}
                className="apple-card apple-press flex w-full items-center justify-between rounded-[18px] px-3.5 py-2.5 text-left"
              >
                <div className="flex items-center gap-2.5">
                  <span className="flex h-7 w-7 items-center justify-center rounded-full bg-[#34C759]/14 text-[#1F8A38]">
                    <Zap size={14} />
                  </span>
                  <span className="text-[13.5px] font-medium text-black">
                    设一个明天早上 8 点的闹钟
                  </span>
                </div>
                <span className="text-[11px] font-semibold text-[#1F8A38]">
                  手机 L0/L1
                </span>
              </button>

              <button
                type="button"
                onClick={() =>
                  void dispatchCommand('打开美团找附近评分最高的轻食并加购')
                }
                className="apple-card apple-press flex w-full items-center justify-between rounded-[18px] px-3.5 py-2.5 text-left"
              >
                <div className="flex items-center gap-2.5">
                  <span className="flex h-7 w-7 items-center justify-center rounded-full bg-[#007AFF]/12 text-[#0071EC]">
                    <Cpu size={14} />
                  </span>
                  <span className="text-[13.5px] font-medium text-black">
                    打开美团找附近高分轻食并加购
                  </span>
                </div>
                <span className="text-[11px] font-semibold text-[#0071EC]">
                  手机 L2
                </span>
              </button>

              <button
                type="button"
                onClick={() =>
                  void dispatchCommand('把今天的训练日志整理成 PDF 发给训练计划')
                }
                className="apple-card apple-press flex w-full items-center justify-between rounded-[18px] px-3.5 py-2.5 text-left"
              >
                <div className="flex items-center gap-2.5">
                  <span className="flex h-7 w-7 items-center justify-center rounded-full bg-[#7B4CE2]/12 text-[#7B4CE2]">
                    <Laptop size={14} />
                  </span>
                  <span className="text-[13.5px] font-medium text-black">
                    把训练日志整理成 PDF 汇报
                  </span>
                </div>
                <span className="text-[11px] font-semibold text-[#7B4CE2]">
                  云端 VM
                </span>
              </button>

              <button
                type="button"
                onClick={() =>
                  void dispatchCommand(
                    '把微信群里的实验通知整理成准备清单文档，顺便把截止时间写进日历',
                  )
                }
                className="apple-card apple-press flex w-full items-center justify-between rounded-[18px] px-3.5 py-2.5 text-left"
              >
                <div className="flex items-center gap-2.5">
                  <span className="flex h-7 w-7 items-center justify-center rounded-full bg-[#EA580C]/12 text-[#EA580C]">
                    <GitMerge size={14} />
                  </span>
                  <span className="text-[13.5px] font-medium text-black">
                    微信群通知 → 清单文档 + 写日历
                  </span>
                </div>
                <span className="text-[11px] font-semibold text-[#EA580C]">
                  端云协同
                </span>
              </button>
            </div>

            {/* Text Input Fallback */}
            <form
              onSubmit={(e) => {
                e.preventDefault()
                void dispatchCommand(voiceInput)
              }}
              className="liquid-glass-composer mt-4 flex items-center gap-2 rounded-full px-3 py-1.5"
            >
              <input
                type="text"
                value={voiceInput}
                onChange={(e) => {
                  setVoiceInput(e.target.value)
                  if (e.target.value) setIsListening(false)
                }}
                placeholder="或直接输入任意指令测试端云路由…"
                className="min-w-0 flex-1 bg-transparent px-1 text-[14.5px] text-black outline-none placeholder:text-black/40"
              />
              <button
                type="submit"
                className="apple-press flex h-9 w-9 shrink-0 items-center justify-center rounded-full text-white"
                style={luminousTintStyle('#18181B')}
              >
                <ArrowUp size={17} />
              </button>
            </form>
          </div>
        </div>
      )}
    </>
  )
}
