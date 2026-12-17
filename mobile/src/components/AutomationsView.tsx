import React, { useEffect, useState } from 'react'
import { ArrowLeft, Bell, Clock, Play, Plus, Trash2, X, Zap } from 'lucide-react'
import { cloudClient } from '../services/cloudClient'
import type { AutomationRoutine, Bot, EventTrigger } from '../types'
import { luminousTintStyle, triggerHaptic } from '../utils/appleMotion'
import { BotAvatar } from './BotAvatar'

interface AutomationsViewProps {
  connected: boolean
  automations: AutomationRoutine[]
  bots: Bot[]
  onBack: () => void
  onToggle: (id: string) => void
  onCreate: (routine: Omit<AutomationRoutine, 'id'>) => Promise<void>
  onSelectBot: (botId: string) => void
}

export const AutomationsView: React.FC<AutomationsViewProps> = ({
  connected,
  automations,
  bots,
  onBack,
  onToggle,
  onCreate,
  onSelectBot,
}) => {
  const [showCreate, setShowCreate] = useState(false)
  const [name, setName] = useState('')
  const [schedule, setSchedule] = useState('每天 09:00')
  const [triggerType, setTriggerType] = useState<'schedule' | 'event'>(
    'schedule',
  )
  const [botId, setBotId] = useState(bots[0]?.id || 'bot-guide')
  const [description, setDescription] = useState('')

  const [eventType, setEventType] = useState<EventTrigger>('email_watcher')
  const [source, setSource] = useState('')
  const [filter, setFilter] = useState('')
  const [minutes, setMinutes] = useState(5)
  const [preview, setPreview] = useState('')
  const [expanded, setExpanded] = useState('')
  const [history, setHistory] = useState<Awaited<ReturnType<typeof cloudClient.automationRuns>>['runs']>([])
  const [saving, setSaving] = useState(false)
  const selected = automations.find((a) => a.id === expanded)
  const inputClass = 'w-full rounded-2xl bg-[#F2F2F7] px-3 py-2 text-[14px] outline-none'

  useEffect(() => {
    if (!expanded) return
    let stale = false
    setHistory([])
    void cloudClient.automationRuns(expanded).then(({ runs }) => {
      if (!stale) setHistory(runs)
    }).catch(() => { if (!stale) window.alert('读取执行记录失败') })
    return () => { stale = true }
  }, [expanded, selected?.lastStatus, selected?.runCount])

  useEffect(() => {
    if (!showCreate || triggerType !== 'schedule') return
    let stale = false
    setPreview('')
    const timer = setTimeout(() => {
      void cloudClient.parseSchedule(schedule).then((res) => {
        if (!stale) setPreview((res.timezone || '本机时间') + ' · ' + (res.preview || [res.next_run_at])
          .map((ts) => new Date(ts * 1000).toLocaleString('zh-CN', {
            timeZone: res.timezone, month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit',
          })).join('、'))
      }).catch(() => { if (!stale) setPreview('请检查排期，例如「每15分钟」或「工作日 09:00」') })
    }, 250)
    return () => { stale = true; clearTimeout(timer) }
  }, [schedule, showCreate, triggerType])

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!name.trim() || saving) return
    const event = triggerType === 'event'
    setSaving(true)
    try {
      await onCreate({
        name: name.trim(), botId, schedule: event ? '' : schedule.trim(),
        triggerType, eventType: event ? eventType : undefined,
        triggerConfig: !event || eventType === 'webhook' ? {} : eventType === 'email_watcher'
          ? { from_contains: source.trim(), subject_contains: filter.trim(), poll_minutes: minutes }
          : { url: source.trim(), keyword: filter.trim(), poll_minutes: minutes },
        enabled: true, lastRun: '', nextRun: '', lastResult: '', description: description.trim(),
      })
    } catch {
      window.alert('创建失败，请检查排期、事件条件和连接')
      return
    } finally {
      setSaving(false)
    }
    setSource('')
    setFilter('')
    setName('')
    setDescription('')
    setShowCreate(false)
  }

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
          自动化任务
        </h1>
        <button
          type="button"
          onClick={() => {
            triggerHaptic(8)
            setShowCreate(true)
          }}
          className="liquid-glass apple-press flex h-[44px] w-[44px] items-center justify-center rounded-full text-black/85"
          disabled={!connected}
          aria-label="新建自动化任务"
        >
          <Plus size={19} strokeWidth={2} />
        </button>
      </div>

      {/* Subtitle */}
      <div className="px-5 pb-3 text-[13px] leading-[1.45] text-black/48">
        {connected ? '关掉手机后，任务仍会在云端电脑按条件运行。' : '连接云端电脑后管理自动化任务。'}
      </div>

      {/* List */}
      <div className="no-scrollbar flex-1 space-y-3 overflow-y-auto px-4 pb-8">
        {automations.map((item) => {
          const bot = bots.find((b) => b.id === item.botId)
          return (
            <div key={item.id} className="apple-card rounded-[22px] p-4"
              onClick={(e) => {
                if (!(e.target as Element).closest('button')) setExpanded(expanded === item.id ? '' : item.id)
              }}>
              <div className="flex items-start justify-between gap-3">
                <div className="flex items-center gap-3">
                  {bot && (
                    <button
                      type="button"
                      onClick={() => {
                        triggerHaptic(6)
                        onSelectBot(bot.id)
                      }}
                      className="apple-press shrink-0"
                    >
                      <BotAvatar
                        shape={bot.shape}
                        color={bot.color}
                        size={38}
                        isPrimary={bot.isPrimary}
                        animate={false}
                      />
                    </button>
                  )}
                  <div>
                    <div className="apple-headline text-[15.5px] font-semibold text-black">
                      {item.name}
                    </div>
                    <div className="mt-0.5 flex items-center gap-1.5 text-[12px] text-black/48">
                      {item.triggerType === 'event' ? (
                        <Zap size={12} className="text-[#FF9500]" />
                      ) : (
                        <Clock size={12} />
                      )}
                      <span>{item.schedule}</span>
                      <span>·</span>
                      <span>{bot?.name || '机器人'}</span>
                    </div>
                  </div>
                </div>

                <button
                  type="button"
                  disabled={!connected}
                  role="switch"
                  aria-checked={item.enabled}
                  data-checked={item.enabled}
                  onClick={() => {
                    triggerHaptic(8)
                    onToggle(item.id)
                  }}
                  className="ios-switch"
                >
                  <span className="ios-switch-thumb" />
                </button>
              </div>

              <p className="mt-2.5 text-[13.5px] leading-[1.52] text-black/62">
                {item.description}
              </p>

              <div className="mt-3 flex items-center justify-between rounded-xl bg-[#F2F2F7] px-3 py-2 text-[12px]">
                <span className="flex items-center gap-1.5 truncate text-black/65">
                  <Bell size={12} className="shrink-0 text-black/38" />
                  <span className="truncate">{item.lastResult}</span>
                </span>
                <span className="tabular-nums ml-2 shrink-0 text-black/42">
                  {item.enabled ? item.nextRun : '已暂停'}
                </span>
                <button type="button" aria-label="试跑" disabled={!connected || item.lastStatus === 'running'}
                  className="apple-press ml-2 shrink-0 disabled:opacity-40"
                  onClick={() => void cloudClient.runAutomationNow(item.id).then(() => setExpanded(item.id))
                    .catch(() => window.alert('试跑失败，请确认机器人空闲且云端已连接'))}>
                  <Play size={15} />
                </button>
                <button type="button" aria-label="删除任务" disabled={!connected}
                  className="apple-press ml-3 shrink-0 text-[#FF3B30]"
                  onClick={() => {
                    if (window.confirm('删除任务及其执行记录？')) {
                      void cloudClient.deleteAutomation(item.id).catch(() => window.alert('删除失败'))
                    }
                  }}>
                  <Trash2 size={15} />
                </button>
              </div>
              {expanded === item.id && (
                <div className="mt-3 space-y-2 text-[12.5px] text-black/60">
                  {item.hookToken && (
                    <button className="font-semibold text-black" onClick={async () => {
                      const url = cloudClient.getServerUrl() + '/api/hooks/' + item.hookToken
                      try {
                        await navigator.clipboard.writeText(url)
                        window.alert('已复制 Webhook 地址，请妥善保管')
                      } catch {
                        window.prompt('复制 Webhook 地址', url)
                      }
                    }}>复制 Webhook 地址</button>
                  )}
                  <div>最近执行记录 · 共 {item.runCount} 次</div>
                  {history.map((r) => <p key={r.id} className="break-words">
                    {new Date(r.started_at * 1000).toLocaleString()} · {
                      r.status === 'error' ? '失败' : r.status === 'running' ? '运行中'
                        : r.status === 'notified' ? '已汇报' : '无变化'
                    } {r.summary}
                  </p>)}
                </div>
              )}
            </div>
          )
        })}
      </div>

      {/* Create Automation Sheet */}
      {showCreate && (
        <div
          className="animate-fade-in absolute inset-0 z-50 flex items-end bg-black/30 backdrop-blur-[3px]"
          onClick={() => setShowCreate(false)}
        >
          <form
            onSubmit={handleCreate}
            onClick={(e) => e.stopPropagation()}
            className="animate-slide-up max-h-[90%] w-full space-y-4 overflow-y-auto rounded-t-[30px] bg-white p-5 pb-8 shadow-2xl"
          >
            <div className="mx-auto -mt-2 mb-1 h-[4.5px] w-9 rounded-full bg-black/20" />
            <div className="flex items-center justify-between">
              <span className="apple-headline text-[16.5px] font-semibold text-black">
                新建自动化任务
              </span>
              <button
                type="button"
                onClick={() => setShowCreate(false)}
                className="apple-press flex h-8 w-8 items-center justify-center rounded-full bg-black/[0.07] text-black/65"
              >
                <X size={15} />
              </button>
            </div>

            <div>
              <label className="apple-caption text-[12.5px] font-semibold text-black/48">
                任务名称
              </label>
              <input
                type="text"
                required
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="例如：每天早上汇总重要邮件与日程"
                className="mt-1.5 w-full rounded-2xl bg-[#F2F2F7] px-3.5 py-2.5 text-[15px] outline-none placeholder:text-black/35"
              />
            </div>

            <div className="grid grid-cols-2 gap-2.5">
              <div>
                <label className="apple-caption text-[12.5px] font-semibold text-black/48">
                  触发方式
                </label>
                <div className="mt-1.5 flex rounded-[12px] bg-[rgba(118,118,128,0.12)] p-[3px]">
                  <button
                    type="button"
                    onClick={() => setTriggerType('schedule')}
                    className={`flex-1 rounded-[9px] py-1.5 text-[13px] font-semibold ${
                      triggerType === 'schedule'
                        ? 'bg-white text-black shadow-xs'
                        : 'text-black/55'
                    }`}
                  >
                    定时
                  </button>
                  <button
                    type="button"
                    onClick={() => setTriggerType('event')}
                    className={`flex-1 rounded-[9px] py-1.5 text-[13px] font-semibold ${
                      triggerType === 'event'
                        ? 'bg-white text-black shadow-xs'
                        : 'text-black/55'
                    }`}
                  >
                    事件触发
                  </button>
                </div>
              </div>

              <div>
                <label className="apple-caption text-[12.5px] font-semibold text-black/48">
                  频率 / 条件
                </label>
                {triggerType === 'schedule' ? (
                  <input required value={schedule} onChange={(e) => setSchedule(e.target.value)}
                    className={'mt-1.5 ' + inputClass} />
                ) : (
                  <select value={eventType} className={'mt-1.5 ' + inputClass} onChange={(e) => {
                    setEventType(e.target.value as EventTrigger)
                    setSource('')
                    setFilter('')
                    setMinutes(e.target.value === 'webpage_watcher' ? 15 : 5)
                  }}>
                    <option value="email_watcher">邮件监控</option>
                    <option value="webpage_watcher">网页变化监控</option>
                    <option value="webhook">Webhook 触发</option>
                  </select>
                )}
              </div>
            </div>
            {triggerType === 'schedule' ? (
              <div className="text-[12px] text-black/55">{preview}</div>
            ) : eventType === 'webhook' ? (
              <div className="text-[12px] text-black/55">创建后展开任务卡片即可复制专属地址</div>
            ) : (
              <div className="space-y-2">
                <input className={inputClass} value={source} required={eventType === 'webpage_watcher'}
                  type={eventType === 'webpage_watcher' ? 'url' : 'text'}
                  placeholder={eventType === 'webpage_watcher' ? 'https://…' : '发件人包含（可选）'}
                  onChange={(e) => setSource(e.target.value)} />
                <input className={inputClass} value={filter} onChange={(e) => setFilter(e.target.value)}
                  placeholder={eventType === 'webpage_watcher' ? '关键词（可选）' : '主题包含（可选）'} />
                <label className="flex items-center gap-2 text-[13px] text-black/60">每
                  <input className="w-20 rounded-xl bg-[#F2F2F7] p-2" type="number" min={5} max={1440}
                    required value={minutes || ''} onChange={(e) => setMinutes(Number(e.target.value))} />
                  分钟检查一次
                </label>
              </div>
            )}

            <div>
              <label className="apple-caption text-[12.5px] font-semibold text-black/48">
                指派机器人
              </label>
              <div className="no-scrollbar mt-1.5 flex gap-2 overflow-x-auto pb-1">
                {bots.map((b) => (
                  <button
                    key={b.id}
                    type="button"
                    onClick={() => setBotId(b.id)}
                    className={`apple-press flex shrink-0 items-center gap-2 rounded-full px-3 py-1.5 text-[13px] font-medium transition-colors ${
                      botId === b.id
                        ? 'bg-black text-white'
                        : 'bg-[#F2F2F7] text-black/75'
                    }`}
                  >
                    <BotAvatar
                      shape={b.shape}
                      color={b.color}
                      size={20}
                      animate={false}
                    />
                    <span>{b.name}</span>
                  </button>
                ))}
              </div>
            </div>

            <div>
              <label className="apple-caption text-[12.5px] font-semibold text-black/48">
                执行说明
              </label>
              <textarea
                rows={2}
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder="告诉机器人需要检查什么、什么情况下需要通知你…"
                className="mt-1.5 w-full resize-none rounded-2xl bg-[#F2F2F7] px-3.5 py-2.5 text-[14px] outline-none placeholder:text-black/35"
              />
            </div>

            <button
              type="submit" disabled={saving || !connected}
              className="apple-press min-h-[50px] w-full rounded-full text-[15.5px] font-semibold text-white"
              style={luminousTintStyle('#18181B')}
            >
              启用自动化任务
            </button>
          </form>
        </div>
      )}
    </div>
  )
}
