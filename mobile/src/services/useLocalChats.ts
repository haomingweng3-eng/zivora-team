import { useEffect, useState } from 'react'
import type { QuickConversation } from '../types'
import { unifiedBridge } from './bridge'

export const isLocalChat = (id: string) => id.startsWith('local-')

// Keep device history separate from the server snapshot, including across pairing changes.
export function useLocalChats() {
  const [chats, setChats] = useState<QuickConversation[]>([])
  const [ready, setReady] = useState(false)
  const [saveError, setSaveError] = useState(false)

  useEffect(() => {
    if (!unifiedBridge.isNativeAndroid()) return
    let cancelled = false
    void unifiedBridge.localChats().then(raw => {
      if (cancelled) return
      const saved: QuickConversation[] = JSON.parse(raw || '[]')
      if (!Array.isArray(saved) || !saved.every(c => isLocalChat(c.id) && Array.isArray(c.messages))) {
        throw new Error('无效的本机对话')
      }
      setChats(current => {
        const seen = new Set(current.map(c => c.id))
        return [...current, ...saved.filter(c => !seen.has(c.id))]
      })
      setReady(true)
    }).catch(() => {
      // Never replace unreadable history with an empty list.
      if (!cancelled) setSaveError(true)
    })
    return () => { cancelled = true }
  }, [])

  useEffect(() => {
    if (!ready) return
    let cancelled = false
    void unifiedBridge.localChats(chats.length ? JSON.stringify(chats) : '').then(
      () => { if (!cancelled) setSaveError(false) },
      () => { if (!cancelled) setSaveError(true) },
    )
    return () => { cancelled = true }
  }, [ready, chats])

  return { chats, setChats, saveError }
}
