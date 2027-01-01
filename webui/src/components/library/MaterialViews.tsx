import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import {
  BookOpen,
  CheckCircle2,
  Download,
  Eraser,
  ExternalLink,
  FileText,
  FolderOpen,
  Images,
  Languages,
  Loader2,
  Maximize2,
  Music2,
  Play,
  RefreshCw,
  Send,
  Sparkles,
  Star,
  Trash2,
  UserCheck,
  UserPlus,
  X,
} from 'lucide-react'
import { LyricLineContent, lyricsFromDocument, useLyrics } from '@/components/music/lyrics'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { ArticleBody } from './ArticleBody'
import { VideoLocalizeDialog } from './VideoLocalizeDialog'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { VideoStage } from '@/components/ui/video-stage'
import { VideoProgressBar } from '@/components/ui/video-progress-bar'
import { VideoToolbar } from '@/components/ui/video-toolbar'
import { useVideoTools } from '@/hooks/useVideoTools'
import { useRecords } from '@/hooks/useCrawler'
import { useVideoSubtitles } from '@/hooks/useVideoSubtitles'
import { formatBytes, formatNumber, formatRecordDate } from '@/lib/format'
import { materialDate } from '@/lib/materialTime'
import { semanticApi, triggerBlobDownload } from '@/lib/semanticMcpApi'
import { cn } from '@/lib/utils'
import { toggleVideoFullscreen } from '@/lib/videoFullscreen'
import { ExpandableCommentThreadList } from '@/components/data/RecordDetailDialog'
import { SummaryEntry } from '@/components/summary/SummaryAction'
import { SummaryPanel } from '@/components/summary/SummaryDialog'
import type { CommentRecord } from '@/types/crawler'
import type { Material } from '@/types/library'
import type { SummaryLookupItem } from '@/types/summary'
import { MediaOutputsAction } from './mediaOutputs/MediaOutputsAction'
import { TtsAction } from './tts/TtsAction'
import { ImageViewer } from './ImageViewer'

const TYPE_ICONS = {
  video: Play,
  gallery: Images,
  article: FileText,
  audio: Music2,
} as const

const STAGE_CLASS =
  'relative flex h-[42vh] min-h-[180px] w-full shrink-0 items-center justify-center overflow-hidden rounded-xl bg-gradient-to-br from-slate-600 to-slate-800'

export function MaterialTypeIcon({ type, className }: { type: Material['type']; className?: string }) {
  const Icon = TYPE_ICONS[type] ?? FileText
  return <Icon className={className} />
}

/** 落盘的媒体文件（含自媒体采集 media 与网页/视频站下载 downloads）均由本地服务提供流式预览。 */
export function mediaPreviewUrl(localPath: string): string | null {
  if (!localPath) return null
  const relative = localPath.replace(/^data\//, '')
  if (!relative.includes('/media/') && !relative.startsWith('downloads/')) return null
  return `/api/data/media/${relative.split('/').map(encodeURIComponent).join('/')}`
}

/** 只有落在数据目录里的文件才能走后端口径（摘要/字幕/去水印等相对路径接口）。
 *  合成成品可以输出到任意目录，外部路径只能按任务 id 预览与定位。 */
export function isDataPath(localPath: string): boolean {
  return /^data[\\/]/.test(localPath)
}

/** 合成成品输出目录可自定义，预览走按任务 id 的文件端点 */
export function materialPreviewUrl(material: Material): string | null {
  if (material.source === 'compose' && material.ref?.kind === 'compose' && material.ref.id) {
    return `/api/video-compose/tasks/${encodeURIComponent(material.ref.id)}/file`
  }
  return mediaPreviewUrl(material.local_path)
}

function isVideoFile(path: string): boolean {
  return /\.(mp4|webm|mov|m4v|mkv|flv|ts|avi)$/i.test(path)
}

interface MaterialCardProps {
  material: Material
  picked: boolean
  selectMode?: boolean
  favorited?: boolean
  coverFailed: boolean
  onTogglePick: () => void
  onToggleFavorite?: () => void
  onOpen: () => void
  onCoverError: () => void
  /** 列表页批量查询到的摘要状态 */
  summaryItem?: SummaryLookupItem
}

export function MaterialCard({
  material,
  picked,
  selectMode = false,
  favorited = false,
  coverFailed,
  onTogglePick,
  onToggleFavorite,
  onOpen,
  onCoverError,
  summaryItem,
}: MaterialCardProps) {
  const { t, i18n } = useTranslation('library')
  const locale = i18n.language
  const Icon = TYPE_ICONS[material.type] ?? FileText
  const cover = material.cover && !coverFailed ? material.cover : null

  return (
    <article
      className={cn(
        'group flex cursor-pointer flex-col overflow-hidden rounded-xl border bg-app-surface transition-colors',
        selectMode && picked
          ? 'border-info bg-info-soft/20 shadow-[0_0_0_2px_rgb(var(--app-info)/0.22)]'
          : 'border-line hover:border-line-strong',
      )}
      onClick={() => {
        if (selectMode) onTogglePick()
        else onOpen()
      }}
    >
      <div className="relative aspect-[16/10] w-full overflow-hidden bg-gradient-to-br from-slate-600 to-slate-800">
        {cover ? (
          <img
            src={cover}
            alt=""
            loading="lazy"
            className="h-full w-full object-cover"
            onError={onCoverError}
          />
        ) : (
          <div className="flex h-full w-full items-center justify-center">
            <Icon className="h-8 w-8 text-white/85" />
          </div>
        )}

        {selectMode && (
          <span className="absolute left-2 top-2 z-10" onClick={(event) => event.stopPropagation()}>
            <Checkbox checked={picked} onCheckedChange={onTogglePick} />
          </span>
        )}

        {onToggleFavorite && (
          <button
            type="button"
            onClick={(event) => {
              event.stopPropagation()
              onToggleFavorite()
            }}
            title={favorited ? t('detail.unfavorite', { defaultValue: '取消收藏' }) : t('detail.favorite', { defaultValue: '收藏素材' })}
            aria-label={favorited ? t('detail.unfavorite', { defaultValue: '取消收藏' }) : t('detail.favorite', { defaultValue: '收藏素材' })}
            className={cn(
              'absolute top-2 z-10 inline-flex h-6 items-center gap-1 rounded-md border px-1.5 text-[10.5px] font-medium backdrop-blur-sm transition',
              selectMode ? 'left-8' : 'left-2',
              favorited
                ? 'border-amber-400/80 bg-amber-500 text-white shadow-sm hover:bg-amber-600'
                : 'border-white/25 bg-black/60 text-white/95 hover:border-amber-400/70 hover:bg-amber-500 hover:text-white',
            )}
          >
            <Star className={cn('h-3 w-3', favorited && 'fill-current')} />
            <span>{favorited ? '已收藏' : '收藏'}</span>
          </button>
        )}

        {material.local && (
          <span
            className="absolute right-2 top-2 inline-flex h-5 w-5 items-center justify-center rounded-md bg-good/90 text-white"
            title={t('card.local')}
            aria-label={t('card.local')}
          >
            <CheckCircle2 className="h-3 w-3" />
          </span>
        )}

        {material.type === 'video' &&
          material.local &&
          isVideoFile(material.local_path) &&
          isDataPath(material.local_path) && (
          <span className="absolute bottom-2 left-2 z-10">
            <SummaryEntry
              path={material.local_path}
              title={material.title}
              item={summaryItem}
              poster={cover ?? undefined}
              variant="overlay"
            />
          </span>
        )}

        {material.media_count > 1 && (
          <span className="absolute bottom-2 right-2 rounded-md bg-black/70 px-1.5 py-0.5 text-[10.5px] leading-4 text-white">
            {t('card.images', { count: material.media_count })}
          </span>
        )}
      </div>

      <div className="flex flex-1 flex-col gap-1 px-2.5 py-2">
        <h3 className="line-clamp-2 min-h-[2.6em] whitespace-normal break-words text-[12.5px] font-medium leading-[1.3] text-ink">
          {material.title}
        </h3>
        <div className="flex items-center gap-1.5 text-[11px] text-ink-muted">
          <span className="truncate">{material.author || material.platform_label}</span>
          <span className="shrink-0">·</span>
          <span className="shrink-0">{formatRecordDate(materialDate(material), locale)}</span>
        </div>
        <div className="mt-auto flex items-center gap-1.5 pt-1">
          <Badge variant="secondary" className="max-w-[92px] truncate">
            {material.platform_label}
          </Badge>
          <span className="text-[10.5px] text-ink-faint">{t(`type.${material.type}`)}</span>
          <span className="ml-auto text-[10.5px] text-ink-faint">{t(`source.${material.source}`)}</span>
        </div>
      </div>
    </article>
  )
}

interface MaterialRowProps {
  material: Material
  picked: boolean
  selectMode?: boolean
  favorited?: boolean
  onTogglePick: () => void
  onToggleFavorite?: () => void
  onOpen: () => void
  /** 列表页批量查询到的摘要状态 */
  summaryItem?: SummaryLookupItem
}

export function MaterialRow({
  material,
  picked,
  selectMode = false,
  favorited = false,
  onTogglePick,
  onToggleFavorite,
  onOpen,
  summaryItem,
}: MaterialRowProps) {
  const { t, i18n } = useTranslation('library')
  const locale = i18n.language

  return (
    <tr
      className={cn(
        'cursor-pointer border-b border-line last:border-0 transition-colors',
        selectMode && picked ? 'bg-info-soft/40' : 'hover:bg-app-surface-2',
      )}
      onClick={() => {
        if (selectMode) onTogglePick()
        else onOpen()
      }}
    >
      {selectMode && (
        <td className="w-9 px-3 py-2.5" onClick={(event) => event.stopPropagation()}>
          <Checkbox checked={picked} onCheckedChange={onTogglePick} />
        </td>
      )}
      <td className="max-w-[380px] px-3 py-2.5">
        <div className="flex items-center gap-1.5">
          {onToggleFavorite && (
            <button
              type="button"
              onClick={(event) => {
                event.stopPropagation()
                onToggleFavorite()
              }}
              title={favorited ? '取消收藏' : '收藏素材'}
              aria-label={favorited ? '取消收藏' : '收藏素材'}
              className={cn(
                'inline-flex h-6 shrink-0 items-center gap-1 rounded border px-1.5 text-[10.5px] font-medium transition-colors',
                favorited
                  ? 'border-amber-500/40 bg-amber-500/15 text-amber-500 hover:bg-amber-500/25'
                  : 'border-line bg-app-surface-2 text-ink-muted hover:border-amber-500/40 hover:text-amber-500',
              )}
            >
              <Star className={cn('h-3 w-3', favorited && 'fill-current')} />
              <span>{favorited ? '已收藏' : '收藏'}</span>
            </button>
          )}
          <span className="truncate text-[12.5px] font-medium text-ink">{material.title}</span>
          {material.type === 'video' &&
            material.local &&
            isVideoFile(material.local_path) &&
            isDataPath(material.local_path) && (
            <SummaryEntry
              path={material.local_path}
              title={material.title}
              item={summaryItem}
              variant="inline"
              className="shrink-0"
            />
          )}
        </div>
        <div className="mt-0.5 truncate font-mono text-[10.5px] text-ink-faint">
          {material.local_path || material.url || material.id}
        </div>
      </td>
      <td className="px-3 py-2.5">
        <Badge variant="secondary" className="max-w-[110px] truncate">
          {material.platform_label}
        </Badge>
      </td>
      <td className="whitespace-nowrap px-3 py-2.5 text-[12px] text-ink-secondary">
        {t(`type.${material.type}`)}
      </td>
      <td className="max-w-[120px] truncate px-3 py-2.5 text-[12px] text-ink-secondary">
        {material.author || '—'}
      </td>
      <td className="max-w-[160px] truncate px-3 py-2.5 text-[11.5px] text-ink-muted">
        {material.batch_label}
      </td>
      <td className="whitespace-nowrap px-3 py-2.5 text-[11.5px]">
        {material.local ? (
          <span className="inline-flex text-good" title={t('card.local')}>
            <CheckCircle2 className="h-3.5 w-3.5" />
          </span>
        ) : (
          <span className="text-ink-faint" title={t('card.notLocal')}>
            —
          </span>
        )}
      </td>
      <td className="whitespace-nowrap px-3 py-2.5 text-[11.5px] text-ink-muted">
        {formatRecordDate(materialDate(material), locale)}
      </td>
    </tr>
  )
}

/**
 * 详情面板里的图片区：单图直接展示，多图带缩略图条，点开进全屏查看器逐张翻。
 */
function ImageGallery({
  title,
  sources,
  icon,
  index,
  onIndexChange,
}: {
  title: string
  sources: string[]
  icon: ReactNode
  index: number
  onIndexChange: (index: number) => void
}) {
  const { t } = useTranslation('library')
  const [broken, setBroken] = useState<string | null>(null)
  const [viewerOpen, setViewerOpen] = useState(false)
  const safeIndex = Math.min(index, sources.length - 1)
  const current = sources[safeIndex]

  if (!current) return <div className={STAGE_CLASS}>{icon}</div>

  return (
    <>
      <div className={STAGE_CLASS}>
        {broken === current ? (
          icon
        ) : (
          <button
            type="button"
            onClick={() => setViewerOpen(true)}
            title={t('detail.viewImage')}
            className="group relative flex w-full cursor-zoom-in items-center justify-center"
          >
            <img
              src={current}
              alt=""
              referrerPolicy="no-referrer"
              onError={() => setBroken(current)}
              className="h-full w-full object-contain"
            />
            <span className="pointer-events-none absolute right-2 top-2 inline-flex items-center gap-1 rounded-md border border-white/20 bg-black/65 px-2 py-1 text-[11.5px] font-medium text-white opacity-0 backdrop-blur-sm transition group-hover:opacity-100">
              <Maximize2 className="h-3.5 w-3.5" />
              {t('detail.viewImage')}
            </span>
            {sources.length > 1 && (
              <span className="pointer-events-none absolute bottom-2 right-2 rounded-md bg-black/70 px-1.5 py-0.5 text-[10.5px] leading-4 tabular-nums text-white">
                {safeIndex + 1} / {sources.length}
              </span>
            )}
          </button>
        )}
      </div>

      {sources.length > 1 && (
        <div className="flex gap-1.5 overflow-x-auto pb-1">
          {sources.map((src, i) => (
            <button
              key={src}
              type="button"
              aria-label={`${i + 1}/${sources.length}`}
              onClick={() => onIndexChange(i)}
              className={cn(
                'shrink-0 overflow-hidden rounded-md border-2 transition',
                i === safeIndex ? 'border-info' : 'border-transparent opacity-70 hover:opacity-100',
              )}
            >
              <img
                src={src}
                alt=""
                loading="lazy"
                referrerPolicy="no-referrer"
                className="h-12 w-12 object-cover"
              />
            </button>
          ))}
        </div>
      )}

      {viewerOpen && (
        <ImageViewer
          srcs={sources}
          index={safeIndex}
          onIndexChange={onIndexChange}
          title={title}
          onClose={() => setViewerOpen(false)}
        />
      )}
    </>
  )
}

function MetricCard({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-lg border border-line bg-app-surface-2 px-3 py-2.5">
      <div className="text-[10.5px] text-ink-muted">{label}</div>
      <div className="num mt-0.5 text-[15px] font-semibold tracking-tight text-ink">{value}</div>
    </div>
  )
}

interface MaterialDetailPanelProps {
  material: Material | null
  favorited: boolean
  busy: boolean
  creatorFollowed?: boolean
  creatorBusy?: boolean
  onToggleCreatorFollow?: () => void
  onClose: () => void
  onReveal: () => void
  onQueue: () => void
  /** 音乐成品没有对应的收藏记录，不传就不显示收藏入口 */
  onFavorite?: () => void
  onDelete: () => void
  onWatermark?: (sourceRef: string) => void
  /** 已落盘的视频才显示「发布」，点击跳到发布页并选中这条作品 */
  onPublish?: () => void
  /** 只重采封面（抖音视频）；不传就没有这个入口 */
  onRefreshCover?: () => void
  refreshingCover?: boolean
  /** 电子书素材：在详情弹窗中点击进入沉浸阅读 */
  onReadEbook?: () => void
}

export function MaterialDetailPanel({
  material,
  favorited,
  busy,
  creatorFollowed = false,
  creatorBusy = false,
  onToggleCreatorFollow,
  onClose,
  onReveal,
  onQueue,
  onFavorite,
  onDelete,
  onWatermark,
  onPublish,
  onRefreshCover,
  refreshingCover = false,
  onReadEbook,
}: MaterialDetailPanelProps) {
  const { t, i18n } = useTranslation('library')
  const { t: tc } = useTranslation('common')
  const { t: ta } = useTranslation('ai')
  const locale = i18n.language
  const videoRef = useRef<HTMLVideoElement | null>(null)
  const tools = useVideoTools({
    videoRef,
    title: material?.title,
    resetKey: material?.id,
  })
  const [fullscreenOpen, setFullscreenOpen] = useState(false)
  const [resumeTime, setResumeTime] = useState(0)
  const [galleryIndex, setGalleryIndex] = useState(0)
  // 摘要就地铺满详情弹窗，不另起一层弹窗；换素材时复位
  const [summaryOpen, setSummaryOpen] = useState(false)
  const [localizeOpen, setLocalizeOpen] = useState(false)
  useEffect(() => {
    setGalleryIndex(0)
    setSummaryOpen(false)
    setLocalizeOpen(false)
  }, [material?.id])
  const open = material !== null
  const preview = material ? materialPreviewUrl(material) : null
  const isVideo = Boolean(material && preview && isVideoFile(material.local_path))
  const localPath = material?.local_path ?? ''
  const pathSupported = Boolean(localPath) && isDataPath(localPath)
  const subtitles = useVideoSubtitles(
    localPath,
    isVideo && Boolean(material?.local) && pathSupported,
  )
  const isAudio = material?.type === 'audio'
  const audioRef = useRef<HTMLAudioElement | null>(null)
  const lyricsBoxRef = useRef<HTMLDivElement | null>(null)
  const lyricLineRefs = useRef<Array<HTMLButtonElement | null>>([])
  const [audioTime, setAudioTime] = useState(0)
  // M2-c1：统一歌词文档；旧后端只返回 {content} 时自动回落逐行解析
  const lyricsQuery = useLyrics(
    material?.local_path ?? '',
    isAudio && Boolean(material?.local_path),
  )
  const lyricLines = useMemo(
    () => lyricsFromDocument(lyricsQuery.data),
    [lyricsQuery.data],
  )
  const hasTrans = lyricLines.some((line) => line.trans)
  const hasRoma = lyricLines.some((line) => line.roma)
  const activeLyric = useMemo(() => {
    let active = -1
    for (let i = 0; i < lyricLines.length; i += 1) {
      if (lyricLines[i].t <= audioTime + 0.15) active = i
      else break
    }
    return active
  }, [lyricLines, audioTime])

  useEffect(() => {
    setAudioTime(0)
    lyricLineRefs.current = []
  }, [material?.id])

  useEffect(() => {
    if (activeLyric < 0) return
    const box = lyricsBoxRef.current
    const line = lyricLineRefs.current[activeLyric]
    if (!box || !line) return
    box.scrollTo({
      top: Math.max(0, line.offsetTop - box.clientHeight / 2 + line.clientHeight / 2),
      behavior: 'smooth',
    })
  }, [activeLyric])
  // 自媒体采集的素材有 note 引用，可以按 note_id 取回随笔记一起采集的评论；
  // 视频站/网页成品没有这条链路，详情里就不出现互动数据与评论区。
  const isSocial = material?.source === 'social'
  const noteId = isSocial && material?.ref?.kind === 'note' ? material.ref.id : null
  const commentsQuery = useRecords<CommentRecord>({
    kind: 'comment',
    platform: material?.platform ?? '',
    noteId: noteId ?? '',
    page: 1,
    pageSize: 20,
    enabled: Boolean(noteId),
  })
  const comments = commentsQuery.data?.items ?? []
  // 图文素材的整组本地图都在 media_paths 里；只有一张或没落盘时退回单图，
  // 未落盘的单图只能用采集时记录的封面（多为平台图床地址，需去掉 Referer 才能取到）。
  const localImages = (material?.media_paths ?? [])
    .map(mediaPreviewUrl)
    .filter((url): url is string => Boolean(url))
  const singleImage = isVideo || isAudio ? '' : (preview ?? material?.cover ?? '')
  const imageSources = localImages.length > 1 ? localImages : singleImage ? [singleImage] : []
  const Icon = material ? TYPE_ICONS[material.type] ?? FileText : FileText
  const safeGalleryIndex = Math.min(galleryIndex, Math.max(0, localImages.length - 1))
  const watermarkRef =
    material?.local &&
    pathSupported &&
    material.type !== 'article' &&
    material.type !== 'audio'
      ? isVideo
        ? material.local_path
        : localImages.length > 0
          ? material.media_paths[safeGalleryIndex] ?? material.local_path
          : material.local_path
      : ''

  const seekAudio = (time: number) => {
    const audio = audioRef.current
    if (!audio) return
    audio.currentTime = time
    setAudioTime(time)
  }

  const handleToggleFullscreen = () => {
    const player = videoRef.current
    setResumeTime(player?.currentTime ?? 0)
    player?.pause()
    void toggleVideoFullscreen(player, () => setFullscreenOpen(true))
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next) {
          setFullscreenOpen(false)
          onClose()
        }
      }}
    >
      <DialogContent
        hideCloseButton
        className={cn(
          'flex max-h-[88vh] w-full flex-col gap-0 overflow-hidden p-0',
          summaryOpen ? 'max-w-[min(960px,92vw)]' : 'max-w-3xl',
        )}
      >
        {summaryOpen && material ? (
          <SummaryPanel
            embedded
            open
            path={material.local_path}
            title={material.title}
            poster={material.cover ?? undefined}
            onClose={() => setSummaryOpen(false)}
          />
        ) : (
          <>
        <DialogHeader className="shrink-0 flex-row items-start justify-between gap-4 border-b border-line px-5 py-3.5">
          <div className="min-w-0 flex-1">
            <DialogTitle className="line-clamp-2 text-[15px] leading-6">
              {material?.title || t('detail.title')}
            </DialogTitle>
            <DialogDescription className="sr-only">{t('detail.title')}</DialogDescription>
            {material && (
              <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-[11.5px] text-ink-muted">
                <Badge variant="secondary">{material.platform_label}</Badge>
                <span>{t(`type.${material.type}`)}</span>
                <span>·</span>
                <span>{t(`source.${material.source}`)}</span>
                {material.author && (
                  <>
                    <span>·</span>
                    <span className="max-w-[180px] truncate">{material.author}</span>
                  </>
                )}
              </div>
            )}
          </div>
          <div className="flex shrink-0 items-center gap-2">
            {material?.url && (
              <Button size="sm" asChild>
                <a href={material.url} target="_blank" rel="noreferrer noopener">
                  {t('detail.openLink', { defaultValue: '打开原内容' })}
                  <ExternalLink className="h-3.5 w-3.5" />
                </a>
              </Button>
            )}
            <Button variant="outline" size="sm" onClick={onClose}>
              {tc('action.close')}
            </Button>
          </div>
        </DialogHeader>

        {material && (
          <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-5 py-4">
            {isAudio ? (
              <div className="flex flex-col items-center gap-4 rounded-xl border border-line bg-app-surface-2 px-5 py-6">
                {material.cover ? (
                  <img
                    src={material.cover}
                    alt=""
                    className="h-40 w-40 rounded-xl border border-line object-cover shadow-card"
                  />
                ) : (
                  <span className="flex h-40 w-40 items-center justify-center rounded-xl border border-line bg-app-surface-3 text-ink-faint">
                    <Music2 className="h-12 w-12" />
                  </span>
                )}
                {preview ? (
                  <div className="w-full max-w-[520px] space-y-3">
                    <audio
                      ref={audioRef}
                      src={preview}
                      controls
                      preload="metadata"
                      className="w-full"
                      onTimeUpdate={(event) => setAudioTime(event.currentTarget.currentTime)}
                    />
                    <div className="overflow-hidden rounded-lg border border-line bg-app-surface text-left">
                      <div className="flex items-center justify-between gap-2 border-b border-line px-3 py-1.5">
                        <span className="text-[11px] font-medium text-ink-secondary">
                          {t('detail.lyrics')}
                        </span>
                        <span
                          className="truncate text-[10.5px] text-ink-faint"
                          title={t('detail.lyricsHint')}
                          data-lyric-mode={
                            lyricLines.length === 0
                              ? 'none'
                              : lyricsQuery.data?.has_word_timing
                                ? 'word'
                                : 'line'
                          }
                          data-lyric-extras={[hasTrans ? 'trans' : '', hasRoma ? 'roma' : ''].filter(Boolean).join(',')}
                        >
                          {lyricsQuery.data?.has_word_timing ? `${t('detail.wordLyrics')} · ` : ''}
                          {hasTrans ? `${t('detail.translated')} · ` : ''}
                          {hasRoma ? `${t('detail.romanized')} · ` : ''}
                          {t('detail.lyricsHint')}
                        </span>
                      </div>
                      <div
                        ref={lyricsBoxRef}
                        className="max-h-[200px] min-h-[88px] overflow-y-auto px-2 py-2"
                      >
                        {lyricsQuery.isLoading ? (
                          <p className="flex items-center justify-center gap-1.5 py-8 text-[12px] text-ink-muted">
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            {t('detail.lyricsLoading')}
                          </p>
                        ) : lyricLines.length === 0 ? (
                          <p className="py-8 text-center text-[12px] text-ink-muted">
                            {t('detail.lyricsEmpty')}
                          </p>
                        ) : (
                          <div className="flex flex-col gap-0.5">
                            {lyricLines.map((line, lineIndex) => (
                              <button
                                key={`${line.t}-${lineIndex}`}
                                ref={(node) => {
                                  lyricLineRefs.current[lineIndex] = node
                                }}
                                type="button"
                                onClick={() => seekAudio(line.t)}
                                className={cn(
                                  'block w-full rounded-md px-2.5 py-1 text-left text-[12.5px] leading-relaxed transition-colors',
                                  lineIndex === activeLyric
                                    ? 'bg-app-surface-3 font-semibold text-ink'
                                    : 'text-ink-muted hover:bg-app-surface-3/60 hover:text-ink',
                                )}
                              >
                                <LyricLineContent line={line} currentTime={audioTime} />
                              </button>
                            ))}
                          </div>
                        )}
                      </div>
                    </div>
                  </div>
                ) : (
                  <p className="text-[12px] text-ink-muted">{t('detail.notLocalHint')}</p>
                )}
              </div>
            ) : material.type === 'article' && material.ref?.kind === 'note' && material.ref.id ? (
              // 文章类素材正文里自带图片和视频，不再重复渲染顶部媒体区
              <section>
                <h3 className="mb-2 text-[11.5px] font-medium text-ink-secondary">
                  {t('detail.body')}
                </h3>
                <ArticleBody platform={material.ref.platform} noteId={material.ref.id} />
              </section>
            ) : (
              <>
                {preview && isVideo && imageSources.length === 0 ? (
                  <div className="space-y-2.5">
                    <div className={STAGE_CLASS}>
                      <video
                        ref={videoRef}
                        src={preview}
                        controls
                        controlsList="nofullscreen"
                        playsInline
                        preload="metadata"
                        onDoubleClick={handleToggleFullscreen}
                        className={
                          'h-full w-full bg-black object-contain ' +
                          (tools.mirrored ? 'scale-x-[-1]' : '')
                        }
                      >
                        {subtitles.tracks.map((track) => (
                          <track
                            key={track.key}
                            kind="subtitles"
                            src={track.src}
                            srcLang={track.lang}
                            label={track.label}
                            default={track.default}
                          />
                        ))}
                      </video>
                      <div className="absolute right-2.5 top-2.5 z-10 flex items-center gap-1.5">
                        <VideoToolbar
                          mirrored={tools.mirrored}
                          playbackRate={tools.playbackRate}
                          isRecording={tools.isRecording}
                          recordSeconds={tools.recordSeconds}
                          pipActive={tools.pipActive}
                          onScreenshot={tools.takeScreenshot}
                          onToggleRecord={tools.toggleRecording}
                          onCycleRate={tools.cycleRate}
                          onToggleMirror={tools.toggleMirror}
                          onTogglePip={() => void tools.togglePip()}
                          allowRate
                        />
                        <button
                          type="button"
                          onClick={handleToggleFullscreen}
                          title={t('detail.fullscreen', { defaultValue: '全屏播放' })}
                          className="inline-flex items-center gap-1 rounded-lg border border-white/20 bg-black/60 px-2.5 py-1.5 text-[11.5px] font-medium text-white backdrop-blur-sm transition hover:bg-black/80"
                        >
                          <Maximize2 className="h-3.5 w-3.5" />
                          <span>{t('detail.fullscreen', { defaultValue: '全屏' })}</span>
                        </button>
                      </div>
                    </div>
                    <VideoProgressBar videoRef={videoRef} srcKey={material.id} />
                  </div>
                ) : (
                  <ImageGallery
                    key={material.id}
                    title={material.title}
                    sources={imageSources}
                    icon={<Icon className="h-10 w-10 text-white/85" />}
                    index={safeGalleryIndex}
                    onIndexChange={setGalleryIndex}
                  />
                )}

                {fullscreenOpen && isVideo && preview && (
                  <VideoStage
                    src={preview}
                    title={material.title || t('detail.title')}
                    startTime={resumeTime}
                    tracks={subtitles.tracks}
                    exitLabel={t('detail.exitFullscreen', { defaultValue: '退出全屏' })}
                    onClose={() => setFullscreenOpen(false)}
                  />
                )}
              </>
            )}

            {isSocial && (
              <section>
                <h3 className="mb-2 text-[11.5px] font-medium text-ink-secondary">
                  {t('detail.stats')}
                </h3>
                <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                  <MetricCard
                    label={t('detail.likes')}
                    value={formatNumber(material.stats.likes, locale)}
                  />
                  <MetricCard
                    label={t('detail.comments')}
                    value={formatNumber(material.stats.comments, locale)}
                  />
                  <MetricCard
                    label={t('detail.collected')}
                    value={formatNumber(material.stats.collected, locale)}
                  />
                  <MetricCard
                    label={t('detail.shares')}
                    value={formatNumber(material.stats.shares, locale)}
                  />
                </div>
              </section>
            )}

            {isSocial && noteId && (
              <section>
                <div className="flex items-center justify-between gap-3">
                  <h3 className="text-[11.5px] font-medium text-ink-secondary">
                    {t('detail.comments')}
                  </h3>
                  {commentsQuery.isSuccess && (
                    <span className="num text-[10.5px] text-ink-faint">
                      {t('detail.commentsCaptured', {
                        count: commentsQuery.data?.total_captured ?? commentsQuery.data?.total ?? 0,
                        defaultValue: `已采集 ${commentsQuery.data?.total_captured ?? commentsQuery.data?.total ?? 0} 条`,
                      })}
                    </span>
                  )}
                </div>
                <div className="mt-2">
                  {commentsQuery.isLoading ? (
                    <p className="py-3 text-[12px] text-ink-muted">{t('loading')}</p>
                  ) : commentsQuery.isError ? (
                    <p className="py-2 text-[12px] text-ink-muted">
                      {t('detail.commentsError', { defaultValue: '评论加载失败' })}
                    </p>
                  ) : comments.length === 0 ? (
                    <div className="rounded-lg border border-dashed border-line px-4 py-5 text-center">
                      <p className="text-[12px] text-ink-muted">
                        {t('detail.commentsEmpty', { defaultValue: '未采集到该内容的评论' })}
                      </p>
                    </div>
                  ) : (
                    <ExpandableCommentThreadList
                      comments={comments}
                      locale={locale}
                      likesLabel={t('detail.likes')}
                    />
                  )}
                </div>
              </section>
            )}

            <dl className="grid grid-cols-[76px_1fr] gap-x-3 gap-y-2 text-[12px]">
              <dt className="text-ink-faint">{t('detail.collectedAt')}</dt>
              <dd className="text-ink-secondary">{formatRecordDate(materialDate(material), locale)}</dd>

              {material.published_at ? (
                <>
                  <dt className="text-ink-faint">{t('detail.publishedAt')}</dt>
                  <dd className="text-ink-secondary">
                    {formatRecordDate(material.published_at, locale)}
                  </dd>
                </>
              ) : null}

              <dt className="text-ink-faint">{t('detail.batch')}</dt>
              <dd className="break-words text-ink-secondary">{material.batch_label || '—'}</dd>

              <dt className="text-ink-faint">{t('detail.url')}</dt>
              <dd className="break-all text-ink-secondary">
                {material.url ? (
                  <a
                    href={material.url}
                    target="_blank"
                    rel="noreferrer noopener"
                    className="inline-flex items-start gap-1 text-info hover:underline"
                  >
                    <span className="break-all">{material.url}</span>
                    <ExternalLink className="mt-0.5 h-3 w-3 shrink-0" />
                  </a>
                ) : (
                  '—'
                )}
              </dd>

              <dt className="text-ink-faint">{t('detail.localPath')}</dt>
              <dd className="break-all text-ink-secondary">
                {material.local ? (
                  <code className="font-mono text-[11.5px]">{material.local_path}</code>
                ) : (
                  <span className="text-ink-faint">{t('detail.notLocalHint')}</span>
                )}
              </dd>

              {material.size && (
                <>
                  <dt className="text-ink-faint">{t('detail.size')}</dt>
                  <dd className="text-ink-secondary">{formatBytes(material.size)}</dd>
                </>
              )}
            </dl>
          </div>
        )}

        <DialogFooter className="shrink-0 flex-row items-center justify-between gap-2 border-t border-line bg-app-surface px-5 py-3 sm:justify-between">
          {material && (
            <>
              <div className="flex flex-wrap items-center gap-1.5">
                {watermarkRef && onWatermark && (
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={busy}
                    title={t('detail.watermarkHint', { defaultValue: '框出水印位置，另存一份成品' })}
                    onClick={() => onWatermark(watermarkRef)}
                  >
                    <Eraser className="h-3.5 w-3.5" />
                    {t('detail.removeWatermark', { defaultValue: '去水印' })}
                  </Button>
                )}
                {onReadEbook && (
                  <Button
                    size="sm"
                    disabled={busy}
                    onClick={onReadEbook}
                  >
                    <BookOpen className="h-3.5 w-3.5" />
                    开始阅读
                  </Button>
                )}
                {(isVideo || isAudio) && material.local && material.local_path && pathSupported && (
                  <MediaOutputsAction
                    path={material.local_path}
                    target={{ source_kind: 'material', source_ref: material.local_path }}
                    audioOnly={isAudio}
                    title={material.title || undefined}
                    platform={material.platform}
                    url={material.url}
                    disabled={busy}
                    onFinished={() => void subtitles.refresh()}
                  />
                )}
                {(isVideo || isAudio) && material.local && material.local_path && pathSupported && (
                  <TtsAction
                    path={material.local_path}
                    target={{ source_kind: 'material', source_ref: material.local_path }}
                    title={material.title || undefined}
                    disabled={busy}
                  />
                )}
                {isVideo && material.local && pathSupported && (
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={busy || !material.local_path}
                    title={ta('summary.hint')}
                    onClick={() => {
                      videoRef.current?.pause()
                      audioRef.current?.pause()
                      setSummaryOpen(true)
                    }}
                  >
                    <Sparkles className="h-3.5 w-3.5" />
                    {ta('summary.entry')}
                  </Button>
                )}
                {onRefreshCover && (
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={busy || refreshingCover}
                    title={t('detail.refreshCoverHint', {
                      defaultValue: '只重新下载这条视频的封面，不重下整个视频',
                    })}
                    onClick={onRefreshCover}
                  >
                    {refreshingCover ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <RefreshCw className="h-3.5 w-3.5" />
                    )}
                    {refreshingCover
                      ? t('detail.refreshingCover', { defaultValue: '正在重采封面…' })
                      : t('detail.refreshCover', { defaultValue: '重新采集封面' })}
                  </Button>
                )}
                {material.local && (
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={busy}
                    title={t('detail.openHint')}
                    onClick={onReveal}
                  >
                    <FolderOpen className="h-3.5 w-3.5" />
                    {t('detail.openFolder')}
                  </Button>
                )}
                <Button
                  size="sm"
                  variant="outline"
                  disabled={busy}
                  onClick={async () => {
                    try {
                      const { blob, filename } = await semanticApi.exportMarkdown({
                        items: [material as unknown as Record<string, unknown>],
                        include_frontmatter: true,
                      })
                      triggerBlobDownload(blob, filename)
                      toast.success(`已导出 ${filename}`)
                    } catch {
                      toast.error('导出 Markdown 失败')
                    }
                  }}
                >
                  <FileText className="h-3.5 w-3.5" />
                  导出 MD
                </Button>
                {material.local && isVideoFile(material.local_path) && (
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={busy}
                    onClick={() => setLocalizeOpen(true)}
                  >
                    <Languages className="h-3.5 w-3.5" />
                    一键译制
                  </Button>
                )}
                {!material.local && Boolean(material.url) && (
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={busy}
                    title={t('detail.fetchHint')}
                    onClick={onQueue}
                  >
                    <Download className="h-3.5 w-3.5" />
                    {t('detail.fetch')}
                  </Button>
                )}
                {onFavorite && (
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={busy}
                    onClick={onFavorite}
                    className={cn(
                      favorited && 'border-amber-500/50 bg-amber-500/15 text-amber-500 hover:bg-amber-500/25',
                    )}
                  >
                    {busy ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Star className={cn('h-3.5 w-3.5', favorited && 'fill-current')} />
                    )}
                    {favorited ? t('detail.unfavorite', { defaultValue: '取消收藏' }) : t('detail.favorite', { defaultValue: '加入收藏' })}
                  </Button>
                )}
                {onToggleCreatorFollow && (
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={busy || creatorBusy}
                    onClick={onToggleCreatorFollow}
                    className={cn(
                      creatorFollowed && 'border-sky-500/50 bg-sky-500/15 text-sky-400 hover:bg-sky-500/25',
                    )}
                  >
                    {creatorBusy ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : creatorFollowed ? (
                      <UserCheck className="h-3.5 w-3.5" />
                    ) : (
                      <UserPlus className="h-3.5 w-3.5" />
                    )}
                    {creatorBusy
                      ? '解析创作者中…'
                      : creatorFollowed
                        ? '已收藏创作者'
                        : '收藏创作者'}
                  </Button>
                )}
                {onPublish && isVideo && material.local && material.local_path && (
                  <Button
                    size="sm"
                    disabled={busy}
                    title={t('detail.publishHint', {
                      defaultValue: '跳转到发布页并选中这条视频',
                    })}
                    onClick={onPublish}
                  >
                    <Send className="h-3.5 w-3.5" />
                    {t('detail.publish', { defaultValue: '发布' })}
                  </Button>
                )}
              </div>

              <Button
                size="sm"
                variant="ghost"
                className="ml-auto shrink-0 text-bad hover:bg-bad-soft hover:text-bad"
                disabled={busy}
                onClick={onDelete}
              >
                <Trash2 className="h-3.5 w-3.5" />
                {t('detail.delete')}
              </Button>
            </>
          )}
          {/* 这个弹窗顶部被视频工具条占满，右上角那个 × 会压在「画中画 / 全屏」上，
              所以一直 hideCloseButton 关掉它。但页脚里又只有删除，等于整屏没有
              任何关闭落点，只剩 ESC / 点遮罩——必须补一个常显的关闭按钮。
              它放在 material 判空之外：没素材时页脚什么都不剩，更该留出口。 */}
          <Button
            size="sm"
            variant="outline"
            className={cn('shrink-0', !material && 'ml-auto')}
            onClick={onClose}
          >
            <X className="h-3.5 w-3.5" />
            {t('detail.close')}
          </Button>
        </DialogFooter>
          </>
        )}
      </DialogContent>
      <VideoLocalizeDialog
        open={localizeOpen}
        onOpenChange={setLocalizeOpen}
        mediaPath={localPath}
        title={material?.title ?? ''}
      />
    </Dialog>
  )
}
