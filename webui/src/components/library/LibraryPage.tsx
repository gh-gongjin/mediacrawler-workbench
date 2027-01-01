import { useEffect, useMemo, useState, type ComponentType } from 'react'
import { useTranslation } from 'react-i18next'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import {
  AlertCircle,
  Archive,
  BookOpen,
  CheckSquare,
  ChevronDown,
  Clapperboard,
  Download,
  FileText,
  Film,
  FolderOpen,
  FolderPlus,
  Globe,
  HardDrive,
  Images,
  LayoutGrid,
  List,
  Loader2,
  Music2,
  Play,
  Plug,
  Plus,
  Radio,
  RefreshCw,
  Search,
  Sparkles,
  Star,
  Tag,
  Trash2,
  Type,
  X,
} from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { DatePicker } from '@/components/ui/date-picker'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { useDebouncedValue } from '@/hooks/useCrawler'
import { useLibraryActions, useMaterials } from '@/hooks/useLibrary'
import { summaryItemOf, useSummaryLookup } from '@/hooks/useSummary'
import {
  audioExtractApi,
  contentFavoriteApi,
  creatorApi,
  ebooksApi,
  libraryApi,
  summaryApi,
  textExtractApi,
  videoComposeApi,
} from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { formatNumber } from '@/lib/format'
import { cn } from '@/lib/utils'
import { useInspectorStore } from '@/store/inspectorStore'
import { useMusicPlayerStore } from '@/store/musicPlayerStore'
import { usePublishStore } from '@/store/publishStore'
import type { Material, MaterialQuery, MaterialSort } from '@/types/library'
import { MaterialCard, MaterialDetailPanel, MaterialRow } from './MaterialViews'
import { DuplicatesDialog, LocalImportDialog, RecreateDialog } from './LibraryExtensionDialogs'
import { McpConfigDialog, SemanticSearchDialog } from './SemanticAndMcpDialogs'
import { semanticApi, triggerBlobDownload } from '@/lib/semanticMcpApi'
import { WatermarkDrawer } from '@/components/download/WatermarkDrawer'
import { SearchableSelect } from '@/components/ui/searchable-select'
import type { WatermarkTarget } from '@/types/download'
import type { EbookItem } from '@/types/ebook'
import { EbookReaderModal } from '@/components/ebooks/EbookReaderModal'

const PAGE_SIZE = 48

type RangeKey = 'all' | 'today' | '7d' | '30d' | '90d' | '180d' | 'year' | 'custom'
type ViewMode = 'grid' | 'list'

const TYPE_SEGMENTS = [
  { value: 'all', icon: Images },
  { value: 'video', icon: Play },
  { value: 'gallery', icon: Images },
  { value: 'article', icon: FileText },
  { value: 'audio', icon: Music2 },
] as const

const SOURCE_ICON: Record<string, ComponentType<{ className?: string }>> = {
  social: Play,
  video: Film,
  web: Globe,
  music: Music2,
  live: Radio,
  compose: Clapperboard,
  ebooks: BookOpen,
}

interface TreeNodeProps {
  active: boolean
  count?: number
  icon?: ComponentType<{ className?: string }>
  label: string
  onClick: () => void
  indent?: boolean
}

function TreeNode({ active, count, icon: Icon, label, onClick, indent }: TreeNodeProps) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-current={active ? 'true' : undefined}
      className={cn(
        'flex w-full items-center gap-2 rounded-lg py-1.5 pl-2 pr-2 text-left text-[12.5px] transition-colors',
        indent ? 'pl-6' : null,
        active
          ? 'bg-info-soft font-medium text-info'
          : 'text-ink-secondary hover:bg-app-surface-2 hover:text-ink',
      )}
    >
      {Icon && <Icon className="h-3.5 w-3.5 shrink-0" />}
      <span className="truncate">{label}</span>
      {count !== undefined && (
        <span className="num ml-auto shrink-0 text-[11px] text-ink-faint">{formatNumber(count)}</span>
      )}
    </button>
  )
}

interface TreeGroupProps {
  title: string
  icon: ComponentType<{ className?: string }>
  collapsed: boolean
  onToggle: () => void
  children: React.ReactNode
}

function TreeGroup({ title, icon: Icon, collapsed, onToggle, children }: TreeGroupProps) {
  return (
    <div className="px-1.5 py-0.5">
      <button
        type="button"
        onClick={onToggle}
        className="flex w-full items-center gap-1.5 rounded-lg px-2 py-1.5 text-[12px] font-medium text-ink-secondary transition-colors hover:bg-app-surface-2 hover:text-ink"
      >
        <ChevronDown
          className={cn('h-3.5 w-3.5 shrink-0 transition-transform', collapsed && '-rotate-90')}
        />
        <Icon className="h-3.5 w-3.5 shrink-0" />
        <span className="truncate">{title}</span>
      </button>
      {!collapsed && <div className="mt-0.5 space-y-0.5">{children}</div>}
    </div>
  )
}

function EmptyState({
  icon: Icon,
  title,
  description,
  action,
  onAction,
}: {
  icon: ComponentType<{ className?: string }>
  title: string
  description: string
  action?: string
  onAction?: () => void
}) {
  return (
    <div className="flex min-h-[240px] flex-col items-center justify-center px-6 py-12 text-center">
      <div className="flex h-10 w-10 items-center justify-center rounded-full border border-line bg-app-surface-2 text-ink-muted">
        <Icon className="h-4 w-4" />
      </div>
      <h3 className="mt-3 text-[13.5px] font-medium text-ink">{title}</h3>
      <p className="mt-1 max-w-sm text-[12px] leading-5 text-ink-muted">{description}</p>
      {action && onAction && (
        <Button variant="outline" size="sm" className="mt-4" onClick={onAction}>
          {action}
        </Button>
      )}
    </div>
  )
}

export function LibraryPage({
  focusTarget,
  onConsumeFocusTarget,
  onGoPublish,
  onGoVoices,
}: {
  focusTarget?: string | null
  onConsumeFocusTarget?: () => void
  onGoPublish?: () => void
  onGoVoices?: () => void
} = {}) {
  const { t, i18n } = useTranslation('library')
  const { t: tc } = useTranslation('common')
  const locale = i18n.language
  const queryClient = useQueryClient()
  const handoffTo = usePublishStore((state) => state.handoffTo)

  const [source, setSource] = useState('all')
  const [platform, setPlatform] = useState('all')
  const [type, setType] = useState('all')
  const [author, setAuthor] = useState('all')
  const [batch, setBatch] = useState('all')
  const [local, setLocal] = useState('all')
  const [favoritedFilter, setFavoritedFilter] = useState<'all' | 'yes'>('all')
  const [hiddenFilter, setHiddenFilter] = useState<'hide' | 'show'>('hide')
  const [brokenOnly, setBrokenOnly] = useState(false)
  const [durationFilter, setDurationFilter] = useState<'all' | 'short' | 'medium' | 'long'>('all')
  const [sizeFilter, setSizeFilter] = useState<'all' | 'small' | 'medium' | 'large'>('all')
  const [collectionFilter, setCollectionFilter] = useState<string>('all')
  const [tagFilter, setTagFilter] = useState<string>('all')
  const [dupOpen, setDupOpen] = useState(false)
  const [importOpen, setImportOpen] = useState(false)
  const [recreateTarget, setRecreateTarget] = useState<{ id: string; title: string } | null>(null)
  const [newColName, setNewColName] = useState('')
  const [creatingCol, setCreatingCol] = useState(false)
  const [range, setRange] = useState<RangeKey>('all')
  const [customFrom, setCustomFrom] = useState('')
  const [customTo, setCustomTo] = useState('')
  const [sort, setSort] = useState<MaterialSort>('time')
  const [search, setSearch] = useState('')
  const debouncedSearch = useDebouncedValue(search, 300)
  const [page, setPage] = useState(1)
  const [view, setView] = useState<ViewMode>('grid')
  const [selectMode, setSelectMode] = useState(false)
  const [picked, setPicked] = useState<Record<string, Material>>({})
  const [detail, setDetail] = useState<Material | null>(null)
  const [refreshingCover, setRefreshingCover] = useState(false)
  const [collapsed, setCollapsed] = useState<string[]>([])
  const [failedCovers, setFailedCovers] = useState<string[]>([])
  const [deleteTarget, setDeleteTarget] = useState<string[] | null>(null)
  const [batchToolBusy, setBatchToolBusy] = useState<'' | 'audio' | 'text' | 'summary'>('')
  const [watermarkTarget, setWatermarkTarget] = useState<WatermarkTarget | null>(null)
  const [watermarkOpen, setWatermarkOpen] = useState(false)
  const selectByItemId = useInspectorStore((s) => s.selectByItemId)
  const selectByNoteId = useInspectorStore((s) => s.selectByNoteId)
  const [readingEbook, setReadingEbook] = useState<EbookItem | null>(null)
  const [semanticOpen, setSemanticOpen] = useState(false)
  const [mcpOpen, setMcpOpen] = useState(false)

  const openMaterialDetail = (item: Material) => {
    setDetail(item)
    if (item.ref?.kind === 'download' && item.ref.id) {
      selectByItemId(item.ref.id)
    } else if (item.ref?.kind === 'note' && item.ref.id) {
      selectByNoteId(item.ref.id)
    }
  }

  const { since, until } = useMemo(() => {
    // 今天/今年锚定本地零点，滚动档按窗口；自定义按起止日期（本地时区全天）
    const localMidnight = (value: string) => {
      const [y, m, d] = value.split('-').map(Number)
      return new Date(y, (m ?? 1) - 1, d ?? 1).toISOString()
    }
    if (range === 'custom') {
      return {
        since: customFrom ? localMidnight(customFrom) : undefined,
        until: customTo
          ? new Date(new Date(customTo + 'T00:00:00').getTime() + 86400000 - 1).toISOString()
          : undefined,
      }
    }
    if (range === 'today') {
      const start = new Date()
      start.setHours(0, 0, 0, 0)
      return { since: start.toISOString(), until: undefined }
    }
    if (range === 'year') {
      const start = new Date(new Date().getFullYear(), 0, 1)
      return { since: start.toISOString(), until: undefined }
    }
    const days: Partial<Record<RangeKey, number>> = { '7d': 7, '30d': 30, '90d': 90, '180d': 180 }
    const span = days[range]
    if (span) return { since: new Date(Date.now() - span * 86400000).toISOString(), until: undefined }
    return { since: undefined, until: undefined }
  }, [range, customFrom, customTo])

  const durationBounds = useMemo(() => {
    if (durationFilter === 'short') return { max_duration: 60 }
    if (durationFilter === 'medium') return { min_duration: 60, max_duration: 300 }
    if (durationFilter === 'long') return { min_duration: 300 }
    return {}
  }, [durationFilter])

  const sizeBounds = useMemo(() => {
    const MB = 1024 * 1024
    if (sizeFilter === 'small') return { max_size: 10 * MB }
    if (sizeFilter === 'medium') return { min_size: 10 * MB, max_size: 100 * MB }
    if (sizeFilter === 'large') return { min_size: 100 * MB }
    return {}
  }, [sizeFilter])

  const params = useMemo<MaterialQuery>(
    () => ({
      source,
      platform,
      type,
      local,
      favorited: favoritedFilter,
      hidden: hiddenFilter,
      broken: brokenOnly ? 'yes' : 'all',
      ...durationBounds,
      ...sizeBounds,
      collection: collectionFilter,
      tag: tagFilter,
      batch,
      author,
      q: debouncedSearch.trim() || undefined,
      since,
      until,
      sort,
      page,
      page_size: PAGE_SIZE,
    }),
    [
      source,
      platform,
      type,
      local,
      favoritedFilter,
      hiddenFilter,
      brokenOnly,
      durationBounds,
      sizeBounds,
      collectionFilter,
      tagFilter,
      batch,
      author,
      debouncedSearch,
      since,
      until,
      sort,
      page,
    ],
  )

  const query = useMaterials(params)
  const data = query.data
  const rawItems = useMemo(() => data?.items ?? [], [data])

  const collectionsQuery = useQuery({
    queryKey: ['libraryCollections'],
    queryFn: async () => (await libraryApi.collections()).data,
    staleTime: 30_000,
  })
  const collections = collectionsQuery.data?.collections ?? []

  useEffect(() => {
    if (!focusTarget) return
    let cancelled = false
    const resolveAndOpen = async () => {
      const target = focusTarget.trim()
      if (!target) {
        onConsumeFocusTarget?.()
        return
      }
      if (target.startsWith('run:')) {
        const runId = target.slice(4)
        const inPage = rawItems.find((it) => it.batch_id === runId)
        if (inPage) {
          openMaterialDetail(inPage)
          onConsumeFocusTarget?.()
          return
        }
        try {
          const { data: res } = await libraryApi.getItems({
            source: 'all',
            platform: 'all',
            type: 'all',
            local: 'all',
            favorited: 'all',
            batch: runId,
            author: 'all',
            page: 1,
            page_size: 20,
          })
          if (!cancelled && res.items && res.items.length > 0) {
            openMaterialDetail(res.items[0])
          }
        } catch {
          // ignore
        } finally {
          if (!cancelled) onConsumeFocusTarget?.()
        }
        return
      }

      if (target.startsWith('local:')) {
        const localPath = target.slice('local:'.length)
        try {
          const { data: res } = await libraryApi.getItems({
            source: 'all',
            platform: 'all',
            type: 'all',
            local: 'all',
            favorited: 'all',
            hidden: 'all',
            batch: 'all',
            author: 'all',
            path: localPath,
            page: 1,
            page_size: 20,
          })
          if (!cancelled && res.items && res.items.length > 0) {
            openMaterialDetail(res.items[0])
          } else if (!cancelled) {
            toast.error(t('toast.materialNotFound'))
          }
        } catch {
          // ignore
        } finally {
          if (!cancelled) onConsumeFocusTarget?.()
        }
        return
      }

      const tailId = target.includes(':') ? target.split(':').pop() : target
      const inPage = rawItems.find(
        (it) => it.id === target || (tailId && it.ref?.id === tailId),
      )
      if (inPage) {
        openMaterialDetail(inPage)
        onConsumeFocusTarget?.()
        return
      }

      // 带来源前缀的目标（如 music:）直接按来源拉取，避免素材量大时目标
      // 落在前 200 条之外导致定位失败。
      const sourcePrefix = /^(social|video|web|music|live|ebooks):/.exec(target)?.[1] ?? 'all'
      try {
        const { data: res } = await libraryApi.getItems({
          source: sourcePrefix,
          platform: 'all',
          type: 'all',
          local: 'all',
          favorited: 'all',
          batch: 'all',
          author: 'all',
          page: 1,
          page_size: 200,
        })
        if (!cancelled && res.items) {
          const matched = res.items.find(
            (it) => it.id === target || (tailId && it.ref?.id === tailId),
          )
          if (matched) {
            openMaterialDetail(matched)
          }
        }
      } catch {
        // ignore
      } finally {
        if (!cancelled) onConsumeFocusTarget?.()
      }
    }
    void resolveAndOpen()
    return () => {
      cancelled = true
    }
  }, [focusTarget, rawItems])
  const facets = data?.facets
  const summary = data?.summary

  const favoritesQuery = useQuery({
    queryKey: ['contentFavorites'],
    queryFn: async () => {
      const { data: response } = await contentFavoriteApi.list()
      return response.favorites
    },
    staleTime: 15000,
  })
  const favoriteKeys = useMemo(
    () =>
      new Set(
        (favoritesQuery.data ?? []).map((item) => `${item.platform}:${item.note_id}`),
      ),
    [favoritesQuery.data],
  )
  const favoriteNoteIds = useMemo(
    () => new Set((favoritesQuery.data ?? []).map((item) => item.note_id)),
    [favoritesQuery.data],
  )

  const items = rawItems
  const total = data?.total ?? 0
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE))

  const summaryRefs = useMemo(
    () =>
      items
        .filter((item) => item.type === 'video' && item.local && item.local_path)
        .map((item) => item.local_path),
    [items],
  )
  const summaryLookup = useSummaryLookup(summaryRefs)

  const creatorFavQuery = useQuery({
    queryKey: ['creatorFavorites', 'all'],
    queryFn: async () => {
      const { data: response } = await creatorApi.listFavorites()
      return response.favorites
    },
    staleTime: 30000,
  })
  const followedCreators = useMemo(
    () =>
      new Set(
        (creatorFavQuery.data ?? []).map((item) => `${item.platform}:${item.creator_id}`),
      ),
    [creatorFavQuery.data],
  )
  const [resolvedCreators, setResolvedCreators] = useState<Record<string, string>>({})
  const [creatorBusy, setCreatorBusy] = useState(false)

  useEffect(() => {
    setPage(1)
  }, [source, platform, type, local, favoritedFilter, batch, author, debouncedSearch, range, customFrom, customTo])

  // 创作者只对自媒体有效、分组只对视频站/网页有效，切走来源时把对应下拉复位
  useEffect(() => {
    if (source === 'video' || source === 'web') setAuthor('all')
    if (source === 'social') setBatch('all')
    if (source === 'compose') {
      setAuthor('all')
      setBatch('all')
    }
  }, [source])

  useEffect(() => {
    if (page > totalPages) setPage(totalPages)
  }, [page, totalPages])

  useEffect(() => {
    if (items.length === 0) return
    setPicked((prev) => {
      let changed = false
      const map = { ...prev }
      for (const item of items) {
        if (map[item.id]) {
          map[item.id] = item
          changed = true
        }
      }
      return changed ? map : prev
    })
  }, [items])

  const pickedList = useMemo(() => Object.values(picked), [picked])
  const pickedIds = useMemo(() => pickedList.map((item) => item.id), [pickedList])
  const pickedLocal = useMemo(() => pickedList.filter((item) => item.local), [pickedList])
  const pickedMissing = useMemo(() => pickedList.filter((item) => !item.local), [pickedList])
  const allPagePicked = useMemo(
    () => items.length > 0 && items.every((item) => Boolean(picked[item.id])),
    [items, picked],
  )

  const toggleSelectAllPage = () => {
    setPicked((prev) => {
      const map = { ...prev }
      if (allPagePicked) {
        for (const item of items) delete map[item.id]
      } else {
        for (const item of items) map[item.id] = item
      }
      return map
    })
  }

  const runBatchTool = async (kind: 'audio' | 'text' | 'summary') => {
    if (batchToolBusy) return
    const candidates = pickedLocal.filter((item) => {
      if (!item.local_path) return false
      if (kind === 'text') return item.type === 'video' || item.type === 'audio'
      return item.type === 'video'
    })
    if (candidates.length === 0) {
      toast.info('所选本地素材中没有可处理的音视频条目')
      return
    }
    setBatchToolBusy(kind)
    let ok = 0
    let failed = 0
    try {
      for (const item of candidates) {
        try {
          if (kind === 'audio') {
            await audioExtractApi.start({
              source_kind: 'material',
              source_ref: item.local_path,
              format: 'mp3',
            })
          } else if (kind === 'text') {
            await textExtractApi.start({
              source_kind: 'material',
              source_ref: item.local_path,
            })
          } else {
            await summaryApi.generate(item.local_path, false, item.title)
          }
          ok += 1
        } catch {
          failed += 1
        }
      }
      if (kind === 'audio') void queryClient.invalidateQueries({ queryKey: ['audioExtract'] })
      if (kind === 'text') void queryClient.invalidateQueries({ queryKey: ['textExtract'] })
      if (kind === 'summary') void queryClient.invalidateQueries({ queryKey: ['summary'] })
      const label =
        kind === 'audio' ? '提取音频' : kind === 'text' ? '提取文字' : 'AI 摘要'
      if (ok > 0) {
        toast.success(
          failed > 0
            ? `已提交 ${ok} 条「${label}」任务（${failed} 条失败）`
            : `已批量提交 ${ok} 条「${label}」任务`,
        )
      } else {
        toast.error(`批量${label}提交失败`)
      }
    } finally {
      setBatchToolBusy('')
    }
  }

  const { reveal, remove, queue } = useLibraryActions()

  const togglePick = (material: Material, next: boolean) => {
    setPicked((prev) => {
      const map = { ...prev }
      if (next) map[material.id] = material
      else delete map[material.id]
      return map
    })
  }

  const toggleGroup = (key: string) => {
    setCollapsed((prev) =>
      prev.includes(key) ? prev.filter((item) => item !== key) : [...prev, key],
    )
  }

  const resetFilters = () => {
    setSource('all')
    setPlatform('all')
    setType('all')
    setAuthor('all')
    setBatch('all')
    setLocal('all')
    setFavoritedFilter('all')
    setHiddenFilter('hide')
    setBrokenOnly(false)
    setDurationFilter('all')
    setSizeFilter('all')
    setCollectionFilter('all')
    setTagFilter('all')
    setRange('all')
    setSearch('')
    setPage(1)
  }

  const hasFilters =
    source !== 'all' ||
    platform !== 'all' ||
    type !== 'all' ||
    local !== 'all' ||
    favoritedFilter !== 'all' ||
    hiddenFilter !== 'hide' ||
    brokenOnly ||
    durationFilter !== 'all' ||
    sizeFilter !== 'all' ||
    collectionFilter !== 'all' ||
    tagFilter !== 'all' ||
    author !== 'all' ||
    batch !== 'all' ||
    range !== 'all' ||
    debouncedSearch.trim() !== ''

  const favoriteTargetOf = (material: Material): { platform: string; noteId: string } | null => {
    if (material.ref?.kind === 'note' && material.ref.id) {
      return {
        platform: material.ref.platform || material.platform,
        noteId: material.ref.id,
      }
    }
    if (material.ref?.kind === 'download') {
      const jobId = material.ref.job_id || material.ref.id
      if (jobId) {
        return {
          platform: material.platform || material.source || 'video',
          noteId: jobId,
        }
      }
    }
    return null
  }

  const pickedFavoritable = pickedList.filter((item) => favoriteTargetOf(item) !== null)

  const isMaterialFavorited = (material: Material): boolean => {
    const target = favoriteTargetOf(material)
    if (!target) return false
    return (
      favoriteKeys.has(`${target.platform}:${target.noteId}`) ||
      favoriteNoteIds.has(target.noteId)
    )
  }

  const handleToggleFavorite = async (material: Material) => {
    const target = favoriteTargetOf(material)
    if (!target) return
    const already = isMaterialFavorited(material)
    try {
      if (already) {
        const matched = (favoritesQuery.data ?? []).find(
          (item) =>
            (item.platform === target.platform && item.note_id === target.noteId) ||
            item.note_id === target.noteId,
        )
        await contentFavoriteApi.remove(
          matched ? matched.platform : target.platform,
          target.noteId,
        )
        toast.success(t('toast.favoriteRemoved', { defaultValue: '已取消收藏' }))
      } else {
        await contentFavoriteApi.save(target.platform, target.noteId)
        toast.success(t('toast.favoriteAdded', { count: 1, defaultValue: '已加入收藏' }))
      }
      await queryClient.invalidateQueries({ queryKey: ['contentFavorites'] })
    } catch (error) {
      toast.error(t('toast.favoriteFailed', { message: getApiErrorMessage(error) }))
    }
  }

  const handleToggleCreatorFollow = async (material: Material) => {
    setCreatorBusy(true)
    try {
      // 下载成品可以凭来源链接反查作者，反查后这次点击的语义可能只是「补关联」
      const isDownload = material.ref?.kind === 'download'
      const wasLinked = Boolean(material.creator_id || resolvedCreators[material.id])
      let creatorId = material.creator_id || resolvedCreators[material.id] || ''
      let creatorName = material.author || ''
      if (!creatorId) {
        // 下载成品没有作品 id，用来源链接反查（抖音短链由后端展开）
        const noteId =
          material.ref?.id || (isDownload ? material.url : '')
        if (!noteId || !material.creator_resolvable) return
        const { data: resolved } = await libraryApi.resolveCreator({
          platform: material.platform,
          note: noteId,
          creator_hash: material.creator_hash || undefined,
          // 带上任务 id，后端反查成功后把作者挂回下载记录，已采集才能统计这份成品
          job_id: isDownload ? material.ref?.job_id : undefined,
        })
        if (!resolved.creator_id) return
        creatorId = resolved.creator_id
        creatorName = resolved.nickname || creatorName
        setResolvedCreators((prev) => ({ ...prev, [material.id]: creatorId }))
      }
      const key = `${material.platform}:${creatorId}`
      if (followedCreators.has(key)) {
        if (isDownload && !wasLinked) {
          // 作者本来就在收藏里，这次点击只是把这份成品挂上去
          toast.success('已关联到已收藏的创作者，作品已计入已采集')
        } else {
          await creatorApi.deleteFavorite(material.platform, creatorId)
          toast.success('已取消收藏该创作者')
        }
      } else {
        await creatorApi.saveFavorite({
          platform: material.platform,
          creator_id: creatorId,
          nickname: creatorName || creatorId,
          creator_hash: material.creator_hash ?? '',
          source: 'library',
        })
        toast.success(`已收藏创作者「${creatorName || creatorId}」`)
      }
      await queryClient.invalidateQueries({ queryKey: ['creatorFavorites'] })
      await queryClient.invalidateQueries({ queryKey: ['libraryItems'] })
    } catch (error) {
      toast.error(getApiErrorMessage(error) || '创作者收藏操作失败')
    } finally {
      setCreatorBusy(false)
    }
  }

  const handleReveal = async (path: string) => {
    try {
      await reveal.mutateAsync(path)
      toast.success(t('toast.revealed'))
    } catch (error) {
      toast.error(t('toast.revealFailed', { message: getApiErrorMessage(error) }))
    }
  }

  // 只重采这一条作品的封面；视频和已产出的字幕/音频都不动
  const handleRefreshCover = async (material: Material) => {
    const noteId = material.ref?.kind === 'note' ? material.ref.id : ''
    if (!noteId) return
    setRefreshingCover(true)
    try {
      const { data } = await libraryApi.refreshCover({
        platform: material.platform,
        note_id: noteId,
      })
      // 详情弹窗不重建也能看到新地址；列表由 invalidate 换成带版本号的新封面
      setDetail((prev) =>
        prev && prev.id === material.id ? { ...prev, cover: data.cover } : prev,
      )
      await queryClient.invalidateQueries({ queryKey: ['libraryItems'] })
      toast.success(t('toast.coverRefreshed', { defaultValue: '封面已重新采集' }))
    } catch (error) {
      toast.error(
        t('toast.coverRefreshFailed', {
          defaultValue: '重新采集封面失败：{{message}}',
          message: getApiErrorMessage(error),
        }),
      )
    } finally {
      setRefreshingCover(false)
    }
  }

  // 合成成品的输出目录可自定义，定位要按任务 id 走，不能当数据目录路径处理
  const handleRevealMaterial = (material: Material) => {
    if (material.source === 'compose' && material.ref?.kind === 'compose') {
      void videoComposeApi
        .reveal({ task_id: material.ref.id })
        .then(() => toast.success(t('toast.revealed')))
        .catch((error) =>
          toast.error(t('toast.revealFailed', { message: getApiErrorMessage(error) })),
        )
      return
    }
    void handleReveal(material.local_path)
  }

  const handleQueue = async (ids: string[]) => {
    if (!ids.length) return
    try {
      const { data: response } = await queue.mutateAsync(ids)
      toast.success(t('toast.queued', { count: response.queued ?? ids.length }))
    } catch (error) {
      toast.error(t('toast.queueFailed', { message: getApiErrorMessage(error) }))
    }
  }

  const handleFavorite = async (materials: Material[]) => {
    const targets = materials
      .map((item) => favoriteTargetOf(item))
      .filter((item): item is { platform: string; noteId: string } => item !== null)
    if (!targets.length) return
    try {
      for (const target of targets) {
        await contentFavoriteApi.save(target.platform, target.noteId)
      }
      await queryClient.invalidateQueries({ queryKey: ['contentFavorites'] })
      toast.success(t('toast.favoriteAdded', { count: targets.length }))
    } catch (error) {
      toast.error(t('toast.favoriteFailed', { message: getApiErrorMessage(error) }))
    }
  }

  const handleDelete = async (ids: string[]) => {
    // 音乐成品被 <audio> 占着时 Windows 会拒绝删除：先停播并卸掉 src，稍等句柄释放
    const musicPaths = new Set(
      ids.filter((id) => id.startsWith('music:')).map((id) => id.slice('music:'.length)),
    )
    const player = useMusicPlayerStore.getState()
    if (musicPaths.size > 0 && player.queue.some((track) => musicPaths.has(track.path))) {
      player.close()
      await new Promise((resolve) => setTimeout(resolve, 180))
    }
    try {
      const { data: response } = await remove.mutateAsync(ids)
      const failed = response.failed ?? []
      const failedIds = new Set(failed.map((item) => item.id))
      const deletedIds = ids.filter((id) => !failedIds.has(id))
      const deleted = response.deleted ?? 0
      if (deleted === 0 && failed.length > 0) {
        // 一条都没删掉就把原因留在弹窗里，别让用户以为已经删了
        toast.error(t('toast.deleteFailed', { message: failed[0]?.reason ?? '' }))
        return
      }
      if (failed.length > 0) {
        toast.warning(
          t('toast.deletePartial', {
            count: deleted,
            failed: failed.length,
            message: failed[0]?.reason ?? '',
          }),
        )
      } else {
        toast.success(t('toast.deleted', { count: deleted }))
      }
      setPicked((prev) => {
        const map = { ...prev }
        for (const id of deletedIds) delete map[id]
        return map
      })
      if (detail && deletedIds.includes(detail.id)) setDetail(null)
      setDeleteTarget(null)
    } catch (error) {
      toast.error(t('toast.deleteFailed', { message: getApiErrorMessage(error) }))
    }
  }

  const summaryTotal = summary?.total ?? 0
  const videoCount = summary?.types.video ?? 0
  const galleryCount = summary?.types.gallery ?? 0
  const articleCount = summary?.types.article ?? 0
  const audioCount = summary?.types.audio ?? 0
  const localCount = summary?.local ?? 0
  const percent = (value: number) =>
    summaryTotal > 0 ? ((value / summaryTotal) * 100).toFixed(1) : '0.0'

  const detailFavorited = detail ? isMaterialFavorited(detail) : false
  const detailCreatorId = detail ? (detail.creator_id || resolvedCreators[detail.id] || '') : ''
  const detailCreatorReady = Boolean(detail && (detailCreatorId || detail.creator_resolvable))
  const detailCreatorFollowed = detailCreatorId
    ? followedCreators.has(`${detail?.platform}:${detailCreatorId}`)
    : false

  const renderTree = () => {
    const platforms = facets?.platforms ?? []
    return (
      <>
        <TreeNode
          active={!hasFilters}
          icon={Images}
          label={t('tree.all')}
          count={total}
          onClick={resetFilters}
        />
        <div className="my-1.5 h-px bg-line" />

        <TreeGroup
          title={t('tree.groupSource')}
          icon={Globe}
          collapsed={collapsed.includes('source')}
          onToggle={() => toggleGroup('source')}
        >
          {(['social', 'video', 'web', 'music', 'ebooks', 'compose'] as const).map((key) => (
            <TreeNode
              key={key}
              indent
              active={source === key}
              icon={SOURCE_ICON[key]}
              label={t(`source.${key}`)}
              count={facets?.sources[key] ?? 0}
              onClick={() => setSource(source === key ? 'all' : key)}
            />
          ))}
        </TreeGroup>

        <TreeGroup
          title={t('tree.groupPlatform')}
          icon={Images}
          collapsed={collapsed.includes('platform')}
          onToggle={() => toggleGroup('platform')}
        >
          {platforms.map((item) => (
            <TreeNode
              key={item.key}
              indent
              active={platform === item.key}
              label={item.label}
              count={item.count}
              onClick={() => setPlatform(platform === item.key ? 'all' : item.key)}
            />
          ))}
        </TreeGroup>

        <TreeGroup
          title={t('tree.groupType')}
          icon={Film}
          collapsed={collapsed.includes('type')}
          onToggle={() => toggleGroup('type')}
        >
          {(['video', 'gallery', 'article', 'audio'] as const).map((key) => (
            <TreeNode
              key={key}
              indent
              active={type === key}
              icon={
                key === 'video'
                  ? Play
                  : key === 'gallery'
                    ? Images
                    : key === 'article'
                      ? FileText
                      : Music2
              }
              label={t(`type.${key}`)}
              count={facets?.types[key] ?? 0}
              onClick={() => setType(type === key ? 'all' : key)}
            />
          ))}
        </TreeGroup>

        <div className="my-1.5 h-px bg-line" />
        <TreeNode
          active={local === 'yes'}
          icon={Download}
          label={t('tree.localOnly')}
          count={facets?.local.yes ?? 0}
          onClick={() => setLocal(local === 'yes' ? 'all' : 'yes')}
        />
        <TreeNode
          active={local === 'no'}
          icon={Search}
          label={t('tree.localMissing')}
          count={facets?.local.no ?? 0}
          onClick={() => setLocal(local === 'no' ? 'all' : 'no')}
        />
        <div className="my-1.5 h-px bg-line" />
        <TreeNode
          active={favoritedFilter === 'yes'}
          icon={Sparkles}
          label="仅看已收藏"
          count={0}
          onClick={() => {
            setFavoritedFilter((prev) => (prev === 'yes' ? 'all' : 'yes'))
            setPage(1)
          }}
        />
        <TreeNode
          active={brokenOnly}
          icon={AlertCircle}
          label="仅看缺失文件"
          count={0}
          onClick={() => {
            setBrokenOnly((prev) => !prev)
            setPage(1)
          }}
        />
        <TreeNode
          active={hiddenFilter === 'show'}
          icon={Trash2}
          label="已隐藏素材"
          count={data?.hidden_total ?? 0}
          onClick={() => {
            setHiddenFilter((prev) => (prev === 'show' ? 'hide' : 'show'))
            setPage(1)
          }}
        />
        <div className="my-1.5 h-px bg-line" />
        <div className="px-3 py-1">
          <div className="mb-1.5 flex items-center justify-between text-[11px] font-semibold text-ink-muted">
            <span>自定义合集</span>
          </div>
          <div className="mb-1.5 flex items-center gap-1">
            <input
              value={newColName}
              onChange={(e) => setNewColName(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && newColName.trim() && !creatingCol) {
                  e.preventDefault()
                  void (async () => {
                    setCreatingCol(true)
                    try {
                      await libraryApi.createCollection(newColName.trim())
                      setNewColName('')
                      void queryClient.invalidateQueries({ queryKey: ['libraryCollections'] })
                    } catch {
                      toast.error('新建合集失败')
                    } finally {
                      setCreatingCol(false)
                    }
                  })()
                }
              }}
              placeholder="新建合集名…"
              className="h-6 min-w-0 flex-1 rounded border border-line bg-app-surface-2 px-1.5 text-[11px] text-ink outline-none placeholder:text-ink-faint"
            />
            <button
              type="button"
              disabled={!newColName.trim() || creatingCol}
              onClick={async () => {
                if (!newColName.trim()) return
                setCreatingCol(true)
                try {
                  await libraryApi.createCollection(newColName.trim())
                  setNewColName('')
                  void queryClient.invalidateQueries({ queryKey: ['libraryCollections'] })
                } catch {
                  toast.error('新建合集失败')
                } finally {
                  setCreatingCol(false)
                }
              }}
              className="flex h-6 w-6 items-center justify-center rounded border border-line bg-app-surface-2 text-ink-muted hover:text-ink disabled:opacity-40"
              title="新建合集"
            >
              <Plus className="h-3 w-3" />
            </button>
          </div>
          {collections.map((col) => (
            <div key={col.id} className="group flex items-center gap-1">
              <button
                type="button"
                onClick={() => {
                  setCollectionFilter((prev) => (prev === col.id ? 'all' : col.id))
                  setPage(1)
                }}
                className={cn(
                  'flex min-w-0 flex-1 items-center justify-between rounded px-2 py-1 text-left text-[11.5px] transition-colors',
                  collectionFilter === col.id
                    ? 'bg-app-surface-3 font-medium text-ink'
                    : 'text-ink-secondary hover:bg-app-surface-2 hover:text-ink',
                )}
              >
                <span className="truncate">{col.name}</span>
                <span className="num text-[10.5px] text-ink-faint">{col.item_ids.length}</span>
              </button>
              <button
                type="button"
                title="删除合集"
                onClick={async () => {
                  try {
                    await libraryApi.deleteCollection(col.id)
                    if (collectionFilter === col.id) setCollectionFilter('all')
                    void queryClient.invalidateQueries({ queryKey: ['libraryCollections'] })
                  } catch {
                    toast.error('删除合集失败')
                  }
                }}
                className="hidden h-5 w-5 items-center justify-center rounded text-ink-faint hover:text-bad group-hover:flex"
              >
                <X className="h-3 w-3" />
              </button>
            </div>
          ))}
        </div>
      </>
    )
  }

  const renderContent = () => {
    if (query.isLoading) {
      return (
        <div className="flex min-h-[240px] items-center justify-center gap-2 text-[12.5px] text-ink-muted">
          <Loader2 className="h-4 w-4 animate-spin" />
          {t('loading')}
        </div>
      )
    }
    if (query.isError) {
      return (
        <EmptyState
          icon={AlertCircle}
          title={t('error.title')}
          description={getApiErrorMessage(query.error)}
          action={t('error.retry')}
          onAction={() => void query.refetch()}
        />
      )
    }
    if (items.length === 0) {
      return hasFilters ? (
        <EmptyState
          icon={Search}
          title={t('empty.filtered')}
          description={t('empty.filteredHint')}
          action={t('filter.clear')}
          onAction={resetFilters}
        />
      ) : (
        <EmptyState
          icon={FolderOpen}
          title={t('empty.title')}
          description={t('empty.description')}
        />
      )
    }
    if (view === 'grid') {
      return (
        <div className="grid grid-cols-[repeat(auto-fill,minmax(176px,1fr))] gap-3">
          {items.map((item) => (
            <MaterialCard
              key={item.id}
              material={item}
              picked={Boolean(picked[item.id])}
              selectMode={selectMode}
              favorited={isMaterialFavorited(item)}
              coverFailed={failedCovers.includes(item.id)}
              onTogglePick={() => togglePick(item, !picked[item.id])}
              onToggleFavorite={
                favoriteTargetOf(item)
                  ? () => void handleToggleFavorite(item)
                  : undefined
              }
              onOpen={() => openMaterialDetail(item)}
              summaryItem={summaryItemOf(summaryLookup.data, item.local_path)}
              onCoverError={() =>
                setFailedCovers((prev) =>
                  prev.includes(item.id) ? prev : [...prev, item.id],
                )
              }
            />
          ))}
        </div>
      )
    }
    return (
      <div className="overflow-x-auto">
        <table className="w-full min-w-[900px] border-collapse text-left">
          <thead>
            <tr className="border-b border-line bg-app-surface-2">
              {selectMode && <th className="w-9 px-3 py-2" />}
              <th className="px-3 py-2 text-[11px] font-medium uppercase tracking-[0.04em] text-ink-muted">
                {t('list.title')}
              </th>
              <th className="px-3 py-2 text-[11px] font-medium uppercase tracking-[0.04em] text-ink-muted">
                {t('list.platform')}
              </th>
              <th className="px-3 py-2 text-[11px] font-medium uppercase tracking-[0.04em] text-ink-muted">
                {t('list.type')}
              </th>
              <th className="px-3 py-2 text-[11px] font-medium uppercase tracking-[0.04em] text-ink-muted">
                {t('list.author')}
              </th>
              <th className="px-3 py-2 text-[11px] font-medium uppercase tracking-[0.04em] text-ink-muted">
                {t('list.batch')}
              </th>
              <th className="px-3 py-2 text-[11px] font-medium uppercase tracking-[0.04em] text-ink-muted">
                {t('list.local')}
              </th>
              <th className="px-3 py-2 text-[11px] font-medium uppercase tracking-[0.04em] text-ink-muted">
                {t('list.time')}
              </th>
            </tr>
          </thead>
          <tbody>
            {items.map((item) => (
              <MaterialRow
                key={item.id}
                material={item}
                picked={Boolean(picked[item.id])}
                selectMode={selectMode}
                favorited={isMaterialFavorited(item)}
                onTogglePick={() => togglePick(item, !picked[item.id])}
                onToggleFavorite={
                  favoriteTargetOf(item)
                    ? () => void handleToggleFavorite(item)
                    : undefined
                }
                onOpen={() => openMaterialDetail(item)}
                summaryItem={summaryItemOf(summaryLookup.data, item.local_path)}
              />
            ))}
          </tbody>
        </table>
      </div>
    )
  }

  return (
    <div className="flex h-full min-h-0 flex-col">
      <header className="flex shrink-0 flex-wrap items-end justify-between gap-3 px-5 pt-5 lg:px-7 lg:pt-6">
        <div>
          <h1 className="text-[17px] font-semibold tracking-tight text-ink">{t('page.title')}</h1>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => setSemanticOpen(true)}
          >
            <Sparkles className="h-3.5 w-3.5" />
            语义搜索
          </Button>
          <Button
            variant="outline"
            size="sm"
            onClick={() => setMcpOpen(true)}
          >
            <Plug className="h-3.5 w-3.5" />
            MCP 接入
          </Button>
          <Button
            variant="outline"
            size="sm"
            onClick={() => setImportOpen(true)}
          >
            <FolderPlus className="h-3.5 w-3.5" />
            纳管本地
          </Button>
          <Button
            variant="outline"
            size="sm"
            onClick={() => setDupOpen(true)}
          >
            <HardDrive className="h-3.5 w-3.5" />
            重复与空间
          </Button>
          <Button
            variant="outline"
            size="sm"
            disabled={query.isFetching}
            onClick={() => void query.refetch()}
          >
            <RefreshCw className={cn('h-3.5 w-3.5', query.isFetching && 'animate-spin')} />
            {tc('action.refresh')}
          </Button>
          <Button
            variant="outline"
            size="sm"
            onClick={() => void handleReveal('data')}
            title={t('action.openLibraryFolder')}
          >
            <FolderOpen className="h-3.5 w-3.5" />
            {t('action.openLibraryFolder')}
          </Button>
        </div>
      </header>

      <div className="mt-4 grid shrink-0 grid-cols-2 gap-px overflow-hidden rounded-xl border border-line bg-line shadow-card sm:grid-cols-3 lg:mx-7 xl:grid-cols-5">
        <div className="bg-app-surface px-4 py-3.5">
          <div className="flex items-center gap-1.5 text-[11px] text-ink-muted">
            <Images className="h-3.5 w-3.5" />
            {t('summary.total')}
          </div>
          <div className="num mt-1.5 text-[20px] font-semibold leading-6 tracking-tight text-ink">
            {formatNumber(summaryTotal, locale)}
          </div>
          <div className="mt-0.5 text-[10.5px] text-ink-faint">
            {t('summary.platforms', {
              count: summary?.platform_count ?? 0,
              batches: summary?.batch_count ?? 0,
            })}
          </div>
        </div>
        <div className="bg-app-surface px-4 py-3.5">
          <div className="flex items-center gap-1.5 text-[11px] text-ink-muted">
            <Film className="h-3.5 w-3.5" />
            {t('summary.video')}
          </div>
          <div className="num mt-1.5 text-[20px] font-semibold leading-6 tracking-tight text-ink">
            {formatNumber(videoCount, locale)}
          </div>
          <div className="mt-0.5 text-[10.5px] text-ink-faint">
            {t('summary.videoShare', { value: percent(videoCount) })}
          </div>
        </div>
        <div className="bg-app-surface px-4 py-3.5">
          <div className="flex items-center gap-1.5 text-[11px] text-ink-muted">
            <Music2 className="h-3.5 w-3.5" />
            {t('summary.music')}
          </div>
          <div className="num mt-1.5 text-[20px] font-semibold leading-6 tracking-tight text-ink">
            {formatNumber(audioCount, locale)}
          </div>
          <div className="mt-0.5 text-[10.5px] text-ink-faint">
            {t('summary.musicShare', { value: percent(audioCount) })}
          </div>
        </div>
        <div className="bg-app-surface px-4 py-3.5">
          <div className="flex items-center gap-1.5 text-[11px] text-ink-muted">
            <Images className="h-3.5 w-3.5" />
            {t('summary.media')}
          </div>
          <div className="num mt-1.5 text-[20px] font-semibold leading-6 tracking-tight text-ink">
            {formatNumber(galleryCount + articleCount, locale)}
          </div>
          <div className="mt-0.5 text-[10.5px] text-ink-faint">
            {t('summary.mediaBreakdown', {
              gallery: formatNumber(galleryCount, locale),
              article: formatNumber(articleCount, locale),
            })}
          </div>
        </div>
        <div className="bg-app-surface px-4 py-3.5">
          <div className="flex items-center gap-1.5 text-[11px] text-ink-muted">
            <Download className="h-3.5 w-3.5" />
            {t('summary.local')}
          </div>
          <div className="num mt-1.5 text-[20px] font-semibold leading-6 tracking-tight text-ink">
            {formatNumber(localCount, locale)}
          </div>
          <div className="mt-0.5 text-[10.5px] text-ink-faint">
            {t('summary.localShare', { value: percent(localCount) })}
          </div>
        </div>
      </div>

      <div className="mt-4 flex shrink-0 flex-wrap items-center gap-2 px-5 lg:px-7">
        <div className="relative w-[220px] sm:w-[260px]">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-faint" />
          <Input
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder={t('filter.search')}
            className="pl-8 pr-8"
          />
          {search && (
            <button
              type="button"
              onClick={() => setSearch('')}
              aria-label={tc('action.clear')}
              className="absolute right-2 top-1/2 flex h-5 w-5 -translate-y-1/2 items-center justify-center rounded text-ink-faint transition-colors hover:bg-app-surface-3 hover:text-ink"
            >
              <X className="h-3 w-3" />
            </button>
          )}
        </div>

        <div className="flex items-center gap-1 rounded-lg bg-app-surface-3 p-0.5">
          {TYPE_SEGMENTS.map((segment) => {
            const active = type === segment.value
            return (
              <button
                key={segment.value}
                type="button"
                onClick={() => setType(segment.value)}
                className={cn(
                  'h-7 rounded-md px-2.5 text-[12px] transition-colors',
                  active
                    ? 'bg-app-surface font-medium text-ink shadow-card'
                    : 'text-ink-muted hover:text-ink',
                )}
              >
                {t(`filter.type.${segment.value}`)}
              </button>
            )
          })}
        </div>

        <Select value={range} onValueChange={(value) => setRange(value as RangeKey)}>
          <SelectTrigger className="h-9 w-[132px] text-[12.5px]" aria-label={t('filter.range')}>
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">{t('filter.rangeAll')}</SelectItem>
            <SelectItem value="today">{t('filter.rangeToday')}</SelectItem>
            <SelectItem value="7d">{t('filter.range7')}</SelectItem>
            <SelectItem value="30d">{t('filter.range30')}</SelectItem>
            <SelectItem value="90d">{t('filter.range90')}</SelectItem>
            <SelectItem value="180d">{t('filter.range180')}</SelectItem>
            <SelectItem value="year">{t('filter.rangeYear')}</SelectItem>
            <SelectItem value="custom">{t('filter.rangeCustom')}</SelectItem>
          </SelectContent>
        </Select>
        {range === 'custom' && (
          <div className="flex items-center gap-1.5">
            <DatePicker
              value={customFrom}
              onChange={setCustomFrom}
              max={customTo || undefined}
              placeholder={t('filter.dateFrom')}
              ariaLabel={t('filter.dateFrom')}
              className="w-[140px]"
            />
            <span className="text-[11.5px] text-ink-faint">–</span>
            <DatePicker
              value={customTo}
              onChange={setCustomTo}
              min={customFrom || undefined}
              placeholder={t('filter.dateTo')}
              ariaLabel={t('filter.dateTo')}
              className="w-[140px]"
            />
          </div>
        )}

        {/* 创作者下拉：自媒体（或全部）时出现，选项可搜索 */}
        {(source === 'all' || source === 'social') && (
          <SearchableSelect
            className="w-[180px]"
            value={author}
            options={(facets?.creators ?? []).map((item) => ({
              value: item.name,
              label: item.name,
              count: item.count,
            }))}
            onChange={(value) => setAuthor(value)}
            placeholder={t('filter.author')}
            searchPlaceholder={t('filter.authorSearch')}
            allLabel={t('filter.authorAll')}
          />
        )}

        {/* 分组下拉：视频站 / 网页采集（或全部）时出现，选项为对应来源的分组 */}
        {(source === 'all' || source === 'video' || source === 'web') && (
          <Select value={batch} onValueChange={setBatch}>
            <SelectTrigger className="h-9 w-[150px] text-[12.5px]" aria-label={t('filter.group')}>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">{t('filter.groupAll')}</SelectItem>
              {(facets?.batches ?? [])
                .filter((item) => item.source === 'video' || item.source === 'web')
                .map((item) => (
                  <SelectItem key={item.id} value={item.id} title={item.label}>
                    {item.label}
                  </SelectItem>
                ))}
            </SelectContent>
          </Select>
        )}

        <Select
          value={durationFilter}
          onValueChange={(value) => {
            setDurationFilter(value as 'all' | 'short' | 'medium' | 'long')
            setPage(1)
          }}
        >
          <SelectTrigger className="h-9 w-[118px] text-[12.5px]" aria-label="时长筛选">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">全部时长</SelectItem>
            <SelectItem value="short">&lt; 1 分钟</SelectItem>
            <SelectItem value="medium">1~5 分钟</SelectItem>
            <SelectItem value="long">&gt; 5 分钟</SelectItem>
          </SelectContent>
        </Select>

        <Select
          value={sizeFilter}
          onValueChange={(value) => {
            setSizeFilter(value as 'all' | 'small' | 'medium' | 'large')
            setPage(1)
          }}
        >
          <SelectTrigger className="h-9 w-[124px] text-[12.5px]" aria-label="大小筛选">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">全部大小</SelectItem>
            <SelectItem value="small">&lt; 10 MB</SelectItem>
            <SelectItem value="medium">10~100 MB</SelectItem>
            <SelectItem value="large">&gt; 100 MB</SelectItem>
          </SelectContent>
        </Select>

        {(facets?.tags?.length ?? 0) > 0 && (
          <Select
            value={tagFilter}
            onValueChange={(value) => {
              setTagFilter(value)
              setPage(1)
            }}
          >
            <SelectTrigger className="h-9 w-[124px] text-[12.5px]" aria-label="标签筛选">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">全部标签</SelectItem>
              {facets!.tags!.map((tg) => (
                <SelectItem key={tg.name} value={tg.name}>
                  #{tg.name} ({tg.count})
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        )}

        <Select
          value={sort}
          onValueChange={(value) => {
            setSort(value as MaterialSort)
            setPage(1)
          }}
        >
          <SelectTrigger className="h-9 w-[124px] text-[12.5px]" aria-label={t('filter.sort')}>
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="time">{t('filter.sortTime')}</SelectItem>
            <SelectItem value="published">{t('filter.sortPublished')}</SelectItem>
            <SelectItem value="likes">{t('filter.sortLikes')}</SelectItem>
            <SelectItem value="size">{t('filter.sortSize')}</SelectItem>
          </SelectContent>
        </Select>

        {hasFilters && (
          <Button variant="ghost" size="sm" onClick={resetFilters}>
            <X className="h-3.5 w-3.5" />
            {t('filter.clear')}
          </Button>
        )}

        <div className="ml-auto flex items-center gap-1 rounded-lg border border-line p-0.5">
          <button
            type="button"
            onClick={() => setView('grid')}
            aria-label={t('view.grid')}
            aria-pressed={view === 'grid'}
            className={cn(
              'flex h-7 w-8 items-center justify-center rounded-md transition-colors',
              view === 'grid'
                ? 'bg-app-surface-3 text-ink'
                : 'text-ink-muted hover:text-ink',
            )}
          >
            <LayoutGrid className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            onClick={() => setView('list')}
            aria-label={t('view.list')}
            aria-pressed={view === 'list'}
            className={cn(
              'flex h-7 w-8 items-center justify-center rounded-md transition-colors',
              view === 'list'
                ? 'bg-app-surface-3 text-ink'
                : 'text-ink-muted hover:text-ink',
            )}
          >
            <List className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      <div className="flex min-h-0 flex-1 gap-4 px-5 pb-5 pt-4 lg:px-7 lg:pb-6">
        <aside className="panel flex w-[228px] shrink-0 flex-col overflow-hidden">
          <div className="flex shrink-0 items-center gap-1.5 border-b border-line px-3.5 py-2.5 text-[12px] font-semibold text-ink">
            <FolderOpen className="h-3.5 w-3.5" />
            {t('tree.title')}
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto py-1.5">{renderTree()}</div>
        </aside>

        <section className="panel flex min-w-0 flex-1 flex-col overflow-hidden">
          <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-line px-4 py-2.5">
            <div className="flex items-center gap-2">
              <span className="text-[13.5px] font-semibold text-ink">
                {hasFilters ? t('content.filtered') : t('content.all')}
              </span>
              <Badge variant="secondary" className="num">
                {formatNumber(total, locale)}
              </Badge>
              {selectMode && (
                <span className="rounded bg-info-soft px-2 py-0.5 text-[11px] font-medium text-info">
                  已进入批量选择模式 · 点击卡片即可选中/取消
                </span>
              )}
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              {!selectMode ? (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="h-7 gap-1 px-2.5 text-[11.5px]"
                  disabled={items.length === 0}
                  onClick={() => setSelectMode(true)}
                >
                  <CheckSquare className="h-3.5 w-3.5" />
                  批量选择
                </Button>
              ) : (
                <>
                  <span className="num mr-1 text-[12px] font-medium text-ink">
                    {t('batch.selected', { count: pickedList.length })}
                  </span>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className="h-7 px-2.5 text-[11.5px]"
                    disabled={items.length === 0}
                    onClick={toggleSelectAllPage}
                  >
                    {allPagePicked ? '取消全选' : '全选'}
                  </Button>
                  {pickedLocal.length > 0 && (
                    <>
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        className="h-7 gap-1 px-2.5 text-[11.5px]"
                        onClick={() => {
                          const first = pickedLocal[0]
                          if (first) handleRevealMaterial(first)
                        }}
                      >
                        <FolderOpen className="h-3.5 w-3.5" />
                        {t('batch.openFolder')}
                      </Button>
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        disabled={Boolean(batchToolBusy)}
                        className="h-7 gap-1 px-2.5 text-[11.5px]"
                        onClick={() => void runBatchTool('audio')}
                      >
                        {batchToolBusy === 'audio' ? (
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        ) : (
                          <Music2 className="h-3.5 w-3.5" />
                        )}
                        批量提音频
                      </Button>
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        disabled={Boolean(batchToolBusy)}
                        className="h-7 gap-1 px-2.5 text-[11.5px]"
                        onClick={() => void runBatchTool('text')}
                      >
                        {batchToolBusy === 'text' ? (
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        ) : (
                          <Type className="h-3.5 w-3.5" />
                        )}
                        批量提文字
                      </Button>
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        disabled={Boolean(batchToolBusy)}
                        className="h-7 gap-1 px-2.5 text-[11.5px]"
                        onClick={() => void runBatchTool('summary')}
                      >
                        {batchToolBusy === 'summary' ? (
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        ) : (
                          <Sparkles className="h-3.5 w-3.5" />
                        )}
                        批量摘要
                      </Button>
                    </>
                  )}
                  {pickedList.length === 1 && (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="h-7 gap-1 px-2.5 text-[11.5px]"
                      onClick={() =>
                        setRecreateTarget({
                          id: pickedList[0]!.id,
                          title: pickedList[0]!.title,
                        })
                      }
                    >
                      <Sparkles className="h-3.5 w-3.5" />
                      二创口播
                    </Button>
                  )}
                  {pickedList.length > 0 && (
                    <>
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        className="h-7 gap-1 px-2.5 text-[11.5px]"
                        onClick={async () => {
                          try {
                            const res = await libraryApi.autoTag(pickedList.map((i) => i.id))
                            void queryClient.invalidateQueries({ queryKey: ['libraryItems'] })
                            toast.success(`已为 ${res.data.updated} 条素材智能打标`)
                          } catch {
                            toast.error('自动打标失败')
                          }
                        }}
                      >
                        <Tag className="h-3.5 w-3.5" />
                        智能打标
                      </Button>
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        className="h-7 gap-1 px-2.5 text-[11.5px]"
                        onClick={async () => {
                          try {
                            const res = await libraryApi.exportZip(pickedList.map((i) => i.id))
                            const blobUrl = URL.createObjectURL(res.data)
                            const a = document.createElement('a')
                            a.href = blobUrl
                            a.download = `materials_${Date.now()}.zip`
                            a.click()
                            URL.revokeObjectURL(blobUrl)
                            toast.success('已开始导出打包 ZIP')
                          } catch {
                            toast.error('打包导出失败')
                          }
                        }}
                      >
                        <Archive className="h-3.5 w-3.5" />
                        打包 ZIP
                      </Button>
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        className="h-7 gap-1 px-2.5 text-[11.5px]"
                        onClick={async () => {
                          try {
                            const { blob, filename } = await semanticApi.exportMarkdown({
                              item_ids: pickedList.map((i) => i.id),
                              as_zip: pickedList.length > 1,
                              include_frontmatter: true,
                            })
                            triggerBlobDownload(blob, filename)
                            toast.success(
                              pickedList.length > 1
                                ? `已导出 ${pickedList.length} 条素材至 Obsidian ZIP`
                                : `已导出 ${filename}`,
                            )
                          } catch {
                            toast.error('导出 Obsidian Markdown 失败')
                          }
                        }}
                      >
                        <FileText className="h-3.5 w-3.5" />
                        导出 Obsidian
                      </Button>
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        className="h-7 gap-1 px-2.5 text-[11.5px]"
                        onClick={async () => {
                          try {
                            const res = await libraryApi.batchKnowledge(pickedList.map((i) => i.id))
                            toast.success(`已将 ${res.data.added} 条素材加入知识库选题池`)
                          } catch {
                            toast.error('加入知识库失败')
                          }
                        }}
                      >
                        <BookOpen className="h-3.5 w-3.5" />
                        入知识库
                      </Button>
                      {collections.length > 0 && (
                        <Select
                          value="all"
                          onValueChange={async (colId) => {
                            if (colId === 'all') return
                            try {
                              await libraryApi.updateCollectionItems(
                                colId,
                                pickedList.map((i) => i.id),
                                'add',
                              )
                              void queryClient.invalidateQueries({ queryKey: ['libraryCollections'] })
                              toast.success('已加入指定合集')
                            } catch {
                              toast.error('加入合集失败')
                            }
                          }}
                        >
                          <SelectTrigger className="h-7 w-[108px] text-[11.5px]">
                            <SelectValue placeholder="加入合集" />
                          </SelectTrigger>
                          <SelectContent>
                            <SelectItem value="all">加入合集…</SelectItem>
                            {collections.map((c) => (
                              <SelectItem key={c.id} value={c.id}>
                                {c.name}
                              </SelectItem>
                            ))}
                          </SelectContent>
                        </Select>
                      )}
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        className="h-7 gap-1 px-2.5 text-[11.5px]"
                        onClick={async () => {
                          try {
                            const hideNext = hiddenFilter !== 'show'
                            await libraryApi.hide(
                              pickedList.map((item) => item.id),
                              hideNext,
                            )
                            setPicked({})
                            void queryClient.invalidateQueries({ queryKey: ['libraryItems'] })
                            toast.success(hideNext ? '已隐藏选中素材' : '已恢复选中素材')
                          } catch {
                            toast.error('操作失败')
                          }
                        }}
                      >
                        {hiddenFilter === 'show' ? '取消隐藏' : '隐藏选中'}
                      </Button>
                    </>
                  )}
                  {pickedMissing.length > 0 && (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="h-7 gap-1 px-2.5 text-[11.5px]"
                      onClick={() => void handleQueue(pickedMissing.map((item) => item.id))}
                    >
                      <Download className="h-3.5 w-3.5" />
                      {t('batch.fetch')}
                    </Button>
                  )}
                  {pickedFavoritable.length > 0 && (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="h-7 gap-1 px-2.5 text-[11.5px]"
                      onClick={() => void handleFavorite(pickedFavoritable)}
                    >
                      <Star className="h-3.5 w-3.5" />
                      {t('batch.favorite')}
                    </Button>
                  )}
                  <Button
                    type="button"
                    variant="destructive"
                    size="sm"
                    className="h-7 gap-1 px-2.5 text-[11.5px]"
                    disabled={pickedList.length === 0}
                    onClick={() => setDeleteTarget(pickedIds)}
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                    {t('batch.delete')}
                    {pickedList.length > 0 ? ` (${pickedList.length})` : ''}
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="h-7 px-2 text-[11.5px]"
                    onClick={() => {
                      setSelectMode(false)
                      setPicked({})
                    }}
                  >
                    退出选择
                  </Button>
                </>
              )}
            </div>
          </div>

          <div className="min-h-0 flex-1 overflow-y-auto px-4 py-3">{renderContent()}</div>

          {total > 0 && (
            <div className="flex shrink-0 flex-wrap items-center justify-between gap-3 border-t border-line px-4 py-2.5">
              <span className="text-[11.5px] text-ink-muted">
                {t('pagination.total', { count: total })}
              </span>
              <div className="flex items-center gap-1.5">
                <span className="mr-1 text-[11.5px] text-ink-muted">
                  {t('pagination.page', { page, pages: totalPages })}
                </span>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={page <= 1}
                  onClick={() => setPage((value) => Math.max(1, value - 1))}
                >
                  {t('pagination.prev')}
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={page >= totalPages}
                  onClick={() => setPage((value) => Math.min(totalPages, value + 1))}
                >
                  {t('pagination.next')}
                </Button>
              </div>
            </div>
          )}
        </section>
      </div>

      {pickedList.length > 0 && (
        <div className="pointer-events-none fixed inset-x-0 bottom-5 z-40 flex justify-center px-5">
          <div className="pointer-events-auto flex flex-wrap items-center gap-2 rounded-xl border border-line-strong bg-app-surface px-3 py-2 shadow-pop">
            <span className="text-[12.5px] font-medium text-ink">
              {t('batch.selected', { count: pickedList.length })}
            </span>
            <span className="h-5 w-px bg-line" />
            {pickedLocal.length > 0 && (
              <Button
                variant="outline"
                size="sm"
                title={t('batch.openHint')}
                onClick={() => {
                  const first = pickedLocal[0]
                  if (first) handleRevealMaterial(first)
                }}
              >
                <FolderOpen className="h-3.5 w-3.5" />
                {t('batch.openFolder')}
              </Button>
            )}
            {pickedMissing.length > 0 && (
              <Button
                variant="outline"
                size="sm"
                title={t('batch.fetchHint')}
                onClick={() => void handleQueue(pickedMissing.map((item) => item.id))}
              >
                <Download className="h-3.5 w-3.5" />
                {t('batch.fetch')}
              </Button>
            )}
            {pickedFavoritable.length > 0 && (
              <Button
                variant="outline"
                size="sm"
                onClick={() => void handleFavorite(pickedFavoritable)}
              >
                <Star className="h-3.5 w-3.5" />
                {t('batch.favorite')}
              </Button>
            )}
            <span className="h-5 w-px bg-line" />
            <Button
              variant="ghost"
              size="sm"
              className="text-bad hover:bg-bad-soft hover:text-bad"
              onClick={() => setDeleteTarget(pickedIds)}
            >
              <Trash2 className="h-3.5 w-3.5" />
              {t('batch.delete')}
            </Button>
            <Button
              variant="ghost"
              size="icon"
              className="h-8 w-8"
              aria-label={t('batch.clear')}
              onClick={() => setPicked({})}
            >
              <X className="h-3.5 w-3.5" />
            </Button>
          </div>
        </div>
      )}

      <MaterialDetailPanel
        material={detail}
        favorited={detailFavorited}
        busy={reveal.isPending || remove.isPending || queue.isPending}
        creatorFollowed={detailCreatorFollowed}
        creatorBusy={creatorBusy}
        onToggleCreatorFollow={
          detail && detailCreatorReady
            ? () => void handleToggleCreatorFollow(detail)
            : undefined
        }
        onClose={() => setDetail(null)}
        onReveal={() => {
          if (detail) handleRevealMaterial(detail)
        }}
        onQueue={() => {
          if (detail) void handleQueue([detail.id])
        }}
        onFavorite={
          detail && favoriteTargetOf(detail)
            ? () => {
                if (detail) void handleToggleFavorite(detail)
              }
            : undefined
        }
        onDelete={() => {
          if (detail) setDeleteTarget([detail.id])
        }}
        onPublish={
          onGoPublish && detail && detail.type === 'video' && detail.local && detail.local_path
            ? () => {
                // 发布页按作品 ID 在列表里定位；素材 ID 与待发布作品 ID 同源
                handoffTo({
                  workId: detail.id,
                  title: detail.title,
                  includePublished: true,
                })
                setDetail(null)
                onGoPublish()
              }
            : undefined
        }
        onWatermark={(sourceRef) => {
          setWatermarkTarget({ source_kind: 'material', source_ref: sourceRef })
          setWatermarkOpen(true)
        }}
        onRefreshCover={
          detail &&
          detail.platform === 'dy' &&
          detail.source === 'social' &&
          (detail.type === 'video' || detail.type === 'gallery') &&
          detail.local
            ? () => void handleRefreshCover(detail)
            : undefined
        }
        refreshingCover={refreshingCover}
        onReadEbook={
          detail && detail.source === 'ebooks' && detail.ref?.kind === 'ebooks' && detail.ref.id
            ? () => {
                const ebookId = detail.ref!.id
                setDetail(null)
                void ebooksApi
                  .get(ebookId)
                  .then((res) => setReadingEbook(res.data.book))
                  .catch((error) => toast.error(getApiErrorMessage(error)))
              }
            : undefined
        }
      />

      {watermarkTarget && (
        <WatermarkDrawer
          target={watermarkTarget}
          open={watermarkOpen}
          onOpenChange={setWatermarkOpen}
          onFinished={() => {
            void queryClient.invalidateQueries({ queryKey: ['libraryItems'] })
            void queryClient.invalidateQueries({ queryKey: ['linkDownloads'] })
          }}
        />
      )}

      <Dialog
        open={deleteTarget !== null}
        onOpenChange={(next) => !next && setDeleteTarget(null)}
      >
        <DialogContent className="max-w-[420px]">
          <DialogHeader>
            <DialogTitle>{t('confirm.deleteTitle')}</DialogTitle>
            <DialogDescription>
              {t('confirm.deleteBody', { count: deleteTarget?.length ?? 0 })}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setDeleteTarget(null)}>
              {tc('action.cancel')}
            </Button>
            <Button
              variant="destructive"
              onClick={() => {
                if (deleteTarget) void handleDelete(deleteTarget)
              }}
            >
              {t('confirm.confirm')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {readingEbook && (
        <EbookReaderModal
          book={readingEbook}
          onGoVoices={onGoVoices}
          onClose={() => {
            setReadingEbook(null)
            void queryClient.invalidateQueries({ queryKey: ['libraryItems'] })
            void queryClient.invalidateQueries({ queryKey: ['ebooks'] })
          }}
        />
      )}
      <DuplicatesDialog open={dupOpen} onOpenChange={setDupOpen} />
      <LocalImportDialog open={importOpen} onOpenChange={setImportOpen} />
      <SemanticSearchDialog open={semanticOpen} onOpenChange={setSemanticOpen} />
      <McpConfigDialog open={mcpOpen} onOpenChange={setMcpOpen} />
      <RecreateDialog
        materialId={recreateTarget?.id ?? null}
        materialTitle={recreateTarget?.title ?? ''}
        open={recreateTarget !== null}
        onOpenChange={(open) => {
          if (!open) setRecreateTarget(null)
        }}
        onGoVoices={onGoVoices}
      />
    </div>
  )
}
