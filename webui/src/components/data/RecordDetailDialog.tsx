import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import {
  ArrowLeft,
  ArrowRight,
  ChevronDown,
  ChevronUp,
  Copy,
  Download,
  Eraser,
  ExternalLink,
  FolderOpen,
  ListVideo,
  Loader2,
  Maximize2,
  RefreshCw,
  Send,
  Sparkles,
  Star,
  UserCheck,
  UserPlus,
} from 'lucide-react'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { VideoStage } from '@/components/ui/video-stage'
import { VideoProgressBar } from '@/components/ui/video-progress-bar'
import { VideoToolbar } from '@/components/ui/video-toolbar'
import { useVideoTools } from '@/hooks/useVideoTools'
import { ImageViewer } from '@/components/library/ImageViewer'
import { MediaOutputsAction } from '@/components/library/mediaOutputs/MediaOutputsAction'
import { SummaryPanel } from '@/components/summary/SummaryDialog'
import { formatBytes, formatNumber, formatRecordDate } from '@/lib/format'
import { cn } from '@/lib/utils'
import { toggleVideoFullscreen } from '@/lib/videoFullscreen'
import { useRecords } from '@/hooks/useCrawler'
import { useDraggableDialog } from '@/hooks/useDraggableDialog'
import { useVideoSubtitles } from '@/hooks/useVideoSubtitles'
import { PopoutPlayerButton } from '@/components/player/PopoutPlayerButton'
import type { CommentRecord, NoteRecord } from '@/types/crawler'

const COMMENT_PAGE_SIZE = 10

function safeUrl(value: string): string | null {
  return /^https?:\/\//i.test(value) ? value : null
}

// Some clips are exported with black bars baked into a tall canvas. Only those
// fill the player height with object-cover; real portrait clips keep contain.
function hasBakedLetterbox(video: HTMLVideoElement): boolean {
  if (!video.videoWidth || !video.videoHeight || video.readyState < 2) return false
  const size = 32
  const canvas = document.createElement('canvas')
  canvas.width = size
  canvas.height = size
  const context = canvas.getContext('2d', { willReadFrequently: true })
  if (!context) return false
  try {
    context.drawImage(video, 0, 0, size, size)
    const { data } = context.getImageData(0, 0, size, size)
    const isBlackRow = (row: number) => {
      for (let column = 0; column < size; column += 1) {
        const offset = (row * size + column) * 4
        if (data[offset] > 24 || data[offset + 1] > 24 || data[offset + 2] > 24) return false
      }
      return true
    }
    let top = 0
    while (top < size && isBlackRow(top)) top += 1
    let bottom = size - 1
    while (bottom >= top && isBlackRow(bottom)) bottom -= 1
    if (bottom < top) return false
    return (top + (size - 1 - bottom)) / size >= 0.2
  } catch {
    return false
  }
}

function CopyButton({ value, label }: { value: string; label: string }) {
  const { t } = useTranslation('common')

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(value)
      toast.success(t('action.copied'))
    } catch {
      toast.error(t('toast.copyFailed'))
    }
  }

  return (
    <button
      type="button"
      onClick={handleCopy}
      title={label}
      aria-label={label}
      className="inline-flex h-5 w-5 flex-shrink-0 items-center justify-center rounded text-ink-faint transition-colors hover:bg-app-surface-3 hover:text-ink"
    >
      <Copy className="h-3 w-3" />
    </button>
  )
}

function Metric({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-lg border border-line bg-app-surface-2 px-3 py-2.5">
      <div className="text-[10.5px] text-ink-muted">{label}</div>
      <div className="num mt-0.5 text-[15px] font-semibold tracking-tight text-ink">{value}</div>
    </div>
  )
}

function MetaRow({
  label,
  value,
  mono,
  copy,
}: {
  label: string
  value: string
  mono?: boolean
  copy?: boolean
}) {
  if (!value) return null
  return (
    <div className="flex items-start justify-between gap-4 py-1.5">
      <span className="flex-shrink-0 text-[11.5px] text-ink-muted">{label}</span>
      <span className="flex min-w-0 items-center justify-end gap-1.5 text-right">
        <span
          className={cn(
            'break-all text-[12px] leading-5 text-ink-secondary',
            mono && 'font-mono text-[11px]',
          )}
        >
          {value}
        </span>
        {copy && <CopyButton value={value} label={label} />}
      </span>
    </div>
  )
}

function RawJson({ label, value }: { label: string; value: Record<string, unknown> }) {
  return (
    <details className="rounded-lg border border-line bg-app-surface-2">
      <summary className="cursor-pointer select-none px-3.5 py-2.5 text-[11.5px] font-medium text-ink-secondary">
        {label}
      </summary>
      <pre className="max-h-56 overflow-auto border-t border-line px-3.5 py-3 font-mono text-[11px] leading-5 text-ink-secondary">
        {JSON.stringify(value, null, 2)}
      </pre>
    </details>
  )
}

function MediaThumb({
  src,
  index,
  onOpen,
}: {
  src: string
  index: number
  onOpen: (index: number) => void
}) {
  const [failed, setFailed] = useState(false)
  if (failed) return null
  return (
    <button
      type="button"
      onClick={() => onOpen(index)}
      className="relative aspect-square cursor-zoom-in overflow-hidden rounded-lg border border-line bg-app-surface-3"
      title={`Media ${index + 1}`}
    >
      <img
        src={src}
        alt=""
        loading="lazy"
        referrerPolicy="no-referrer"
        onError={() => setFailed(true)}
        className="h-full w-full object-cover transition-transform duration-200 hover:scale-[1.03]"
      />
    </button>
  )
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section>
      <h3 className="text-[11.5px] font-medium text-ink-secondary">{title}</h3>
      <div className="mt-2">{children}</div>
    </section>
  )
}

export function buildCommentThreads(rawComments: CommentRecord[]): CommentRecord[] {
  if (!rawComments || rawComments.length === 0) return []
  // 若后端已聚合好 replies 且不含散落的子评论，直接规范化返回
  const hasSeparateChildRows = rawComments.some(
    (c) => Boolean(c.parent_id && c.parent_id !== '0' && c.parent_id !== c.id),
  )
  if (!hasSeparateChildRows) {
    return rawComments.map((c) => ({
      ...c,
      replies: Array.isArray(c.replies) ? c.replies : [],
    }))
  }

  const topList: CommentRecord[] = []
  const topMap = new Map<string, CommentRecord>()
  const replyBuckets = new Map<string, CommentRecord[]>()
  const orphans: CommentRecord[] = []

  for (const item of rawComments) {
    const pid = (item.parent_id || '').trim()
    if (!pid || pid === '0' || pid === item.id) {
      const copy: CommentRecord = {
        ...item,
        replies: Array.isArray(item.replies) ? [...item.replies] : [],
      }
      topList.push(copy)
      topMap.set(copy.id, copy)
    } else {
      const bucket = replyBuckets.get(pid) ?? []
      bucket.push(item)
      replyBuckets.set(pid, bucket)
    }
  }

  for (const [pid, list] of replyBuckets.entries()) {
    const parent = topMap.get(pid)
    if (parent) {
      const existingIds = new Set((parent.replies ?? []).map((r) => r.id))
      for (const r of list) {
        if (!existingIds.has(r.id)) {
          parent.replies = [...(parent.replies ?? []), r]
          existingIds.add(r.id)
        }
      }
    } else {
      orphans.push(...list)
    }
  }

  if (orphans.length > 0) {
    if (topList.length > 0) {
      const first = topList[0]
      const existingIds = new Set((first.replies ?? []).map((r) => r.id))
      for (const r of orphans) {
        if (!existingIds.has(r.id)) {
          first.replies = [...(first.replies ?? []), r]
          existingIds.add(r.id)
        }
      }
    } else {
      for (const r of orphans) {
        topList.push({ ...r, replies: [] })
      }
    }
  }

  return topList
}

export function ExpandableCommentThreadList({
  comments,
  locale,
  likesLabel = '赞',
  noContentLabel = '—',
}: {
  comments: CommentRecord[]
  locale: string
  likesLabel?: string
  noContentLabel?: string
}) {
  const threads = useMemo(() => buildCommentThreads(comments), [comments])
  const [expandedIds, setExpandedIds] = useState<Record<string, boolean>>({})
  const [visibleCountMap, setVisibleCountMap] = useState<Record<string, number>>({})

  const commentsWithReplies = useMemo(
    () => threads.filter((c) => (c.replies?.length ?? 0) > 0),
    [threads],
  )
  const totalReplies = useMemo(
    () => threads.reduce((acc, c) => acc + (c.replies?.length ?? 0), 0),
    [threads],
  )
  const allExpanded =
    commentsWithReplies.length > 0 &&
    commentsWithReplies.every((c) => Boolean(expandedIds[c.id]))

  const handleToggleAll = () => {
    if (allExpanded) {
      setExpandedIds({})
    } else {
      const nextExpanded: Record<string, boolean> = {}
      const nextVisible: Record<string, number> = { ...visibleCountMap }
      for (const c of commentsWithReplies) {
        nextExpanded[c.id] = true
        nextVisible[c.id] = Math.max(nextVisible[c.id] ?? 3, c.replies?.length ?? 3)
      }
      setExpandedIds(nextExpanded)
      setVisibleCountMap(nextVisible)
    }
  }

  const handleExpandOne = (commentId: string) => {
    setExpandedIds((prev) => ({ ...prev, [commentId]: true }))
    setVisibleCountMap((prev) => ({
      ...prev,
      [commentId]: Math.max(prev[commentId] ?? 0, 3),
    }))
  }

  const handleShowMore = (commentId: string, totalLen: number) => {
    setVisibleCountMap((prev) => ({
      ...prev,
      [commentId]: Math.min(totalLen, (prev[commentId] ?? 3) + 5),
    }))
  }

  const handleCollapseOne = (commentId: string) => {
    setExpandedIds((prev) => ({ ...prev, [commentId]: false }))
  }

  return (
    <div className="space-y-2">
      {commentsWithReplies.length > 0 && (
        <div className="flex items-center justify-between px-1">
          <span className="text-[11px] text-ink-muted">
            共 {threads.length} 条主评 · {totalReplies} 条二级回复
          </span>
          <button
            type="button"
            onClick={handleToggleAll}
            className="inline-flex items-center gap-1 rounded-full bg-app-surface-3 px-2.5 py-0.5 text-[11px] font-medium text-ink-secondary transition hover:bg-app-surface-2 hover:text-ink"
          >
            <span>{allExpanded ? '全部收起' : '全部展开'}</span>
            {allExpanded ? (
              <ChevronUp className="h-3 w-3" />
            ) : (
              <ChevronDown className="h-3 w-3" />
            )}
          </button>
        </div>
      )}

      <div className="divide-y divide-line rounded-lg border border-line bg-app-surface-1">
        {threads.map((comment) => {
          const replies = comment.replies ?? []
          const replyCount = replies.length
          const isExpanded = Boolean(expandedIds[comment.id])
          const visibleCount = Math.min(
            replyCount,
            Math.max(3, visibleCountMap[comment.id] ?? 3),
          )
          const visibleReplies = replies.slice(0, visibleCount)
          const remainingCount = Math.max(0, replyCount - visibleCount)

          return (
            <div key={comment.id} className="px-3.5 py-3">
              {/* 一级主评头部与正文 */}
              <div className="flex items-start gap-2.5">
                <div className="mt-0.5 flex h-6 w-6 flex-shrink-0 items-center justify-center rounded-full bg-app-surface-3 text-[11px] font-semibold text-ink-secondary">
                  {(comment.author || '用').trim().slice(0, 1).toUpperCase()}
                </div>
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="font-medium text-ink-secondary">
                        {comment.author || '—'}
                      </span>
                      {comment.ip_location && (
                        <span className="text-[10.5px] text-ink-faint">
                          · 📍{comment.ip_location}
                        </span>
                      )}
                      {comment.published_at && (
                        <span className="text-[10.5px] text-ink-faint">
                          · {formatRecordDate(comment.published_at, locale)}
                        </span>
                      )}
                    </div>
                    <span className="num text-[10.5px] text-ink-faint">
                      ♥ {formatNumber(comment.likes, locale)} {likesLabel}
                    </span>
                  </div>

                  <p className="mt-1 whitespace-pre-wrap text-[12.5px] leading-6 text-ink">
                    {comment.content || noContentLabel}
                  </p>

                  {/* 抖音 / 小红书风格二级评论折叠与展开区 */}
                  {replyCount > 0 ? (
                    !isExpanded ? (
                      <button
                        type="button"
                        onClick={() => handleExpandOne(comment.id)}
                        className="mt-2 inline-flex items-center gap-1.5 text-[11.5px] font-medium text-ink-muted transition hover:text-ink"
                      >
                        <span className="inline-block h-[1px] w-4 bg-line" />
                        <span>展开 {replyCount} 条回复</span>
                        <ChevronDown className="h-3 w-3" />
                      </button>
                    ) : (
                      <div className="mt-2.5 space-y-2.5 border-l-2 border-line pl-3">
                        {visibleReplies.map((reply) => (
                          <div
                            key={reply.id}
                            className="rounded-md bg-app-surface-2/75 px-2.5 py-2"
                          >
                            <div className="flex flex-wrap items-center justify-between gap-1.5 text-[10.5px]">
                              <div className="flex flex-wrap items-center gap-1">
                                <span className="font-medium text-ink-secondary">
                                  {reply.author || '匿名用户'}
                                </span>
                                <span className="rounded bg-app-surface-3 px-1 py-0.2 text-[9.5px] text-ink-muted">
                                  二级
                                </span>
                                {reply.reply_to && (
                                  <span className="text-ink-faint">
                                    ▸ 回复 @{reply.reply_to}
                                  </span>
                                )}
                                {reply.ip_location && (
                                  <span className="text-ink-faint">
                                    · 📍{reply.ip_location}
                                  </span>
                                )}
                                {reply.published_at && (
                                  <span className="text-ink-faint">
                                    · {formatRecordDate(reply.published_at, locale)}
                                  </span>
                                )}
                              </div>
                              <span className="num text-ink-faint">
                                ♥ {formatNumber(reply.likes, locale)}
                              </span>
                            </div>
                            <p className="mt-1 whitespace-pre-wrap text-[12px] leading-5 text-ink">
                              {reply.content || noContentLabel}
                            </p>
                          </div>
                        ))}

                        <div className="flex items-center gap-4 pt-0.5">
                          {remainingCount > 0 && (
                            <button
                              type="button"
                              onClick={() => handleShowMore(comment.id, replyCount)}
                              className="inline-flex items-center gap-1.5 text-[11.5px] font-medium text-ink-muted transition hover:text-ink"
                            >
                              <span className="inline-block h-[1px] w-4 bg-line" />
                              <span>展开更多回复（剩余 {remainingCount} 条）</span>
                              <ChevronDown className="h-3 w-3" />
                            </button>
                          )}
                          <button
                            type="button"
                            onClick={() => handleCollapseOne(comment.id)}
                            className="inline-flex items-center gap-1 text-[11.5px] font-medium text-ink-faint transition hover:text-ink-secondary"
                          >
                            {remainingCount === 0 && (
                              <span className="inline-block h-[1px] w-3.5 bg-line" />
                            )}
                            <span>{remainingCount > 0 ? '收起' : '收起回复'}</span>
                            <ChevronUp className="h-3 w-3" />
                          </button>
                        </div>
                      </div>
                    )
                  ) : (
                    comment.sub_count > 0 && (
                      <div className="mt-1 text-[10.5px] text-ink-faint">
                        共 {formatNumber(comment.sub_count, locale)} 条关联子评（开启「抓取二级评论」可拉取完整回复）
                      </div>
                    )
                  )}
                </div>
              </div>
            </div>
          )
        })}
      </div>
    </div>
  )
}

export function NoteComments({ note }: { note: NoteRecord }) {
  const { t, i18n } = useTranslation('data')
  const { t: tc } = useTranslation('common')
  const locale = i18n.language
  const [page, setPage] = useState(1)
  const commentsQuery = useRecords<CommentRecord>({
    kind: 'comment',
    platform: note.platform,
    noteId: note.id,
    page,
    pageSize: COMMENT_PAGE_SIZE,
  })
  const comments = commentsQuery.data?.items ?? []
  const total = commentsQuery.data?.total ?? 0
  const totalCaptured = commentsQuery.data?.total_captured ?? total
  const totalPages = Math.max(1, Math.ceil(total / COMMENT_PAGE_SIZE))

  return (
    <section>
      <div className="flex items-center justify-between gap-3">
        <h3 className="text-[11.5px] font-medium text-ink-secondary">{t('detail.comments')}</h3>
        {commentsQuery.isSuccess && (
          <span className="num text-[10.5px] text-ink-faint">
            {t('detail.commentsCaptured', { count: totalCaptured })}
          </span>
        )}
      </div>

      <div className="mt-2">
        {commentsQuery.isLoading ? (
          <p className="py-3 text-[12px] text-ink-muted">{t('loading')}</p>
        ) : commentsQuery.isError ? (
          <div className="flex items-center gap-2 py-2">
            <p className="text-[12px] text-ink-muted">{t('detail.commentsError')}</p>
            <Button variant="outline" size="sm" onClick={() => void commentsQuery.refetch()}>
              {tc('action.retry')}
            </Button>
          </div>
        ) : total === 0 ? (
          <div className="rounded-lg border border-dashed border-line px-4 py-5 text-center">
            <p className="text-[12px] text-ink-muted">{t('detail.commentsEmpty')}</p>
            {note.comments > 0 && (
              <p className="mt-1 text-[10.5px] text-ink-faint">{t('detail.commentsEmptyHint')}</p>
            )}
          </div>
        ) : (
          <>
            <ExpandableCommentThreadList
              comments={comments}
              locale={locale}
              likesLabel={t('table.likes')}
              noContentLabel={t('detail.noContent')}
            />

            {totalPages > 1 && (
              <div className="mt-2 flex items-center justify-between">
                <span className="text-[11px] text-ink-muted">
                  {t('pagination.page', { page, pages: totalPages })}
                </span>
                <div className="flex items-center gap-1.5">
                  <Button
                    variant="outline"
                    size="icon"
                    className="h-6 w-6"
                    onClick={() => setPage((current) => Math.max(1, current - 1))}
                    disabled={page <= 1}
                    aria-label={t('pagination.prev')}
                    title={t('pagination.prev')}
                  >
                    <ArrowLeft className="h-3 w-3" />
                  </Button>
                  <Button
                    variant="outline"
                    size="icon"
                    className="h-6 w-6"
                    onClick={() => setPage((current) => Math.min(totalPages, current + 1))}
                    disabled={page >= totalPages}
                    aria-label={t('pagination.next')}
                    title={t('pagination.next')}
                  >
                    <ArrowRight className="h-3 w-3" />
                  </Button>
                </div>
              </div>
            )}
          </>
        )}
      </div>
    </section>
  )
}

export interface ContentFavoriteControl {
  active: boolean
  busy: boolean
  onToggle: (note: NoteRecord) => void
}

/** 创作者维度的两个按钮：只有处在创作者上下文里（收藏页）才有 */
export interface NoteDetailCreatorActions {
  followed: boolean
  busy?: boolean
  /** 正在回平台解析作者：只有被点的那个按钮换文案 */
  pending?: 'posts' | 'follow' | null
  /** 解析失败的原因：就地贴在按钮下面 */
  error?: string
  onShowPosts: () => void
  onToggleFollow: () => void
}

/** 底部操作栏的可选能力，与「采集结果」的素材详情保持一致 */
export interface NoteDetailActions {
  creator?: NoteDetailCreatorActions
  /** 删除/水印等长操作进行中，禁用整排按钮 */
  busy?: boolean
  /** 有本地文件时才给 */
  onReveal?: () => void
  /** 有本地文件时才给 */
  onWatermark?: () => void
  /** 有本地视频时才给：跳发布页并选中这条 */
  onPublish?: () => void
  /** 只重采封面（抖音且已下载到本地）；不传就没有这个入口 */
  onRefreshCover?: () => void
  refreshingCover?: boolean
  /** 打开文件夹之类失败时的原因：就地贴在底部栏左侧 */
  error?: string
}

interface NoteDetailDialogProps {
  note: NoteRecord | null
  onClose: () => void
  favorite?: ContentFavoriteControl
  actions?: NoteDetailActions
}

export function NoteDetailDialog({ note, onClose, favorite, actions }: NoteDetailDialogProps) {
  const { t, i18n } = useTranslation('data')
  const { t: tc } = useTranslation('common')
  const { t: ta } = useTranslation('ai')
  const locale = i18n.language
  const videoRef = useRef<HTMLVideoElement | null>(null)
  const tools = useVideoTools({
    videoRef,
    title: note?.title,
    resetKey: note?.id,
  })
  const [fullscreenOpen, setFullscreenOpen] = useState(false)
  const [resumeTime, setResumeTime] = useState(0)
  const [viewerIndex, setViewerIndex] = useState<number | null>(null)
  // 摘要在同一弹窗里就地铺满，别再叠一层弹窗
  const [summaryOpen, setSummaryOpen] = useState(false)
  // 平台会把整篇文案塞进 title（本地实测一条 999 字）：标题栏默认只留两行，
  // 否则它会撑满 88vh 的卡片、把内容区里的视频画面整个挤出首屏。
  // 要看全文由用户主动展开，展开区自己滚动，不再挤压下面的内容区。
  const [titleExpanded, setTitleExpanded] = useState(false)
  const titleRef = useRef<HTMLHeadingElement | null>(null)
  // 按实际渲染高度判断有没有被截断，别用字数猜：字数够短却撑出两行、
  // 或字数够长却刚好收两行的情况都会让按钮变成点了没反应的空按钮。
  // 折叠用的是 line-clamp，这里靠 scrollHeight 与 clientHeight 比（实测 600 / 48）。
  const [titleClamped, setTitleClamped] = useState(false)
  // 弹窗内容是异步挂载的：首次 layout effect 跑的时候 ref 还是空的，
  // 所以必须同时用 ref 回调在节点挂上的那一刻量一次，否则按钮永远不出来。
  const measureTitleOverflow = useCallback(
    (node: HTMLHeadingElement | null) => {
      titleRef.current = node
      // 展开态下 clientHeight 会跟着内容长，量不出溢出，保留收起时的判断
      if (!node || titleExpanded) return
      setTitleClamped(node.scrollHeight - node.clientHeight > 2)
    },
    [titleExpanded],
  )
  useLayoutEffect(() => {
    measureTitleOverflow(titleRef.current)
  }, [measureTitleOverflow, note?.id, note?.title])
  // 采集时图片已经落到本地，优先用本地地址，别再指回外网 CDN
  const localImages = note?.local_media?.images ?? []
  const gallerySrcs = localImages.length > 0 ? localImages.map((item) => item.url) : (note?.media ?? [])
  const subtitlePath = note?.local_media?.video?.path ?? ''
  const subtitles = useVideoSubtitles(subtitlePath, Boolean(note?.local_media?.video))

  // 换笔记时收掉可能残留的查看器与摘要，别让它带到下一条
  useEffect(() => {
    setViewerIndex(null)
    setSummaryOpen(false)
    setTitleExpanded(false)
  }, [note?.id])

  // 预览窗可以像桌面窗口一样拖走：按住顶部标题区拖整个卡片
  const drag = useDraggableDialog(note !== null)

  const handleFullscreen = () => {
    const player = videoRef.current
    setResumeTime(player?.currentTime ?? 0)
    player?.pause()
    void toggleVideoFullscreen(player, () => setFullscreenOpen(true))
  }

  return (
    <Dialog open={note !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent
        hideCloseButton={summaryOpen}
        className={cn(
          'flex max-h-[88vh] w-full flex-col gap-0 overflow-hidden p-0',
          summaryOpen ? 'max-w-[min(960px,92vw)]' : 'max-w-2xl',
        )}
        style={drag.style}
      >
        {note && (
          summaryOpen ? (
            <SummaryPanel
              embedded
              open
              path={subtitlePath}
              title={note.title}
              poster={note.local_media?.cover?.url}
              onClose={() => setSummaryOpen(false)}
            />
          ) : (
          <>
            {favorite && (
              <button
                type="button"
                onClick={() => favorite.onToggle(note)}
                disabled={favorite.busy}
                aria-pressed={favorite.active}
                title={favorite.active ? t('favorite.remove') : t('favorite.add')}
                aria-label={favorite.active ? t('favorite.remove') : t('favorite.add')}
                className={cn(
                  'absolute right-12 top-4 z-10 inline-flex h-7 w-7 items-center justify-center rounded-md transition-colors hover:bg-app-surface-3 focus:outline-none focus:ring-2 focus:ring-ink/15 disabled:cursor-not-allowed disabled:opacity-60',
                  favorite.active ? 'text-ink' : 'text-ink-muted hover:text-ink',
                )}
              >
                {favorite.busy ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <Star className={cn('h-4 w-4', favorite.active && 'fill-current')} />
                )}
              </button>
            )}
            <div
              className={cn(
                'relative touch-none border-b border-line px-5 py-4',
                favorite ? 'pr-24' : 'pr-12',
                drag.dragging ? 'cursor-grabbing' : 'cursor-grab',
              )}
              {...drag.handleProps}
            >
              {/* 显式抓手：标题和作者行现在优先让给文字选择，拖窗口从这条小横杠按下去 */}
              <span
                data-drag-handle
                title={t('detail.dragWindow')}
                className="group absolute inset-x-0 top-0 mx-auto flex h-4 w-24 items-center justify-center"
              >
                <span className="h-1 w-9 rounded-full bg-line transition-colors group-hover:bg-ink-faint" />
              </span>
              <DialogHeader>
                <DialogTitle
                  ref={measureTitleOverflow}
                  className={cn(
                    // 光标给成文本型：标题条只能从留白处拖动，压在字上是要选字复制
                    'cursor-text select-text break-words text-[16px] leading-6',
                    titleExpanded
                      ? 'max-h-[30vh] overflow-y-auto whitespace-pre-wrap pr-2'
                      : 'line-clamp-2',
                  )}
                >
                  {note.title || t('detail.noContent')}
                </DialogTitle>
                {titleClamped && (
                  <button
                    type="button"
                    aria-expanded={titleExpanded}
                    onClick={() => setTitleExpanded((value) => !value)}
                    className="self-start text-[11.5px] font-medium text-ink-muted transition hover:text-ink"
                  >
                    {titleExpanded ? t('detail.collapse') : t('detail.expand')}
                  </button>
                )}
                <DialogDescription className="flex cursor-text select-text flex-wrap items-center gap-x-2 gap-y-1">
                  <span>{note.author || '—'}</span>
                  <span className="text-ink-faint">·</span>
                  <span className="rounded border border-line bg-app-surface-3 px-1.5 py-0.5 text-[10.5px] leading-4 text-ink-secondary">
                    {tc(`platform.${note.platform}`, { defaultValue: note.platform })}
                  </span>
                  <span className="text-ink-faint">·</span>
                  <span>{formatRecordDate(note.published_at, locale)}</span>
                </DialogDescription>
              </DialogHeader>
            </div>

            <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-5 py-4">
              {note.local_media?.video && (
                <section>
                  <div className="flex items-center justify-between gap-3">
                    <h3 className="text-[11.5px] font-medium text-ink-secondary">{t('detail.video')}</h3>
                    <div className="flex items-center gap-1.5">
                      <Button type="button" variant="outline" size="sm" onClick={handleFullscreen}>
                        <Maximize2 className="h-3.5 w-3.5" />
                        <span>全屏播放</span>
                      </Button>
                      <MediaOutputsAction
                        path={subtitlePath}
                        target={{
                          source_kind: 'material',
                          source_ref: subtitlePath ? `data/${subtitlePath}` : '',
                        }}
                        title={note.title}
                        disabled={!subtitlePath}
                      />
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        disabled={!subtitlePath}
                        title={ta('summary.hint')}
                        onClick={() => {
                          videoRef.current?.pause()
                          setSummaryOpen(true)
                        }}
                      >
                        <Sparkles className="h-3.5 w-3.5" />
                        {ta('summary.entry')}
                      </Button>
                      <PopoutPlayerButton
                        src={note.local_media.video.url}
                        title={note.title}
                        poster={note.local_media.cover?.url}
                        onOpened={() => videoRef.current?.pause()}
                      />
                      <Button asChild variant="outline" size="sm">
                        <a href={note.local_media.video.download_url} download>
                          <Download className="h-3.5 w-3.5" />
                          {t('detail.videoDownload')}
                        </a>
                      </Button>
                    </div>
                  </div>
                  <div className="relative mt-2">
                    <video
                      ref={videoRef}
                      key={note.id}
                      controls
                      controlsList="nofullscreen"
                      playsInline
                      preload="auto"
                      poster={note.local_media.cover?.url}
                      src={note.local_media.video.url}
                      className={
                        'max-h-[360px] w-full rounded-lg border border-line bg-black object-contain ' +
                        (tools.mirrored ? 'scale-x-[-1]' : '')
                      }
                      onDoubleClick={handleFullscreen}
                      onLoadedData={(event) => {
                        if (hasBakedLetterbox(event.currentTarget)) {
                          event.currentTarget.style.objectFit = 'cover'
                        }
                      }}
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
                    <div className="absolute right-2.5 top-2.5 z-10">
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
                        onToggleFullscreen={handleFullscreen}
                        allowRate
                      />
                    </div>
                  </div>
                  <VideoProgressBar videoRef={videoRef} srcKey={note.id} className="mt-2" />
                  <div className="num mt-1 text-[10.5px] text-ink-faint">
                    {formatBytes(note.local_media.video.size)}
                  </div>
                  {fullscreenOpen && (
                    <VideoStage
                      src={note.local_media.video.url}
                      poster={note.local_media.cover?.url}
                      title={note.title || t('detail.video')}
                      startTime={resumeTime}
                      tracks={subtitles.tracks}
                      exitLabel="退出全屏"
                      onClose={() => setFullscreenOpen(false)}
                    />
                  )}
                </section>
              )}

              <div>
                <h3 className="mb-2 text-[11.5px] font-medium text-ink-secondary">{t('detail.metrics')}</h3>
                <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                  <Metric label={t('table.likes')} value={formatNumber(note.likes, locale)} />
                  <Metric label={t('table.comments')} value={formatNumber(note.comments, locale)} />
                  <Metric label={t('table.collected')} value={formatNumber(note.collected, locale)} />
                  <Metric label={t('table.shares')} value={formatNumber(note.shares, locale)} />
                </div>
              </div>

              {note.desc && note.desc !== note.title && (
                <Section title={t('detail.content')}>
                  <p className="whitespace-pre-wrap text-[13px] leading-6 text-ink-secondary">{note.desc}</p>
                </Section>
              )}

              {note.tags.length > 0 && (
                <Section title={t('detail.tags')}>
                  <div className="flex flex-wrap gap-1.5">
                    {note.tags.map((tag) => (
                      <Badge key={tag} variant="secondary">
                        #{tag}
                      </Badge>
                    ))}
                  </div>
                </Section>
              )}

              {!note.local_media?.video && (localImages.length > 0 || note.media.length > 0) && (
                <Section title={`${t('detail.media')} (${localImages.length || note.media.length})`}>
                  <div className="grid grid-cols-4 gap-2">
                    {gallerySrcs.map((src, index) => (
                      <MediaThumb
                        key={`${src}-${index}`}
                        src={src}
                        index={index}
                        onOpen={setViewerIndex}
                      />
                    ))}
                  </div>
                </Section>
              )}

              <NoteComments key={note.id} note={note} />

              <div className="divide-y divide-line rounded-lg border border-line px-3.5 py-1.5">
                <MetaRow label={t('detail.id')} value={note.id} mono copy />
                {note.keyword && <MetaRow label={t('table.keyword')} value={note.keyword} />}
                <MetaRow label={t('detail.source')} value={note.source_file} mono />
              </div>

              <RawJson label={t('detail.raw')} value={note.raw} />
            </div>

            <DialogFooter className="flex-wrap justify-end gap-2 border-t border-line bg-app-surface px-5 py-3 sm:items-center">
              {/* 左侧：失败原因就地贴在这里，不用提示条；有创作者按钮组时排在上面 */}
              <div className="mr-auto flex min-w-0 flex-col gap-1">
                {actions?.error && (
                  <p className="truncate text-[11px] text-bad" title={actions.error}>
                    {actions.error}
                  </p>
                )}
                {actions?.creator && (
                  <>
                    {/* 回平台解析作者失败的原因 */}
                    {actions.creator.error && (
                      <p
                        className="truncate text-[11px] text-bad"
                        title={actions.creator.error}
                      >
                        {actions.creator.error}
                      </p>
                    )}
                    <div className="flex flex-wrap items-center gap-2">
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        disabled={actions.creator.busy}
                        onClick={actions.creator.onShowPosts}
                      >
                        <ListVideo className="h-3.5 w-3.5" />
                        {actions.creator.pending === 'posts'
                          ? t('detail.resolvingCreator')
                          : t('detail.showCreatorPosts')}
                      </Button>
                      <Button
                        type="button"
                        variant={actions.creator.followed ? 'ghost' : 'outline'}
                        size="sm"
                        disabled={actions.creator.busy}
                        onClick={actions.creator.onToggleFollow}
                      >
                        {actions.creator.followed ? (
                          <UserCheck className="h-3.5 w-3.5" />
                        ) : (
                          <UserPlus className="h-3.5 w-3.5" />
                        )}
                        {actions.creator.pending === 'follow'
                          ? t('detail.resolvingCreator')
                          : actions.creator.followed
                            ? t('detail.followed')
                            : t('detail.followCreator')}
                      </Button>
                    </div>
                  </>
                )}
              </div>
              {/* 没有操作栏的调用方（数据页）保留原来的「关闭」按钮 */}
              {!actions && (
                <Button variant="outline" onClick={onClose}>
                  {tc('action.close')}
                </Button>
              )}
              {actions?.onPublish && (
                <Button
                  type="button"
                  size="sm"
                  disabled={actions?.busy}
                  title="跳转到发布页并选中这条视频"
                  onClick={actions.onPublish}
                >
                  <Send className="h-3.5 w-3.5" />
                  {t('detail.publish')}
                </Button>
              )}
              {actions?.onWatermark && (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={actions?.busy}
                  onClick={actions.onWatermark}
                >
                  <Eraser className="h-3.5 w-3.5" />
                  {t('detail.watermark')}
                </Button>
              )}
              {actions?.onRefreshCover && (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={actions?.busy || actions?.refreshingCover}
                  title={t('detail.refreshCoverHint')}
                  onClick={actions.onRefreshCover}
                >
                  {actions?.refreshingCover ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <RefreshCw className="h-3.5 w-3.5" />
                  )}
                  {actions?.refreshingCover
                    ? t('detail.refreshingCover')
                    : t('detail.refreshCover')}
                </Button>
              )}
              {actions?.onReveal && (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={actions?.busy}
                  onClick={actions.onReveal}
                >
                  <FolderOpen className="h-3.5 w-3.5" />
                  {t('detail.openFolder')}
                </Button>
              )}
              {safeUrl(note.url) && (
                <Button asChild>
                  <a href={safeUrl(note.url)!} target="_blank" rel="noreferrer noopener">
                    {t('detail.original')}
                    <ExternalLink />
                  </a>
                </Button>
              )}
            </DialogFooter>

            {viewerIndex !== null && gallerySrcs[viewerIndex] && (
              <ImageViewer
                srcs={gallerySrcs}
                index={viewerIndex}
                onIndexChange={setViewerIndex}
                title={note.title || t('detail.media')}
                onClose={() => setViewerIndex(null)}
              />
            )}
          </>
          )
        )}
      </DialogContent>
    </Dialog>
  )
}

