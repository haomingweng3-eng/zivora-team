import { useState } from 'react'
import { ShieldCheck, ChevronDown, Stethoscope } from 'lucide-react'
import { cloudClient, type DiagnosticCheck, type VaultEntry } from '../services/cloudClient'

const empty: VaultEntry = { id: '', name: '', mask: '', username: '', notes: '', host_or_scope: '', category: 'generic' }
const presets: Record<string, string> = {
  github_pat: 'GitHub', notion_token: 'Notion', linear_token: 'Linear', AMAP_MAPS_API_KEY: '高德地图',
  TAVILY_API_KEY: 'Tavily 搜索', BOCHA_API_KEY: '博查搜索',
  FEISHU_WEBHOOK: '飞书推送', DINGTALK_WEBHOOK: '钉钉推送', WECOM_WEBHOOK: '企业微信推送', BARK_URL: 'Bark 推送',
}
const input = 'w-full rounded-xl bg-white px-2.5 py-2 text-[13px] text-black'
const heading = 'flex items-center gap-1.5 text-[13.5px] font-semibold'

export function VaultPanel() {
  const [rows, setRows] = useState<VaultEntry[] | null>(null)
  const [draft, setDraft] = useState<VaultEntry | null>(null)
  const [secret, setSecret] = useState('')
  const [checks, setChecks] = useState<Record<string, DiagnosticCheck>>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const push = draft && /(_WEBHOOK|BARK_URL)$/.test(draft.name)
  const reset = () => { setDraft(null); setSecret(''); setError('') }
  async function run(action: () => Promise<void>) {
    setBusy(true)
    setError('')
    try { await action() } catch { setError('操作失败，请检查连接、凭证名称和输入内容') }
    finally { setBusy(false) }
  }
  return (
    <fieldset disabled={busy} className="min-w-0 space-y-3 border-t border-black/[0.08] pt-3 text-[12px]">
      <div className="flex items-center justify-between">
        <button type="button" aria-expanded={!!rows} className={heading} onClick={() => {
          reset()
          if (rows) setRows(null)
          else void run(async () => setRows((await cloudClient.vaultEntries()).entries))
        }}>
          <ShieldCheck size={15} className="text-[#34C759]" />安全密码箱（Vault）
          <ChevronDown size={14} className={rows ? 'rotate-180' : ''} />
        </button>
        {rows && !draft && <button type="button" onClick={() => setDraft({ ...empty, category: 'website' })}>添加密码</button>}
      </div>
      {rows && !draft && <div className="space-y-2">
        {rows.map(row => <button type="button" key={row.id} onClick={() => setDraft(row)}
          className="flex w-full items-center justify-between gap-2 rounded-xl bg-[#F2F2F7] p-2.5 text-left">
          <div className="min-w-0 flex-1">
            <div className="truncate font-medium text-black">{presets[row.name] || row.name}</div>
            {(row.username || row.host_or_scope) && (
              <div className="truncate text-[11px] text-black/48">
                {[row.username, row.host_or_scope].filter(Boolean).join(' · ')}
              </div>
            )}
          </div>
          <span className="shrink-0 font-mono text-[11px] text-black/45">{row.mask}</span>
        </button>)}
        <p className="text-black/55">密码加密保存在电脑端密码箱，任何地方都不展示明文。保存网站登录后，Bot 遇登录页可直接盲填，无需在聊天里发密码。</p>
      </div>}
      {draft && <div className="space-y-2 rounded-xl bg-[#F2F2F7] p-2.5">
        <select aria-label="凭证用途" className={input} value={presets[draft.name] ? draft.name : (draft.category === 'website' ? '__website__' : '')}
          onChange={e => {
            setSecret('')
            if (e.target.value === '__website__') {
              setDraft({ ...draft, name: draft.id ? draft.name : '', category: 'website' })
            } else {
              setDraft({ ...draft, name: e.target.value, category: e.target.value ? 'mcp_secret' : 'generic' })
            }
          }}>
          <option value="__website__">网站登录密码（支持 AI 盲填）</option>
          <option value="">其他自定义凭证 / 密钥</option>
          {Object.entries(presets).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select>
        <input className={input} autoComplete="off" placeholder={draft.category === 'website' ? '网站名称（如：QQ邮箱、GitHub）' : '凭证名称'} maxLength={100} value={draft.name}
          onChange={e => setDraft({ ...draft, name: e.target.value })} />
        {push && <p className="text-black/55">保存后，手机离线时将向此 HTTPS 地址发送高优先级通知标题及摘要。</p>}
        <input className={input} placeholder={draft.category === 'website' ? '账号 / 邮箱 / 手机号' : '账号（选填）'} value={draft.username}
          onChange={e => setDraft({ ...draft, username: e.target.value })} />
        <input type="password" autoComplete="new-password" className={input} value={secret}
          placeholder={draft.id ? '密码（留空保留原密码，不可回显）' : push ? '完整 HTTPS 推送地址' : '密码或密钥（加密存储，谁也看不见）'}
          onChange={e => setSecret(e.target.value)} />
        <input className={input} placeholder={draft.category === 'website' ? '适用网站域名（如：mail.qq.com，防误填）' : '适用网站或范围（选填）'} value={draft.host_or_scope}
          onChange={e => setDraft({ ...draft, host_or_scope: e.target.value })} />
        <input className={input} placeholder="备注（请勿填写密码）" value={draft.notes}
          onChange={e => setDraft({ ...draft, notes: e.target.value })} />
        <div className="flex items-center justify-end gap-3">
          {draft.id && <button type="button" className="mr-auto text-red-500" onClick={() => {
            if (window.confirm('删除该凭证？依赖它的服务将无法使用。')) void run(async () => {
              await cloudClient.deleteVaultEntry(draft.id)
              setRows((rows || []).filter(r => r.id !== draft.id))
              reset()
            })
          }}>删除凭证</button>}
          <button type="button" onClick={reset}>取消</button>
          <button type="button" className="rounded-full bg-black px-4 py-2 text-white disabled:opacity-40"
            disabled={!draft.name.trim() || (!draft.id && !secret.trim()) || !!(push && secret && !secret.startsWith('https://'))}
            onClick={() => void run(async () => {
              const { entry } = await cloudClient.saveVaultEntry(draft, secret)
              setRows([entry, ...(rows || []).filter(r => r.id !== entry.id)])
              reset()
            })}>保存凭证</button>
        </div>
      </div>}
      <div className="flex items-center justify-between">
        <span className={heading}><Stethoscope size={15} />系统自检</span>
        <button type="button" onClick={() => void run(async () => setChecks((await cloudClient.diagnostics()).checks))}>
          {busy ? '处理中…' : '运行自检'}
        </button>
      </div>
      {checks && <div className="space-y-1.5 rounded-xl bg-[#F2F2F7] p-2.5">
        {Object.entries(checks).map(([name, check]) => <div key={name} className="flex gap-2">
          <span className={check.ok ? 'text-green-700' : 'text-orange-700'}>{name.toUpperCase()}</span>
          <span className="min-w-0 flex-1 break-words text-black/65">{check.detail}</span>
          <span className="text-black/45">{check.latency_ms} ms</span>
        </div>)}
        <button type="button" onClick={() => setChecks(undefined)}>收起结果</button>
      </div>}
      {error && <p role="alert" className="text-red-500">{error}</p>}
    </fieldset>
  )
}
