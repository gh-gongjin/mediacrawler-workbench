import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import {
  Check,
  Download,
  Globe,
  Loader2,
  Play,
  Plus,
  Radar,
  Search,
  Trash2,
  X,
} from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { crawlerApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { formatNumber } from '@/lib/format'
import { platformColor } from '@/lib/platforms'
import { cn } from '@/lib/utils'

const AGG_PLATFORMS = ['dy', 'xhs', 'bili', 'ks', 'wb', 'zhihu'] as const

interface RadarAndAggregatePanelProps {
  activePanel: 'none' | 'radar' | 'aggregate'
  onClose: () => void
}

export function RadarAndAggregatePanel({
  activePanel,
  onClose,
}: RadarAndAggregatePanelProps) {
  const { t: tc } = useTranslation('common')
  const queryClient = useQueryClient()

  // ---------------- 关键词雷达状态 ----------------
  const [radarKeyword, setRadarKeyword] = useState('')
  const [radarPlatforms, setRadarPlatforms] = useState<string[]>(['dy', 'xhs'])
  const [radarInterval, setRadarInterval] = useState('6')
  const [radarMaxNotes, setRadarMaxNotes] = useState('20')

  const radarQuery = useQuery({
    queryKey: ['keywordRadarRules'],
    queryFn: async () => (await crawlerApi.listRadar()).data,
    enabled: activePanel === 'radar',
    staleTime: 15_000,
  })

  const createRadar = useMutation({
    mutationFn: () =>
      crawlerApi.createRadar({
        keyword: radarKeyword.trim(),
        platforms: radarPlatforms,
        interval_hours: Number(radarInterval) || 6,
        max_notes: Number(radarMaxNotes) || 20,
      }),
    onSuccess: () => {
      setRadarKeyword('')
      void queryClient.invalidateQueries({ queryKey: ['keywordRadarRules'] })
      toast.success('已添加关键词雷达监控规则')
    },
    onError: (err) => toast.error(getApiErrorMessage(err)),
  })

  const toggleRadar = useMutation({
    mutationFn: ({ id, enabled }: { id: string; enabled: boolean }) =>
      crawlerApi.updateRadar(id, { enabled }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['keywordRadarRules'] })
    },
    onError: (err) => toast.error(getApiErrorMessage(err)),
  })

  const runRadar = useMutation({
    mutationFn: (id: string) => crawlerApi.runRadar(id),
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: ['keywordRadarRules'] })
      const okCount = res.data.enqueued.filter((x) => x.ok).length
      toast.success(`雷达巡检已入队 ${okCount} 个平台任务`)
    },
    onError: (err) => toast.error(getApiErrorMessage(err)),
  })

  const deleteRadar = useMutation({
    mutationFn: (id: string) => crawlerApi.deleteRadar(id),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['keywordRadarRules'] })
      toast.success('已删除雷达规则')
    },
    onError: (err) => toast.error(getApiErrorMessage(err)),
  })

  // ---------------- 跨平台聚合搜索预览状态 ----------------
  const [aggKeyword, setAggKeyword] = useState('')
  const [aggPlatforms, setAggPlatforms] = useState<string[]>(['dy', 'xhs', 'bili'])
  const [aggCap, setAggCap] = useState('20')
  const [pickedKeys, setPickedKeys] = useState<Set<string>>(new Set())
  const [aggMedia, setAggMedia] = useState(true)
  const [aggComments, setAggComments] = useState(false)

  const aggPreviewQuery = useQuery({
    queryKey: ['aggregateSearchPreview', aggPlatforms.join(',')],
    queryFn: async () => (await crawlerApi.getAggregateSearchPreview(aggPlatforms)).data,
    enabled: activePanel === 'aggregate' && aggPlatforms.length > 0,
    refetchInterval: (query) =>
      (query.state.data?.running_platforms?.length ?? 0) > 0 ? 3000 : false,
  })

  const startAggSearch = useMutation({
    mutationFn: () =>
      crawlerApi.startAggregateSearch({
        platforms: aggPlatforms,
        keywords: aggKeyword
          .split(/[,，]/)
          .map((s) => s.trim())
          .filter(Boolean),
        cap: Number(aggCap) || 20,
      }),
    onSuccess: (res) => {
      setPickedKeys(new Set())
      const ok = res.data.runs.filter((r) => r.started).length
      const failed = res.data.runs.filter((r) => !r.started)
      toast.success(`已向 ${ok} 个平台发起聚合预览搜索`)
      if (failed.length > 0) {
        toast.info(
          `部分平台未启动：${failed.map((f) => `${f.platform}(${f.error || '跳过'})`).join('；')}`,
        )
      }
      void queryClient.invalidateQueries({ queryKey: ['aggregateSearchPreview'] })
    },
    onError: (err) => toast.error(getApiErrorMessage(err)),
  })

  const collectAgg = useMutation({
    mutationFn: () => {
      const byPlat = new Map<string, string[]>()
      for (const key of pickedKeys) {
        const idx = key.indexOf('::')
        if (idx <= 0) continue
        const plat = key.slice(0, idx)
        const id = key.slice(idx + 2)
        const list = byPlat.get(plat) ?? []
        list.push(id)
        byPlat.set(plat, list)
      }
      const picks = Array.from(byPlat.entries()).map(([platform, aweme_ids]) => ({
        platform,
        aweme_ids,
      }))
      return crawlerApi.collectAggregateSearch({
        picks,
        enable_media: aggMedia,
        enable_comments: aggComments,
      })
    },
    onSuccess: () => {
      toast.success(`已发起 ${pickedKeys.size} 条跨平台定向采集任务`)
      setPickedKeys(new Set())
    },
    onError: (err) => toast.error(getApiErrorMessage(err)),
  })

  const togglePlat = (list: string[], setList: (next: string[]) => void, plat: string) => {
    setList(list.includes(plat) ? list.filter((p) => p !== plat) : [...list, plat])
  }

  const candidates = aggPreviewQuery.data?.candidates ?? []
  const runningCount = aggPreviewQuery.data?.running_platforms?.length ?? 0

  const pickedCount = useMemo(() => pickedKeys.size, [pickedKeys])

  if (activePanel === 'none') return null

  return (
    <section className="panel mt-4 overflow-hidden">
      {activePanel === 'radar' && (
        <>
          <div className="flex items-center justify-between gap-2 border-b border-line px-4 py-3">
            <div className="flex items-center gap-2">
              <Radar className="h-4 w-4 text-ink-muted" />
              <div>
                <h2 className="text-[13px] font-semibold text-ink">关键词定时雷达监控</h2>
                <p className="text-[11px] text-ink-muted">
                  按周期自动巡检指定关键词与平台，发现新内容自动排队采集入库
                </p>
              </div>
            </div>
            <Button size="sm" variant="ghost" className="px-2" onClick={onClose}>
              <X className="h-4 w-4" />
            </Button>
          </div>

          <div className="space-y-3 border-b border-line bg-app-surface-2 px-4 py-3">
            <div className="flex flex-wrap items-center gap-2">
              <input
                value={radarKeyword}
                onChange={(e) => setRadarKeyword(e.target.value)}
                placeholder="输入监控关键词，例如：AI视频剪辑"
                className="h-8 min-w-[200px] flex-1 rounded-md border border-line bg-app-surface px-2.5 text-[12.5px] text-ink outline-none placeholder:text-ink-faint"
              />
              <Select value={radarInterval} onValueChange={setRadarInterval}>
                <SelectTrigger className="h-8 w-[112px] border-line bg-app-surface text-[11.5px]">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="1">每 1 小时</SelectItem>
                  <SelectItem value="3">每 3 小时</SelectItem>
                  <SelectItem value="6">每 6 小时</SelectItem>
                  <SelectItem value="12">每 12 小时</SelectItem>
                  <SelectItem value="24">每 24 小时</SelectItem>
                </SelectContent>
              </Select>
              <Select value={radarMaxNotes} onValueChange={setRadarMaxNotes}>
                <SelectTrigger className="h-8 w-[112px] border-line bg-app-surface text-[11.5px]">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="10">每次 10 条</SelectItem>
                  <SelectItem value="20">每次 20 条</SelectItem>
                  <SelectItem value="50">每次 50 条</SelectItem>
                </SelectContent>
              </Select>
              <Button
                size="sm"
                disabled={!radarKeyword.trim() || radarPlatforms.length === 0 || createRadar.isPending}
                onClick={() => createRadar.mutate()}
              >
                {createRadar.isPending ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Plus className="h-3.5 w-3.5" />
                )}
                添加监控
              </Button>
            </div>
            <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
              <span className="text-ink-muted">监控平台：</span>
              {AGG_PLATFORMS.map((p) => {
                const selected = radarPlatforms.includes(p)
                return (
                  <button
                    key={p}
                    type="button"
                    onClick={() => togglePlat(radarPlatforms, setRadarPlatforms, p)}
                    className={cn(
                      'inline-flex items-center gap-1 rounded-md border px-2 py-0.5 transition-colors',
                      selected
                        ? 'border-ink bg-ink text-app-surface'
                        : 'border-line bg-app-surface text-ink-muted hover:text-ink',
                    )}
                  >
                    <span
                      className="h-1.5 w-1.5 rounded-full"
                      style={{ backgroundColor: platformColor(p) }}
                    />
                    {tc(`platform.${p}`, { defaultValue: p })}
                  </button>
                )
              })}
            </div>
          </div>

          <div className="divide-y divide-line">
            {(radarQuery.data?.rules.length ?? 0) === 0 ? (
              <p className="px-4 py-6 text-center text-[12px] text-ink-muted">
                暂无关键词雷达规则，在上方输入关键词即可添加定时监控。
              </p>
            ) : (
              radarQuery.data!.rules.map((rule) => (
                <div
                  key={rule.id}
                  className="flex flex-wrap items-center justify-between gap-3 px-4 py-2.5"
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-[12.5px] font-medium text-ink">{rule.keyword}</span>
                      <span className="rounded bg-app-surface-3 px-1.5 py-0.5 text-[10.5px] text-ink-muted">
                        每 {rule.interval_hours}h · 每次 {rule.max_notes} 条
                      </span>
                      {rule.platforms.map((p) => (
                        <span
                          key={p}
                          className="rounded border border-line bg-app-surface-2 px-1.5 py-0.5 text-[10.5px] text-ink-secondary"
                        >
                          {tc(`platform.${p}`, { defaultValue: p })}
                        </span>
                      ))}
                    </div>
                    <p className="mt-0.5 text-[11px] text-ink-faint">
                      {rule.last_run_text ? `上次巡检：${rule.last_run_text}` : '尚未巡检'}
                    </p>
                  </div>
                  <div className="flex flex-none items-center gap-1.5">
                    <Button
                      size="sm"
                      variant="outline"
                      className="h-7 text-[11.5px]"
                      onClick={() =>
                        toggleRadar.mutate({ id: rule.id, enabled: !rule.enabled })
                      }
                    >
                      {rule.enabled ? '暂停' : '启用'}
                    </Button>
                    <Button
                      size="sm"
                      variant="outline"
                      className="h-7 text-[11.5px]"
                      disabled={runRadar.isPending}
                      onClick={() => runRadar.mutate(rule.id)}
                    >
                      <Play className="h-3 w-3" />
                      立即巡检
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      className="h-7 px-2 text-bad hover:bg-bad-soft hover:text-bad"
                      onClick={() => deleteRadar.mutate(rule.id)}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </Button>
                  </div>
                </div>
              ))
            )}
          </div>
        </>
      )}

      {activePanel === 'aggregate' && (
        <>
          <div className="flex items-center justify-between gap-2 border-b border-line px-4 py-3">
            <div className="flex items-center gap-2">
              <Globe className="h-4 w-4 text-ink-muted" />
              <div>
                <h2 className="text-[13px] font-semibold text-ink">跨平台聚合搜索预览</h2>
                <p className="text-[11px] text-ink-muted">
                  同时向多个已登录平台发起试看搜索，按点赞量横向对比后勾选定向采集
                </p>
              </div>
            </div>
            <Button size="sm" variant="ghost" className="px-2" onClick={onClose}>
              <X className="h-4 w-4" />
            </Button>
          </div>

          <div className="space-y-3 border-b border-line bg-app-surface-2 px-4 py-3">
            <div className="flex flex-wrap items-center gap-2">
              <input
                value={aggKeyword}
                onChange={(e) => setAggKeyword(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && aggKeyword.trim() && aggPlatforms.length > 0) {
                    e.preventDefault()
                    startAggSearch.mutate()
                  }
                }}
                placeholder="输入聚合搜索关键词（支持逗号分隔多个）"
                className="h-8 min-w-[220px] flex-1 rounded-md border border-line bg-app-surface px-2.5 text-[12.5px] text-ink outline-none placeholder:text-ink-faint"
              />
              <Select value={aggCap} onValueChange={setAggCap}>
                <SelectTrigger className="h-8 w-[112px] border-line bg-app-surface text-[11.5px]">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="15">每平台 15 条</SelectItem>
                  <SelectItem value="20">每平台 20 条</SelectItem>
                  <SelectItem value="40">每平台 40 条</SelectItem>
                </SelectContent>
              </Select>
              <Button
                size="sm"
                disabled={
                  !aggKeyword.trim() || aggPlatforms.length === 0 || startAggSearch.isPending
                }
                onClick={() => startAggSearch.mutate()}
              >
                {startAggSearch.isPending || runningCount > 0 ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Search className="h-3.5 w-3.5" />
                )}
                {runningCount > 0 ? `搜索中 (${runningCount} 平台)` : '全网聚合预览'}
              </Button>
            </div>
            <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-ink-muted">目标平台：</span>
                {AGG_PLATFORMS.map((p) => {
                  const selected = aggPlatforms.includes(p)
                  return (
                    <button
                      key={p}
                      type="button"
                      onClick={() => togglePlat(aggPlatforms, setAggPlatforms, p)}
                      className={cn(
                        'inline-flex items-center gap-1 rounded-md border px-2 py-0.5 transition-colors',
                        selected
                          ? 'border-ink bg-ink text-app-surface'
                          : 'border-line bg-app-surface text-ink-muted hover:text-ink',
                      )}
                    >
                      <span
                        className="h-1.5 w-1.5 rounded-full"
                        style={{ backgroundColor: platformColor(p) }}
                      />
                      {tc(`platform.${p}`, { defaultValue: p })}
                    </button>
                  )
                })}
              </div>
              <div className="flex items-center gap-3">
                <label className="inline-flex items-center gap-1 text-ink-secondary">
                  <input
                    type="checkbox"
                    className="h-3.5 w-3.5 accent-ink"
                    checked={aggMedia}
                    onChange={(e) => setAggMedia(e.target.checked)}
                  />
                  下载媒体
                </label>
                <label className="inline-flex items-center gap-1 text-ink-secondary">
                  <input
                    type="checkbox"
                    className="h-3.5 w-3.5 accent-ink"
                    checked={aggComments}
                    onChange={(e) => setAggComments(e.target.checked)}
                  />
                  采集评论
                </label>
                <Button
                  size="sm"
                  disabled={pickedCount === 0 || collectAgg.isPending}
                  onClick={() => collectAgg.mutate()}
                >
                  <Download className="h-3.5 w-3.5" />
                  采集已选 ({pickedCount})
                </Button>
              </div>
            </div>
          </div>

          <div className="max-h-[460px] overflow-y-auto p-4">
            {candidates.length === 0 ? (
              <p className="py-10 text-center text-[12px] text-ink-muted">
                {runningCount > 0
                  ? '正在并发拉取各平台搜索候选，结果将自动汇总到此处…'
                  : '选择平台并输入关键词，点击「全网聚合预览」即可横向对比各平台热门内容。'}
              </p>
            ) : (
              <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
                {candidates.slice(0, 60).map((item) => {
                  const key = `${item.platform}::${item.aweme_id}`
                  const isPicked = pickedKeys.has(key)
                  return (
                    <div
                      key={key}
                      onClick={() => {
                        if (item.collected) return
                        setPickedKeys((prev) => {
                          const next = new Set(prev)
                          if (next.has(key)) next.delete(key)
                          else next.add(key)
                          return next
                        })
                      }}
                      className={cn(
                        'cursor-pointer rounded-lg border bg-app-surface p-2.5 transition-colors',
                        isPicked
                          ? 'border-ink ring-1 ring-ink'
                          : 'border-line hover:border-line-strong',
                      )}
                    >
                      <div className="mb-1.5 flex items-center justify-between gap-2 text-[10.5px]">
                        <span className="inline-flex items-center gap-1 font-medium text-ink">
                          <span
                            className="h-1.5 w-1.5 rounded-full"
                            style={{ backgroundColor: platformColor(item.platform) }}
                          />
                          {tc(`platform.${item.platform}`, { defaultValue: item.platform })}
                        </span>
                        <span className="num text-ink-muted">
                          赞 {formatNumber(item.liked_count || 0)}
                        </span>
                      </div>
                      <p className="line-clamp-2 text-[12px] font-medium leading-4 text-ink">
                        {item.title || '(无标题)'}
                      </p>
                      <div className="mt-2 flex items-center justify-between text-[10.5px] text-ink-faint">
                        <span className="truncate">{item.author || '未知作者'}</span>
                        {item.collected ? (
                          <span className="text-good">已入库</span>
                        ) : isPicked ? (
                          <Check className="h-3.5 w-3.5 text-ink" />
                        ) : null}
                      </div>
                    </div>
                  )
                })}
              </div>
            )}
          </div>
        </>
      )}
    </section>
  )
}
