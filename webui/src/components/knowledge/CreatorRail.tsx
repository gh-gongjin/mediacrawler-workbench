import { useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Loader2, Plus, Search, UserRound, X } from 'lucide-react'
import { formatBytes } from '@/lib/format'
import { cn } from '@/lib/utils'
import type { KBCreator, KBStorageStats } from '@/types/knowledge'

interface CreatorRailProps {
  creators: KBCreator[]
  storage?: KBStorageStats
  selectedKey: string | null
  onSelect: (creator: KBCreator) => void
  onAdd: () => void
  onRemove: (creator: KBCreator) => void
}

function creatorKey(creator: KBCreator): string {
  return `${creator.platform}::${creator.creator_id}`
}

export function CreatorRail({
  creators,
  storage,
  selectedKey,
  onSelect,
  onAdd,
  onRemove,
}: CreatorRailProps) {
  const { t } = useTranslation('knowledge')
  const { t: tc } = useTranslation()
  const [keyword, setKeyword] = useState('')

  const filtered = useMemo(() => {
    const q = keyword.trim().toLowerCase()
    if (!q) return creators
    return creators.filter((creator) => {
      const platform = tc(`platform.${creator.platform}`, {
        defaultValue: creator.platform,
      })
      return (
        String(creator.nickname || '').toLowerCase().includes(q) ||
        String(platform).toLowerCase().includes(q)
      )
    })
  }, [creators, keyword, tc])

  return (
    <aside className="flex w-[236px] flex-shrink-0 flex-col border-r border-line bg-app-surface-2/60">
      <div className="flex-none border-b border-line px-3 pb-2.5 pt-3">
        <div className="flex items-center justify-between">
          <span className="text-[12px] font-semibold text-ink-secondary">
            {t('rail.title')}
          </span>
          <button
            type="button"
            onClick={onAdd}
            className="inline-flex items-center gap-0.5 rounded px-1.5 py-0.5 text-[11.5px] text-ink-muted transition-colors hover:bg-ink/[0.06] hover:text-ink"
          >
            <Plus className="h-3 w-3" />
            {t('rail.add')}
          </button>
        </div>
        <div className="mt-2 flex items-center gap-1.5 rounded-md border border-line bg-app-surface px-2 py-1.5">
          <Search className="h-3.5 w-3.5 flex-shrink-0 text-ink-faint" />
          <input
            value={keyword}
            onChange={(event) => setKeyword(event.target.value)}
            placeholder={t('rail.searchPlaceholder')}
            aria-label={t('rail.searchPlaceholder')}
            className="min-w-0 flex-1 bg-transparent text-[12px] text-ink outline-none placeholder:text-ink-faint"
          />
        </div>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto py-1">
        {filtered.length === 0 && (
          <div className="px-3 py-8 text-center text-[11.5px] leading-5 text-ink-faint">
            {creators.length === 0 ? t('rail.empty') : t('rail.noMatch')}
          </div>
        )}
        {filtered.map((creator) => {
          const key = creatorKey(creator)
          const active = key === selectedKey
          const platformLabel = tc(`platform.${creator.platform}`, {
            defaultValue: creator.platform,
          })
          return (
            <div key={key} className="group relative">
              <button
                type="button"
                onClick={() => onSelect(creator)}
                className={cn(
                  'flex w-full items-center gap-2.5 px-3 py-2 text-left transition-colors',
                  active ? 'bg-ink/[0.07]' : 'hover:bg-ink/[0.04]',
                )}
              >
                <span className="relative flex h-8 w-8 flex-shrink-0 items-center justify-center overflow-hidden rounded-full bg-app-surface-3 text-[12px] font-medium text-ink-secondary">
                  {creator.avatar ? (
                    <img
                      src={creator.avatar}
                      alt=""
                      loading="lazy"
                      referrerPolicy="no-referrer"
                      className="h-full w-full object-cover"
                    />
                  ) : (
                    String(creator.nickname || '?').slice(0, 1)
                  )}
                  {creator.syncing && (
                    <span className="absolute inset-0 flex items-center justify-center bg-app-surface/70">
                      <Loader2 className="h-3.5 w-3.5 animate-spin text-info" />
                    </span>
                  )}
                </span>
                <span className="min-w-0 flex-1">
                  <span className="flex items-center gap-1.5">
                    <span className="truncate text-[12.5px] font-medium text-ink">
                      {creator.nickname || creator.creator_id}
                    </span>
                    <em className="flex-shrink-0 rounded border border-line px-1 text-[9.5px] not-italic text-ink-muted">
                      {platformLabel}
                    </em>
                  </span>
                  <span className="mt-0.5 flex items-center gap-1 text-[10.5px] text-ink-faint">
                    <UserRound className="h-2.5 w-2.5" />
                    {t('rail.works', { count: creator.work_count })}
                    {creator.state === 'error' && (
                      <em className="not-italic text-bad">· {t('rail.error')}</em>
                    )}
                  </span>
                </span>
              </button>
              <button
                type="button"
                title={t('rail.remove')}
                aria-label={t('rail.remove')}
                onClick={() => onRemove(creator)}
                className="pointer-events-none absolute right-1.5 top-1.5 rounded bg-app-surface-2 p-1 text-ink-faint opacity-0 transition-opacity hover:bg-bad-soft hover:text-bad group-hover:pointer-events-auto group-hover:opacity-100 focus-visible:pointer-events-auto focus-visible:opacity-100"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          )
        })}
      </div>

      <div className="flex-none border-t border-line px-3 py-2.5 text-[10.5px] leading-4 text-ink-faint">
        <p>
          {t('rail.footerWorks', { count: storage?.works ?? 0 })} ·{' '}
          {t('rail.footerSize', { size: formatBytes(storage?.bytes ?? 0) })}
        </p>
        <p className="mt-0.5">{t('rail.footerHint')}</p>
      </div>
    </aside>
  )
}

export { creatorKey }
