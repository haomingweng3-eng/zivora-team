import { useEffect, useRef, useState } from 'react'
import { VoiceSession, type Phase } from './voiceSession'

export function useVoiceCall(botId?: string, conversationId?: string) {
  const session = useRef<VoiceSession | null>(null)
  const [muted, setMuted] = useState(false)
  const [seconds, setSeconds] = useState(0)
  const [phase, setPhase] = useState<Phase>('listening')
  const [caption, setCaption] = useState('')

  useEffect(() => {
    if (!botId) return
    setMuted(false)
    setSeconds(0)
    const pause = () => {
      call.mute(true)
      setMuted(true)
    }
    const hidden = () => { if (document.hidden) pause() }
    const call = new VoiceSession(conversationId || 'thread-' + botId, botId, (next, line) => {
      setPhase(next)
      setCaption(line)
    }, pause)
    session.current = call
    document.addEventListener('visibilitychange', hidden)
    window.addEventListener('pagehide', pause)
    window.addEventListener('phonework-audio-interrupted', pause)
    const start = window.setTimeout(() => document.hidden ? pause() : void call.start(), 0)
    const timer = window.setInterval(() => setSeconds(s => s + 1), 1000)
    return () => {
      window.clearTimeout(start)
      window.clearInterval(timer)
      document.removeEventListener('visibilitychange', hidden)
      window.removeEventListener('pagehide', pause)
      window.removeEventListener('phonework-audio-interrupted', pause)
      call.stop()
      session.current = null
    }
  }, [botId, conversationId])

  return {
    end: () => session.current?.stop(),
    controls: {
      phase, caption, seconds, muted,
      onMute: (value: boolean) => { session.current?.mute(value); setMuted(value) },
      onInterrupt: () => session.current?.interrupt(),
    },
  }
}
