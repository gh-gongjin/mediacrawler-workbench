import { useMemo } from 'react'
import { Check, AlertTriangle, ListVideo, Loader2, X } from 'lucide-react'
import {
  lookupCreatorAlias,
  useCreatorAliasStore,
  type CreatorAlias,
} from '@/lib/creatorAliases'
import {
  getUnresolvedCreators,
  parseUrl,
  splitCreatorEntries,
  type ParsedId,
} from '@/lib/urlParser'
import { extractSpecifiedEntries } from '@/lib/startConfig'

interface ParsedIdListProps {
  value: string
  platform: string
  type: 'detail' | 'creator'
  onChange?: (value: string) => void
  disabled?: boolean
  onPullPosts?: (item: ParsedId) => void
  pullPostsLabel?: string
  pullPostsBusy?: string | null
}

export function ParsedIdList({ value, platform, type, onChange, disabled, onPullPosts, pullPostsLabel, pullPostsBusy }: ParsedIdListProps) {
  const aliases = useCreatorAliasStore((state) => state.aliases)
  const entries = useMemo(
    () => (type === 'detail' ? extractSpecifiedEntries(value) : splitCreatorEntries(value)),
    [value, type],
  )
  const parsed = useMemo(
    () => entries.map((entry) => parseUrl(entry, platform)),
    [entries, platform],
  )
  const pending = useMemo(
    () =>
      new Set(
        type === 'creator'
          ? getUnresolvedCreators(platform, value).filter(
              (entry) => !lookupCreatorAlias(platform, entry, aliases),
            )
          : [],
      ),
    [value, platform, type, aliases],
  )

  if (parsed.length === 0) return null

  const handleRemove = (index: number) => {
    if (disabled || !onChange) return
    const items = type === 'detail' ? [...entries] : splitCreatorEntries(value)
    items.splice(index, 1)
    onChange(items.join('\n'))
  }

  return (
    <div className="mt-2 space-y-1.5">
      <div className="text-[11px] text-ink-muted">
        {pending.size > 0 ? (
          <>
            已填写 {parsed.length} 项，其中 {pending.size} 项待解析
          </>
        ) : (
          <>
            已识别 {parsed.length} 个{type === 'detail' ? '帖子 / 视频' : '创作者'}
          </>
        )}
      </div>
      <div className="flex flex-wrap gap-1.5">
        {parsed.map((item, index) => (
          <ParsedIdTag
            key={`${item.id}-${index}`}
            item={item}
            expectedType={type}
            pending={pending.has(item.original)}
            alias={
              type === 'creator'
                ? lookupCreatorAlias(platform, item.original, aliases) ??
                  (item.type === 'creator'
                    ? lookupCreatorAlias(platform, item.id, aliases)
                    : undefined)
                : undefined
            }
            onRemove={!disabled && onChange ? () => handleRemove(index) : undefined}
            onPullPosts={onPullPosts ? () => onPullPosts(item) : undefined}
            pullPostsLabel={pullPostsLabel}
            pullPostsBusy={pullPostsBusy != null && pullPostsBusy === item.original}
            pullPostsDisabled={disabled || pullPostsBusy != null}
          />
        ))}
      </div>
    </div>
  )
}

interface ParsedIdTagProps {
  item: ParsedId
  expectedType: 'detail' | 'creator'
  pending?: boolean
  alias?: CreatorAlias
  onRemove?: () => void
  onPullPosts?: () => void
  pullPostsLabel?: string
  pullPostsBusy?: boolean
  pullPostsDisabled?: boolean
}

function ParsedIdTag({
  item,
  expectedType,
  pending,
  alias,
  onRemove,
  onPullPosts,
  pullPostsLabel,
  pullPostsBusy,
  pullPostsDisabled,
}: ParsedIdTagProps) {
  const typeMatch = item.type === 'unknown' ||
    (expectedType === 'detail' && item.type === 'video') ||
    (expectedType === 'creator' && item.type === 'creator')

  const needsWarning = !item.isValid || !typeMatch || pending
  const label = alias?.nickname || item.id

  return (
    <span
      className={
        needsWarning
          ? 'inline-flex items-center gap-1 rounded-md border border-warn/20 bg-warn-soft px-1.5 py-1 text-[11px] text-warn'
          : 'inline-flex items-center gap-1 rounded-md border border-line bg-app-surface-3 px-1.5 py-1 text-[11px] text-ink-secondary'
      }
      title={alias?.nickname || (pending ? `${item.original} · 待解析` : item.original)}
    >
      {needsWarning ? (
        <AlertTriangle className="h-3 w-3 flex-shrink-0" />
      ) : (
        <Check className="h-3 w-3 flex-shrink-0" />
      )}
      <span
        className={
          pending || alias
            ? 'max-w-[140px] truncate'
            : 'max-w-[140px] truncate font-mono'
        }
      >
        {!alias && label.length > 22
          ? label.slice(0, 9) + '…' + label.slice(-8)
          : label}
      </span>
      {onPullPosts && expectedType === 'creator' && (
        <button
          type="button"
          onClick={onPullPosts}
          disabled={pullPostsDisabled || pullPostsBusy}
          title={pullPostsLabel}
          aria-label={pullPostsLabel}
          className="ml-0.5 inline-flex items-center gap-0.5 border-l border-line pl-1.5 pr-0.5 text-ink-muted transition-colors hover:text-ink disabled:cursor-not-allowed disabled:opacity-60"
        >
          {pullPostsBusy ? (
            <Loader2 className="h-3 w-3 animate-spin" />
          ) : (
            <ListVideo className="h-3 w-3" />
          )}
          {pullPostsLabel}
        </button>
      )}
      {onRemove && (
        <button
          type="button"
          onClick={onRemove}
          className="ml-0.5 rounded-sm text-ink-muted transition-colors hover:text-ink"
          aria-label="Remove"
        >
          <X className="h-3 w-3" />
        </button>
      )}
    </span>
  )
}
