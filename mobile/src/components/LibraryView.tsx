import React, { useEffect, useState } from 'react'
import {
  ArrowLeft,
  Folder,
  Trash2,
  Code2,
  Download,
  FileSpreadsheet,
  FileText,
  Image as ImageIcon,
  MessageSquare,
  X,
} from 'lucide-react'
import { cloudClient, type FilePreview, type WorkspaceEntry } from '../services/cloudClient'
import { unifiedBridge } from '../services/bridge'
import type { Bot, LibraryFile, ProjectItem } from '../types'
import { luminousTintStyle, triggerHaptic } from '../utils/appleMotion'
import { BotAvatar } from './BotAvatar'
import { CloudImage } from './CloudImage'

interface LibraryViewProps {
  fromProject?: boolean
  initialFile?: LibraryFile
  loadVersions: (id: string) => Promise<LibraryFile[]>
  files: LibraryFile[]
  bots: Bot[]
  onBack: () => void
  projects: ProjectItem[]
  connected: boolean
  onContinue: (file: LibraryFile) => void
  onRefresh: () => Promise<void>
}

const FILTERS: { id: 'all' | LibraryFile['kind']; label: string }[] = [
  { id: 'all', label: '全部' },
  { id: 'image', label: '图片' },
  { id: 'spreadsheet', label: '表格' },
  { id: 'pdf', label: 'PDF' },
  { id: 'code', label: '脚本' },
  { id: 'doc', label: '文档' },
]

export const LibraryView: React.FC<LibraryViewProps> = ({
  files,
  initialFile, loadVersions,
  fromProject,
  bots,
  onBack,
  projects, connected, onContinue, onRefresh,
}) => {
  const [filter, setFilter] = useState<'all' | LibraryFile['kind']>('all')
  const [selected, setSelected] = useState<LibraryFile | null>(initialFile ?? null)

  const [versions, setVersions] = useState<LibraryFile[]>([])
  useEffect(() => {
    let stale = false
    setVersions([])
    if (selected && connected) void loadVersions(selected.id).then(items => {
      if (!stale) setVersions(items)
    }).catch(() => {})
    return () => { stale = true }
  }, [selected?.seriesId || selected?.id, connected])

  const closePreview = () => fromProject ? onBack() : setSelected(null)
  const [preview, setPreview] = useState<FilePreview>()
  const [directory, setDirectory] = useState<string | null>(null)
  const [entries, setEntries] = useState<WorkspaceEntry[]>([])
  const [removing, setRemoving] = useState(false)

  useEffect(() => {
    setRemoving(false)
    setPreview(undefined)
    if (!selected || selected.kind === 'image') return
    let stale = false
    void cloudClient.preview(selected.id).then((data) => {
      if (!stale) setPreview(data)
    }).catch(() => {
      if (!stale) setPreview({ type: 'file', text: '无法预览，请下载原文件' })
    })
    return () => { stale = true }
  }, [selected?.id])

  const browse = async (path: string) => {
    try {
      setEntries((await cloudClient.workspace(path)).files)
      setDirectory(path)
    } catch { window.alert('读取工作区失败') }
  }

  const update = async (fields: { name?: string; project_id?: string | null }) => {
    if (!selected) return
    try {
      const { artifact } = await cloudClient.patchArtifact(selected.id, fields)
      setSelected({ ...selected, title: artifact.name, projectId: artifact.project_id })
      await onRefresh()
    } catch { window.alert('修改文件信息失败') }
  }

  const filtered =
    filter === 'all' ? files : files.filter((f) => f.kind === filter)

  const renderIcon = (kind: LibraryFile['kind'], size = 20) => {
    switch (kind) {
      case 'image':
        return <ImageIcon size={size} strokeWidth={1.85} />
      case 'spreadsheet':
        return <FileSpreadsheet size={size} strokeWidth={1.85} />
      case 'code':
        return <Code2 size={size} strokeWidth={1.85} />
      default:
        return <FileText size={size} strokeWidth={1.85} />
    }
  }

  return (
    <div className="animate-slide-right relative flex h-full w-full flex-col bg-[#F2F2F7]">
      {/* Liquid Glass Top Bar */}
      <div className="safe-top-pad flex items-center justify-between px-4 pb-2">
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
          照片库与成果
        </h1>
        <button disabled={!connected} aria-label="工作区" onClick={() => void browse('')}
          className="liquid-glass apple-press flex h-[44px] w-[44px] items-center justify-center rounded-full">
          <Folder size={18} />
        </button>
      </div>

      {/* Apple Filter Pills */}
      <div className="no-scrollbar flex gap-2 overflow-x-auto px-4 py-2.5">
        {FILTERS.map((f) => (
          <button
            key={f.id}
            type="button"
            onClick={() => {
              triggerHaptic(5)
              setFilter(f.id)
            }}
            className={`apple-press shrink-0 rounded-full px-3.5 py-1.5 text-[13px] font-semibold transition-colors ${
              filter === f.id
                ? 'bg-black text-white shadow-xs'
                : 'bg-white text-black/62 shadow-[0_0_0_0.5px_rgba(0,0,0,0.06)]'
            }`}
          >
            {f.label}
          </button>
        ))}
      </div>

      {/* Crisp Apple Files-style Artifact Grid (NO loud plastic gradients) */}
      <div className="no-scrollbar flex-1 overflow-y-auto px-4 pt-1 pb-8">
        <div className="grid grid-cols-2 gap-3">
          {filtered.map((item) => {
            const bot = bots.find((b) => b.id === item.botId)
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => {
                  triggerHaptic(6)
                  setSelected(item)
                }}
                className="apple-card apple-press flex flex-col justify-between rounded-[22px] p-3.5 text-left"
              >
                <div>
                  <div className="flex items-center justify-between">
                    <div
                      className="flex h-10 w-10 items-center justify-center rounded-[14px]"
                      style={{
                        backgroundColor: `${item.accent}14`,
                        color: item.accent,
                      }}
                    >
                      {renderIcon(item.kind, 20)}
                    </div>
                    <span className="rounded-full bg-[#F2F2F7] px-2.5 py-0.5 text-[11px] font-medium text-black/55">
                      {item.tag}
                    </span>
                  </div>

                  <div className="apple-headline mt-3 truncate text-[14px] font-semibold text-black">
                    {item.title}
                  </div>
                  <p className="mt-1 line-clamp-2 text-[12px] leading-[1.45] text-black/55">
                    {item.excerpt}
                  </p>
                </div>

                <div className="mt-3 flex items-center justify-between border-t border-black/[0.06] pt-2.5 text-[11.5px] text-black/45">
                  <span className="flex items-center gap-1.5 truncate">
                    {bot && (
                      <BotAvatar
                        shape={bot.shape}
                        color={bot.color}
                        size={16}
                        animate={false}
                      />
                    )}
                    <span className="truncate">{bot?.name}</span>
                  </span>
                  <span className="tabular-nums shrink-0">{item.size}</span>
                </div>
              </button>
            )
          })}
        </div>
      </div>

      {directory !== null && (
        <div className="absolute inset-0 z-50 flex items-end bg-black/30 backdrop-blur-[3px]" onClick={() => setDirectory(null)}>
          <div className="animate-slide-up max-h-[80%] w-full space-y-2 overflow-y-auto rounded-t-[30px] bg-white p-5 pb-8"
            onClick={(e) => e.stopPropagation()}>
            <div className="flex items-center justify-between gap-2 font-semibold">
              <button disabled={!directory} aria-label="上级目录" onClick={() => void browse(directory.split('/').slice(0, -1).join('/'))}>
                <ArrowLeft size={18} />
              </button>
              <span className="truncate">{directory || '工作区'}</span>
              <button onClick={() => setDirectory(null)}><X size={18} /></button>
            </div>
            {entries.map((entry) => <button key={entry.rel_path} disabled={entry.registered}
              className="flex w-full items-center gap-2 rounded-xl bg-[#F2F2F7] p-3 text-left text-[13px] disabled:opacity-50"
              onClick={async () => {
                if (entry.is_dir) return browse(entry.rel_path)
                try {
                  await cloudClient.registerFile(entry.rel_path)
                  await onRefresh()
                  await browse(directory)
                } catch { window.alert('文件登记失败') }
              }}>
              {entry.is_dir ? <Folder size={16} /> : <FileText size={16} />}
              <span className="flex-1 truncate">{entry.name}</span>
              {!entry.is_dir && (entry.registered ? '已登记' : '登记到照片库')}
            </button>)}
          </div>
        </div>
      )}

      {/* Preview Sheet */}
      {selected && (
        <div
          className="animate-fade-in absolute inset-0 z-50 flex items-end bg-black/32 backdrop-blur-[3px]"
          onClick={closePreview}
        >
          <div
            className="animate-slide-up max-h-[90%] w-full overflow-y-auto rounded-t-[30px] bg-white p-5 pb-8 shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="mx-auto -mt-2 mb-3 h-[4.5px] w-9 rounded-full bg-black/20" />
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-start gap-3">
                <div
                  className="flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl"
                  style={{
                    backgroundColor: `${selected.accent}14`,
                    color: selected.accent,
                  }}
                >
                  {renderIcon(selected.kind, 22)}
                </div>
                <div>
                  <span className="tabular-nums rounded-full bg-[#F2F2F7] px-2.5 py-0.5 text-[11.5px] font-semibold text-black/55">
                    {selected.tag} · {selected.size}
                  </span>
                  <button className="apple-headline mt-1.5 block break-all text-left text-[16.5px] font-semibold text-black"
                    aria-label="重命名文件" onClick={() => {
                      const name = window.prompt('重命名文件', selected.title)?.trim()
                      if (name && name !== selected.title) void update({ name })
                    }}>{selected.title}</button>
                  <div className="mt-0.5 text-[12.5px] text-black/45">
                    生成于 {selected.createdAt}
                  </div>
                </div>
              </div>
              <button
                type="button"
                aria-label="关闭预览"
                onClick={closePreview}
                className="apple-press flex h-8 w-8 items-center justify-center rounded-full bg-black/[0.07] text-black/65"
              >
                <X size={15} />
              </button>
            </div>

            {versions.length > 1 && <div className="mt-3 flex gap-2 overflow-x-auto">
              {versions.map(v => <button key={v.id} aria-pressed={selected.id === v.id} onClick={() => setSelected(v)}
                className={'shrink-0 rounded-full px-3 py-1.5 text-xs ' + (selected.id === v.id ? 'bg-black text-white' : 'bg-black/5')}>
                v{v.version} {v.version === versions[0].version ? '最新' : v.version === (selected.version || 1) - 1 ? '上一版' : ''}
              </button>)}
            </div>}
            {selected.kind === 'image' && selected.downloadUrl ? (
              <div className="mt-4 overflow-hidden rounded-2xl bg-[#F2F2F7] p-2">
                <CloudImage
                  src={selected.downloadUrl}
                  alt={selected.title}
                  className="max-h-[260px] w-full rounded-xl object-contain"
                />
              </div>
            ) : (
              <div className="mt-4 max-h-[32vh] overflow-auto rounded-2xl bg-[#F2F2F7] p-3 text-[14px] leading-[1.6] text-black/80">
                {preview?.rows ? <>
                  {preview.sheets && <p className="mb-2 text-[12px] font-semibold">{preview.sheets[0]}</p>}
                  <table className="w-full whitespace-nowrap text-left text-[13px]">
                    <tbody>{preview.rows.map((row, i) => (
                      <tr key={i} className="border-b border-black/10 first:font-semibold">
                        {row.map((cell, j) => <td key={j} className="px-2 py-1">{cell}</td>)}
                      </tr>
                    ))}</tbody>
                  </table>
                </> : <div className="whitespace-pre-wrap break-words">{preview?.text || selected.excerpt}</div>}
              </div>
            )}

            <div className="mt-3 flex items-center gap-3 text-[13px]">
              <select aria-label="归档到项目" value={selected.projectId || ''}
                onChange={(e) => void update({ project_id: e.target.value || null })}
                className="min-w-0 flex-1 rounded-xl bg-[#F2F2F7] px-3 py-2">
                <option value="">{selected.projectId ? '移出项目' : '归档到项目'}</option>
                {projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
              </select>
              {selected.kind === 'image' && selected.downloadUrl && (
                <button className="font-semibold" onClick={async () => {
                  const result = await unifiedBridge.saveImageToGallery(selected.downloadUrl!, selected.title, cloudClient.getToken())
                  window.alert(result.ok ? '已保存' : result.error || '保存失败')
                }}>保存到相册</button>
              )}
              <button aria-label="删除文件" className="p-1 text-[#FF3B30]" onClick={() => setRemoving(!removing)}>
                <Trash2 size={17} />
              </button>
            </div>
            {removing && <div className="mt-3 flex justify-around text-[13px] text-[#FF3B30]">
              {[false, true].map((remove) => <button key={String(remove)} onClick={async () => {
                if (remove && !window.confirm('永久删除工作区原文件？此操作无法撤销。')) return
                try {
                  await cloudClient.deleteArtifact(selected.id, remove)
                  await onRefresh()
                  closePreview()
                } catch { window.alert('删除失败，请检查是否仍有其他资料引用该文件') }
              }}>{remove ? '同时删除原文件' : '仅移除记录'}</button>)}
            </div>}

            <div className="mt-4 flex gap-2.5">
              {selected.downloadUrl && (
                <button
                  type="button"
                  onClick={() => void unifiedBridge.downloadAndOpenFile(selected.downloadUrl!, selected.title,
                    selected.mimeType || 'application/octet-stream', cloudClient.getToken())
                    .catch(() => window.alert('下载或打开失败，请检查连接及文件类型'))}
                  className="apple-press flex min-h-[50px] flex-1 items-center justify-center gap-2 rounded-full bg-[#0071EC] text-[15px] font-semibold text-white"
                >
                  <Download size={17} />
                  <span>下载原文件</span>
                </button>
              )}
              <button
                type="button"
                onClick={() => {
                  triggerHaptic(8)
                  onContinue(selected)
                }}
                className="apple-press flex min-h-[50px] flex-1 items-center justify-center gap-2 rounded-full text-[15px] font-semibold text-white"
                style={luminousTintStyle('#18181B')}
              >
                <MessageSquare size={17} />
                <span>继续修改</span>
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
