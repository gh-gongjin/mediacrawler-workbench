import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  ArrowLeftRight,
  BookOpen,
  ChevronLeft,
  ChevronRight,
  Columns2,
  Eye,
  Film,
  Languages,
  List,
  Loader2,
  Maximize2,
  Minimize2,
  Minus,
  Pause,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Rows3,
  SlidersHorizontal,
  Sparkles,
  Square,
  X,
} from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogTitle } from '@/components/ui/dialog'
import {
  galleryApi,
  proxySourceImageUrl,
  sourcePluginsApi,
  type ComicTranslateConfig,
  type ComicTranslatePageResult,
} from '@/lib/workbenchExtensionsApi'
import { cn } from '@/lib/utils'

export interface ComicPageItem {
  index: number
  url?: string
  token?: string
  width?: number
  height?: number
}

export interface ComicChapterOption {
  id: string
  title: string
}

export interface ComicReaderState {
  itemKey: string
  title: string
  sourceId?: string
  itemId?: string
  chapterId?: string
  chapters?: ComicChapterOption[]
  chapterIndex?: number
  pageItems: ComicPageItem[]
  hasResolveImage?: boolean
  initialPage?: number
  initialMode?: 'single' | 'double' | 'webtoon'
  loading?: boolean
}

type ComicTheme = 'black' | 'zinc' | 'paper'
type ComicMode = 'single' | 'double' | 'webtoon'
type FitMode = 'height' | 'width' | 'orig'

interface ComicReaderPrefs {
  theme: ComicTheme
  mode: ComicMode
  fit: FitMode
  rtl: boolean
  coverOffset: boolean
  gutterShadow: boolean
  webtoonWidth: number
  webtoonGap: boolean
  showFilmstrip: boolean
  brightness: number
  contrast: number
  warmth: number
  autoPlaySec: number
}

const PREFS_KEY = 'mwb_private_comic_reader_prefs_v2'

const DEFAULT_PREFS: ComicReaderPrefs = {
  theme: 'black',
  mode: 'single',
  fit: 'height',
  rtl: false,
  coverOffset: true,
  gutterShadow: true,
  webtoonWidth: 860,
  webtoonGap: false,
  showFilmstrip: true,
  brightness: 100,
  contrast: 100,
  warmth: 0,
  autoPlaySec: 4,
}

function loadPrefs(): ComicReaderPrefs {
  try {
    const raw = localStorage.getItem(PREFS_KEY)
    if (!raw) return DEFAULT_PREFS
    return { ...DEFAULT_PREFS, ...(JSON.parse(raw) as Partial<ComicReaderPrefs>) }
  } catch {
    return DEFAULT_PREFS
  }
}

const THEME_CONFIG: Record<
  ComicTheme,
  {
    label: string
    stageBg: string
    hudBg: string
    panelBg: string
    border: string
    text: string
    muted: string
    pillActive: string
  }
> = {
  black: {
    label: '暗房纯黑',
    stageBg: 'bg-[#07080B]',
    hudBg: 'bg-[#12141A]/85 border-white/10 text-zinc-100',
    panelBg: 'bg-[#14161D] border-white/10 text-zinc-100',
    border: 'border-white/10',
    text: 'text-zinc-100',
    muted: 'text-zinc-400',
    pillActive: 'bg-white text-zinc-950 font-semibold',
  },
  zinc: {
    label: '炭灰护眼',
    stageBg: 'bg-[#16181D]',
    hudBg: 'bg-[#1E2129]/90 border-white/10 text-zinc-100',
    panelBg: 'bg-[#1E2129] border-white/10 text-zinc-100',
    border: 'border-white/10',
    text: 'text-zinc-100',
    muted: 'text-zinc-400',
    pillActive: 'bg-zinc-100 text-zinc-950 font-semibold',
  },
  paper: {
    label: '暖纸画册',
    stageBg: 'bg-[#ECE7DD]',
    hudBg: 'bg-[#FAF7F1]/92 border-stone-300/80 text-stone-900',
    panelBg: 'bg-[#FAF7F1] border-stone-300/80 text-stone-900',
    border: 'border-stone-300/80',
    text: 'text-stone-900',
    muted: 'text-stone-500',
    pillActive: 'bg-stone-900 text-stone-50 font-semibold',
  },
}

interface PrivateComicReaderDialogProps {
  state: ComicReaderState | null
  incognito?: boolean
  onClose: () => void
  onSelectChapter?: (chapterIndex: number) => void
}

export function PrivateComicReaderDialog({
  state,
  incognito = false,
  onClose,
  onSelectChapter,
}: PrivateComicReaderDialogProps) {
  const containerRef = useRef<HTMLDivElement>(null)
  const webtoonScrollRef = useRef<HTMLDivElement>(null)
  const filmstripRef = useRef<HTMLDivElement>(null)
  const pageNodeMapRef = useRef<Map<number, HTMLDivElement>>(new Map())

  const [prefs, setPrefs] = useState<ComicReaderPrefs>(loadPrefs)
  const [pageIdx, setPageIdx] = useState(0)
  const [zoom, setZoom] = useState(100)
  const [pan, setPan] = useState({ x: 0, y: 0 })
  const dragRef = useRef<{
    active: boolean
    moved: boolean
    startX: number
    startY: number
    originX: number
    originY: number
  }>({ active: false, moved: false, startX: 0, startY: 0, originX: 0, originY: 0 })
  const touchRef = useRef<{
    startX: number
    startY: number
    pinchStartDist: number
    pinchStartZoom: number
    isPinching: boolean
  }>({ startX: 0, startY: 0, pinchStartDist: 0, pinchStartZoom: 100, isPinching: false })

  const [showHud, setShowHud] = useState(true)
  const [drawerOpen, setDrawerOpen] = useState(false)
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [translatePanelOpen, setTranslatePanelOpen] = useState(false)
  const [isFullscreen, setIsFullscreen] = useState(false)
  const [autoPlay, setAutoPlay] = useState(false)
  const [toastMsg, setToastMsg] = useState('')
  const toastTimerRef = useRef<number | null>(null)

  // AI Comic Bubble Translation state
  const [translatedMap, setTranslatedMap] = useState<Record<number, ComicTranslatePageResult>>({})
  const [translatingSet, setTranslatingSet] = useState<Record<number, boolean>>({})
  const [showTranslated, setShowTranslated] = useState(true)
  const [translateError, setTranslateError] = useState('')
  const [translateCfg, setTranslateCfg] = useState<ComicTranslateConfig | null>(null)
  const [savingTranslateCfg, setSavingTranslateCfg] = useState(false)

  // Track natural aspect ratios for smart wide-spread detection
  const [wideMap, setWideMap] = useState<Record<number, boolean>>({})

  // Lazy image resolution state (for resolveImage plugins like ehentai / wnacg)
  const [resolvedUrls, setResolvedUrls] = useState<Record<number, string>>({})
  const [resolvingSet, setResolvingSet] = useState<Record<number, boolean>>({})
  const [errorSet, setErrorSet] = useState<Record<number, string>>({})
  const [retryNonce, setRetryNonce] = useState<Record<number, number>>({})
  const inFlightRef = useRef<Set<number>>(new Set())
  const preloadedUrlsRef = useRef<Set<string>>(new Set())

  const flashHint = useCallback((msg: string) => {
    setToastMsg(msg)
    if (toastTimerRef.current !== null) window.clearTimeout(toastTimerRef.current)
    toastTimerRef.current = window.setTimeout(() => setToastMsg(''), 1500)
  }, [])

  const updatePrefs = useCallback((patch: Partial<ComicReaderPrefs>) => {
    setPrefs((prev) => {
      const next = { ...prev, ...patch }
      try {
        localStorage.setItem(PREFS_KEY, JSON.stringify(next))
      } catch {
        // ignore
      }
      return next
    })
  }, [])

  const pageItems = state?.pageItems ?? []
  const totalPages = pageItems.length
  const safePageIdx = totalPages > 0 ? Math.min(Math.max(0, pageIdx), totalPages - 1) : 0
  const mode = prefs.mode
  const theme = THEME_CONFIG[prefs.theme]

  // Reset per-book/chapter state on session change
  const sessionKey = state ? `${state.itemKey}::${state.chapterId || ''}` : ''
  useEffect(() => {
    if (!state) return
    setResolvedUrls({})
    setResolvingSet({})
    setErrorSet({})
    setRetryNonce({})
    setWideMap({})
    setTranslatedMap({})
    setTranslatingSet({})
    setTranslateError('')
    setShowTranslated(true)
    inFlightRef.current.clear()
    preloadedUrlsRef.current.clear()
    setZoom(100)
    setPan({ x: 0, y: 0 })
    setAutoPlay(false)
    setPageIdx(state.initialPage ?? 0)
    if (state.initialMode) {
      updatePrefs({ mode: state.initialMode })
    }
  }, [sessionKey, state?.loading])

  // Persist reading progress to backend (cross-device sync)
  useEffect(() => {
    if (!state || state.loading || incognito || !state.itemKey || totalPages <= 0) return
    const timer = window.setTimeout(() => {
      void galleryApi
        .saveProgress(state.itemKey, {
          page: safePageIdx,
          total_pages: totalPages,
          mode,
        })
        .catch(() => {})
      if (state.chapters && state.chapters.length > 0 && state.sourceId && state.itemId) {
        const seriesKey = `${state.sourceId}:${state.itemId}`
        if (seriesKey !== state.itemKey) {
          void galleryApi
            .saveProgress(seriesKey, {
              page: safePageIdx,
              total_pages: totalPages,
              mode,
              chapter_index: state.chapterIndex ?? 0,
            })
            .catch(() => {})
        }
      }
    }, 350)
    return () => window.clearTimeout(timer)
  }, [state, incognito, safePageIdx, totalPages, mode])

  const getOriginalDisplayUrl = useCallback(
    (idx: number): string => {
      const item = pageItems[idx]
      const raw = resolvedUrls[idx] || item?.url || ''
      if (!raw) return ''
      const base =
        state?.sourceId && /^https?:\/\//i.test(raw)
          ? proxySourceImageUrl(state.sourceId, raw)
          : raw
      const nonce = retryNonce[idx]
      if (!nonce) return base
      return `${base}${base.includes('?') ? '&' : '?'}_r=${nonce}`
    },
    [pageItems, resolvedUrls, retryNonce, state?.sourceId],
  )

  const getDisplayUrl = useCallback(
    (idx: number): string => {
      if (showTranslated && translatedMap[idx]?.translated_url) {
        return `${translatedMap[idx].translated_url}&_t=${translatedMap[idx].cache_key}`
      }
      return getOriginalDisplayUrl(idx)
    },
    [getOriginalDisplayUrl, showTranslated, translatedMap],
  )

  useEffect(() => {
    if (!state) return
    void galleryApi
      .getTranslateConfig()
      .then((cfg) => setTranslateCfg(cfg))
      .catch(() => {})
  }, [state])

  const translateSinglePage = useCallback(
    async (idx: number, force = false) => {
      const origUrl = getOriginalDisplayUrl(idx)
      if (!origUrl) {
        flashHint('当前页图片尚未加载完成')
        return
      }
      setTranslateError('')
      setTranslatingSet((prev) => ({ ...prev, [idx]: true }))
      try {
        const res = await galleryApi.translatePage({
          image_url: origUrl,
          source_id: state?.sourceId || '',
          target_lang: translateCfg?.target_lang || 'zh-CN',
          layout_mode: translateCfg?.layout_mode || 'auto',
          style: translateCfg?.style || 'natural',
          force,
        })
        setTranslatedMap((prev) => ({ ...prev, [idx]: res }))
        setShowTranslated(true)
        flashHint(
          res.region_count > 0
            ? `第 ${idx + 1} 页汉化完成（${res.region_count} 处气泡${res.cached ? ' · 缓存' : ''}）`
            : `第 ${idx + 1} 页未检测到对白气泡`,
        )
      } catch (err: unknown) {
        const detail =
          (err as { response?: { data?: { detail?: string } }; message?: string })?.response?.data
            ?.detail ||
          (err as { message?: string })?.message ||
          'AI 汉化失败'
        setTranslateError(String(detail))
        setTranslatePanelOpen(true)
        flashHint('AI 汉化失败，请查看右侧设置')
      } finally {
        setTranslatingSet((prev) => ({ ...prev, [idx]: false }))
      }
    },
    [getOriginalDisplayUrl, state?.sourceId, translateCfg, flashHint],
  )

  const handleSaveTranslateConfig = async () => {
    if (!translateCfg) return
    setSavingTranslateCfg(true)
    try {
      const saved = await galleryApi.saveTranslateConfig(translateCfg)
      setTranslateCfg(saved)
      setTranslateError('')
      flashHint('AI 汉化设置已保存')
    } catch {
      flashHint('保存汉化设置失败')
    } finally {
      setSavingTranslateCfg(false)
    }
  }

  const resolvePage = useCallback(
    async (idx: number, retry = 0) => {
      if (!state || !state.sourceId || !state.itemId || !state.hasResolveImage) return
      if (idx < 0 || idx >= pageItems.length) return
      const item = pageItems[idx]
      if (!item || (item.url && retry === 0)) return
      if (retry === 0 && (resolvedUrls[idx] || inFlightRef.current.has(idx))) return

      inFlightRef.current.add(idx)
      setResolvingSet((prev) => ({ ...prev, [idx]: true }))
      setErrorSet((prev) => {
        if (!prev[idx]) return prev
        const next = { ...prev }
        delete next[idx]
        return next
      })
      try {
        const res = (await sourcePluginsApi.invoke(state.sourceId, 'resolveImage', {
          id: state.itemId,
          chapterId: state.chapterId || state.itemId,
          index: idx,
          token: item.token || String(idx),
          retry,
        })) as { url?: string } | null
        const url = String(res?.url || '').trim()
        if (url) {
          setResolvedUrls((prev) => ({ ...prev, [idx]: url }))
        } else {
          setErrorSet((prev) => ({ ...prev, [idx]: '未解析到原图地址' }))
        }
      } catch (err) {
        setErrorSet((prev) => ({
          ...prev,
          [idx]: err instanceof Error ? err.message : '原图解析失败',
        }))
      } finally {
        inFlightRef.current.delete(idx)
        setResolvingSet((prev) => ({ ...prev, [idx]: false }))
      }
    },
    [state, pageItems, resolvedUrls],
  )

  // Resolve + silently preload surrounding pages (current - 1 .. current + 4)
  useEffect(() => {
    if (!state || state.loading || totalPages === 0) return
    const ahead = mode === 'webtoon' ? 6 : mode === 'double' ? 5 : 4
    const targets: number[] = []
    for (let d = 0; d <= ahead; d++) {
      if (safePageIdx + d < totalPages) targets.push(safePageIdx + d)
    }
    if (safePageIdx - 1 >= 0) targets.push(safePageIdx - 1)

    for (const idx of targets) {
      if (state.hasResolveImage) {
        void resolvePage(idx)
      }
      const url = getDisplayUrl(idx)
      if (url && !preloadedUrlsRef.current.has(url)) {
        preloadedUrlsRef.current.add(url)
        const img = new Image()
        img.referrerPolicy = 'no-referrer'
        img.src = url
      }
    }
  }, [state, safePageIdx, totalPages, mode, resolvePage, getDisplayUrl])

  // Seamless Webtoon IntersectionObserver: auto-track active page & trigger lazy resolve
  useEffect(() => {
    if (mode !== 'webtoon' || !state || state.loading || totalPages === 0) return
    const root = webtoonScrollRef.current
    if (!root) return

    const io = new IntersectionObserver(
      (entries) => {
        let bestIdx: number | null = null
        let bestRatio = 0
        for (const entry of entries) {
          const idx = Number((entry.target as HTMLElement).dataset.pageIdx)
          if (!Number.isFinite(idx)) continue
          if (entry.isIntersecting) {
            if (state.hasResolveImage) {
              void resolvePage(idx)
              if (idx + 1 < totalPages) void resolvePage(idx + 1)
              if (idx + 2 < totalPages) void resolvePage(idx + 2)
            }
            if (entry.intersectionRatio >= bestRatio) {
              bestRatio = entry.intersectionRatio
              bestIdx = idx
            }
          }
        }
        if (bestIdx !== null) {
          setPageIdx((prev) => (prev === bestIdx ? prev : bestIdx!))
        }
      },
      { root, rootMargin: '400px 0px 800px 0px', threshold: [0.05, 0.35, 0.65] },
    )

    pageNodeMapRef.current.forEach((node) => io.observe(node))
    return () => io.disconnect()
  }, [mode, state, totalPages, resolvePage])

  // Smart double-page spread pairing with Cover Offset + Auto Wide-Spread solo
  const doublePair = useMemo(() => {
    if (mode !== 'double' || totalPages === 0) return []
    if (wideMap[safePageIdx]) return [safePageIdx]
    if (prefs.coverOffset && safePageIdx === 0) return [0]

    const base = prefs.coverOffset
      ? safePageIdx % 2 === 1
        ? safePageIdx
        : Math.max(1, safePageIdx - 1)
      : safePageIdx % 2 === 0
        ? safePageIdx
        : Math.max(0, safePageIdx - 1)

    if (wideMap[base]) return [base]
    const nextIdx = base + 1
    if (nextIdx >= totalPages || wideMap[nextIdx]) return [base]
    return prefs.rtl ? [nextIdx, base] : [base, nextIdx]
  }, [mode, safePageIdx, totalPages, prefs.coverOffset, prefs.rtl, wideMap])

  const jumpToPage = useCallback(
    (targetIdx: number, smooth = true) => {
      if (totalPages <= 0) return
      const clamped = Math.min(Math.max(0, targetIdx), totalPages - 1)
      setPageIdx(clamped)
      setPan({ x: 0, y: 0 })
      if (mode === 'webtoon') {
        const node = pageNodeMapRef.current.get(clamped)
        node?.scrollIntoView({ behavior: smooth ? 'smooth' : 'auto', block: 'start' })
      }
    },
    [mode, totalPages],
  )

  const stepPage = useCallback(
    (delta: number) => {
      if (totalPages <= 0) return
      if (mode === 'double') {
        const currentCount = doublePair.length || 1
        let next = safePageIdx
        if (delta > 0) {
          const maxShown = Math.max(...doublePair)
          next = Math.min(totalPages - 1, maxShown + 1)
        } else {
          const minShown = Math.min(...doublePair)
          next = Math.max(0, minShown - (prefs.coverOffset && minShown === 1 ? 1 : currentCount))
        }
        jumpToPage(next)
        return
      }
      jumpToPage(safePageIdx + delta)
    },
    [totalPages, mode, doublePair, safePageIdx, prefs.coverOffset, jumpToPage],
  )

  // Center active thumbnail in filmstrip
  useEffect(() => {
    if (!prefs.showFilmstrip || !showHud) return
    const strip = filmstripRef.current
    if (!strip) return
    const activeEl = strip.children[safePageIdx] as HTMLElement | undefined
    activeEl?.scrollIntoView({ behavior: 'smooth', inline: 'center', block: 'nearest' })
  }, [safePageIdx, prefs.showFilmstrip, showHud])

  // Auto-play timer
  useEffect(() => {
    if (!autoPlay || !state || totalPages <= 1) return
    const id = window.setInterval(() => {
      if (safePageIdx >= totalPages - 1) {
        setAutoPlay(false)
        flashHint('已到最后一页，自动连播结束')
        return
      }
      stepPage(1)
    }, Math.max(1500, prefs.autoPlaySec * 1000))
    return () => window.clearInterval(id)
  }, [autoPlay, state, totalPages, safePageIdx, stepPage, prefs.autoPlaySec, flashHint])

  // Keyboard shortcuts
  useEffect(() => {
    if (!state) return
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement) return
      const key = e.key.toLowerCase()
      if (e.key === 'ArrowLeft' || e.key === 'PageUp') {
        e.preventDefault()
        stepPage(prefs.rtl ? 1 : -1)
      } else if (e.key === 'ArrowRight' || e.key === 'PageDown' || e.key === ' ') {
        if (mode !== 'webtoon' || e.key !== ' ') {
          e.preventDefault()
          stepPage(prefs.rtl ? -1 : 1)
        }
      } else if (key === '1') {
        updatePrefs({ mode: 'single' })
        flashHint('单页模式')
      } else if (key === '2') {
        updatePrefs({ mode: 'double' })
        flashHint('双页对开模式')
      } else if (key === '3') {
        updatePrefs({ mode: 'webtoon' })
        flashHint('无缝瀑布条漫')
      } else if (key === 'h') {
        setShowHud((v) => !v)
      } else if (key === 'r') {
        updatePrefs({ rtl: !prefs.rtl })
        flashHint(!prefs.rtl ? '已开启日漫右翻左 (RTL)' : '已切回左翻右')
      } else if (e.key === '+' || e.key === '=') {
        setZoom((z) => Math.min(300, z + 20))
      } else if (e.key === '-') {
        setZoom((z) => {
          const next = Math.max(60, z - 20)
          if (next <= 100) setPan({ x: 0, y: 0 })
          return next
        })
      } else if (e.key === '0') {
        setZoom(100)
        setPan({ x: 0, y: 0 })
      } else if (key === 'f') {
        if (document.fullscreenElement) void document.exitFullscreen()
        else void containerRef.current?.requestFullscreen?.()
      } else if (key === 'p') {
        setAutoPlay((v) => !v)
      } else if (key === 't') {
        if (translatedMap[safePageIdx]) {
          setShowTranslated((prev) => {
            const next = !prev
            flashHint(next ? '已切回 AI 汉化版' : '已切换为原图对比')
            return next
          })
        } else if (!translatingSet[safePageIdx]) {
          void translateSinglePage(safePageIdx)
        }
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [state, stepPage, prefs.rtl, mode, updatePrefs, flashHint, translatedMap, safePageIdx, translatingSet, translateSinglePage])

  useEffect(() => {
    const onFsChange = () => setIsFullscreen(Boolean(document.fullscreenElement))
    document.addEventListener('fullscreenchange', onFsChange)
    return () => document.removeEventListener('fullscreenchange', onFsChange)
  }, [])

  const toggleFullscreen = () => {
    if (document.fullscreenElement) void document.exitFullscreen()
    else void containerRef.current?.requestFullscreen?.()
  }

  const imageFilterCss = useMemo(() => {
    const parts: string[] = []
    if (prefs.brightness !== 100) parts.push(`brightness(${prefs.brightness}%)`)
    if (prefs.contrast !== 100) parts.push(`contrast(${prefs.contrast}%)`)
    if (prefs.warmth > 0) parts.push(`sepia(${prefs.warmth}%)`)
    return parts.length > 0 ? parts.join(' ') : undefined
  }, [prefs.brightness, prefs.contrast, prefs.warmth])

  const chapters = state?.chapters ?? []
  const chapterIdx = state?.chapterIndex ?? 0
  const currentChapterTitle = chapters[chapterIdx]?.title || ''
  const hasPrevChapter = chapters.length > 1 && chapterIdx > 0
  const hasNextChapter = chapters.length > 1 && chapterIdx < chapters.length - 1
  const progressPct = totalPages > 0 ? Math.round(((safePageIdx + 1) / totalPages) * 100) : 0

  const getSingleImgClass = () => {
    if (prefs.fit === 'width') return 'w-[94vw] max-w-[1280px] h-auto select-none object-contain'
    if (prefs.fit === 'orig') return 'max-w-none h-auto select-none'
    return 'max-h-[92vh] max-w-[96vw] select-none object-contain'
  }

  const getDoubleImgClass = (isSolo: boolean) => {
    if (isSolo) return 'max-h-[90vh] max-w-[94vw] select-none object-contain'
    if (prefs.fit === 'width') return 'w-[47vw] h-auto select-none object-contain'
    return 'max-h-[90vh] max-w-[48vw] select-none object-contain'
  }

  const renderPageSlot = (idx: number, imgClassName: string) => {
    const src = getDisplayUrl(idx)
    const isResolving = Boolean(resolvingSet[idx])
    const errMsg = errorSet[idx]
    if (errMsg) {
      return (
        <div
          key={`err-${idx}`}
          className={cn(
            'flex min-h-[280px] min-w-[260px] flex-col items-center justify-center gap-2.5 rounded-lg border p-6 text-center text-[12px]',
            theme.panelBg,
          )}
        >
          <span className={theme.muted}>第 {idx + 1} 页加载失败：{errMsg}</span>
          <Button
            size="sm"
            variant="outline"
            onClick={(e) => {
              e.stopPropagation()
              if (state?.hasResolveImage) {
                void resolvePage(idx, (retryNonce[idx] || 0) + 1)
              } else {
                setErrorSet((prev) => {
                  const next = { ...prev }
                  delete next[idx]
                  return next
                })
                setRetryNonce((prev) => ({ ...prev, [idx]: (prev[idx] || 0) + 1 }))
              }
            }}
          >
            <RefreshCw className="mr-1.5 h-3.5 w-3.5" />
            重新加载
          </Button>
        </div>
      )
    }
    if (!src || isResolving) {
      return (
        <div
          key={`load-${idx}`}
          className={cn(
            'flex min-h-[420px] w-full min-w-[280px] flex-col items-center justify-center gap-2 text-[12px]',
            theme.muted,
          )}
        >
          <Loader2 className="h-5 w-5 animate-spin opacity-75" />
          <span>正在加载第 {idx + 1} 页...</span>
        </div>
      )
    }
    return (
      <img
        key={`img-${idx}-${src}`}
        src={src}
        alt={`第 ${idx + 1} 页`}
        referrerPolicy="no-referrer"
        loading={mode === 'webtoon' ? 'lazy' : 'eager'}
        draggable={false}
        style={{ filter: imageFilterCss }}
        onLoad={(e) => {
          const img = e.currentTarget
          if (img.naturalWidth > 0 && img.naturalHeight > 0) {
            const isWide = img.naturalWidth > img.naturalHeight * 1.15
            setWideMap((prev) => (prev[idx] === isWide ? prev : { ...prev, [idx]: isWide }))
          }
        }}
        onError={() => {
          setErrorSet((prev) => ({ ...prev, [idx]: '图片请求超时或受限' }))
        }}
        className={imgClassName}
      />
    )
  }

  return (
    <Dialog open={Boolean(state)} onOpenChange={(open) => !open && onClose()}>
      <DialogContent
        className={cn(
          'fixed inset-0 left-0 top-0 z-50 flex h-[100dvh] w-screen max-w-none translate-x-0 translate-y-0 flex-col gap-0 overflow-hidden rounded-none border-0 p-0 shadow-none [&>button]:hidden',
          theme.stageBg,
        )}
      >
        <DialogTitle className="sr-only">{state?.title || '专业漫画阅读器'}</DialogTitle>
        <div
          ref={containerRef}
          className={cn('relative flex h-full w-full flex-col select-none', theme.stageBg, theme.text)}
        >
          {/* 顶部 2px 细进度条（始终可见） */}
          <div className="pointer-events-none fixed inset-x-0 top-0 z-40 h-[2px] bg-white/10">
            <div
              className="h-full bg-white/80 transition-all duration-150"
              style={{ width: `${progressPct}%` }}
            />
          </div>

          {/* 顶部悬浮磨砂胶囊 HUD */}
          <div
            className={cn(
              'fixed left-1/2 top-3 z-30 flex w-max max-w-[calc(100vw-24px)] -translate-x-1/2 items-center gap-2 rounded-full border px-3 py-1.5 shadow-2xl backdrop-blur-xl transition-all duration-200',
              theme.hudBg,
              showHud ? 'translate-y-0 opacity-100' : '-translate-y-16 pointer-events-none opacity-0',
            )}
          >
            <div className="flex min-w-0 items-center gap-1.5 pl-0.5 pr-1">
              <BookOpen className="h-3.5 w-3.5 shrink-0 opacity-75" />
              <span className="max-w-[140px] truncate text-[12.5px] font-semibold sm:max-w-[220px] lg:max-w-[280px]">
                {state?.title || '漫画阅读'}
              </span>
              {currentChapterTitle && (
                <button
                  type="button"
                  onClick={() => {
                    setSettingsOpen(false)
                    setDrawerOpen((v) => !v)
                  }}
                  className={cn(
                    'hidden max-w-[140px] truncate rounded-full border px-2 py-0.5 text-[10.5px] sm:inline-block',
                    theme.border,
                    theme.muted,
                  )}
                  title="切换章节"
                >
                  {currentChapterTitle} ▾
                </button>
              )}
            </div>

            <div className={cn('h-4 w-px shrink-0 opacity-20', prefs.theme === 'paper' ? 'bg-stone-900' : 'bg-white')} />

            {/* 阅读模式切换胶囊 */}
            <div className="inline-flex shrink-0 items-center rounded-full bg-black/15 p-0.5">
              {(
                [
                  { id: 'single', label: '单页', icon: Square },
                  { id: 'double', label: '双页', icon: Columns2 },
                  { id: 'webtoon', label: '条漫', icon: Rows3 },
                ] as const
              ).map((m) => {
                const Icon = m.icon
                return (
                  <button
                    key={m.id}
                    type="button"
                    onClick={() => {
                      updatePrefs({ mode: m.id })
                      setPan({ x: 0, y: 0 })
                      setZoom(100)
                      flashHint(`已切换：${m.label}模式`)
                    }}
                    className={cn(
                      'inline-flex h-6 shrink-0 items-center gap-1 whitespace-nowrap rounded-full px-2.5 text-[11px] transition-all',
                      mode === m.id ? theme.pillActive : 'opacity-70 hover:opacity-100',
                    )}
                  >
                    <Icon className="h-3 w-3 shrink-0" />
                    <span className="hidden sm:inline">{m.label}</span>
                  </button>
                )
              })}
            </div>

            <div className={cn('hidden h-4 w-px shrink-0 opacity-20 sm:block', prefs.theme === 'paper' ? 'bg-stone-900' : 'bg-white')} />

            {/* 快捷功能图标 */}
            <div className="flex shrink-0 items-center gap-0.5">
              {translatedMap[safePageIdx] ? (
                <button
                  type="button"
                  title="切换原图 / AI 汉化版对比 (T)"
                  onClick={() => {
                    setShowTranslated((v) => {
                      const next = !v
                      flashHint(next ? '已切回 AI 汉化版' : '已切换为原图对比')
                      return next
                    })
                  }}
                  className={cn(
                    'inline-flex h-7 shrink-0 items-center gap-1 whitespace-nowrap rounded-full px-2.5 text-[11px] font-medium transition-colors',
                    showTranslated
                      ? 'bg-emerald-500/90 text-white hover:bg-emerald-500'
                      : 'bg-white/15 hover:bg-white/25',
                  )}
                >
                  <Languages className="h-3.5 w-3.5 shrink-0" />
                  <span>{showTranslated ? '汉化版' : '原图'}</span>
                </button>
              ) : (
                <button
                  type="button"
                  disabled={Boolean(translatingSet[safePageIdx]) || totalPages === 0}
                  title="一键 AI 识别气泡并嵌字汉化当前页 (T)"
                  onClick={() => void translateSinglePage(safePageIdx)}
                  className="inline-flex h-7 shrink-0 items-center gap-1 whitespace-nowrap rounded-full bg-amber-500/90 px-2.5 text-[11px] font-medium text-zinc-950 transition-colors hover:bg-amber-400 disabled:opacity-50"
                >
                  {translatingSet[safePageIdx] ? (
                    <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin" />
                  ) : (
                    <Sparkles className="h-3.5 w-3.5 shrink-0" />
                  )}
                  <span className="hidden sm:inline">
                    {translatingSet[safePageIdx] ? '汉化中...' : 'AI 汉化'}
                  </span>
                </button>
              )}
              <button
                type="button"
                title="AI 汉化设置与原文对照"
                onClick={() => {
                  setDrawerOpen(false)
                  setSettingsOpen(false)
                  setTranslatePanelOpen((v) => !v)
                }}
                className={cn(
                  'inline-flex h-7 w-7 items-center justify-center rounded-full transition-colors hover:bg-white/10',
                  translatePanelOpen && 'bg-white/20',
                )}
              >
                <Languages className="h-3.5 w-3.5" />
              </button>
              <button
                type="button"
                title="目录与页码列表"
                onClick={() => {
                  setSettingsOpen(false)
                  setTranslatePanelOpen(false)
                  setDrawerOpen((v) => !v)
                }}
                className={cn(
                  'inline-flex h-7 w-7 items-center justify-center rounded-full transition-colors hover:bg-white/10',
                  drawerOpen && 'bg-white/20',
                )}
              >
                <List className="h-3.5 w-3.5" />
              </button>
              <button
                type="button"
                title="画面调校与排版设置"
                onClick={() => {
                  setDrawerOpen(false)
                  setTranslatePanelOpen(false)
                  setSettingsOpen((v) => !v)
                }}
                className={cn(
                  'inline-flex h-7 w-7 items-center justify-center rounded-full transition-colors hover:bg-white/10',
                  settingsOpen && 'bg-white/20',
                )}
              >
                <SlidersHorizontal className="h-3.5 w-3.5" />
              </button>
              <button
                type="button"
                title="显示/隐藏缩略图胶片条"
                onClick={() => updatePrefs({ showFilmstrip: !prefs.showFilmstrip })}
                className={cn(
                  'hidden h-7 w-7 items-center justify-center rounded-full transition-colors hover:bg-white/10 sm:inline-flex',
                  prefs.showFilmstrip && 'bg-white/20',
                )}
              >
                <Film className="h-3.5 w-3.5" />
              </button>
              <button
                type="button"
                title="沉浸隐藏悬浮栏 (H)"
                onClick={() => setShowHud(false)}
                className="hidden h-7 w-7 items-center justify-center rounded-full transition-colors hover:bg-white/10 md:inline-flex"
              >
                <Eye className="h-3.5 w-3.5" />
              </button>
              <button
                type="button"
                title="全屏切换 (F)"
                onClick={toggleFullscreen}
                className="inline-flex h-7 w-7 items-center justify-center rounded-full transition-colors hover:bg-white/10"
              >
                {isFullscreen ? <Minimize2 className="h-3.5 w-3.5" /> : <Maximize2 className="h-3.5 w-3.5" />}
              </button>
              <button
                type="button"
                title="关闭阅读器 (Esc)"
                onClick={onClose}
                className="inline-flex h-7 w-7 items-center justify-center rounded-full transition-colors hover:bg-white/15"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>

          {/* 轻量操作提示气泡 */}
          {toastMsg && (
            <div
              className={cn(
                'pointer-events-none fixed left-1/2 top-16 z-40 -translate-x-1/2 rounded-full border px-3.5 py-1 text-[11.5px] shadow-lg backdrop-blur-md',
                theme.hudBg,
              )}
            >
              {toastMsg}
            </div>
          )}

          {/* 主阅读舞台 */}
          {state?.loading ? (
            <div className={cn('flex flex-1 flex-col items-center justify-center gap-3 text-[13px]', theme.muted)}>
              <Loader2 className="h-6 w-6 animate-spin" />
              <span>正在加载漫画章节与页码列表...</span>
            </div>
          ) : totalPages === 0 ? (
            <div className={cn('flex flex-1 flex-col items-center justify-center gap-2 text-[13px]', theme.muted)}>
              <span>暂无可阅读的图片页</span>
            </div>
          ) : mode === 'webtoon' ? (
            /* 无缝瀑布条漫（IntersectionObserver 自动懒加载 + 自动同步页码） */
            <div
              ref={webtoonScrollRef}
              onClick={() => setShowHud((v) => !v)}
              className="flex-1 overflow-y-auto px-1 pb-36 pt-16 sm:px-4"
            >
              <div
                className={cn('mx-auto flex flex-col items-center', prefs.webtoonGap && 'gap-3')}
                style={{ maxWidth: `${prefs.webtoonWidth}px` }}
              >
                {pageItems.map((item, idx) => (
                  <div
                    key={item.index ?? idx}
                    data-page-idx={idx}
                    ref={(el) => {
                      if (el) pageNodeMapRef.current.set(idx, el)
                      else pageNodeMapRef.current.delete(idx)
                    }}
                    className="w-full"
                  >
                    {renderPageSlot(idx, 'mx-auto block h-auto w-full select-none object-contain')}
                  </div>
                ))}

                {/* 话末无缝衔接下一话 */}
                <div
                  className={cn(
                    'mt-8 flex w-full flex-col items-center gap-3 rounded-xl border border-dashed p-6 text-center',
                    theme.panelBg,
                  )}
                  onClick={(e) => e.stopPropagation()}
                >
                  <div className={cn('text-[12.5px]', theme.muted)}>
                    本话已全部读完（共 {totalPages} 页）
                  </div>
                  <div className="flex flex-wrap items-center justify-center gap-2">
                    {hasPrevChapter && onSelectChapter && (
                      <Button variant="outline" size="sm" onClick={() => onSelectChapter(chapterIdx - 1)}>
                        <ChevronLeft className="mr-1 h-3.5 w-3.5" />
                        上一话
                      </Button>
                    )}
                    {hasNextChapter && onSelectChapter ? (
                      <Button
                        size="sm"
                        onClick={() => onSelectChapter(chapterIdx + 1)}
                        className="bg-ink text-app-surface hover:bg-ink/90"
                      >
                        继续阅读下一话
                        <ChevronRight className="ml-1 h-3.5 w-3.5" />
                      </Button>
                    ) : (
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => webtoonScrollRef.current?.scrollTo({ top: 0, behavior: 'smooth' })}
                      >
                        回到顶部
                      </Button>
                    )}
                  </div>
                </div>
              </div>
            </div>
          ) : (
            /* 单页 / 双页对开舞台（支持滚轮缩放 + 拖拽平移 + 双击放大 + 智能三区点击翻页） */
            <div
              className={cn(
                'relative flex flex-1 items-center justify-center overflow-hidden',
                zoom > 100 ? 'cursor-grab active:cursor-grabbing' : 'cursor-pointer',
              )}
              onWheel={(e) => {
                if (e.ctrlKey || zoom > 100 || Math.abs(e.deltaY) > 0) {
                  e.preventDefault()
                  setZoom((prev) => {
                    const next = Math.max(60, Math.min(300, prev + (e.deltaY < 0 ? 12 : -12)))
                    if (next <= 100) setPan({ x: 0, y: 0 })
                    return next
                  })
                }
              }}
              onMouseDown={(e) => {
                if (e.button !== 0) return
                dragRef.current = {
                  active: true,
                  moved: false,
                  startX: e.clientX,
                  startY: e.clientY,
                  originX: pan.x,
                  originY: pan.y,
                }
              }}
              onMouseMove={(e) => {
                if (!dragRef.current.active) return
                const dx = e.clientX - dragRef.current.startX
                const dy = e.clientY - dragRef.current.startY
                if (Math.abs(dx) > 5 || Math.abs(dy) > 5) {
                  dragRef.current.moved = true
                }
                if (zoom > 100 && dragRef.current.moved) {
                  setPan({ x: dragRef.current.originX + dx, y: dragRef.current.originY + dy })
                }
              }}
              onMouseUp={() => {
                dragRef.current.active = false
              }}
              onMouseLeave={() => {
                dragRef.current.active = false
              }}
              onTouchStart={(e) => {
                if (e.touches.length === 2) {
                  const dx = e.touches[0].clientX - e.touches[1].clientX
                  const dy = e.touches[0].clientY - e.touches[1].clientY
                  touchRef.current = {
                    startX: 0,
                    startY: 0,
                    pinchStartDist: Math.hypot(dx, dy),
                    pinchStartZoom: zoom,
                    isPinching: true,
                  }
                } else if (e.touches.length === 1) {
                  touchRef.current = {
                    startX: e.touches[0].clientX,
                    startY: e.touches[0].clientY,
                    pinchStartDist: 0,
                    pinchStartZoom: zoom,
                    isPinching: false,
                  }
                }
              }}
              onTouchMove={(e) => {
                if (touchRef.current.isPinching && e.touches.length === 2) {
                  const dx = e.touches[0].clientX - e.touches[1].clientX
                  const dy = e.touches[0].clientY - e.touches[1].clientY
                  const dist = Math.hypot(dx, dy)
                  if (touchRef.current.pinchStartDist > 10) {
                    const scale = dist / touchRef.current.pinchStartDist
                    const nextZoom = Math.round(
                      Math.max(60, Math.min(300, touchRef.current.pinchStartZoom * scale)),
                    )
                    setZoom(nextZoom)
                    if (nextZoom <= 100) setPan({ x: 0, y: 0 })
                  }
                }
              }}
              onTouchEnd={(e) => {
                if (touchRef.current.isPinching) {
                  if (e.touches.length < 2) {
                    touchRef.current.isPinching = false
                  }
                  return
                }
                if (zoom > 105 || !e.changedTouches.length) return
                const dx = e.changedTouches[0].clientX - touchRef.current.startX
                const dy = e.changedTouches[0].clientY - touchRef.current.startY
                if (Math.abs(dx) > 55 && Math.abs(dx) > Math.abs(dy) * 1.4) {
                  const delta = dx < 0 ? (prefs.rtl ? -1 : 1) : prefs.rtl ? 1 : -1
                  stepPage(delta)
                }
              }}
              onDoubleClick={(e) => {
                e.stopPropagation()
                if (zoom > 105) {
                  setZoom(100)
                  setPan({ x: 0, y: 0 })
                } else {
                  setZoom(175)
                }
              }}
              onClick={(e) => {
                if (dragRef.current.moved) {
                  dragRef.current.moved = false
                  return
                }
                const rect = e.currentTarget.getBoundingClientRect()
                const ratio = (e.clientX - rect.left) / Math.max(1, rect.width)
                if (ratio < 0.28) {
                  stepPage(prefs.rtl ? 1 : -1)
                } else if (ratio > 0.72) {
                  stepPage(prefs.rtl ? -1 : 1)
                } else {
                  setShowHud((v) => !v)
                }
              }}
            >
              <div
                className="relative flex items-center justify-center transition-transform duration-75 ease-out"
                style={{
                  transform: `translate(${pan.x}px, ${pan.y}px) scale(${zoom / 100})`,
                  transformOrigin: 'center center',
                }}
              >
                {mode === 'single' ? (
                  <div className="overflow-hidden rounded-[3px] shadow-2xl">
                    {renderPageSlot(safePageIdx, getSingleImgClass())}
                  </div>
                ) : (
                  <div className="relative flex items-center justify-center overflow-hidden rounded-[3px] shadow-2xl">
                    {doublePair.map((idx) =>
                      renderPageSlot(idx, getDoubleImgClass(doublePair.length === 1)),
                    )}
                    {/* 双页实体书脊中缝阴影 */}
                    {doublePair.length === 2 && prefs.gutterShadow && (
                      <div
                        className="pointer-events-none absolute inset-y-0 left-1/2 w-10 -translate-x-1/2"
                        style={{
                          background:
                            'linear-gradient(90deg, transparent 0%, rgba(0,0,0,0.22) 44%, rgba(0,0,0,0.44) 50%, rgba(0,0,0,0.2) 56%, transparent 100%)',
                        }}
                      />
                    )}
                  </div>
                )}
              </div>
            </div>
          )}

          {/* 沉浸模式右下角极淡微页码 */}
          {!showHud && totalPages > 0 && (
            <button
              type="button"
              onClick={() => setShowHud(true)}
              className="fixed bottom-3 right-4 z-20 rounded-full border border-white/10 bg-black/55 px-2.5 py-0.5 text-[11px] tabular-nums text-white/65 backdrop-blur-sm hover:text-white"
              title="点击唤出工具栏 (H)"
            >
              {safePageIdx + 1} / {totalPages}
              {mode !== 'webtoon' && zoom !== 100 ? ` · ${zoom}%` : ''}
            </button>
          )}

          {/* 底部悬浮胶片缩略图 + 进度控制舱 */}
          <div
            className={cn(
              'fixed bottom-3 left-1/2 z-30 w-[min(920px,calc(100vw-20px))] -translate-x-1/2 rounded-2xl border px-3 py-2.5 shadow-2xl backdrop-blur-xl transition-all duration-200 sm:px-4',
              theme.hudBg,
              showHud ? 'translate-y-0 opacity-100' : 'translate-y-28 pointer-events-none opacity-0',
            )}
          >
            {/* 可视化缩略图胶片条 */}
            {prefs.showFilmstrip && totalPages > 1 && (
              <div
                ref={filmstripRef}
                className="mb-2.5 flex gap-1.5 overflow-x-auto pb-1.5 pt-0.5"
              >
                {pageItems.map((_, idx) => {
                  const thumbSrc = getDisplayUrl(idx)
                  const isActive =
                    mode === 'double' ? doublePair.includes(idx) : idx === safePageIdx
                  return (
                    <button
                      key={`thumb-${idx}`}
                      type="button"
                      onClick={() => jumpToPage(idx)}
                      className={cn(
                        'relative h-14 w-10 shrink-0 overflow-hidden rounded border-2 bg-black/30 transition-all',
                        isActive
                          ? 'scale-105 border-white opacity-100 shadow-md'
                          : 'border-transparent opacity-55 hover:opacity-90',
                      )}
                      title={`跳至第 ${idx + 1} 页`}
                    >
                      {thumbSrc ? (
                        <img
                          src={thumbSrc}
                          alt={`P${idx + 1}`}
                          loading="lazy"
                          referrerPolicy="no-referrer"
                          className="h-full w-full object-cover"
                        />
                      ) : (
                        <div className="flex h-full w-full items-center justify-center text-[10px] opacity-70">
                          {idx + 1}
                        </div>
                      )}
                      <span className="absolute bottom-0.5 right-0.5 rounded bg-black/75 px-1 text-[9px] font-semibold text-white">
                        {idx + 1}
                      </span>
                    </button>
                  )
                })}
              </div>
            )}

            {/* 进度滑块与翻页/缩放控制 */}
            <div className="flex flex-wrap items-center justify-between gap-2 text-[11.5px]">
              <div className="flex items-center gap-1">
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={safePageIdx <= 0}
                  onClick={() => stepPage(-1)}
                  className="h-7 px-2"
                >
                  <ChevronLeft className="h-3.5 w-3.5" />
                  <span className="hidden sm:inline">上页</span>
                </Button>
                <span className="min-w-[58px] text-center text-[11.5px] font-semibold tabular-nums">
                  {safePageIdx + 1} / {totalPages}
                </span>
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={safePageIdx >= totalPages - 1}
                  onClick={() => stepPage(1)}
                  className="h-7 px-2"
                >
                  <span className="hidden sm:inline">下页</span>
                  <ChevronRight className="h-3.5 w-3.5" />
                </Button>
              </div>

              {totalPages > 1 && (
                <div className="flex min-w-[120px] flex-1 items-center px-1">
                  <input
                    type="range"
                    min={0}
                    max={totalPages - 1}
                    value={safePageIdx}
                    onChange={(e) => jumpToPage(Number(e.target.value), false)}
                    className="h-1.5 w-full cursor-pointer accent-current"
                  />
                </div>
              )}

              <div className="flex items-center gap-1">
                {mode !== 'webtoon' && (
                  <>
                    <Button
                      variant="ghost"
                      size="sm"
                      title="缩小 (-)"
                      onClick={() =>
                        setZoom((z) => {
                          const next = Math.max(60, z - 20)
                          if (next <= 100) setPan({ x: 0, y: 0 })
                          return next
                        })
                      }
                      className="h-7 w-7 p-0"
                    >
                      <Minus className="h-3.5 w-3.5" />
                    </Button>
                    <button
                      type="button"
                      title="点击重置 100% (0)"
                      onClick={() => {
                        setZoom(100)
                        setPan({ x: 0, y: 0 })
                      }}
                      className="min-w-[40px] text-center text-[11px] tabular-nums opacity-85 hover:opacity-100"
                    >
                      {zoom}%
                    </button>
                    <Button
                      variant="ghost"
                      size="sm"
                      title="放大 (+)"
                      onClick={() => setZoom((z) => Math.min(300, z + 20))}
                      className="h-7 w-7 p-0"
                    >
                      <Plus className="h-3.5 w-3.5" />
                    </Button>
                  </>
                )}

                <Button
                  variant="ghost"
                  size="sm"
                  title="日漫右翻左 (R)"
                  onClick={() => {
                    updatePrefs({ rtl: !prefs.rtl })
                    flashHint(!prefs.rtl ? '已开启日漫右翻左 (RTL)' : '已切回左翻右')
                  }}
                  className={cn('h-7 px-2 text-[11px]', prefs.rtl && 'bg-white/20 font-semibold')}
                >
                  <ArrowLeftRight className="mr-1 h-3 w-3" />
                  RTL
                </Button>

                {mode !== 'webtoon' && (
                  <Button
                    variant="ghost"
                    size="sm"
                    title="自动翻页 (P)"
                    onClick={() => setAutoPlay((v) => !v)}
                    className={cn('h-7 px-2 text-[11px]', autoPlay && 'bg-white/20 font-semibold')}
                  >
                    {autoPlay ? <Pause className="mr-1 h-3 w-3" /> : <Play className="mr-1 h-3 w-3" />}
                    {autoPlay ? '暂停' : '连播'}
                  </Button>
                )}

                {hasPrevChapter && onSelectChapter && (
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => onSelectChapter(chapterIdx - 1)}
                    className="hidden h-7 px-2 text-[11px] md:inline-flex"
                  >
                    上一话
                  </Button>
                )}
                {hasNextChapter && onSelectChapter && (
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => onSelectChapter(chapterIdx + 1)}
                    className="hidden h-7 px-2 text-[11px] md:inline-flex"
                  >
                    下一话
                  </Button>
                )}
              </div>
            </div>
          </div>

          {/* 左侧目录与快速选页抽屉 */}
          {drawerOpen && (
            <div
              className={cn(
                'fixed bottom-20 left-3 top-16 z-40 flex w-72 flex-col rounded-2xl border p-3.5 shadow-2xl backdrop-blur-xl',
                theme.panelBg,
              )}
            >
              <div className="mb-2.5 flex items-center justify-between border-b border-current/10 pb-2">
                <span className="text-[12.5px] font-semibold">章节与页码导航</span>
                <button type="button" onClick={() => setDrawerOpen(false)} className="opacity-70 hover:opacity-100">
                  <X className="h-4 w-4" />
                </button>
              </div>
              <div className="min-h-0 flex-1 space-y-4 overflow-y-auto pr-1 text-[12px]">
                {chapters.length > 0 && onSelectChapter && (
                  <div>
                    <div className={cn('mb-1.5 text-[11px] font-medium', theme.muted)}>
                      章节目录 ({chapters.length})
                    </div>
                    <div className="space-y-1">
                      {chapters.map((ch, idx) => (
                        <button
                          key={`${ch.id}-${idx}`}
                          type="button"
                          onClick={() => {
                            onSelectChapter(idx)
                            setDrawerOpen(false)
                          }}
                          className={cn(
                            'w-full truncate rounded-lg px-2.5 py-1.5 text-left text-[11.5px] transition-colors',
                            idx === chapterIdx
                              ? theme.pillActive
                              : 'hover:bg-white/10',
                          )}
                        >
                          {ch.title}
                        </button>
                      ))}
                    </div>
                  </div>
                )}

                <div>
                  <div className={cn('mb-1.5 text-[11px] font-medium', theme.muted)}>
                    全部页码 ({totalPages} 页)
                  </div>
                  <div className="grid grid-cols-4 gap-1.5">
                    {pageItems.map((_, idx) => (
                      <button
                        key={`pjump-${idx}`}
                        type="button"
                        onClick={() => {
                          jumpToPage(idx)
                          setDrawerOpen(false)
                        }}
                        className={cn(
                          'rounded-md border px-1.5 py-1 text-center text-[11px] tabular-nums transition-colors',
                          theme.border,
                          idx === safePageIdx ? theme.pillActive : 'hover:bg-white/10',
                        )}
                      >
                        {idx + 1}
                      </button>
                    ))}
                  </div>
                </div>
              </div>
            </div>
          )}

          {/* 右侧画面调校与排版设置浮层 */}
          {settingsOpen && (
            <div
              className={cn(
                'fixed right-3 top-16 z-40 max-h-[78vh] w-72 space-y-4 overflow-y-auto rounded-2xl border p-4 text-[12px] shadow-2xl backdrop-blur-xl',
                theme.panelBg,
              )}
            >
              <div className="flex items-center justify-between border-b border-current/10 pb-2">
                <span className="font-semibold">阅读与画面调校</span>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    title="重置画质调校"
                    onClick={() => {
                      updatePrefs({ brightness: 100, contrast: 100, warmth: 0, fit: 'height' })
                      setZoom(100)
                      setPan({ x: 0, y: 0 })
                      flashHint('已重置画面调校')
                    }}
                    className={cn('inline-flex items-center gap-1 text-[11px] hover:opacity-100', theme.muted)}
                  >
                    <RotateCcw className="h-3 w-3" />
                    重置
                  </button>
                  <button type="button" onClick={() => setSettingsOpen(false)} className="opacity-70 hover:opacity-100">
                    <X className="h-4 w-4" />
                  </button>
                </div>
              </div>

              {/* 背景主题 */}
              <div>
                <div className={cn('mb-1.5 text-[11px]', theme.muted)}>阅读背景</div>
                <div className="grid grid-cols-3 gap-1.5">
                  {(['black', 'zinc', 'paper'] as const).map((t) => (
                    <button
                      key={t}
                      type="button"
                      onClick={() => updatePrefs({ theme: t })}
                      className={cn(
                        'rounded-lg border px-2 py-1.5 text-[11px]',
                        theme.border,
                        prefs.theme === t ? theme.pillActive : 'hover:bg-white/10',
                      )}
                    >
                      {THEME_CONFIG[t].label}
                    </button>
                  ))}
                </div>
              </div>

              {/* 适配模式 */}
              {mode !== 'webtoon' && (
                <div>
                  <div className={cn('mb-1.5 text-[11px]', theme.muted)}>图片适配方式</div>
                  <div className="grid grid-cols-3 gap-1.5">
                    {(
                      [
                        { id: 'height', label: '适应高度' },
                        { id: 'width', label: '适应宽度' },
                        { id: 'orig', label: '原始尺寸' },
                      ] as const
                    ).map((f) => (
                      <button
                        key={f.id}
                        type="button"
                        onClick={() => {
                          updatePrefs({ fit: f.id })
                          setZoom(100)
                          setPan({ x: 0, y: 0 })
                        }}
                        className={cn(
                          'rounded-lg border px-2 py-1.5 text-[11px]',
                          theme.border,
                          prefs.fit === f.id ? theme.pillActive : 'hover:bg-white/10',
                        )}
                      >
                        {f.label}
                      </button>
                    ))}
                  </div>
                </div>
              )}

              {/* 双页对开专业选项 */}
              {mode === 'double' && (
                <div className="space-y-2 rounded-lg border border-current/10 p-2.5">
                  <div className={cn('text-[11px] font-medium', theme.muted)}>双页对开对齐</div>
                  <div className="flex flex-wrap gap-1.5">
                    <button
                      type="button"
                      onClick={() => updatePrefs({ coverOffset: !prefs.coverOffset })}
                      className={cn(
                        'rounded-md border px-2.5 py-1 text-[11px]',
                        theme.border,
                        prefs.coverOffset ? theme.pillActive : 'hover:bg-white/10',
                      )}
                    >
                      封面单独成页：{prefs.coverOffset ? '开' : '关'}
                    </button>
                    <button
                      type="button"
                      onClick={() => updatePrefs({ gutterShadow: !prefs.gutterShadow })}
                      className={cn(
                        'rounded-md border px-2.5 py-1 text-[11px]',
                        theme.border,
                        prefs.gutterShadow ? theme.pillActive : 'hover:bg-white/10',
                      )}
                    >
                      中缝书脊阴影：{prefs.gutterShadow ? '开' : '关'}
                    </button>
                  </div>
                </div>
              )}

              {/* 条漫版心宽度与页缝 */}
              {mode === 'webtoon' && (
                <div className="space-y-2.5">
                  <div>
                    <div className={cn('mb-1 flex justify-between text-[11px]', theme.muted)}>
                      <span>条漫版心宽度</span>
                      <span className="tabular-nums">{prefs.webtoonWidth}px</span>
                    </div>
                    <input
                      type="range"
                      min={560}
                      max={1280}
                      step={40}
                      value={prefs.webtoonWidth}
                      onChange={(e) => updatePrefs({ webtoonWidth: Number(e.target.value) })}
                      className="w-full cursor-pointer accent-current"
                    />
                  </div>
                  <button
                    type="button"
                    onClick={() => updatePrefs({ webtoonGap: !prefs.webtoonGap })}
                    className={cn(
                      'w-full rounded-lg border px-2.5 py-1.5 text-[11px]',
                      theme.border,
                      prefs.webtoonGap ? theme.pillActive : 'hover:bg-white/10',
                    )}
                  >
                    页间留白：{prefs.webtoonGap ? '开启' : '无缝拼接'}
                  </button>
                </div>
              )}

              {/* 画面调校（亮度 / 对比度 / 暖色护眼） */}
              <div className="space-y-2.5 border-t border-current/10 pt-3">
                <div>
                  <div className={cn('mb-1 flex justify-between text-[11px]', theme.muted)}>
                    <span>画面亮度（夜间防刺眼）</span>
                    <span className="tabular-nums">{prefs.brightness}%</span>
                  </div>
                  <input
                    type="range"
                    min={50}
                    max={130}
                    value={prefs.brightness}
                    onChange={(e) => updatePrefs({ brightness: Number(e.target.value) })}
                    className="w-full cursor-pointer accent-current"
                  />
                </div>
                <div>
                  <div className={cn('mb-1 flex justify-between text-[11px]', theme.muted)}>
                    <span>画面对比度</span>
                    <span className="tabular-nums">{prefs.contrast}%</span>
                  </div>
                  <input
                    type="range"
                    min={75}
                    max={140}
                    value={prefs.contrast}
                    onChange={(e) => updatePrefs({ contrast: Number(e.target.value) })}
                    className="w-full cursor-pointer accent-current"
                  />
                </div>
                <div>
                  <div className={cn('mb-1 flex justify-between text-[11px]', theme.muted)}>
                    <span>暖色护眼滤镜</span>
                    <span className="tabular-nums">{prefs.warmth}%</span>
                  </div>
                  <input
                    type="range"
                    min={0}
                    max={45}
                    value={prefs.warmth}
                    onChange={(e) => updatePrefs({ warmth: Number(e.target.value) })}
                    className="w-full cursor-pointer accent-current"
                  />
                </div>
                <div>
                  <div className={cn('mb-1 flex justify-between text-[11px]', theme.muted)}>
                    <span>自动连播间隔</span>
                    <span className="tabular-nums">{prefs.autoPlaySec} 秒</span>
                  </div>
                  <input
                    type="range"
                    min={2}
                    max={10}
                    value={prefs.autoPlaySec}
                    onChange={(e) => updatePrefs({ autoPlaySec: Number(e.target.value) })}
                    className="w-full cursor-pointer accent-current"
                  />
                </div>
              </div>

              <div className={cn('border-t border-current/10 pt-2.5 text-[10.5px] leading-relaxed', theme.muted)}>
                快捷键：←/→ 翻页 · 1/2/3 切模式 · T 一键汉化/原图对比 · 滚轮缩放 · 双击放大 · H 沉浸 · F 全屏 · R 日漫方向
              </div>
            </div>
          )}

          {/* 右侧 AI 汉化设置与原文对照面板 */}
          {translatePanelOpen && (
            <div
              className={cn(
                'absolute right-3 top-14 z-30 flex max-h-[82vh] w-[320px] flex-col gap-3 overflow-y-auto rounded-2xl border p-4 shadow-2xl',
                theme.panelBg,
              )}
              onClick={(e) => e.stopPropagation()}
            >
              <div className="flex items-center justify-between">
                <span className="flex items-center gap-1.5 text-[12.5px] font-semibold">
                  <Sparkles className="h-3.5 w-3.5 text-amber-400" />
                  AI 漫画嵌字汉化
                </span>
                <button
                  type="button"
                  onClick={() => setTranslatePanelOpen(false)}
                  className="rounded-full p-1 hover:bg-white/10"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </div>

              {translateError && (
                <div className="rounded-lg border border-rose-500/40 bg-rose-500/15 px-2.5 py-2 text-[11px] leading-relaxed text-rose-200">
                  {translateError}
                </div>
              )}

              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  disabled={Boolean(translatingSet[safePageIdx]) || totalPages === 0}
                  onClick={() => void translateSinglePage(safePageIdx, false)}
                  className="flex-1 rounded-lg bg-amber-500 px-2.5 py-1.5 text-[11.5px] font-semibold text-zinc-950 transition hover:bg-amber-400 disabled:opacity-50"
                >
                  {translatingSet[safePageIdx] ? '正在识别与嵌字...' : '汉化当前页'}
                </button>
                <button
                  type="button"
                  disabled={Boolean(translatingSet[safePageIdx]) || totalPages === 0}
                  onClick={() => void translateSinglePage(safePageIdx, true)}
                  className="rounded-lg border border-current/15 px-2.5 py-1.5 text-[11px] hover:bg-white/10 disabled:opacity-50"
                  title="忽略缓存重新识别翻译本页"
                >
                  重译本页
                </button>
              </div>

              {translateCfg && (
                <div className="space-y-2.5 border-t border-current/10 pt-2.5 text-[11px]">
                  <div>
                    <div className={cn('mb-1', theme.muted)}>目标语言</div>
                    <div className="grid grid-cols-3 gap-1">
                      {(
                        [
                          { id: 'zh-CN', label: '简体中文' },
                          { id: 'zh-TW', label: '繁體中文' },
                          { id: 'en', label: 'English' },
                        ] as const
                      ).map((opt) => (
                        <button
                          key={opt.id}
                          type="button"
                          onClick={() => setTranslateCfg({ ...translateCfg, target_lang: opt.id })}
                          className={cn(
                            'rounded-md border border-current/15 py-1 text-[11px]',
                            translateCfg.target_lang === opt.id ? theme.pillActive : 'opacity-75 hover:opacity-100',
                          )}
                        >
                          {opt.label}
                        </button>
                      ))}
                    </div>
                  </div>

                  <div>
                    <div className={cn('mb-1', theme.muted)}>嵌字排版方向</div>
                    <div className="grid grid-cols-3 gap-1">
                      {(
                        [
                          { id: 'auto', label: '智能匹配' },
                          { id: 'vertical', label: '日漫竖排' },
                          { id: 'horizontal', label: '现代横排' },
                        ] as const
                      ).map((opt) => (
                        <button
                          key={opt.id}
                          type="button"
                          onClick={() => setTranslateCfg({ ...translateCfg, layout_mode: opt.id })}
                          className={cn(
                            'rounded-md border border-current/15 py-1 text-[11px]',
                            translateCfg.layout_mode === opt.id ? theme.pillActive : 'opacity-75 hover:opacity-100',
                          )}
                        >
                          {opt.label}
                        </button>
                      ))}
                    </div>
                  </div>

                  <div>
                    <div className={cn('mb-1', theme.muted)}>译文风格</div>
                    <div className="grid grid-cols-3 gap-1">
                      {(
                        [
                          { id: 'natural', label: '自然汉化' },
                          { id: 'faithful', label: '忠实直译' },
                          { id: 'literary', label: '精修润色' },
                        ] as const
                      ).map((opt) => (
                        <button
                          key={opt.id}
                          type="button"
                          onClick={() => setTranslateCfg({ ...translateCfg, style: opt.id })}
                          className={cn(
                            'rounded-md border border-current/15 py-1 text-[11px]',
                            translateCfg.style === opt.id ? theme.pillActive : 'opacity-75 hover:opacity-100',
                          )}
                        >
                          {opt.label}
                        </button>
                      ))}
                    </div>
                  </div>

                  <div className="space-y-1.5 border-t border-current/10 pt-2">
                    <label className="flex cursor-pointer items-center justify-between gap-2">
                      <span>使用专用视觉模型（可选）</span>
                      <input
                        type="checkbox"
                        checked={translateCfg.use_custom_vision}
                        onChange={(e) =>
                          setTranslateCfg({ ...translateCfg, use_custom_vision: e.target.checked })
                        }
                        className="accent-amber-400"
                      />
                    </label>
                    {!translateCfg.use_custom_vision ? (
                      <div className={cn('text-[10.5px]', theme.muted)}>
                        当前复用全局模型：{translateCfg.global_model || '未配置（请在模型设置中配置）'}
                      </div>
                    ) : (
                      <div className="space-y-1.5">
                        <input
                          value={translateCfg.base_url}
                          onChange={(e) => setTranslateCfg({ ...translateCfg, base_url: e.target.value })}
                          placeholder="Base URL（如 https://api.openai.com/v1）"
                          className="w-full rounded-md border border-current/15 bg-black/25 px-2 py-1 text-[11px] outline-none"
                        />
                        <input
                          value={translateCfg.model}
                          onChange={(e) => setTranslateCfg({ ...translateCfg, model: e.target.value })}
                          placeholder="视觉模型（如 gemini-2.5-flash / gpt-4o-mini / qwen-vl-max）"
                          className="w-full rounded-md border border-current/15 bg-black/25 px-2 py-1 text-[11px] outline-none"
                        />
                        <input
                          type="password"
                          value={translateCfg.api_key}
                          onChange={(e) => setTranslateCfg({ ...translateCfg, api_key: e.target.value })}
                          placeholder={
                            translateCfg.api_key_configured
                              ? '已配置 API Key（留空保留原密钥）'
                              : 'API Key（留空则复用全局密钥）'
                          }
                          className="w-full rounded-md border border-current/15 bg-black/25 px-2 py-1 text-[11px] outline-none"
                        />
                      </div>
                    )}
                    <button
                      type="button"
                      disabled={savingTranslateCfg}
                      onClick={() => void handleSaveTranslateConfig()}
                      className="w-full rounded-md border border-current/20 py-1 text-[11px] font-medium hover:bg-white/10"
                    >
                      {savingTranslateCfg ? '保存中...' : '保存汉化设置'}
                    </button>
                  </div>
                </div>
              )}

              {translatedMap[safePageIdx] && (
                <div className="space-y-1.5 border-t border-current/10 pt-2.5">
                  <div className={cn('flex items-center justify-between text-[11px]', theme.muted)}>
                    <span>本页气泡译文 ({translatedMap[safePageIdx].region_count})</span>
                    <span>{translatedMap[safePageIdx].elapsed_ms}ms</span>
                  </div>
                  {translatedMap[safePageIdx].regions.length === 0 ? (
                    <div className={cn('text-[11px]', theme.muted)}>未检测到需要翻译的对白气泡。</div>
                  ) : (
                    <div className="max-h-48 space-y-1.5 overflow-y-auto pr-0.5">
                      {translatedMap[safePageIdx].regions.map((r, i) => (
                        <div
                          key={i}
                          className="rounded-md border border-current/10 bg-black/20 px-2 py-1.5 text-[11px]"
                        >
                          {r.source_text && (
                            <div className={cn('truncate text-[10px]', theme.muted)}>{r.source_text}</div>
                          )}
                          <div className="mt-0.5 font-medium">{r.translated_text}</div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>
          )}
        </div>
      </DialogContent>
    </Dialog>
  )
}
