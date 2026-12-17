import { TrialCard } from './WorkflowCards'
import { useEffect, useRef, useState } from 'react'
import { BookOpen, ChevronDown, Plus } from 'lucide-react'
import { cloudClient, type CloudSkill } from '../services/cloudClient'
import type { Bot } from '../types'

const blank: CloudSkill = {
  id: '', name: '', description: '', trigger_hints: '', steps_md: '',
  enabled: true, use_count: 0, bot_ids: [], requires_approval: false,
}
const field = 'w-full rounded-xl bg-white px-2.5 py-2 text-[13px] text-black'

export function SkillsPanel({ bots, skillId }: { bots: Bot[]; skillId?: string }) {
  const [skills, setSkills] = useState<CloudSkill[]>([])
  const [open, setOpen] = useState(!!skillId)
  const [draft, setDraft] = useState<CloudSkill | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const panel = useRef<HTMLDivElement>(null)

  useEffect(() => {
    let active = true
    cloudClient.skills().then(({ skills }) => {
      if (!active) return
      setSkills(skills)
      if (skillId) {
        setOpen(true)
        setDraft(skills.find(s => s.id === skillId) ?? null)
        requestAnimationFrame(() => panel.current?.scrollIntoView({ block: 'start' }))
      }
    }).catch(() => { if (active) setError('技能库加载失败，请检查云端连接') })
    return () => { active = false }
  }, [skillId])

  async function commit(remove = false) {
    if (!draft || busy) return
    if (remove && !window.confirm('删除技能「' + draft.name + '」及对应的 Markdown 文件？')) return
    setBusy(true)
    setError('')
    try {
      if (remove) {
        await cloudClient.deleteSkill(draft.id)
        setSkills(rows => rows.filter(s => s.id !== draft.id))
      } else {
        const { skill } = await cloudClient.saveSkill(draft)
        setSkills(rows => [skill, ...rows.filter(s => s.id !== skill.id)])
      }
      setDraft(null)
    } catch (e) {
      setError(e instanceof Error ? e.message : '操作失败，请重试')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div ref={panel} className="scroll-mt-16 space-y-2 border-t border-black/[0.08] pt-3 text-[12px]">
      <div className="flex items-center justify-between">
        <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}
          className="flex items-center gap-1.5 text-[13.5px] font-semibold">
          <BookOpen size={15} className="text-[#8E44FF]" />技能库（{skills.length} 项）
          <ChevronDown size={14} className={open ? 'rotate-180' : ''} />
        </button>
        {!draft && <button type="button" className="p-1" aria-label="新建技能"
          onClick={() => { setOpen(true); setDraft(blank); setError('') }}><Plus size={16} /></button>}
      </div>
      {open && !draft && (skills.length ? skills.map(skill => (
        <button type="button" key={skill.id} onClick={() => setDraft(skill)}
          className="flex w-full items-center justify-between gap-2 rounded-xl bg-[#F2F2F7] p-2.5 text-left">
          <span className="truncate font-medium">{skill.name}</span>
          <span className="shrink-0 text-black/50">{skill.status === 'draft' ? '草稿 · v' + skill.version : skill.enabled ? '使用 ' + skill.use_count + ' 次' : '已停用'}</span>
        </button>
      )) : <p className="text-black/50">可在接管浏览器时录制技能，或点右侧加号手动添加。</p>)}
      {open && draft && (
        <fieldset disabled={busy} className="min-w-0 space-y-2 rounded-xl bg-[#F2F2F7] p-2.5">
          <input className={field} placeholder="技能名称" maxLength={80} value={draft.name}
            onChange={e => setDraft({ ...draft, name: e.target.value })} />
          <input className={field} placeholder="用途说明" maxLength={1000} value={draft.description}
            onChange={e => setDraft({ ...draft, description: e.target.value })} />
          <input className={field} placeholder="触发条件" maxLength={1000} value={draft.trigger_hints}
            onChange={e => setDraft({ ...draft, trigger_hints: e.target.value })} />
          {draft.status === 'draft' && <div className="text-xs text-black/55">草稿 v{draft.version} · 保存会重置试跑结果</div>}
          <input className={field} placeholder="所需参数提示" value={draft.parameters_hint || ''}
            onChange={e => setDraft({ ...draft, parameters_hint: e.target.value })} />
          <textarea className={field} rows={5} placeholder="执行步骤（Markdown）" maxLength={50000}
            value={draft.steps_md} onChange={e => setDraft({ ...draft, steps_md: e.target.value })} />
          <div className="text-black/55">适用机器人（不选表示全部）</div>
          <div className="flex flex-wrap gap-1">
            {bots.map(bot => {
              const selected = draft.bot_ids.includes(bot.id)
              return <button key={bot.id} type="button" aria-pressed={selected}
                className={'rounded-full px-2.5 py-1 ' + (selected ? 'bg-black text-white' : 'bg-white')}
                onClick={() => setDraft({ ...draft, bot_ids: selected
                  ? draft.bot_ids.filter(id => id !== bot.id) : [...draft.bot_ids, bot.id] })}>{bot.name}</button>
            })}
          </div>
          <div className="flex gap-4">
            {draft.status !== "draft" && <label><input type="checkbox" checked={draft.enabled}
              onChange={e => setDraft({ ...draft, enabled: e.target.checked })} /> 启用</label>}
            <label><input type="checkbox" checked={draft.requires_approval}
              onChange={e => setDraft({ ...draft, requires_approval: e.target.checked })} /> 使用前确认</label>
          </div>
          {draft.status === 'draft' && draft.version && <TrialCard skill={{ ...draft, version: draft.version, parameters_hint: draft.parameters_hint || '' }}
            botId={draft.bot_ids[0] || 'bot-guide'} onActive={() => { setDraft(null); void cloudClient.skills().then(r => setSkills(r.skills)) }} />}
          <div className="flex items-center justify-end gap-3">
            {draft.id && <button type="button" onClick={() => void commit(true)} className="mr-auto text-red-500">删除技能</button>}
            <button type="button" onClick={() => { setDraft(null); setError('') }}>取消</button>
            <button type="button" disabled={!draft.name.trim() || !draft.steps_md.trim()}
              className="rounded-full bg-black px-4 py-2 text-white disabled:opacity-40"
              onClick={() => void commit()}>保存技能</button>
          </div>
        </fieldset>
      )}
      {error && <p role="alert" className="break-words text-red-500">{error}</p>}
    </div>
  )
}
