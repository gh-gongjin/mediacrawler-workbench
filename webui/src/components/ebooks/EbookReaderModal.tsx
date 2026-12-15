import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import ePub, { type Book as EpubBook, type NavItem, type Rendition } from 'epubjs'
import * as pdfjsLib from 'pdfjs-dist'
import pdfWorkerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import {
  ArrowLeft,
  BookDown,
  Bookmark,
  ChevronLeft,
  ChevronRight,
  Copy,
  Download,
  FileDown,
  Headphones,
  Highlighter,
  Languages,
  List,
  Loader2,
  Minus,
  Pause,
  Play,
  Plus,
  Search,
  Send,
  Sparkles,
  Square,
  Trash2,
  Type,
  X,
} from 'lucide-react'
import { toast } from 'sonner'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { ebooksApi, ttsApi } from '@/lib/api'
import {
  getSavedListenProgress,
  type SavedListenProgress,
  useEbookAudioStore,
} from '@/store/ebookAudioStore'
import type { TtsTask, TtsVoice } from '@/types/tts'
import type {
  EbookAiCitation,
  EbookBilingualExportJob,
  EbookBookmark,
  EbookFormat,
  EbookItem,
  EbookTranslateCapabilities,
  EbookTranslateEngine,
  OpdsDownloadLink,
} from '@/types/ebook'
import { cn } from '@/lib/utils'

pdfjsLib.GlobalWorkerOptions.workerSrc = pdfWorkerUrl

type ReaderTheme = 'light' | 'sepia' | 'dark'
type ReaderFontFamily = 'sans' | 'serif' | 'kai'
type HighlightColor = 'amber' | 'emerald' | 'sky'

const READER_PREFS_KEY = 'mw_ebook_reader_prefs'

const FONT_FAMILY_CSS: Record<ReaderFontFamily, string> = {
  sans: 'system-ui, -apple-system, "Segoe UI", Roboto, "PingFang SC", "Microsoft YaHei", sans-serif',
  serif: 'Georgia, "Noto Serif SC", "Songti SC", "SimSun", serif',
  kai: '"Kaiti SC", "STKaiti", "KaiTi", Georgia, serif',
}

const HIGHLIGHT_COLOR_HEX: Record<HighlightColor, string> = {
  amber: '#f59e0b',
  emerald: '#10b981',
  sky: '#0ea5e9',
}

function loadReaderPrefs(): { theme: ReaderTheme; fontSize: number; fontFamily: ReaderFontFamily } {
  try {
    const raw = localStorage.getItem(READER_PREFS_KEY)
    if (raw) {
      const p = JSON.parse(raw) as Partial<{
        theme: ReaderTheme
        fontSize: number
        fontFamily: ReaderFontFamily
      }>
      const theme: ReaderTheme = p.theme === 'sepia' || p.theme === 'dark' ? p.theme : 'light'
      const fontSize =
        typeof p.fontSize === 'number' && p.fontSize >= 12 && p.fontSize <= 28 ? p.fontSize : 17
      const fontFamily: ReaderFontFamily =
        p.fontFamily === 'serif' || p.fontFamily === 'kai' ? p.fontFamily : 'sans'
      return { theme, fontSize, fontFamily }
    }
  } catch {
    // ignore
  }
  return { theme: 'light', fontSize: 17, fontFamily: 'sans' }
}

interface SearchMatchItem {
  id: string
  excerpt: string
  cfi?: string
  offset?: number
  label?: string
}

interface TocEntry {
  id: string
  label: string
  href?: string
  page?: number
  offset?: number
}

export interface EbookPreviewTarget {
  title: string
  author: string
  format: EbookFormat
  url: string
  cover_url?: string
  downloads?: OpdsDownloadLink[]
}

interface EbookReaderModalProps {
  book?: EbookItem | null
  preview?: EbookPreviewTarget | null
  onSwitchPreview?: (dl: OpdsDownloadLink) => void
  onDownloadPreview?: () => void
  onGoVoices?: () => void
  onClose: () => void
}

const THEME_STYLES: Record<ReaderTheme, { bg: string; text: string; bar: string }> = {
  light: { bg: 'bg-white', text: 'text-slate-900', bar: 'bg-slate-50 border-slate-200 text-slate-800' },
  sepia: { bg: 'bg-[#f6eedc]', text: 'text-[#433422]', bar: 'bg-[#efe4cc] border-[#dfd0b0] text-[#433422]' },
  dark: { bg: 'bg-[#17191c]', text: 'text-slate-200', bar: 'bg-[#1f2227] border-slate-800 text-slate-200' },
}

export function EbookReaderModal({
  book,
  preview,
  onSwitchPreview,
  onDownloadPreview,
  onGoVoices,
  onClose,
}: EbookReaderModalProps) {
  const isPreview = !book && Boolean(preview)
  const bookId = book?.id ?? ''
  const activeTitle = book?.title ?? preview?.title ?? ''
  const activeAuthor = book?.author ?? preview?.author ?? ''
  const activeFormat: EbookFormat = book?.format ?? preview?.format ?? 'epub'
  const contentUrl = book
    ? ebooksApi.fileUrl(book.id)
    : preview
      ? ebooksApi.previewUrl(preview.url, preview.format)
      : ''
  const downloadHref = book ? ebooksApi.fileUrl(book.id, true) : preview?.url ?? ''

  const initialPrefs = useMemo(() => loadReaderPrefs(), [])
  const [theme, setTheme] = useState<ReaderTheme>(initialPrefs.theme)
  const [fontSize, setFontSize] = useState(initialPrefs.fontSize)
  const [fontFamily, setFontFamily] = useState<ReaderFontFamily>(initialPrefs.fontFamily)
  const [drawerOpen, setDrawerOpen] = useState(false)
  const [drawerTab, setDrawerTab] = useState<'toc' | 'bookmarks' | 'search'>('toc')
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [searchQuery, setSearchQuery] = useState('')
  const [searching, setSearching] = useState(false)
  const [searchResults, setSearchResults] = useState<SearchMatchItem[]>([])
  const [loading, setLoading] = useState(true)
  const [loadProgressText, setLoadProgressText] = useState('')
  const [errorMsg, setErrorMsg] = useState('')
  const [percent, setPercent] = useState<number>(book?.progress?.percent ?? 0)
  const [toc, setToc] = useState<TocEntry[]>([])
  const [bookmarks, setBookmarks] = useState<EbookBookmark[]>([])

  // EPUB refs
  const epubContainerRef = useRef<HTMLDivElement>(null)
  const epubBookRef = useRef<EpubBook | null>(null)
  const renditionRef = useRef<Rendition | null>(null)
  const currentCfiRef = useRef<string | null>(book?.progress?.cfi ?? null)

  // PDF refs & state
  const pdfCanvasRef = useRef<HTMLCanvasElement>(null)
  const pdfDocRef = useRef<pdfjsLib.PDFDocumentProxy | null>(null)
  const [pdfPage, setPdfPage] = useState<number>(book?.progress?.page || 1)
  const [pdfNumPages, setPdfNumPages] = useState<number>(0)
  const [pdfScale, setPdfScale] = useState<number>(1.3)

  // TXT / MD state
  const textScrollRef = useRef<HTMLDivElement>(null)
  const [textContent, setTextContent] = useState<string>('')

  const saveTimerRef = useRef<number | null>(null)
  const lastWheelAtRef = useRef<number>(0)
  const epubRangeRef = useRef<{ startCfi?: string; endCfi?: string }>({})
  const [epubPageTick, setEpubPageTick] = useState(0)

  // 翻译状态（划词翻译与当前页双语对照各自独立，避免划词切换语言误触发整页重译）
  const [translateCaps, setTranslateCaps] = useState<EbookTranslateCapabilities | null>(null)
  const [targetLang, setTargetLang] = useState('zh')
  const [translateEngine, setTranslateEngine] = useState<EbookTranslateEngine>('auto')
  const [selectionTargetLang, setSelectionTargetLang] = useState('zh')
  const [selectionEngine, setSelectionEngine] = useState<EbookTranslateEngine>('auto')
  const [bilingualOpen, setBilingualOpen] = useState(false)
  const [bilingualLoading, setBilingualLoading] = useState(false)
  const [bilingualError, setBilingualError] = useState('')
  const [bilingualPairs, setBilingualPairs] = useState<Array<{ src: string; tr: string }>>([])
  const [bilingualEngineUsed, setBilingualEngineUsed] = useState('')
  const [selectionState, setSelectionState] = useState<{
    text: string
    translated: string
    loading: boolean
    error: string
    engineUsed: string
    cfiRange?: string
  } | null>(null)
  const [highlightColor, setHighlightColor] = useState<HighlightColor>('amber')
  const [highlightNote, setHighlightNote] = useState('')
  const [highlightSaving, setHighlightSaving] = useState(false)
  const [exportJob, setExportJob] = useState<EbookBilingualExportJob | null>(null)
  const [exportStarting, setExportStarting] = useState(false)
  const [autoIngest, setAutoIngest] = useState(true)
  const [glossaryOpen, setGlossaryOpen] = useState(false)
  const [glossaryText, setGlossaryText] = useState('')
  // AI 导读与原著问答
  const [aiOpen, setAiOpen] = useState(false)
  const [aiTab, setAiTab] = useState<'summary' | 'ask'>('summary')
  const [aiSummary, setAiSummary] = useState('')
  const [aiSummaryLoading, setAiSummaryLoading] = useState(false)
  const [aiSummaryError, setAiSummaryError] = useState('')
  const [aiQuestion, setAiQuestion] = useState('')
  const [aiAskLoading, setAiAskLoading] = useState(false)
  const [aiMessages, setAiMessages] = useState<
    Array<{ role: 'user' | 'assistant'; content: string; citations?: EbookAiCitation[] }>
  >([])
  // AI 听书（全局后台播放器 + 断点续听 + 选段起播）
  const audioStore = useEbookAudioStore()
  const listenBookKey = bookId || activeTitle || 'preview'
  const [listenOpen, setListenOpen] = useState(false)
  const [listenParagraphs, setListenParagraphs] = useState<string[]>([])
  const [savedListen, setSavedListen] = useState<SavedListenProgress | null>(null)
  const [ttsVoices, setTtsVoices] = useState<TtsVoice[]>([])
  const [ttsStatus, setTtsStatus] = useState<{
    loaded: boolean
    runtimeReady: boolean
    modelsReady: boolean
  }>({ loaded: false, runtimeReady: false, modelsReady: false })
  const [selectedVoiceId, setSelectedVoiceId] = useState('')
  const [ttsTask, setTtsTask] = useState<TtsTask | null>(null)
  const [ttsGenerating, setTtsGenerating] = useState(false)

  useEffect(() => {
    try {
      localStorage.setItem(READER_PREFS_KEY, JSON.stringify({ theme, fontSize, fontFamily }))
    } catch {
      // ignore
    }
  }, [theme, fontSize, fontFamily])

  const translateSelection = useCallback(
    async (
      rawText: string,
      langOverride?: string,
      engineOverride?: EbookTranslateEngine,
      cfiRangeOverride?: string,
    ) => {
      const text = rawText.replace(/\s+/g, ' ').trim()
      if (text.length < 2 || text.length > 2000) return
      const lang = langOverride ?? selectionTargetLang
      const eng = engineOverride ?? selectionEngine
      setSelectionState((prev) => ({
        text,
        translated: '',
        loading: true,
        error: '',
        engineUsed: '',
        cfiRange: cfiRangeOverride ?? prev?.cfiRange,
      }))
      try {
        const { data } = await ebooksApi.translate({
          texts: [text],
          source_lang: 'auto',
          target_lang: lang,
          engine: eng,
        })
        setSelectionState((prev) => ({
          text,
          translated: data.translations[0] || '',
          loading: false,
          error: '',
          engineUsed: data.engine_used,
          cfiRange: cfiRangeOverride ?? prev?.cfiRange,
        }))
      } catch (err: unknown) {
        const msg =
          (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
          '翻译失败，请检查模型设置'
        setSelectionState((prev) => ({
          text,
          translated: '',
          loading: false,
          error: msg,
          engineUsed: '',
          cfiRange: cfiRangeOverride ?? prev?.cfiRange,
        }))
      }
    },
    [selectionTargetLang, selectionEngine],
  )
  const translateSelectionRef = useRef(translateSelection)
  useEffect(() => {
    translateSelectionRef.current = translateSelection
  }, [translateSelection])

  const scheduleSaveProgress = useCallback(
    (payload: { cfi?: string | null; page?: number | null; scroll_offset?: number | null; percent: number }) => {
      if (!bookId) return
      if (saveTimerRef.current) {
        window.clearTimeout(saveTimerRef.current)
      }
      saveTimerRef.current = window.setTimeout(() => {
        void ebooksApi.saveProgress(bookId, payload).catch(() => {})
      }, 500)
    },
    [bookId],
  )

  useEffect(() => {
    void ebooksApi
      .translateCapabilities()
      .then((res) => setTranslateCaps(res.data))
      .catch(() => {})
    if (bookId) {
      void ebooksApi.listBookmarks(bookId).then((res) => setBookmarks(res.data.items)).catch(() => {})
      void ebooksApi
        .listBilingualExports(bookId)
        .then((res) => {
          const latest = res.data.items?.[0]
          if (latest) setExportJob(latest)
        })
        .catch(() => {})
    }
    return () => {
      if (saveTimerRef.current) window.clearTimeout(saveTimerRef.current)
    }
  }, [bookId])

  useEffect(() => {
    if (!listenOpen) return
    setSavedListen(getSavedListenProgress(listenBookKey))
    void ttsApi
      .status()
      .then((res) => {
        setTtsStatus({
          loaded: true,
          runtimeReady: Boolean(res.data.runtime?.ready),
          modelsReady: Boolean(res.data.models?.ready),
        })
        const statusVoices = res.data.voices || []
        if (statusVoices.length > 0) {
          setTtsVoices(statusVoices)
          setSelectedVoiceId((prev) => prev || statusVoices[0].id)
        }
      })
      .catch(() => setTtsStatus({ loaded: true, runtimeReady: false, modelsReady: false }))
    void ttsApi
      .voices()
      .then((res) => {
        const list = res.data.voices || []
        if (list.length > 0) {
          setTtsVoices(list)
          setSelectedVoiceId((prev) => prev || list[0].id)
        }
      })
      .catch(() => {})
  }, [listenOpen, listenBookKey])

  useEffect(() => {
    if (!ttsTask || (ttsTask.status !== 'queued' && ttsTask.status !== 'processing')) return
    const timer = window.setInterval(() => {
      void ttsApi
        .task(ttsTask.id)
        .then((res) => {
          setTtsTask(res.data)
          if (res.data.status === 'completed') {
            audioStore.playTtsAudio({
              bookKey: listenBookKey,
              title: activeTitle,
              taskId: res.data.id,
              rate: audioStore.rate,
            })
          } else if (res.data.status === 'failed' && res.data.error) {
            toast.error(res.data.error)
          }
        })
        .catch(() => {})
    }, 1200)
    return () => window.clearInterval(timer)
  }, [ttsTask, audioStore, listenBookKey, activeTitle])

  useEffect(() => {
    if (!exportJob || (exportJob.status !== 'queued' && exportJob.status !== 'running')) return
    const timer = window.setInterval(() => {
      void ebooksApi
        .getBilingualExport(exportJob.id)
        .then((res) => {
          const next = res.data.job
          setExportJob(next)
          if (next.status === 'completed') {
            toast.success('整本双语 EPUB 已生成，可点击下载')
          } else if (next.status === 'failed' && next.error) {
            toast.error(next.error)
          }
        })
        .catch(() => {})
    }, 1200)
    return () => window.clearInterval(timer)
  }, [exportJob])

  const parsedGlossary = useMemo(() => {
    const out: Record<string, string> = {}
    for (const rawLine of glossaryText.split(/\r?\n/)) {
      const line = rawLine.trim()
      if (!line) continue
      const sepIdx = line.includes('=') ? line.indexOf('=') : line.indexOf('->')
      if (sepIdx <= 0) continue
      const sepLen = line.includes('=') ? 1 : 2
      const src = line.slice(0, sepIdx).trim()
      const dst = line.slice(sepIdx + sepLen).trim()
      if (src && dst) out[src] = dst
    }
    return out
  }, [glossaryText])

  const handleStartBilingualExport = useCallback(async () => {
    if (!bookId || exportStarting) return
    setExportStarting(true)
    try {
      const { data } = await ebooksApi.startBilingualExport(bookId, {
        source_lang: 'auto',
        target_lang: targetLang,
        engine: translateEngine,
        auto_ingest: autoIngest,
        glossary: Object.keys(parsedGlossary).length > 0 ? parsedGlossary : undefined,
      })
      setExportJob(data.job)
      toast.success('已启动整本双语 EPUB 翻译导出')
    } catch (err: unknown) {
      const msg =
        (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
        '启动整本导出失败'
      toast.error(msg)
    } finally {
      setExportStarting(false)
    }
  }, [autoIngest, bookId, exportStarting, parsedGlossary, targetLang, translateEngine])

  const handleCancelBilingualExport = useCallback(async () => {
    if (!exportJob) return
    try {
      const { data } = await ebooksApi.cancelBilingualExport(exportJob.id)
      setExportJob(data.job)
      toast.info('已取消双语 EPUB 导出')
    } catch {
      // ignore
    }
  }, [exportJob])

  // ---------- EPUB 初始化 ----------
  useEffect(() => {
    if (activeFormat !== 'epub' || !contentUrl) return
    let cancelled = false
    const abortCtrl = new AbortController()
    setLoading(true)
    setLoadProgressText(isPreview ? '正在连接远端书源...' : '')
    setErrorMsg('')

    const init = async () => {
      try {
        const resp = await fetch(contentUrl, { signal: abortCtrl.signal })
        if (!resp.ok) {
          let detail = `加载失败 (${resp.status})`
          try {
            const j = (await resp.json()) as { detail?: string }
            if (j?.detail) detail = j.detail
          } catch {
            // ignore
          }
          throw new Error(detail)
        }
        let buf: ArrayBuffer
        const totalBytes = Number(resp.headers.get('content-length') || 0)
        if (resp.body && typeof resp.body.getReader === 'function') {
          const reader = resp.body.getReader()
          const chunks: Uint8Array[] = []
          let received = 0
          while (true) {
            const { done, value } = await reader.read()
            if (done) break
            if (value) {
              chunks.push(value)
              received += value.byteLength
              const mb = (received / (1024 * 1024)).toFixed(1)
              if (totalBytes > 0) {
                const totalMb = (totalBytes / (1024 * 1024)).toFixed(1)
                const pct = Math.min(100, Math.round((received / totalBytes) * 100))
                setLoadProgressText(`正在接收：${mb} MB / ${totalMb} MB (${pct}%)`)
              } else {
                setLoadProgressText(`已接收：${mb} MB...`)
              }
            }
          }
          const merged = new Uint8Array(received)
          let offset = 0
          for (const c of chunks) {
            merged.set(c, offset)
            offset += c.byteLength
          }
          buf = merged.buffer
        } else {
          buf = await resp.arrayBuffer()
        }
        if (cancelled || !epubContainerRef.current) return
        setLoadProgressText('正在解析目录与排版...')

        const epubObj = ePub(buf)
        epubBookRef.current = epubObj

        const rendition = epubObj.renderTo(epubContainerRef.current, {
          width: '100%',
          height: '100%',
          spread: 'auto',
        })
        renditionRef.current = rendition

        rendition.themes.register('light', { body: { color: '#0f172a', background: '#ffffff' } })
        rendition.themes.register('sepia', { body: { color: '#433422', background: '#f6eedc' } })
        rendition.themes.register('dark', { body: { color: '#e2e8f0', background: '#17191c' } })
        rendition.themes.select(theme)
        rendition.themes.fontSize(`${fontSize}px`)

        rendition.hooks.content.register((contents: { document?: Document; window?: Window }) => {
          const doc = contents?.document
          if (!doc) return
          doc.addEventListener(
            'wheel',
            (e: WheelEvent) => {
              const delta = Math.abs(e.deltaY) >= Math.abs(e.deltaX) ? e.deltaY : e.deltaX
              if (Math.abs(delta) < 12) return
              const now = Date.now()
              if (now - lastWheelAtRef.current < 240) return
              lastWheelAtRef.current = now
              e.preventDefault()
              if (delta > 0) void rendition.next()
              else void rendition.prev()
            },
            { passive: false },
          )
          doc.addEventListener('mouseup', () => {
            window.setTimeout(() => {
              const sel = contents.window?.getSelection?.() || doc.getSelection?.()
              const selected = sel?.toString().trim() || ''
              if (selected.length >= 2) {
                let cfiRange: string | undefined
                try {
                  const cfiFn = (contents as { cfiFromRange?: (r: Range) => string }).cfiFromRange
                  if (cfiFn && sel && sel.rangeCount > 0) {
                    cfiRange = cfiFn.call(contents, sel.getRangeAt(0))
                  }
                } catch {
                  cfiRange = undefined
                }
                void translateSelectionRef.current(selected, undefined, undefined, cfiRange)
              }
            }, 30)
          })
        })

        rendition.on('keydown', (e: KeyboardEvent) => {
          if (e.key === 'ArrowLeft' || e.key === 'PageUp') {
            e.preventDefault()
            void rendition.prev()
          } else if (e.key === 'ArrowRight' || e.key === 'PageDown' || e.key === ' ') {
            e.preventDefault()
            void rendition.next()
          } else if (e.key === 'Escape') {
            onClose()
          }
        })

        rendition.on('relocated', (loc: { start?: { cfi?: string }; end?: { cfi?: string } }) => {
          const cfi = loc?.start?.cfi
          if (!cfi) return
          currentCfiRef.current = cfi
          epubRangeRef.current = { startCfi: loc?.start?.cfi, endCfi: loc?.end?.cfi }
          setEpubPageTick((v) => v + 1)
          let pct = 0
          try {
            if (epubObj.locations && typeof epubObj.locations.percentageFromCfi === 'function') {
              const raw = epubObj.locations.percentageFromCfi(cfi)
              if (Number.isFinite(raw)) pct = Math.min(100, Math.max(0, Math.round(raw * 100)))
            }
          } catch {
            pct = 0
          }
          setPercent(pct)
          scheduleSaveProgress({ cfi, percent: pct })
        })

        await rendition.display(book?.progress?.cfi || undefined)
        if (cancelled) return
        setLoading(false)

        const nav = await epubObj.loaded.navigation
        const flat: TocEntry[] = []
        if (nav?.toc) {
          const walk = (items: NavItem[], depth = 0) => {
            for (const item of items) {
              flat.push({
                id: item.id || item.href,
                label: `${'　'.repeat(depth)}${item.label.trim()}`,
                href: item.href,
              })
              if (item.subitems?.length) walk(item.subitems, depth + 1)
            }
          }
          walk(nav.toc)
        }
        if (!cancelled) setToc(flat)

        // 部分 EPUB 目录不完整或全是重复的版权标题（如 Project Gutenberg），自动扫描正文章节标题替换
        const uniqueLabels = new Set(flat.map((item) => item.label.trim()).filter(Boolean))
        const tocLooksBroken =
          flat.length <= 2 || uniqueLabels.size <= Math.max(2, Math.floor(flat.length / 2))
        if (!cancelled && tocLooksBroken) {
          const spineItems = (epubObj.spine as unknown as {
            spineItems?: Array<{
              href: string
              document?: Document | null
              contents?: Element | null
              load: (loader: unknown) => Promise<Document | Element>
              cfiFromElement?: (el: Element) => string
              unload: () => void
            }>
          })?.spineItems
          if (spineItems && spineItems.length > 0) {
            const fallbackToc: TocEntry[] = []
            const isBoilerplate = (txt: string) =>
              /^(notice|cover|the project gutenberg|project gutenberg|title:|author:|release date:|language:|credits:)/i.test(
                txt.trim(),
              )
            const chapterPattern =
              /^(第[零一二三四五六七八九十百千万0-9]+[章节回卷部篇](?:[\s　:：.、-].{0,45})?|Chapter\s+\d+(?:[\s.:：-].{0,45})?)$/i

            for (let i = 0; i < Math.min(spineItems.length, 200); i += 1) {
              if (cancelled) break
              const sItem = spineItems[i]
              const wasLoaded = Boolean(sItem.document)
              const addedForItem: TocEntry[] = []
              try {
                const loaded = await sItem.load(epubObj.load.bind(epubObj))
                const docLike = loaded as Document
                const rootEl =
                  sItem.contents ||
                  docLike?.body ||
                  docLike?.documentElement ||
                  (loaded as Element)
                if (rootEl && typeof rootEl.querySelectorAll === 'function') {
                  // 1) 扫描正文内所有「第X回/章」或 Chapter X 标题（包括 <p> / <div> / <h1~h4>），用 CFI 精准定位
                  const blocks = Array.from(rootEl.querySelectorAll('h1, h2, h3, h4, p, div'))
                  for (const el of blocks) {
                    const txt = (el.textContent || '').replace(/\s+/g, ' ').trim()
                    if (!txt || txt.length > 60 || isBoilerplate(txt)) continue
                    if (chapterPattern.test(txt)) {
                      let target = sItem.href
                      try {
                        const cfi = sItem.cfiFromElement?.(el)
                        if (cfi) target = cfi
                      } catch {
                        const hid = el.getAttribute('id')
                        if (hid) target = `${sItem.href}#${hid}`
                      }
                      addedForItem.push({
                        id: `spine-${i}-${addedForItem.length}-${sItem.href}`,
                        label: txt,
                        href: target,
                      })
                    }
                  }

                  // 2) 若没有章回正则命中，再退回到正文里的 h1~h4 标题
                  if (addedForItem.length === 0) {
                    const headings = Array.from(rootEl.querySelectorAll('h1, h2, h3, h4'))
                    for (const h of headings) {
                      const txt = (h.textContent || '').replace(/\s+/g, ' ').trim()
                      if (!txt || txt.length > 60 || isBoilerplate(txt)) continue
                      let target = sItem.href
                      try {
                        const cfi = sItem.cfiFromElement?.(h)
                        if (cfi) target = cfi
                      } catch {
                        const hid = h.getAttribute('id')
                        if (hid) target = `${sItem.href}#${hid}`
                      }
                      addedForItem.push({
                        id: `spine-${i}-h-${addedForItem.length}-${sItem.href}`,
                        label: txt,
                        href: target,
                      })
                    }
                  }
                }
                if (!wasLoaded) sItem.unload()
              } catch {
                // ignore single spine load error
              }
              if (addedForItem.length > 0) {
                fallbackToc.push(...addedForItem)
              } else {
                fallbackToc.push({
                  id: `spine-${i}-${sItem.href}`,
                  label: `第 ${i + 1} 节`,
                  href: sItem.href,
                })
              }
            }
            if (!cancelled && fallbackToc.length > 0) {
              setToc(fallbackToc)
            }
          }
        }

        void epubObj.ready
          .then(() => epubObj.locations.generate(1024))
          .then(() => {
            if (cancelled) return
            const cfi = currentCfiRef.current
            if (cfi && typeof epubObj.locations.percentageFromCfi === 'function') {
              const raw = epubObj.locations.percentageFromCfi(cfi)
              if (Number.isFinite(raw)) {
                const pct = Math.min(100, Math.max(0, Math.round(raw * 100)))
                setPercent(pct)
                scheduleSaveProgress({ cfi, percent: pct })
              }
            }
          })
          .catch(() => {})
      } catch (err) {
        if (!cancelled && (err as { name?: string })?.name !== 'AbortError') {
          setErrorMsg(err instanceof Error ? err.message : 'EPUB 解析失败')
          setLoading(false)
        }
      }
    }

    void init()
    return () => {
      cancelled = true
      abortCtrl.abort()
      try {
        renditionRef.current?.destroy()
        epubBookRef.current?.destroy()
      } catch {
        // ignore
      }
      renditionRef.current = null
      epubBookRef.current = null
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [contentUrl, activeFormat])

  useEffect(() => {
    if (activeFormat !== 'epub' || !renditionRef.current) return
    renditionRef.current.themes.select(theme)
    renditionRef.current.themes.fontSize(`${fontSize}px`)
    renditionRef.current.themes.font(FONT_FAMILY_CSS[fontFamily])
  }, [activeFormat, theme, fontSize, fontFamily])

  useEffect(() => {
    if (activeFormat !== 'epub' || !renditionRef.current || loading) return
    const annotations = (renditionRef.current as unknown as {
      annotations?: {
        highlight: (
          cfi: string,
          data?: Record<string, unknown>,
          cb?: () => void,
          cls?: string,
          styles?: Record<string, string>,
        ) => void
      }
    }).annotations
    if (!annotations) return
    for (const bm of bookmarks) {
      if (bm.excerpt && bm.location.startsWith('epubcfi(')) {
        const col = (bm.color as HighlightColor) || 'amber'
        const hex = HIGHLIGHT_COLOR_HEX[col] || HIGHLIGHT_COLOR_HEX.amber
        try {
          annotations.highlight(bm.location, {}, undefined, 'mw-hl', {
            fill: hex,
            'fill-opacity': '0.32',
          })
        } catch {
          // ignore invalid cfi
        }
      }
    }
  }, [activeFormat, bookmarks, loading])

  // ---------- PDF 初始化与渲染 ----------
  useEffect(() => {
    if (activeFormat !== 'pdf' || !contentUrl) return
    let cancelled = false
    setLoading(true)
    setErrorMsg('')

    const loadTask = pdfjsLib.getDocument({
      url: contentUrl,
      rangeChunkSize: 65536,
    })

    loadTask.promise
      .then(async (doc) => {
        if (cancelled) return
        pdfDocRef.current = doc
        setPdfNumPages(doc.numPages)
        const initial = Math.min(Math.max(1, book?.progress?.page || 1), doc.numPages)
        setPdfPage(initial)
        setLoading(false)

        try {
          const outline = await doc.getOutline()
          if (!cancelled && outline) {
            const entries: TocEntry[] = []
            for (let i = 0; i < outline.length; i += 1) {
              const item = outline[i]
              let pageNum: number | undefined
              if (Array.isArray(item.dest)) {
                try {
                  const idx = await doc.getPageIndex(item.dest[0] as never)
                  pageNum = idx + 1
                } catch {
                  pageNum = undefined
                }
              }
              entries.push({ id: `pdf-${i}`, label: item.title, page: pageNum })
            }
            setToc(entries)
          }
        } catch {
          // ignore outline errors
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setErrorMsg(err instanceof Error ? err.message : 'PDF 加载失败')
          setLoading(false)
        }
      })

    return () => {
      cancelled = true
      void loadTask.destroy()
      pdfDocRef.current = null
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [contentUrl, activeFormat])

  useEffect(() => {
    if (activeFormat !== 'pdf' || !pdfDocRef.current || !pdfCanvasRef.current || pdfNumPages === 0) return
    let cancelled = false
    let renderTask: pdfjsLib.RenderTask | null = null

    const renderPage = async () => {
      const doc = pdfDocRef.current
      const canvas = pdfCanvasRef.current
      if (!doc || !canvas) return
      const pageObj = await doc.getPage(pdfPage)
      if (cancelled) return
      const viewport = pageObj.getViewport({ scale: pdfScale })
      const dpr = window.devicePixelRatio || 1
      canvas.width = Math.floor(viewport.width * dpr)
      canvas.height = Math.floor(viewport.height * dpr)
      canvas.style.width = `${Math.floor(viewport.width)}px`
      canvas.style.height = `${Math.floor(viewport.height)}px`
      const ctx = canvas.getContext('2d')
      if (!ctx) return
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
      renderTask = pageObj.render({ canvasContext: ctx, viewport, canvas })
      await renderTask.promise
      const pct = Math.min(100, Math.round((pdfPage / pdfNumPages) * 100))
      setPercent(pct)
      scheduleSaveProgress({ page: pdfPage, percent: pct })
    }

    void renderPage().catch(() => {})
    return () => {
      cancelled = true
      renderTask?.cancel()
    }
  }, [activeFormat, pdfPage, pdfScale, pdfNumPages, scheduleSaveProgress])

  // ---------- TXT / MD 加载 ----------
  useEffect(() => {
    if ((activeFormat !== 'txt' && activeFormat !== 'md') || !contentUrl) return
    let cancelled = false
    setLoading(true)
    setErrorMsg('')

    fetch(contentUrl)
      .then(async (resp) => {
        if (!resp.ok) {
          let detail = `加载失败 (${resp.status})`
          try {
            const j = (await resp.json()) as { detail?: string }
            if (j?.detail) detail = j.detail
          } catch {
            // ignore
          }
          throw new Error(detail)
        }
        const buf = await resp.arrayBuffer()
        let text = new TextDecoder('utf-8', { fatal: false }).decode(buf)
        if (text.includes('\ufffd')) {
          try {
            text = new TextDecoder('gb18030').decode(buf)
          } catch {
            // keep utf-8
          }
        }
        if (cancelled) return
        setTextContent(text)
        setLoading(false)

        // 生成章节目录
        const lines = text.split(/\r?\n/)
        const chapters: TocEntry[] = []
        const chapterRe =
          activeFormat === 'md'
            ? /^#{1,3}\s+(.+)$/
            : /^(第[零一二三四五六七八九十百千万0-9]+[章节回卷部篇].{0,40}|Chapter\s+\d+.*)$/i
        let charCount = 0
        const totalChars = Math.max(1, text.length)
        lines.forEach((line, idx) => {
          const m = line.trim().match(chapterRe)
          if (m && chapters.length < 300) {
            chapters.push({
              id: `txt-${idx}`,
              label: (m[1] || m[0]).trim(),
              offset: charCount / totalChars,
            })
          }
          charCount += line.length + 1
        })
        setToc(chapters)

        window.requestAnimationFrame(() => {
          if (textScrollRef.current && book?.progress?.scroll_offset) {
            textScrollRef.current.scrollTop = book.progress.scroll_offset
          }
        })
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setErrorMsg(err instanceof Error ? err.message : '文本加载失败')
          setLoading(false)
        }
      })

    return () => {
      cancelled = true
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [contentUrl, activeFormat])

  useEffect(() => {
    if (activeFormat !== 'epub' || !renditionRef.current || !epubContainerRef.current) return
    const timer = window.setTimeout(() => {
      try {
        const el = epubContainerRef.current
        if (el) {
          renditionRef.current?.resize(el.clientWidth, el.clientHeight)
        }
      } catch {
        // ignore
      }
    }, 50)
    return () => window.clearTimeout(timer)
  }, [activeFormat, drawerOpen, bilingualOpen, aiOpen])

  // 提取当前页段落并翻译（支持 EPUB / PDF / TXT / MD）
  const extractCurrentPageParagraphs = useCallback(async (): Promise<string[]> => {
    if (activeFormat === 'epub' && renditionRef.current) {
      const rendition = renditionRef.current as unknown as {
        getContents?: () => Array<{ document?: Document }>
        getRange?: (cfi: string) => Range | null
      }
      const contents = rendition.getContents?.() ?? []
      const doc = contents[0]?.document
      if (!doc?.body) return []
      const blocks = Array.from(doc.body.querySelectorAll('p, h1, h2, h3, h4, li'))
      const { startCfi, endCfi } = epubRangeRef.current
      let visible: Element[] = blocks
      if (startCfi && endCfi && rendition.getRange) {
        try {
          const rStart = rendition.getRange(startCfi)
          const rEnd = rendition.getRange(endCfi)
          if (rStart && rEnd) {
            const span = doc.createRange()
            span.setStart(rStart.startContainer, rStart.startOffset)
            span.setEnd(rEnd.endContainer, rEnd.endOffset)
            const hits = blocks.filter((el) => {
              try {
                return span.intersectsNode(el)
              } catch {
                return false
              }
            })
            if (hits.length > 0) visible = hits
          }
        } catch {
          // fallback to all blocks in section
        }
      }
      const texts: string[] = []
      for (const el of visible) {
        const txt = (el.textContent || '').replace(/\s+/g, ' ').trim()
        if (txt.length >= 2) texts.push(txt)
        if (texts.length >= 25) break
      }
      return texts
    }

    if (activeFormat === 'pdf' && pdfDocRef.current) {
      const pageObj = await pdfDocRef.current.getPage(pdfPage)
      const content = await pageObj.getTextContent()
      const paras: string[] = []
      let current = ''
      let lastY: number | null = null
      for (const item of content.items as Array<{ str?: string; transform?: number[] }>) {
        const str = item.str ?? ''
        const y = item.transform?.[5] ?? null
        if (lastY !== null && y !== null && Math.abs(y - lastY) > 16 && current.trim()) {
          paras.push(current.trim())
          current = str
        } else {
          current += (current && !current.endsWith(' ') && !str.startsWith(' ') ? ' ' : '') + str
        }
        if (y !== null) lastY = y
      }
      if (current.trim()) paras.push(current.trim())
      return paras.filter((p) => p.length >= 2).slice(0, 25)
    }

    if (textContent) {
      const allParas = textContent
        .split(/\r?\n\s*\r?\n|\r?\n/)
        .map((p) => p.trim())
        .filter((p) => p.length >= 2)
      const el = textScrollRef.current
      const ratio =
        el && el.scrollHeight > el.clientHeight
          ? el.scrollTop / (el.scrollHeight - el.clientHeight)
          : 0
      const startIdx = Math.min(
        Math.max(0, Math.floor(allParas.length * ratio)),
        Math.max(0, allParas.length - 12),
      )
      return allParas.slice(startIdx, startIdx + 12)
    }
    return []
  }, [activeFormat, pdfPage, textContent])

  useEffect(() => {
    if (!bilingualOpen || loading) return
    let cancelled = false
    setBilingualLoading(true)
    setBilingualError('')

    const run = async () => {
      try {
        const paras = await extractCurrentPageParagraphs()
        if (cancelled) return
        if (paras.length === 0) {
          setBilingualPairs([])
          setBilingualLoading(false)
          return
        }
        const { data } = await ebooksApi.translate({
          texts: paras,
          source_lang: 'auto',
          target_lang: targetLang,
          engine: translateEngine,
        })
        if (cancelled) return
        setBilingualPairs(
          paras.map((src, idx) => ({
            src,
            tr: data.translations[idx] || '',
          })),
        )
        setBilingualEngineUsed(data.engine_used)
        setBilingualLoading(false)
      } catch (err: unknown) {
        if (cancelled) return
        const msg =
          (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
          '当前页翻译失败，请检查模型配置或离线模型是否已下载'
        setBilingualError(msg)
        setBilingualLoading(false)
      }
    }

    void run()
    return () => {
      cancelled = true
    }
  }, [
    bilingualOpen,
    loading,
    activeFormat,
    pdfPage,
    epubPageTick,
    targetLang,
    translateEngine,
    extractCurrentPageParagraphs,
  ])

  const goPrev = useCallback(() => {
    if (activeFormat === 'epub') {
      void renditionRef.current?.prev()
    } else if (activeFormat === 'pdf') {
      setPdfPage((p) => Math.max(1, p - 1))
    } else if (textScrollRef.current) {
      textScrollRef.current.scrollBy({
        top: -Math.round(textScrollRef.current.clientHeight * 0.85),
        behavior: 'smooth',
      })
    }
  }, [activeFormat])

  const goNext = useCallback(() => {
    if (activeFormat === 'epub') {
      void renditionRef.current?.next()
    } else if (activeFormat === 'pdf') {
      setPdfPage((p) => Math.min(pdfNumPages || p, p + 1))
    } else if (textScrollRef.current) {
      textScrollRef.current.scrollBy({
        top: Math.round(textScrollRef.current.clientHeight * 0.85),
        behavior: 'smooth',
      })
    }
  }, [activeFormat, pdfNumPages])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null
      if (target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA')) return
      if (e.key === 'Escape') {
        onClose()
      } else if (e.key === 'ArrowLeft' || e.key === 'PageUp') {
        e.preventDefault()
        goPrev()
      } else if (e.key === 'ArrowRight' || e.key === 'PageDown' || e.key === ' ') {
        e.preventDefault()
        goNext()
      }
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [onClose, goPrev, goNext])

  const handleAddBookmark = async () => {
    if (!bookId) {
      toast.info('试读模式暂不支持保存书签，点击右上角「下载入库」后即可保存书签与进度')
      return
    }
    let location = ''
    let label = ''
    if (activeFormat === 'epub') {
      location = currentCfiRef.current || ''
      label = `进度 ${percent}%`
    } else if (activeFormat === 'pdf') {
      location = String(pdfPage)
      label = `第 ${pdfPage} 页`
    } else {
      const top = textScrollRef.current?.scrollTop ?? 0
      location = String(Math.round(top))
      label = `进度 ${percent}%`
    }
    if (!location) {
      toast.info('当前位置尚不可添加书签')
      return
    }
    try {
      const { data } = await ebooksApi.addBookmark(bookId, { location, label })
      setBookmarks((prev) => [data.bookmark, ...prev])
      toast.success('已添加书签')
    } catch {
      toast.error('添加书签失败')
    }
  }

  const handleSaveHighlight = async () => {
    if (!bookId || !selectionState) {
      toast.info('试读模式暂不支持保存高亮与笔记，请先下载入库')
      return
    }
    const location =
      selectionState.cfiRange ||
      (activeFormat === 'epub'
        ? currentCfiRef.current || ''
        : activeFormat === 'pdf'
          ? String(pdfPage)
          : String(Math.round(textScrollRef.current?.scrollTop ?? 0)))
    if (!location) {
      toast.info('当前位置暂不支持保存高亮')
      return
    }
    setHighlightSaving(true)
    try {
      const { data } = await ebooksApi.addBookmark(bookId, {
        location,
        label: selectionState.text.slice(0, 48),
        excerpt: selectionState.text.slice(0, 400),
        note: highlightNote.trim(),
        color: highlightColor,
      })
      setBookmarks((prev) => [data.bookmark, ...prev])
      setHighlightNote('')
      toast.success('已保存高亮与笔记')
    } catch {
      toast.error('保存高亮失败')
    } finally {
      setHighlightSaving(false)
    }
  }

  const handleExportNotesMd = () => {
    if (bookmarks.length === 0) return
    const lines: string[] = [`# ${activeTitle} · 读书笔记与书签`, '']
    if (activeAuthor) lines.push(`作者：${activeAuthor}`, '')
    bookmarks.forEach((bm, idx) => {
      lines.push(`## ${idx + 1}. ${bm.label || '书签'}`)
      if (bm.excerpt) lines.push(`> ${bm.excerpt}`)
      if (bm.note) lines.push('', `**批注：** ${bm.note}`)
      lines.push('', `- 记录时间：${new Date(bm.created_at).toLocaleString()}`, '')
    })
    const blob = new Blob([lines.join('\n')], { type: 'text/markdown;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `${activeTitle.replace(/[\\/:*?"<>|]+/g, '_')}-笔记.md`
    a.click()
    URL.revokeObjectURL(url)
  }

  const handleBookSearch = async () => {
    const q = searchQuery.trim()
    if (!q) {
      setSearchResults([])
      return
    }
    if (activeFormat === 'pdf') {
      toast.info('PDF 暂不支持书内全文检索，可使用页码或目录跳转')
      return
    }
    setSearching(true)
    const matches: SearchMatchItem[] = []
    try {
      if (activeFormat === 'epub' && epubBookRef.current) {
        const epubObj = epubBookRef.current
        const spineItems = (epubObj.spine as unknown as {
          spineItems?: Array<{
            href: string
            document?: Document | null
            find?: (query: string) => Array<{ cfi: string; excerpt: string }>
            load: (loader: unknown) => Promise<Document | Element>
            unload: () => void
          }>
        })?.spineItems ?? []
        const loader = epubObj.load.bind(epubObj)
        for (let i = 0; i < spineItems.length && matches.length < 80; i += 1) {
          const item = spineItems[i]
          const wasLoaded = Boolean(item.document)
          try {
            if (!wasLoaded) await item.load(loader)
            if (typeof item.find === 'function') {
              const found = item.find(q) || []
              for (const f of found) {
                matches.push({
                  id: `ep-${i}-${matches.length}`,
                  cfi: f.cfi,
                  excerpt: (f.excerpt || '').replace(/\s+/g, ' ').trim(),
                  label: `第 ${i + 1} 节`,
                })
                if (matches.length >= 80) break
              }
            }
          } catch {
            // ignore single section error
          } finally {
            if (!wasLoaded) {
              try {
                item.unload()
              } catch {
                // ignore
              }
            }
          }
        }
      } else if (textContent) {
        const lower = textContent.toLowerCase()
        const qLower = q.toLowerCase()
        let pos = 0
        const total = Math.max(1, textContent.length)
        while (matches.length < 80) {
          const idx = lower.indexOf(qLower, pos)
          if (idx === -1) break
          const start = Math.max(0, idx - 28)
          const end = Math.min(textContent.length, idx + q.length + 42)
          const snippet = textContent.slice(start, end).replace(/\s+/g, ' ').trim()
          matches.push({
            id: `txt-${idx}`,
            excerpt: `${start > 0 ? '...' : ''}${snippet}${end < textContent.length ? '...' : ''}`,
            offset: idx / total,
            label: `${Math.round((idx / total) * 100)}%`,
          })
          pos = idx + Math.max(1, q.length)
        }
      }
      setSearchResults(matches)
    } finally {
      setSearching(false)
    }
  }

  const handleRunAiSummary = async (mode: 'page' | 'book') => {
    if (!bookId || aiSummaryLoading) return
    setAiSummaryLoading(true)
    setAiSummaryError('')
    try {
      let content = ''
      if (mode === 'page') {
        const paras = await extractCurrentPageParagraphs()
        content = paras.join('\n\n')
      }
      const { data } = await ebooksApi.aiSummary(bookId, { mode, content })
      setAiSummary(data.summary)
    } catch (err: unknown) {
      const msg =
        (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
        'AI 总结失败，请检查模型设置'
      setAiSummaryError(msg)
    } finally {
      setAiSummaryLoading(false)
    }
  }

  useEffect(() => {
    if (!listenOpen || loading) return
    let cancelled = false
    const timer = window.setTimeout(() => {
      void extractCurrentPageParagraphs().then((paras) => {
        if (!cancelled) setListenParagraphs(paras)
      })
    }, 120)
    return () => {
      cancelled = true
      window.clearTimeout(timer)
    }
  }, [listenOpen, loading, activeFormat, epubPageTick, pdfPage, extractCurrentPageParagraphs])

  const getCurrentListenLocation = useCallback((): string => {
    if (activeFormat === 'epub') return currentCfiRef.current || ''
    if (activeFormat === 'pdf') return String(pdfPage)
    return String(Math.round(textScrollRef.current?.scrollTop ?? 0))
  }, [activeFormat, pdfPage])

  const handleStartSpeechAt = async (startIndex = 0) => {
    const paras = listenParagraphs.length > 0 ? listenParagraphs : await extractCurrentPageParagraphs()
    if (paras.length === 0) {
      toast.info('当前页暂无可朗读的文本')
      return
    }
    setListenParagraphs(paras)
    audioStore.startSpeech({
      bookKey: listenBookKey,
      title: activeTitle,
      location: getCurrentListenLocation(),
      paragraphs: paras,
      startIndex,
      rate: audioStore.rate,
    })
    setSavedListen(getSavedListenProgress(listenBookKey))
  }

  const handleResumeLastListen = async () => {
    if (!savedListen) return
    if (savedListen.location) {
      if (activeFormat === 'epub' && savedListen.location.startsWith('epubcfi(')) {
        void renditionRef.current?.display(savedListen.location)
      } else if (activeFormat === 'pdf') {
        const p = Number(savedListen.location)
        if (Number.isFinite(p) && p >= 1) setPdfPage(Math.min(pdfNumPages || p, p))
      } else if (textScrollRef.current) {
        const top = Number(savedListen.location)
        if (Number.isFinite(top)) textScrollRef.current.scrollTop = top
      }
    }
    const paras =
      savedListen.paragraphs && savedListen.paragraphs.length > 0
        ? savedListen.paragraphs
        : listenParagraphs.length > 0
          ? listenParagraphs
          : await extractCurrentPageParagraphs()
    if (paras.length === 0) {
      toast.info('未能恢复上次朗读内容')
      return
    }
    audioStore.startSpeech({
      bookKey: listenBookKey,
      title: activeTitle,
      location: savedListen.location || getCurrentListenLocation(),
      paragraphs: paras,
      startIndex: savedListen.paragraphIndex,
      charOffset: savedListen.charOffset || 0,
      rate: savedListen.rate || audioStore.rate,
    })
  }

  const handleListenFromSelection = async (selectedText: string) => {
    const paras = listenParagraphs.length > 0 ? listenParagraphs : await extractCurrentPageParagraphs()
    if (paras.length === 0) {
      toast.info('当前页暂无可朗读的文本')
      return
    }
    const needle = selectedText.replace(/\s+/g, ' ').trim().slice(0, 24)
    const foundIdx = paras.findIndex((p) => p.includes(needle))
    setListenParagraphs(paras)
    audioStore.startSpeech({
      bookKey: listenBookKey,
      title: activeTitle,
      location: getCurrentListenLocation(),
      paragraphs: paras,
      startIndex: foundIdx >= 0 ? foundIdx : 0,
      rate: audioStore.rate,
    })
    setSavedListen(getSavedListenProgress(listenBookKey))
    toast.success(foundIdx >= 0 ? `从第 ${foundIdx + 1} 段开始听书` : '已开始听书')
  }

  const handleGenerateTtsAudio = async () => {
    if (!selectedVoiceId || ttsGenerating) return
    const paras = listenParagraphs.length > 0 ? listenParagraphs : await extractCurrentPageParagraphs()
    const text = paras.join('\n').trim()
    if (!text) {
      toast.info('当前页暂无可配音的文本')
      return
    }
    setTtsGenerating(true)
    try {
      const { data } = await ttsApi.generate({
        text: text.slice(0, 3000),
        voice_id: selectedVoiceId,
        speed: audioStore.rate || 1.0,
        title: `${activeTitle} · 听书`,
      })
      setTtsTask(data)
      toast.success('已提交音色库配音任务，完成后将自动后台播放')
    } catch (err: unknown) {
      const msg =
        (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
        '音色库配音失败'
      toast.error(msg)
    } finally {
      setTtsGenerating(false)
    }
  }

  const handleSendAiQuestion = async () => {
    const q = aiQuestion.trim()
    if (!bookId || !q || aiAskLoading) return
    const nextHistory = aiMessages.map((m) => ({ role: m.role, content: m.content }))
    setAiMessages((prev) => [...prev, { role: 'user', content: q }])
    setAiQuestion('')
    setAiAskLoading(true)
    try {
      const { data } = await ebooksApi.aiAsk(bookId, {
        question: q,
        history: nextHistory,
      })
      setAiMessages((prev) => [
        ...prev,
        { role: 'assistant', content: data.answer, citations: data.citations },
      ])
    } catch (err: unknown) {
      const msg =
        (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
        'AI 问答失败，请检查模型设置'
      setAiMessages((prev) => [...prev, { role: 'assistant', content: `错误：${msg}` }])
    } finally {
      setAiAskLoading(false)
    }
  }

  const jumpToBookmark = (bm: EbookBookmark) => {
    if (activeFormat === 'epub') {
      void renditionRef.current?.display(bm.location)
    } else if (activeFormat === 'pdf') {
      const p = Number(bm.location)
      if (Number.isFinite(p) && p >= 1) setPdfPage(Math.min(pdfNumPages || p, p))
    } else if (textScrollRef.current) {
      const top = Number(bm.location)
      if (Number.isFinite(top)) textScrollRef.current.scrollTop = top
    }
  }

  const themeClass = useMemo(() => THEME_STYLES[theme], [theme])

  return (
    <div className={cn('fixed inset-0 z-50 flex flex-col', themeClass.bg, themeClass.text)}>
      {/* Top Bar */}
      <header className={cn('flex h-12 shrink-0 items-center justify-between border-b px-4', themeClass.bar)}>
        <div className="flex min-w-0 items-center gap-3">
          <button
            type="button"
            onClick={onClose}
            className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-[13px] font-medium hover:bg-black/5 dark:hover:bg-white/10"
          >
            <ArrowLeft className="h-4 w-4" />
            返回
          </button>
          <div className="h-4 w-px bg-current opacity-20" />
          <div className="truncate text-[14px] font-semibold" title={activeTitle}>
            {activeTitle}
          </div>
          {isPreview && (
            preview?.downloads && preview.downloads.length > 1 && onSwitchPreview ? (
              <div className="flex shrink-0 items-center gap-1 rounded-md border border-current/20 p-0.5">
                {preview.downloads.map((dl) => (
                  <button
                    key={`${dl.format}-${dl.url}`}
                    type="button"
                    onClick={() => onSwitchPreview(dl)}
                    className={cn(
                      'rounded px-1.5 py-0.5 text-[10px] font-semibold uppercase transition-colors',
                      dl.format === activeFormat
                        ? 'bg-ink text-app-surface'
                        : 'opacity-65 hover:opacity-100',
                    )}
                  >
                    {dl.format}
                  </button>
                ))}
              </div>
            ) : (
              <span className="shrink-0 rounded border border-current/25 px-1.5 py-0.5 text-[10px] font-medium uppercase">
                在线试读 · {activeFormat}
              </span>
            )
          )}
          {activeAuthor && (
            <span className="hidden truncate text-[12px] opacity-65 sm:inline">
              · {activeAuthor}
            </span>
          )}
        </div>

        <div className="flex items-center gap-1.5">
          {isPreview && onDownloadPreview && (
            <button
              type="button"
              onClick={onDownloadPreview}
              className="mr-2 inline-flex h-7 items-center gap-1 rounded-md bg-ink px-2.5 text-[12px] font-medium text-app-surface hover:opacity-90"
            >
              <BookDown className="h-3.5 w-3.5" />
              喜欢 · 下载入库
            </button>
          )}
          <span className="mr-2 text-[12px] opacity-70">{percent}%</span>

          <button
            type="button"
            onClick={() => setListenOpen((v) => !v)}
            title="AI 听书朗读"
            className={cn(
              'inline-flex items-center gap-1 rounded-lg px-2 py-1 text-[12px] font-medium transition-colors',
              listenOpen
                ? 'bg-ink text-app-surface'
                : 'hover:bg-black/5 dark:hover:bg-white/10',
            )}
          >
            <Headphones className="h-3.5 w-3.5" />
            听书
          </button>

          {bookId && (
            <button
              type="button"
              onClick={() => {
                setAiOpen((v) => {
                  const next = !v
                  if (next) setBilingualOpen(false)
                  return next
                })
              }}
              title="AI 导读与原著问答"
              className={cn(
                'inline-flex items-center gap-1 rounded-lg px-2 py-1 text-[12px] font-medium transition-colors',
                aiOpen
                  ? 'bg-ink text-app-surface'
                  : 'hover:bg-black/5 dark:hover:bg-white/10',
              )}
            >
              <Sparkles className="h-3.5 w-3.5" />
              AI 助手
            </button>
          )}

          <button
            type="button"
            onClick={() => {
              setBilingualOpen((v) => {
                const next = !v
                if (next) setAiOpen(false)
                return next
              })
            }}
            title="当前页双语对照翻译"
            className={cn(
              'inline-flex items-center gap-1 rounded-lg px-2 py-1 text-[12px] font-medium transition-colors',
              bilingualOpen
                ? 'bg-ink text-app-surface'
                : 'hover:bg-black/5 dark:hover:bg-white/10',
            )}
          >
            <Languages className="h-3.5 w-3.5" />
            双语对照
          </button>

          <button
            type="button"
            onClick={() => {
              setDrawerTab('search')
              setDrawerOpen(true)
            }}
            title="书内全文搜索"
            className="rounded-lg p-1.5 hover:bg-black/5 dark:hover:bg-white/10"
          >
            <Search className="h-4 w-4" />
          </button>

          <button
            type="button"
            onClick={() => {
              setDrawerTab('toc')
              setDrawerOpen((v) => !v)
            }}
            title="目录与书签"
            className="rounded-lg p-1.5 hover:bg-black/5 dark:hover:bg-white/10"
          >
            <List className="h-4 w-4" />
          </button>

          <button
            type="button"
            onClick={() => void handleAddBookmark()}
            title="添加书签"
            className="rounded-lg p-1.5 hover:bg-black/5 dark:hover:bg-white/10"
          >
            <Bookmark className="h-4 w-4" />
          </button>

          <div className="relative">
            <button
              type="button"
              onClick={() => setSettingsOpen((v) => !v)}
              title="排版与主题"
              className="rounded-lg p-1.5 hover:bg-black/5 dark:hover:bg-white/10"
            >
              <Type className="h-4 w-4" />
            </button>

            {settingsOpen && (
              <div className="absolute right-0 top-10 z-30 w-60 rounded-xl border border-line bg-app-surface p-3.5 text-ink shadow-xl">
                <div className="text-[12px] font-medium text-ink-secondary">阅读主题</div>
                <div className="mt-2 grid grid-cols-3 gap-1.5">
                  {[
                    { id: 'light' as const, label: '浅色', cls: 'bg-white text-slate-900 border-slate-300' },
                    { id: 'sepia' as const, label: '护眼', cls: 'bg-[#f6eedc] text-[#433422] border-[#d8c7a3]' },
                    { id: 'dark' as const, label: '夜间', cls: 'bg-[#17191c] text-slate-200 border-slate-700' },
                  ].map((tItem) => (
                    <button
                      key={tItem.id}
                      type="button"
                      onClick={() => setTheme(tItem.id)}
                      className={cn(
                        'rounded-lg border py-1.5 text-[12px] font-medium',
                        tItem.cls,
                        theme === tItem.id && 'ring-2 ring-ink',
                      )}
                    >
                      {tItem.label}
                    </button>
                  ))}
                </div>

                {activeFormat === 'pdf' ? (
                  <div className="mt-3">
                    <div className="text-[12px] font-medium text-ink-secondary">
                      缩放比例 ({Math.round(pdfScale * 100)}%)
                    </div>
                    <div className="mt-1.5 flex items-center gap-2">
                      <button
                        type="button"
                        onClick={() => setPdfScale((s) => Math.max(0.6, +(s - 0.15).toFixed(2)))}
                        className="flex h-8 flex-1 items-center justify-center rounded-lg border border-line bg-app-surface-2"
                      >
                        <Minus className="h-3.5 w-3.5" />
                      </button>
                      <button
                        type="button"
                        onClick={() => setPdfScale((s) => Math.min(2.6, +(s + 0.15).toFixed(2)))}
                        className="flex h-8 flex-1 items-center justify-center rounded-lg border border-line bg-app-surface-2"
                      >
                        <Plus className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                ) : (
                  <div className="mt-3">
                    <div className="text-[12px] font-medium text-ink-secondary">字号 ({fontSize}px)</div>
                    <div className="mt-1.5 flex items-center gap-2">
                      <button
                        type="button"
                        onClick={() => setFontSize((s) => Math.max(12, s - 1))}
                        className="flex h-8 flex-1 items-center justify-center rounded-lg border border-line bg-app-surface-2"
                      >
                        A-
                      </button>
                      <button
                        type="button"
                        onClick={() => setFontSize((s) => Math.min(28, s + 1))}
                        className="flex h-8 flex-1 items-center justify-center rounded-lg border border-line bg-app-surface-2"
                      >
                        A+
                      </button>
                    </div>

                    <div className="mt-3 text-[12px] font-medium text-ink-secondary">阅读字体</div>
                    <div className="mt-1.5 grid grid-cols-3 gap-1.5">
                      {(
                        [
                          { id: 'sans', label: '黑体' },
                          { id: 'serif', label: '宋体' },
                          { id: 'kai', label: '楷体' },
                        ] as const
                      ).map((fItem) => (
                        <button
                          key={fItem.id}
                          type="button"
                          onClick={() => setFontFamily(fItem.id)}
                          className={cn(
                            'rounded-lg border border-line bg-app-surface-2 py-1 text-[12px] text-ink',
                            fontFamily === fItem.id && 'ring-2 ring-ink font-semibold',
                          )}
                        >
                          {fItem.label}
                        </button>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>

          <a
            href={downloadHref}
            download
            target={isPreview ? '_blank' : undefined}
            rel={isPreview ? 'noreferrer' : undefined}
            title="下载原文件"
            className="rounded-lg p-1.5 hover:bg-black/5 dark:hover:bg-white/10"
          >
            <Download className="h-4 w-4" />
          </a>
        </div>
      </header>

      {/* Main Reader Area */}
      <div className="relative flex flex-1 overflow-hidden">
        {/* TOC & Bookmarks Drawer */}
        {drawerOpen && (
          <aside className="z-20 flex w-72 shrink-0 flex-col border-r border-line bg-app-surface text-ink">
            <div className="flex border-b border-line">
              <button
                type="button"
                onClick={() => setDrawerTab('toc')}
                className={cn(
                  'flex-1 py-2.5 text-[12px] font-medium',
                  drawerTab === 'toc' ? 'border-b-2 border-ink text-ink' : 'text-ink-secondary',
                )}
              >
                目录 ({toc.length})
              </button>
              <button
                type="button"
                onClick={() => setDrawerTab('bookmarks')}
                className={cn(
                  'flex-1 py-2.5 text-[12px] font-medium',
                  drawerTab === 'bookmarks' ? 'border-b-2 border-ink text-ink' : 'text-ink-secondary',
                )}
              >
                笔记 ({bookmarks.length})
              </button>
              <button
                type="button"
                onClick={() => setDrawerTab('search')}
                className={cn(
                  'flex-1 py-2.5 text-[12px] font-medium',
                  drawerTab === 'search' ? 'border-b-2 border-ink text-ink' : 'text-ink-secondary',
                )}
              >
                搜索
              </button>
            </div>

            <div className="flex-1 overflow-y-auto p-2">
              {drawerTab === 'toc' ? (
                toc.length === 0 ? (
                  <div className="py-8 text-center text-[12px] text-ink-faint">本书暂无目录信息</div>
                ) : (
                  <div className="space-y-0.5">
                    {toc.map((item) => (
                      <button
                        key={item.id}
                        type="button"
                        onClick={() => {
                          if (activeFormat === 'epub' && item.href) {
                            void renditionRef.current?.display(item.href)
                          } else if (activeFormat === 'pdf' && item.page) {
                            setPdfPage(item.page)
                          } else if (textScrollRef.current && item.offset !== undefined) {
                            const maxScroll = textScrollRef.current.scrollHeight - textScrollRef.current.clientHeight
                            textScrollRef.current.scrollTop = Math.round(maxScroll * item.offset)
                          }
                        }}
                        className="w-full truncate rounded-lg px-2.5 py-1.5 text-left text-[12px] text-ink hover:bg-app-surface-2"
                        title={item.label}
                      >
                        {item.label}
                      </button>
                    ))}
                  </div>
                )
              ) : drawerTab === 'search' ? (
                <div className="space-y-2.5">
                  <div className="flex items-center gap-1.5">
                    <input
                      type="text"
                      value={searchQuery}
                      onChange={(e) => setSearchQuery(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter') void handleBookSearch()
                      }}
                      placeholder="输入关键词回车搜索..."
                      className="h-8 min-w-0 flex-1 rounded-lg border border-line bg-app-surface-2 px-2.5 text-[12px] text-ink placeholder:text-ink-muted focus:outline-none"
                    />
                    <button
                      type="button"
                      onClick={() => void handleBookSearch()}
                      disabled={searching}
                      className="inline-flex h-8 shrink-0 items-center justify-center rounded-lg bg-ink px-2.5 text-[12px] font-medium text-app-surface disabled:opacity-50"
                    >
                      {searching ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : '搜'}
                    </button>
                  </div>

                  {searchResults.length === 0 ? (
                    <div className="py-8 text-center text-[12px] text-ink-faint">
                      {searching ? '正在检索全书...' : '输入关键词在书内检索并跳转'}
                    </div>
                  ) : (
                    <div className="space-y-1.5">
                      <div className="px-1 text-[11px] text-ink-muted">
                        找到 {searchResults.length} 处匹配
                      </div>
                      {searchResults.map((m) => (
                        <button
                          key={m.id}
                          type="button"
                          onClick={() => {
                            if (activeFormat === 'epub' && m.cfi) {
                              void renditionRef.current?.display(m.cfi)
                            } else if (textScrollRef.current && m.offset !== undefined) {
                              const maxScroll =
                                textScrollRef.current.scrollHeight - textScrollRef.current.clientHeight
                              textScrollRef.current.scrollTop = Math.round(maxScroll * m.offset)
                            }
                          }}
                          className="w-full rounded-lg border border-line bg-app-surface-2 p-2 text-left transition hover:bg-app-surface-3"
                        >
                          {m.label && (
                            <div className="mb-0.5 text-[10.5px] font-medium text-ink-muted">
                              {m.label}
                            </div>
                          )}
                          <div className="line-clamp-3 text-[12px] leading-relaxed text-ink">
                            {m.excerpt}
                          </div>
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              ) : bookmarks.length === 0 ? (
                <div className="py-8 text-center text-[12px] text-ink-faint">
                  暂无书签或高亮笔记，划词或点击右上角书签即可添加
                </div>
              ) : (
                <div className="space-y-2">
                  <button
                    type="button"
                    onClick={handleExportNotesMd}
                    className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg border border-line bg-app-surface-2 py-1.5 text-[11.5px] font-medium text-ink hover:bg-app-surface-3"
                  >
                    <FileDown className="h-3.5 w-3.5" />
                    导出 Markdown 笔记
                  </button>
                  {bookmarks.map((bm) => (
                    <div
                      key={bm.id}
                      className="flex items-start justify-between gap-1.5 rounded-lg border border-line bg-app-surface-2 px-2.5 py-2"
                    >
                      <button
                        type="button"
                        onClick={() => jumpToBookmark(bm)}
                        className="min-w-0 flex-1 text-left"
                      >
                        <div className="truncate text-[12px] font-medium text-ink">
                          {bm.label || '书签'}
                        </div>
                        {bm.excerpt && (
                          <div
                            className="mt-1 line-clamp-2 border-l-2 pl-2 text-[11.5px] text-ink-secondary"
                            style={{
                              borderColor:
                                HIGHLIGHT_COLOR_HEX[(bm.color as HighlightColor) || 'amber'] ||
                                HIGHLIGHT_COLOR_HEX.amber,
                            }}
                          >
                            {bm.excerpt}
                          </div>
                        )}
                        {bm.note && (
                          <div className="mt-1 text-[11.5px] text-ink">批注：{bm.note}</div>
                        )}
                        <div className="mt-1 text-[10px] text-ink-faint">
                          {new Date(bm.created_at).toLocaleString()}
                        </div>
                      </button>
                      <button
                        type="button"
                        onClick={() =>
                          bookId &&
                          void ebooksApi.removeBookmark(bookId, bm.id).then(() => {
                            if (activeFormat === 'epub' && bm.location.startsWith('epubcfi(')) {
                              try {
                                ;(
                                  renditionRef.current as unknown as {
                                    annotations?: { remove: (cfi: string, type: string) => void }
                                  }
                                )?.annotations?.remove(bm.location, 'highlight')
                              } catch {
                                // ignore
                              }
                            }
                            setBookmarks((prev) => prev.filter((x) => x.id !== bm.id))
                          })
                        }
                        className="rounded p-1 text-ink-faint hover:text-bad"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </aside>
        )}

        {/* Content Viewport */}
        <div className="relative flex-1 overflow-hidden">
          {loading && (
            <div className="absolute inset-0 z-10 flex flex-col items-center justify-center gap-2 px-6 text-center">
              <div className="flex items-center">
                <Loader2 className="mr-2 h-5 w-5 animate-spin text-ink" />
                <span className="text-[13px] opacity-80">
                  {loadProgressText || '正在加载电子书内容...'}
                </span>
              </div>
              {isPreview && (
                <p className="max-w-md text-[11.5px] text-ink-muted">
                  远端书源（如 Internet Archive）技术书籍体积通常较大（十余 MB 以上）且 EPUB 需整包下载解析；
                  若等待较久，可切换上方 <span className="font-semibold">PDF</span>（支持按页流式加载）或点击右上角「喜欢 · 下载入库」后台下载。
                </p>
              )}
            </div>
          )}

          {errorMsg && (
            <div className="absolute inset-0 z-10 flex items-center justify-center p-6">
              <div className="rounded-xl border border-rose-300 bg-rose-50 p-4 text-[13px] text-rose-700">
                {errorMsg}
              </div>
            </div>
          )}

          {activeFormat === 'epub' && (
            <div
              className="relative h-full w-full px-10 py-4"
              onWheel={(e) => {
                const delta = Math.abs(e.deltaY) >= Math.abs(e.deltaX) ? e.deltaY : e.deltaX
                if (Math.abs(delta) < 12) return
                const now = Date.now()
                if (now - lastWheelAtRef.current < 240) return
                lastWheelAtRef.current = now
                if (delta > 0) void renditionRef.current?.next()
                else void renditionRef.current?.prev()
              }}
            >
              <div ref={epubContainerRef} className="h-full w-full" />
              <button
                type="button"
                onClick={goPrev}
                className="absolute left-2 top-1/2 -translate-y-1/2 rounded-full p-2 opacity-40 hover:bg-black/10 hover:opacity-100"
                title="上一页 (←)"
              >
                <ChevronLeft className="h-6 w-6" />
              </button>
              <button
                type="button"
                onClick={goNext}
                className="absolute right-2 top-1/2 -translate-y-1/2 rounded-full p-2 opacity-40 hover:bg-black/10 hover:opacity-100"
                title="下一页 (→)"
              >
                <ChevronRight className="h-6 w-6" />
              </button>
            </div>
          )}

          {activeFormat === 'pdf' && (
            <div
              className="flex h-full flex-col items-center overflow-auto py-6"
              onWheel={(e) => {
                if (Math.abs(e.deltaY) < 12) return
                const el = e.currentTarget
                const atBottom = el.scrollTop + el.clientHeight >= el.scrollHeight - 4
                const atTop = el.scrollTop <= 4
                if ((e.deltaY > 0 && !atBottom) || (e.deltaY < 0 && !atTop)) return
                const now = Date.now()
                if (now - lastWheelAtRef.current < 240) return
                lastWheelAtRef.current = now
                if (e.deltaY > 0) goNext()
                else goPrev()
              }}
            >
              <canvas ref={pdfCanvasRef} className="rounded shadow-lg" />
              {pdfNumPages > 0 && (
                <div className="sticky bottom-4 mt-4 flex items-center gap-3 rounded-full border border-line bg-app-surface/95 px-4 py-1.5 text-[12px] text-ink shadow-lg backdrop-blur-xs">
                  <button
                    type="button"
                    disabled={pdfPage <= 1}
                    onClick={goPrev}
                    className="rounded p-1 hover:bg-app-surface-2 disabled:opacity-40"
                  >
                    <ChevronLeft className="h-4 w-4" />
                  </button>
                  <span>
                    第 {pdfPage} / {pdfNumPages} 页
                  </span>
                  <button
                    type="button"
                    disabled={pdfPage >= pdfNumPages}
                    onClick={goNext}
                    className="rounded p-1 hover:bg-app-surface-2 disabled:opacity-40"
                  >
                    <ChevronRight className="h-4 w-4" />
                  </button>
                </div>
              )}
            </div>
          )}

          {(activeFormat === 'txt' || activeFormat === 'md') && (
            <div
              ref={textScrollRef}
              onScroll={(e) => {
                const el = e.currentTarget
                const max = Math.max(1, el.scrollHeight - el.clientHeight)
                const pct = Math.min(100, Math.round((el.scrollTop / max) * 100))
                setPercent(pct)
                scheduleSaveProgress({ scroll_offset: el.scrollTop, percent: pct })
              }}
              className="h-full overflow-y-auto px-6 py-8"
            >
              <article
                className="mx-auto max-w-3xl leading-relaxed"
                style={{
                  fontSize: `${fontSize}px`,
                  lineHeight: 1.85,
                  fontFamily: FONT_FAMILY_CSS[fontFamily],
                }}
                onMouseUp={() => {
                  const selected = window.getSelection()?.toString().trim() || ''
                  if (selected.length >= 2) {
                    void translateSelection(selected)
                  }
                }}
              >
                {activeFormat === 'md' ? (
                  <div className="prose prose-slate max-w-none dark:prose-invert">
                    <ReactMarkdown remarkPlugins={[remarkGfm]}>{textContent}</ReactMarkdown>
                  </div>
                ) : (
                  <div className="whitespace-pre-wrap break-words font-sans">{textContent}</div>
                )}
              </article>
            </div>
          )}

          {/* 听书悬浮控制条（关闭弹框后仍可在后台继续播放） */}
          {listenOpen && (
            <div className="absolute right-4 top-3 z-30 w-[360px] rounded-xl border border-line bg-app-surface p-3 text-ink shadow-xl">
              <div className="flex items-center justify-between border-b border-line pb-2">
                <div className="flex items-center gap-1.5 text-[12.5px] font-semibold">
                  <Headphones className="h-3.5 w-3.5" />
                  AI 听书 · 支持后台播放
                </div>
                <button
                  type="button"
                  onClick={() => setListenOpen(false)}
                  title="收起面板（后台继续听书）"
                  className="rounded p-1 text-ink-muted hover:bg-app-surface-2 hover:text-ink"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </div>

              <div className="mt-2.5 flex items-center gap-2">
                {audioStore.bookKey === listenBookKey && audioStore.status !== 'idle' ? (
                  <>
                    <button
                      type="button"
                      onClick={audioStore.togglePlayPause}
                      className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-lg bg-ink px-2.5 py-1.5 text-[12px] font-medium text-app-surface hover:opacity-90"
                    >
                      {audioStore.status === 'playing' ? (
                        <>
                          <Pause className="h-3.5 w-3.5" />
                          暂停朗读
                        </>
                      ) : (
                        <>
                          <Play className="h-3.5 w-3.5" />
                          继续朗读
                        </>
                      )}
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        audioStore.stopAndClose()
                        setSavedListen(getSavedListenProgress(listenBookKey))
                      }}
                      title="停止听书"
                      className="rounded-lg border border-line bg-app-surface-2 p-1.5 text-ink-secondary hover:text-ink"
                    >
                      <Square className="h-3.5 w-3.5" />
                    </button>
                  </>
                ) : (
                  <>
                    {savedListen && (savedListen.paragraphs?.length || savedListen.paragraphIndex > 0) ? (
                      <>
                        <button
                          type="button"
                          onClick={() => void handleResumeLastListen()}
                          title={savedListen.snippet ? `上次听到：${savedListen.snippet}` : undefined}
                          className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-lg bg-ink px-2.5 py-1.5 text-[12px] font-medium text-app-surface hover:opacity-90"
                        >
                          <Play className="h-3.5 w-3.5" />
                          继续上次 (第 {savedListen.paragraphIndex + 1} 段)
                        </button>
                        <button
                          type="button"
                          onClick={() => void handleStartSpeechAt(0)}
                          className="rounded-lg border border-line bg-app-surface-2 px-2.5 py-1.5 text-[12px] text-ink hover:bg-app-surface-3"
                        >
                          从头听
                        </button>
                      </>
                    ) : (
                      <button
                        type="button"
                        onClick={() => void handleStartSpeechAt(0)}
                        className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-lg bg-ink px-2.5 py-1.5 text-[12px] font-medium text-app-surface hover:opacity-90"
                      >
                        <Play className="h-3.5 w-3.5" />
                        从头开始听
                      </button>
                    )}
                  </>
                )}
                <Select
                  value={audioStore.rate.toFixed(1)}
                  onValueChange={(v) => audioStore.setRate(Number(v) || 1.0)}
                >
                  <SelectTrigger className="h-8 w-[78px] bg-app-surface-2 text-[12px]">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="0.8">0.8x</SelectItem>
                    <SelectItem value="1.0">1.0x</SelectItem>
                    <SelectItem value="1.2">1.2x</SelectItem>
                    <SelectItem value="1.5">1.5x</SelectItem>
                  </SelectContent>
                </Select>
              </div>

              {listenParagraphs.length > 0 && (
                <div className="mt-2.5 border-t border-line pt-2">
                  <div className="mb-1.5 flex items-center justify-between text-[11px] text-ink-muted">
                    <span>点击任意段落从该处开始听</span>
                    <span>共 {listenParagraphs.length} 段</span>
                  </div>
                  <div className="max-h-40 space-y-1 overflow-y-auto pr-1">
                    {listenParagraphs.map((para, idx) => {
                      const active =
                        audioStore.bookKey === listenBookKey &&
                        audioStore.mode === 'speech' &&
                        audioStore.status !== 'idle' &&
                        audioStore.paragraphIndex === idx
                      return (
                        <button
                          key={`${idx}-${para.slice(0, 12)}`}
                          type="button"
                          onClick={() => void handleStartSpeechAt(idx)}
                          className={cn(
                            'flex w-full items-start gap-2 rounded-lg border px-2 py-1.5 text-left text-[11.5px] leading-snug transition',
                            active
                              ? 'border-ink bg-ink text-app-surface'
                              : 'border-line bg-app-surface-2 text-ink-secondary hover:bg-app-surface-3 hover:text-ink',
                          )}
                        >
                          <span className="shrink-0 font-mono text-[10.5px] opacity-75">
                            {idx + 1}.
                          </span>
                          <span className="line-clamp-2">{para}</span>
                        </button>
                      )
                    })}
                  </div>
                </div>
              )}

              <div className="mt-2.5 border-t border-line pt-2.5">
                {ttsVoices.length > 0 ? (
                  <div className="space-y-2">
                    <div className="flex items-center gap-1.5">
                      <Select value={selectedVoiceId} onValueChange={setSelectedVoiceId}>
                        <SelectTrigger className="h-8 min-w-0 flex-1 bg-app-surface-2 text-[12px]">
                          <SelectValue placeholder="选择音色" />
                        </SelectTrigger>
                        <SelectContent>
                          {ttsVoices.map((v) => (
                            <SelectItem key={v.id} value={v.id}>
                              {v.name}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                      <button
                        type="button"
                        onClick={() => void handleGenerateTtsAudio()}
                        disabled={
                          ttsGenerating ||
                          ttsTask?.status === 'queued' ||
                          ttsTask?.status === 'processing' ||
                          (ttsStatus.loaded && (!ttsStatus.runtimeReady || !ttsStatus.modelsReady))
                        }
                        className="inline-flex h-8 shrink-0 items-center justify-center rounded-lg border border-line bg-app-surface-2 px-2.5 text-[12px] font-medium text-ink hover:bg-app-surface-3 disabled:opacity-50"
                      >
                        {ttsGenerating || ttsTask?.status === 'queued' || ttsTask?.status === 'processing' ? (
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        ) : (
                          '音色配音'
                        )}
                      </button>
                    </div>
                    {ttsStatus.loaded && (!ttsStatus.runtimeReady || !ttsStatus.modelsReady) && (
                      <div className="flex items-center justify-between gap-2 text-[11px] text-ink-muted">
                        <span>
                          {!ttsStatus.runtimeReady
                            ? '本地 TTS 运行时未安装'
                            : '本地 TTS 语音模型未下载完成'}
                        </span>
                        {onGoVoices && (
                          <button
                            type="button"
                            onClick={() => {
                              onClose()
                              onGoVoices()
                            }}
                            className="shrink-0 rounded-md bg-ink px-2 py-0.5 text-[11px] font-medium text-app-surface hover:opacity-90"
                          >
                            去安装 →
                          </button>
                        )}
                      </div>
                    )}
                  </div>
                ) : (
                  <div className="flex items-center justify-between gap-2 text-[11px] text-ink-muted">
                    <span>音色库暂无可用音色</span>
                    {onGoVoices && (
                      <button
                        type="button"
                        onClick={() => {
                          onClose()
                          onGoVoices()
                        }}
                        className="shrink-0 rounded-md bg-ink px-2 py-0.5 text-[11px] font-medium text-app-surface hover:opacity-90"
                      >
                        前往音色库 →
                      </button>
                    )}
                  </div>
                )}
              </div>
            </div>
          )}

          {/* 划词翻译浮窗 */}
          {selectionState && (
            <div className="absolute bottom-5 left-1/2 z-30 w-[min(560px,92%)] -translate-x-1/2 rounded-xl border border-line bg-app-surface p-3.5 text-ink shadow-2xl">
              <div className="flex items-center justify-between gap-2 border-b border-line pb-2">
                <div className="flex items-center gap-2 text-[12px] font-semibold">
                  <Languages className="h-3.5 w-3.5" />
                  划词翻译
                  {selectionState.engineUsed && (
                    <span className="rounded border border-line bg-app-surface-2 px-1.5 py-0.2 text-[10px] font-normal uppercase text-ink-muted">
                      {selectionState.engineUsed}
                    </span>
                  )}
                </div>
                <div className="flex items-center gap-1.5">
                  <Select
                    value={selectionTargetLang}
                    onValueChange={(val) => {
                      setSelectionTargetLang(val)
                      void translateSelection(selectionState.text, val, selectionEngine)
                    }}
                  >
                    <SelectTrigger className="h-7 w-[104px] bg-app-surface-2 text-[11.5px]">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="zh">简体中文</SelectItem>
                      <SelectItem value="en">English</SelectItem>
                      <SelectItem value="ja">日本語</SelectItem>
                      <SelectItem value="ko">한국어</SelectItem>
                    </SelectContent>
                  </Select>
                  <Select
                    value={selectionEngine}
                    onValueChange={(val) => {
                      const eng = val as EbookTranslateEngine
                      setSelectionEngine(eng)
                      void translateSelection(selectionState.text, selectionTargetLang, eng)
                    }}
                  >
                    <SelectTrigger className="h-7 w-[116px] bg-app-surface-2 text-[11.5px]">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="auto">自动优选</SelectItem>
                      <SelectItem value="llm">大模型精译</SelectItem>
                      <SelectItem value="m2m100">离线 M2M100</SelectItem>
                    </SelectContent>
                  </Select>
                  <button
                    type="button"
                    onClick={() => setSelectionState(null)}
                    className="rounded p-1 text-ink-muted hover:bg-app-surface-2 hover:text-ink"
                  >
                    <X className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>

              <div className="mt-2 line-clamp-2 text-[12px] text-ink-muted">
                {selectionState.text}
              </div>

              <div className="mt-2 rounded-lg bg-app-surface-2 p-2.5 text-[13px] leading-relaxed">
                {selectionState.loading ? (
                  <div className="flex items-center gap-2 text-ink-secondary">
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    正在翻译...
                  </div>
                ) : selectionState.error ? (
                  <div className="text-[12px] text-bad">{selectionState.error}</div>
                ) : (
                  <div className="flex items-start justify-between gap-2">
                    <div className="whitespace-pre-wrap">{selectionState.translated}</div>
                    <div className="flex shrink-0 items-center gap-1">
                      <button
                        type="button"
                        onClick={() => void handleListenFromSelection(selectionState.text)}
                        title="从此处开始听书"
                        className="rounded p-1 text-ink-muted hover:bg-app-surface-3 hover:text-ink"
                      >
                        <Headphones className="h-3.5 w-3.5" />
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          void navigator.clipboard?.writeText(selectionState.translated)
                          toast.success('已复制译文')
                        }}
                        title="复制译文"
                        className="rounded p-1 text-ink-muted hover:bg-app-surface-3 hover:text-ink"
                      >
                        <Copy className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                )}
              </div>

              <button
            type="button"
            onClick={() => setListenOpen((v) => !v)}
            title="AI 听书朗读"
            className={cn(
              'inline-flex items-center gap-1 rounded-lg px-2 py-1 text-[12px] font-medium transition-colors',
              listenOpen
                ? 'bg-ink text-app-surface'
                : 'hover:bg-black/5 dark:hover:bg-white/10',
            )}
          >
            <Headphones className="h-3.5 w-3.5" />
            听书
          </button>

          {bookId && (
                <div className="mt-2 flex items-center gap-2 border-t border-line pt-2">
                  <div className="flex items-center gap-1">
                    {(['amber', 'emerald', 'sky'] as const).map((c) => (
                      <button
                        key={c}
                        type="button"
                        onClick={() => setHighlightColor(c)}
                        title={`高亮色：${c}`}
                        className={cn(
                          'h-4 w-4 rounded-full border border-line transition',
                          highlightColor === c && 'ring-2 ring-ink ring-offset-1',
                        )}
                        style={{ backgroundColor: HIGHLIGHT_COLOR_HEX[c] }}
                      />
                    ))}
                  </div>
                  <input
                    type="text"
                    value={highlightNote}
                    onChange={(e) => setHighlightNote(e.target.value)}
                    placeholder="添加批注（可选）..."
                    className="h-7 min-w-0 flex-1 rounded-md border border-line bg-app-surface-2 px-2 text-[11.5px] text-ink placeholder:text-ink-muted focus:outline-none"
                  />
                  <button
                    type="button"
                    onClick={() => void handleSaveHighlight()}
                    disabled={highlightSaving}
                    className="inline-flex h-7 shrink-0 items-center gap-1 rounded-md bg-ink px-2.5 text-[11.5px] font-medium text-app-surface hover:opacity-90 disabled:opacity-50"
                  >
                    <Highlighter className="h-3 w-3" />
                    高亮/笔记
                  </button>
                </div>
              )}
            </div>
          )}
        </div>

        {/* 右侧当前页双语对照面板 */}
        {bilingualOpen && (
          <aside className="z-20 flex w-[380px] shrink-0 flex-col border-l border-line bg-app-surface text-ink xl:w-[440px]">
            <div className="flex flex-col gap-2 border-b border-line p-3">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-1.5 text-[13px] font-semibold">
                  <Languages className="h-4 w-4" />
                  当前页双语对照
                  {bilingualEngineUsed && (
                    <span className="rounded border border-line bg-app-surface-2 px-1.5 py-0.2 text-[10px] font-normal uppercase text-ink-muted">
                      {bilingualEngineUsed}
                    </span>
                  )}
                </div>
                <button
                  type="button"
                  onClick={() => setBilingualOpen(false)}
                  className="rounded p-1 text-ink-muted hover:bg-app-surface-2 hover:text-ink"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>

              <div className="flex items-center gap-2">
                <Select value={targetLang} onValueChange={setTargetLang}>
                  <SelectTrigger className="h-8 flex-1 bg-app-surface-2 text-[12px]">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="zh">译为：简体中文</SelectItem>
                    <SelectItem value="en">译为：English</SelectItem>
                    <SelectItem value="ja">译为：日本語</SelectItem>
                    <SelectItem value="ko">译为：한국어</SelectItem>
                  </SelectContent>
                </Select>
                <Select
                  value={translateEngine}
                  onValueChange={(v) => setTranslateEngine(v as EbookTranslateEngine)}
                >
                  <SelectTrigger className="h-8 flex-1 bg-app-surface-2 text-[12px]">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="auto">引擎：自动优选</SelectItem>
                    <SelectItem value="llm">
                      大模型精译{translateCaps?.llm_ready ? '' : ' (未配置)'}
                    </SelectItem>
                    <SelectItem value="m2m100">
                      离线 M2M100{translateCaps?.m2m100_ready ? '' : ' (未下载)'}
                    </SelectItem>
                  </SelectContent>
                </Select>
              </div>

              {bookId && activeFormat !== 'pdf' && (
                <div className="rounded-lg border border-line bg-app-surface-2 p-2.5">
                  {exportJob && (exportJob.status === 'queued' || exportJob.status === 'running') ? (
                    <div className="space-y-1.5">
                      <div className="flex items-center justify-between text-[11.5px]">
                        <span className="flex items-center gap-1.5 font-medium text-ink">
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          整本翻译导出中 ({Math.round(exportJob.progress)}%)
                        </span>
                        <button
                          type="button"
                          onClick={() => void handleCancelBilingualExport()}
                          className="rounded px-1.5 py-0.5 text-[11px] text-ink-muted hover:bg-app-surface-3 hover:text-ink"
                        >
                          取消
                        </button>
                      </div>
                      <div className="h-1.5 w-full overflow-hidden rounded-full bg-app-surface-3">
                        <div
                          className="h-full bg-ink transition-all duration-300"
                          style={{ width: `${Math.max(4, Math.min(100, exportJob.progress))}%` }}
                        />
                      </div>
                      <div className="text-[11px] text-ink-muted">
                        第 {exportJob.done_chapters}/{exportJob.total_chapters || '?'} 章 ·{' '}
                        {exportJob.done_segments}/{exportJob.total_segments || '?'} 段
                      </div>
                    </div>
                  ) : exportJob?.status === 'completed' ? (
                    <div className="space-y-1.5">
                      <div className="flex items-center justify-between gap-2">
                        <a
                          href={ebooksApi.bilingualExportDownloadUrl(exportJob.id)}
                          download={exportJob.output_filename}
                          className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-md bg-good-soft px-2.5 py-1.5 text-[12px] font-medium text-good transition hover:opacity-90"
                        >
                          <Download className="h-3.5 w-3.5" />
                          下载双语 EPUB
                        </a>
                        <button
                          type="button"
                          onClick={() => void handleStartBilingualExport()}
                          disabled={exportStarting}
                          className="rounded-md border border-line bg-app-surface px-2.5 py-1.5 text-[11.5px] text-ink-secondary hover:bg-app-surface-3 hover:text-ink disabled:opacity-50"
                        >
                          重导
                        </button>
                      </div>
                      {exportJob.output_book_id && (
                        <div className="text-[11px] text-good">
                          已自动加入「我的书架」与「素材库」，可在书架直接打开阅读
                        </div>
                      )}
                    </div>
                  ) : (
                    <div className="space-y-2">
                      <div className="flex items-center justify-between text-[11px] text-ink-secondary">
                        <label className="inline-flex cursor-pointer items-center gap-1.5">
                          <input
                            type="checkbox"
                            checked={autoIngest}
                            onChange={(e) => setAutoIngest(e.target.checked)}
                            className="h-3.5 w-3.5 accent-current"
                          />
                          导出后自动加入书架
                        </label>
                        <button
                          type="button"
                          onClick={() => setGlossaryOpen((v) => !v)}
                          className="text-ink-muted underline-offset-2 hover:text-ink hover:underline"
                        >
                          {glossaryOpen ? '收起术语表' : `术语表${Object.keys(parsedGlossary).length ? ` (${Object.keys(parsedGlossary).length})` : ''}`}
                        </button>
                      </div>
                      {glossaryOpen && (
                        <textarea
                          value={glossaryText}
                          onChange={(e) => setGlossaryText(e.target.value)}
                          rows={3}
                          placeholder={'每行一条专有名词对照，例如：\nTrisolaris=三体\nSophon=智子'}
                          className="w-full rounded-md border border-line bg-app-surface px-2 py-1.5 text-[11.5px] text-ink placeholder:text-ink-muted focus:outline-none"
                        />
                      )}
                      <button
                        type="button"
                        onClick={() => void handleStartBilingualExport()}
                        disabled={exportStarting}
                        className="inline-flex w-full items-center justify-center gap-1.5 rounded-md bg-ink px-3 py-1.5 text-[12px] font-medium text-app-surface transition hover:opacity-90 disabled:opacity-50"
                      >
                        {exportStarting ? (
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        ) : (
                          <BookDown className="h-3.5 w-3.5" />
                        )}
                        整本翻译并导出双语 EPUB
                      </button>
                      {exportJob?.status === 'failed' && exportJob.error && (
                        <div className="text-[11px] text-bad">{exportJob.error}</div>
                      )}
                    </div>
                  )}
                </div>
              )}
            </div>

            <div className="flex-1 overflow-y-auto p-3">
              {bilingualLoading ? (
                <div className="flex items-center justify-center py-12 text-[12.5px] text-ink-secondary">
                  <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                  正在翻译当前页内容...
                </div>
              ) : bilingualError ? (
                <div className="rounded-lg border border-bad/25 bg-bad-soft p-3 text-[12px] text-bad">
                  {bilingualError}
                </div>
              ) : bilingualPairs.length === 0 ? (
                <div className="py-12 text-center text-[12px] text-ink-muted">
                  当前页暂无可提取的文本段落（如纯图片扫描页）。
                </div>
              ) : (
                <div className="space-y-3">
                  {bilingualPairs.map((pair, idx) => (
                    <div
                      key={`${idx}-${pair.src.slice(0, 16)}`}
                      className="rounded-lg border border-line bg-app-surface-2 p-2.5 text-[12.5px] leading-relaxed"
                    >
                      <div className="text-ink-muted">{pair.src}</div>
                      <div className="mt-1.5 border-t border-line/70 pt-1.5 font-medium text-ink">
                        {pair.tr}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </aside>
        )}

        {/* 右侧 AI 导读与原著问答面板 */}
        {aiOpen && bookId && (
          <aside className="z-20 flex w-[380px] shrink-0 flex-col border-l border-line bg-app-surface text-ink xl:w-[440px]">
            <div className="flex items-center justify-between border-b border-line px-3 py-2.5">
              <div className="flex items-center gap-1.5 text-[13px] font-semibold">
                <Sparkles className="h-4 w-4" />
                AI 阅读助手
              </div>
              <button
                type="button"
                onClick={() => setAiOpen(false)}
                className="rounded p-1 text-ink-muted hover:bg-app-surface-2 hover:text-ink"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="flex border-b border-line">
              <button
                type="button"
                onClick={() => setAiTab('summary')}
                className={cn(
                  'flex-1 py-2 text-[12px] font-medium',
                  aiTab === 'summary' ? 'border-b-2 border-ink text-ink' : 'text-ink-secondary',
                )}
              >
                导读总结
              </button>
              <button
                type="button"
                onClick={() => setAiTab('ask')}
                className={cn(
                  'flex-1 py-2 text-[12px] font-medium',
                  aiTab === 'ask' ? 'border-b-2 border-ink text-ink' : 'text-ink-secondary',
                )}
              >
                原著问答
              </button>
            </div>

            {aiTab === 'summary' ? (
              <div className="flex flex-1 flex-col overflow-hidden">
                <div className="flex items-center gap-2 border-b border-line p-3">
                  <button
                    type="button"
                    onClick={() => void handleRunAiSummary('page')}
                    disabled={aiSummaryLoading}
                    className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-lg bg-ink px-3 py-1.5 text-[12px] font-medium text-app-surface hover:opacity-90 disabled:opacity-50"
                  >
                    总结当前页
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleRunAiSummary('book')}
                    disabled={aiSummaryLoading}
                    className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-lg border border-line bg-app-surface-2 px-3 py-1.5 text-[12px] font-medium text-ink hover:bg-app-surface-3 disabled:opacity-50"
                  >
                    全书导读
                  </button>
                </div>
                <div className="flex-1 overflow-y-auto p-3">
                  {aiSummaryLoading ? (
                    <div className="flex items-center justify-center py-12 text-[12.5px] text-ink-secondary">
                      <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                      正在生成 AI 导读...
                    </div>
                  ) : aiSummaryError ? (
                    <div className="rounded-lg border border-bad/25 bg-bad-soft p-3 text-[12px] text-bad">
                      {aiSummaryError}
                    </div>
                  ) : !aiSummary ? (
                    <div className="py-12 text-center text-[12px] text-ink-muted">
                      点击上方按钮即可生成当前页总结或全书结构导读
                    </div>
                  ) : (
                    <div className="prose prose-sm max-w-none text-[12.5px] leading-relaxed text-ink">
                      <ReactMarkdown remarkPlugins={[remarkGfm]}>{aiSummary}</ReactMarkdown>
                    </div>
                  )}
                </div>
              </div>
            ) : (
              <div className="flex flex-1 flex-col overflow-hidden">
                <div className="flex-1 space-y-3 overflow-y-auto p-3">
                  {aiMessages.length === 0 ? (
                    <div className="py-12 text-center text-[12px] text-ink-muted">
                      围绕本书人物、情节或观点提问，AI 将检索原著片段并附带引用回答
                    </div>
                  ) : (
                    aiMessages.map((msg, idx) => (
                      <div
                        key={idx}
                        className={cn(
                          'rounded-lg p-2.5 text-[12.5px] leading-relaxed',
                          msg.role === 'user'
                            ? 'ml-6 bg-ink text-app-surface'
                            : 'mr-2 border border-line bg-app-surface-2 text-ink',
                        )}
                      >
                        {msg.role === 'user' ? (
                          <div>{msg.content}</div>
                        ) : (
                          <div className="space-y-2">
                            <div className="prose prose-sm max-w-none text-[12.5px] leading-relaxed text-ink">
                              <ReactMarkdown remarkPlugins={[remarkGfm]}>{msg.content}</ReactMarkdown>
                            </div>
                            {msg.citations && msg.citations.length > 0 && (
                              <details className="rounded-md border border-line bg-app-surface p-2 text-[11px]">
                                <summary className="cursor-pointer font-medium text-ink-secondary">
                                  查看原著引用片段 ({msg.citations.length})
                                </summary>
                                <div className="mt-1.5 space-y-1.5">
                                  {msg.citations.map((c) => (
                                    <div key={c.index} className="border-t border-line/60 pt-1 text-ink-muted">
                                      <div className="font-medium text-ink">
                                        [片段 {c.index}] {c.chapter}
                                      </div>
                                      <div className="line-clamp-3">{c.excerpt}</div>
                                    </div>
                                  ))}
                                </div>
                              </details>
                            )}
                          </div>
                        )}
                      </div>
                    ))
                  )}
                  {aiAskLoading && (
                    <div className="flex items-center gap-2 text-[12px] text-ink-secondary">
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      正在检索原著并思考回答...
                    </div>
                  )}
                </div>
                <div className="flex items-center gap-1.5 border-t border-line p-2.5">
                  <input
                    type="text"
                    value={aiQuestion}
                    onChange={(e) => setAiQuestion(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') void handleSendAiQuestion()
                    }}
                    placeholder="向原著提问..."
                    className="h-8 min-w-0 flex-1 rounded-lg border border-line bg-app-surface-2 px-2.5 text-[12px] text-ink placeholder:text-ink-muted focus:outline-none"
                  />
                  <button
                    type="button"
                    onClick={() => void handleSendAiQuestion()}
                    disabled={aiAskLoading || !aiQuestion.trim()}
                    className="inline-flex h-8 shrink-0 items-center justify-center rounded-lg bg-ink px-2.5 text-app-surface hover:opacity-90 disabled:opacity-50"
                  >
                    <Send className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            )}
          </aside>
        )}
      </div>
    </div>
  )
}
