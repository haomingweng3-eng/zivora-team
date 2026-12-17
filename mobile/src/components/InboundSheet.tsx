import { useEffect, useRef, useState } from 'react'
import { unifiedBridge, type Inbound } from '../services/bridge'
import { cloudClient, type SearchHit } from '../services/cloudClient'
import type { Bot } from '../types'
import type { SendResult } from './ChatView'

export function InboundSheet({onLocal, bots, onOpen, onSend}: {
  onLocal: (text:string,files?:Inbound['files'])=>void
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
  // Pairing links must never appear as material for a model, even when shared as text.
  if (share.text && /^(?:zivora|grokbot):\/\/pair/i.test(share.text.trim())) {
    const target = cloudClient.parsePairingCode(share.text)
    const usb = target?.url === 'http://127.0.0.1:18870' && !!target.code
    const connect = async () => {
      if (!usb || !target?.code || busy) return
      setBusy(true)
      setError('')
      try {
        await cloudClient.connect(target.url, '', target.code)
        const partner = await unifiedBridge.zivora<{ connected: boolean; host: string }>({ op: 'info' })
        if (!partner.connected || partner.host === 'http://127.0.0.1:18876') {
          await unifiedBridge.zivora({ op: 'connect', host: '' })
        }
        window.location.reload()
      } catch (e) {
        setError((e as Error).message)
        setBusy(false)
      }
    }
    return <div className="absolute inset-0 z-[95] flex items-end bg-black/20">
      <div role="dialog" className="w-full space-y-4 rounded-t-3xl bg-white px-5 pb-9 pt-6 text-[15px] leading-6 text-[#152323]">
        <h3 className="text-lg font-semibold">{usb ? '连接这台 USB 电脑？' : '工作电脑配对链接'}</h3>
        <p>{usb ? '请核对你刚在电脑上发起了配对。确认后将切换工作电脑，并连接本地 Zivora。已登录的远程 Zivora 会保留。'
          : '配对链接含有一次性凭据。请在「连接与隐私」里核对并连接工作电脑。'}</p>
        {usb && <p className="text-sm text-black/60">应用将重新打开。配对不会发送对话，后续协作按电脑配置的模型计费。</p>}
        {error && <p role="alert" className="text-sm text-amber-900">{error}</p>}
        <div className="flex justify-end gap-3">
          <button className="px-3" disabled={busy} onClick={() => { setText(''); setShare(null) }}>{usb ? '暂不' : '知道了'}</button>
          {usb && <button className="rounded-full bg-teal-800 px-5 py-2 text-white" disabled={busy}
            onClick={connect}>{busy ? '正在配对…' : '确认连接'}</button>}
        </div>
      </div>
    </div>
  }
  const image = share.files?.length===1 && share.files[0].type.startsWith('image/') ? share.files[0] : undefined
  const local = async () => {
    setBusy(true)
    try {
      const scan = image ? await unifiedBridge.scanNotice({uri:image.uri}) : undefined
      onLocal([scan?.text,text.trim()].filter(Boolean).join('\n'),image?undefined:share.files)
      setShare(null)
    } catch (e) { setError((e as Error).message) }
    finally { setBusy(false) }
  }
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
      <h3 className="font-semibold">分享给 Zivora</h3>
      {!!bots.length && <select aria-label="目标 Bot" className="w-full rounded-xl bg-black/5 p-3" value={bot} disabled={busy}
        onChange={e => { key.current = ''; setBot(e.target.value) }}>
        {bots.map(b => <option key={b.id} value={b.id}>{b.name}</option>)}
      </select>}
      {share.files?.map(f => <div key={f.uri} className="truncate text-sm">{f.name}</div>)}
      <textarea className="w-full rounded-xl bg-black/5 p-3" value={text} placeholder="补充一句要求…" disabled={busy}
        onChange={e => { key.current = ''; setText(e.target.value) }} />
      {!!share.files?.length && !image && <p>带入对话后可选电脑上的原项目。确认发送时上传附件，每次最多 6 份，每份不超过 20 MB。</p>}
      {error && <p role="alert" className="text-xs text-red-600">{error}</p>}
      <div className="flex justify-between">
        <button disabled={busy} onClick={() => setShare(null)}>取消</button>
        <button disabled={busy||(!text.trim()&&!share.files?.length)} className="rounded-full bg-teal-800 px-4 py-2 text-white" onClick={local}>{image?'识图后继续':'带入对话'}</button>
        {!!bots.length && <button disabled={busy || !bot || (!text.trim() && !share.files?.length)}
          className="rounded-full bg-black px-5 py-2 text-white" onClick={send}>{busy ? '发送中…' : '发送到云端'}</button>}
      </div>
    </div>
  </div>
}
