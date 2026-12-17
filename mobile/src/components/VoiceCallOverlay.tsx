import React from 'react'
import type { Phase } from '../services/voiceSession'
import { Laptop, Mic, MicOff, PhoneOff } from 'lucide-react'
import type { Bot } from '../types'
import { luminousTintStyle, triggerHaptic } from '../utils/appleMotion'
import { BotAvatar } from './BotAvatar'

interface VoiceCallOverlayProps {
  bot: Bot
  phase: Phase
  caption: string
  seconds: number
  muted: boolean
  onMute: (muted: boolean) => void
  onInterrupt: () => void
  progress?: string
  onClose: () => void
  onOpenComputer: () => void
}

export const VoiceCallOverlay: React.FC<VoiceCallOverlayProps> = ({
  bot,
  phase, caption, seconds, muted, onMute, onInterrupt,
  progress,
  onClose,
  onOpenComputer,
}) => {
  const status = { listening: '正在听', transcribing: '识别中', thinking: '处理中', speaking: '播报中', paused: '已暂停' }

  const formatDuration = (s: number) => {
    const mins = Math.floor(s / 60)
    const secs = s % 60
    return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`
  }

  return (
    <div
      className="animate-fade-in absolute inset-0 z-50 flex flex-col items-center justify-between px-6 py-10"
      style={{
        background: `radial-gradient(circle at 50% 42%, color-mix(in srgb, ${bot.color} 8%, white) 0%, #ffffff 72%)`,
      }}
    >
      {/* Top Status */}
      <div className="flex flex-col items-center text-center">
        <div className="liquid-glass-subtle inline-flex items-center gap-1.5 rounded-full px-3.5 py-1 text-[12px] font-medium text-black/62">
          <span
            className="h-2 w-2 animate-pulse rounded-full"
            style={{ backgroundColor: bot.color }}
          />
          <span className="tabular-nums">
            {muted ? '已暂停 · 点麦克风恢复' : status[phase]} · {formatDuration(seconds)}
          </span>
        </div>
        <h2 className="apple-title mt-3 text-[24px] font-semibold text-black">
          {bot.name}
        </h2>
      </div>

      {/* Animated Center Bot Avatar + Waveform */}
      <div className="flex flex-col items-center">
        <div className="relative flex items-center justify-center">
          <div
            className="absolute h-44 w-44 animate-ping rounded-full opacity-[0.09]"
            style={{ backgroundColor: bot.color, animationDuration: '2.6s' }}
          />
          <div
            className="absolute h-36 w-36 rounded-full opacity-[0.12] blur-md"
            style={{ backgroundColor: bot.color }}
          />
          <BotAvatar
            shape={bot.shape}
            color={bot.color}
            size={112}
            eyeTilt={bot.eyeTilt}
            isPrimary={bot.isPrimary}
          />
        </div>

        {/* Live 5-bar waveform */}
        <button type="button" aria-label="打断播报或恢复收音"
          onClick={() => onInterrupt()} className="mt-8 flex h-9 items-center gap-1.5">
          {[0, 0.15, 0.3, 0.45, 0.2].map((delay, i) => (
            <span
              key={i}
              className={
                muted
                  ? 'h-2 w-1.5 rounded-full opacity-25'
                  : 'voice-bar h-8 w-1.5 rounded-full'
              }
              style={{
                backgroundColor: bot.color,
                animationDelay: `${delay}s`,
              }}
            />
          ))}
        </button>

        <p className="mt-5 max-h-[18vh] max-w-[280px] overflow-y-auto break-words text-center text-[15.5px] leading-[1.55] text-black/62">
          {phase === 'thinking' && progress ? progress : caption}
        </p>
      </div>

      {/* Bottom Liquid Glass Controls */}
      <div className="flex items-center gap-6 pb-2">
        <button
          type="button"
          onClick={() => {
            triggerHaptic(8)
            onMute(!muted)
          }}
          className={`apple-press flex h-14 w-14 items-center justify-center rounded-full ${
            muted ? 'bg-black text-white' : 'liquid-glass text-black/85'
          }`}
          aria-label="静音"
        >
          {muted ? <MicOff size={22} /> : <Mic size={22} />}
        </button>

        <button
          type="button"
          onClick={() => {
            triggerHaptic(14)
            onClose()
          }}
          className="apple-press flex h-16 w-16 items-center justify-center rounded-full text-white"
          style={luminousTintStyle('#FF3B30')}
          aria-label="挂断"
        >
          <PhoneOff size={24} />
        </button>

        <button
          type="button"
          onClick={() => {
            triggerHaptic(8)
            onOpenComputer()
          }}
          className="liquid-glass apple-press flex h-14 w-14 items-center justify-center rounded-full text-black/85"
          aria-label="查看电脑"
        >
          <Laptop size={22} />
        </button>
      </div>
    </div>
  )
}
