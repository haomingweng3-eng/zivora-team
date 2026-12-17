import { useEffect, useState } from 'react'
import { CheckCircle2, Eye, EyeOff, KeyRound, Lock, ShieldCheck } from 'lucide-react'
import { cloudClient, type VaultEntry } from '../services/cloudClient'
import type { ApprovalCardData, MailDraft, RoutineProposal, SecureStoreCardData, SkillDraft } from '../types'

const primary = 'apple-press rounded-full bg-black px-4 py-2 text-sm font-semibold text-white shadow-[inset_0_1px_0_rgba(255,255,255,0.2),0_2px_8px_rgba(0,0,0,0.16)] disabled:opacity-40'
const field = 'apple-input w-full rounded-[13px] px-3 py-2 text-[13px] text-black outline-none'

export function MailCard({ card, draft }: { card: ApprovalCardData; draft: MailDraft }) {
  const [saved, setSaved] = useState(draft)
  const [mail, setMail] = useState(draft)
  const [revision, setRevision] = useState(card.revision || 1)
  const [status, setStatus] = useState(card.status)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const current = card.status === 'pending' ? status : card.status
  const dirty = JSON.stringify(mail) !== JSON.stringify(saved)
  const act = async (decision: 'save' | 'approved' | 'rejected') => {
    if (busy || current !== 'pending') return
    setBusy(true)
    setError('')
    try {
      if (decision === 'save') {
        const { approval } = await cloudClient.editMail(card.id, revision, mail)
        setRevision(approval.revision)
        setSaved(approval.args)
        setMail(approval.args)
      } else {
        await cloudClient.resolveApproval(card.id, decision, '', revision)
        setStatus(decision)
      }
    } catch (e) {
      setError(String(e).includes('409') ? '草稿或附件已变化，请重新进入对话核对最新版本' : '操作未确认，请核对任务状态')
    } finally { setBusy(false) }
  }
  return <div className="apple-card space-y-3 rounded-[22px] p-4 text-[13px]">
    <div className="font-semibold">邮件草稿 · v{revision}</div>
    <fieldset className="space-y-2" disabled={busy || current !== 'pending'}>
      {(['to','cc','subject'] as const).map((key,i) => <label key={key} className="block">
        {['收件人','抄送','主题'][i]}
        <input className={field} value={mail[key]} onChange={e => setMail({...mail, [key]:e.target.value})} />
      </label>)}
      <details open>
        <summary className="mb-1">正文全文 · {mail.body.length} 字</summary>
        <textarea aria-label="正文" className={field} rows={7} value={mail.body}
          onChange={e => setMail({...mail, body:e.target.value})} />
      </details>
      <details open={!!mail.attachments.length}>
        <summary>附件 · {mail.attachments.length}</summary>
        {mail.attachments.map(a => <p key={a.path} className="break-all py-1 text-xs">{a.name} · SHA-256 {a.sha256}</p>)}
        <textarea className={field} aria-label="附件路径" placeholder="每行一个工作区路径或文件 ID"
          value={mail.attachment_paths.join('\n')} onChange={e => setMail({...mail, attachment_paths:e.target.value.split('\n')})} />
      </details>
    </fieldset>
    {error && <div role="alert" className="text-red-600">{error}</div>}
    {current === 'pending' ? <div className="flex items-center justify-between">
      <button className={primary} disabled={busy || !mail.to.trim()} onClick={() => void act(dirty ? 'save' : 'approved')}>
        {dirty ? '保存改稿' : '批准发送'}
      </button>
      <button disabled={busy} onClick={() => void act('rejected')}>拒绝</button>
    </div> : current === 'approved' ? '已批准，请以发送回执为准' : current === 'expired' ? '审批已失效' : '已拒绝'}
  </div>
}

export function ProposalPreview({proposal}: {proposal: RoutineProposal}) {
  const config = proposal.fields.trigger_config
  const kind = proposal.fields.trigger_type
  return <div className="mt-2 space-y-1 break-words text-[13px]">
    <p>{proposal.bot_name} · {kind === 'schedule' ? '定时执行' : kind === 'webhook' ? 'Webhook' : '事件监听'} ·
      {proposal.fields.notify_mode === 'on_change' ? '仅变动通知' : '每次通知'}</p>
    {[config.url, config.keyword, config.from_contains, config.subject_contains].filter(Boolean).join(' · ')}
    {proposal.preview.length ? <div>未来三次{kind === 'schedule' ? '执行' : '检查'}
      {proposal.preview.map(ts => <div key={ts} className="tabular-nums">{new Date(ts*1000).toLocaleString('zh-CN')}</div>)}
    </div> : <p>收到事件时触发</p>}
  </div>
}

export function TrialCard({skill, botId, onActive}: {skill: SkillDraft; botId: string; onActive?: () => void}) {
  const [status,setStatus] = useState(skill.status)
  const [passed,setPassed] = useState(false)
  const [values,setValues] = useState<Record<string,string>>({})
  const [note,setNote] = useState('')
  const [busy,setBusy] = useState(false)
  const run = async () => {
    if (busy) return
    setBusy(true)
    try {
      const result = await cloudClient.skillAction(skill.id, skill.version, botId, passed ? 'activate' : 'trial', values)
      setNote(result.reason || (passed ? '' : '当前页面校验通过，确认后加入可用技能'))
      setStatus(result.skill.status)
      setPassed(result.skill.last_test_status === 'passed')
      if (result.skill.status === 'active') onActive?.()
    } catch { setNote('版本已变更或试跑失败，请在技能库核对') }
    finally { setBusy(false) }
  }
  return <div className="apple-card space-y-2 rounded-2xl p-3 text-[13px]">
    <p>{skill.name} · v{skill.version}</p>
    {status === 'active' ? '已启用' : <>
      <p>在当前页面核对示教步骤，不点击、不提交。</p>
      {skill.parameters_hint.split('、').filter(k => k && k !== 'SECRET_PASSWORD').map(key =>
        <input key={key} className={field} disabled={busy} placeholder={key} value={values[key] || ''}
          onChange={e => { setValues({...values,[key]:e.target.value}); setPassed(false) }} />)}
      {note && <p>{note}</p>}
      <button type="button" className={primary} disabled={busy} onClick={() => void run()}>{passed ? '确认启用' : '试跑一次'}</button>
    </>}
  </div>
}

export function SecureStoreCard({
  card,
  onOpenSheet,
}: {
  card: SecureStoreCardData
  onOpenSheet: () => void
}) {
  const saved = card.status === 'saved'
  const cleanDomain = (card.domain || card.site_url || '当前网站')
    .replace(/^https?:\/\//i, '')
    .split('/')[0]

  return (
    <div className="apple-bubble-bot rounded-[22px] p-3.5">
      <div className="flex items-center gap-3">
        <div className="apple-card flex h-11 w-11 shrink-0 items-center justify-center rounded-[13px]">
          {saved ? (
            <CheckCircle2 size={22} className="text-[#34C759]" strokeWidth={2.2} />
          ) : (
            <ShieldCheck size={22} className="text-[#18181B]" strokeWidth={2.1} />
          )}
        </div>
        <div className="min-w-0 flex-1">
          <div className="apple-headline text-[15px] font-semibold text-black">
            Secure Store
          </div>
          <div className="mt-0.5 truncate text-[12.5px] text-black/52">
            {saved ? `登录信息已保存 · ${cleanDomain}` : `加密输入密码 · ${cleanDomain}`}
          </div>
        </div>
      </div>
      <button
        type="button"
        onClick={onOpenSheet}
        className="apple-card apple-press mt-3 flex min-h-[42px] w-full items-center justify-center rounded-full text-[14.5px] font-semibold text-black"
      >
        {saved ? '编辑' : '输入密码'}
      </button>
    </div>
  )
}

export function SecureStoreSheet({
  botId,
  threadId,
  messageId,
  initialUrl,
  initialAccount,
  purpose,
  onClose,
  onSaved,
}: {
  botId: string
  threadId: string
  messageId?: string
  initialUrl?: string
  initialAccount?: string
  purpose?: string
  onClose: () => void
  onSaved?: (domain: string) => void
}) {
  const [matches, setMatches] = useState<Array<VaultEntry & { domain_matched?: boolean }>>([])
  const [loading, setLoading] = useState(true)
  const [siteUrl, setSiteUrl] = useState(
    initialUrl && /^https?:\/\//i.test(initialUrl) ? initialUrl : (initialUrl || ''),
  )
  const [username, setUsername] = useState(initialAccount || '')
  const [password, setPassword] = useState('')
  const [showPw, setShowPw] = useState(false)
  const [saveToVault, setSaveToVault] = useState(true)
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')

  useEffect(() => {
    let alive = true
    void cloudClient.vaultMatches(initialUrl || '', botId)
      .then((res) => {
        if (!alive) return
        setMatches(res.entries || [])
        if (!initialUrl && res.url && /^https?:\/\//i.test(res.url)) {
          setSiteUrl(res.url)
        }
      })
      .catch(() => {})
      .finally(() => { if (alive) setLoading(false) })
    return () => { alive = false }
  }, [botId, initialUrl])

  const submitFill = async (vaultId?: string) => {
    if (busy) return
    if (!vaultId && !password && !username.trim()) return
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const res = await cloudClient.vaultBlindFill({
        bot_id: botId,
        thread_id: threadId,
        message_id: messageId || '',
        vault_id: vaultId || '',
        host_or_scope: siteUrl.trim(),
        username: username.trim(),
        password,
        save_to_vault: saveToVault,
        submit: true,
        resume_takeover: true,
      })
      setPassword('')
      if (res.ok) {
        const dom = res.saved_entry?.host_or_scope || siteUrl.replace(/^https?:\/\//i, '').split('/')[0] || '当前网站'
        setNotice(res.error || '密码已加密保存并自动盲填，Bot 正在继续…')
        onSaved?.(dom)
        window.setTimeout(() => onClose(), res.error ? 1300 : 450)
      } else {
        setError(res.error || '当前页面未找到密码输入框，可先接管切到密码登录页再试')
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : '提交失败，请检查云电脑连接')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div
      className="animate-fade-in absolute inset-0 z-50 flex items-end bg-black/32 backdrop-blur-[3px]"
      onClick={() => { if (!busy) onClose() }}
    >
      <div
        className="animate-slide-up w-full rounded-t-[32px] bg-[#F2F2F7] px-5 pt-3 pb-7 shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="mx-auto mb-4 h-[4.5px] w-10 rounded-full bg-black/18" />

        {/* Muse-style Centered Shield Badge + Header */}
        <div className="flex flex-col items-center text-center">
          <div className="flex h-12 w-12 items-center justify-center rounded-[15px] bg-white shadow-[0_2px_10px_rgba(0,0,0,0.07)]">
            <Lock size={22} className="text-black" strokeWidth={2.2} />
          </div>
          <h3 className="apple-headline mt-3 text-[19px] font-semibold text-black">
            安全凭证存储库
          </h3>
          <p className="mt-1 text-[13px] text-black/48">
            {purpose === 'signup' ? '请设置密码 · 直接加密存储，AI 不可见' : '请输入密码 · 加密保存并盲填，谁也看不见'}
          </p>
        </div>

        {/* 1-tap Saved Logins if any */}
        {!loading && matches.length > 0 && (
          <div className="mt-4">
            <div className="mb-1.5 px-1 text-[11.5px] font-medium text-black/48">
              已保存的登录（轻点一键盲填）
            </div>
            <div className="no-scrollbar flex gap-1.5 overflow-x-auto pb-0.5">
              {matches.slice(0, 6).map((item) => (
                <button
                  key={item.id}
                  type="button"
                  disabled={busy}
                  onClick={() => void submitFill(item.id)}
                  className={`apple-press flex shrink-0 items-center gap-1.5 rounded-full px-3.5 py-2 text-[12.5px] font-medium disabled:opacity-40 ${
                    item.domain_matched ? 'bg-black text-white' : 'bg-white text-black/82 shadow-xs'
                  }`}
                >
                  <KeyRound size={12.5} />
                  <span className="max-w-[160px] truncate">
                    {item.name}{item.username ? ` · ${item.username}` : ''}
                  </span>
                </button>
              ))}
            </div>
          </div>
        )}

        {/* URL Pill */}
        <div className="mt-4 overflow-hidden rounded-[18px] bg-white px-4 py-3 shadow-[0_0_0_0.5px_rgba(0,0,0,0.04)]">
          <input
            type="text"
            disabled={busy}
            value={siteUrl}
            onChange={(e) => setSiteUrl(e.target.value)}
            placeholder="https://mail.qq.com"
            className="w-full bg-transparent text-[15px] text-black outline-none placeholder:text-black/35"
          />
        </div>

        {/* Grouped Account + Password Card */}
        <div className="mt-3 overflow-hidden rounded-[18px] bg-white shadow-[0_0_0_0.5px_rgba(0,0,0,0.04)]">
          <input
            type="text"
            autoComplete="username"
            disabled={busy}
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            placeholder="账号或邮箱"
            className="w-full bg-transparent px-4 py-3.5 text-[15px] text-black outline-none placeholder:text-black/35"
          />
          <div className="mx-4 h-[0.5px] bg-black/[0.08]" />
          <div className="flex items-center pr-3">
            <input
              type={showPw ? 'text' : 'password'}
              autoComplete="new-password"
              disabled={busy}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Enter') void submitFill() }}
              placeholder={purpose === 'signup' ? '设置密码' : '输入密码（加密不可见）'}
              className="min-w-0 flex-1 bg-transparent px-4 py-3.5 text-[15px] text-black outline-none placeholder:text-black/35"
            />
            <button
              type="button"
              tabIndex={-1}
              aria-label={showPw ? '隐藏密码' : '核对密码'}
              onClick={() => setShowPw((v) => !v)}
              className="flex h-8 w-8 items-center justify-center rounded-full text-black/40"
            >
              {showPw ? <EyeOff size={16} /> : <Eye size={16} />}
            </button>
          </div>
        </div>

        {/* Save Checkbox */}
        <label className="mt-4 flex cursor-pointer items-center gap-2.5 px-1 text-[14.5px] text-black/85 select-none">
          <input
            type="checkbox"
            checked={saveToVault}
            disabled={busy}
            onChange={(e) => setSaveToVault(e.target.checked)}
            className="h-4.5 w-4.5 rounded accent-[#007AFF]"
          />
          <span>保存到安全凭证存储库</span>
        </label>

        {notice && (
          <div className="mt-3 flex items-center justify-center gap-1.5 text-[13px] font-medium text-[#1F8A38]">
            <ShieldCheck size={15} />
            <span>{notice}</span>
          </div>
        )}
        {error && (
          <div role="alert" className="mt-3 text-center text-[13px] text-[#D70015]">
            {error}
          </div>
        )}

        {/* Primary Action + Cancel */}
        <button
          type="button"
          disabled={busy || (!password && !username.trim())}
          onClick={() => void submitFill()}
          className="apple-press mt-5 flex min-h-[50px] w-full items-center justify-center rounded-full bg-gradient-to-r from-[#5B9BFF] via-[#7E96FF] to-[#9E97F8] text-[16px] font-semibold text-white shadow-[0_4px_14px_rgba(91,155,255,0.32)] disabled:opacity-45"
        >
          {busy ? '正在加密填入…' : '确认并安全填入'}
        </button>

        <button
          type="button"
          disabled={busy}
          onClick={onClose}
          className="apple-press mt-2 flex min-h-[40px] w-full items-center justify-center text-[15px] font-semibold text-black/78"
        >
          取消
        </button>
      </div>
    </div>
  )
}
