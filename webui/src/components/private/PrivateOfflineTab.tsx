import { useMemo, useRef, useState } from 'react'
import { BookOpen, Download, Loader2, Play, Sparkles, Subtitles, Trash2, Upload } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { cn } from '@/lib/utils'
import type {
  ComicTranslateJob,
  OfflineGalleryItem,
  ReadingProgressRecord,
} from '@/lib/workbenchExtensionsApi'
import { getSavedNovelProgress, isNovelProgressStale } from './novelProgress'

const OFFLINE_KIND_BADGE: Record<'gallery' | 'novel' | 'video' | 'audio', { label: string; className: string }> = {
  gallery: {
    label: '漫画 / 图集',
    className: 'border-line bg-app-surface text-ink',
  },
  novel: {
    label: '小说',
    className: 'border-info/25 bg-info-soft text-info',
  },
  video: {
    label: '视频',
    className: 'border-warn/25 bg-warn-soft text-warn',
  },
  audio: {
    label: '音声',
    className: 'border-good/25 bg-good-soft text-good',
  },
}

interface PrivateOfflineTabProps {
  offlineItems: OfflineGalleryItem[]
  sourceNameMap?: Record<string, string>
  progressMap?: Record<string, ReadingProgressRecord>
  importingCbz: boolean
  exportingKey: string | null
  deletingOfflineId: string | null
  translateJobs: ComicTranslateJob[]
  onImportCbz: (file: File) => void
  onPlayLocalMedia: (item: OfflineGalleryItem) => void
  onGenerateSubtitle: (mediaPath: string) => void
  onReadOfflineNovel: (item: OfflineGalleryItem) => void
  onReadOfflineGallery: (item: OfflineGalleryItem) => void
  onTranslateOfflineBook: (item: OfflineGalleryItem) => void
  onExportOffline: (item: OfflineGalleryItem, format: 'cbz' | 'pdf') => void
  onDeleteOffline: (item: OfflineGalleryItem) => void
}

export function PrivateOfflineTab({
  offlineItems,
  sourceNameMap,
  progressMap,
  importingCbz,
  exportingKey,
  deletingOfflineId,
  translateJobs,
  onImportCbz,
  onPlayLocalMedia,
  onGenerateSubtitle,
  onReadOfflineNovel,
  onReadOfflineGallery,
  onTranslateOfflineBook,
  onExportOffline,
  onDeleteOffline,
}: PrivateOfflineTabProps) {
  const cbzFileRef = useRef<HTMLInputElement>(null)
  const [searchQuery, setSearchQuery] = useState('')
  const [kindFilter, setKindFilter] = useState<'all' | 'gallery' | 'novel' | 'video' | 'audio'>('all')

  const kindCounts = useMemo(() => {
    const counts = { all: offlineItems.length, gallery: 0, novel: 0, video: 0, audio: 0 }
    for (const it of offlineItems) {
      const k = it.media_kind || 'gallery'
      if (k === 'novel') counts.novel += 1
      else if (k === 'video') counts.video += 1
      else if (k === 'audio') counts.audio += 1
      else counts.gallery += 1
    }
    return counts
  }, [offlineItems])

  const resolveSourceLabel = (item: OfflineGalleryItem): string => {
    if (item.source_name?.trim()) return item.source_name.trim()
    const rawId = item.id || ''
    const sid = (item.source_id || (rawId.includes(':') ? rawId.split(':')[0] : '')).trim()
    if (!sid) return ''
    if (['cbz', 'import', 'local', 'upload'].includes(sid.toLowerCase())) return '本地导入'
    return sourceNameMap?.[sid] || sid
  }

  const filteredItems = useMemo(() => {
    const q = searchQuery.trim().toLowerCase()
    return offlineItems.filter((it) => {
      const k = it.media_kind || 'gallery'
      if (kindFilter !== 'all' && k !== kindFilter) return false
      if (q) {
        const sourceLabel = resolveSourceLabel(it)
        const hay = `${it.title} ${it.media_path || ''} ${sourceLabel}`.toLowerCase()
        if (!hay.includes(q)) return false
      }
      return true
    })
  }, [offlineItems, searchQuery, kindFilter, sourceNameMap])

  return (
    <div className="space-y-4 rounded-lg border border-line bg-app-surface p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <div className="text-[13.5px] font-semibold text-ink">
            本地书库与阅读（单页 / 双页 / 条漫 & CBZ / PDF 导出）
          </div>
          <div className="text-[11.5px] text-ink-muted">
            已下载或导入的图集持久化存储在本地数据目录，支持离线阅读与归档导出。
          </div>
        </div>
        <div>
          <input
            ref={cbzFileRef}
            type="file"
            accept=".cbz,.zip"
            className="hidden"
            onChange={(e) => {
              const file = e.target.files?.[0]
              if (file) onImportCbz(file)
              e.target.value = ''
            }}
          />
          <Button
            variant="outline"
            size="sm"
            disabled={importingCbz}
            onClick={() => cbzFileRef.current?.click()}
          >
            {importingCbz ? (
              <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
            ) : (
              <Upload className="mr-1.5 h-3.5 w-3.5" />
            )}
            导入 CBZ
          </Button>
        </div>
      </div>

      {offlineItems.length > 0 && (
        <div className="flex flex-wrap items-center gap-2 rounded-md border border-line bg-app-surface-2 p-2.5">
          <Input
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder="搜索本地书库标题或来源站点..."
            className="h-8 min-w-[180px] flex-1 bg-app-surface text-[12px]"
          />
          <div className="flex flex-wrap items-center gap-1.5">
            {(
              [
                { id: 'all', label: '全部' },
                { id: 'gallery', label: '图集 / 漫画' },
                { id: 'novel', label: '小说' },
                { id: 'video', label: '视频' },
                { id: 'audio', label: '音声' },
              ] as const
            ).map((tab) => (
              <button
                key={tab.id}
                type="button"
                onClick={() => setKindFilter(tab.id)}
                className={cn(
                  'h-7 rounded px-2.5 text-[11.5px] font-medium',
                  kindFilter === tab.id
                    ? 'bg-ink text-app-surface'
                    : 'border border-line bg-app-surface text-ink-secondary hover:text-ink',
                )}
              >
                {tab.label} ({kindCounts[tab.id]})
              </button>
            ))}
          </div>
        </div>
      )}

      {offlineItems.length === 0 ? (
        <div className="rounded-md border border-line bg-app-surface-2 p-6 text-center text-[12px] text-ink-muted">
          暂无本地离线图集。可在「聚合检索与榜单」点击下载图标离线保存，或点击右上角「导入 CBZ」。
        </div>
      ) : filteredItems.length === 0 ? (
        <div className="rounded-md border border-line bg-app-surface-2 p-6 text-center text-[12px] text-ink-muted">
          没有匹配的本地书库条目。
        </div>
      ) : (
        <div className="space-y-2.5">
          {filteredItems.map((item) => {
            const kindKey: 'gallery' | 'novel' | 'video' | 'audio' =
              item.media_kind === 'novel' || item.media_kind === 'video' || item.media_kind === 'audio'
                ? item.media_kind
                : 'gallery'
            const badge = OFFLINE_KIND_BADGE[kindKey]
            const sourceLabel = resolveSourceLabel(item)
            const novelProg = kindKey === 'novel' ? getSavedNovelProgress(`offline:${item.id}`) : null
            const remoteProg = progressMap?.[`offline:${item.id}`] || progressMap?.[item.id]
            const remoteNovelPct =
              remoteProg && typeof remoteProg.scroll_ratio === 'number'
                ? Math.round(remoteProg.scroll_ratio * 100)
                : 0
            const localNovelPct =
              novelProg && !isNovelProgressStale(novelProg, item.char_count)
                ? Math.round(novelProg.scrollRatio * 100)
                : 0
            const localTs = novelProg?.updatedAt ? Date.parse(String(novelProg.updatedAt)) || 0 : 0
            const remoteTs = remoteProg?.updated_at ? Date.parse(remoteProg.updated_at) || 0 : 0
            const novelPct = remoteTs > localTs ? remoteNovelPct : Math.max(localNovelPct, remoteNovelPct)
            const galleryPageNum =
              kindKey === 'gallery' && remoteProg && remoteProg.total_pages > 0
                ? Math.min(remoteProg.total_pages, Math.max(0, remoteProg.page + 1))
                : 0
            const mediaPct =
              (kindKey === 'video' || kindKey === 'audio') &&
              remoteProg &&
              typeof remoteProg.scroll_ratio === 'number'
                ? Math.round(remoteProg.scroll_ratio * 100)
                : 0
            return (
            <div
              key={item.id}
              className="flex flex-col gap-3 rounded-md border border-line bg-app-surface-2 px-3.5 py-3 sm:flex-row sm:items-center sm:justify-between"
            >
              <div className="min-w-0 flex-1">
                <div className="flex items-start gap-2 sm:items-center">
                  <span
                    className={cn(
                      'shrink-0 rounded border px-1.5 py-0.5 text-[10.5px] font-medium',
                      badge.className,
                    )}
                  >
                    {badge.label}
                  </span>
                  <span className="min-w-0 flex-1 break-words line-clamp-2 text-[13px] font-semibold leading-snug text-ink sm:truncate">
                    {item.title}
                  </span>
                  {kindKey === 'novel' && novelPct > 0 && (
                    <span className="shrink-0 rounded bg-good-soft px-1.5 py-0.5 text-[10.5px] font-medium text-good">
                      已读 {novelPct}%
                    </span>
                  )}
                  {kindKey === 'gallery' && galleryPageNum > 0 && remoteProg && (
                    <span className="shrink-0 rounded bg-good-soft px-1.5 py-0.5 text-[10.5px] font-medium text-good">
                      第 {galleryPageNum}/{remoteProg.total_pages} 页
                    </span>
                  )}
                  {(kindKey === 'video' || kindKey === 'audio') && mediaPct > 0 && (
                    <span className="shrink-0 rounded bg-good-soft px-1.5 py-0.5 text-[10.5px] font-medium text-good">
                      已播 {mediaPct}%
                    </span>
                  )}
                </div>
                <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-[11.5px] text-ink-muted">
                  {sourceLabel && (
                    <span className="shrink-0 rounded border border-line bg-app-surface px-1.5 py-0.5 text-[10.5px] text-ink-secondary">
                      来源：{sourceLabel}
                    </span>
                  )}
                  <span>
                    {item.media_kind === 'video' || item.media_kind === 'audio'
                      ? `${item.media_kind === 'audio' ? '本地音频' : '本地视频'} · ${item.media_path || ''}`
                      : item.media_kind === 'novel'
                        ? `本地小说 · 共 ${item.page_count || 1} 章${item.char_count ? ` · ${item.char_count.toLocaleString()} 字` : ''}${novelPct > 0 ? ` · 上次读到 ${novelPct}%` : ''}`
                        : `共 ${item.page_count} 页 · 支持单页 / 双页 / 条漫阅读`}
                  </span>
                </div>
              </div>
              <div className="flex shrink-0 flex-wrap items-center gap-2">
                {item.media_kind === 'video' || item.media_kind === 'audio' ? (
                  <>
                    <Button
                      size="sm"
                      onClick={() => onPlayLocalMedia(item)}
                      className="bg-ink text-app-surface hover:bg-ink/90"
                    >
                      <Play className="mr-1.5 h-3.5 w-3.5" />
                      本地播放
                    </Button>
                    {item.media_path && (
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => onGenerateSubtitle(item.media_path!)}
                      >
                        <Subtitles className="mr-1.5 h-3.5 w-3.5" />
                        生成中文字幕
                      </Button>
                    )}
                  </>
                ) : item.media_kind === 'novel' ? (
                  <>
                    <Button
                      size="sm"
                      onClick={() => onReadOfflineNovel(item)}
                      className="bg-ink text-app-surface hover:bg-ink/90"
                    >
                      <BookOpen className="mr-1.5 h-3.5 w-3.5" />
                      继续阅读
                    </Button>
                    {item.media_url && (
                      <a
                        href={item.media_url}
                        download={`${item.title}.txt`}
                        className="inline-flex h-8 items-center rounded-md border border-line bg-app-surface px-3 text-[12px] font-medium text-ink hover:bg-app-surface-3"
                      >
                        <Download className="mr-1.5 h-3.5 w-3.5" />
                        导出 TXT
                      </a>
                    )}
                  </>
                ) : (
                  <>
                    <Button
                      size="sm"
                      onClick={() => onReadOfflineGallery(item)}
                      className="bg-ink text-app-surface hover:bg-ink/90"
                    >
                      继续阅读
                    </Button>
                    {(() => {
                      const activeJob = translateJobs.find(
                        (j) => j.offline_item_id === item.id && j.status === 'running',
                      )
                      return (
                        <Button
                          variant="outline"
                          size="sm"
                          disabled={Boolean(activeJob)}
                          onClick={() => onTranslateOfflineBook(item)}
                          title="调用视觉大模型批量识别气泡、擦除原字并嵌字汉化整本，自动生成可导出的汉化版书库"
                        >
                          {activeJob ? (
                            <>
                              <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
                              汉化中 {activeJob.completed}/{activeJob.total}
                            </>
                          ) : (
                            <>
                              <Sparkles className="mr-1.5 h-3.5 w-3.5" />
                              AI 汉化全本
                            </>
                          )}
                        </Button>
                      )
                    })()}
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={exportingKey === `${item.id}:cbz`}
                      onClick={() => onExportOffline(item, 'cbz')}
                    >
                      导出 CBZ
                    </Button>
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={exportingKey === `${item.id}:pdf`}
                      onClick={() => onExportOffline(item, 'pdf')}
                    >
                      导出 PDF
                    </Button>
                  </>
                )}
                <Button
                  variant="outline"
                  size="sm"
                  title="删除离线缓存"
                  disabled={deletingOfflineId === item.id}
                  onClick={() => onDeleteOffline(item)}
                >
                  {deletingOfflineId === item.id ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Trash2 className="h-3.5 w-3.5 text-bad" />
                  )}
                </Button>
              </div>
            </div>
            )
          })}
        </div>
      )}
    </div>
  )
}
