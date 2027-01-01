import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  ArrowUpToLine,
  BookOpen,
  ChevronLeft,
  ChevronRight,
  Download,
  Languages,
  List,
  Loader2,
  Maximize2,
  Minimize2,
  Play,
  SlidersHorizontal,
  Square,
  Volume2,
  VolumeX,
  X,
} from 'lucide-react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogTitle } from '@/components/ui/dialog'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { ttsApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { galleryApi } from '@/lib/workbenchExtensionsApi'
import { cn } from '@/lib/utils'
import type { TtsTask, TtsVoice } from '@/types/tts'
import type { NovelChapterOption } from './PrivateDetailDialog'
import {
  getSavedNovelProgress,
  isNovelProgressStale,
  persistNovelProgress,
  type SavedNovelProgress,
} from './novelProgress'

export { getSavedNovelProgress, type SavedNovelProgress }

export interface NovelReaderState {
  progressKey?: string
  fallbackProgressKey?: string
  title: string
  chapterTitle?: string
  content: string
  mediaUrl?: string
  sourceId?: string
  itemId?: string
  chapters?: NovelChapterOption[]
  chapterIndex?: number
  singleChapterId?: string
  loading: boolean
}

type ReaderTheme = 'light' | 'sepia' | 'green' | 'dark'
type ReaderFont = 'kai' | 'serif' | 'sans'
type ScriptMode = 'orig' | 's' | 't'
type TranslateTarget = 'none' | 'zh' | 'en' | 'ja' | 'ko'
type TranslateDisplay = 'replace' | 'bilingual'

interface ReaderPrefs {
  theme: ReaderTheme
  font: ReaderFont
  fontSize: number
  lineHeight: number
  maxWidth: number
  indent: boolean
  scriptMode: ScriptMode
  ttsRate: number
  ttsVoiceId: string
}

const PREFS_KEY = 'mwb_private_novel_reader_prefs'

const DEFAULT_PREFS: ReaderPrefs = {
  theme: 'sepia',
  font: 'kai',
  fontSize: 18,
  lineHeight: 1.9,
  maxWidth: 760,
  indent: true,
  scriptMode: 's',
  ttsRate: 1.0,
  ttsVoiceId: 'browser',
}

const THEME_STYLES: Record<
  ReaderTheme,
  {
    label: string
    shellBg: string
    barBg: string
    paperBg: string
    text: string
    muted: string
    border: string
    swatch: string
  }
> = {
  light: {
    label: '日间',
    shellBg: '#F4F4F1',
    barBg: '#FFFFFF',
    paperBg: '#FFFFFF',
    text: '#1F2329',
    muted: '#6B7280',
    border: '#E5E7EB',
    swatch: '#FFFFFF',
  },
  sepia: {
    label: '羊皮纸',
    shellBg: '#EFE7D6',
    barBg: '#F7F1E3',
    paperBg: '#FAF5E8',
    text: '#3B2F23',
    muted: '#7B6A58',
    border: '#DFD4BE',
    swatch: '#F6EBD4',
  },
  green: {
    label: '护眼绿',
    shellBg: '#DCEAD9',
    barBg: '#E7F3E5',
    paperBg: '#EDF7EC',
    text: '#233627',
    muted: '#5B7260',
    border: '#C6DEC3',
    swatch: '#DFF0DC',
  },
  dark: {
    label: '夜间',
    shellBg: '#111317',
    barBg: '#181B21',
    paperBg: '#1B1F26',
    text: '#D6DBE3',
    muted: '#8B94A3',
    border: '#2B313C',
    swatch: '#1B1F26',
  },
}

const FONT_FAMILIES: Record<ReaderFont, { label: string; css: string }> = {
  kai: {
    label: '霞鹜文楷',
    css: "'Watermark LXGW WenKai', 'Kaiti SC', 'STKaiti', 'KaiTi', serif",
  },
  serif: {
    label: '思源宋体',
    css: "'Watermark Noto Serif SC', 'Songti SC', 'SimSun', serif",
  },
  sans: {
    label: '思源黑体',
    css: "'Watermark Noto Sans SC', system-ui, -apple-system, sans-serif",
  },
}

function loadPrefs(): ReaderPrefs {
  try {
    const raw = localStorage.getItem(PREFS_KEY)
    if (!raw) return DEFAULT_PREFS
    const parsed = JSON.parse(raw) as Partial<ReaderPrefs>
    return { ...DEFAULT_PREFS, ...parsed }
  } catch {
    return DEFAULT_PREFS
  }
}

let cachedT2S: ((s: string) => string) | null = null
let cachedS2T: ((s: string) => string) | null = null

async function loadConverter(mode: ScriptMode): Promise<((s: string) => string) | null> {
  if (mode === 'orig') return null
  try {
    if (mode === 's' && cachedT2S) return cachedT2S
    if (mode === 't' && cachedS2T) return cachedS2T
    const OpenCC = await import('opencc-js')
    if (mode === 's') {
      cachedT2S = OpenCC.Converter({ from: 't', to: 'cn' })
      return cachedT2S
    }
    cachedS2T = OpenCC.Converter({ from: 'cn', to: 't' })
    return cachedS2T
  } catch {
    return null
  }
}

interface PrivateNovelReaderDialogProps {
  reader: NovelReaderState | null
  incognito?: boolean
  downloading?: boolean
  onClose: () => void
  onSwitchChapter?: (chapterIndex: number) => void
  onDownloadOffline?: () => void
}

export function PrivateNovelReaderDialog({
  reader,
  incognito = false,
  downloading = false,
  onClose,
  onSwitchChapter,
  onDownloadOffline,
}: PrivateNovelReaderDialogProps) {
  const [prefs, setPrefs] = useState<ReaderPrefs>(loadPrefs)
  const [fullscreen, setFullscreen] = useState(false)
  const [showSettings, setShowSettings] = useState(false)
  const [mobileMoreOpen, setMobileMoreOpen] = useState(false)
  const [showToc, setShowToc] = useState(() =>
    typeof window !== 'undefined' ? window.innerWidth >= 768 : true,
  )
  const [activeInlineTocIdx, setActiveInlineTocIdx] = useState(0)
  const [scrollPct, setScrollPct] = useState(0)

  // Translation state
  const [translateTarget, setTranslateTarget] = useState<TranslateTarget>('none')
  const [translateDisplay, setTranslateDisplay] = useState<TranslateDisplay>('replace')
  const [translating, setTranslating] = useState(false)
  const [translateProgress, setTranslateProgress] = useState('')
  const [translatedLines, setTranslatedLines] = useState<string[] | null>(null)
  const translateAbortRef = useRef<AbortController | null>(null)

  // TTS state
  const [speaking, setSpeaking] = useState(false)
  const [showTtsBar, setShowTtsBar] = useState(false)
  const [ttsVoices, setTtsVoices] = useState<TtsVoice[]>([])
  const [ttsReady, setTtsReady] = useState<boolean | null>(null)
  const [ttsGenerating, setTtsGenerating] = useState(false)
  const [ttsTask, setTtsTask] = useState<TtsTask | null>(null)
  const [ttsAudioUrl, setTtsAudioUrl] = useState('')
  const audioRef = useRef<HTMLAudioElement>(null)
  const scrollRef = useRef<HTMLDivElement>(null)
  const saveTimerRef = useRef<number | null>(null)
  const restoredKeyRef = useRef<string>('')

  const flushProgress = useCallback(() => {
    if (incognito || !reader?.progressKey || reader.loading) return
    const el = scrollRef.current
    if (!el) return
    const maxScroll = el.scrollHeight - el.clientHeight
    const ratio = maxScroll > 0 ? el.scrollTop / maxScroll : 0
    persistNovelProgress(
      reader.progressKey,
      reader.chapterIndex ?? 0,
      ratio,
      reader.chapters?.length || 1,
      reader.content?.length,
    )
  }, [
    incognito,
    reader?.progressKey,
    reader?.loading,
    reader?.chapterIndex,
    reader?.chapters?.length,
    reader?.content?.length,
  ])

  const handleScrollToTop = useCallback(() => {
    scrollRef.current?.scrollTo({ top: 0, behavior: 'smooth' })
    setScrollPct(0)
    setActiveInlineTocIdx(0)
    if (!incognito && reader?.progressKey && !reader.loading) {
      persistNovelProgress(
        reader.progressKey,
        reader.chapterIndex ?? 0,
        0,
        reader.chapters?.length || 1,
        reader.content?.length,
      )
    }
  }, [
    incognito,
    reader?.progressKey,
    reader?.loading,
    reader?.chapterIndex,
    reader?.chapters?.length,
    reader?.content?.length,
  ])

  const updatePref = useCallback(<K extends keyof ReaderPrefs>(key: K, value: ReaderPrefs[K]) => {
    setPrefs((prev) => {
      const next = { ...prev, [key]: value }
      try {
        localStorage.setItem(PREFS_KEY, JSON.stringify(next))
      } catch {
        // ignore storage errors
      }
      return next
    })
  }, [])

  const stopSpeech = useCallback(() => {
    try {
      if (typeof window !== 'undefined' && 'speechSynthesis' in window) {
        window.speechSynthesis.cancel()
      }
    } catch {
      // ignore
    }
    if (audioRef.current) {
      audioRef.current.pause()
      audioRef.current.currentTime = 0
    }
    setTtsAudioUrl('')
    setTtsGenerating(false)
    setTtsTask((prev) => {
      if (prev && (prev.status === 'queued' || prev.status === 'processing')) {
        void ttsApi.cancel(prev.id).catch(() => {})
      }
      return null
    })
    setSpeaking(false)
  }, [])

  // 打开阅读器时加载音色库列表与引擎状态
  useEffect(() => {
    if (!reader) return
    let active = true
    void ttsApi
      .status()
      .then((res) => {
        if (!active) return
        setTtsReady(Boolean(res.data.runtime?.ready && res.data.models?.ready))
        const list = res.data.voices || []
        if (list.length > 0) setTtsVoices(list)
      })
      .catch(() => {
        if (active) setTtsReady(false)
      })
    void ttsApi
      .voices()
      .then((res) => {
        if (!active) return
        const list = res.data.voices || []
        if (list.length > 0) setTtsVoices(list)
      })
      .catch(() => {})
    return () => {
      active = false
    }
  }, [reader])

  // 轮询音色库合成任务状态，完成后自动播放
  useEffect(() => {
    if (!ttsTask || (ttsTask.status !== 'queued' && ttsTask.status !== 'processing')) return
    const timer = window.setInterval(() => {
      void ttsApi
        .task(ttsTask.id)
        .then((res) => {
          setTtsTask(res.data)
          if (res.data.status === 'completed') {
            setTtsGenerating(false)
            setTtsAudioUrl(ttsApi.audioUrl(res.data.id))
            setSpeaking(true)
          } else if (res.data.status === 'failed') {
            setTtsGenerating(false)
            setSpeaking(false)
            toast.error(res.data.error || '音色库朗读合成失败')
          } else if (res.data.status === 'canceled') {
            setTtsGenerating(false)
            setSpeaking(false)
          }
        })
        .catch(() => {})
    }, 1200)
    return () => window.clearInterval(timer)
  }, [ttsTask])

  // 音色库合成完成后自动触发播放并应用语速
  useEffect(() => {
    if (!ttsAudioUrl || !audioRef.current) return
    audioRef.current.playbackRate = prefs.ttsRate
    void audioRef.current.play().catch(() => {})
  }, [ttsAudioUrl, prefs.ttsRate])

  // Reset translation and speech when chapter/content changes, and restore saved scroll position
  useEffect(() => {
    translateAbortRef.current?.abort()
    setTranslatedLines(null)
    setTranslateTarget('none')
    setTranslating(false)
    setTranslateProgress('')
    stopSpeech()
    if (!reader || reader.loading || !reader.content) {
      setScrollPct(0)
      if (scrollRef.current) scrollRef.current.scrollTop = 0
      return
    }
    const restoreToken = `${reader.progressKey || reader.title}#${reader.chapterIndex ?? 0}`
    if (restoredKeyRef.current === restoreToken) return
    restoredKeyRef.current = restoreToken

    let cancelled = false
    const applySaved = (saved: SavedNovelProgress | null) => {
      if (cancelled) return
      const stale = isNovelProgressStale(saved, reader?.content?.length)
      if (stale && !incognito && reader.progressKey) {
        persistNovelProgress(
          reader.progressKey,
          reader.chapterIndex ?? 0,
          0,
          reader.chapters?.length || 1,
          reader.content?.length,
        )
      }
      const shouldRestore =
        !stale &&
        Boolean(saved) &&
        saved!.chapterIndex === (reader.chapterIndex ?? 0) &&
        saved!.scrollRatio > 0.01
      window.requestAnimationFrame(() => {
        if (cancelled) return
        const el = scrollRef.current
        if (!el) return
        if (shouldRestore && saved) {
          const maxScroll = el.scrollHeight - el.clientHeight
          const targetTop = Math.round(maxScroll * saved.scrollRatio)
          el.scrollTop = targetTop
          const pct = Math.round(saved.scrollRatio * 100)
          setScrollPct(pct)
          if (pct > 0) {
            toast.info(`已恢复上次阅读位置 (${pct}%)`)
          }
        } else {
          el.scrollTop = 0
          setScrollPct(0)
        }
      })
    }

    if (incognito || !reader.progressKey) {
      applySaved(null)
    } else {
      const candidateKeys = Array.from(
        new Set([reader.progressKey, reader.fallbackProgressKey].filter(Boolean) as string[]),
      )
      const candidates: SavedNovelProgress[] = []
      for (const key of candidateKeys) {
        const localSaved = getSavedNovelProgress(key)
        if (localSaved) candidates.push(localSaved)
      }
      Promise.all(
        candidateKeys.map((key) =>
          galleryApi
            .getProgress(key)
            .then((remote) => {
              if (remote && remote.updated_at && typeof remote.scroll_ratio === 'number') {
                const remoteTs = Date.parse(remote.updated_at) || 0
                return {
                  chapterIndex: remote.chapter_index ?? remote.page ?? 0,
                  scrollRatio: remote.scroll_ratio,
                  updatedAt: remoteTs,
                } as SavedNovelProgress
              }
              return null
            })
            .catch(() => null),
        ),
      )
        .then((remotes) => {
          for (const r of remotes) {
            if (r) candidates.push(r)
          }
          candidates.sort((a, b) => (b.updatedAt || 0) - (a.updatedAt || 0))
          applySaved(candidates[0] ?? null)
        })
        .catch(() => {
          candidates.sort((a, b) => (b.updatedAt || 0) - (a.updatedAt || 0))
          applySaved(candidates[0] ?? null)
        })
    }
    return () => {
      cancelled = true
    }
  }, [reader?.progressKey, reader?.fallbackProgressKey, reader?.title, reader?.chapterIndex, reader?.content, reader?.loading, incognito, stopSpeech])

  useEffect(() => {
    if (!reader) {
      restoredKeyRef.current = ''
    }
  }, [reader])

  useEffect(() => {
    return () => {
      if (saveTimerRef.current !== null) {
        window.clearTimeout(saveTimerRef.current)
      }
      translateAbortRef.current?.abort()
      stopSpeech()
    }
  }, [stopSpeech])

  const [converter, setConverter] = useState<((s: string) => string) | null>(null)

  useEffect(() => {
    let cancelled = false
    if (prefs.scriptMode === 'orig') {
      setConverter(null)
      return
    }
    void loadConverter(prefs.scriptMode).then((fn) => {
      if (!cancelled) setConverter(() => fn)
    })
    return () => {
      cancelled = true
    }
  }, [prefs.scriptMode])

  const convertText = useCallback(
    (text: string) => {
      if (!text || !converter) return text
      try {
        return converter(text)
      } catch {
        return text
      }
    },
    [converter],
  )

  const rawParagraphs = useMemo(() => {
    if (!reader?.content) return []
    return reader.content
      .replace(/\r\n?/g, '\n')
      .split(/\n+/)
      .map((line) => line.trim())
      .filter(Boolean)
  }, [reader?.content])

  const displayParagraphs = useMemo(
    () => rawParagraphs.map((p) => convertText(p)),
    [rawParagraphs, convertText],
  )

  const displayTitle = useMemo(() => convertText(reader?.title || ''), [reader?.title, convertText])
  const displayChapterTitle = useMemo(
    () => convertText(reader?.chapterTitle || ''),
    [reader?.chapterTitle, convertText],
  )

  const chapters = reader?.chapters ?? []
  const chapterIndex = reader?.chapterIndex ?? 0
  const hasRemoteToc = chapters.length > 1 && Boolean(onSwitchChapter)
  const hasPrevChapter = chapters.length > 1 && chapterIndex > 0
  const hasNextChapter = chapters.length > 1 && chapterIndex < chapters.length - 1

  const inlineToc = useMemo(() => {
    if (hasRemoteToc || rawParagraphs.length === 0) return []
    const tier1: Array<{ title: string; paraIndex: number }> = []
    const tier2: Array<{ title: string; paraIndex: number }> = []
    const tier3: Array<{ title: string; paraIndex: number }> = []
    const headingRe =
      /^(?:第\s*[0-9０-９一二三四五六七八九十百千万两]+\s*[章节回话卷部集篇幕]|(?:序章|楔子|引子|尾声|番外|后记|终章)|(?:Chapter|Part|Episode)\s+\d+)(?:[\s：:、.—\-].*)?$/i
    const dividerRe = /^===\s*(.+?)\s*===$/
    const numMarkerRe =
      /^[（(【\[]?\s*([0-9０-９]{1,3}|[一二三四五六七八九十]{1,3})\s*[）)】\]\.、]?$/

    rawParagraphs.forEach((raw, idx) => {
      const line = raw.trim()
      if (!line) return
      const dm = dividerRe.exec(line)
      if (dm) {
        tier2.push({ title: dm[1].trim(), paraIndex: idx })
        return
      }
      if (line.length <= 45 && headingRe.test(line)) {
        tier1.push({ title: line, paraIndex: idx })
        return
      }
      if (line.length <= 8 && numMarkerRe.test(line) && !/^\d{4}$/.test(line)) {
        const core = numMarkerRe.exec(line)?.[1] || line
        const isBare = /^[0-9０-９一二三四五六七八九十]+$/.test(core)
        tier3.push({ title: isBare ? `第 ${core} 节` : line, paraIndex: idx })
      }
    })

    if (tier1.length >= 2) return tier1
    if (tier2.length >= 2) return tier2
    if (tier3.length >= 2 && tier3.length <= 200) return tier3
    return []
  }, [hasRemoteToc, rawParagraphs])

  const inlineTocParaSet = useMemo(
    () => new Set(inlineToc.map((it) => it.paraIndex)),
    [inlineToc],
  )
  const hasToc = hasRemoteToc || inlineToc.length > 0

  useEffect(() => {
    setActiveInlineTocIdx(0)
  }, [reader?.progressKey, reader?.content])

  // Keyboard navigation (Left / Right chapter switch; Up / Down / PageUp / PageDown / Space / Home / End scroll)
  useEffect(() => {
    if (!reader) return
    const onKeyDown = (e: KeyboardEvent) => {
      const targetEl = e.target as HTMLElement | null
      const tag = targetEl?.tagName
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || targetEl?.isContentEditable) {
        return
      }
      if (e.key === 'ArrowLeft' && hasPrevChapter && onSwitchChapter && !reader.loading) {
        e.preventDefault()
        onSwitchChapter(chapterIndex - 1)
        return
      }
      if (e.key === 'ArrowRight' && hasNextChapter && onSwitchChapter && !reader.loading) {
        e.preventDefault()
        onSwitchChapter(chapterIndex + 1)
        return
      }
      const el = scrollRef.current
      if (!el) return
      if (e.key === 'ArrowDown') {
        e.preventDefault()
        el.scrollBy({ top: 120, behavior: 'smooth' })
      } else if (e.key === 'ArrowUp') {
        e.preventDefault()
        el.scrollBy({ top: -120, behavior: 'smooth' })
      } else if (e.key === 'PageDown' || (e.key === ' ' && !e.shiftKey)) {
        if (tag === 'BUTTON' && e.key === ' ') return
        e.preventDefault()
        el.scrollBy({ top: Math.round(el.clientHeight * 0.85), behavior: 'smooth' })
      } else if (e.key === 'PageUp' || (e.key === ' ' && e.shiftKey)) {
        e.preventDefault()
        el.scrollBy({ top: -Math.round(el.clientHeight * 0.85), behavior: 'smooth' })
      } else if (e.key === 'Home') {
        e.preventDefault()
        el.scrollTo({ top: 0, behavior: 'smooth' })
      } else if (e.key === 'End') {
        e.preventDefault()
        el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' })
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [reader, hasPrevChapter, hasNextChapter, chapterIndex, onSwitchChapter])

  const handleTranslateChange = async (target: TranslateTarget) => {
    translateAbortRef.current?.abort()
    setTranslateTarget(target)
    if (target === 'none') {
      setTranslatedLines(null)
      setTranslating(false)
      setTranslateProgress('')
      return
    }
    if (!rawParagraphs.length) {
      toast.info('当前没有可翻译的正文内容')
      return
    }
    const controller = new AbortController()
    translateAbortRef.current = controller
    setTranslating(true)
    setTranslatedLines(null)
    const batchSize = 30
    const acc: string[] = []
    try {
      for (let i = 0; i < rawParagraphs.length; i += batchSize) {
        if (controller.signal.aborted) return
        const chunk = rawParagraphs.slice(i, i + batchSize)
        setTranslateProgress(
          `翻译中 ${Math.min(i + chunk.length, rawParagraphs.length)} / ${rawParagraphs.length} 段...`,
        )
        const resp = await fetch('/api/ebooks/translate', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            texts: chunk,
            source_lang: 'auto',
            target_lang: target,
            engine: 'auto',
          }),
          signal: controller.signal,
        })
        if (!resp.ok) {
          let detail = `HTTP ${resp.status}`
          try {
            const errJson = (await resp.json()) as { detail?: string }
            if (errJson?.detail) detail = errJson.detail
          } catch {
            // ignore
          }
          throw new Error(detail)
        }
        const data = (await resp.json()) as { translations?: string[] }
        const out = Array.isArray(data.translations) ? data.translations : chunk
        acc.push(...out)
        setTranslatedLines([...acc])
      }
      toast.success('本章翻译完成')
    } catch (err) {
      if ((err as Error)?.name === 'AbortError') return
      toast.error(`翻译失败：${getApiErrorMessage(err)}`)
      setTranslateTarget('none')
    } finally {
      if (!controller.signal.aborted) {
        setTranslating(false)
        setTranslateProgress('')
      }
    }
  }

  const effectiveVoiceId = useMemo(() => {
    if (prefs.ttsVoiceId === 'browser') return 'browser'
    if (ttsVoices.some((v) => v.id === prefs.ttsVoiceId)) return prefs.ttsVoiceId
    return 'browser'
  }, [prefs.ttsVoiceId, ttsVoices])

  const handleStartTts = async () => {
    if (speaking || ttsGenerating) {
      stopSpeech()
      return
    }
    const linesToRead =
      translatedLines && translatedLines.length > 0 && translateTarget !== 'none'
        ? translatedLines
        : displayParagraphs
    const text = linesToRead.join('\n').trim()
    if (!text) {
      toast.info('暂无可朗读的正文')
      return
    }
    stopSpeech()

    if (effectiveVoiceId === 'browser') {
      if (typeof window === 'undefined' || !('speechSynthesis' in window)) {
        toast.error('当前浏览器不支持系统语音朗读，请切换音色库音色')
        return
      }
      const utter = new SpeechSynthesisUtterance(text.slice(0, 12000))
      utter.rate = prefs.ttsRate
      utter.lang =
        translateTarget === 'en'
          ? 'en-US'
          : translateTarget === 'ja'
            ? 'ja-JP'
            : translateTarget === 'ko'
              ? 'ko-KR'
              : 'zh-CN'
      utter.onend = () => setSpeaking(false)
      utter.onerror = () => setSpeaking(false)
      setSpeaking(true)
      window.speechSynthesis.speak(utter)
      return
    }

    if (ttsReady === false) {
      toast.error('音色库语音引擎或模型尚未就绪，请先前往「音色库」下载安装')
      return
    }
    setTtsGenerating(true)
    try {
      const { data } = await ttsApi.generate({
        text: text.slice(0, 3000),
        voice_id: effectiveVoiceId,
        speed: prefs.ttsRate || 1.0,
        title: `${displayTitle || '小说'} · 朗读`,
      })
      setTtsTask(data)
      toast.success('已使用音色库开始合成朗读，完成后将自动播放')
    } catch (err) {
      setTtsGenerating(false)
      toast.error(`音色库朗读失败：${getApiErrorMessage(err)}`)
    }
  }

  const handleExportTxt = () => {
    const lines =
      translatedLines && translatedLines.length > 0 && translateTarget !== 'none'
        ? translateDisplay === 'bilingual'
          ? displayParagraphs.map((orig, i) => `${orig}\n${translatedLines[i] || ''}`)
          : translatedLines
        : displayParagraphs
    const body = `${displayTitle}${displayChapterTitle && displayChapterTitle !== displayTitle ? `\n${displayChapterTitle}` : ''}\n\n${lines.join('\n\n')}\n`
    const blob = new Blob([body], { type: 'text/plain;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `${(displayTitle || 'novel').replace(/[\\/:*?"<>|]/g, '_')}.txt`
    a.click()
    URL.revokeObjectURL(url)
    toast.success('已导出 TXT（已按当前语言/繁简设置导出）')
  }

  const theme = THEME_STYLES[prefs.theme]
  const font = FONT_FAMILIES[prefs.font]

  return (
    <Dialog
      open={Boolean(reader)}
      onOpenChange={(open) => {
        if (!open) {
          flushProgress()
          stopSpeech()
          onClose()
        }
      }}
    >
      <DialogContent
        className={cn(
          'flex flex-col gap-0 overflow-hidden p-0 [&>button]:hidden',
          fullscreen
            ? 'h-[100dvh] w-screen max-w-none rounded-none border-0'
            : 'h-[100dvh] w-screen max-w-none rounded-none border-0 sm:h-[88vh] sm:w-[94vw] sm:max-w-5xl sm:rounded-xl sm:border',
        )}
        style={{
          backgroundColor: theme.shellBg,
          color: theme.text,
          borderColor: theme.border,
        }}
      >
        {/* 顶部工具栏 */}
        <div
          className="relative flex flex-wrap items-center justify-between gap-2 border-b px-4 py-2.5"
          style={{ backgroundColor: theme.barBg, borderColor: theme.border }}
        >
          <div className="flex min-w-0 flex-1 items-center gap-2">
            {hasToc && (
              <Button
                variant={showToc ? 'default' : 'outline'}
                size="sm"
                onClick={() => setShowToc((v) => !v)}
                className="h-7 shrink-0 px-2 text-[11.5px]"
                title="章节目录"
              >
                <List className="mr-1 h-3.5 w-3.5" />
                目录
              </Button>
            )}
            <div className="min-w-0 flex-1">
              <DialogTitle
                className="truncate text-[14px] font-semibold"
                style={{ color: theme.text }}
              >
                {displayTitle}
              </DialogTitle>
              {displayChapterTitle && displayChapterTitle !== displayTitle && (
                <div className="truncate text-[11px]" style={{ color: theme.muted }}>
                  {displayChapterTitle}
                </div>
              )}
            </div>
          </div>

          <div className="flex shrink-0 items-center gap-1.5">
            {/* 移动端折叠按钮 */}
            <Button
              variant="outline"
              size="sm"
              onClick={() => setMobileMoreOpen((v) => !v)}
              className="h-7 px-2 text-[11.5px] sm:hidden"
            >
              {mobileMoreOpen ? '收起' : '更多'}
            </Button>

            {/* 桌面端完整工具栏 / 移动端展开 */}
            <div
              className={cn(
                'items-center gap-1.5',
                mobileMoreOpen
                  ? 'absolute left-2 right-2 top-full z-30 mt-1 flex flex-wrap rounded-md border border-line bg-app-surface p-2 shadow-lg sm:static sm:mt-0 sm:border-0 sm:bg-transparent sm:p-0 sm:shadow-none'
                  : 'hidden sm:flex sm:flex-wrap',
              )}
            >
              {/* 繁简一键秒切 */}
            <div
              className="inline-flex overflow-hidden rounded-md border text-[11px]"
              style={{ borderColor: theme.border }}
              title="繁简中文离线秒切"
            >
              {(
                [
                  { id: 'orig', label: '原文' },
                  { id: 's', label: '简体' },
                  { id: 't', label: '繁体' },
                ] as const
              ).map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  onClick={() => updatePref('scriptMode', opt.id)}
                  className="px-2 py-1 font-medium transition-colors"
                  style={
                    prefs.scriptMode === opt.id
                      ? { backgroundColor: theme.text, color: theme.barBg }
                      : { backgroundColor: 'transparent', color: theme.muted }
                  }
                >
                  {opt.label}
                </button>
              ))}
            </div>

            {/* 多语言翻译 */}
            <Select
              value={translateTarget}
              onValueChange={(v) => void handleTranslateChange(v as TranslateTarget)}
              disabled={translating || reader?.loading}
            >
              <SelectTrigger className="h-7 w-[122px] bg-app-surface text-[11.5px] text-ink">
                <Languages className="mr-1 h-3.5 w-3.5 shrink-0" />
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="none" className="text-[12px]">
                  不翻译
                </SelectItem>
                <SelectItem value="zh" className="text-[12px]">
                  译为简体中文
                </SelectItem>
                <SelectItem value="en" className="text-[12px]">
                  译为 English
                </SelectItem>
                <SelectItem value="ja" className="text-[12px]">
                  译为 日本語
                </SelectItem>
                <SelectItem value="ko" className="text-[12px]">
                  译为 한국어
                </SelectItem>
              </SelectContent>
            </Select>

            {translateTarget !== 'none' && (
              <button
                type="button"
                onClick={() =>
                  setTranslateDisplay((d) => (d === 'replace' ? 'bilingual' : 'replace'))
                }
                className="h-7 rounded-md border px-2 text-[11px] font-medium"
                style={{ borderColor: theme.border, color: theme.text }}
              >
                {translateDisplay === 'bilingual' ? '双语对照' : '仅看译文'}
              </button>
            )}

            {/* 语音朗读（支持从音色库选择） */}
            <Button
              variant={showTtsBar || speaking || ttsGenerating ? 'default' : 'outline'}
              size="sm"
              onClick={() => setShowTtsBar((v) => !v)}
              className="h-7 px-2 text-[11.5px]"
              title="语音朗读（可选系统语音或音色库音色）"
            >
              {ttsGenerating ? (
                <Loader2 className="mr-1 h-3.5 w-3.5 animate-spin" />
              ) : speaking ? (
                <VolumeX className="mr-1 h-3.5 w-3.5" />
              ) : (
                <Volume2 className="mr-1 h-3.5 w-3.5" />
              )}
              {ttsGenerating ? '合成中' : speaking ? '朗读中' : '朗读'}
            </Button>

            {/* 排版设置 */}
            <Button
              variant="outline"
              size="sm"
              onClick={() => setShowSettings((v) => !v)}
              className="h-7 px-2 text-[11.5px]"
              title="排版与护眼主题设置"
            >
              <SlidersHorizontal className="mr-1 h-3.5 w-3.5" />
              排版
            </Button>

            {/* 离线保存 / 导出 TXT */}
            {reader?.sourceId && reader?.itemId && onDownloadOffline && (
              <Button
                variant="outline"
                size="sm"
                disabled={downloading}
                onClick={onDownloadOffline}
                className="h-7 px-2 text-[11.5px]"
              >
                {downloading && <Loader2 className="mr-1 h-3 w-3 animate-spin" />}
                离线保存
              </Button>
            )}
            <Button
              variant="outline"
              size="sm"
              disabled={!rawParagraphs.length}
              onClick={handleExportTxt}
              className="h-7 px-2 text-[11.5px]"
              title="按当前繁简/译文导出 TXT"
            >
              <Download className="mr-1 h-3.5 w-3.5" />
              TXT
            </Button>

            <Button
              variant="outline"
              size="sm"
              onClick={() => setFullscreen((v) => !v)}
              className="h-7 px-2"
              title={fullscreen ? '退出全屏' : '全屏沉浸阅读'}
            >
              {fullscreen ? (
                <Minimize2 className="h-3.5 w-3.5" />
              ) : (
                <Maximize2 className="h-3.5 w-3.5" />
              )}
            </Button>
            </div>

            <Button
              variant="outline"
              size="sm"
              onClick={() => {
                flushProgress()
                stopSpeech()
                onClose()
              }}
              className="h-7 px-2"
              title="关闭阅读器"
            >
              <X className="h-3.5 w-3.5" />
            </Button>
          </div>
        </div>

        {/* 细进度条 */}
        <div className="h-[2px] w-full" style={{ backgroundColor: theme.border }}>
          <div
            className="h-full transition-all duration-150"
            style={{ width: `${scrollPct}%`, backgroundColor: theme.text }}
          />
        </div>

        {/* 可折叠语音朗读条（支持从音色库选择） */}
        {showTtsBar && (
          <div
            className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b px-4 py-2 text-[11.5px]"
            style={{ backgroundColor: theme.barBg, borderColor: theme.border, color: theme.text }}
          >
            <div className="flex items-center gap-1.5">
              <span className="shrink-0 opacity-75">朗读音色</span>
              <Select
                value={effectiveVoiceId}
                onValueChange={(val) => {
                  if (speaking || ttsGenerating) stopSpeech()
                  updatePref('ttsVoiceId', val)
                }}
              >
                <SelectTrigger className="h-7 w-[190px] bg-app-surface text-[11.5px]">
                  <SelectValue placeholder="选择音色" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="browser">系统语音（浏览器内置）</SelectItem>
                  {ttsVoices.map((voice) => (
                    <SelectItem key={voice.id} value={voice.id}>
                      {voice.name}
                      {voice.source === 'builtin' ? ' · 内置' : ' · 音色库'}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>

            <div className="flex items-center gap-1.5">
              <span className="shrink-0 opacity-75">语速</span>
              <Select
                value={String(prefs.ttsRate)}
                onValueChange={(val) => {
                  const rate = Number(val) || 1.0
                  updatePref('ttsRate', rate)
                  if (audioRef.current) audioRef.current.playbackRate = rate
                }}
              >
                <SelectTrigger className="h-7 w-[76px] bg-app-surface text-[11.5px]">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="0.75">0.75x</SelectItem>
                  <SelectItem value="1">1.0x</SelectItem>
                  <SelectItem value="1.25">1.25x</SelectItem>
                  <SelectItem value="1.5">1.5x</SelectItem>
                </SelectContent>
              </Select>
            </div>

            <Button
              variant={speaking || ttsGenerating ? 'outline' : 'default'}
              size="sm"
              onClick={() => void handleStartTts()}
              className="h-7 px-2.5 text-[11.5px]"
            >
              {ttsGenerating ? (
                <>
                  <Loader2 className="mr-1 h-3 w-3 animate-spin" />
                  取消合成
                  {ttsTask?.progress ? ` (${Math.round(ttsTask.progress)}%)` : ''}
                </>
              ) : speaking ? (
                <>
                  <Square className="mr-1 h-3 w-3" />
                  停止朗读
                </>
              ) : (
                <>
                  <Play className="mr-1 h-3 w-3" />
                  开始朗读
                </>
              )}
            </Button>

            {effectiveVoiceId !== 'browser' && ttsReady === false && (
              <span className="text-[11px] text-warn">
                音色库引擎/模型未就绪，请先前往「音色库」完成安装
              </span>
            )}

            {ttsAudioUrl && (
              <audio
                ref={audioRef}
                src={ttsAudioUrl}
                controls
                onPlay={() => setSpeaking(true)}
                onPause={() => setSpeaking(false)}
                onEnded={() => setSpeaking(false)}
                className="ml-auto h-7 max-w-[280px]"
              />
            )}
          </div>
        )}

        {/* 可折叠排版与主题设置条 */}
        {showSettings && (
          <div
            className="flex flex-wrap items-center gap-x-5 gap-y-2 border-b px-4 py-2.5 text-[11.5px]"
            style={{ backgroundColor: theme.barBg, borderColor: theme.border }}
          >
            {/* 护眼主题 */}
            <div className="flex items-center gap-1.5">
              <span style={{ color: theme.muted }}>主题</span>
              {(Object.keys(THEME_STYLES) as ReaderTheme[]).map((tKey) => (
                <button
                  key={tKey}
                  type="button"
                  onClick={() => updatePref('theme', tKey)}
                  className="inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[11px] font-medium"
                  style={{
                    borderColor: prefs.theme === tKey ? theme.text : theme.border,
                    backgroundColor: THEME_STYLES[tKey].swatch,
                    color: THEME_STYLES[tKey].text,
                  }}
                >
                  {THEME_STYLES[tKey].label}
                </button>
              ))}
            </div>

            {/* 字体 */}
            <div className="flex items-center gap-1.5">
              <span style={{ color: theme.muted }}>字体</span>
              {(Object.keys(FONT_FAMILIES) as ReaderFont[]).map((fKey) => (
                <button
                  key={fKey}
                  type="button"
                  onClick={() => updatePref('font', fKey)}
                  className="rounded border px-2 py-0.5 text-[11px]"
                  style={
                    prefs.font === fKey
                      ? {
                          backgroundColor: theme.text,
                          color: theme.barBg,
                          borderColor: theme.text,
                        }
                      : { borderColor: theme.border, color: theme.text }
                  }
                >
                  {FONT_FAMILIES[fKey].label}
                </button>
              ))}
            </div>

            {/* 字号 */}
            <div className="flex items-center gap-1.5">
              <span style={{ color: theme.muted }}>字号</span>
              <button
                type="button"
                onClick={() => updatePref('fontSize', Math.max(14, prefs.fontSize - 1))}
                className="rounded border px-1.5 py-0.5"
                style={{ borderColor: theme.border }}
              >
                A-
              </button>
              <span className="w-8 text-center font-medium">{prefs.fontSize}</span>
              <button
                type="button"
                onClick={() => updatePref('fontSize', Math.min(28, prefs.fontSize + 1))}
                className="rounded border px-1.5 py-0.5"
                style={{ borderColor: theme.border }}
              >
                A+
              </button>
            </div>

            {/* 行距 */}
            <div className="flex items-center gap-1.5">
              <span style={{ color: theme.muted }}>行距</span>
              {[1.6, 1.9, 2.2].map((lh) => (
                <button
                  key={lh}
                  type="button"
                  onClick={() => updatePref('lineHeight', lh)}
                  className="rounded border px-1.5 py-0.5"
                  style={
                    prefs.lineHeight === lh
                      ? { backgroundColor: theme.text, color: theme.barBg, borderColor: theme.text }
                      : { borderColor: theme.border }
                  }
                >
                  {lh}
                </button>
              ))}
            </div>

            {/* 版心宽度 */}
            <div className="flex items-center gap-1.5">
              <span style={{ color: theme.muted }}>页宽</span>
              {[
                { w: 640, label: '窄' },
                { w: 760, label: '中' },
                { w: 940, label: '宽' },
              ].map((opt) => (
                <button
                  key={opt.w}
                  type="button"
                  onClick={() => updatePref('maxWidth', opt.w)}
                  className="rounded border px-2 py-0.5"
                  style={
                    prefs.maxWidth === opt.w
                      ? { backgroundColor: theme.text, color: theme.barBg, borderColor: theme.text }
                      : { borderColor: theme.border }
                  }
                >
                  {opt.label}
                </button>
              ))}
            </div>

            {/* 首行缩进 */}
            <button
              type="button"
              onClick={() => updatePref('indent', !prefs.indent)}
              className="rounded border px-2 py-0.5"
              style={
                prefs.indent
                  ? { backgroundColor: theme.text, color: theme.barBg, borderColor: theme.text }
                  : { borderColor: theme.border }
              }
            >
              首行缩进：{prefs.indent ? '开' : '关'}
            </button>
          </div>
        )}

        {/* 主体区域（左侧目录抽屉 + 中央书页） */}
        <div className="relative flex min-h-0 flex-1 overflow-hidden">
          {showToc && hasToc && (
            <div
              className="absolute inset-y-0 left-0 z-20 flex w-60 shrink-0 flex-col border-r shadow-lg md:static md:z-auto md:w-56 md:shadow-none"
              style={{ backgroundColor: theme.barBg, borderColor: theme.border }}
            >
              <div
                className="flex items-center justify-between border-b px-3 py-2 text-[12px] font-semibold"
                style={{ borderColor: theme.border }}
              >
                <span>章节目录 ({hasRemoteToc ? chapters.length : inlineToc.length})</span>
                <button type="button" onClick={() => setShowToc(false)} title="收起目录">
                  <X className="h-3.5 w-3.5" />
                </button>
              </div>
              <div className="min-h-0 flex-1 space-y-1 overflow-y-auto p-2">
                {hasRemoteToc
                  ? chapters.map((ch, idx) => (
                      <button
                        key={`${ch.id}-${idx}`}
                        type="button"
                        onClick={() => {
                          onSwitchChapter?.(idx)
                          if (typeof window !== 'undefined' && window.innerWidth < 768) {
                            setShowToc(false)
                          }
                        }}
                        className="w-full truncate rounded px-2.5 py-1.5 text-left text-[12px]"
                        style={
                          idx === chapterIndex
                            ? { backgroundColor: theme.text, color: theme.barBg }
                            : { color: theme.text }
                        }
                        title={convertText(ch.title)}
                      >
                        {convertText(ch.title)}
                      </button>
                    ))
                  : inlineToc.map((item, idx) => (
                      <button
                        key={`${item.paraIndex}-${idx}`}
                        type="button"
                        onClick={() => {
                          const target = scrollRef.current?.querySelector(
                            `[data-para-idx="${item.paraIndex}"]`,
                          )
                          if (target instanceof HTMLElement) {
                            target.scrollIntoView({ behavior: 'smooth', block: 'start' })
                          }
                          setActiveInlineTocIdx(idx)
                          if (typeof window !== 'undefined' && window.innerWidth < 768) {
                            setShowToc(false)
                          }
                        }}
                        className="w-full truncate rounded px-2.5 py-1.5 text-left text-[12px]"
                        style={
                          idx === activeInlineTocIdx
                            ? { backgroundColor: theme.text, color: theme.barBg }
                            : { color: theme.text }
                        }
                        title={convertText(item.title)}
                      >
                        {convertText(item.title)}
                      </button>
                    ))}
              </div>
            </div>
          )}

          <div
            ref={scrollRef}
            onScroll={(e) => {
              const el = e.currentTarget
              const maxScroll = el.scrollHeight - el.clientHeight
              const ratio = maxScroll > 0 ? el.scrollTop / maxScroll : 1
              setScrollPct(Math.round(ratio * 100))
              if (!hasRemoteToc && inlineToc.length > 0) {
                let currentIdx = 0
                for (let i = 0; i < inlineToc.length; i++) {
                  const anchor = el.querySelector(
                    `[data-para-idx="${inlineToc[i].paraIndex}"]`,
                  )
                  if (anchor instanceof HTMLElement && anchor.offsetTop <= el.scrollTop + 60) {
                    currentIdx = i
                  } else if (anchor) {
                    break
                  }
                }
                setActiveInlineTocIdx((prev) => (prev === currentIdx ? prev : currentIdx))
              }
              if (!incognito && reader?.progressKey && !reader.loading) {
                if (saveTimerRef.current !== null) {
                  window.clearTimeout(saveTimerRef.current)
                }
                const key = reader.progressKey
                const chIdx = reader.chapterIndex ?? 0
                const totalCh = reader.chapters?.length || 1
                const contentLen = reader.content?.length
                saveTimerRef.current = window.setTimeout(() => {
                  persistNovelProgress(key, chIdx, ratio, totalCh, contentLen)
                }, 350)
              }
            }}
            className="min-h-0 flex-1 overflow-y-auto px-4 py-6 sm:px-8"
          >
            {translating && translateProgress && (
              <div
                className="mx-auto mb-4 flex items-center justify-center gap-2 rounded-md border px-3 py-1.5 text-[12px]"
                style={{
                  maxWidth: `${prefs.maxWidth}px`,
                  backgroundColor: theme.barBg,
                  borderColor: theme.border,
                  color: theme.muted,
                }}
              >
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                {translateProgress}
              </div>
            )}

            <article
              onClick={(e) => {
                const sel = window.getSelection?.()?.toString()
                if (sel) return
                const el = scrollRef.current
                if (!el) return
                const rect = el.getBoundingClientRect()
                const relY = (e.clientY - rect.top) / Math.max(1, rect.height)
                if (relY > 0.68) {
                  el.scrollBy({ top: Math.round(el.clientHeight * 0.8), behavior: 'smooth' })
                } else if (relY < 0.28) {
                  el.scrollBy({ top: -Math.round(el.clientHeight * 0.8), behavior: 'smooth' })
                }
              }}
              className="mx-auto rounded-lg border px-4 py-6 shadow-sm sm:px-10 sm:py-10"
              style={{
                maxWidth: `${prefs.maxWidth}px`,
                backgroundColor: theme.paperBg,
                borderColor: theme.border,
                fontFamily: font.css,
                fontSize: `${prefs.fontSize}px`,
                lineHeight: prefs.lineHeight,
              }}
            >
              {reader?.loading ? (
                <div
                  className="flex flex-col items-center justify-center gap-2 py-20 text-[13px]"
                  style={{ color: theme.muted }}
                >
                  <Loader2 className="h-5 w-5 animate-spin" />
                  <span>正在加载小说正文...</span>
                </div>
              ) : (
                <>
                  <header
                    className="mb-7 border-b pb-4 text-center"
                    style={{ borderColor: theme.border }}
                  >
                    <h2 className="text-[1.25em] font-bold tracking-wide">{displayTitle}</h2>
                    {displayChapterTitle && displayChapterTitle !== displayTitle && (
                      <div className="mt-1.5 text-[0.82em]" style={{ color: theme.muted }}>
                        {displayChapterTitle}
                      </div>
                    )}
                  </header>

                  {displayParagraphs.length === 0 ? (
                    <div className="py-12 text-center text-[13px]" style={{ color: theme.muted }}>
                      <BookOpen className="mx-auto mb-2 h-6 w-6 opacity-50" />
                      暂无正文内容
                    </div>
                  ) : (
                    <div className="space-y-4">
                      {displayParagraphs.map((para, idx) => {
                        const isHeading =
                          inlineTocParaSet.has(idx) || /^===\s*.+\s*===$/.test(para.trim())
                        const translated =
                          translatedLines && translateTarget !== 'none'
                            ? translatedLines[idx]
                            : undefined
                        if (translated && translateDisplay === 'replace') {
                          return (
                            <p
                              key={idx}
                              data-para-idx={idx}
                              style={{ textIndent: !isHeading && prefs.indent ? '2em' : undefined }}
                              className={cn('break-words', isHeading && 'pt-3 font-semibold')}
                            >
                              {translated}
                            </p>
                          )
                        }
                        if (translated && translateDisplay === 'bilingual') {
                          return (
                            <div key={idx} data-para-idx={idx} className="space-y-1.5">
                              <p
                                style={{
                                  textIndent: !isHeading && prefs.indent ? '2em' : undefined,
                                  color: theme.muted,
                                }}
                                className={cn(
                                  'break-words text-[0.9em]',
                                  isHeading && 'pt-3 font-semibold',
                                )}
                              >
                                {para}
                              </p>
                              <p
                                style={{ textIndent: !isHeading && prefs.indent ? '2em' : undefined }}
                                className={cn('break-words', isHeading && 'font-semibold')}
                              >
                                {translated}
                              </p>
                            </div>
                          )
                        }
                        return (
                          <p
                            key={idx}
                            data-para-idx={idx}
                            style={{ textIndent: !isHeading && prefs.indent ? '2em' : undefined }}
                            className={cn('break-words', isHeading && 'pt-3 font-semibold')}
                          >
                            {para}
                          </p>
                        )
                      })}
                    </div>
                  )}
                </>
              )}
            </article>
          </div>
        </div>

        {/* 底部状态与章节切换栏 */}
        <div
          className="flex flex-wrap items-center justify-between gap-2 border-t px-4 py-2 text-[11.5px]"
          style={{ backgroundColor: theme.barBg, borderColor: theme.border, color: theme.muted }}
        >
          <div className="flex items-center gap-3">
            <span>共 {rawParagraphs.length} 段 · {reader?.content?.length ?? 0} 字</span>
            <span>阅读进度 {scrollPct}%</span>
            {!reader?.loading && scrollPct > 0 && (
              <button
                type="button"
                onClick={handleScrollToTop}
                className="inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[11px] transition-colors hover:opacity-80"
                style={{ borderColor: theme.border, color: theme.text }}
                title="回到本章开头并重置阅读位置"
              >
                <ArrowUpToLine className="h-3 w-3" />
                回到开头
              </button>
            )}
          </div>
          {chapters.length > 1 && onSwitchChapter ? (
            <div className="flex items-center gap-2">
              <Button
                variant="outline"
                size="sm"
                disabled={reader?.loading || !hasPrevChapter}
                onClick={() => onSwitchChapter(chapterIndex - 1)}
                className="h-7 px-2.5 text-[11.5px]"
              >
                <ChevronLeft className="mr-0.5 h-3.5 w-3.5" />
                上一章
              </Button>
              <span>
                第 {chapterIndex + 1} / {chapters.length} 章
              </span>
              <Button
                variant="outline"
                size="sm"
                disabled={reader?.loading || !hasNextChapter}
                onClick={() => onSwitchChapter(chapterIndex + 1)}
                className="h-7 px-2.5 text-[11.5px]"
              >
                下一章
                <ChevronRight className="ml-0.5 h-3.5 w-3.5" />
              </Button>
            </div>
          ) : (
            <span>
              {prefs.scriptMode === 's'
                ? '已开启：繁体→简体自动转换'
                : prefs.scriptMode === 't'
                  ? '已开启：简体→繁体转换'
                  : '原文显示'}
            </span>
          )}
        </div>
      </DialogContent>
    </Dialog>
  )
}
