import { BookOpen, Clock, Trash2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  proxySourceImageUrl,
  type PrivateHistoryItem,
} from '@/lib/workbenchExtensionsApi'
import { cn } from '@/lib/utils'
import type { DetailTarget } from './PrivateDetailDialog'
import { getPluginKindLabel, normalizePluginKind } from './types'

interface PrivateHistoryTabProps {
  historyItems: PrivateHistoryItem[]
  blurCovers: boolean
  onClearHistory: () => void
  onOpenDetail: (target: DetailTarget) => void
}

export function PrivateHistoryTab({
  historyItems,
  blurCovers,
  onClearHistory,
  onOpenDetail,
}: PrivateHistoryTabProps) {
  return (
    <div className="space-y-4 rounded-lg border border-line bg-app-surface p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <div className="flex items-center gap-1.5 text-[13.5px] font-semibold text-ink">
            <Clock className="h-4 w-4 text-ink-muted" />
            最近浏览历史
          </div>
          <div className="text-[11.5px] text-ink-muted">
            非无痕模式下自动记录最近浏览的作品（最多保留 100 条）。
          </div>
        </div>
        <Button
          variant="outline"
          size="sm"
          disabled={historyItems.length === 0}
          onClick={onClearHistory}
        >
          <Trash2 className="mr-1.5 h-3.5 w-3.5 text-bad" />
          清空历史
        </Button>
      </div>

      {historyItems.length === 0 ? (
        <div className="rounded-md border border-line bg-app-surface-2 p-6 text-center text-[12px] text-ink-muted">
          暂无浏览历史。
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
          {historyItems.map((h) => (
            <div
              key={`${h.source_id}:${h.item_id}`}
              className="flex flex-col overflow-hidden rounded-lg border border-line bg-app-surface-2"
            >
              <div className="relative flex h-36 items-center justify-center overflow-hidden bg-app-surface-3">
                {h.cover ? (
                  <img
                    src={proxySourceImageUrl(h.source_id, h.cover)}
                    alt={h.title}
                    referrerPolicy="no-referrer"
                    className={cn(
                      'h-full w-full object-cover',
                      blurCovers && 'scale-105 blur-lg brightness-75',
                    )}
                  />
                ) : normalizePluginKind(h.kind) === 'novel' ? (
                  <div
                    className={cn(
                      'flex h-full w-full items-center justify-center bg-app-surface-3 px-6 text-center',
                      blurCovers && 'blur-md',
                    )}
                  >
                    <div className="flex h-24 w-20 flex-col items-center justify-center gap-1 rounded-sm border border-line border-l-4 bg-app-surface px-2 shadow-sm">
                      <BookOpen className="h-4 w-4 text-ink-muted" />
                      <span className="line-clamp-3 text-[10px] leading-tight font-medium text-ink-secondary">
                        {h.title}
                      </span>
                    </div>
                  </div>
                ) : (
                  <span className="text-[11.5px] text-ink-faint">无封面</span>
                )}
                <span className="absolute left-2 top-2 rounded bg-black/65 px-1.5 py-0.5 text-[10.5px] text-white">
                  {getPluginKindLabel(h.kind || 'gallery')}
                </span>
                <span className="absolute bottom-2 right-2 rounded bg-app-surface/90 px-1.5 py-0.5 text-[10.5px] text-ink">
                  {h.source_name}
                </span>
              </div>
              <div className="flex flex-1 flex-col gap-2 p-3">
                <div className="line-clamp-2 text-[13px] font-semibold text-ink">{h.title}</div>
                <Button
                  size="sm"
                  onClick={() =>
                    onOpenDetail({
                      sourceId: h.source_id,
                      sourceName: h.source_name,
                      itemId: h.item_id,
                      title: h.title,
                      author: h.author,
                      cover: h.cover,
                      kind: h.kind,
                      tags: h.tags,
                      pages: h.pages,
                    })
                  }
                  className="mt-auto w-full bg-ink text-app-surface hover:bg-ink/90"
                >
                  继续查看
                </Button>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
