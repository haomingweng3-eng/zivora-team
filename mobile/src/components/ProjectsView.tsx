import React, { useEffect, useState } from 'react'
import { cloudClient, type CloudArtifact, type ProjectDetail, type WorkspaceEntry } from '../services/cloudClient'
import { ArrowLeft, ChevronRight, FileText, Folder, Sparkles, Plus, X, Upload, Trash2 } from 'lucide-react'
import type { Bot, ProjectItem } from '../types'
import { triggerHaptic } from '../utils/appleMotion'
import { BotAvatar } from './BotAvatar'

interface ProjectsViewProps {
  projects: ProjectItem[]
  bots: Bot[]
  onBack: () => void
  connected: boolean
  initialId?: string
  onRefresh: () => Promise<void>
  onDelete: () => Promise<void>
  onThread: (projectId: string, botId: string, existingId?: string) => Promise<void>
  onFile: (file: CloudArtifact, projectId: string) => void
}

export const ProjectsView: React.FC<ProjectsViewProps> = ({
  projects,
  bots,
  onBack,
  connected, initialId, onRefresh, onDelete, onThread, onFile,
}) => {
  const [draft, setDraft] = useState<ProjectItem | null>(() => projects.find((p) => p.id === initialId) || null)
  const [detail, setDetail] = useState<ProjectDetail>()
  const [busy, setBusy] = useState(false)
  const [botId, setBotId] = useState('')
  const id = draft?.id
  const field = 'w-full rounded-2xl bg-[#F2F2F7] px-3 py-2 text-[14px] outline-none'

  useEffect(() => {
    setDetail(undefined)
    if (!id) return
    let stale = false
    void cloudClient.project(id).then((value) => {
      if (!stale) setDetail(value)
    }).catch(() => { if (!stale) window.alert('读取项目失败') })
    return () => { stale = true }
  }, [id])

  const act = async (action: () => Promise<void>) => {
    if (busy) return
    setBusy(true)
    try { await action() } catch { window.alert('操作失败，请检查云端连接及项目设置') }
    finally { setBusy(false) }
  }

  const save = async () => {
    if (!draft?.name.trim()) throw new Error('请填写项目名称')
    const { project } = await cloudClient.saveProject(draft.id, {
      name: draft.name.trim(), description: draft.description, color: draft.color,
      bot_ids: draft.botIds, pinned_memory_md: draft.memoryNote,
    })
    setDraft({ ...draft, id: project.id })
    await onRefresh()
    return project.id
  }

  const addFile = (file: File | WorkspaceEntry) => act(async () => {
    if (!id) return
    if ('rel_path' in file) await cloudClient.registerFile(file.rel_path, id)
    else await cloudClient.uploadFile(file, undefined, draft?.botIds[0], id)
    setDetail(await cloudClient.project(id))
    await onRefresh()
  })
  const flatten = (files: WorkspaceEntry[]): WorkspaceEntry[] =>
    files.flatMap((f) => f.is_dir ? flatten(f.children || []) : f.registered ? [] : [f])
  const chosen = draft?.botIds.includes(botId) ? botId : draft?.botIds[0]

  return (
    <div className="animate-slide-right relative flex h-full w-full flex-col bg-[#F2F2F7]">
      {/* Liquid Glass Top Bar */}
      <div className="safe-top-pad flex items-center justify-between px-4 pb-3">
        <button
          type="button"
          onClick={() => {
            triggerHaptic(6)
            onBack()
          }}
          aria-label="返回"
          className="liquid-glass apple-press flex h-[44px] w-[44px] items-center justify-center rounded-full text-black/85"
        >
          <ArrowLeft size={19} strokeWidth={2} />
        </button>
        <h1 className="apple-headline text-[17px] font-semibold text-black">
          项目
        </h1>
        <button type="button" aria-label="新建项目" disabled={!connected}
          className="liquid-glass apple-press flex h-[44px] w-[44px] items-center justify-center rounded-full"
          onClick={() => {
            setBotId('')
            setDraft({ id: '', name: '', description: '', color: '#007AFF', memoryNote: '',
              botIds: [bots[0]?.id || 'bot-guide'], updatedAt: '', fileCount: 0 })
          }}>
          <Plus size={19} />
        </button>
      </div>

      <div className="px-5 pb-3 text-[13px] leading-[1.45] text-black/48">
        {connected ? '文件、行程、资料与决定会按事项沉淀下来，隔天续办直接接上。' : '连接云端电脑后管理项目。'}
      </div>

      <div className="no-scrollbar flex-1 space-y-3 overflow-y-auto px-4 pb-8">
        {projects.map((proj) => {
          const linkedBots = bots.filter((b) => proj.botIds.includes(b.id))
          return (
            <button
              key={proj.id}
              type="button"
              onClick={() => {
                triggerHaptic(6)
                setBotId('')
                setDraft(proj)
              }}
              className="apple-card apple-press block w-full rounded-[22px] p-4 text-left"
            >
              <div className="flex items-start justify-between gap-2">
                <div className="flex items-center gap-3">
                  <div
                    className="flex h-11 w-11 items-center justify-center rounded-[14px]"
                    style={{
                      backgroundColor: `${proj.color}14`,
                      color: proj.color,
                    }}
                  >
                    <Folder size={21} strokeWidth={1.9} />
                  </div>
                  <div>
                    <div className="apple-headline text-[16px] font-semibold text-black">
                      {proj.name}
                    </div>
                    <div className="tabular-nums mt-0.5 flex items-center gap-2 text-[12px] text-black/45">
                      <span className="flex items-center gap-1">
                        <FileText size={12} />
                        {proj.fileCount} 份资料
                      </span>
                      <span>·</span>
                      <span>更新于 {proj.updatedAt}</span>
                    </div>
                  </div>
                </div>
                <ChevronRight size={17} className="mt-1.5 text-black/25" />
              </div>

              <p className="mt-3 text-[13.5px] leading-[1.52] text-black/62">
                {proj.description}
              </p>

              <div className="mt-3 flex items-center gap-2 rounded-xl bg-[#F2F2F7] px-3 py-2 text-[12.5px] text-black/68">
                <Sparkles size={13} className="shrink-0 text-black/40" />
                <span className="truncate">{proj.memoryNote || '添加项目备忘'}</span>
              </div>

              <div className="mt-3 flex items-center gap-2">
                {linkedBots.map((b) => (
                  <span
                    key={b.id}
                    className="inline-flex items-center gap-1.5 rounded-full bg-[#F2F2F7] py-1 pr-2.5 pl-1.5 text-[12px] font-medium text-black/75"
                  >
                    <BotAvatar
                      shape={b.shape}
                      color={b.color}
                      size={18}
                      animate={false}
                    />
                    {b.name}
                  </span>
                ))}
              </div>
            </button>
          )
        })}
      </div>

      {draft && (
        <div className="animate-fade-in absolute inset-0 z-50 flex items-end bg-black/30 backdrop-blur-[3px]"
          onClick={() => setDraft(null)}>
          <div className="animate-slide-up max-h-[90%] w-full space-y-3 overflow-y-auto rounded-t-[30px] bg-white p-5 pb-8"
            onClick={(e) => e.stopPropagation()}>
            <div className="flex items-center justify-between">
              <span className="apple-headline font-semibold">{id ? '项目详情' : '新建项目'}</span>
              <button aria-label="关闭" className="rounded-full bg-black/5 p-2" onClick={() => setDraft(null)}><X size={16} /></button>
            </div>
            <div className="flex items-center gap-2">
              <input className={field} placeholder="项目名称" value={draft.name}
                onChange={(e) => setDraft({ ...draft, name: e.target.value })} />
              <input type="color" aria-label="颜色" value={draft.color}
                onChange={(e) => setDraft({ ...draft, color: e.target.value })} />
            </div>
            <input className={field} placeholder="项目描述" value={draft.description}
              onChange={(e) => setDraft({ ...draft, description: e.target.value })} />
            <textarea className={field} placeholder="项目备忘与长期约定" rows={3} value={draft.memoryNote}
              onChange={(e) => setDraft({ ...draft, memoryNote: e.target.value })} />
            <div className="text-[13px] font-semibold text-black/50">关联机器人</div>
            <div className="flex flex-wrap gap-2">
              {bots.map((b) => {
                const linked = draft.botIds.includes(b.id)
                return <button key={b.id} aria-pressed={linked}
                  className={'rounded-full px-3 py-1.5 text-[13px] ' + (linked ? 'bg-black text-white' : 'bg-[#F2F2F7]')}
                  onClick={() => setDraft({ ...draft, botIds: linked
                    ? draft.botIds.filter((bid) => bid !== b.id) : [...draft.botIds, b.id] })}>{b.name}</button>
              })}
            </div>
            <div className="flex items-center gap-3">
              <button className="apple-press flex-1 rounded-full bg-black py-3 text-[14px] font-semibold text-white disabled:opacity-40"
                disabled={busy || !draft.name.trim()} onClick={() => void act(async () => {
                  await save()
                  if (id) setDraft(null)
                })}>{id ? '保存修改' : '创建项目'}</button>
              {id && <button aria-label="删除项目" className="p-2 text-[#FF3B30]" onClick={() => {
                if (window.confirm('删除项目？原文件和对话会保留。')) void act(async () => {
                  await cloudClient.deleteProject(id)
                  setDraft(null)
                  await onDelete()
                })
              }}><Trash2 size={18} /></button>}
            </div>
            {id && <>
              <div className="flex items-center justify-between text-[13px] font-semibold text-black/55">
                项目资料
                <label className="flex cursor-pointer items-center gap-1 text-black">
                  <Upload size={15} /> 上传文件
                  <input type="file" hidden onChange={(e) => {
                    const file = e.target.files?.[0]
                    if (file) void addFile(file)
                    e.target.value = ''
                  }} />
                </label>
              </div>
              {detail?.artifacts.map((a) => <button key={a.id} className="flex w-full items-center gap-2 text-left text-[14px]"
                onClick={() => void act(async () => {
                  if (draft !== projects.find((p) => p.id === id)) await save()
                  onFile(a, id)
                })}><FileText size={15} /><span className="flex-1 truncate">{a.name}</span><ChevronRight size={15} /></button>)}
              {flatten(detail?.files || []).map((f) => <button key={f.rel_path} className={field + ' truncate text-left'}
                onClick={() => void addFile(f)}>登记 · {f.name}</button>)}
              <div className="text-[13px] font-semibold text-black/50">项目对话</div>
              {detail?.threads.map((t) => <button key={t.id} className={field + ' text-left'}
                onClick={() => void act(async () => { await save(); await onThread(id, t.bot_id, t.id) })}>{t.title}</button>)}
              {chosen && <div className="flex gap-2">
                <select aria-label="对话机器人" className="max-w-[35%] rounded-xl bg-[#F2F2F7] px-2 text-[13px]"
                  value={chosen} onChange={(e) => setBotId(e.target.value)}>
                  {bots.filter((b) => draft.botIds.includes(b.id)).map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
                </select>
                <button className="flex-1 rounded-full bg-black py-3 text-[13px] font-semibold text-white"
                  onClick={() => void act(async () => { await save(); await onThread(id, chosen) })}>在该项目下继续对话</button>
              </div>}
            </>}
          </div>
        </div>
      )}
    </div>
  )
}
