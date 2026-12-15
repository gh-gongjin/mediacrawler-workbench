import { useEffect, useMemo, useRef, useState } from 'react'
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Clapperboard, FolderOpen, ImagePlus, Layers, Loader2, Monitor, Music, Play, RefreshCw, Smartphone, X } from 'lucide-react'
import { toast } from 'sonner'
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
  SelectValue,
} from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { musicApi, videoComposeApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { cn } from '@/lib/utils'
import { useComposeHandoffStore } from '@/store/composeHandoffStore'
import type {
  ComposeClip,
  VideoComposeAudioMix,
  VideoComposeBgm,
  VideoComposeBgmUpload,
  VideoComposeCellOrder,
  VideoComposeClipItem,
  VideoComposeFit,
  VideoComposeGroup,
  VideoComposeGroupAlign,
  VideoComposeLayout,
  VideoComposeMode,
  VideoComposePresetLayout,
  VideoComposeQuality,
  VideoComposeStartPayload,
  VideoComposeTask,
  VideoComposeTransition,
  VideoComposeWatermark,
  VideoComposeWatermarkIconLayout,
  VideoComposeWatermarkImage,
  VideoComposeWatermarkPosition,
  VideoComposeWatermarkWeight,
} from '@/types/videoCompose'
import { ClipPicker, seasonKey, type PickerSource, type SeasonClipsEntry } from './ClipPicker'
import { ClipTimeline } from './ClipTimeline'
import { ClipPreviewDialog } from './ClipPreviewDialog'
import { WatermarkStamp } from './WatermarkStamp'
import {
  LAYOUT_PRESETS,
  LAYOUT_SPECS,
  buildScreens,
  describeLayout,
  matchPreset,
  presetScreens,
  screenDuration,
} from './layout'
import { ComposeLibrary } from './ComposeLibrary'
import { ImportFolderDialog } from './ImportFolderDialog'
import { OutputDirDialog } from './OutputDirDialog'
import {
  defaultFilename,
  formatDuration,
  newClipUid,
  resolveClipRange,
  type TrimDraft,
} from './utils'

interface ComposePageProps {
  focusTaskId: string | null
  onConsumeFocus: () => void
  onGoLibrary: () => void
  onGoPublish?: () => void
  /** 切走后页面仍挂载，用它关掉后台轮询 */
  active: boolean
}

interface ComposeTemplatePreset {
  id: string
  name: string
  mode: VideoComposeMode
  quality: VideoComposeQuality
  resolution: string
  fps: string
  fit: VideoComposeFit
  normalize: boolean
  transition: VideoComposeTransition
  transitionDuration: number
}

const COMPOSE_PRESETS_KEY = 'mw_compose_presets_v1'

function loadSavedPresets(): ComposeTemplatePreset[] {
  try {
    const raw = localStorage.getItem(COMPOSE_PRESETS_KEY)
    const parsed = raw ? JSON.parse(raw) : []
    return Array.isArray(parsed) ? parsed : []
  } catch {
    return []
  }
}
const FRAME_RATES = ['source', '30', '25', '60']
type ComposeOrientation = 'landscape' | 'portrait'
const ORIENTATION_RESOLUTIONS: Record<ComposeOrientation, string> = {
  landscape: '1920x1080',
  portrait: '1080x1920',
}
// 一页多少条候选片段：后端只探测这一页，滚到底再取下一页（素材上千条时这是关键）
const CLIP_PAGE_SIZE = 60
// 九宫格按「上中下 × 左中右」排列，顺序与后端 position 取值一致
const WATERMARK_POSITIONS: VideoComposeWatermarkPosition[] = [
  'tl', 'tc', 'tr',
  'ml', 'mc', 'mr',
  'bl', 'bc', 'br',
]
const WATERMARK_MAX_BYTES = 5 * 1024 * 1024
// 文字水印的常用色；任意色可走取色器
const WATERMARK_COLORS = ['#ffffff', '#111111', '#ff4d4f', '#ffd666', '#40a9ff', '#52c41a']
// 导入字体：与后端一致只收单体字体与 woff，上限 30 MB
const FONT_MAX_BYTES = 30 * 1024 * 1024
const FONT_FILE_EXTENSIONS = ['.ttf', '.otf', '.woff', '.woff2']
const FONT_LABEL_KEYS: Record<string, string> = {
  hei: 'watermark.fontHei',
  song: 'watermark.fontSong',
  kai: 'watermark.fontKai',
  xingkai: 'watermark.fontXingkai',
  lishu: 'watermark.fontLishu',
}

function resolutionLabel(value: string, sourceLabel: string, autoLabel: string) {
  if (value === 'auto') return autoLabel
  return value === 'source' ? sourceLabel : value.replace('x', '×')
}

function orientationFromResolution(value: string): ComposeOrientation | null {
  const [widthText, heightText] = value.split('x')
  const width = Number(widthText)
  const height = Number(heightText)
  if (!Number.isFinite(width) || !Number.isFinite(height) || width <= 0 || height <= 0 || width === height) {
    return null
  }
  return height > width ? 'portrait' : 'landscape'
}

export function ComposePage({ focusTaskId, onConsumeFocus, onGoLibrary, onGoPublish, active }: ComposePageProps) {
  const { t } = useTranslation('compose')
  const queryClient = useQueryClient()

const RESOLUTIONS = ['auto', 'source', '1920x1080', '1280x720', '1080x1920', '3840x2160']
  const [view, setView] = useState<'studio' | 'library'>('studio')
  const [source, setSource] = useState<PickerSource>('all')
  const [keyword, setKeyword] = useState('')
  const [debouncedKeyword, setDebouncedKeyword] = useState('')
  const [clips, setClips] = useState<ComposeClip[]>([])
  const [trims, setTrims] = useState<Record<string, TrimDraft>>({})
  const [mode, setMode] = useState<VideoComposeMode>('auto')
  // 逐屏编排：merged[uid] 表示这一段并入上一段那一屏；screenLayouts 覆盖每屏的格子版式
  const [merged, setMerged] = useState<Record<string, boolean>>({})
  const [screenLayouts, setScreenLayouts] = useState<Record<string, VideoComposePresetLayout>>({})
  const [groupAlign, setGroupAlign] = useState<VideoComposeGroupAlign>('pad')
  // 一屏格子同时播（默认）还是依次播：依次播时先左后右，没轮到的格子停在首帧
  const [cellOrder, setCellOrder] = useState<VideoComposeCellOrder>('together')
  const [audioMix, setAudioMix] = useState<VideoComposeAudioMix>('first')
  // 完整显示默认开启：格子里的画面等比缩放不裁切，竖屏素材放进横屏不被切掉
  const [fit, setFit] = useState<VideoComposeFit>('contain')
  const [quality, setQuality] = useState<VideoComposeQuality>('standard')
  const [savedPresets, setSavedPresets] = useState<ComposeTemplatePreset[]>(() => loadSavedPresets())
  const [transition, setTransition] = useState<VideoComposeTransition>('none')
  const [transitionDuration, setTransitionDuration] = useState(0.5)
  const [resolution, setResolution] = useState('auto')
  const [fps, setFps] = useState('30')
  const [normalize, setNormalize] = useState(true)
  const [filename, setFilename] = useState(() => defaultFilename())
  const [outputDir, setOutputDir] = useState('')
  const [activeTaskId, setActiveTaskId] = useState('')
  const [doneTask, setDoneTask] = useState<VideoComposeTask | null>(null)
  const [highlightId, setHighlightId] = useState<string | null>(null)
  const [importOpen, setImportOpen] = useState(false)
  const [dirOpen, setDirOpen] = useState(false)
  const [clearOpen, setClearOpen] = useState(false)
  const [preview, setPreview] = useState<ComposeClip | null>(null)
  const [refreshing, setRefreshing] = useState(false)
  // 按剧分组：展开某一季后拉到的片段，键为「剧键|季号」
  const [seasonClips, setSeasonClips] = useState<Record<string, SeasonClipsEntry>>({})
  // 水印：开启后成品要重编码一次，参数随任务提交
  const [watermarkOn, setWatermarkOn] = useState(false)
  const [watermarkType, setWatermarkType] = useState<'text' | 'image'>('text')
  const [watermarkText, setWatermarkText] = useState('')
  const [watermarkImage, setWatermarkImage] = useState<VideoComposeWatermarkImage | null>(null)
  // 文字样式：随包思源黑体，三端字形一致
  const [watermarkWeight, setWatermarkWeight] = useState<VideoComposeWatermarkWeight>('bold')
  const [watermarkFont, setWatermarkFont] = useState('hei')
  const [watermarkColor, setWatermarkColor] = useState('#ffffff')
  const [watermarkStroke, setWatermarkStroke] = useState(true)
  // 角标：可选，排在文字左侧或上方
  const [iconImage, setIconImage] = useState<VideoComposeWatermarkImage | null>(null)
  const [iconLayout, setIconLayout] = useState<VideoComposeWatermarkIconLayout>('left')
  const [watermarkPosition, setWatermarkPosition] =
    useState<VideoComposeWatermarkPosition>('br')
  const [watermarkSize, setWatermarkSize] = useState(9)
  const [watermarkOpacity, setWatermarkOpacity] = useState(65)
  const [watermarkUploading, setWatermarkUploading] = useState(false)
  const [fontUploading, setFontUploading] = useState(false)
  const [bgmOn, setBgmOn] = useState(false)
  const [bgmAudio, setBgmAudio] = useState<VideoComposeBgmUpload | null>(null)
  const [bgmVolume, setBgmVolume] = useState(0.35)
  const [bgmOrigVolume, setBgmOrigVolume] = useState(1.0)
  const [bgmLoop, setBgmLoop] = useState(true)
  const [bgmFadeOut, setBgmFadeOut] = useState(1.5)
  const [bgmUploading, setBgmUploading] = useState(false)
  const [musicPickerOpen, setMusicPickerOpen] = useState(false)
  const [musicSearch, setMusicSearch] = useState('')
  const bgmFileRef = useRef<HTMLInputElement>(null)
  const clipImageFileRef = useRef<HTMLInputElement>(null)
  const watermarkFileRef = useRef<HTMLInputElement>(null)
  const iconFileRef = useRef<HTMLInputElement>(null)
  const fontFileRef = useRef<HTMLInputElement>(null)
  // 设置卡里的效果预览：直接复用画布同一套水印组件，尺寸随卡片实测
  const watermarkPreviewRef = useRef<HTMLDivElement>(null)
  const [watermarkPreviewBox, setWatermarkPreviewBox] = useState({ w: 0, h: 0 })

  useEffect(() => {
    const timer = setTimeout(() => setDebouncedKeyword(keyword), 250)
    return () => clearTimeout(timer)
  }, [keyword])

  useEffect(() => {
    const el = watermarkPreviewRef.current
    if (!el) return
    const update = () => setWatermarkPreviewBox({ w: el.clientWidth, h: el.clientHeight })
    update()
    const observer = new ResizeObserver(update)
    observer.observe(el)
    return () => observer.disconnect()
  }, [watermarkOn, watermarkType])

  const clipsQuery = useInfiniteQuery({
    queryKey: ['videoCompose', 'clips', source, debouncedKeyword],
    queryFn: async ({ pageParam }) =>
      (
        await videoComposeApi.clips(
          source,
          debouncedKeyword || undefined,
          CLIP_PAGE_SIZE,
          pageParam,
        )
      ).data,
    initialPageParam: 0,
    getNextPageParam: (lastPage, pages) => {
      // 后端没给 has_more（旧版本）就当作已经到底，避免无限翻页
      if (!lastPage.has_more) return undefined
      return pages.reduce((loaded, page) => loaded + page.items.length, 0)
    },
    staleTime: 15000,
  })

  const tasksQuery = useQuery({
    queryKey: ['videoCompose', 'tasks'],
    queryFn: async () => (await videoComposeApi.tasks()).data.tasks,
    staleTime: 3000,
    refetchInterval: active ? 5000 : false,
  })

  // 剧集目录只汇总不探测：几千条素材也能秒回，展开某一季时再拉片段
  const seriesQuery = useQuery({
    queryKey: ['videoCompose', 'series'],
    queryFn: async () => (await videoComposeApi.series()).data,
    staleTime: 30000,
  })

  // 水印字体：内置三款 + 系统行楷/隶书 + 导入字体，缺字体的选项置灰
  const fontsQuery = useQuery({
    queryKey: ['videoCompose', 'watermark-fonts'],
    queryFn: async () => (await videoComposeApi.fonts()).data.fonts,
    staleTime: 60000,
  })
  const watermarkFonts = fontsQuery.data ?? []
  // 字体列表还没回来时先占一个黑体，避免下拉是空的
  const fontOptions = watermarkFonts.length
    ? watermarkFonts
    : [{ id: 'hei', kind: 'builtin' as const, name: '', available: true, bold: true }]

  const settingsQuery = useQuery({
    queryKey: ['videoCompose', 'settings'],
    queryFn: async () => (await videoComposeApi.settings()).data,
    staleTime: 60000,
  })

  useEffect(() => {
    if (!outputDir && settingsQuery.data?.output_dir) {
      setOutputDir(settingsQuery.data.output_dir)
    }
  }, [outputDir, settingsQuery.data])

  useEffect(() => {
    if (!focusTaskId) return
    setView('library')
    setHighlightId(focusTaskId)
    onConsumeFocus()
  }, [focusTaskId, onConsumeFocus])

  const activeQuery = useQuery({
    queryKey: ['videoCompose', 'task', activeTaskId],
    queryFn: async () => (await videoComposeApi.task(activeTaskId)).data,
    enabled: Boolean(activeTaskId),
    refetchInterval: activeTaskId && active ? 1000 : false,
  })

  useEffect(() => {
    if (activeTaskId) return
    const running = tasksQuery.data?.find(
      (task) => task.status === 'processing' || task.status === 'queued',
    )
    if (running) setActiveTaskId(running.id)
  }, [tasksQuery.data, activeTaskId])

  // 成品被删掉后，时间轴上引用它的片段已经取不到源（缩略图与预览都会 404）：
  // 任务列表刷新时静默剔除这些 `compose:` 片段。
  useEffect(() => {
    const tasks = tasksQuery.data
    if (!tasks) return
    const alive = new Set(
      tasks.filter((task) => task.status === 'completed').map((task) => `compose:${task.id}`),
    )
    const stale = clips.filter(
      (clip) =>
        clip.item.kind === 'material' &&
        clip.item.id.startsWith('compose:') &&
        !alive.has(clip.item.id),
    )
    if (stale.length === 0) return
    const staleUids = new Set(stale.map((clip) => clip.uid))
    setClips((current) => current.filter((clip) => !staleUids.has(clip.uid)))
    setTrims((current) => {
      const next = { ...current }
      for (const uid of staleUids) delete next[uid]
      return next
    })
  }, [clips, tasksQuery.data])

  useEffect(() => {
    const pending = useComposeHandoffStore.getState().consume()
    if (!pending.length) return
    let cancelled = false
    const loadAndAppend = async () => {
      try {
        const res = await videoComposeApi.clips(undefined, '', 0, 0)
        if (cancelled) return
        const byId = new Map<string, VideoComposeClipItem>(
          res.data.items.map((item: VideoComposeClipItem) => [item.id, item]),
        )
        const addedClips: ComposeClip[] = []
        const addedTrims: Record<string, TrimDraft> = {}
        for (const entry of pending) {
          const item = byId.get(entry.materialId)
          if (!item) continue
          const uid = newClipUid()
          const start = Math.max(0, Number(entry.start || 0))
          const end = Math.max(start + 0.5, Math.min(item.duration || entry.end, Number(entry.end || item.duration)))
          addedClips.push({ uid, item, start, end })
          addedTrims[uid] = { start: formatDuration(start), end: formatDuration(end) }
        }
        if (addedClips.length > 0) {
          setClips((current) => [...current, ...addedClips])
          setTrims((current) => ({ ...current, ...addedTrims }))
          toast.success(`已从高光燃剪导入 ${addedClips.length} 段素材到时间线`)
        }
      } catch {
        // 忽略拉取失败
      }
    }
    void loadAndAppend()
    return () => {
      cancelled = true
    }
  }, [])

  useEffect(() => {
    const task = activeQuery.data
    if (!task || task.id !== activeTaskId) return
    if (task.status === 'processing' || task.status === 'queued') return
    setActiveTaskId('')
    void queryClient.invalidateQueries({ queryKey: ['videoCompose', 'tasks'] })
    void queryClient.invalidateQueries({ queryKey: ['libraryItems'] })
    void queryClient.invalidateQueries({ queryKey: ['libraryTotal'] })
    void queryClient.invalidateQueries({ queryKey: ['videoCompose', 'series'] })
    if (task.status === 'completed') setDoneTask(task)
    if (task.status === 'failed') {
      toast.error(t('toast.failedTitle'), { description: task.error || t('library.unknown') })
    }
    if (task.status === 'canceled') toast.info(t('toast.canceled'))
  }, [activeQuery.data, activeTaskId, queryClient, t])

  const startMutation = useMutation({
    mutationFn: async (payload: VideoComposeStartPayload) =>
      (await videoComposeApi.start(payload)).data,
    onSuccess: (task) => {
      setActiveTaskId(task.id)
      setDoneTask(null)
      setView('studio')
      void queryClient.invalidateQueries({ queryKey: ['videoCompose', 'tasks'] })
    },
    onError: (error) =>
      toast.error(t('toast.startFailed'), { description: getApiErrorMessage(error) }),
  })

  const cancelMutation = useMutation({
    mutationFn: async (taskId: string) => (await videoComposeApi.cancel(taskId)).data,
    onSuccess: () => {
      setActiveTaskId('')
      void queryClient.invalidateQueries({ queryKey: ['videoCompose', 'tasks'] })
      toast.info(t('toast.canceled'))
    },
    onError: (error) =>
      toast.error(t('toast.startFailed'), { description: getApiErrorMessage(error) }),
  })

  const deleteMutation = useMutation({
    mutationFn: async (taskId: string) => {
      await videoComposeApi.remove(taskId)
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['videoCompose', 'tasks'] })
      void queryClient.invalidateQueries({ queryKey: ['libraryItems'] })
      void queryClient.invalidateQueries({ queryKey: ['libraryTotal'] })
    },
    onError: (error) =>
      toast.error(t('library.deleteTitle'), { description: getApiErrorMessage(error) }),
  })

  const clipPages = clipsQuery.data?.pages
  const items = useMemo(
    () => clipPages?.flatMap((page) => page.items) ?? [],
    [clipPages],
  )
  const counts = clipPages?.[0]?.counts ?? {}
  // 平铺页与已展开的季合在一起：重跑任务时按 id 找回片段
  const knownItems = useMemo(() => {
    const map = new Map<string, VideoComposeClipItem>()
    items.forEach((item) => map.set(`${item.kind}:${item.id}`, item))
    Object.values(seasonClips).forEach((entry) => {
      entry.items.forEach((item) => map.set(`${item.kind}:${item.id}`, item))
    })
    return map
  }, [items, seasonClips])
  const tasks = tasksQuery.data ?? []
  const addedKeys = useMemo(
    () => new Set(clips.map((clip) => `${clip.item.kind}:${clip.item.id}`)),
    [clips],
  )

  // 每屏一组：组内同时播放，组与组顺序拼接
  const screens = useMemo(
    () => buildScreens(clips, merged, screenLayouts),
    [clips, merged, screenLayouts],
  )
  const screenSizes = screens.map((screen) => screen.items.length)
  const hasMultiScreen = screenSizes.some((size) => size > 1)
  const preset = useMemo(() => {
    const found = LAYOUT_PRESETS.find((key) => matchPreset(screens, key))
    return found ?? null
  }, [screens])
  // 只有多段同屏的屏才参与版式判定：末尾单独一段的屏不算改了版式
  const displayLayout: VideoComposeLayout = describeLayout(screens)

  // 成品时长：同时播每屏取最长一段，依次播取各段之和
  const totalDuration = screens.reduce(
    (sum, screen) =>
      sum +
      screenDuration(
        screen.items.map((clip) => resolveClipRange(clip, trims[clip.uid]).used),
        cellOrder,
      ),
    0,
  )
  const invalid = clips.some((clip) => !resolveClipRange(clip, trims[clip.uid]).valid)
  const multiCell = hasMultiScreen
  const muted = audioMix === 'mute'
  const runningTask = activeQuery.data && activeTaskId ? activeQuery.data : null
  const completedCount = tasks.filter((task) => task.status === 'completed').length
  const busy = startMutation.isPending || Boolean(activeTaskId)
  // 自动/首段规格没有固定画幅，用首段素材的方向兜底，按钮才会亮在真实方向上
  const orientation = useMemo<ComposeOrientation | null>(() => {
    const fixed = orientationFromResolution(resolution)
    if (fixed) return fixed
    const first = clips[0]?.item
    if (!first || first.width <= 0 || first.height <= 0) return null
    return first.height > first.width ? 'portrait' : 'landscape'
  }, [clips, resolution])
  const orientationText =
    orientation === 'landscape'
      ? t('settings.orientationLandscape')
      : orientation === 'portrait'
        ? t('settings.orientationPortrait')
        : ''
  const specText = `${resolutionLabel(resolution, t('settings.sourceResolution'), t('settings.autoResolution'))} · ${
    fps === 'source' ? t('settings.sourceFps') : `${fps} fps`
  }${orientationText ? ` · ${orientationText}` : ''}`
  // 没填内容就当没开水印：后端 active() 也是这个口径（文字和角标至少有一个）
  const watermarkStyle = {
    weight: watermarkWeight,
    font: watermarkFont,
    color: watermarkColor,
    stroke: watermarkStroke,
    icon_id: iconImage?.id ?? '',
    icon_layout: iconLayout,
    position: watermarkPosition,
    size: watermarkSize,
    opacity: watermarkOpacity,
  }
  const watermarkSpec: VideoComposeWatermark | null = !watermarkOn
    ? null
    : watermarkType === 'image'
      ? watermarkImage
        ? {
            type: 'image',
            text: '',
            image_id: watermarkImage.id,
            ...watermarkStyle,
            icon_id: '',
          }
        : null
      : watermarkText.trim() || iconImage
        ? {
            type: 'text',
            text: watermarkText.trim(),
            image_id: '',
            ...watermarkStyle,
          }
        : null
  const watermarkMissing = watermarkOn && !watermarkSpec
  const watermarkAspect =
    watermarkImage && watermarkImage.height > 0
      ? watermarkImage.width / watermarkImage.height
      : undefined

  const toggleItem = (item: VideoComposeClipItem) => {
    const existing = clips.find(
      (clip) => clip.item.kind === item.kind && clip.item.id === item.id,
    )
    if (existing) {
      setClips((current) => current.filter((clip) => clip.uid !== existing.uid))
      setTrims((current) => {
        const next = { ...current }
        delete next[existing.uid]
        return next
      })
      return
    }
    const uid = newClipUid()
    setClips((current) => [
      ...current,
      { uid, item, start: 0, end: item.duration },
    ])
    setTrims((current) => ({
      ...current,
      [uid]: { start: formatDuration(0), end: formatDuration(item.duration) },
    }))
  }

  // 把一批片段加入时间轴（已在列表里的跳过），返回实际新增条数
  const addItems = (incoming: VideoComposeClipItem[]) => {
    const nextClips = [...clips]
    const nextTrims = { ...trims }
    let added = 0
    incoming.forEach((item) => {
      if (nextClips.some((clip) => clip.item.kind === item.kind && clip.item.id === item.id)) {
        return
      }
      const uid = newClipUid()
      nextClips.push({ uid, item, start: 0, end: item.duration })
      nextTrims[uid] = { start: formatDuration(0), end: formatDuration(item.duration) }
      added += 1
    })
    if (added > 0) {
      setClips(nextClips)
      setTrims(nextTrims)
    }
    return added
  }

  // 展开某一季时按需拉片段：整季一次拉满（2000 条足够装下超长剧）
  const loadSeason = async (key: string, season: number): Promise<VideoComposeClipItem[]> => {
    const cacheKey = seasonKey(key, season)
    const cached = seasonClips[cacheKey]
    if (cached && !cached.failed && !cached.loading) return cached.items
    if (cached?.loading) return []
    setSeasonClips((current) => ({
      ...current,
      [cacheKey]: { loading: true, failed: false, items: [] },
    }))
    try {
      const { data } = await videoComposeApi.clips('all', undefined, 2000, 0, key, season)
      setSeasonClips((current) => ({
        ...current,
        [cacheKey]: { loading: false, failed: false, items: data.items },
      }))
      return data.items
    } catch (error) {
      setSeasonClips((current) => ({
        ...current,
        [cacheKey]: { loading: false, failed: true, items: [] },
      }))
      toast.error(t('picker.seriesFailed'), { description: getApiErrorMessage(error) })
      return []
    }
  }

  const addSeason = async (key: string, season: number) => {
    const list = await loadSeason(key, season)
    if (list.length === 0) return
    const added = addItems(list)
    if (added > 0) toast.success(t('picker.seasonAdded', { count: added }))
  }

  const addImported = (imported: VideoComposeClipItem[]) => {
    addItems(imported)
    setView('studio')
    void queryClient.invalidateQueries({ queryKey: ['videoCompose', 'clips'] })
    void queryClient.invalidateQueries({ queryKey: ['videoCompose', 'series'] })
  }

  const updateTrim = (uid: string, field: 'start' | 'end', value: string) => {
    const clip = clips.find((item) => item.uid === uid)
    if (!clip) return
    const current = trims[uid] ?? {
      start: formatDuration(clip.start),
      end: formatDuration(clip.end),
    }
    const next = { ...current, [field]: value }
    setTrims((prevState) => ({ ...prevState, [uid]: next }))
    const start = resolveClipRange(clip, next)
    if (start.valid && start.start !== null && start.end !== null) {
      setClips((prevState) =>
        prevState.map((item) =>
          item.uid === uid ? { ...item, start: start.start as number, end: start.end as number } : item,
        ),
      )
    }
  }

  const adjustClip = (
    uid: string,
    patch: { speed?: number; volume?: number; rotate?: 0 | 90 | 180 | 270; ken_burns?: boolean; duration?: number },
  ) => {
    setClips((current) =>
      current.map((item) => {
        if (item.uid !== uid) return item
        if (patch.duration !== undefined && item.item.kind === 'image') {
          const nextDur = Math.max(0.5, Math.min(30, patch.duration))
          setTrims((tMap) => ({
            ...tMap,
            [uid]: { start: formatDuration(0), end: formatDuration(nextDur) },
          }))
          return {
            ...item,
            ...patch,
            item: { ...item.item, duration: nextDur },
            start: 0,
            end: nextDur,
          }
        }
        return { ...item, ...patch }
      }),
    )
  }

  const pickClipImage = async (file: File | undefined) => {
    if (!file) return
    try {
      const { data } = await videoComposeApi.uploadClipImage(file, file.name)
      const uid = newClipUid()
      const dur = data.duration || 3
      setClips((current) => [
        ...current,
        { uid, item: data, start: 0, end: dur, ken_burns: true, speed: 1, volume: 0, rotate: 0 },
      ])
      setTrims((current) => ({
        ...current,
        [uid]: { start: formatDuration(0), end: formatDuration(dur) },
      }))
    } catch (error) {
      toast.error(t('clips.addImageFailed'), { description: getApiErrorMessage(error) })
    } finally {
      if (clipImageFileRef.current) clipImageFileRef.current.value = ''
    }
  }

  const resetTrim = (uid: string) => {
    const clip = clips.find((item) => item.uid === uid)
    if (!clip) return
    setTrims((current) => ({
      ...current,
      [uid]: { start: formatDuration(0), end: formatDuration(clip.item.duration) },
    }))
    setClips((current) =>
      current.map((item) =>
        item.uid === uid
          ? { ...item, start: 0, end: item.item.duration, speed: 1, volume: 1, rotate: 0 }
          : item,
      ),
    )
  }

  const moveClip = (uid: string, delta: number) => {
    setClips((current) => {
      const index = current.findIndex((clip) => clip.uid === uid)
      const target = index + delta
      if (index < 0 || target < 0 || target >= current.length) return current
      const next = [...current]
      const [moved] = next.splice(index, 1)
      next.splice(target, 0, moved)
      return next
    })
  }

  const removeClip = (uid: string) => {
    setClips((current) => current.filter((clip) => clip.uid !== uid))
    setTrims((current) => {
      const next = { ...current }
      delete next[uid]
      return next
    })
  }

  const reorderClips = (fromUid: string, targetUid: string, after: boolean) => {
    setClips((current) => {
      const from = current.findIndex((clip) => clip.uid === fromUid)
      if (from < 0) return current
      const next = [...current]
      const [moved] = next.splice(from, 1)
      let target = next.findIndex((clip) => clip.uid === targetUid)
      if (target < 0) return current
      if (after) target += 1
      next.splice(target, 0, moved)
      return next
    })
  }

  const applyPreset = (presetKey: VideoComposePresetLayout) => {
    if (clips.length === 0) {
      setMerged({})
      setScreenLayouts({})
      return
    }
    const { merged: nextMerged, layouts } = presetScreens(clips, presetKey)
    setMerged(nextMerged)
    setScreenLayouts(layouts)
  }

  const changeScreenLayout = (firstUid: string, next: VideoComposePresetLayout) => {
    setScreenLayouts((current) => ({ ...current, [firstUid]: next }))
  }

  // 水印图片/角标先上传到服务端归一化成 PNG，合成时只引用 image_id
  const uploadWatermarkFile = async (
    file: File | undefined,
    apply: (image: VideoComposeWatermarkImage) => void,
    input: React.RefObject<HTMLInputElement>,
  ) => {
    if (!file) return
    if (!file.type.startsWith('image/')) {
      toast.error(t('watermark.notImage'))
      return
    }
    if (file.size > WATERMARK_MAX_BYTES) {
      toast.error(t('watermark.tooLarge'))
      return
    }
    setWatermarkUploading(true)
    try {
      const { data } = await videoComposeApi.uploadWatermarkImage(file)
      apply(data)
    } catch (error) {
      toast.error(t('watermark.uploadFailed'), { description: getApiErrorMessage(error) })
    } finally {
      setWatermarkUploading(false)
      if (input.current) input.current.value = ''
    }
  }

  const pickWatermarkImage = (file: File | undefined) =>
    uploadWatermarkFile(
      file,
      (data) => {
        setWatermarkImage(data)
        setWatermarkType('image')
      },
      watermarkFileRef,
    )

  const pickIconImage = (file: File | undefined) => uploadWatermarkFile(file, setIconImage, iconFileRef)

  const pickBgmAudio = async (file: File | undefined) => {
    if (!file) return
    if (file.size > 50 * 1024 * 1024) {
      toast.error(t('bgm.tooLarge'))
      return
    }
    setBgmUploading(true)
    try {
      const { data } = await videoComposeApi.uploadBgmAudio(file, file.name)
      setBgmAudio(data)
      setBgmOn(true)
    } catch (error) {
      toast.error(t('bgm.uploadFailed'), { description: getApiErrorMessage(error) })
    } finally {
      setBgmUploading(false)
      if (bgmFileRef.current) bgmFileRef.current.value = ''
    }
  }

  const musicLibraryQuery = useQuery({
    queryKey: ['music', 'library', 'composeBgm'],
    queryFn: async () => (await musicApi.library()).data,
    enabled: musicPickerOpen,
    staleTime: 15_000,
  })
  const musicTracks = useMemo(() => {
    const groups = musicLibraryQuery.data?.groups ?? []
    const seen = new Set<string>()
    const list: (typeof groups)[number]['tracks'] = []
    const q = musicSearch.trim().toLowerCase()
    for (const group of groups) {
      for (const track of group.tracks) {
        if (!track.path || seen.has(track.path)) continue
        seen.add(track.path)
        if (q) {
          const hay = `${track.title} ${track.artist} ${track.album}`.toLowerCase()
          if (!hay.includes(q)) continue
        }
        list.push(track)
      }
    }
    return list
  }, [musicLibraryQuery.data, musicSearch])

  const pickMusicLibraryTrack = async (track: (typeof musicTracks)[number]) => {
    setBgmUploading(true)
    try {
      const filename = `${track.title || 'bgm'}.${track.ext || 'mp3'}`
      const { data } = await videoComposeApi.bgmFromPath(track.path, filename)
      setBgmAudio(data)
      setBgmOn(true)
      setMusicPickerOpen(false)
      toast.success(`已选曲库音乐：${track.title}`)
    } catch (error) {
      toast.error(t('bgm.uploadFailed'), { description: getApiErrorMessage(error) })
    } finally {
      setBgmUploading(false)
    }
  }

  const pickFontFile = async (file: File | undefined) => {
    if (!file) return
    const lower = file.name.toLowerCase()
    if (!FONT_FILE_EXTENSIONS.some((ext) => lower.endsWith(ext))) {
      toast.error(t('watermark.fontUnsupported'))
      return
    }
    if (file.size > FONT_MAX_BYTES) {
      toast.error(t('watermark.fontTooLarge'))
      return
    }
    setFontUploading(true)
    try {
      const { data } = await videoComposeApi.uploadFont(file, file.name)
      await queryClient.invalidateQueries({ queryKey: ['videoCompose', 'watermark-fonts'] })
      setWatermarkFont(data.id)
    } catch (error) {
      toast.error(t('watermark.fontUploadFailed'), { description: getApiErrorMessage(error) })
    } finally {
      setFontUploading(false)
      if (fontFileRef.current) fontFileRef.current.value = ''
    }
  }

  const startCompose = () => {
    if (clips.length === 0 || invalid || busy || watermarkMissing) return
    const groups: VideoComposeGroup[] = screens.map((screen) => ({
      size: screen.items.length,
      layout: screen.items.length > 1 ? screen.layout : 'single',
    }))
    const bgmSpec: VideoComposeBgm | null =
      bgmOn && bgmAudio?.id
        ? {
            audio_id: bgmAudio.id,
            name: bgmAudio.name,
            volume: bgmVolume,
            orig_volume: bgmOrigVolume,
            loop: bgmLoop,
            fade_out: bgmFadeOut,
          }
        : null
    startMutation.mutate({
      clips: clips.map((clip) => ({
        kind: clip.item.kind,
        ref: clip.item.id,
        start: Math.round(clip.start * 1000) / 1000,
        end: Math.round(clip.end * 1000) / 1000,
        duration: clip.item.kind === 'image' ? Math.round((clip.end - clip.start) * 1000) / 1000 : undefined,
        ken_burns: clip.item.kind === 'image' ? Boolean(clip.ken_burns) : false,
        speed: clip.speed ?? 1,
        volume: clip.volume ?? 1,
        rotate: clip.rotate ?? 0,
      })),
      filename: filename.trim(),
      mode,
      resolution,
      fps,
      normalize_audio: muted ? false : normalize,
      // mixed 只是成品标记，提交时按各屏 details 走；单屏时仍保留原版式字段
      layout: displayLayout === 'mixed' ? 'single' : displayLayout,
      groups: hasMultiScreen ? groups : undefined,
      group_align: groupAlign,
      audio_mix: audioMix,
      fit,
      cell_order: cellOrder,
      transition: hasMultiScreen ? 'none' : transition,
      transition_duration: transitionDuration,
      quality,
      watermark: watermarkSpec,
      bgm: bgmSpec,
      output_dir: outputDir.trim() || undefined,
    })
  }

  const retryTask = (task: VideoComposeTask) => {
    const plan = task.plan
    if (plan.clips.length === 0) return
    // 先把原片段与设置载回合成台，避免任务重跑时中间栏还是一片空白
    const nextClips: ComposeClip[] = []
    const nextTrims: Record<string, TrimDraft> = {}
    plan.clips.forEach((planned) => {
      const item = knownItems.get(`${planned.kind}:${planned.ref}`)
      if (!item) return
      const uid = newClipUid()
      const end = planned.end ?? item.duration
      nextClips.push({
        uid,
        item,
        start: planned.start,
        end,
        speed: planned.speed ?? 1,
        volume: planned.volume ?? 1,
        rotate: planned.rotate ?? 0,
      })
      nextTrims[uid] = { start: formatDuration(planned.start), end: formatDuration(end) }
    })
    setClips(nextClips)
    setTrims(nextTrims)
    setMode(plan.mode)
    setGroupAlign(plan.group_align ?? 'pad')
    setCellOrder(plan.cell_order ?? 'together')
    setAudioMix(plan.audio_mix ?? 'first')
    setFit(plan.fit ?? 'contain')
    setQuality(plan.quality ?? 'standard')
    setTransition(plan.transition ?? 'none')
    setTransitionDuration(plan.transition_duration ?? 0.5)
    setResolution(plan.resolution)
    setFps(plan.fps)
    setNormalize(plan.normalize_audio)
    setFilename(task.filename || task.output_name || defaultFilename())
    // 还原水印设置：重跑沿用同一份配置
    const restoredWatermark = task.watermark ?? null
    setWatermarkOn(Boolean(restoredWatermark))
    if (restoredWatermark) {
      setWatermarkType(restoredWatermark.type)
      setWatermarkText(restoredWatermark.text || '')
      setWatermarkWeight(restoredWatermark.weight ?? 'bold')
      setWatermarkFont(restoredWatermark.font || 'hei')
      setWatermarkColor(restoredWatermark.color ?? '#ffffff')
      setWatermarkStroke(restoredWatermark.stroke ?? true)
      setWatermarkPosition(restoredWatermark.position)
      setWatermarkSize(restoredWatermark.size)
      setWatermarkOpacity(restoredWatermark.opacity)
      setIconImage(
        restoredWatermark.icon_id
          ? { id: restoredWatermark.icon_id, width: 0, height: 0 }
          : null,
      )
      setIconLayout(restoredWatermark.icon_layout ?? 'left')
      setWatermarkImage(
        restoredWatermark.type === 'image' && restoredWatermark.image_id
          ? { id: restoredWatermark.image_id, width: 0, height: 0 }
          : null,
      )
    }
    const restoredBgm = task.bgm ?? plan.bgm ?? null
    setBgmOn(Boolean(restoredBgm?.audio_id))
    if (restoredBgm?.audio_id) {
      setBgmAudio({ id: restoredBgm.audio_id, name: restoredBgm.name || 'BGM', duration: 0 })
      setBgmVolume(restoredBgm.volume ?? 0.35)
      setBgmOrigVolume(restoredBgm.orig_volume ?? 1.0)
      setBgmLoop(restoredBgm.loop ?? true)
      setBgmFadeOut(restoredBgm.fade_out ?? 1.5)
    }
    setDoneTask(null)
    setView('studio')
    // 还原逐屏编排：优先用任务里记下的 groups，旧任务按整屏版式重新切块
    const nextUids = nextClips.map((clip) => clip.uid)
    const nextMerged: Record<string, boolean> = {}
    const nextLayouts: Record<string, VideoComposePresetLayout> = {}
    const plannedGroups = plan.groups ?? []
    if (plannedGroups.length && nextUids.length === plan.clips.length) {
      let cursor = 0
      plannedGroups.forEach((group) => {
        if (group.size > 1) {
          for (let offset = 1; offset < group.size; offset += 1) {
            nextMerged[nextUids[cursor + offset - 1]] = true
          }
          if (group.layout !== 'single') nextLayouts[nextUids[cursor]] = group.layout
        }
        cursor += group.size
      })
    } else {
      const fallback = plan.layout ?? 'single'
      if (fallback !== 'mixed' && LAYOUT_SPECS[fallback].cap > 1) {
        const preset = presetScreens(nextClips, fallback)
        Object.assign(nextMerged, preset.merged)
        Object.assign(nextLayouts, preset.layouts)
      }
    }
    setMerged(nextMerged)
    setScreenLayouts(nextLayouts)
    startMutation.mutate({
      clips: plan.clips,
      filename: task.filename || task.output_name || '',
      mode: plan.mode,
      resolution: plan.resolution,
      fps: plan.fps,
      normalize_audio: plan.normalize_audio,
      layout: plan.layout && plan.layout !== 'mixed' ? plan.layout : 'single',
      groups: plannedGroups.length ? plannedGroups : undefined,
      group_align: plan.group_align ?? 'pad',
      audio_mix: plan.audio_mix ?? 'first',
      fit: plan.fit ?? 'contain',
      cell_order: plan.cell_order ?? 'together',
      transition: plan.transition ?? 'none',
      transition_duration: plan.transition_duration ?? 0.5,
      quality: plan.quality ?? 'standard',
      watermark: restoredWatermark,
      bgm: restoredBgm,
      output_dir: outputDir.trim() || plan.output_dir || undefined,
    })
  }

  const reveal = (payload: { task_id?: string; dir?: string }) => {
    void videoComposeApi.reveal(payload).catch((error) => {
      toast.error(t('toast.openFailed'), { description: getApiErrorMessage(error) })
    })
  }

  const applyOutputDir = async (dir: string) => {
    try {
      const { data } = await videoComposeApi.saveSettings(dir)
      setOutputDir(data.output_dir)
      queryClient.setQueryData(['videoCompose', 'settings'], data)
      toast.success(t('settings.dirSaved'))
    } catch (error) {
      toast.error(t('settings.saveFailed'), { description: getApiErrorMessage(error) })
      throw error
    }
  }

  const refreshAll = async () => {
    if (refreshing) return
    setRefreshing(true)
    setSeasonClips({})
    try {
      // 候选片段、剧集分类、成品任务、输出目录一起重取：素材库新落盘的文件由后端签名缓存自动失效
      await Promise.all([
        clipsQuery.refetch(),
        seriesQuery.refetch(),
        tasksQuery.refetch(),
        settingsQuery.refetch(),
      ])
    } finally {
      setRefreshing(false)
    }
  }

  return (
    <div className="flex h-full min-h-0 flex-col px-5 py-5 lg:px-7 lg:py-6">
      <header className="flex flex-none flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h1 className="text-[17px] font-semibold tracking-tight text-ink">{t('title')}</h1>
          <p className="mt-1 text-[12px] text-ink-muted">{t('subtitle')}</p>
        </div>
        <div className="flex flex-none items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            className="gap-1.5"
            onClick={() => void refreshAll()}
            disabled={refreshing}
          >
            <RefreshCw className={cn('h-3.5 w-3.5', refreshing && 'animate-spin')} />
            {t('refresh')}
          </Button>
          <Button
            variant="outline"
            size="sm"
            className="gap-1.5"
            onClick={() => reveal({ dir: outputDir })}
          >
            <FolderOpen className="h-3.5 w-3.5" />
            {t('openOutput')}
          </Button>
        </div>
      </header>

      <div className="mt-3 flex flex-none items-center gap-1 border-b border-line">
        {(['studio', 'library'] as const).map((key) => (
          <button
            key={key}
            type="button"
            onClick={() => setView(key)}
            aria-selected={view === key}
            className={cn(
              'relative flex items-center gap-1.5 px-3 py-2 text-[12.5px] transition-colors',
              view === key
                ? 'font-semibold text-ink after:absolute after:inset-x-2 after:-bottom-px after:h-[2px] after:bg-ink'
                : 'text-ink-muted hover:text-ink-secondary',
            )}
          >
            {t(`tabs.${key}`)}
            {key === 'library' && (
              <em className="rounded-full bg-app-surface-2 px-1.5 py-[1px] font-mono text-[10px] not-italic text-ink-muted">
                {completedCount}
              </em>
            )}
          </button>
        ))}
      </div>

      {doneTask && (
        <div className="mt-3 flex flex-none items-center gap-2.5 rounded-lg border border-good/25 bg-good-soft px-3 py-2">
          <span className="flex h-5 w-5 flex-none items-center justify-center rounded-full bg-good text-white">
            <Clapperboard className="h-3 w-3" />
          </span>
          <span className="min-w-0 flex-1">
            <b className="block truncate text-[12.5px] font-medium text-ink">
              {doneTask.output_name || doneTask.filename}
            </b>
            <span className="block truncate font-mono text-[10.5px] text-ink-secondary">
              {doneTask.output_path}
            </span>
          </span>
          <Button
            size="sm"
            className="h-7 flex-none px-2.5 text-[11.5px]"
            onClick={() => {
              setView('library')
              setHighlightId(doneTask.id)
            }}
          >
            {t('doneBar.goLibrary')}
          </Button>
          <Button
            variant="outline"
            size="sm"
            className="h-7 flex-none px-2.5 text-[11.5px]"
            onClick={() => reveal({ task_id: doneTask.id })}
          >
            {t('doneBar.openFolder')}
          </Button>
          <button
            type="button"
            title={t('doneBar.close')}
            onClick={() => setDoneTask(null)}
            className="flex h-6 w-6 flex-none items-center justify-center rounded text-ink-muted hover:bg-ink/5 hover:text-ink"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {view === 'studio' ? (
        <div className="mt-3 grid min-h-0 flex-1 grid-cols-1 gap-3 overflow-y-auto xl:grid-cols-[300px_minmax(0,1fr)_300px] xl:overflow-hidden">
          <div className="flex min-h-[360px] flex-col xl:min-h-0">
            <ClipPicker
              items={items}
              counts={counts}
              loading={clipsQuery.isLoading}
              // 只是「加载下一页」失败时不要把已加载的列表整片换成错误态
              failed={clipsQuery.isError && items.length === 0}
              loadingMore={clipsQuery.isFetchingNextPage}
              hasMore={Boolean(clipsQuery.hasNextPage)}
              source={source}
              keyword={keyword}
              addedKeys={addedKeys}
              addedCount={clips.length}
              series={seriesQuery.data?.series ?? []}
              seriesLoose={seriesQuery.data?.loose ?? 0}
              seriesLoading={seriesQuery.isLoading}
              seriesFailed={seriesQuery.isError}
              seasonClips={seasonClips}
              onSourceChange={setSource}
              onKeywordChange={setKeyword}
              onToggle={toggleItem}
              onImport={() => setImportOpen(true)}
              onGoLibrary={onGoLibrary}
              onLoadMore={() => void clipsQuery.fetchNextPage()}
              onRetry={() => void clipsQuery.refetch()}
              onRetrySeries={() => void seriesQuery.refetch()}
              onToggleSeason={(key, season) => void loadSeason(key, season)}
              onAddSeason={(key, season) => void addSeason(key, season)}
            />
          </div>

          <div className="flex min-h-[440px] flex-col xl:min-h-0">
            <ClipTimeline
              clips={clips}
              trims={trims}
              screens={screens}
              preset={preset}
              groupAlign={groupAlign}
              cellOrder={cellOrder}
              audioMix={audioMix}
              fit={fit}
              watermark={watermarkSpec}
              watermarkAspect={watermarkAspect}
              onApplyPreset={applyPreset}
              onScreenLayoutChange={changeScreenLayout}
              onTrimChange={updateTrim}
              onClipAdjust={adjustClip}
              onAddImageClip={() => clipImageFileRef.current?.click()}
              onReset={resetTrim}
              onMove={moveClip}
              onRemove={removeClip}
              onReorder={reorderClips}
              onPreview={setPreview}
              onClear={() => setClearOpen(true)}
              task={runningTask}
              canceling={cancelMutation.isPending}
              onCancel={() => activeTaskId && cancelMutation.mutate(activeTaskId)}
            />
          </div>

          <aside className="flex min-h-0 flex-col overflow-hidden rounded-xl border border-line bg-app-surface">
            <div className="flex flex-none items-center justify-between gap-2 border-b border-line px-3.5 py-2.5">
              <h2 className="text-[13px] font-semibold text-ink">{t('settings.title')}</h2>
              <button
                type="button"
                onClick={() => {
                  const label = `${resolutionLabel(resolution, t('settings.sourceResolution'), t('settings.autoResolution'))} · ${t(`settings.quality_${quality}`)}`
                  const next: ComposeTemplatePreset = {
                    id: `tpl_${Date.now().toString(36)}`,
                    name: label,
                    mode,
                    quality,
                    resolution,
                    fps,
                    fit,
                    normalize,
                    transition,
                    transitionDuration,
                  }
                  const updated = [next, ...savedPresets].slice(0, 8)
                  setSavedPresets(updated)
                  try {
                    localStorage.setItem(COMPOSE_PRESETS_KEY, JSON.stringify(updated))
                  } catch {
                    // ignore storage quota
                  }
                  toast.success(t('settings.presetSaved'))
                }}
                className="rounded border border-line bg-app-surface-2 px-2 py-0.5 text-[10.5px] text-ink-secondary hover:border-line-strong hover:text-ink"
              >
                {t('settings.savePreset')}
              </button>
            </div>
            <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto px-3.5 py-3">
              {savedPresets.length > 0 && (
                <div className="space-y-1">
                  <span className="block text-[10.5px] text-ink-faint">{t('settings.presetsTitle')}</span>
                  <div className="flex flex-wrap gap-1">
                    {savedPresets.map((tpl) => (
                      <span
                        key={tpl.id}
                        className="inline-flex items-center gap-1 rounded-md border border-line bg-app-surface-2 px-1.5 py-0.5 text-[10.5px] text-ink-secondary"
                      >
                        <button
                          type="button"
                          onClick={() => {
                            setMode(tpl.mode)
                            setQuality(tpl.quality)
                            setResolution(tpl.resolution)
                            setFps(tpl.fps)
                            setFit(tpl.fit)
                            setNormalize(tpl.normalize)
                            setTransition(tpl.transition)
                            setTransitionDuration(tpl.transitionDuration)
                            toast.success(t('settings.presetApplied', { name: tpl.name }))
                          }}
                          className="hover:text-ink"
                        >
                          {tpl.name}
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            const updated = savedPresets.filter((p) => p.id !== tpl.id)
                            setSavedPresets(updated)
                            try {
                              localStorage.setItem(COMPOSE_PRESETS_KEY, JSON.stringify(updated))
                            } catch {
                              // ignore
                            }
                          }}
                          className="text-ink-faint hover:text-bad"
                        >
                          ×
                        </button>
                      </span>
                    ))}
                  </div>
                </div>
              )}
              <div>
                <label className="mb-1 block text-[11px] text-ink-muted" htmlFor="compose-filename">
                  {t('settings.filename')}
                </label>
                <input
                  id="compose-filename"
                  value={filename}
                  onChange={(event) => setFilename(event.target.value)}
                  placeholder={t('settings.filenamePlaceholder')}
                  className="h-8 w-full rounded-lg border border-line bg-app-surface-2 px-2.5 text-[12px] text-ink placeholder:text-ink-faint focus:border-line-strong focus:outline-none focus:ring-2 focus:ring-ink/10"
                />
              </div>

              <div>
                <span className="mb-1 block text-[11px] text-ink-muted">{t('settings.mode')}</span>
                <div className="grid grid-cols-2 gap-0.5 rounded-lg border border-line bg-app-surface-2 p-0.5">
                  {(['auto', 'transcode'] as const).map((key) => (
                    <button
                      key={key}
                      type="button"
                      onClick={() => setMode(key)}
                      className={cn(
                        'rounded-md px-2 py-1 text-[11.5px] transition-colors',
                        mode === key
                          ? 'bg-app-surface font-medium text-ink shadow-card'
                          : 'text-ink-muted hover:text-ink',
                      )}
                    >
                      {key === 'auto' ? t('settings.modeAuto') : t('settings.modeTranscode')}
                    </button>
                  ))}
                </div>
                <p className="mt-1.5 text-[10.5px] leading-4 text-ink-faint">
                  {multiCell ? t('settings.modeHintMulti') : t('settings.modeHint')}
                </p>
              </div>

              <div>
                <span className="mb-1 block text-[11px] text-ink-muted">{t('settings.quality')}</span>
                <div className="grid grid-cols-3 gap-0.5 rounded-lg border border-line bg-app-surface-2 p-0.5">
                  {(['fast', 'standard', 'high'] as const).map((key) => (
                    <button
                      key={key}
                      type="button"
                      onClick={() => setQuality(key)}
                      className={cn(
                        'rounded-md px-2 py-1 text-[11px] transition-colors',
                        quality === key
                          ? 'bg-app-surface font-medium text-ink shadow-card'
                          : 'text-ink-muted hover:text-ink',
                      )}
                    >
                      {t(`settings.quality_${key}`)}
                    </button>
                  ))}
                </div>
              </div>

              <div className="rounded-lg border border-line bg-app-surface-2/60 px-2.5 py-2">
                <div className="flex items-start justify-between gap-3">
                  <span className="min-w-0">
                    <span className="block text-[12px] text-ink">{t('watermark.title')}</span>
                    <span className="mt-0.5 block text-[10.5px] leading-4 text-ink-faint">
                      {t('watermark.hint')}
                    </span>
                  </span>
                  <Switch
                    checked={watermarkOn}
                    onCheckedChange={setWatermarkOn}
                    aria-label={t('watermark.title')}
                  />
                </div>

                {watermarkOn && (
                  <div className="mt-2.5 flex flex-col gap-2.5">
                    <div className="grid grid-cols-2 gap-0.5 rounded-lg border border-line bg-app-surface p-0.5">
                      {(['text', 'image'] as const).map((key) => (
                        <button
                          key={key}
                          type="button"
                          onClick={() => setWatermarkType(key)}
                          aria-pressed={watermarkType === key}
                          className={cn(
                            'rounded-md px-2 py-1 text-[11.5px] transition-colors',
                            watermarkType === key
                              ? 'bg-app-surface-2 font-medium text-ink'
                              : 'text-ink-muted hover:text-ink',
                          )}
                        >
                          {key === 'text' ? t('watermark.typeText') : t('watermark.typeImage')}
                        </button>
                      ))}
                    </div>

                    {watermarkType === 'text' ? (
                      <>
                        <input
                          value={watermarkText}
                          onChange={(event) => setWatermarkText(event.target.value)}
                          maxLength={60}
                          placeholder={t('watermark.textPlaceholder')}
                          aria-label={t('watermark.textPlaceholder')}
                          className="h-8 w-full rounded-lg border border-line bg-app-surface px-2.5 text-[12px] text-ink placeholder:text-ink-faint focus:border-line-strong focus:outline-none focus:ring-2 focus:ring-ink/10"
                        />

                        <div>
                          <div className="mb-1 flex items-center justify-between text-[10.5px] text-ink-muted">
                            <span>{t('watermark.font')}</span>
                            <button
                              type="button"
                              onClick={() => fontFileRef.current?.click()}
                              disabled={fontUploading}
                              className="flex items-center gap-1 text-info hover:underline disabled:opacity-60"
                            >
                              {fontUploading && <Loader2 className="h-3 w-3 animate-spin" />}
                              {t('watermark.fontImport')}
                            </button>
                          </div>
                          <Select value={watermarkFont} onValueChange={setWatermarkFont}>
                            <SelectTrigger
                              aria-label={t('watermark.font')}
                              className="h-8 px-2 text-[12px]"
                            >
                              <SelectValue />
                            </SelectTrigger>
                            <SelectContent>
                              {fontOptions.map((font) => (
                                <SelectItem
                                  key={font.id}
                                  value={font.id}
                                  disabled={!font.available}
                                  className="text-[12px]"
                                >
                                  {font.kind === 'custom'
                                    ? font.name || font.id
                                    : t(FONT_LABEL_KEYS[font.id] ?? 'watermark.fontHei')}
                                  {font.available ? '' : `（${t('watermark.fontUnavailable')}）`}
                                </SelectItem>
                              ))}
                            </SelectContent>
                          </Select>
                          <input
                            ref={fontFileRef}
                            type="file"
                            accept=".ttf,.otf,.woff,.woff2"
                            className="hidden"
                            onChange={(event) => void pickFontFile(event.target.files?.[0])}
                          />
                        </div>

                        <div className="flex items-end gap-3">
                          <div className="min-w-0 flex-1">
                            <span className="mb-1 block text-[10.5px] text-ink-muted">
                              {t('watermark.weight')}
                            </span>
                            <div className="grid grid-cols-2 gap-0.5 rounded-lg border border-line bg-app-surface p-0.5">
                              {(['regular', 'bold'] as VideoComposeWatermarkWeight[]).map((key) => (
                                <button
                                  key={key}
                                  type="button"
                                  onClick={() => setWatermarkWeight(key)}
                                  aria-pressed={watermarkWeight === key}
                                  className={cn(
                                    'rounded-md py-[3px] text-[11px] transition-colors',
                                    watermarkWeight === key
                                      ? 'bg-app-surface-2 font-medium text-ink'
                                      : 'text-ink-muted hover:text-ink',
                                  )}
                                >
                                  {key === 'regular'
                                    ? t('watermark.weightRegular')
                                    : t('watermark.weightBold')}
                                </button>
                              ))}
                            </div>
                          </div>
                          <div className="flex flex-none flex-col items-start gap-1">
                            <span className="text-[10.5px] text-ink-muted">
                              {t('watermark.stroke')}
                            </span>
                            <Switch
                              checked={watermarkStroke}
                              onCheckedChange={setWatermarkStroke}
                              aria-label={t('watermark.stroke')}
                            />
                          </div>
                        </div>

                        <div>
                          <div className="mb-1 flex items-center justify-between text-[10.5px] text-ink-muted">
                            <span>{t('watermark.color')}</span>
                            <span className="font-mono text-[10px] text-ink-faint">
                              {watermarkColor}
                            </span>
                          </div>
                          <div className="flex items-center gap-1.5">
                            {WATERMARK_COLORS.map((hex) => (
                              <button
                                key={hex}
                                type="button"
                                onClick={() => setWatermarkColor(hex)}
                                aria-label={`${t('watermark.color')} ${hex}`}
                                aria-pressed={watermarkColor.toLowerCase() === hex}
                                className={cn(
                                  'h-5 w-5 rounded-full border transition-shadow',
                                  watermarkColor.toLowerCase() === hex
                                    ? 'border-ink ring-2 ring-ink/25'
                                    : 'border-line hover:border-line-strong',
                                )}
                                style={{ background: hex }}
                              />
                            ))}
                            <label
                              title={t('watermark.color')}
                              className="flex h-5 w-5 cursor-pointer items-center justify-center overflow-hidden rounded-full border border-dashed border-line-strong text-ink-faint hover:border-ink hover:text-ink"
                            >
                              <input
                                type="color"
                                value={watermarkColor}
                                onChange={(event) => setWatermarkColor(event.target.value)}
                                aria-label={t('watermark.color')}
                                className="h-7 w-7 cursor-pointer border-0 bg-transparent p-0"
                              />
                            </label>
                          </div>
                        </div>

                        <div className="flex items-start gap-2">
                          <span className="flex h-9 w-9 flex-none items-center justify-center overflow-hidden rounded border border-line bg-app-surface">
                            {iconImage ? (
                              <img
                                src={videoComposeApi.watermarkImageUrl(iconImage.id)}
                                alt=""
                                className="h-full w-full object-contain"
                              />
                            ) : (
                              <ImagePlus className="h-3.5 w-3.5 text-ink-faint" />
                            )}
                          </span>
                          <div className="min-w-0 flex-1">
                            <div className="flex items-center gap-2">
                              <button
                                type="button"
                                onClick={() => iconFileRef.current?.click()}
                                disabled={watermarkUploading}
                                className="flex items-center gap-1 rounded border border-line bg-app-surface px-1.5 py-[3px] text-[10.5px] text-ink-muted hover:border-line-strong hover:text-ink disabled:opacity-60"
                              >
                                {watermarkUploading && <Loader2 className="h-3 w-3 animate-spin" />}
                                {iconImage ? t('watermark.iconChange') : t('watermark.iconPick')}
                              </button>
                              {iconImage && (
                                <>
                                  <button
                                    type="button"
                                    onClick={() => setIconImage(null)}
                                    className="text-[10.5px] text-ink-faint hover:text-bad"
                                  >
                                    {t('watermark.clear')}
                                  </button>
                                  <div className="ml-auto grid grid-cols-2 gap-0.5 rounded border border-line p-0.5">
                                    {(['left', 'top'] as VideoComposeWatermarkIconLayout[]).map(
                                      (key) => (
                                        <button
                                          key={key}
                                          type="button"
                                          onClick={() => setIconLayout(key)}
                                          aria-pressed={iconLayout === key}
                                          className={cn(
                                            'rounded-sm px-1.5 py-[1px] text-[10px] transition-colors',
                                            iconLayout === key
                                              ? 'bg-app-surface-2 font-medium text-ink'
                                              : 'text-ink-muted hover:text-ink',
                                          )}
                                        >
                                          {key === 'left'
                                            ? t('watermark.iconLeft')
                                            : t('watermark.iconTop')}
                                        </button>
                                      ),
                                    )}
                                  </div>
                                </>
                              )}
                            </div>
                            <p className="mt-1 text-[10px] leading-4 text-ink-faint">
                              {t('watermark.iconHint')}
                            </p>
                          </div>
                          <input
                            ref={iconFileRef}
                            type="file"
                            accept="image/*"
                            className="hidden"
                            onChange={(event) => void pickIconImage(event.target.files?.[0])}
                          />
                        </div>
                      </>
                    ) : (
                      <div className="flex items-start gap-2">
                        <span className="flex h-9 w-9 flex-none items-center justify-center overflow-hidden rounded border border-line bg-app-surface">
                          {watermarkImage ? (
                            <img
                              src={videoComposeApi.watermarkImageUrl(watermarkImage.id)}
                              alt=""
                              className="h-full w-full object-contain"
                            />
                          ) : (
                            <Layers className="h-3.5 w-3.5 text-ink-faint" />
                          )}
                        </span>
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-2">
                            <button
                              type="button"
                              onClick={() => watermarkFileRef.current?.click()}
                              disabled={watermarkUploading}
                              className="flex items-center gap-1 rounded border border-line bg-app-surface px-1.5 py-[3px] text-[10.5px] text-ink-muted hover:border-line-strong hover:text-ink disabled:opacity-60"
                            >
                              {watermarkUploading && <Loader2 className="h-3 w-3 animate-spin" />}
                              {watermarkImage ? t('watermark.change') : t('watermark.pick')}
                            </button>
                            {watermarkImage && (
                              <button
                                type="button"
                                onClick={() => setWatermarkImage(null)}
                                className="text-[10.5px] text-ink-faint hover:text-bad"
                              >
                                {t('watermark.clear')}
                              </button>
                            )}
                          </div>
                          <p className="mt-1 text-[10px] leading-4 text-ink-faint">
                            {t('watermark.imageHint')}
                          </p>
                        </div>
                        <input
                          ref={watermarkFileRef}
                          type="file"
                          accept="image/*"
                          className="hidden"
                          onChange={(event) => void pickWatermarkImage(event.target.files?.[0])}
                        />
                      </div>
                    )}

                    <div>
                      <div className="mb-1 flex items-center justify-between text-[10.5px] text-ink-muted">
                        <span>{t('watermark.position')}</span>
                        <span className="font-mono text-ink-faint">
                          {watermarkPosition.toUpperCase()}
                        </span>
                      </div>
                      <div className="grid grid-cols-3 gap-1">
                        {WATERMARK_POSITIONS.map((key) => (
                          <button
                            key={key}
                            type="button"
                            onClick={() => setWatermarkPosition(key)}
                            aria-label={`${t('watermark.position')} ${key}`}
                            aria-pressed={watermarkPosition === key}
                            className={cn(
                              'flex h-6 items-center justify-center rounded border transition-colors',
                              watermarkPosition === key
                                ? 'border-ink bg-ink'
                                : 'border-line bg-app-surface hover:border-line-strong',
                            )}
                          >
                            <span
                              className={cn(
                                'h-1.5 w-1.5 rounded-full',
                                watermarkPosition === key ? 'bg-app-surface' : 'bg-ink-faint/50',
                              )}
                            />
                          </button>
                        ))}
                      </div>
                    </div>

                    <label className="block">
                      <span className="flex items-center justify-between text-[10.5px] text-ink-muted">
                        <span>{t('watermark.size')}</span>
                        <b className="font-mono font-medium text-ink">{watermarkSize}%</b>
                      </span>
                      <input
                        type="range"
                        min={4}
                        max={18}
                        step={1}
                        value={watermarkSize}
                        onChange={(event) => setWatermarkSize(Number(event.target.value))}
                        className="mt-1 w-full accent-ink"
                      />
                    </label>

                    <label className="block">
                      <span className="flex items-center justify-between text-[10.5px] text-ink-muted">
                        <span>{t('watermark.opacity')}</span>
                        <b className="font-mono font-medium text-ink">{watermarkOpacity}%</b>
                      </span>
                      <input
                        type="range"
                        min={20}
                        max={100}
                        step={5}
                        value={watermarkOpacity}
                        onChange={(event) => setWatermarkOpacity(Number(event.target.value))}
                        className="mt-1 w-full accent-ink"
                      />
                    </label>

                    <div>
                      <span className="mb-1 block text-[10.5px] text-ink-muted">
                        {t('watermark.preview')}
                      </span>
                      <div
                        ref={watermarkPreviewRef}
                        className="relative aspect-video w-full overflow-hidden rounded-md bg-ink/85"
                      >
                        {watermarkSpec && watermarkPreviewBox.w > 0 && (
                          <WatermarkStamp
                            frame={{
                              left: 0,
                              top: 0,
                              width: watermarkPreviewBox.w,
                              height: watermarkPreviewBox.h,
                            }}
                            watermark={watermarkSpec}
                            aspect={watermarkAspect}
                          />
                        )}
                      </div>
                    </div>

                    {watermarkMissing && (
                      <p className="text-[10.5px] leading-4 text-bad">
                        {watermarkType === 'image'
                          ? t('watermark.missingImage')
                          : t('watermark.missingTextOrIcon')}
                      </p>
                    )}
                    <p className="rounded bg-warn-soft px-2 py-1 text-[10.5px] leading-4 text-warn">
                      {t('watermark.cost')}
                    </p>
                  </div>
                )}
              </div>

              <div className="rounded-lg border border-line bg-app-surface-2/60 px-2.5 py-2">
                <div className="flex items-center justify-between gap-2">
                  <span className="flex items-center gap-1.5 text-[11.5px] font-medium text-ink">
                    <Music className="h-3.5 w-3.5 text-ink-muted" />
                    {t('bgm.title')}
                  </span>
                  <Switch checked={bgmOn} onCheckedChange={setBgmOn} />
                </div>
                {bgmOn && (
                  <div className="mt-2.5 space-y-2 border-t border-line pt-2.5">
                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        onClick={() => bgmFileRef.current?.click()}
                        disabled={bgmUploading}
                        className="flex items-center gap-1 rounded border border-line bg-app-surface px-2 py-1 text-[11px] text-ink-secondary hover:border-line-strong hover:text-ink disabled:opacity-60"
                      >
                        {bgmUploading && <Loader2 className="h-3 w-3 animate-spin" />}
                        {bgmAudio ? t('bgm.change') : t('bgm.pick')}
                      </button>
                      <button
                        type="button"
                        onClick={() => setMusicPickerOpen(true)}
                        disabled={bgmUploading}
                        className="flex items-center gap-1 rounded border border-line bg-app-surface px-2 py-1 text-[11px] text-ink-secondary hover:border-line-strong hover:text-ink disabled:opacity-60"
                      >
                        <Music className="h-3 w-3" />
                        从音乐库选择
                      </button>
                      {bgmAudio && (
                        <span className="min-w-0 flex-1 truncate text-[11px] text-ink" title={bgmAudio.name}>
                          {bgmAudio.name}
                          {bgmAudio.duration > 0 ? ` (${formatDuration(bgmAudio.duration)})` : ''}
                        </span>
                      )}
                      {bgmAudio && (
                        <button
                          type="button"
                          onClick={() => setBgmAudio(null)}
                          className="text-[10.5px] text-ink-faint hover:text-bad"
                        >
                          {t('watermark.clear')}
                        </button>
                      )}
                      <input
                        ref={bgmFileRef}
                        type="file"
                        accept="audio/*"
                        className="hidden"
                        onChange={(e) => void pickBgmAudio(e.target.files?.[0])}
                      />
                    </div>
                    <div className="space-y-1">
                      <div className="flex items-center justify-between text-[10.5px] text-ink-muted">
                        <span>{t('bgm.origVolume')}</span>
                        <span className="font-mono">{Math.round(bgmOrigVolume * 100)}%</span>
                      </div>
                      <input
                        type="range"
                        min={0}
                        max={1.5}
                        step={0.05}
                        value={bgmOrigVolume}
                        onChange={(e) => setBgmOrigVolume(Number(e.target.value))}
                        className="w-full accent-info"
                      />
                    </div>
                    <div className="space-y-1">
                      <div className="flex items-center justify-between text-[10.5px] text-ink-muted">
                        <span>{t('bgm.bgmVolume')}</span>
                        <span className="font-mono">{Math.round(bgmVolume * 100)}%</span>
                      </div>
                      <input
                        type="range"
                        min={0}
                        max={1.5}
                        step={0.05}
                        value={bgmVolume}
                        onChange={(e) => setBgmVolume(Number(e.target.value))}
                        className="w-full accent-info"
                      />
                    </div>
                    <div className="flex items-center justify-between gap-2 text-[10.5px] text-ink-muted">
                      <label className="flex items-center gap-1.5">
                        <input
                          type="checkbox"
                          checked={bgmLoop}
                          onChange={(e) => setBgmLoop(e.target.checked)}
                          className="accent-info"
                        />
                        <span>{t('bgm.loop')}</span>
                      </label>
                      <div className="flex items-center gap-1">
                        <span>{t('bgm.fadeOut')}</span>
                        <Select
                          value={String(bgmFadeOut)}
                          onValueChange={(v) => setBgmFadeOut(Number(v))}
                        >
                          <SelectTrigger className="h-6 w-[62px] px-1.5 font-mono text-[10.5px]">
                            <SelectValue />
                          </SelectTrigger>
                          <SelectContent>
                            {[0, 0.5, 1, 1.5, 2, 3].map((s) => (
                              <SelectItem key={s} value={String(s)} className="font-mono text-[11px]">
                                {s}s
                              </SelectItem>
                            ))}
                          </SelectContent>
                        </Select>
                      </div>
                    </div>
                  </div>
                )}
              </div>

              <div>
                <span className="mb-1 block text-[11px] text-ink-muted">
                  {t('settings.orientation')}
                </span>
                <div className="grid grid-cols-2 gap-1">
                  <Button
                    type="button"
                    size="sm"
                    variant={orientation === 'landscape' ? 'default' : 'ghost'}
                    aria-pressed={orientation === 'landscape'}
                    onClick={() => setResolution(ORIENTATION_RESOLUTIONS.landscape)}
                    className="h-8 justify-center gap-1.5 px-2"
                  >
                    <Monitor className="h-3.5 w-3.5" />
                    {t('settings.orientationLandscape')}
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant={orientation === 'portrait' ? 'default' : 'ghost'}
                    aria-pressed={orientation === 'portrait'}
                    onClick={() => setResolution(ORIENTATION_RESOLUTIONS.portrait)}
                    className="h-8 justify-center gap-1.5 px-2"
                  >
                    <Smartphone className="h-3.5 w-3.5" />
                    {t('settings.orientationPortrait')}
                  </Button>
                </div>
                <p className="mt-1.5 text-[10.5px] leading-4 text-ink-faint">
                  {t('settings.orientationHint')}
                </p>
              </div>

              <div>
                <span className="mb-1 block text-[11px] text-ink-muted">
                  {t('settings.resolution')}
                </span>
                <Select value={resolution} onValueChange={setResolution}>
                  <SelectTrigger className="h-8 text-[12px]">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {RESOLUTIONS.map((value) => (
                      <SelectItem key={value} value={value}>
                        {resolutionLabel(value, t('settings.sourceResolution'), t('settings.autoResolution'))}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <p className="mt-1.5 text-[10.5px] leading-4 text-ink-faint">
                  {t('settings.autoResolutionHint')}
                </p>
              </div>

              <div>
                <span className="mb-1 block text-[11px] text-ink-muted">
                  {t('settings.fit')}
                </span>
                <Select
                  value={fit}
                  onValueChange={(value) => {
                    const next = value as VideoComposeFit
                    setFit(next)
                    // 模糊背景要画幅比素材「宽」才有可填的区域；自动/首段比例下前景正好满格，选了顺手切到 16:9
                    if (next === 'blur' && (resolution === 'auto' || resolution === 'source')) {
                      setResolution('1920x1080')
                    }
                  }}
                >
                  <SelectTrigger className="h-8 text-[12px]">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="contain">{t('settings.fitContain')}</SelectItem>
                    <SelectItem value="cover">{t('settings.fitCover')}</SelectItem>
                    <SelectItem value="blur">{t('settings.fitBlur')}</SelectItem>
                  </SelectContent>
                </Select>
                <p className="mt-1.5 text-[10.5px] leading-4 text-ink-faint">
                  {t('settings.fitHint')}
                </p>
              </div>

              <div>
                <span className="mb-1 block text-[11px] text-ink-muted">{t('settings.fps')}</span>
                <Select value={fps} onValueChange={setFps}>
                  <SelectTrigger className="h-8 text-[12px]">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {FRAME_RATES.map((value) => (
                      <SelectItem key={value} value={value}>
                        {value === 'source' ? t('settings.sourceFps') : `${value} fps`}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>

              {!hasMultiScreen && (
                <div>
                  <span className="mb-1 block text-[11px] text-ink-muted">
                    {t('settings.transition')}
                  </span>
                  <div className="flex items-center gap-1.5">
                    <Select
                      value={transition}
                      onValueChange={(v) => setTransition(v as VideoComposeTransition)}
                    >
                      <SelectTrigger className="h-8 flex-1 text-[12px]">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="none">{t('settings.transitionNone')}</SelectItem>
                        <SelectItem value="dissolve">{t('settings.transitionDissolve')}</SelectItem>
                        <SelectItem value="fade">{t('settings.transitionFade')}</SelectItem>
                      </SelectContent>
                    </Select>
                    {transition !== 'none' && (
                      <Select
                        value={String(transitionDuration)}
                        onValueChange={(v) => setTransitionDuration(Number(v))}
                      >
                        <SelectTrigger className="h-8 w-[76px] text-[12px]">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          {[0.3, 0.5, 1.0, 1.5].map((sec) => (
                            <SelectItem key={sec} value={String(sec)}>
                              {sec}s
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    )}
                  </div>
                </div>
              )}

              <div>
                <span className="mb-1 block text-[11px] text-ink-muted">
                  {t('settings.cellOrder')}
                </span>
                <Select
                  value={cellOrder}
                  onValueChange={(value) => setCellOrder(value as VideoComposeCellOrder)}
                >
                  <SelectTrigger className="h-8 text-[12px]">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="together">{t('settings.cellOrderTogether')}</SelectItem>
                    <SelectItem value="sequence">{t('settings.cellOrderSequence')}</SelectItem>
                  </SelectContent>
                </Select>
                <p className="mt-1.5 text-[10.5px] leading-4 text-ink-faint">
                  {t('settings.cellOrderHint')}
                </p>
              </div>

              <div className={cn(cellOrder === 'sequence' && 'opacity-45')}>
                <span className="mb-1 block text-[11px] text-ink-muted">
                  {t('settings.groupAlign')}
                </span>
                <Select
                  value={groupAlign}
                  onValueChange={(value) => setGroupAlign(value as VideoComposeGroupAlign)}
                  disabled={cellOrder === 'sequence'}
                >
                  <SelectTrigger className="h-8 text-[12px]">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="pad">{t('settings.groupAlignPad')}</SelectItem>
                    <SelectItem value="loop">{t('settings.groupAlignLoop')}</SelectItem>
                  </SelectContent>
                </Select>
                <p className="mt-1.5 text-[10.5px] leading-4 text-ink-faint">
                  {cellOrder === 'sequence'
                    ? t('settings.groupAlignSequenceHint')
                    : t('settings.groupAlignHint')}
                </p>
              </div>

              <div>
                <span className="mb-1 block text-[11px] text-ink-muted">
                  {t('settings.audioMix')}
                </span>
                <Select value={audioMix} onValueChange={(value) => setAudioMix(value as VideoComposeAudioMix)}>
                  <SelectTrigger className="h-8 text-[12px]">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="first">{t('settings.audioFirst')}</SelectItem>
                    <SelectItem value="mix">{t('settings.audioMixAll')}</SelectItem>
                    <SelectItem value="mute">{t('settings.audioMute')}</SelectItem>
                  </SelectContent>
                </Select>
              </div>

              <div className="flex items-start justify-between gap-3">
                <span className="min-w-0">
                  <span className="block text-[12px] text-ink">{t('settings.normalize')}</span>
                  <span className="mt-0.5 block text-[10.5px] leading-4 text-ink-faint">
                    {muted ? t('settings.normalizeMuted') : t('settings.normalizeHint')}
                  </span>
                </span>
                <Switch
                  checked={normalize && !muted}
                  onCheckedChange={setNormalize}
                  disabled={muted}
                  aria-label={t('settings.normalize')}
                />
              </div>

              <div>
                <span className="mb-1 block text-[11px] text-ink-muted">
                  {t('settings.outDir')}
                </span>
                <div className="flex items-center gap-1.5 rounded-lg border border-line bg-app-surface-2 px-2 py-1">
                  <FolderOpen className="h-3.5 w-3.5 flex-none text-ink-faint" />
                  <code
                    className="min-w-0 flex-1 truncate font-mono text-[10.5px] text-ink-secondary"
                    title={outputDir}
                  >
                    {outputDir || '—'}
                  </code>
                  <button
                    type="button"
                    className="flex-none text-[11px] text-info hover:underline"
                    onClick={() => setDirOpen(true)}
                  >
                    {t('settings.change')}
                  </button>
                  <button
                    type="button"
                    className="flex-none text-[11px] text-info hover:underline"
                    onClick={() => reveal({ dir: outputDir })}
                  >
                    {t('settings.open')}
                  </button>
                </div>
                <p className="mt-1.5 text-[10.5px] leading-4 text-ink-faint">
                  {t('settings.dirHint')}
                </p>
              </div>
            </div>
            <div className="flex-none border-t border-line bg-app-surface px-3.5 py-3">
              <div className="rounded-lg border border-line bg-app-surface-2 px-2.5 py-2">
                <div className="flex items-center justify-between py-0.5 text-[11.5px]">
                  <span className="text-ink-muted">{t('settings.summaryLayout')}</span>
                  <b className="font-medium text-ink" title={t(`layout.${displayLayout}`)}>
                    {t(`layout.${displayLayout}`)}
                    {multiCell && (
                      <span className="ml-1 font-normal text-ink-faint">
                        {t('settings.layoutScreens', { count: screens.length })}
                      </span>
                    )}
                  </b>
                </div>
                <div className="flex items-center justify-between py-0.5 text-[11.5px]">
                  <span className="text-ink-muted">{t('settings.summaryClips')}</span>
                  <b className="font-medium text-ink">
                    {t('settings.clipsValue', { count: clips.length })}
                  </b>
                </div>
                <div className="flex items-center justify-between py-0.5 text-[11.5px]">
                  <span className="text-ink-muted">{t('settings.summaryDuration')}</span>
                  <b className="font-mono font-medium text-ink">{formatDuration(totalDuration)}</b>
                </div>
                <div className="flex items-center justify-between py-0.5 text-[11.5px]">
                  <span className="text-ink-muted">{t('settings.summarySpec')}</span>
                  <b className="truncate pl-2 font-medium text-ink" title={specText}>
                    {specText}
                  </b>
                </div>
              </div>

              <div>
                <Button
                  className="h-9 w-full gap-1.5 text-[12.5px]"
                  disabled={clips.length === 0 || invalid || busy || watermarkMissing}
                  onClick={startCompose}
                >
                  {startMutation.isPending || busy ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Play className="h-3.5 w-3.5" />
                  )}
                  {startMutation.isPending ? t('settings.starting') : t('settings.start')}
                </Button>
                {clips.length === 0 ? (
                  <p className="mt-1.5 text-[10.5px] leading-4 text-ink-faint">
                    {t('settings.needClips')}
                  </p>
                ) : invalid ? (
                  <p className="mt-1.5 text-[10.5px] leading-4 text-bad">
                    {t('settings.invalidClips')}
                  </p>
                ) : null}
              </div>
            </div>
          </aside>
        </div>
      ) : (
        <div className="mt-3 flex min-h-0 flex-1 flex-col">
          <ComposeLibrary
            tasks={tasks}
            loading={tasksQuery.isLoading}
            failed={tasksQuery.isError}
            highlightId={highlightId}
            onRetryLoad={() => void tasksQuery.refetch()}
            onRetryTask={retryTask}
            onCancelTask={(task) => cancelMutation.mutate(task.id)}
            onDeleteTask={(task) => deleteMutation.mutateAsync(task.id)}
            onRevealTask={(task) => reveal({ task_id: task.id })}
            onGoStudio={() => setView('studio')}
            onGoPublish={onGoPublish}
          />
        </div>
      )}

      <input
        ref={clipImageFileRef}
        type="file"
        accept="image/*"
        className="hidden"
        onChange={(e) => void pickClipImage(e.target.files?.[0])}
      />
      <ImportFolderDialog open={importOpen} onOpenChange={setImportOpen} onImported={addImported} />
      <OutputDirDialog
        open={dirOpen}
        value={outputDir}
        defaultDir={settingsQuery.data?.default_output_dir ?? ''}
        onOpenChange={setDirOpen}
        onApply={applyOutputDir}
      />

      <Dialog open={clearOpen} onOpenChange={setClearOpen}>
        <DialogContent className="max-w-[420px]">
          <DialogHeader>
            <DialogTitle>{t('confirmClear.title')}</DialogTitle>
            <DialogDescription>
              {t('confirmClear.desc', { count: clips.length })}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" size="sm" onClick={() => setClearOpen(false)}>
              {t('confirmClear.cancel')}
            </Button>
            <Button
              variant="destructive"
              size="sm"
              onClick={() => {
                setClips([])
                setTrims({})
                setMerged({})
                setScreenLayouts({})
                setClearOpen(false)
              }}
            >
              {t('confirmClear.ok')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <ClipPreviewDialog
        clip={preview}
        onClose={() => setPreview(null)}
        watermark={watermarkSpec}
        watermarkAspect={watermarkAspect}
      />

      <Dialog open={musicPickerOpen} onOpenChange={setMusicPickerOpen}>
        <DialogContent className="flex max-h-[80vh] max-w-[540px] flex-col">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2 text-[14px]">
              <Music className="h-4 w-4 text-ink-secondary" />
              从音乐库选择背景音乐
            </DialogTitle>
            <DialogDescription className="text-[11.5px]">
              直接选用本地音乐库已下载的歌曲作为背景音乐，无需手动导出再上传。
            </DialogDescription>
          </DialogHeader>
          <input
            value={musicSearch}
            onChange={(e) => setMusicSearch(e.target.value)}
            placeholder="搜索歌名、歌手或专辑…"
            className="h-8 w-full rounded-lg border border-line bg-app-surface-2 px-3 text-[12px] text-ink outline-none focus:border-line-strong focus:bg-app-surface"
          />
          <div className="min-h-0 flex-1 space-y-1 overflow-y-auto pr-1">
            {musicLibraryQuery.isPending ? (
              <div className="flex items-center justify-center gap-2 py-8 text-[12px] text-ink-muted">
                <Loader2 className="h-4 w-4 animate-spin" />
                正在读取音乐库…
              </div>
            ) : musicTracks.length === 0 ? (
              <p className="rounded-lg border border-dashed border-line py-8 text-center text-[11.5px] text-ink-muted">
                没有找到可用的曲库音乐，可先前往「音乐内容」下载歌曲。
              </p>
            ) : (
              musicTracks.map((track) => (
                <button
                  key={track.path}
                  type="button"
                  disabled={bgmUploading}
                  onClick={() => void pickMusicLibraryTrack(track)}
                  className="flex w-full items-center gap-2.5 rounded-lg border border-line bg-app-surface-2 px-3 py-2 text-left transition-colors hover:border-line-strong hover:bg-app-surface disabled:opacity-50"
                >
                  <Music className="h-3.5 w-3.5 flex-none text-ink-muted" />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-[12px] font-medium text-ink">
                      {track.title}
                    </span>
                    <span className="block truncate text-[10.5px] text-ink-muted">
                      {[track.artist, track.album, track.quality].filter(Boolean).join(' · ')}
                    </span>
                  </span>
                  {track.duration > 0 && (
                    <span className="flex-none font-mono text-[10.5px] text-ink-faint">
                      {formatDuration(track.duration)}
                    </span>
                  )}
                </button>
              ))
            )}
          </div>
          <DialogFooter>
            <Button variant="outline" size="sm" onClick={() => setMusicPickerOpen(false)}>
              关闭
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
