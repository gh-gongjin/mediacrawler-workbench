import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import {
  Cloud,
  Copy,
  Download,
  ExternalLink,
  FileJson,
  FileSpreadsheet,
  Info,
  Loader2,
  Minus,
  Plus,
  RotateCw,
  Search,
  SlidersHorizontal,
  Table2,
  X,
} from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
} from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { dataApi, wordcloudApi } from '@/lib/api'
import type { WordcloudWordStat } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { cn } from '@/lib/utils'

/** 评论平台之外的不出现在筛选里，与评论数据实际覆盖保持一致 */
const WORDCLOUD_PLATFORMS = ['dy', 'xhs', 'bili', 'ks', 'wb', 'tieba', 'tt']

type Scope = 'all' | 'last' | '7d' | '30d'
type Palette = 'ink' | 'indigo' | 'sand'
type CloudBg = 'auto' | 'paper' | 'ink'

interface WcSettings {
  maxWords: number
  minFont: number
  maxFont: number
  palette: Palette
  bg: CloudBg
}

const DEFAULT_SETTINGS: WcSettings = {
  maxWords: 80,
  minFont: 14,
  maxFont: 64,
  palette: 'ink',
  bg: 'auto',
}

const SETTINGS_KEY = 'wordcloud.settings.v1'

function loadSettings(): WcSettings {
  try {
    const raw = localStorage.getItem(SETTINGS_KEY)
    if (!raw) return DEFAULT_SETTINGS
    const parsed = JSON.parse(raw) as Partial<WcSettings>
    return {
      maxWords: clampInt(parsed.maxWords, 30, 200, DEFAULT_SETTINGS.maxWords),
      minFont: clampInt(parsed.minFont, 10, 40, DEFAULT_SETTINGS.minFont),
      maxFont: clampInt(parsed.maxFont, 40, 120, DEFAULT_SETTINGS.maxFont),
      palette: parsed.palette === 'indigo' || parsed.palette === 'sand' ? parsed.palette : 'ink',
      bg: parsed.bg === 'paper' || parsed.bg === 'ink' ? parsed.bg : 'auto',
    }
  } catch {
    return DEFAULT_SETTINGS
  }
}

function clampInt(value: unknown, min: number, max: number, fallback: number): number {
  const num = typeof value === 'number' ? value : Number(value)
  if (!Number.isFinite(num)) return fallback
  return Math.round(Math.min(max, Math.max(min, num)))
}

function saveSettings(settings: WcSettings) {
  try {
    localStorage.setItem(SETTINGS_KEY, JSON.stringify(settings))
  } catch {
    // 存储不可用时设置不持久化，功能不受影响
  }
}

/** 原型配色：三档强调色各有亮/暗两组 RGB */
const PALETTE_CLASS: Record<Palette, string> = {
  ink: '[--wc-accent:58_95_138] dark:[--wc-accent:141_170_201]',
  indigo: '[--wc-accent:62_88_190] dark:[--wc-accent:132_157_235]',
  sand: '[--wc-accent:146_102_30] dark:[--wc-accent:203_164_98]',
}

const BG_STYLE: Record<CloudBg, string | undefined> = {
  auto: undefined,
  paper: '#f6f2e9',
  ink: '#171715',
}

function formatNumber(value: number): string {
  return value.toLocaleString()
}

function formatTime(ts: number, locale: string): string {
  return new Date(ts * 1000).toLocaleTimeString(locale, { hour: '2-digit', minute: '2-digit' })
}

function downloadFile(name: string, content: string, mime: string) {
  const blob = new Blob([content], { type: mime })
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = name
  anchor.click()
  URL.revokeObjectURL(url)
}

function csvEscape(value: string): string {
  return `"${value.replace(/"/g, '""')}"`
}

export function WordCloudView({ locale }: { locale: string }) {
  const { t } = useTranslation('download')
  const { t: tc } = useTranslation('common')
  const [scope, setScope] = useState<Scope>('all')
  const [platform, setPlatform] = useState('')
  const [includeSub, setIncludeSub] = useState(false)
  const [settings, setSettings] = useState<WcSettings>(() => loadSettings())
  const [query, setQuery] = useState('')
  const [selected, setSelected] = useState<string | null>(null)
  const [tableOpen, setTableOpen] = useState(false)
  const [relOpen, setRelOpen] = useState(false)
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [exportOpen, setExportOpen] = useState(false)
  const [tableQuery, setTableQuery] = useState('')
  const [tip, setTip] = useState<{ x: number; y: number; word: string } | null>(null)
  const [placedCount, setPlacedCount] = useState(0)
  const cloudRef = useRef<HTMLDivElement>(null)
  const exportRef = useRef<HTMLDivElement>(null)

  const runsQuery = useQuery({
    queryKey: ['dataRuns'],
    queryFn: async () => (await dataApi.getRuns()).data.runs,
    staleTime: 60000,
  })
  // 「最近一次采集」：取有评论的最近批次，批次为空时词云无可分析内容
  const lastRun = useMemo(() => {
    const runs = (runsQuery.data ?? [])
      .filter((run) => run.kind === 'run' && run.comments > 0)
      .sort((a, b) => (b.started_at ?? '').localeCompare(a.started_at ?? ''))
    return runs[0] ?? null
  }, [runsQuery.data])

  const statsParams = useMemo(() => {
    const params: Record<string, string | number | boolean> = { top: 500 }
    if (platform) params.platform = platform
    if (includeSub) params.include_sub = true
    if (scope === 'last' && lastRun) {
      params.run_id = lastRun.id
    } else if (scope === '7d' || scope === '30d') {
      const days = scope === '7d' ? 7 : 30
      params.since = new Date(Date.now() - days * 86400000).toISOString()
    }
    return params
  }, [scope, lastRun, platform, includeSub])

  const statsQuery = useQuery({
    queryKey: ['wordcloudStats', statsParams],
    queryFn: async () => (await wordcloudApi.stats(statsParams)).data,
    enabled: scope !== 'last' || Boolean(lastRun),
    staleTime: 30000,
  })

  const relatedQuery = useQuery({
    queryKey: ['wordcloudRelated', selected, statsParams],
    queryFn: async () =>
      (await wordcloudApi.related({ word: selected ?? '', ...statsParams, limit: 50 })).data,
    enabled: relOpen && Boolean(selected),
    staleTime: 0,
  })

  const words = statsQuery.data?.words ?? []
  const totalComments = statsQuery.data?.total_comments ?? 0
  const statOf = useCallback(
    (word: string | null): (WordcloudWordStat & { rank: number }) | null => {
      if (!word) return null
      const index = words.findIndex((item) => item.word === word)
      return index >= 0 ? { ...words[index], rank: index + 1 } : null
    },
    [words],
  )
  const selectedStat = statOf(selected)
  const maxCount = words[0]?.count ?? 0

  const scopeLabel = useMemo(() => {
    if (scope === 'all') return t('wordcloud.scopeAll')
    if (scope === 'last') {
      const when = lastRun?.started_at
        ? new Date(lastRun.started_at).toLocaleString(locale, {
            month: '2-digit',
            day: '2-digit',
            hour: '2-digit',
            minute: '2-digit',
          })
        : ''
      return `${t('wordcloud.scopeLast')}${when ? ` · ${when}` : ''}`
    }
    return scope === '7d' ? t('wordcloud.scope7d') : t('wordcloud.scope30d')
  }, [scope, lastRun, locale, t])

  const platformLabel = platform
    ? tc(`platform.${platform}`)
    : t('wordcloud.allPlatforms')

  // 螺旋排版：移植自已确认的原型（角度 0.34 / 半径 1.05 / 椭圆 1.38×0.82）
  const renderCloud = useCallback(() => {
    const el = cloudRef.current
    if (!el) return
    const width = el.clientWidth
    const height = el.clientHeight
    if (!width || !height) return
    el.textContent = ''
    const list = words.slice(0, settings.maxWords)
    if (list.length === 0 || maxCount === 0) return
    const sizeScale = Math.max(0.7, Math.min(1, Math.sqrt((width * height) / 441664)))
    const minFont = settings.minFont * sizeScale
    const maxFont = settings.maxFont * sizeScale
    const placed: Array<{ x: number; y: number; w: number; h: number }> = []
    const frag = document.createDocumentFragment()
    const nodes: HTMLSpanElement[] = []
    list.forEach((item, index) => {
      const span = document.createElement('span')
      span.className = cn(
        'absolute cursor-default select-none whitespace-nowrap transition-colors',
        index < 3
          ? 'font-bold text-[rgb(var(--wc-accent))] dark:text-[rgb(var(--wc-accent))]'
          : index < 10
            ? 'text-ink'
            : index < 26
              ? 'text-ink-muted'
              : 'font-normal text-ink-faint',
      )
      span.dataset.word = item.word
      span.textContent = item.word
      const ratio = Math.pow(item.count / maxCount, 0.62)
      span.style.fontSize = `${Math.round(minFont + ratio * (maxFont - minFont))}px`
      span.style.visibility = 'hidden'
      frag.appendChild(span)
      nodes.push(span)
    })
    el.appendChild(frag)
    const cx = width / 2
    const cy = height / 2
    let placedCount = 0
    nodes.forEach((span) => {
      const w = span.offsetWidth
      const h = span.offsetHeight
      if (w > width - 12 || h > height - 12) {
        span.style.display = 'none'
        return
      }
      let found = false
      let angle = 0
      let radius = 0
      for (let i = 0; i < 3200; i++) {
        const x = cx + radius * Math.cos(angle) * 1.38 - w / 2
        const y = cy + radius * Math.sin(angle) * 0.82 - h / 2
        const collides = placed.some(
          (rect) =>
            !(
              x + w + 3 <= rect.x ||
              rect.x + rect.w + 3 <= x ||
              y + h + 3 <= rect.y ||
              rect.y + rect.h + 3 <= y
            ),
        )
        if (x >= 5 && y >= 5 && x + w <= width - 5 && y + h <= height - 5 && !collides) {
          span.style.left = `${x}px`
          span.style.top = `${y}px`
          span.style.visibility = 'visible'
          placed.push({ x, y, w, h })
          found = true
          placedCount++
          break
        }
        angle += 0.34
        radius += 1.05
        if (radius > Math.max(width, height) * 1.1) break
      }
      if (!found) span.style.display = 'none'
    })
    setPlacedCount((prev) => (prev === placedCount ? prev : placedCount))
  }, [words, settings.maxWords, settings.minFont, settings.maxFont, maxCount])

  useEffect(() => {
    renderCloud()
  }, [renderCloud])

  useEffect(() => {
    const el = cloudRef.current
    if (!el || typeof ResizeObserver === 'undefined') return
    let timer: number | undefined
    const observer = new ResizeObserver(() => {
      window.clearTimeout(timer)
      timer = window.setTimeout(renderCloud, 120)
    })
    observer.observe(el)
    return () => {
      observer.disconnect()
      window.clearTimeout(timer)
    }
  }, [renderCloud])

  useEffect(() => {
    if (!exportOpen) return
    const onClick = (event: MouseEvent) => {
      if (exportRef.current && !exportRef.current.contains(event.target as Node)) {
        setExportOpen(false)
      }
    }
    document.addEventListener('mousedown', onClick)
    return () => document.removeEventListener('mousedown', onClick)
  }, [exportOpen])

  const tableWords = useMemo(() => {
    const needle = tableQuery.trim().toLowerCase()
    if (!needle) return words
    return words.filter((item) => item.word.toLowerCase().includes(needle))
  }, [words, tableQuery])

  const handleExportJson = () => {
    if (!statsQuery.data) return
    downloadFile(
      `wordcloud-${new Date().toISOString().slice(0, 10)}.json`,
      JSON.stringify(
        {
          generated_at: statsQuery.data.generated_at,
          total_comments: statsQuery.data.total_comments,
          works: statsQuery.data.works,
          words: statsQuery.data.words,
        },
        null,
        2,
      ),
      'application/json',
    )
    setExportOpen(false)
  }

  const handleExportCsv = (list: WordcloudWordStat[] = words) => {
    const rows = [['rank', 'word', 'count', 'works'].join(',')]
    list.forEach((item, index) => {
      rows.push([index + 1, csvEscape(item.word), item.count, item.works].join(','))
    })
    downloadFile(
      `wordcloud-${new Date().toISOString().slice(0, 10)}.csv`,
      '\uFEFF' + rows.join('\r\n'),
      'text/csv;charset=utf-8',
    )
    setExportOpen(false)
  }

  const handleCopyTop = async () => {
    try {
      await navigator.clipboard.writeText(words.slice(0, 30).map((item) => item.word).join('、'))
      toast.success(t('wordcloud.copied', { count: Math.min(30, words.length) }))
    } catch {
      toast.error(t('wordcloud.copyFailed'))
    }
    setExportOpen(false)
  }

  const isEmpty = statsQuery.isSuccess && words.length === 0
  const top10 = words.slice(0, 10)

  const scopeChipClass =
    'inline-flex h-7 items-center gap-1.5 rounded-lg border border-line bg-app-surface-2 px-2.5 text-[11.5px] text-ink hover:border-line-strong'

  return (
    <section className="flex min-h-0 flex-1 flex-col gap-3" data-testid="wordcloud-view">
      {/* 范围与操作条 */}
      <div className="flex flex-none flex-wrap items-center gap-2">
        <Select value={scope} onValueChange={(value) => setScope(value as Scope)}>
          <SelectTrigger className={cn('w-auto gap-1.5', scopeChipClass)} aria-label={t('wordcloud.scopeLabel')}>
            <span>{scopeLabel}</span>
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">{t('wordcloud.scopeAll')}</SelectItem>
            <SelectItem value="last" disabled={!lastRun}>
              {t('wordcloud.scopeLast')}
              {lastRun ? '' : ` · ${t('wordcloud.noRuns')}`}
            </SelectItem>
            <SelectItem value="7d">{t('wordcloud.scope7d')}</SelectItem>
            <SelectItem value="30d">{t('wordcloud.scope30d')}</SelectItem>
          </SelectContent>
        </Select>
        <Select value={platform} onValueChange={setPlatform}>
          <SelectTrigger className={cn('w-auto gap-1.5', scopeChipClass)} aria-label={t('wordcloud.platformLabel')}>
            <span>{platformLabel}</span>
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all-none">{t('wordcloud.allPlatforms')}</SelectItem>
            {WORDCLOUD_PLATFORMS.map((code) => (
              <SelectItem key={code} value={code}>
                {tc(`platform.${code}`)}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <label className="flex h-7 items-center gap-1.5 text-[11.5px] text-ink-muted">
          <Switch checked={includeSub} onCheckedChange={setIncludeSub} aria-label={t('wordcloud.includeSub')} />
          {t('wordcloud.includeSub')}
        </label>
        {statsQuery.data && (
          <span className="num text-[11px] text-ink-faint">
            {t('wordcloud.scopeInfo', {
              comments: formatNumber(statsQuery.data.total_comments),
              works: formatNumber(statsQuery.data.works),
            })}
          </span>
        )}
        <div className="ml-auto flex items-center gap-1.5">
          <Button variant="outline" size="sm" className="h-7 px-2.5 text-[11.5px]" onClick={() => void statsQuery.refetch()}>
            <RotateCw className="h-3 w-3" />
            {t('wordcloud.regen')}
          </Button>
          <div className="relative" ref={exportRef}>
            <Button
              variant="outline"
              size="sm"
              className="h-7 px-2.5 text-[11.5px]"
              aria-haspopup="menu"
              aria-expanded={exportOpen}
              onClick={() => setExportOpen((open) => !open)}
            >
              <Download className="h-3 w-3" />
              {t('wordcloud.export')}
            </Button>
            {exportOpen && (
              <div
                role="menu"
                className="absolute right-0 top-8 z-30 w-48 overflow-hidden rounded-lg border border-line bg-app-surface py-1 shadow-lg"
              >
                <button
                  type="button"
                  role="menuitem"
                  className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-[12px] text-ink hover:bg-app-surface-3"
                  onClick={handleExportJson}
                >
                  <FileJson className="h-3.5 w-3.5 text-ink-muted" />
                  {t('wordcloud.exportJson')}
                </button>
                <button
                  type="button"
                  role="menuitem"
                  className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-[12px] text-ink hover:bg-app-surface-3"
                  onClick={() => handleExportCsv()}
                >
                  <FileSpreadsheet className="h-3.5 w-3.5 text-ink-muted" />
                  {t('wordcloud.exportCsv')}
                </button>
                <div className="my-1 h-px bg-line" />
                <button
                  type="button"
                  role="menuitem"
                  className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-[12px] text-ink hover:bg-app-surface-3"
                  onClick={() => void handleCopyTop()}
                >
                  <Copy className="h-3.5 w-3.5 text-ink-muted" />
                  {t('wordcloud.copyTop', { count: 30 })}
                </button>
              </div>
            )}
          </div>
        </div>
      </div>

      {statsQuery.isLoading || (scope === 'last' && !lastRun && runsQuery.isLoading) ? (
        <div className="grid min-h-0 flex-1 items-stretch gap-3 lg:grid-cols-[minmax(0,1fr)_318px]">
          <div className="panel flex flex-col p-3">
            <div className="h-4 w-24 animate-pulse rounded bg-app-surface-3" />
            <div className="flex flex-1 items-center justify-center gap-3 py-16">
              <div className="h-7 w-16 animate-pulse rounded-full bg-app-surface-3" />
              <div className="h-10 w-24 animate-pulse rounded-full bg-app-surface-3" />
              <div className="h-6 w-14 animate-pulse rounded-full bg-app-surface-3" />
              <div className="h-8 w-20 animate-pulse rounded-full bg-app-surface-3" />
              <div className="h-5 w-12 animate-pulse rounded-full bg-app-surface-3" />
            </div>
          </div>
          <div className="panel flex flex-col gap-2 p-3">
            {Array.from({ length: 10 }).map((_, index) => (
              <div key={index} className="flex items-center gap-2">
                <div className="h-3 w-5 animate-pulse rounded bg-app-surface-3" />
                <div className="h-3 flex-1 animate-pulse rounded bg-app-surface-3" />
                <div className="h-3 w-8 animate-pulse rounded bg-app-surface-3" />
              </div>
            ))}
          </div>
        </div>
      ) : statsQuery.isError ? (
        <section className="panel flex flex-1 flex-col items-center justify-center gap-2 py-16 text-center">
          <Cloud className="h-5 w-5 text-ink-faint" />
          <p className="text-[12.5px] text-ink-muted">{getApiErrorMessage(statsQuery.error)}</p>
          <Button variant="outline" size="sm" className="mt-1" onClick={() => void statsQuery.refetch()}>
            <RotateCw className="h-3.5 w-3.5" />
            {t('wordcloud.retry')}
          </Button>
        </section>
      ) : isEmpty ? (
        <section className="panel flex flex-1 flex-col items-center justify-center gap-2 py-16 text-center">
          <span className="flex h-10 w-10 items-center justify-center rounded-full bg-app-surface-3 text-ink-muted">
            <Cloud className="h-4 w-4" />
          </span>
          <p className="text-[12.5px] font-medium text-ink">{t('wordcloud.empty')}</p>
          <p className="max-w-md text-[11.5px] leading-5 text-ink-muted">{t('wordcloud.emptyHint')}</p>
        </section>
      ) : (
        <div className="grid min-h-0 flex-1 items-stretch gap-3 lg:grid-cols-[minmax(0,1fr)_318px]">
          {/* 词云卡 */}
          <div className={cn('panel relative flex min-h-0 flex-col overflow-hidden', PALETTE_CLASS[settings.palette])}>
            <div className="flex flex-none items-center gap-2 border-b border-line px-3.5 py-2">
              <h3 className="flex items-center gap-2 text-[12.5px] font-semibold text-ink">
                {t('wordcloud.view')}
                <span className="rounded-full border border-[rgb(var(--wc-accent)/0.25)] bg-[rgb(var(--wc-accent)/0.1)] px-1.5 text-[9.5px] font-semibold leading-[15px] text-[rgb(var(--wc-accent))]">
                  {t('wordcloud.tag', { count: Math.min(settings.maxWords, words.length) })}
                </span>
              </h3>
              <span className="hidden text-[10.5px] text-ink-faint sm:inline">{t('wordcloud.exp')}</span>
              <div className="ml-auto flex items-center gap-1.5">
                <div className="relative">
                  <Search className="pointer-events-none absolute left-2 top-1/2 h-3 w-3 -translate-y-1/2 text-ink-faint" />
                  <input
                    type="text"
                    value={query}
                    onChange={(event) => setQuery(event.target.value)}
                    placeholder={t('wordcloud.findPlaceholder')}
                    className="h-[26px] w-36 rounded-lg border border-line bg-app-surface-2 pl-6 pr-6 text-[11.5px] text-ink placeholder:text-ink-faint focus:border-line-strong focus:outline-none"
                  />
                  {query && (
                    <button
                      type="button"
                      aria-label={t('wordcloud.clearFind')}
                      className="absolute right-1.5 top-1/2 -translate-y-1/2 text-ink-faint hover:text-ink"
                      onClick={() => setQuery('')}
                    >
                      <X className="h-3 w-3" />
                    </button>
                  )}
                </div>
                <Button
                  variant="ghost"
                  size="icon"
                  className="h-[26px] w-7"
                  title={t('wordcloud.wordTable')}
                  aria-label={t('wordcloud.wordTable')}
                  onClick={() => setTableOpen(true)}
                >
                  <Table2 className="h-3.5 w-3.5" />
                </Button>
                <Button
                  variant="ghost"
                  size="icon"
                  className="h-[26px] w-7"
                  title={t('wordcloud.settingsTitle')}
                  aria-label={t('wordcloud.settingsTitle')}
                  onClick={() => setSettingsOpen(true)}
                >
                  <SlidersHorizontal className="h-3.5 w-3.5" />
                </Button>
              </div>
            </div>
            <div
              ref={cloudRef}
              data-testid="wordcloud-cloud"
              className="relative m-2.5 min-h-[300px] flex-1 overflow-hidden rounded-lg lg:min-h-0"
              style={BG_STYLE[settings.bg] ? { backgroundColor: BG_STYLE[settings.bg] } : undefined}
              onMouseOver={(event) => {
                const span = (event.target as HTMLElement).closest('[data-word]')
                const word = span?.getAttribute('data-word')
                if (!word) return
                const item = words.find((entry) => entry.word === word)
                if (!item || !totalComments) return
                setTip({ x: event.clientX, y: event.clientY, word })
              }}
              onMouseMove={(event) => {
                setTip((prev) => (prev ? { ...prev, x: event.clientX, y: event.clientY } : prev))
              }}
              onMouseOut={(event) => {
                if ((event.target as HTMLElement).closest('[data-word]')) setTip(null)
              }}
              onClick={(event) => {
                const word = (event.target as HTMLElement).closest('[data-word]')?.getAttribute('data-word')
                if (word) setSelected(word === selected ? null : word)
              }}
            />
            <div className="flex flex-none flex-wrap items-center gap-3 border-t border-line px-3.5 py-1.5 text-[10.5px] text-ink-faint">
              <span className="num">
                {t('wordcloud.footWords', { count: placedCount })}
              </span>
              <span className="h-2.5 w-px bg-line" />
              <span className="num">{t('wordcloud.footTime', { time: formatTime(statsQuery.data?.generated_at ?? 0, locale) })}</span>
              <span className="h-2.5 w-px bg-line" />
              <span>
                {t('wordcloud.footSample', {
                  sample: includeSub
                    ? t('wordcloud.sampleWithReplies')
                    : t('wordcloud.sampleTopLevel'),
                })}
              </span>
              <span className="ml-auto hidden items-center gap-1 md:flex">
                <Info className="h-3 w-3" />
                {t('wordcloud.footTip')}
              </span>
            </div>
          </div>

          {/* 右栏：TOP 10 + 选中词详情 */}
          <aside className="panel flex min-h-0 flex-col overflow-hidden p-3" data-testid="wordcloud-side">
            <div className="flex flex-none items-baseline gap-2">
              <h3 className="text-[12.5px] font-semibold text-ink">{t('wordcloud.top10')}</h3>
              <span className="text-[10px] text-ink-faint">{t('wordcloud.byCount')}</span>
              <button
                type="button"
                className="ml-auto flex items-center gap-1 text-[10.5px] text-ink-muted underline underline-offset-2 hover:text-ink"
                onClick={() => setTableOpen(true)}
              >
                {t('wordcloud.wordTable')}
                <ExternalLink className="h-3 w-3" />
              </button>
            </div>
            <ol className="mt-2 flex flex-col gap-0.5">
              {top10.map((item, index) => (
                <li key={item.word}>
                  <button
                    type="button"
                    data-testid="wordcloud-rank"
                    data-word={item.word}
                    onClick={() => setSelected(item.word === selected ? null : item.word)}
                    className={cn(
                      'flex w-full items-center gap-2 rounded-md px-1.5 py-1 text-left text-[12px] transition-colors',
                      item.word === selected ? 'bg-[rgb(var(--wc-accent)/0.09)]' : 'hover:bg-app-surface-3',
                      PALETTE_CLASS[settings.palette],
                    )}
                  >
                    <span className="num w-5 flex-none text-[10px] text-ink-faint">{String(index + 1).padStart(2, '0')}</span>
                    <span className="min-w-0 flex-1">
                      <b className="block truncate font-medium text-ink">{item.word}</b>
                      <span className="mt-0.5 block h-[3px] overflow-hidden rounded-full bg-app-surface-3">
                        <i
                          className="block h-full rounded-full bg-[rgb(var(--wc-accent)/0.55)]"
                          style={{ width: `${((item.count / (maxCount || 1)) * 100).toFixed(1)}%` }}
                        />
                      </span>
                    </span>
                    <span className="num flex-none text-[11px] text-ink-muted">{formatNumber(item.count)}</span>
                  </button>
                </li>
              ))}
            </ol>
            <p className="mt-2 flex-none text-[10px] leading-4 text-ink-faint">{t('wordcloud.sideNote')}</p>
            <div className="mt-2 flex-none rounded-lg border border-line bg-app-surface-2 p-2.5">
              {selectedStat ? (
                <>
                  <div className="flex items-baseline gap-1.5">
                    <b className="text-[15px] font-bold tracking-tight text-[rgb(var(--wc-accent))]">{selectedStat.word}</b>
                    <span className="num text-[10px] text-ink-faint">#{selectedStat.rank}</span>
                    <span className="num ml-auto rounded-full border border-line bg-app-surface px-1.5 text-[10px] leading-[17px] text-ink-muted">
                      {t('wordcloud.times', { count: selectedStat.count })}
                    </span>
                  </div>
                  <div className="mt-1.5 grid grid-cols-3 gap-px overflow-hidden rounded-md border border-line bg-line">
                    <div className="bg-app-surface px-2 py-1">
                      <span className="block text-[9.5px] text-ink-faint">{t('wordcloud.metricComments')}</span>
                      <span className="num block text-[12.5px] font-semibold text-ink">{formatNumber(selectedStat.count)}</span>
                    </div>
                    <div className="bg-app-surface px-2 py-1">
                      <span className="block text-[9.5px] text-ink-faint">{t('wordcloud.metricShare')}</span>
                      <span className="num block text-[12.5px] font-semibold text-ink">
                        {totalComments ? ((selectedStat.count / totalComments) * 100).toFixed(1) : '0.0'}
                        <small className="text-[9px] font-normal text-ink-faint">%</small>
                      </span>
                    </div>
                    <div className="bg-app-surface px-2 py-1">
                      <span className="block text-[9.5px] text-ink-faint">{t('wordcloud.metricWorks')}</span>
                      <span className="num block text-[12.5px] font-semibold text-ink">{formatNumber(selectedStat.works)}</span>
                    </div>
                  </div>
                  <button
                    type="button"
                    data-testid="wordcloud-related"
                    className="mt-2 flex w-full items-center justify-center gap-1.5 rounded-md border border-[rgb(var(--wc-accent)/0.35)] bg-[rgb(var(--wc-accent)/0.08)] py-1.5 text-[11.5px] font-medium text-[rgb(var(--wc-accent))] hover:bg-[rgb(var(--wc-accent)/0.14)]"
                    onClick={() => setRelOpen(true)}
                  >
                    {t('wordcloud.viewRelated')}
                    <ExternalLink className="h-3 w-3" />
                  </button>
                </>
              ) : (
                <p className="py-2 text-center text-[11px] text-ink-faint">{t('wordcloud.pickWord')}</p>
              )}
            </div>
          </aside>
        </div>
      )}

      {/* hover 提示 */}
      {tip && (
        <div
          className="pointer-events-none fixed z-50 rounded-md bg-ink px-2 py-1 text-[10.5px] text-app-surface"
          style={{ left: tip.x + 12, top: tip.y + 14 }}
        >
          <b className="num font-semibold">
            {formatNumber(words.find((item) => item.word === tip.word)?.count ?? 0)}
          </b>{' '}
          {t('wordcloud.tipTimes', {
            share: totalComments
              ? (((words.find((item) => item.word === tip.word)?.count ?? 0) / totalComments) * 100).toFixed(1)
              : '0.0',
          })}
        </div>
      )}

      {/* 词频明细 */}
      <Dialog open={tableOpen} onOpenChange={setTableOpen}>
        <DialogContent className={cn('flex max-h-[86vh] max-w-3xl flex-col overflow-hidden p-0', PALETTE_CLASS[settings.palette])}>
          <DialogHeader className="border-b border-line px-5 py-3">
            <DialogTitle className="text-[14px]">{t('wordcloud.tableTitle')}</DialogTitle>
            <DialogDescription className="num text-[11px]">
              {t('wordcloud.tableSub', {
                comments: formatNumber(totalComments),
                words: formatNumber(words.length),
              })}
            </DialogDescription>
          </DialogHeader>
          <div className="flex flex-none items-center gap-2 px-5 py-2.5">
            <div className="relative flex-1">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-faint" />
              <input
                type="text"
                value={tableQuery}
                onChange={(event) => setTableQuery(event.target.value)}
                placeholder={t('wordcloud.tableFind')}
                className="h-8 w-full rounded-lg border border-line bg-app-surface-2 pl-8 pr-3 text-[12px] text-ink placeholder:text-ink-faint focus:border-line-strong focus:outline-none"
              />
            </div>
            <Button variant="outline" size="sm" className="h-8" onClick={() => handleExportCsv(tableWords)}>
              <Download className="h-3.5 w-3.5" />
              {t('wordcloud.exportCsv')}
            </Button>
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto px-5 pb-2">
            <table className="w-full text-[12px]">
              <thead className="sticky top-0 bg-app-surface text-left text-[10.5px] text-ink-faint">
                <tr>
                  <th className="w-12 py-1.5 font-normal">{t('wordcloud.thRank')}</th>
                  <th className="py-1.5 font-normal">{t('wordcloud.thWord')}</th>
                  <th className="py-1.5 text-right font-normal">{t('wordcloud.thCount')}</th>
                  <th className="py-1.5 text-right font-normal">{t('wordcloud.thShare')}</th>
                  <th className="py-1.5 text-right font-normal">{t('wordcloud.thWorks')}</th>
                </tr>
              </thead>
              <tbody>
                {tableWords.map((item, index) => (
                  <tr
                    key={item.word}
                    className="cursor-default border-t border-line hover:bg-app-surface-3"
                    onClick={() => {
                      setSelected(item.word)
                      setTableOpen(false)
                    }}
                  >
                    <td className="num py-1.5 text-ink-faint">{index + 1}</td>
                    <td className="py-1.5 font-medium text-ink">{item.word}</td>
                    <td className="num py-1.5 text-right text-ink">{formatNumber(item.count)}</td>
                    <td className="num py-1.5 text-right text-ink-muted">
                      {totalComments ? ((item.count / totalComments) * 100).toFixed(1) : '0.0'}%
                    </td>
                    <td className="num py-1.5 text-right text-ink-muted">{formatNumber(item.works)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="flex flex-none items-center gap-1.5 border-t border-line px-5 py-2 text-[10.5px] text-ink-faint">
            <Info className="h-3 w-3" />
            {t('wordcloud.footTip')}
          </p>
        </DialogContent>
      </Dialog>

      {/* 相关评论 */}
      <Dialog open={relOpen} onOpenChange={setRelOpen}>
        <DialogContent className={cn('flex max-h-[86vh] max-w-2xl flex-col overflow-hidden p-0', PALETTE_CLASS[settings.palette])}>
          <DialogHeader className="border-b border-line px-5 py-3">
            <DialogTitle className="text-[14px]">
              {t('wordcloud.relatedTitle', { word: selected ?? '' })}
            </DialogTitle>
            <DialogDescription className="num text-[11px]">
              {t('wordcloud.relatedSub', { total: formatNumber(relatedQuery.data?.total ?? 0) })}
            </DialogDescription>
          </DialogHeader>
          <div className="min-h-0 flex-1 overflow-y-auto px-5 py-3">
            {relatedQuery.isLoading ? (
              <div className="flex items-center justify-center gap-2 py-10 text-[12px] text-ink-muted">
                <Loader2 className="h-4 w-4 animate-spin" />
                {t('wordcloud.loading')}
              </div>
            ) : (relatedQuery.data?.items ?? []).length === 0 ? (
              <p className="py-10 text-center text-[12px] text-ink-muted">{t('wordcloud.relatedEmpty')}</p>
            ) : (
              <div className="flex flex-col gap-2">
                {(relatedQuery.data?.items ?? []).map((item) => {
                  const needle = selected ?? ''
                  const content = item.content
                  const at = needle ? content.indexOf(needle) : -1
                  return (
                    <div key={item.id || `${item.platform}-${item.note_id}-${at}`} className="rounded-lg border border-line bg-app-surface p-2.5">
                      <p className="text-[12.5px] leading-6 text-ink">
                        {at >= 0 ? (
                          <>
                            {content.slice(0, at)}
                            <mark className="rounded-[3px] bg-[rgb(var(--wc-accent)/0.16)] px-0.5 text-[rgb(var(--wc-accent))]">
                              {needle}
                            </mark>
                            {content.slice(at + needle.length)}
                          </>
                        ) : (
                          content
                        )}
                      </p>
                      <div className="mt-1 flex items-center gap-2 text-[10.5px] text-ink-faint">
                        <span className="truncate">{item.author || t('wordcloud.anonymous')}</span>
                        <span className="h-2.5 w-px bg-line" />
                        <span>{tc(`platform.${item.platform}`, { defaultValue: item.platform })}</span>
                        <span className="num ml-auto">
                          {item.likes > 0 ? t('wordcloud.likes', { count: item.likes }) : ''}
                        </span>
                      </div>
                    </div>
                  )
                })}
              </div>
            )}
          </div>
          <p className="flex flex-none items-center gap-1.5 border-t border-line px-5 py-2 text-[10.5px] text-ink-faint">
            <Info className="h-3 w-3" />
            {t('wordcloud.relFromLocal')}
          </p>
        </DialogContent>
      </Dialog>

      {/* 词云设置 */}
      <Dialog open={settingsOpen} onOpenChange={setSettingsOpen}>
        <DialogContent className="max-w-md p-0">
          <DialogHeader className="border-b border-line px-5 py-3">
            <DialogTitle className="text-[14px]">{t('wordcloud.settingsTitle')}</DialogTitle>
            <DialogDescription className="text-[11px]">
              {t('wordcloud.settingsDesc')}
            </DialogDescription>
          </DialogHeader>
          <SettingsForm
            initial={settings}
            onCancel={() => setSettingsOpen(false)}
            onSave={(next) => {
              setSettings(next)
              saveSettings(next)
              setSettingsOpen(false)
            }}
          />
        </DialogContent>
      </Dialog>
    </section>
  )
}

function Stepper({
  value,
  min,
  max,
  onChange,
  label,
}: {
  value: number
  min: number
  max: number
  onChange: (value: number) => void
  label: string
}) {
  return (
    <span className="inline-flex items-center overflow-hidden rounded-lg border border-line bg-app-surface-2">
      <button
        type="button"
        aria-label={`${label} -1`}
        className="flex h-7 w-7 items-center justify-center text-ink-muted hover:bg-app-surface-3 hover:text-ink disabled:opacity-40"
        disabled={value <= min}
        onClick={() => onChange(value - 1)}
      >
        <Minus className="h-3 w-3" />
      </button>
      <span className="num w-9 text-center text-[12px] text-ink">{value}</span>
      <button
        type="button"
        aria-label={`${label} +1`}
        className="flex h-7 w-7 items-center justify-center text-ink-muted hover:bg-app-surface-3 hover:text-ink disabled:opacity-40"
        disabled={value >= max}
        onClick={() => onChange(value + 1)}
      >
        <Plus className="h-3 w-3" />
      </button>
    </span>
  )
}

function SettingsForm({
  initial,
  onSave,
  onCancel,
}: {
  initial: WcSettings
  onSave: (settings: WcSettings) => void
  onCancel: () => void
}) {
  const { t } = useTranslation('download')
  const [draft, setDraft] = useState<WcSettings>(initial)
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault()
        onSave(draft)
      }}
    >
      <div className="flex flex-col gap-3 px-5 py-3">
        <div className="flex items-center justify-between gap-3">
          <div>
            <b className="block text-[12.5px] text-ink">{t('wordcloud.maxWords')}</b>
            <span className="text-[10.5px] text-ink-muted">{t('wordcloud.maxWordsHint')}</span>
          </div>
          <Stepper
            label={t('wordcloud.maxWords')}
            value={draft.maxWords}
            min={30}
            max={200}
            onChange={(maxWords) => setDraft((prev) => ({ ...prev, maxWords }))}
          />
        </div>
        <div className="flex items-center justify-between gap-3">
          <div>
            <b className="block text-[12.5px] text-ink">{t('wordcloud.fontRange')}</b>
            <span className="text-[10.5px] text-ink-muted">{t('wordcloud.fontRangeHint')}</span>
          </div>
          <div className="flex items-center gap-1.5">
            <Stepper
              label={t('wordcloud.minFont')}
              value={draft.minFont}
              min={10}
              max={40}
              onChange={(minFont) =>
                setDraft((prev) => ({ ...prev, minFont, maxFont: Math.max(prev.maxFont, minFont + 8) }))
              }
            />
            <Stepper
              label={t('wordcloud.maxFont')}
              value={draft.maxFont}
              min={40}
              max={120}
              onChange={(maxFont) =>
                setDraft((prev) => ({ ...prev, maxFont, minFont: Math.min(prev.minFont, maxFont - 8) }))
              }
            />
          </div>
        </div>
        <div className="flex items-center justify-between gap-3">
          <div>
            <b className="block text-[12.5px] text-ink">{t('wordcloud.palette')}</b>
            <span className="text-[10.5px] text-ink-muted">{t('wordcloud.paletteHint')}</span>
          </div>
          <div className="flex gap-1.5">
            {(['ink', 'indigo', 'sand'] as const).map((option) => (
              <button
                key={option}
                type="button"
                onClick={() => setDraft((prev) => ({ ...prev, palette: option }))}
                className={cn(
                  'flex items-center gap-1.5 rounded-lg border px-2 py-1 text-[11px] transition-colors',
                  draft.palette === option
                    ? 'border-line-strong bg-app-surface-3 font-medium text-ink'
                    : 'border-line text-ink-muted hover:text-ink',
                )}
              >
                <i className={cn('h-2.5 w-2.5 rounded-full', PALETTE_DOT[option])} />
                {t(`wordcloud.palette_${option}`)}
              </button>
            ))}
          </div>
        </div>
        <div className="flex items-center justify-between gap-3">
          <div>
            <b className="block text-[12.5px] text-ink">{t('wordcloud.bg')}</b>
            <span className="text-[10.5px] text-ink-muted">{t('wordcloud.bgHint')}</span>
          </div>
          <div className="flex gap-1.5">
            {(['auto', 'paper', 'ink'] as const).map((option) => (
              <button
                key={option}
                type="button"
                onClick={() => setDraft((prev) => ({ ...prev, bg: option }))}
                className={cn(
                  'rounded-lg border px-2 py-1 text-[11px] transition-colors',
                  draft.bg === option
                    ? 'border-line-strong bg-app-surface-3 font-medium text-ink'
                    : 'border-line text-ink-muted hover:text-ink',
                )}
              >
                {t(`wordcloud.bg_${option}`)}
              </button>
            ))}
          </div>
        </div>
      </div>
      <DialogFooter className="border-t border-line px-5 py-3">
        <Button type="button" variant="outline" size="sm" onClick={onCancel}>
          {t('wordcloud.cancel')}
        </Button>
        <Button type="submit" size="sm">
          {t('wordcloud.save')}
        </Button>
      </DialogFooter>
    </form>
  )
}

const PALETTE_DOT: Record<Palette, string> = {
  ink: 'bg-[rgb(58_95_138)]',
  indigo: 'bg-[rgb(62_88_190)]',
  sand: 'bg-[rgb(146_102_30)]',
}
