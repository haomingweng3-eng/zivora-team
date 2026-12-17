import { useEffect, useRef, useState } from 'react'
import { unifiedBridge, type Inbound } from '../services/bridge'
import { cloudClient, type SearchHit } from '../services/cloudClient'
import type { Bot } from '../types'
import type { SendResult } from './ChatView'

export function InboundSheet({bots, onOpen, onSend}: {
  bots: Bot[]
  onOpen: (hit: SearchHit) => void
  onSend: (id: string, text: string, files: File[], key: string) => Promise<SendResult>
}) {
  const [share, setShare] = useState<Inbound | null>(null)
  const [bot, setBot] = useState('')
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const reading = useRef(false)
  const files = useRef<File[] | null>(null)
  const key = useRef('')
  const open = useRef(onOpen)
  open.current = onOpen
  useEffect(() => {
    if (!unifiedBridge.isNativeAndroid() || share) return
    const drain = async () => {
      if (reading.current) return
      reading.current = true
      try {
        while (true) {
          const item = await unifiedBridge.consumeInbound()
          if (!item.kind) break
          if (item.kind === 'share') {
            setBot(bots[0]?.id || '')
            setText(item.text || '')
            setError('')
            files.current = null
            key.current = ''
            setShare(item)
            break
          }
          if (item.host !== cloudClient.getServerUrl() || !item.id) continue
          if (item.thread_id && item.bot_id) open.current({
            entity_type: 'messages', id: item.target_message_id || '', title: '', snippet: '',
            thread_id: item.thread_id, bot_id: item.bot_id,
            thread_kind: item.thread_id.startsWith('thread-') ? 'bot' : 'quick',
          })
          void cloudClient.markRead(item.id).catch(() => {})
        }
      } catch { window.alert('无法读取分享内容，请重新分享') }
      finally { reading.current = false }
    }
    window.addEventListener('phonework-inbound', drain)
    void drain()
    return () => window.removeEventListener('phonework-inbound', drain)
  }, [share])

  if (!share) return null
  const send = async () => {
    if (busy) return
    setBusy(true)
    try {
      files.current ||= await unifiedBridge.sharedFiles(share.files)
      key.current ||= Array.from(crypto.getRandomValues(new Uint32Array(4))).join('-')
      const result = await onSend(bot, text.trim() || '请查看分享的附件', files.current, key.current)
      if (!result.ok) { setError(result.error || '未确认发送结果'); return }
      setShare(null)
      onOpen({entity_type: 'messages', id: '', title: '', snippet: '', bot_id: bot, thread_id: 'thread-' + bot})
    } catch { setError('分享内容读取失败，请重新分享') }
    finally { setBusy(false) }
  }
  return <div className="absolute inset-0 z-[95] flex items-end bg-black/20">
    <div className="max-h-[80%] w-full space-y-3 overflow-y-auto rounded-t-3xl bg-white/95 px-5 pb-10 pt-5 backdrop-blur-xl">
      <h3 className="font-semibold">分享给 Bot</h3>
      <select aria-label="目标 Bot" className="w-full rounded-xl bg-black/5 p-3" value={bot} disabled={busy}
        onChange={e => { key.current = ''; setBot(e.target.value) }}>
        {bots.map(b => <option key={b.id} value={b.id}>{b.name}</option>)}
      </select>
      {share.files?.map(f => <div key={f.uri} className="truncate text-sm">{f.name}</div>)}
      <textarea className="w-full rounded-xl bg-black/5 p-3" value={text} placeholder="补充一句要求…" disabled={busy}
        onChange={e => { key.current = ''; setText(e.target.value) }} />
      {error && <p role="alert" className="text-xs text-red-600">{error}</p>}
      <div className="flex justify-between">
        <button disabled={busy} onClick={() => setShare(null)}>取消</button>
        <button disabled={busy || !bot || (!text.trim() && !share.files?.length)}
          className="rounded-full bg-black px-5 py-2 text-white" onClick={send}>{busy ? '发送中…' : '确认发送'}</button>
      </div>
    </div>
  </div>
}
