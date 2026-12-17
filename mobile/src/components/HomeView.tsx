import { cloudClient, type CloudProfile, type SearchHit, type SearchResults } from '../services/cloudClient'
import React, { useEffect, useMemo, useState } from 'react'
import {
  Archive, Smartphone,
  ChevronDown,
  ChevronRight,
  ChevronsRight,
  ChevronUp,
  Folder,
  History,
  MoreVertical,
  Plus,
  Search,
  Settings,
  SquarePen,
  X,
} from 'lucide-react'
import type { Bot, QuickConversation } from '../types'
import { triggerHaptic } from '../utils/appleMotion'
import { BotAvatar } from './BotAvatar'

interface HomeViewProps {
  cloudConnected: boolean
  pendingCount: number
  onPending: () => void
  onSearchHit: (hit: SearchHit) => void
  profile: CloudProfile
  bots: Bot[]
  conversations: QuickConversation[]
  activeAutomationsCount: number
  onSelectBot: (botId: string) => void
  onSelectConversation: (convId: string) => void
  onOpenAutomations: () => void
  onOpenLibrary: () => void
  onOpenProjects: () => void
  onOpenSettings: () => void
  onOpenCreateBot: () => void
  onDesk?: () => void
  onQuickCompose: () => void
  onReturnLastChat: () => void
  onDeleteConversation: (convId: string) => void
}

export const HomeView: React.FC<HomeViewProps> = ({
  profile,
  cloudConnected,
  pendingCount, onPending, onSearchHit,
  bots,
  conversations,
  activeAutomationsCount,
  onSelectBot,
  onSelectConversation,
  onOpenAutomations,
  onOpenLibrary,
  onOpenProjects,
  onOpenSettings,
  onOpenCreateBot,
  onQuickCompose, onDesk,
  onReturnLastChat,
  onDeleteConversation,
}) => {
  const [searchQuery, setSearchQuery] = useState('')
  const [showAllBots, setShowAllBots] = useState(false)
  const [convsExpanded, setConvsExpanded] = useState(true)
  const [menuConvId, setMenuConvId] = useState<string | null>(null)

  const [results, setResults] = useState<SearchResults | null>(null)
  const [searchFailed, setSearchFailed] = useState(false)
  const query = searchQuery.trim()
  useEffect(() => {
    setResults(null)
    setSearchFailed(false)
    if (!cloudConnected || !query) return
    let stale = false
    const timer = window.setTimeout(() => {
      void cloudClient.search(query).then((hits) => {
        if (!stale) setResults(hits)
      }).catch(() => {
        if (!stale) setSearchFailed(true)
      })
    }, 250)
    return () => {
      stale = true
      window.clearTimeout(timer)
    }
  }, [cloudConnected, query])

  const groups: [string, SearchHit[]][] = results ? [
    ['对话记录', results.messages],
    ['文件与产物', results.artifacts],
    ['项目与记忆', [...results.projects, ...results.memories]],
    ['自动化与技能', [...results.automations, ...results.skills]],
  ] : []

  const filteredBots = useMemo(() => {
    const q = searchQuery.trim().toLowerCase()
    if (!q) return bots
    return bots.filter(
      (b) =>
        b.name.toLowerCase().includes(q) ||
        (b.preview && b.preview.toLowerCase().includes(q)) ||
        (b.statusText && b.statusText.toLowerCase().includes(q)),
    )
  }, [bots, searchQuery])

  const filteredConvs = useMemo(() => {
    const q = searchQuery.trim().toLowerCase()
    if (!q) return conversations.filter((c) => !c.archived)
    return conversations.filter((c) => c.title.toLowerCase().includes(q))
  }, [conversations, searchQuery])

  const visibleBots =
    searchQuery.trim() || showAllBots ? filteredBots : filteredBots.slice(0, 3)

  return (
    <div
      className="relative flex h-full w-full flex-col bg-[#F2F2F7]"
      style={{
        backgroundImage:
          'radial-gradient(ellipse 90% 42% at 50% 0%, rgba(255, 255, 255, 0.72) 0%, rgba(242, 242, 247, 0) 100%)',
      }}
    >
      {/* Scrollable Body */}
      <div className="no-scrollbar safe-top-pad flex-1 overflow-y-auto px-4 pb-28">
        {/* Top User Header */}
        <div className="mb-5 flex items-center justify-between pt-0.5">
          <button
            type="button"
            onClick={() => {
              triggerHaptic(6)
              onOpenSettings()
            }}
            className="apple-press flex items-center gap-3 text-left"
          >
            <div
              className="flex h-[46px] w-[46px] items-center justify-center rounded-full border-[2px] border-white text-[14px] font-semibold tracking-tight text-white"
              style={{
                background: 'linear-gradient(180deg, #7A5D57 0%, #5D433E 100%)',
                boxShadow:
                  '0 2px 8px rgba(0, 0, 0, 0.1), 0 0 0 0.5px rgba(0, 0, 0, 0.08)',
              }}
            >
              {profile.profile_avatar_text}
            </div>
            <div>
              <div className="apple-headline text-[17px] font-semibold text-black">
                {profile.profile_name}
              </div>
              <div className="apple-caption mt-0.5 text-[13px] font-medium text-black/48">
                {profile.profile_subtitle}
              </div>
            </div>
          </button>
          {pendingCount > 0 && (
            <button
              onClick={onPending}
              className="liquid-glass-chip apple-press rounded-full px-3 py-1.5 text-[12px] font-semibold text-[#B25E00]"
            >
              待你处理 {pendingCount} 项
            </button>
          )}

          <button
            type="button"
            onClick={() => {
              triggerHaptic(6)
              onReturnLastChat()
            }}
            aria-label="返回当前对话"
            className="liquid-glass apple-press flex h-[44px] w-[44px] items-center justify-center rounded-full text-black/85"
          >
            <ChevronsRight size={20} strokeWidth={1.9} />
          </button>
        </div>

        {/* Apple Inset Grouped Quick Navigation Card */}
        <div className="apple-card mb-6 overflow-hidden rounded-[22px]">
          {onDesk&&<><button onClick={onDesk} className="apple-press-row flex min-h-[54px] w-full items-center gap-3 px-4 py-3 text-left">
            <span className="flex h-8 w-8 items-center justify-center rounded-[10px] bg-teal-50 text-teal-800"><Smartphone size={18}/></span>
            <span className="flex-1 text-[16px] font-semibold">Zivora</span>
            <span className="text-xs text-black/50">个人伙伴</span><ChevronRight size={16} className="text-black/25"/>
          </button><div className="ml-[58px] h-[0.5px] bg-black/[0.075]"/></>}
          <button
            type="button"
            onClick={() => {
              triggerHaptic(6)
              onOpenAutomations()
            }}
            className="apple-press-row flex min-h-[54px] w-full items-center justify-between px-4 py-3 text-left"
          >
            <div className="flex items-center gap-3">
              <span className="flex h-8 w-8 items-center justify-center rounded-[10px] bg-black/[0.05] text-black/85">
                <History size={18} strokeWidth={1.9} />
              </span>
              <span className="apple-headline text-[16px] font-semibold text-black">
                自动化任务
              </span>
            </div>
            <div className="flex items-center gap-1.5">
              {activeAutomationsCount > 0 && (
                <span className="tabular-nums rounded-full bg-[#34C759]/12 px-2.5 py-0.5 text-[12px] font-semibold text-[#1E8E3E]">
                  {activeAutomationsCount} 运行中
                </span>
              )}
              <ChevronRight size={16} className="text-black/25" />
            </div>
          </button>

          {/* Apple HIG: inset hairline aligned with label text */}
          <div className="ml-[58px] h-[0.5px] bg-black/[0.075]" />

          <button
            type="button"
            onClick={() => {
              triggerHaptic(6)
              onOpenLibrary()
            }}
            className="apple-press-row flex min-h-[54px] w-full items-center justify-between px-4 py-3 text-left"
          >
            <div className="flex items-center gap-3">
              <span className="flex h-8 w-8 items-center justify-center rounded-[10px] bg-black/[0.05] text-black/85">
                <Archive size={18} strokeWidth={1.9} />
              </span>
              <span className="apple-headline text-[16px] font-semibold text-black">
                照片库
              </span>
            </div>
            <ChevronRight size={16} className="text-black/25" />
          </button>

          <div className="ml-[58px] h-[0.5px] bg-black/[0.075]" />

          <button
            type="button"
            onClick={() => {
              triggerHaptic(6)
              onOpenProjects()
            }}
            className="apple-press-row flex min-h-[54px] w-full items-center justify-between px-4 py-3 text-left"
          >
            <div className="flex items-center gap-3">
              <span className="flex h-8 w-8 items-center justify-center rounded-[10px] bg-black/[0.05] text-black/85">
                <Folder size={18} strokeWidth={1.9} />
              </span>
              <span className="apple-headline text-[16px] font-semibold text-black">
                项目
              </span>
            </div>
            <ChevronRight size={16} className="text-black/25" />
          </button>
        </div>

        {/* Bots Section */}
        <div className="mb-6">
          <div className="mb-2 flex items-center justify-between px-1.5">
            <span className="apple-caption text-[13px] font-semibold text-black/50">
              机器人
            </span>
            <button
              type="button"
              onClick={() => {
                triggerHaptic(8)
                onOpenCreateBot()
              }}
              aria-label="新建机器人"
              className="apple-press flex h-8 w-8 items-center justify-center rounded-full text-black/65 hover:bg-black/[0.05]"
            >
              <Plus size={19} strokeWidth={2} />
            </button>
          </div>

          <div className="space-y-0.5">
            {visibleBots.map((bot) => (
              <button
                key={bot.id}
                type="button"
                onClick={() => {
                  triggerHaptic(6)
                  onSelectBot(bot.id)
                }}
                className="apple-press-row flex w-full items-center gap-3.5 rounded-[18px] px-2 py-2.5 text-left"
              >
                <BotAvatar
                  shape={bot.shape}
                  color={bot.color}
                  size={44}
                  eyeTilt={bot.eyeTilt}
                  isPrimary={bot.isPrimary}
                  status={bot.status}
                  animate={false}
                />

                <div className="min-w-0 flex-1">
                  <div className="flex items-baseline justify-between gap-2">
                    <span className="apple-headline truncate text-[16px] font-semibold text-black">
                      {bot.name}
                    </span>
                    <span className="tabular-nums shrink-0 text-[12.5px] text-black/40">
                      {bot.updatedAt}
                    </span>
                  </div>

                  {bot.preview ? (
                    <div className="mt-0.5 flex items-center gap-1.5">
                      {bot.status === 'needs_attention' && (
                        <span className="inline-block h-1.5 w-1.5 shrink-0 rounded-full bg-[#FF9500]" />
                      )}
                      <p className="truncate text-[13.5px] leading-[1.35] text-black/55">
                        {bot.preview}
                      </p>
                    </div>
                  ) : bot.statusText ? (
                    <p className="mt-0.5 truncate text-[13.5px] text-black/55">
                      {bot.statusText}
                    </p>
                  ) : null}
                </div>
              </button>
            ))}

            {filteredBots.length === 0 && (
              <div className="py-5 text-center text-[13.5px] text-black/45">
                没有找到匹配的机器人
              </div>
            )}
          </div>

          {!searchQuery.trim() && filteredBots.length > 3 && (
            <button
              type="button"
              onClick={() => {
                triggerHaptic(6)
                setShowAllBots((v) => !v)
              }}
              className="apple-press mt-1.5 ml-[62px] py-1 text-[14px] font-semibold text-black/55"
            >
              {showAllBots ? '收起' : '查看更多'}
            </button>
          )}
        </div>

        {searchFailed && <p className="mb-4 px-2 text-[13px] text-black/50">云端搜索失败，请稍后重试</p>}
        {query && groups.map(([label, hits]) => hits.length > 0 && (
          <div key={label} className="mb-5">
            <div className="apple-caption mb-2 px-1.5 text-[13px] font-semibold text-black/50">{label}</div>
            <div className="apple-card divide-y divide-black/5 overflow-hidden rounded-[18px]">
              {hits.map((hit) => (
                <button key={hit.id} type="button"
                  onClick={() => onSearchHit(hit)}
                  className="apple-press-row block w-full px-4 py-2.5 text-left">
                  <div className="truncate text-[15px] font-medium text-black">
                    {hit.thread_title || hit.title || '记忆'}
                  </div>
                  <div className="mt-0.5 line-clamp-2 break-all text-[12.5px] text-black/55">{hit.snippet}</div>
                </button>
              ))}
            </div>
          </div>
        ))}

        {/* Conversations Section */}
        <div>
          <button
            type="button"
            onClick={() => {
              triggerHaptic(5)
              setConvsExpanded((v) => !v)
            }}
            className="mb-1.5 flex w-full items-center justify-between px-1.5 py-1 text-left"
          >
            <span className="apple-caption text-[13px] font-semibold text-black/50">
              对话
            </span>
            {convsExpanded ? (
              <ChevronUp size={16} className="text-black/40" />
            ) : (
              <ChevronDown size={16} className="text-black/40" />
            )}
          </button>

          {convsExpanded && (
            <div className="space-y-0.5">
              {filteredConvs.map((conv) => (
                <div
                  key={conv.id}
                  className="apple-press-row relative flex items-center justify-between rounded-[16px] px-2 py-2.5"
                >
                  <button
                    type="button"
                    onClick={() => {
                      triggerHaptic(6)
                      onSelectConversation(conv.id)
                    }}
                    className="min-w-0 flex-1 text-left"
                  >
                    <div className="truncate text-[15.5px] font-medium text-black">
                      {conv.title}
                    </div>
                    <div className="mt-0.5 text-[12.5px] text-black/45">
                      {conv.dateLabel}
                    </div>
                  </button>

                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation()
                      triggerHaptic(5)
                      setMenuConvId(menuConvId === conv.id ? null : conv.id)
                    }}
                    aria-label="对话选项"
                    className="apple-press flex h-9 w-9 shrink-0 items-center justify-center rounded-full text-black/40 hover:bg-black/[0.05]"
                  >
                    <MoreVertical size={17} />
                  </button>

                  {menuConvId === conv.id && (
                    <div className="liquid-glass animate-fade-in absolute top-11 right-2 z-20 w-32 overflow-hidden rounded-2xl py-1 text-[13.5px]">
                      <button
                        type="button"
                        onClick={() => {
                          setMenuConvId(null)
                          onDeleteConversation(conv.id)
                        }}
                        className="w-full px-3.5 py-2 text-left font-semibold text-[#FF3B30] active:bg-[#FF3B30]/10"
                      >
                        删除对话
                      </button>
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      {/* Scroll Edge Bottom Gradient + Liquid Glass Floating Dock */}
      <div className="scroll-edge-bottom-grouped pointer-events-none absolute inset-x-0 bottom-0 h-28" />

      <div className="absolute inset-x-0 bottom-0 flex items-center gap-2.5 px-4 pb-5 pt-2">
        <div className="liquid-glass flex h-[48px] flex-1 items-center gap-2.5 rounded-full px-4">
          <Search
            size={18}
            strokeWidth={2}
            className="shrink-0 text-black/55"
          />
          <input
            type="text"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder="搜索"
            className="w-full bg-transparent text-[16px] text-black outline-none placeholder:text-black/45"
          />
          {searchQuery && (
            <button
              type="button"
              onClick={() => setSearchQuery('')}
              className="flex h-5 w-5 items-center justify-center rounded-full bg-black/15 text-white"
            >
              <X size={12} />
            </button>
          )}
        </div>

        <button
          type="button"
          onClick={() => {
            triggerHaptic(6)
            onOpenSettings()
          }}
          aria-label="设置"
          className="liquid-glass apple-press flex h-[48px] w-[48px] shrink-0 items-center justify-center rounded-full text-black/85"
        >
          <Settings size={20} strokeWidth={1.85} />
        </button>

        <button
          type="button"
          onClick={() => {
            triggerHaptic(6)
            onQuickCompose()
          }}
          aria-label="新建对话"
          className="liquid-glass apple-press flex h-[48px] w-[48px] shrink-0 items-center justify-center rounded-full text-black/85"
        >
          <SquarePen size={19} strokeWidth={1.85} />
        </button>
      </div>
    </div>
  )
}
