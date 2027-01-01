import type { ComponentType, ReactNode } from 'react'
import { cn } from '@/lib/utils'

export interface PageTabItem<T extends string = string> {
  id: T
  label: ReactNode
  icon?: ComponentType<{ className?: string }>
  prefix?: ReactNode
  count?: number
  badge?: ReactNode
  disabled?: boolean
  dataAttrs?: Record<string, string>
}

export interface PageTabsProps<T extends string = string> {
  items: readonly PageTabItem<T>[]
  value: T
  onChange: (value: T) => void
  ariaLabel?: string
  rightSlot?: ReactNode
  className?: string
  scrollable?: boolean
}

export function PageTabs<T extends string = string>({
  items,
  value,
  onChange,
  ariaLabel,
  rightSlot,
  className,
  scrollable = false,
}: PageTabsProps<T>) {
  return (
    <div
      className={cn(
        'flex items-center justify-between gap-2 border-b border-line pb-2',
        scrollable
          ? 'flex-nowrap overflow-x-auto sm:flex-wrap sm:overflow-visible'
          : 'flex-wrap',
        className,
      )}
    >
      <div
        role="tablist"
        aria-label={ariaLabel}
        className={cn(
          'flex items-center gap-1',
          scrollable ? 'flex-nowrap sm:flex-wrap' : 'flex-wrap',
        )}
      >
        {items.map((item) => {
          const active = value === item.id
          const Icon = item.icon
          return (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={active}
              disabled={item.disabled}
              {...item.dataAttrs}
              onClick={() => onChange(item.id)}
              className={cn(
                'inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-lg px-3 py-1.5 text-[13px] font-medium transition-colors disabled:pointer-events-none disabled:opacity-50',
                active
                  ? 'bg-app-surface-3 text-ink'
                  : 'text-ink-muted hover:bg-app-surface-2 hover:text-ink',
              )}
            >
              {item.prefix}
              {Icon && <Icon className="h-3.5 w-3.5 shrink-0" />}
              <span>{item.label}</span>
              {item.count !== undefined && (
                <span
                  className={cn(
                    'num rounded-full px-1.5 py-0.5 font-mono text-[11px] font-normal leading-none',
                    active
                      ? 'bg-app-surface text-ink-secondary'
                      : 'bg-app-surface-2 text-ink-muted',
                  )}
                >
                  {item.count}
                </span>
              )}
              {item.badge}
            </button>
          )
        })}
      </div>
      {rightSlot && (
        <div className="flex shrink-0 flex-wrap items-center gap-2">{rightSlot}</div>
      )}
    </div>
  )
}
