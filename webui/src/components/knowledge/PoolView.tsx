import { useTranslation } from 'react-i18next'
import { Star, Trash2 } from 'lucide-react'
import { cn } from '@/lib/utils'
import type { KBPoolItem, PoolStatus } from '@/types/knowledge'

interface PoolViewProps {
  items: KBPoolItem[]
  loading: boolean
  onStatus: (item: KBPoolItem, status: PoolStatus) => void
  onRemove: (item: KBPoolItem) => void
  onClearDone: () => void
  onOutline: (item: KBPoolItem) => void
}

const NEXT_STATUS: Record<PoolStatus, PoolStatus> = {
  todo: 'doing',
  doing: 'done',
  done: 'todo',
}

const STATUS_CLASS: Record<PoolStatus, string> = {
  todo: 'border-line bg-app-surface-3 text-ink-secondary',
  doing: 'border-info/30 bg-info/10 text-info',
  done: 'border-good/30 bg-good-soft text-good',
}

export function PoolView({
  items,
  loading,
  onStatus,
  onRemove,
  onClearDone,
  onOutline,
}: PoolViewProps) {
  const { t, i18n } = useTranslation('knowledge')
  const { t: tc } = useTranslation()
  const todo = items.filter((item) => item.status === 'todo').length
  const doing = items.filter((item) => item.status === 'doing').length
  const done = items.filter((item) => item.status === 'done').length

  return (
    <div className="min-h-0 flex-1 overflow-y-auto px-4 pb-5 pt-3">
      <div className="flex flex-wrap items-center gap-2 border-b border-line pb-2.5">
        <h3 className="text-[13px] font-semibold text-ink">{t('pool.title')}</h3>
        <span className="text-[11px] text-ink-faint">
          {t('pool.summary', { count: items.length, todo, doing, done })}
        </span>
        <button
          type="button"
          disabled={done === 0}
          onClick={onClearDone}
          className="ml-auto inline-flex items-center gap-1 rounded border border-line px-2 py-1 text-[11px] text-ink-muted transition-colors hover:bg-ink/[0.05] hover:text-ink disabled:cursor-not-allowed disabled:opacity-50"
        >
          <Trash2 className="h-3 w-3" />
          {t('pool.clearDone')}
        </button>
      </div>

      {loading ? (
        <div className="py-10 text-center text-[11.5px] text-ink-faint">{t('pool.loading')}</div>
      ) : items.length === 0 ? (
        <div className="flex flex-col items-center justify-center gap-1.5 py-16 text-center">
          <Star className="h-5 w-5 text-ink-faint" />
          <span className="text-[12px] text-ink-secondary">{t('pool.emptyTitle')}</span>
          <span className="text-[11px] text-ink-faint">{t('pool.emptyHint')}</span>
        </div>
      ) : (
        <div>
          {items.map((item, index) => {
            const platformLabel = item.platform
              ? tc(`platform.${item.platform}`, { defaultValue: item.platform })
              : ''
            return (
              <div
                key={item.id}
                className="flex items-start gap-2.5 border-b border-line/70 py-2.5 last:border-0"
              >
                <span className="mt-0.5 flex h-5 w-5 flex-shrink-0 items-center justify-center rounded-full bg-app-surface-3 font-mono text-[10px] text-ink-muted">
                  {index + 1}
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block text-[12.5px] font-medium leading-5 text-ink">
                    {item.title}
                  </span>
                  <span className="mt-0.5 flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-[10.5px] text-ink-faint">
                    {item.creator && <span>{item.creator}</span>}
                    {platformLabel && (
                      <>
                        {item.creator && <span>·</span>}
                        <span>{platformLabel}</span>
                      </>
                    )}
                    {item.score !== undefined && item.score !== null && (
                      <>
                        <span>·</span>
                        <span>{t('pool.score', { score: item.score })}</span>
                      </>
                    )}
                    <span>·</span>
                    <span>
                      {t('pool.refsCount', {
                        count: item.refs?.length ?? 0,
                      })}
                    </span>
                    {item.created_at && (
                      <>
                        <span>·</span>
                        <span>
                          {new Date(item.created_at).toLocaleDateString(i18n.language)}
                        </span>
                      </>
                    )}
                  </span>
                  {item.hook && (
                    <span className="mt-1 block line-clamp-2 text-[11px] leading-4 text-ink-muted">
                      「{item.hook}」
                    </span>
                  )}
                </span>
                <span className="flex flex-shrink-0 items-center gap-1">
                  <button
                    type="button"
                    title={t('pool.toggleHint')}
                    onClick={() => onStatus(item, NEXT_STATUS[item.status])}
                    className={cn(
                      'rounded-full border px-2 py-0.5 text-[10.5px] transition-colors',
                      STATUS_CLASS[item.status],
                    )}
                  >
                    {t(`pool.status.${item.status}`)}
                  </button>
                  <button
                    type="button"
                    onClick={() => onOutline(item)}
                    className="rounded border border-line px-1.5 py-0.5 text-[10.5px] text-ink-muted hover:bg-ink/[0.05] hover:text-ink"
                  >
                    {t('pool.outline')}
                  </button>
                  <button
                    type="button"
                    title={t('pool.remove')}
                    aria-label={t('pool.remove')}
                    onClick={() => onRemove(item)}
                    className="rounded p-1 text-ink-faint hover:bg-bad-soft hover:text-bad"
                  >
                    <Trash2 className="h-3 w-3" />
                  </button>
                </span>
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}
