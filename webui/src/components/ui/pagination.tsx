import {
  ChevronLeft,
  ChevronRight,
  ChevronsLeft,
  ChevronsRight,
} from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/utils'

const GAP = 'gap'
type PageItem = number | typeof GAP

function pageItems(page: number, pageCount: number): PageItem[] {
  if (pageCount <= 7) {
    return Array.from({ length: pageCount }, (_, index) => index + 1)
  }

  const start = Math.max(2, page - 1)
  const end = Math.min(pageCount - 1, page + 1)
  const items: PageItem[] = [1]
  if (start > 2) items.push(GAP)
  for (let item = start; item <= end; item += 1) items.push(item)
  if (end < pageCount - 1) items.push(GAP)
  items.push(pageCount)
  return items
}

const navButton =
  'inline-flex h-7 w-7 items-center justify-center rounded-md text-ink-muted transition-colors hover:bg-app-surface-3 hover:text-ink disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:bg-transparent'

interface PaginationProps {
  page: number
  pageCount: number
  onPageChange: (page: number) => void
  disabled?: boolean
  className?: string
}

export function Pagination({
  page,
  pageCount,
  onPageChange,
  disabled = false,
  className,
}: PaginationProps) {
  const { t } = useTranslation()
  if (pageCount <= 1) return null

  const current = Math.min(Math.max(page, 1), pageCount)
  const go = (next: number) => {
    if (disabled || next < 1 || next > pageCount || next === current) return
    onPageChange(next)
  }

  return (
    <nav aria-label={t('pagination.label')} className={cn('flex items-center gap-1', className)}>
      <span className="mr-1 text-[11px] text-ink-faint">
        {t('pagination.total', { count: pageCount })}
      </span>
      <button
        type="button"
        className={navButton}
        disabled={disabled || current === 1}
        aria-label={t('pagination.first')}
        title={t('pagination.first')}
        onClick={() => go(1)}
      >
        <ChevronsLeft className="h-3.5 w-3.5" />
      </button>
      <button
        type="button"
        className={navButton}
        disabled={disabled || current === 1}
        aria-label={t('pagination.prev')}
        title={t('pagination.prev')}
        onClick={() => go(current - 1)}
      >
        <ChevronLeft className="h-3.5 w-3.5" />
      </button>
      {pageItems(current, pageCount).map((item, index) =>
        item === GAP ? (
          <span key={`gap-${index}`} className="px-1 text-[11.5px] text-ink-faint">
            …
          </span>
        ) : (
          <button
            key={item}
            type="button"
            className={cn(
              'h-7 min-w-7 rounded-md px-1.5 text-[11.5px] transition-colors',
              item === current
                ? 'bg-app-surface-3 font-medium text-ink'
                : 'text-ink-muted hover:bg-app-surface-3 hover:text-ink',
              disabled && 'cursor-not-allowed opacity-60 hover:bg-transparent',
            )}
            aria-current={item === current ? 'page' : undefined}
            aria-label={t('pagination.goTo', { page: item })}
            onClick={() => go(item)}
          >
            {item}
          </button>
        ),
      )}
      <button
        type="button"
        className={navButton}
        disabled={disabled || current === pageCount}
        aria-label={t('pagination.next')}
        title={t('pagination.next')}
        onClick={() => go(current + 1)}
      >
        <ChevronRight className="h-3.5 w-3.5" />
      </button>
      <button
        type="button"
        className={navButton}
        disabled={disabled || current === pageCount}
        aria-label={t('pagination.last')}
        title={t('pagination.last')}
        onClick={() => go(pageCount)}
      >
        <ChevronsRight className="h-3.5 w-3.5" />
      </button>
    </nav>
  )
}
