import React, { useState } from 'react'
import { Check, Laptop, Plus, ShieldCheck, Trash2, X } from 'lucide-react'
import type { Bot, BotShape } from '../types'
import { triggerHaptic, useSheetDrag } from '../utils/appleMotion'
import { BOT_COLOR_PALETTE, BOT_SHAPES, BotAvatar } from './BotAvatar'

interface BotEditorModalProps {
  mode: 'create' | 'edit'
  bot?: Bot
  onClose: () => void
  onSave: (data: {
    name: string
    shape: BotShape
    color: string
    instructions: string
    autoReview: boolean
    memory: string[]
  }) => void
  onClear: (botId: string) => void
  onDelete?: (botId: string) => void
  onOpenComputer?: () => void
}

export const BotEditorModal: React.FC<BotEditorModalProps> = ({
  mode,
  bot,
  onClose,
  onSave,
  onClear,
  onDelete,
  onOpenComputer,
}) => {
  const [name, setName] = useState(bot?.name || '')
  const [shape, setShape] = useState<BotShape>(bot?.shape || 'cloud')
  const [color, setColor] = useState(bot?.color || '#7B4CE2')
  const [instructions, setInstructions] = useState(
    bot?.instructions ||
      '自主推进交代的目标，需要登录、付款或发送外部消息前先征求我的确认。',
  )
  const [autoReview, setAutoReview] = useState(bot?.autoReview ?? true)
  const [memory, setMemory] = useState<string[]>(bot?.memory || [])
  const [newMemory, setNewMemory] = useState('')

  const { dragY, isDragging, handleProps } = useSheetDrag(onClose)

  const handleAddMemory = () => {
    const trimmed = newMemory.trim()
    if (!trimmed) return
    triggerHaptic(6)
    setMemory((prev) => [...prev, trimmed])
    setNewMemory('')
  }

  const handleSave = () => {
    triggerHaptic(10)
    const finalName = name.trim() || '新机器人'
    onSave({
      name: finalName,
      shape,
      color,
      instructions: instructions.trim(),
      autoReview,
      memory,
    })
  }

  return (
    <div
      className="animate-fade-in absolute inset-0 z-50 flex items-end bg-black/30 backdrop-blur-[3px]"
      onClick={onClose}
    >
      <div
        className="animate-slide-up flex max-h-[92%] w-full flex-col overflow-hidden rounded-t-[30px] bg-[#F2F2F7] shadow-2xl"
        style={{
          transform: `translateY(${dragY}px)`,
          transition: isDragging
            ? 'none'
            : 'transform 340ms cubic-bezier(0.32, 0.72, 0, 1)',
        }}
        onClick={(e) => e.stopPropagation()}
      >
        {/* Grabber + Apple Modal Bar */}
        <div
          {...handleProps}
          className="cursor-grab touch-none border-b border-black/[0.06] bg-white/90 backdrop-blur-md select-none active:cursor-grabbing"
        >
          <div className="flex justify-center pt-2">
            <div className="h-[4.5px] w-9 rounded-full bg-black/20" />
          </div>
          <div className="flex items-center justify-between px-4 py-3">
            <button
              type="button"
              onClick={onClose}
              className="apple-press text-[16px] font-normal text-black/60"
            >
              取消
            </button>
            <span className="apple-headline text-[16.5px] font-semibold text-black">
              {mode === 'create' ? '新建机器人' : 'Bot 详情'}
            </span>
            <button
              type="button"
              onClick={handleSave}
              className="apple-press text-[16px] font-semibold"
              style={{ color }}
            >
              {mode === 'create' ? '创建' : '完成'}
            </button>
          </div>
        </div>

        {/* Body */}
        <div className="no-scrollbar flex-1 space-y-5 overflow-y-auto px-4 py-5 pb-10">
          {/* Live Avatar Preview */}
          <div className="flex flex-col items-center">
            <BotAvatar
              shape={shape}
              color={color}
              size={76}
              isPrimary={bot?.isPrimary}
            />
            <span className="liquid-glass apple-headline -mt-2 rounded-full px-4 py-1 text-[14px] font-semibold text-black">
              {name.trim() || '新机器人'}
            </span>
          </div>

          {/* Shortcut to Computer in Edit Mode */}
          {mode === 'edit' && onOpenComputer && (
            <button
              type="button"
              onClick={() => {
                triggerHaptic(6)
                onClose()
                onOpenComputer()
              }}
              className="apple-card apple-press flex w-full items-center justify-between rounded-[22px] px-4 py-3.5 text-left"
            >
              <div className="flex items-center gap-3">
                <div
                  className="flex h-9 w-9 items-center justify-center rounded-full"
                  style={{ backgroundColor: `${color}18`, color }}
                >
                  <Laptop size={18} />
                </div>
                <div>
                  <div className="text-[15.5px] font-semibold text-black">
                    查看它的云端电脑
                  </div>
                  <div className="text-[12.5px] text-black/48">
                    {bot?.computer.statusLabel}
                  </div>
                </div>
              </div>
              <span className="text-[14px] font-semibold" style={{ color }}>
                打开
              </span>
            </button>
          )}

          {/* Name Input */}
          <div className="apple-card rounded-[22px] p-4">
            <label className="apple-caption text-[12.5px] font-semibold text-black/48">
              名称
            </label>
            <input
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="例如：差旅助手、论文追踪、账单管家"
              className="mt-1.5 w-full bg-transparent text-[16.5px] font-medium text-black outline-none placeholder:text-black/30"
            />
          </div>

          {/* Color & Shape Picker */}
          <div className="apple-card space-y-4 rounded-[22px] p-4">
            <div>
              <div className="apple-caption mb-3 text-[12.5px] font-semibold text-black/48">
                主题颜色（同步消息气泡与语音键）
              </div>
              <div className="flex flex-wrap gap-2.5">
                {BOT_COLOR_PALETTE.map((c) => (
                  <button
                    key={c.hex}
                    type="button"
                    onClick={() => {
                      triggerHaptic(5)
                      setColor(c.hex)
                    }}
                    aria-label={c.name}
                    className="apple-press flex h-8 w-8 items-center justify-center rounded-full"
                    style={{
                      backgroundColor: c.hex,
                      boxShadow:
                        color === c.hex
                          ? `0 0 0 2px white, 0 0 0 4px ${c.hex}`
                          : 'inset 0 1px 0 rgba(255,255,255,0.28)',
                    }}
                  >
                    {color === c.hex && (
                      <Check size={14} className="text-white" strokeWidth={2.5} />
                    )}
                  </button>
                ))}
              </div>
            </div>

            <div className="h-[0.5px] bg-black/[0.08]" />

            <div>
              <div className="apple-caption mb-2.5 text-[12.5px] font-semibold text-black/48">
                外观形状
              </div>
              <div className="grid grid-cols-6 gap-2">
                {BOT_SHAPES.map((s) => (
                  <button
                    key={s.id}
                    type="button"
                    onClick={() => {
                      triggerHaptic(5)
                      setShape(s.id)
                    }}
                    className={`apple-press flex flex-col items-center justify-center rounded-2xl p-1.5 transition-colors ${
                      shape === s.id
                        ? 'bg-[#F2F2F7] ring-1.5 ring-black/20'
                        : 'hover:bg-black/[0.03]'
                    }`}
                  >
                    <BotAvatar
                      shape={s.id}
                      color={color}
                      size={34}
                      animate={false}
                    />
                  </button>
                ))}
              </div>
            </div>
          </div>

          {/* Core Instructions */}
          <div className="apple-card rounded-[22px] p-4">
            <label className="apple-caption text-[12.5px] font-semibold text-black/48">
              长期职责与工作方式
            </label>
            <textarea
              rows={3}
              value={instructions}
              onChange={(e) => setInstructions(e.target.value)}
              className="mt-1.5 w-full resize-none bg-transparent text-[15px] leading-[1.55] text-black outline-none placeholder:text-black/30"
            />
          </div>

          {/* Persistent Memory */}
          <div className="apple-card rounded-[22px] p-4">
            <div className="apple-caption mb-2.5 text-[12.5px] font-semibold text-black/48">
              持久记忆（跨天续办会自动参考）
            </div>
            <div className="space-y-2">
              {memory.map((item, idx) => (
                <div
                  key={idx}
                  className="flex items-start justify-between gap-2 rounded-xl bg-[#F2F2F7] px-3 py-2 text-[13.5px] text-black/90"
                >
                  <span>{item}</span>
                  <button
                    type="button"
                    onClick={() => {
                      triggerHaptic(5)
                      setMemory((prev) => prev.filter((_, i) => i !== idx))
                    }}
                    className="mt-0.5 text-black/38"
                  >
                    <X size={14} />
                  </button>
                </div>
              ))}
              <div className="flex items-center gap-2 pt-1">
                <input
                  type="text"
                  value={newMemory}
                  onChange={(e) => setNewMemory(e.target.value)}
                  onKeyDown={(e) => e.key === 'Enter' && handleAddMemory()}
                  placeholder="添加一条偏好或背景信息…"
                  className="flex-1 rounded-xl bg-[#F2F2F7] px-3 py-2 text-[14px] outline-none placeholder:text-black/40"
                />
                <button
                  type="button"
                  onClick={handleAddMemory}
                  className="apple-press flex h-9 w-9 items-center justify-center rounded-xl bg-black text-white"
                >
                  <Plus size={16} />
                </button>
              </div>
            </div>
          </div>

          {/* Auto Review Approval Rule with Authentic iOS Switch */}
          <div className="apple-card flex items-center justify-between rounded-[22px] p-4">
            <div className="flex items-center gap-3 pr-3">
              <ShieldCheck size={20} className="shrink-0 text-black/85" />
              <div>
                <div className="text-[15px] font-semibold text-black">
                  敏感操作“先询问”
                </div>
                <div className="text-[12.5px] text-black/48">
                  付款、发邮件、删文件前自动暂停请求批准
                </div>
              </div>
            </div>
            <button
              type="button"
              role="switch"
              aria-checked={autoReview}
              data-checked={autoReview}
              onClick={() => {
                triggerHaptic(8)
                setAutoReview((v) => !v)
              }}
              className="ios-switch"
            >
              <span className="ios-switch-thumb" />
            </button>
          </div>

          {mode === 'edit' && bot && (
            <button type="button" onClick={() => onClear(bot.id)}
              className="apple-card apple-press flex min-h-[50px] w-full items-center justify-center gap-2 rounded-[22px] text-[15px] font-semibold text-[#FF3B30]">
              <Trash2 size={17} />清空当前对话
            </button>
          )}
          {/* Delete Bot */}
          {mode === 'edit' && bot && !bot.isPrimary && onDelete && (
            <button
              type="button"
              onClick={() => {
                triggerHaptic(12)
                onDelete(bot.id)
              }}
              className="apple-card apple-press flex min-h-[50px] w-full items-center justify-center gap-2 rounded-[22px] text-[15.5px] font-semibold text-[#FF3B30]"
            >
              <Trash2 size={17} />
              <span>删除此机器人</span>
            </button>
          )}
        </div>
      </div>
    </div>
  )
}
